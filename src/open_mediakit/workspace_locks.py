"""POSIX locks for processes sharing a local service-mode workspace."""

import json
import threading


class FileLock:
    def __init__(self, path, *, shared=False, blocking=False):
        import fcntl

        self.stream = path.open("a+b")
        try:
            operation = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(self.stream.fileno(), operation | (0 if blocking else fcntl.LOCK_NB))
        except BaseException:
            self.stream.close()
            raise

    def close(self):
        # Do not explicitly LOCK_UN: a processing child can still own this same
        # open file description after its supervisor has died.
        self.stream.close()

    def fileno(self):
        return self.stream.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class WorkspaceMutex:
    """Reentrant within one thread; exclusive between API and worker processes."""

    def __init__(self, root):
        self.path = root / "workspace.lock"
        self.thread_lock = threading.RLock()
        self.depth = 0

    def __enter__(self):
        self.thread_lock.acquire()
        try:
            if self.depth == 0:
                self.lock = FileLock(self.path, blocking=True)
            self.depth += 1
        except BaseException:
            self.thread_lock.release()
            raise
        return self

    def __exit__(self, *args):
        self.depth -= 1
        if self.depth == 0:
            self.lock.close()
        self.thread_lock.release()


def backend_lock(root, identity):
    """Local mode is exclusive; Redis participants must agree on transport."""
    import fcntl

    with WorkspaceMutex(root):
        path = root / "backend.json"
        try:
            lock = FileLock(root / "backend.lock")
        except BlockingIOError:
            if identity == "local":
                raise RuntimeError("该工作目录已有服务或 worker 运行，请先停止后再切换模式") from None
            try:
                lock = FileLock(root / "backend.lock", shared=True)
            except BlockingIOError:
                raise RuntimeError("该工作目录已有服务运行，请先停止本地模式") from None
            try:
                if json.loads(path.read_text()) != identity:
                    raise RuntimeError("工作目录的队列模式或 Redis 配置与运行中的进程不同")
            except BaseException:
                lock.close()
                raise
        else:
            path.write_text(json.dumps(identity), encoding="utf-8")
            if identity != "local":
                fcntl.flock(lock.fileno(), fcntl.LOCK_SH)
        return lock
