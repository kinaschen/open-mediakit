"""Model locations and integrity checks; this module never downloads files."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .configuration import get as setting
from .configuration import settings_path
import threading

_checks_lock = threading.RLock()
_checks = {}


def file_stamp(path):
    try:
        stat = path.stat()
        return [str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    except OSError:
        return [str(path), None]


def integrity(path, *, result=None):
    """Remember explicit hashes, invalidating the result whenever the file changes."""
    config = settings_path()
    location = config.parent / "model-checks.json" if config else None
    with _checks_lock:
        key = str(location)
        if key not in _checks:
            try:
                _checks[key] = json.loads(location.read_text()) if location else {}
            except (OSError, ValueError):
                _checks[key] = {}
        entries = _checks[key]
        stamp = file_stamp(path)
        if result is not None:
            entries[str(path)] = {"stamp": stamp, "result": result}
            if location:
                location.parent.mkdir(parents=True, exist_ok=True)
                temporary = location.with_suffix(".tmp")
                temporary.write_text(json.dumps(entries), encoding="utf-8")
                temporary.replace(location)
        entry = entries.get(str(path), {})
        return entry.get("result", "unchecked") if entry.get("stamp") == stamp else "unchecked"


def artifact_ready(name):
    path = model_file(name)
    if not path.is_file():
        return False
    entry = next((entry for model in catalog() for entry in model.get("artifacts", [])
                  if entry["file"] == name), None)
    return (entry is None or path.stat().st_size == entry["size_bytes"]) and integrity(path) not in {"checksum-mismatch", "size-mismatch"}


def model_directory() -> Path:
    return Path(setting("OPEN_MEDIAKIT_MODEL_DIR", "models")).expanduser().resolve()


def model_file(name: str) -> Path:
    if name == "big-lama.pt":
        configured = setting("IMAGE_INPAINT_MODEL_PATH", "").strip()
        if configured:
            return Path(configured).expanduser().resolve()
    return model_directory() / name


def catalog() -> list[dict]:
    return json.loads(Path(__file__).with_name("model_catalog.json").read_text(encoding="utf-8"))


def check_models() -> list[dict]:
    results = []
    for item in catalog():
        for artifact in item.get("artifacts", []):
            path = model_file(artifact["file"])
            status = "missing"
            if path.is_file():
                with path.open("rb") as stream:
                    actual = hashlib.file_digest(stream, "sha256").hexdigest()
                status = "ok" if actual == artifact["sha256"] else "checksum-mismatch"
            results.append({"model": item["id"], "path": str(path), "status": status})
    return results


def model_status(model_id=None, *, verify=False) -> list[dict]:
    """Describe local artifacts; hash only after an explicit check request."""
    items = catalog()
    if model_id is not None:
        items = [item for item in items if item["id"] == model_id]
        if not items:
            raise KeyError("模型不存在")
    for item in items:
        for artifact in item.get("artifacts", []):
            path = model_file(artifact["file"])
            present = path.is_file()
            actual_size = path.stat().st_size if present else 0
            checked = "missing" if not present else integrity(path)
            if present and actual_size != artifact["size_bytes"]:
                checked = "size-mismatch"
            if present and verify:
                before = file_stamp(path)
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                checked = "ok" if digest == artifact["sha256"] else "checksum-mismatch"
                if before == file_stamp(path):
                    integrity(path, result=checked)
                else:
                    checked = "unchecked"
            artifact.update(path=str(path), present=present, actual_size_bytes=actual_size, integrity=checked)
    return items
