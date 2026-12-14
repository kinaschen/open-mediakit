"""Offline video enhancement with bounded memory and standard SDR output."""
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2

from .media_tools import probe_video_reference_info
from .raw_video import close_raw_video_writer, start_raw_video_writer
from .realesrgan_lite.engine import LocalUpscaler, UpscaleError


@dataclass(frozen=True)
class LocalUpscaleResult:
    output_path: Path
    frame_count: int
    device: str
    width: int
    height: int


def output_size(width, height, resolution):
    if resolution not in {"720p", "1080p"}:
        raise UpscaleError("本地超清目标分辨率只支持 720p 或 1080p")
    if min(width, height) <= 0:
        raise UpscaleError("输入视频尺寸无效")
    scale = int(resolution[:-1]) / min(width, height)
    result = tuple(max(2, round(side * scale / 2) * 2) for side in (width, height))
    if max(result) > 4096:
        raise UpscaleError("视频比例过宽或过长，目标长边不能超过 4096px")
    return result


def upscale_video(source, destination, *, target_resolution="1080p", enhance_style="natural",
                  device="auto", cancellation=None, on_progress=None):
    source, destination = Path(source).expanduser().resolve(), Path(destination).expanduser().resolve()
    if not source.is_file() or source == destination or destination.exists():
        raise UpscaleError("输入视频不存在或输出路径已存在，不能覆盖原文件")
    if enhance_style not in {"natural", "hd"}:
        raise UpscaleError("增强风格只支持 natural 或 hd")
    info = probe_video_reference_info(source)
    duration = float(info["duration"])
    fps = float(info["fps"])
    width, height = int(info["width"]), int(info["height"])
    if (not math.isfinite(duration) or not 0 < duration <= 120 or width * height > 2073600
            or not math.isfinite(fps) or not 0 < fps <= 60):
        raise UpscaleError("本地超清支持 2 分钟以内、不超过 207 万像素和 60fps 的视频")
    capture = cv2.VideoCapture(str(source))
    process = None
    enhancer = None
    completed = False
    processed = 0
    try:
        if not capture.isOpened():
            raise UpscaleError("无法解码输入视频")
        # OpenCV applies display rotation; use decoded dimensions for portrait clips.
        width, height = round(capture.get(cv2.CAP_PROP_FRAME_WIDTH)), round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        size = output_size(width, height, target_resolution)
        total = round(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if cancellation:
            cancellation.raise_if_cancelled()
        enhancer = LocalUpscaler(device=device)
        destination.parent.mkdir(parents=True, exist_ok=True)
        process = start_raw_video_writer(source, destination, *size, fps)
        while True:
            if cancellation:
                cancellation.raise_if_cancelled()
            ok, frame = capture.read()
            if not ok:
                break
            enhanced = enhancer.enhance(frame, size, style=enhance_style, cancellation=cancellation)
            if process.stdin is None:
                raise UpscaleError("视频编码管道不可用")
            process.stdin.write(enhanced.tobytes())
            processed += 1
            if on_progress:
                on_progress(processed, total)
        code, stderr = close_raw_video_writer(process)
        if code or not processed or (total > 0 and processed != total):
            raise UpscaleError(f"本地超清输出不完整：{stderr.strip()[-500:]}")
        completed = True
        return LocalUpscaleResult(destination, processed, str(enhancer.device), *size)
    except (BrokenPipeError, OSError) as error:
        raise UpscaleError("本地超清视频读取或编码失败") from error
    finally:
        capture.release()
        if process is not None and not completed:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process.stdin and not process.stdin.closed:
                try:
                    process.stdin.close()
                except BrokenPipeError:
                    pass
            if process.stderr:
                process.stderr.close()
        if not completed:
            destination.unlink(missing_ok=True)
        if enhancer:
            enhancer.close()
