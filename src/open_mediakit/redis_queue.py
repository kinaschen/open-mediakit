"""Optional same-host Redis dispatch with SQLite as the durable job ledger.

Redis contains only IDs. Reconciliation closes the DB/Redis commit gap; an
atomic SQL claim and an inherited OS lock prevent duplicate media execution.
"""

import argparse
import hashlib
import logging
import os
from pathlib import Path
import signal
import threading
import time
import uuid

from . import configuration
from .jobs import JobService, identifier
from .workspace_locks import FileLock, WorkspaceMutex, backend_lock

log = logging.getLogger(__name__)


class RedisJobService(JobService):
    def __init__(self, root, *, redis_url, worker=False, max_queued=32, timeout=7200):
        if os.name != "posix":
            raise ValueError("Redis 服务模式要求 Linux/macOS；Windows 可使用默认本地模式")
        try:
            import redis
            from redis.backoff import NoBackoff
            from redis.retry import Retry
        except ImportError:
            raise ValueError("Redis 服务模式需要安装 service extra：uv sync --extra server --extra service") from None
        super().__init__(root, max_queued=max_queued, timeout=timeout)
        self._mutex = WorkspaceMutex(self.store.root)
        self.worker = worker
        self.worker_id = uuid.uuid4().hex
        try:
            self.redis = redis.Redis.from_url(
                redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2,
                retry=Retry(NoBackoff(), 0),
            )
        except (ValueError, TypeError):
            raise ValueError("Redis 地址无效；请检查 OPEN_MEDIAKIT_REDIS_URL") from None
        self.redis_error = redis.RedisError
        digest = hashlib.sha256(str(self.store.root).encode()).hexdigest()
        self.key = f"open-mediakit:{digest}:pending"
        self.workers_key = f"open-mediakit:{digest}:workers"
        self.identity = "redis:" + hashlib.sha256(redis_url.encode()).hexdigest()
        self.locks = self.store.root / "locks"
        self.locks.mkdir(exist_ok=True)
        self._job_lock = None
        self._started = False
        self._last_heartbeat = 0
        self._last_reconcile = 0

    def start(self):
        if self._started:
            return
        try:
            self._backend_lock = backend_lock(self.store.root, self.identity)
            if not self.worker:
                self._acquire_service_lock()
            try:
                self.redis.ping()
            except self.redis_error:
                raise RuntimeError("无法连接 Redis；请检查 OPEN_MEDIAKIT_REDIS_URL 和 Redis 服务") from None
            self._stop.clear()
            self._started = True
            if self.worker:
                self._thread = threading.Thread(target=self._loop, name="mediakit-redis-worker", daemon=True)
                self._thread.start()
        except BaseException:
            self.shutdown()
            raise

    def submit(self, tool, inputs, parameters):
        with self._mutex:
            job = super().submit(tool, inputs, parameters)
        try:
            self.redis.zadd(self.key, {job["id"]: job["created"]}, nx=True)
        except self.redis_error:
            # A successful DB commit is an accepted task. Returning an error here
            # would invite a duplicate submission. Workers repair dispatch later.
            log.warning("Redis 暂不可用；已保存的任务将在连接恢复后入队")
        return job

    def job_busy(self, job_id):
        try:
            lock = FileLock(self.locks / (identifier(job_id) + ".lock"))
        except BlockingIOError:
            return True
        lock.close()
        return False

    def execution_options(self):
        return {"pass_fds": (self._job_lock.fileno(), self._backend_lock.fileno())}

    def has_active_work(self):
        return super().has_active_work() or any(self.job_busy(path.stem) for path in self.locks.glob("*.lock"))

    def execution_tick(self):
        if time.monotonic() - self._last_heartbeat >= 2:
            self._last_heartbeat = time.monotonic()
            try:
                self.redis.zadd(self.workers_key, {self.worker_id: time.time()})
            except self.redis_error:
                pass

    def queue_status(self):
        try:
            self.redis.zremrangebyscore(self.workers_key, "-inf", time.time() - 15)
            return {"backend": "redis", "connected": True,
                    "workers": self.redis.zcard(self.workers_key)}
        except self.redis_error:
            return {"backend": "redis", "connected": False, "workers": 0}

    def _reconcile(self):
        with self._mutex:
            with self.store.connect() as db:
                running = db.execute("SELECT id FROM jobs WHERE status='running'").fetchall()
                for row in running:
                    if not self.job_busy(row["id"]):
                        db.execute(
                            "UPDATE jobs SET status='failed', error='worker 在任务完成前中断；未自动重试', updated=?, finished=? WHERE id=? AND status='running'",
                            (time.time(), time.time(), row["id"]),
                        )
                queued = db.execute("SELECT id,created FROM jobs WHERE status='queued' ORDER BY created,id").fetchall()
        if queued:
            self.redis.zadd(self.key, {row["id"]: row["created"] for row in queued}, nx=True)

    def _run(self, job_id):
        with self._mutex:
            try:
                self._job_lock = FileLock(self.locks / (identifier(job_id) + ".lock"))
            except BlockingIOError:
                return
        try:
            super()._run(job_id)
        except Exception:
            with self._mutex:
                self._terminate()
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE jobs SET status='failed', error='worker 执行异常，请检查 worker 日志', updated=?, finished=? WHERE id=? AND status IN ('queued','running')",
                        (time.time(), time.time(), job_id),
                    )
            raise
        finally:
            self._job_lock.close()
            self._job_lock = None

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.execution_tick()
                if time.monotonic() - self._last_reconcile >= 2:
                    self._reconcile()
                    self._last_reconcile = time.monotonic()
                pending = self.redis.zpopmin(self.key)
                if not pending:
                    self._stop.wait(0.25)
                    continue
                try:
                    job_id = identifier(pending[0][0])
                except ValueError:
                    log.warning("忽略无效的 Redis 任务 ID")
                    continue
                try:
                    # Old Redis entries can outlive cancellation or manual cleanup.
                    if self.store.job(job_id)["status"] != "queued":
                        continue
                    self._run(job_id)
                except KeyError:
                    continue
                except Exception:
                    log.exception("worker 执行异常")
                finally:
                    with self._mutex:
                        self._active, self._process = None, None
            except self.redis_error:
                log.warning("Redis 暂不可用；worker 将重新连接")
                self._stop.wait(2)

    def shutdown(self):
        # API shutdown must never cancel tasks owned by independent workers.
        super().shutdown()
        if self.worker and self._started:
            try:
                self.redis.zrem(self.workers_key, self.worker_id)
            except self.redis_error:
                pass
        self.redis.close()
        self._started = False


def main():
    parser = argparse.ArgumentParser(description="启动独立媒体 worker（同机 Redis 服务模式）")
    parser.add_argument("--data-dir", type=Path, default=Path(os.getenv("OPEN_MEDIAKIT_DATA_DIR", "data/mediakit")))
    parser.add_argument("--redis-url", default=os.getenv("OPEN_MEDIAKIT_REDIS_URL", "redis://127.0.0.1:6379/0"))
    parser.add_argument("--timeout", type=int, default=int(os.getenv("OPEN_MEDIAKIT_JOB_TIMEOUT", "7200")))
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("任务执行超时须为正整数")
    configuration.configure(args.data_dir / "settings.json")
    logging.basicConfig(level=logging.INFO)
    service = RedisJobService(args.data_dir, redis_url=args.redis_url, worker=True, timeout=args.timeout)
    stopped = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stopped.set())
    try:
        service.start()
        log.info("媒体 worker 已启动，数据目录：%s", service.store.root)
        while not stopped.wait(0.5):
            if not service._thread.is_alive():
                raise RuntimeError("worker 调度线程异常退出")
    finally:
        service.shutdown()


if __name__ == "__main__":
    main()
