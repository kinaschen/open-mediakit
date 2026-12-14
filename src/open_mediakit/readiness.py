"""Small, explicit local self-checks; cached reports never start model downloads."""
import json
import os
from pathlib import Path
import threading
import time

from . import configuration
from .models import file_stamp, model_file, model_status

_lock = threading.RLock()


def _path():
    config = configuration.settings_path()
    return config.parent / "selfchecks.json" if config else None


def fingerprint(tool):
    from .managed_runtimes import inference_python

    paths = [model_file(name) for name in tool.models]
    paths.append(Path(inference_python()))
    config = configuration.settings_path()
    if config:
        paths.append(config.parent / "environment.json")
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
    return {"files": [file_stamp(path) for path in paths],
            "settings": {key: value for key, value in configuration.saved().items() if key not in configuration.NETWORK_FIELDS},
            "environment": {key: os.getenv(key, "") for key, *_ in configuration.FIELDS
                            if key not in configuration.NETWORK_FIELDS}}


def status(tool, available):
    if not available:
        return {"state": "missing", "message": "需要准备文件或依赖"}
    path = _path()
    try:
        report = json.loads(path.read_text())[tool.name] if path else None
    except (OSError, ValueError, KeyError):
        report = None
    if report and report.get("fingerprint") == fingerprint(tool):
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
            run([inference_python(), "-m", "open_mediakit.selfcheck", name], progress, started,
                env={**os.environ, **configuration.worker_environment(), "HF_HUB_OFFLINE": "1",
                     "TRANSFORMERS_OFFLINE": "1", "MODELSCOPE_OFFLINE": "1"})
            check_cancelled()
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
                        records = json.loads(path.read_text())
                    except (OSError, ValueError):
                        records = {}
                    records[name] = report
                    path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = path.with_suffix(".tmp")
                    temporary.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
                    temporary.replace(path)
