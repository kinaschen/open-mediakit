"""Job-local progress snapshots. Local CLI calls remain side-effect free."""

from contextlib import contextmanager
import json
from pathlib import Path
import threading
import time
from uuid import uuid4

_lock = threading.Lock()
_destination: Path | None = None
_last_write = 0.0
_last_stage = None


@contextmanager
def reporting(destination):
    global _destination, _last_write, _last_stage
    previous = _destination
    _destination, _last_write, _last_stage = Path(destination), 0.0, None
    try:
        yield
    finally:
        _destination = previous


def enabled():
    return _destination is not None


def report(stage, message, completed=None, total=None, unit=None, *, force=False):
    global _last_write, _last_stage
    if _destination is None:
        return
    with _lock:
        now = time.monotonic()
        if not force and stage == _last_stage and now - _last_write < 0.25 and completed != total:
            return
        body = {"stage": stage, "message": message, "updated": time.time()}
        if completed is not None and total is not None and total > 0:
            body.update(completed=max(0, completed), total=total, unit=unit)
        temporary = _destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        temporary.replace(_destination)
        _last_write, _last_stage = now, stage


def frames(completed, total):
    report("processing", "处理视频帧", completed, total, "帧")


class EncoderProgress:
    def __init__(self, command):
        self.command = command
        self.path = None
        self.total = None
        if _destination is None or Path(str(command[-1])).suffix.lower() not in {
            ".mp4", ".mov", ".mkv", ".wav", ".mp3", ".png", ".jpg", ".webp",
        }:
            return
        self.path = _destination.parent / f"ffmpeg-{uuid4().hex}.progress"
        self.command = [command[0], "-progress", str(self.path), "-nostats", *command[1:]]
        try:
            self.total = float(command[command.index("-t") + 1])
        except (ValueError, IndexError):
            pass
        report("encoding", "处理媒体与编码")

    def update(self, *, force=False):
        if self.path is None:
            return
        try:
            with self.path.open("rb") as stream:
                stream.seek(max(0, self.path.stat().st_size - 8192))
                lines = stream.read().decode("utf-8", errors="replace").splitlines()
            values = dict(line.split("=", 1) for line in lines if "=" in line)
            seconds = max(0, int(values.get("out_time_us", "0")) / 1_000_000)
            report("encoding", f"媒体编码 · 已处理 {seconds:.1f} 秒", seconds, self.total, "秒", force=force)
        except (OSError, ValueError):
            pass

    def close(self):
        self.update(force=True)
        if self.path:
            self.path.unlink(missing_ok=True)
