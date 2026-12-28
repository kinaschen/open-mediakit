"""Explicit setup started by the user. Media jobs never call this module."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import time
from copy import deepcopy
import os
import re
import signal
import subprocess
import threading
from uuid import uuid4

from .preparation_context import PreparationCancelled, check_cancelled, preparing

# Keep these ranges aligned with the optional-dependencies in pyproject.toml.
COMPONENTS = {
    "video-depth": {
        "packages": ("torchvision>=0.17,<1", "einops>=0.8,<1", "easydict>=1.13,<2", "tqdm>=4.66,<5"),
        "label": "安装视频深度依赖（保留已有 PyTorch）",
        "modules": ("torchvision", "einops", "easydict", "tqdm"),
    },
    "torch": {
        "packages": ("torch>=2.2,<3",),
        "label": "安装 PyTorch",
        "modules": ("torch",),
    },
    "funasr": {
        "packages": ("funasr>=1.5,<1.6", "modelscope>=1.20,<2", "kaldi-native-fbank>=1.22,<2"),
        "label": "安装 FunASR",
        "modules": ("funasr", "modelscope", "kaldi_native_fbank"),
    },
}
EXTRA_PARTS = {
    "video-depth": ("torch", "video-depth"),
    "image-inpaint": ("torch",),
    "local-upscale": ("torch",),
    "subtitle-removal": ("torch",),
    "offline-asr": ("torch", "funasr"),
}
DOWNLOADABLE_MODELS = {
    "big-lama.pt": "下载图片去水印模型 big-lama.pt",
}
MANUAL = {}
_SPEC = re.compile(r"[A-Za-z0-9_.-]+(?:[><=!~]=?[A-Za-z0-9*._+-]+(?:,[A-Za-z0-9*._<>=!~+-]+)*)?")


def package_ready(component: str) -> bool:
    from .managed_runtimes import inference_modules_ready

    return inference_modules_ready(COMPONENTS[component]["modules"])


def _package_action(component: str) -> dict:
    spec = COMPONENTS[component]
    return {
        "kind": "package",
        "component": component,
        "packages": spec["packages"],
        "label": spec["label"],
        "lane": "env",
    }


def classify(missing: list[str]) -> dict:
    """Split readiness gaps into actions the page may start and steps it must not."""
    automatic = []
    manual = []
    seen: set[str] = set()

    def add_package(component: str) -> None:
        if component in seen or component not in COMPONENTS:
            return
        seen.add(component)
        automatic.append(_package_action(component))

    for item in sorted(missing, key=lambda value: 0 if value in {"ffmpeg", "ffprobe"} else 1):
        extra = item.removeprefix("install extra: ")
        component = item.removeprefix("install package: ")
        model = item.removeprefix("model: ")
        if item.startswith("install extra: ") and extra in EXTRA_PARTS:
            for name in EXTRA_PARTS[extra]:
                add_package(name)
        elif item.startswith("install package: "):
            add_package(component)
        elif item in {"ffmpeg", "ffprobe"}:
            if "ffmpeg" not in seen:
                automatic.append({"kind": "ffmpeg", "label": "安装便携版 FFmpeg 与 FFprobe", "lane": "env"})
                seen.add("ffmpeg")
        elif item == "prepare demucs runtime":
            for phase, label in [("install", "在公共环境安装 Demucs 音频依赖"),
                                 ("check", "校验公共环境的 Demucs 依赖")]:
                automatic.append({"kind": "demucs-runtime", "phase": phase, "label": label, "lane": "env"})
        elif item.startswith("model: ") and model in DOWNLOADABLE_MODELS:
            automatic.append({"kind": "model", "model": model, "label": DOWNLOADABLE_MODELS[model], "lane": "file"})
        elif item.startswith("model: ") and model in {
            "realesr-general-x4v3.pth", "face_detection_yunet_2023mar.onnx",
            "face_parsing_bisenet_resnet18.onnx", "infer_model.pth",
        }:
            automatic.append({"kind": "model", "model": model, "label": f"下载模型 {model}", "lane": "file"})
        elif item == "prepare sensevoice directory":
            automatic.append({"kind": "sensevoice", "label": "下载 SenseVoice 与 VAD 模型", "lane": "file"})
        elif item == "prepare video depth directory":
            automatic.append({"kind": "video-depth", "label": "下载 Small 深度源码及权重", "lane": "file"})
        elif item == "prepare demucs repository":
            automatic.append({"kind": "demucs", "label": "下载 Demucs 人声分离模型", "lane": "file"})
        else:
            manual.append({"kind": "manual", "label": MANUAL.get(item, item), "requirement": item})
    return {"automatic": automatic, "manual": manual}


def install_packages(packages: tuple[str, ...], progress, on_process=None) -> None:
    if not packages or any(_SPEC.fullmatch(spec) is None for spec in packages):
        raise RuntimeError("依赖规格无效")
    from .managed_runtimes import install_inference

    install_inference(packages, progress, on_process)


_env_lock = threading.Lock()


def _run_action(action: dict, progress, on_process=None) -> None:
    kind = action["kind"]
    if kind == "video-depth":
        from .video_depth_setup import prepare
        from .video_depth import model_root

        prepare(model_root(), allow_download=True, progress=progress)
        return
    if kind == "selfcheck":
        from .readiness import run_check

        run_check(action["tool"], progress, on_process)
        return
    if kind in {"demucs-runtime", "ffmpeg"}:
        from .managed_runtimes import install_demucs, install_ffmpeg

        if kind == "ffmpeg":
            install_ffmpeg(progress, on_process)
        else:
            install_demucs(action["phase"], progress, on_process)
        return
    if kind == "model" and action.get("model") != "big-lama.pt":
        from .model_setup import install

        install(action["model"], progress)
        return
    if kind == "package":
        if package_ready(action["component"]):
            progress(f"{action['label']}已就绪")
            return
        install_packages(tuple(action["packages"]), progress, on_process)
        importlib.invalidate_caches()
        return
    if kind == "model" and action.get("model") == "big-lama.pt":
        from .image_watermark import install_model

        install_model()
        return
    if kind == "sensevoice":
        from .configuration import worker_environment
        from .managed_runtimes import inference_python, run

        run([inference_python(), "-m", "open_mediakit.sensevoice_setup", "--download"],
            progress, on_process, env={**os.environ, **worker_environment()})
        return
    if kind == "demucs":
        from .audio_separation import install_demucs_model

        install_demucs_model(progress=progress)
        return
    raise RuntimeError("此项目需要通过页面导入文件")


def execute(actions: list[dict], progress, on_process=None, on_step=None) -> None:
    for index, action in enumerate(actions):
        check_cancelled()
        progress(action["label"])
        if on_step:
            on_step(index, "waiting" if action.get("lane") == "env" else "running")
        try:
            if action.get("lane") == "env":
                while not _env_lock.acquire(timeout=0.2):
                    check_cancelled()
                try:
                    check_cancelled()
                    if on_step:
                        on_step(index, "running")
                    _run_action(action, progress, on_process)
                finally:
                    _env_lock.release()
            else:
                _run_action(action, progress, on_process)
        except Exception:
            if on_step:
                on_step(index, "failed")
            raise
        if on_step:
            on_step(index, "succeeded")
    importlib.invalidate_caches()


class SetupService:
    """Persistent setup records. Cancellation keeps resumable downloads on disk."""

    ACTIVE = {"running", "cancelling"}

    def __init__(self, data_dir=None):
        self._lock = threading.RLock()
        self._path = Path(data_dir) / "preparations.json" if data_dir else None
        self._jobs = {}
        self._by_tool = {}
        self._processes = {}
        self._events = {}
        self._threads = {}
        self._last_save = 0
        if self._path and self._path.is_file():
            for record in json.loads(self._path.read_text(encoding="utf-8")):
                if record["status"] in self.ACTIVE:
                    record.update(status="interrupted", ready=False, message="服务已重启，可检查后继续准备")
                    for step in record.get("steps", []):
                        if step["status"] in {"running", "waiting"}:
                            step["status"] = "interrupted"
                self._jobs[record["id"]] = record
            self._save()

    def _save(self, force=True):
        if not self._path or (not force and time.monotonic() - self._last_save < 1):
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(list(self._jobs.values()), ensure_ascii=False), encoding="utf-8")
        temporary.replace(self._path)
        self._last_save = time.monotonic()

    def start(self, name, *, check=False):
        from .registry import get_tool

        tool = get_tool(name)
        status = tool.availability()
        if status.get("unsupported_reason"):
            raise ValueError(status["unsupported_reason"])
        plan = classify(status["missing"])
        verification = {"kind": "selfcheck", "tool": name, "lane": "env", "label": "校验文件并运行本地自检"}
        actions = [verification] if check else plan["automatic"]
        if not actions:
            if not plan["manual"]:
                return self.start(name, check=True)
            raise ValueError("请在页面导入所需模型：" + "；".join(item["label"] for item in plan["manual"]))
        if not check and not plan["manual"]:
            actions = [*actions, verification]
        with self._lock:
            current = self._by_tool.get(name)
            if current and self._jobs[current]["status"] in self.ACTIVE:
                return deepcopy(self._jobs[current])
            job_id = uuid4().hex[:16]
            record = {"id": job_id, "tool": name, "purpose": "check" if check else "prepare",
                      "created": time.time(), "status": "running", "message": actions[0]["label"],
                      "error": None, "ready": False, "transfer": None, "log": [],
                      "steps": [{**action, "status": "queued"} for action in actions]}
            self._jobs[job_id] = record
            self._by_tool[name] = job_id
            self._events[job_id] = threading.Event()
            self._processes[job_id] = []
            finished = [key for key, value in self._jobs.items() if value["status"] not in self.ACTIVE]
            for old in finished[:-100]:
                self._jobs.pop(old, None)
            self._save()
            snapshot = deepcopy(record)
            thread = threading.Thread(target=self._work, args=(job_id, name, actions), daemon=True)
            self._threads[job_id] = thread
        thread.start()
        return snapshot

    def get(self, job_id):
        with self._lock:
            if job_id not in self._jobs:
                raise KeyError("准备任务不存在")
            return deepcopy(self._jobs[job_id])

    def list(self):
        with self._lock:
            records = list(self._jobs.values())
            finished = [record for record in records if record["status"] not in self.ACTIVE][-50:]
            active = [record for record in records if record["status"] in self.ACTIVE]
            return deepcopy([*finished, *active])

    @staticmethod
    def _terminate(process):
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=5)
            else:
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            try:
                if os.name != "nt":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except OSError:
                pass

    def cancel(self, job_id):
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                raise KeyError("准备任务不存在")
            if record["status"] not in self.ACTIVE:
                return deepcopy(record)
            record.update(status="cancelling", message="正在取消，已下载部分会保留")
            self._events[job_id].set()
            processes = list(self._processes[job_id])
            self._save()
        for process in processes:
            self._terminate(process)
        return self.get(job_id)

    def resume(self, job_id):
        record = self.get(job_id)
        if record["status"] in self.ACTIVE:
            return record
        return self.start(record["tool"], check=record.get("purpose") == "check")

    def shutdown(self):
        for record in self.list():
            if record["status"] in self.ACTIVE:
                self.cancel(record["id"])
        for thread in list(self._threads.values()):
            thread.join(timeout=2)

    def _finish(self, job_id, *, status, message, error, ready=False):
        with self._lock:
            record = self._jobs[job_id]
            record.update(status=status, message=message, error=error, ready=ready, finished=time.time())
            for step in record["steps"]:
                if step["status"] in {"running", "waiting"}:
                    step["status"] = "cancelled" if status == "cancelled" else "failed"
                elif status == "cancelled" and step["status"] == "failed":
                    step["status"] = "cancelled"
            if self._by_tool.get(record["tool"]) == job_id:
                self._by_tool.pop(record["tool"], None)
            self._save()
            self._processes.pop(job_id, None)
            self._events.pop(job_id, None)
            self._threads.pop(job_id, None)

    def _work(self, job_id, name, actions):
        def progress(message):
            check_cancelled()
            with self._lock:
                record = self._jobs[job_id]
                record["message"] = message
                if not record["log"] or record["log"][-1]["message"] != message:
                    record["log"].append({"time": time.time(), "message": message})
                    del record["log"][:-80]
                self._save(force=False)

        def on_step(index, status):
            with self._lock:
                self._jobs[job_id]["steps"][index]["status"] = status
                self._jobs[job_id]["transfer"] = None
                self._save()

        def on_process(process):
            with self._lock:
                self._processes[job_id].append(process)
                cancelled = self._events[job_id].is_set()
            if cancelled:
                self._terminate(process)
                raise PreparationCancelled("准备已取消")

        def on_transfer(value):
            with self._lock:
                self._jobs[job_id]["transfer"] = value
                self._save(force=False)

        try:
            with preparing(self._events[job_id], on_transfer):
                execute(actions, progress, on_process, on_step)
                from .registry import get_tool

                remaining = classify(get_tool(name).availability()["missing"])
                check_cancelled()
        except Exception as error:
            cancelled = self._events[job_id].is_set() or isinstance(error, PreparationCancelled)
            self._finish(job_id, status="cancelled" if cancelled else "failed", message="准备已取消，已完成部分会保留" if cancelled else str(error), error=None if cancelled else str(error))
            return
        ready = not remaining["automatic"] and not remaining["manual"]
        message = "仍有准备项未完成，请查看剩余步骤。"
        if ready:
            message = "自检通过，可以开始处理。" if actions[-1]["kind"] == "selfcheck" else "准备完成，可运行自检确认。"
        self._finish(job_id, status="succeeded", message=message, error=None, ready=ready)
