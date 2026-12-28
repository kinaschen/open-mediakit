"""Small, explicit local self-checks; cached reports never start model downloads."""
from functools import lru_cache
import json
import os
from pathlib import Path
import tempfile
import threading
import time

from . import configuration
from .models import file_stamp, model_file, model_status

_lock = threading.RLock()


def _path():
    config = configuration.settings_path()
    return config.parent / "selfchecks.json" if config else None


@lru_cache(maxsize=512)
def _metadata_version(path, *stamp):
    # The stat tuple is part of the cache key. Never import worker packages in the server.
    try:
        with open(path, encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    break
                if line.lower().startswith("version:"):
                    return line.partition(":")[2].strip()
    except (OSError, UnicodeError):
        return None


def _package_stamp(item):
    files = [file_stamp(Path(entry[0])) for entry in item["files"]]
    version = _metadata_version(*files[-1]) if len(files) > 1 else item["version"]
    return {"name": item["name"], "version": version, "files": files}


def fingerprint(tool, packages=()):
    from .managed_runtimes import inference_python

    paths = [model_file(name) for name in tool.models]
    paths.append(Path(inference_python()))
    if tool.name.startswith(("video.", "audio.")):
        from .media_tools import executable

        for program in ("ffmpeg", "ffprobe"):
            try:
                paths.append(Path(executable(program)).absolute())
            except FileNotFoundError:
                paths.append(Path(program))
    if tool.name == "audio.transcribe":
        from .offline_asr import MODEL_FILES, VAD_FILES, model_directory, vad_directory

        paths += [model_directory() / name for name in MODEL_FILES]
        paths += [vad_directory() / name for name in VAD_FILES]
    if tool.name == "video.depth":
        from .video_depth import model_root, PERSON_WEIGHTS

        root = model_root()
        paths += [root / "manifest.json", root / "video_depth_anything_vits.pth", root / PERSON_WEIGHTS]
        paths += sorted((root / "upstream").rglob("*.py"))
    if tool.name == "audio.separate":
        from .audio_separation import repository_directory, runtime_python, WEIGHTS

        paths += [Path(runtime_python()), *[repository_directory() / name for name in WEIGHTS]]
    # Model and executable paths already reflect the effective per-tool settings.
    return {"schema": 2, "files": [file_stamp(path) for path in paths],
            "packages": [_package_stamp(item) for item in packages]}


def status(tool, available):
    if not available:
        return {"state": "missing", "message": "需要准备文件或依赖"}
    path = _path()
    try:
        report = json.loads(path.read_text(encoding="utf-8"))[tool.name] if path else None
    except (OSError, ValueError, KeyError):
        report = None
    previous = report.get("fingerprint", {}) if report else {}
    if previous.get("schema") == 2 and previous == fingerprint(tool, previous.get("packages", ())):
        return {key: value for key, value in report.items() if key != "fingerprint"}
    return {"state": "prepared", "message": "文件与依赖已准备，可运行本地自检"}


def run_check(name, progress, on_process=None):
    from .registry import get_tool
    from .managed_runtimes import inference_python, run
    from .preparation_context import check_cancelled, PreparationCancelled

    tool = get_tool(name)
    report = {"checked_at": time.time(), "fingerprint": fingerprint(tool)}
    try:
        availability = tool.availability()
        if not availability["available"]:
            raise ValueError("请先准备：" + "；".join(availability["missing"]))
        for model in model_status():
            if any(entry["file"] in tool.models for entry in model.get("artifacts", [])):
                progress("校验模型文件：" + model["title"])
                checked = model_status(model["id"], verify=True)[0]
                if any(entry["integrity"] != "ok" for entry in checked["artifacts"]):
                    raise ValueError("模型完整性校验失败，请重新导入或准备")
        timer = None

        def started(process):
            nonlocal timer
            if on_process:
                on_process(process)
            timer = threading.Timer(180, lambda: process.kill() if process.poll() is None else None)
            timer.daemon = True
            timer.start()

        try:
            progress("检查本地模型加载与运行依赖，不进行下载")
            with tempfile.TemporaryDirectory() as work:
                manifest = Path(work) / "packages.json"
                run([inference_python(), "-m", "open_mediakit.selfcheck", name, str(manifest)],
                    progress, started, env={**os.environ, **configuration.worker_environment(),
                                            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                                            "MODELSCOPE_OFFLINE": "1"})
                check_cancelled()
                packages = json.loads(manifest.read_text(encoding="utf-8"))
                report["fingerprint"]["packages"] = packages
        finally:
            if timer:
                timer.cancel()
        report.update(state="verified", message="本地自检通过")
    except Exception as error:
        if isinstance(error, PreparationCancelled):
            raise
        report.update(state="failed", message=str(error)[:1500])
        raise
    finally:
        if "state" in report:
            path = _path()
            if path:
                with _lock:
                    try:
                        records = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        records = {}
                    records[name] = report
                    path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = path.with_suffix(".tmp")
                    temporary.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
                    temporary.replace(path)
