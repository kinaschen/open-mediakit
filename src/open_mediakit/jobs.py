"""Persistent single-workspace jobs; media runs in a cancellable process group."""

from __future__ import annotations

from .configuration import worker_environment
from .managed_runtimes import inference_python

from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
import json
from datetime import datetime
import mimetypes
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
import uuid

from .registry import get_tool, validate_call

TERMINAL = {"succeeded", "failed", "cancelled"}
EXTENSIONS = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"},
    "video": {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"},
    "audio": {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"},
}


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("无效的文件或任务 ID")
    return value


def public_result(value, output):
    if is_dataclass(value):
        return public_result(asdict(value), output)
    if isinstance(value, dict):
        return {str(k): public_result(v, output) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [public_result(v, output) for v in value]
    if isinstance(value, Path):
        try:
            return str(value.relative_to(output))
        except ValueError:
            return value.name
    if isinstance(value, str) and value.startswith(str(output)):
        return str(Path(value).relative_to(output))
    return value


def result_name(job, relative):
    kind = (mimetypes.guess_type(relative.name)[0] or "").split('/')[0]
    source = next((source["name"] for source in job.get("sources", []) if source["media_type"].startswith(kind + '/')), None)
    stem = Path(source or (job.get("source_names") or ["media"])[0]).stem
    stem = "".join(char for char in stem if char.isalnum() or char in "_- ").strip()[:60] or "media"
    label = get_tool(job["tool"]).title
    stamp = datetime.fromtimestamp(job["created"]).strftime("%Y%m%d-%H%M%S")
    detail = "_".join(relative.with_suffix("").parts)
    detail = "" if detail in {"result", "output"} else "_" + detail.encode()[:60].decode(errors="ignore")
    stem = stem.encode()[:80].decode(errors="ignore")
    label = label.encode()[:40].decode(errors="ignore")
    return f"{stem}_{label}_{stamp}_{job['id'][:6]}{detail}{relative.suffix}"


class Store:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.uploads = self.root / "files"
        self.tasks = self.root / "jobs"
        self.uploads.mkdir(exist_ok=True)
        self.tasks.mkdir(exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS files (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL,
                    size INTEGER NOT NULL, media_type TEXT NOT NULL,
                    job_id TEXT, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, tool TEXT NOT NULL, status TEXT NOT NULL,
                    inputs TEXT NOT NULL, parameters TEXT NOT NULL,
                    result TEXT, error TEXT, created REAL NOT NULL, updated REAL NOT NULL
                );
            """)
            # Several independent workers can open an older workspace together.
            db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
            for name in ("started", "finished"):
                if name not in columns:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {name} REAL")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_status_created ON jobs(status,created,id)")
            db.execute("CREATE INDEX IF NOT EXISTS files_job_id ON files(job_id)")
            # The retired export tool had exactly the same inputs, parameters
            # and executor as image.edit. Preserve old IDs, outputs and queued work.
            db.execute("UPDATE jobs SET tool='image.edit' WHERE tool='image.export'")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.root / "state.sqlite3", timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def new_upload(self, filename):
        name = Path(str(filename).replace("\\", "/")).name
        name = "".join(c for c in name if c.isprintable())[:160]
        suffix = Path(name).suffix.lower()
        if suffix not in set().union(*EXTENSIONS.values()):
            raise ValueError("不支持的媒体文件扩展名")
        file_id = uuid.uuid4().hex
        return file_id, name, self.uploads / (file_id + suffix)

    def add_file(self, file_id, name, path, job_id=None, db=None):
        path = Path(path).resolve()
        if not path.is_relative_to(self.root) or not path.is_file() or path.is_symlink():
            raise ValueError("文件必须位于服务工作目录内")
        size = path.stat().st_size
        if not size:
            raise ValueError("文件为空")
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        values = (file_id, name, str(path), size, mime, job_id, time.time())
        if db is None:
            with self.connect() as connection:
                connection.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?)", values)
        else:
            db.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?)", values)
        return {
            "id": file_id,
            "name": name,
            "size": size,
            "media_type": mime,
            "download_url": f"/api/v1/files/{file_id}",
        }

    def file(self, file_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM files WHERE id=?", (identifier(file_id),)).fetchone()
        if row is None:
            raise KeyError("文件不存在")
        path = Path(row["path"])
        if not path.resolve().is_relative_to(self.root) or not path.is_file() or path.is_symlink():
            raise KeyError("文件已不可用")
        return dict(row)

    def submit(self, tool_name, inputs, parameters, max_queued=32):
        tool = get_tool(tool_name)
        parameters = validate_call(tool_name, inputs, parameters)
        available = tool.availability()
        readiness = tool.readiness(available["available"])
        if readiness["state"] == "failed":
            raise ValueError("本地自检未通过，请先在页面检查：" + readiness["message"])
        if not available["available"]:
            raise ValueError("工具未准备好：" + "; ".join(available["missing"]))
        for key, value in inputs.items():
            specification = tool.inputs[key]
            types = specification["x-media-type"].split(",")
            allowed = set().union(*(EXTENSIONS[kind] for kind in types))
            for file_id in value if isinstance(value, list) else [value]:
                record = self.file(file_id)
                if Path(record["path"]).suffix.lower() not in allowed:
                    raise ValueError(f"输入 {key} 的媒体类型不符合工具要求")
        job_id = uuid.uuid4().hex
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute(
                "SELECT count(*) FROM jobs WHERE status IN ('queued','running')"
            ).fetchone()[0]
            if count >= max_queued:
                raise ValueError("任务队列已满，请稍后重试")
            db.execute(
                "INSERT INTO jobs (id,tool,status,inputs,parameters,result,error,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    job_id,
                    tool_name,
                    "queued",
                    json.dumps(inputs),
                    json.dumps(parameters),
                    None,
                    None,
                    now,
                    now,
                ),
            )
        return self.job(job_id)

    def job(self, job_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (identifier(job_id),)).fetchone()
            artifacts = db.execute(
                "SELECT id,name,size,media_type FROM files WHERE job_id=? ORDER BY name", (job_id,)
            ).fetchall()
            position = db.execute(
                "SELECT count(*) FROM jobs WHERE status IN ('queued','running') AND "
                "(created < ? OR (created = ? AND id <= ?))",
                (row["created"], row["created"], job_id),
            ).fetchone()[0] if row is not None and row["status"] == "queued" else None
            input_ids = []
            if row is not None:
                for value in json.loads(row["inputs"]).values():
                    input_ids.extend(value if isinstance(value, list) else [value])
            sources = [dict(item) for item in db.execute(
                f"SELECT id,name,media_type,size FROM files WHERE id IN ({','.join('?' for _ in input_ids)})", input_ids
            )] if input_ids else []
        if row is None:
            raise KeyError("任务不存在")
        result = dict(row)
        sources.sort(key=lambda source: input_ids.index(source["id"]))
        result["source_names"] = [source["name"] for source in sources]
        result["sources"] = sources
        result["queue_position"] = position
        result["elapsed_seconds"] = (
            max(0, (result["finished"] or time.time()) - result["started"])
            if result["started"] else None
        )
        result["progress"] = None
        try:
            progress = json.loads((self.tasks / job_id / "progress.json").read_text(encoding="utf-8"))
            if isinstance(progress, dict):
                result["progress"] = progress
        except (OSError, ValueError):
            pass
        for key in ("inputs", "parameters", "result"):
            result[key] = json.loads(result[key]) if result[key] is not None else None
        result["artifacts"] = [
            dict(item, download_url=f"/api/v1/files/{item['id']}") for item in artifacts
        ]
        return result

    def jobs(self, limit=50, *, include_active=False):
        with self.connect() as db:
            if include_active:
                rows = db.execute("SELECT id FROM jobs WHERE status IN ('queued','running') ORDER BY created,id").fetchall()
                rows += db.execute("SELECT id FROM jobs WHERE status NOT IN ('queued','running') ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = db.execute(
                    "SELECT id FROM jobs ORDER BY created DESC LIMIT ?", (limit,)
                ).fetchall()
        return [self.job(row["id"]) for row in rows]


class JobService:
    def __init__(self, root, *, max_queued=32, timeout=7200):
        self.store = Store(root)
        self.max_queued, self.timeout = max_queued, timeout
        self._stop = threading.Event()
        self._mutex = threading.RLock()
        self._process = None
        self._active = None
        self._thread = None
        self._lockfile = None
        self._backend_lock = None
        self.submission_guard = None

    def start(self):
        if self._thread is not None:
            return
        if os.name != "nt":
            from .workspace_locks import backend_lock

            self._backend_lock = backend_lock(self.store.root, "local")
        try:
            self._acquire_service_lock()
        except BaseException:
            self._release_backend_lock()
            raise
        with self.store.connect() as db:
            db.execute(
                "UPDATE jobs SET status='failed', error='服务在任务完成前中断；未自动重试', updated=?, finished=? WHERE status='running'",
                (time.time(), time.time()),
            )
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="mediakit-jobs", daemon=True)
        self._thread.start()

    def _acquire_service_lock(self):
        self._lockfile = (self.store.root / "service.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                self._lockfile.seek(0)
                self._lockfile.write(b"0")
                self._lockfile.flush()
                self._lockfile.seek(0)
                msvcrt.locking(self._lockfile.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._lockfile.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lockfile.close()
            self._lockfile = None
            raise RuntimeError("该工作目录已有服务运行；仅支持一个服务进程") from None

    def _release_backend_lock(self):
        if self._backend_lock:
            self._backend_lock.close()
            self._backend_lock = None

    def job_busy(self, job_id):
        return self._active == job_id

    def has_active_work(self):
        with self.store.connect() as db:
            pending = db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone()
        return bool(pending) or self._active is not None

    def execution_options(self):
        if self._backend_lock:
            return {"pass_fds": (self._backend_lock.fileno(),)}
        return {}

    def execution_environment(self):
        return {**os.environ, **worker_environment(), "OPEN_MEDIAKIT_WORKER": "1",
                "OPEN_MEDIAKIT_PARENT_PID": str(os.getpid())}

    def execution_tick(self):
        pass

    def queue_status(self):
        return {"backend": "local", "workers": 1 if self._thread and self._thread.is_alive() else 0}

    def submit(self, tool, inputs, parameters):
        with self._mutex:
            if self.submission_guard:
                self.submission_guard()
            return self.store.submit(tool, inputs, parameters, self.max_queued)

    def cancel(self, job_id):
        with self._mutex:
            job = self.store.job(job_id)
            if job["status"] not in TERMINAL:
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE jobs SET status='cancelled', updated=?, finished=? WHERE id=? AND status IN ('queued','running')",
                        (time.time(), time.time(), job_id),
                    )
                if self._active == job_id:
                    self._terminate()
        return self.store.job(job_id)

    def _terminate(self):
        process = self._process
        if process is None or process.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=5,
                )
            else:
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                if os.name != "nt":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def shutdown(self):
        self._stop.set()
        with self._mutex:
            if self._active:
                self.cancel(self._active)
        if self._thread:
            self._thread.join(timeout=10)
            self._thread = None
        if self._lockfile:
            self._lockfile.close()
            self._lockfile = None
        self._release_backend_lock()

    def _loop(self):
        while not self._stop.is_set():
            with self.store.connect() as db:
                row = db.execute(
                    "SELECT id FROM jobs WHERE status='queued' ORDER BY created,id LIMIT 1"
                ).fetchone()
            if row is None:
                self._stop.wait(0.15)
                continue
            job_id = row["id"]
            try:
                self._run(job_id)
            except Exception as error:
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE jobs SET status='failed', error=?, updated=?, finished=? WHERE id=? AND status IN ('queued','running')",
                        (str(error)[:2000], time.time(), time.time(), job_id),
                    )
            finally:
                with self._mutex:
                    self._active, self._process = None, None

    def _run(self, job_id):
        directory = self.store.tasks / job_id
        directory.mkdir(exist_ok=True)
        output = directory / "output"
        output.mkdir(exist_ok=True)
        with (directory / "worker.log").open("wb") as log:
            with self._mutex:
                if self._stop.is_set() or self.store.job(job_id)["status"] != "queued":
                    return
                with self.store.connect() as db:
                    claimed = db.execute(
                        "UPDATE jobs SET status='running', updated=?, started=? WHERE id=? AND status='queued'",
                        (time.time(), time.time(), job_id),
                    ).rowcount
                if not claimed:
                    return
                options = (
                    {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                    if os.name == "nt"
                    else {"start_new_session": True}
                )
                self._active = job_id
                self._process = subprocess.Popen(
                    [
                        inference_python(),
                        "-m",
                        "open_mediakit.job_worker",
                        str(self.store.root),
                        job_id,
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    env=self.execution_environment(),
                    **options,
                    **self.execution_options(),
                )
            started = time.monotonic()
            while self._process.poll() is None:
                self.execution_tick()
                if self.store.job(job_id)["status"] != "running":
                    with self._mutex:
                        self._terminate()
                    break
                if time.monotonic() - started > self.timeout:
                    with self._mutex:
                        self._terminate()
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE jobs SET status='failed', error='任务超过执行时限', updated=?, finished=? WHERE id=? AND status='running'",
                            (time.time(), time.time(), job_id),
                        )
                    break
                self._stop.wait(0.1)
            with self._mutex:
                if self.store.job(job_id)["status"] != "running":
                    shutil.rmtree(output, ignore_errors=True)
                    return
                result_path = directory / "result.json"
                result = (
                    json.loads(result_path.read_text(encoding="utf-8"))
                    if result_path.is_file()
                    else {"success": False, "error": "任务执行异常，请检查服务日志"}
                )
                if self._process.returncode != 0 or not result.get("success"):
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE jobs SET status='failed', error=?, updated=?, finished=? WHERE id=?",
                            (str(result.get("error", "处理失败"))[:2000], time.time(), time.time(), job_id),
                        )
                    shutil.rmtree(output, ignore_errors=True)
                    return
                artifacts = [
                    p
                    for p in sorted(output.rglob("*"))
                    if p.is_file()
                    and not p.is_symlink()
                    and p.resolve().is_relative_to(output)
                    and p.stat().st_size > 0
                ]
                if not artifacts:
                    raise RuntimeError("任务未生成有效产物")
                completed_job = self.store.job(job_id)
                with self.store.connect() as db:
                    for path in artifacts:
                        self.store.add_file(
                            uuid.uuid4().hex,
                            result_name(completed_job, path.relative_to(output)),
                            path,
                            job_id=job_id,
                            db=db,
                        )
                    db.execute(
                        "UPDATE jobs SET status='succeeded', result=?, updated=?, finished=? WHERE id=?",
                        (json.dumps(result.get("result"), ensure_ascii=False), time.time(), time.time(), job_id),
                    )
