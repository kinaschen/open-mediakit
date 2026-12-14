"""Small-only, offline video depth extraction in a disposable GPU process."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time
from dataclasses import dataclass

from .media_tools import _stop_process_tree, probe_video_reference_info

UPSTREAM_REVISION = "4f5ae23172ba60fd7bc11ef671cca678842c7072"
ARCHIVE_SHA256 = "c6b168840ef9c3bea586eb60cda474d01b840843cc68dee58eee36e11ab6c087"
WEIGHTS_REVISION = "256875362cff76724b920335dfb4b29dd611f66e"
WEIGHTS_SHA256 = "13379300b739e659f076a59d52e9801bd8d38c541a7e71f73bbca4dcfb013609"
PERSON_WEIGHTS = "deeplabv3_mobilenet_v3_large-fc3c493d.pth"
PERSON_SHA256 = "fc3c493d68e89cc31ef488c803d5d7dd2f3190fb570598faa49fef69be8e5e70"
MAX_DURATION = 30
MAX_FRAMES = 900
MAX_RESOLUTION = 768
INPUT_SIZES = (392, 518)
COLOR_MODES = ("grayscale", "color")


class VideoDepthError(RuntimeError):
    pass


@dataclass(frozen=True)
class VideoDepthResult:
    output_path: Path
    frame_count: int
    device: str
    width: int
    height: int
    fps: float
    input_size: int
    peak_vram_mib: float = 0


def model_root() -> Path:
    from .models import model_directory

    return model_directory() / "video-depth-small"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def availability() -> tuple[bool, str | None]:
    from .prepare import EXTRA_PARTS, package_ready

    if any(not package_ready(name) for name in EXTRA_PARTS["video-depth"]):
        return False, "未安装深度提取依赖，请安装 video-depth 可选依赖"
    if not source_ready():
        return False, "未准备 Small 深度模型，请运行 mediakit-setup-video-depth --download"
    return True, None


def source_ready() -> bool:
    root = model_root()
    try:
        manifest = json.loads((root / "manifest.json").read_text())
        if (manifest.get("revision") != UPSTREAM_REVISION
                or manifest.get("weights_sha256") != WEIGHTS_SHA256
                or not (root / "upstream/video_depth_anything/video_depth.py").is_file()
                or not (root / "video_depth_anything_vits.pth").is_file()):
            raise ValueError("未准备模型")
        source_files(root, manifest)
    except (OSError, ValueError, AttributeError, TypeError, VideoDepthError):
        return False
    return True


def source_files(root, manifest):
    """Validate the manifest before following paths or importing prepared code."""
    hashes = manifest.get("source_sha256")
    required = {"video_depth_anything/video_depth.py", "utils/util.py", "LICENSE"}
    if not isinstance(hashes, dict) or not required.issubset(hashes):
        raise VideoDepthError("深度源码清单不完整，请重新准备模型")
    upstream = (root / "upstream").resolve()
    files = []
    for name, digest in hashes.items():
        path = (upstream / name).resolve()
        if (not path.is_relative_to(upstream) or not path.is_file()
                or not isinstance(digest, str) or len(digest) != 64):
            raise VideoDepthError("深度源码清单无效，请重新准备模型")
        files.append((path, digest))
    recorded = {path for path, _ in files}
    if any(path.resolve() not in recorded for path in upstream.rglob("*.py")):
        raise VideoDepthError("深度源码存在未校验文件，请重新准备模型")
    return files


def validate_video(source: Path) -> dict:
    info = probe_video_reference_info(source)
    duration, fps = float(info["duration"]), float(info["fps"])
    width, height = int(info["width"]), int(info["height"])
    if (not math.isfinite(duration) or not 0 < duration <= MAX_DURATION
            or not math.isfinite(fps) or not 0 < fps <= 30
            or min(width, height) <= 0 or width * height > 3840 * 2160):
        raise VideoDepthError("深度提取支持 30 秒以内、不超过 4K 和 30fps 的视频，请先剪辑或降帧")
    return info


def extract_video_depth(source, destination, *, input_size=518, device="cuda",
                        color_mode="grayscale", enhance_contrast=False, person_only=False,
                        cancellation=None, on_progress=None) -> VideoDepthResult:
    source, destination = Path(source).expanduser().resolve(), Path(destination).expanduser().resolve()
    if not source.is_file() or source == destination or destination.exists():
        raise VideoDepthError("输入视频不存在或输出路径已存在，不能覆盖原文件")
    if input_size not in INPUT_SIZES or device not in {"cuda", "cpu"}:
        raise VideoDepthError("推理尺寸只支持 392/518，设备只支持 cuda/cpu")
    if color_mode not in COLOR_MODES or not isinstance(enhance_contrast, bool):
        raise VideoDepthError("请选择黑白或彩色，增强对比度须为布尔值")
    if not isinstance(person_only, bool):
        raise VideoDepthError("仅保留人物须为布尔值")
    if person_only and not (model_root() / PERSON_WEIGHTS).is_file():
        raise VideoDepthError("未准备人物分割权重，请运行 mediakit-setup-video-depth --download --with-person")
    validate_video(source)
    available, reason = availability()
    if not available:
        raise VideoDepthError(reason)
    destination.parent.mkdir(parents=True, exist_ok=True)
    process = None
    completed = False
    started = time.monotonic()
    try:
        if cancellation:
            cancellation.raise_if_cancelled()
        with tempfile.TemporaryDirectory(prefix="video-depth-", dir=destination.parent) as work:
            status_path = Path(work) / "status.json"
            from .managed_runtimes import inference_python
            from .configuration import worker_environment

            command = [inference_python(), "-m", "open_mediakit.video_depth_worker",
                       str(source), str(destination), "--root", str(model_root()),
                       "--input-size", str(input_size), "--device", device,
                       "--color-mode", color_mode, "--status", str(status_path)]
            if person_only:
                command.append("--person-only")
            if enhance_contrast:
                command.append("--enhance-contrast")
            with (Path(work) / "worker.log").open("wb") as log:
                options = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                           else {"start_new_session": os.getenv("OPEN_MEDIAKIT_WORKER") != "1"})
                process = subprocess.Popen(command, stdout=log, stderr=log,
                                           env={**os.environ, **worker_environment()}, **options)
                last_status = None
                while True:
                    if cancellation:
                        cancellation.raise_if_cancelled()
                    if time.monotonic() - started > 1800:
                        raise VideoDepthError("深度提取超过 30 分钟，请缩短视频或选择 392 推理尺寸")
                    try:
                        status = json.loads(status_path.read_text())
                    except (OSError, ValueError):
                        status = {}
                    if status != last_status and on_progress and "progress" in status:
                        on_progress(status)
                        last_status = status
                    if process.poll() is not None:
                        # Re-read after exit; the worker may have just written its final status.
                        try:
                            status = json.loads(status_path.read_text())
                        except (OSError, ValueError):
                            status = {}
                        break
                    time.sleep(.25)
            if process.returncode or not status.get("result") or not destination.is_file():
                raise VideoDepthError(status.get("error") or "深度提取子进程异常退出，请检查 CUDA、显存与依赖")
            if cancellation:
                cancellation.raise_if_cancelled()
            result = VideoDepthResult(destination, **status["result"])
            completed = True
            return result
    except OSError as error:
        raise VideoDepthError("无法启动深度提取进程或写入成片") from error
    finally:
        if process is not None and process.poll() is None:
            _stop_process_tree(process)
            process.wait()
        if not completed:
            destination.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="离线提取 Small 相对深度视频（默认 CUDA）")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--input-size", type=int, choices=INPUT_SIZES, default=518)
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    parser.add_argument("--color-mode", choices=COLOR_MODES, default="grayscale")
    parser.add_argument("--enhance-contrast", action="store_true")
    parser.add_argument("--person-only", action="store_true", help="保留人物深度，将背景置黑")
    args = parser.parse_args()
    started = time.monotonic()
    try:
        result = extract_video_depth(args.source, args.output, input_size=args.input_size,
                                     device=args.device, color_mode=args.color_mode, person_only=args.person_only,
                                     enhance_contrast=args.enhance_contrast, on_progress=lambda s: print(
                                         json.dumps(s, ensure_ascii=False), flush=True))
    except (VideoDepthError, KeyboardInterrupt) as error:
        parser.exit(1, f"深度提取未完成：{error}\n")
    print(json.dumps({**result.__dict__, "output_path": str(result.output_path),
                      "elapsed_seconds": round(time.monotonic() - started, 2)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
