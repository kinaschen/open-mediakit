from __future__ import annotations

import argparse
import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .regions import parse_region
from .raw_video import close_raw_video_writer, start_raw_video_writer
from .sttn_lite import STTNLite, STTNLiteError


from .models import model_file

DEFAULT_MODEL_PATH = model_file("infer_model.pth")
DEVICES = ("auto", "mps", "cuda", "cpu")
REGION_FEATHER = 4


class SubtitleRemovalError(RuntimeError):
    """硬字幕擦除失败。"""


@dataclass(frozen=True)
class SubtitleRemovalResult:
    input_path: Path
    output_path: Path
    frame_count: int
    device: str
    region: tuple[float, float, float, float]


def crop_bounds(
    width: int,
    height: int,
    region: tuple[float, float, float, float],
) -> tuple[int, int]:
    selected_top = round(height * region[0])
    selected_bottom = round(height * region[1])
    # Keep the usual STTN strip for small selections, but never truncate a tall
    # selection or its feathered edges (especially on portrait videos).
    crop_height = min(
        height,
        max(1, round(width * 3 / 16), selected_bottom - selected_top + 2 * REGION_FEATHER),
    )
    center = (selected_top + selected_bottom) // 2
    top = max(0, min(height - crop_height, center - crop_height // 2))
    return top, top + crop_height


def region_alpha(
    width: int,
    height: int,
    region: tuple[float, float, float, float],
    feather: int = REGION_FEATHER,
) -> np.ndarray:
    top, bottom, left, right = region
    mask = np.zeros((height, width), dtype=np.uint8)
    y1, y2 = round(height * top), round(height * bottom)
    x1, x2 = round(width * left), round(width * right)
    cv2.rectangle(mask, (x1, y1), (max(x1, x2 - 1), max(y1, y2 - 1)), 255, -1)
    if feather > 0:
        kernel = feather * 2 + 1
        mask = cv2.GaussianBlur(mask, (kernel, kernel), 0)
    return mask.astype(np.float32)[:, :, None] / 255


def composite_crop(
    frame: np.ndarray,
    clean_crop: np.ndarray,
    crop_top: int,
    crop_bottom: int,
    alpha: np.ndarray,
) -> np.ndarray:
    output = frame.copy()
    width = frame.shape[1]
    restored = cv2.resize(clean_crop, (width, crop_bottom - crop_top))
    crop_alpha = alpha[crop_top:crop_bottom]
    original = output[crop_top:crop_bottom].astype(np.float32)
    blended = restored.astype(np.float32) * crop_alpha + original * (1 - crop_alpha)
    output[crop_top:crop_bottom] = np.clip(blended, 0, 255).astype(np.uint8)
    return output


def remove_hard_subtitles(
    input_path: Path,
    output_path: Path,
    *,
    region: tuple[float, float, float, float] = (0.68, 0.76, 0.04, 0.96),
    model_path: Path = DEFAULT_MODEL_PATH,
    device: str = "auto",
    chunk_size: int = 20,
    cancellation=None,
    on_progress=None,
) -> SubtitleRemovalResult:
    source = input_path.expanduser().resolve()
    destination = output_path.expanduser().resolve()
    if not source.is_file():
        raise SubtitleRemovalError(f"输入视频不存在：{source}")
    if source == destination:
        raise SubtitleRemovalError("输出路径不能覆盖输入视频")
    if destination.exists():
        raise SubtitleRemovalError(f"输出文件已存在：{destination}")
    if not 6 <= chunk_size <= 50:
        raise SubtitleRemovalError("chunk_size 必须在 6~50")

    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        raise SubtitleRemovalError(f"无法读取视频：{source}")
    width = round(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = float(capture.get(cv2.CAP_PROP_FPS))
    total = round(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    if width <= 0 or height <= 0 or fps <= 0:
        capture.release()
        raise SubtitleRemovalError("无法读取视频尺寸或帧率")

    try:
        inpainter = STTNLite(model_path, device=device)
    except STTNLiteError as error:
        capture.release()
        raise SubtitleRemovalError(str(error)) from error
    destination.parent.mkdir(parents=True, exist_ok=True)
    process = start_raw_video_writer(source, destination, width, height, fps)
    crop_top, crop_bottom = crop_bounds(width, height, region)
    alpha = region_alpha(width, height, region)
    processed = 0
    completed = False
    try:
        while True:
            if cancellation is not None:
                cancellation.raise_if_cancelled()
            frames: list[np.ndarray] = []
            for _ in range(chunk_size):
                ok, frame = capture.read()
                if not ok:
                    break
                frames.append(frame)
            if not frames:
                break
            crops = [frame[crop_top:crop_bottom] for frame in frames]
            try:
                cleaned_crops = inpainter.inpaint_crop(crops)
            except STTNLiteError as error:
                if "out of memory" not in str(error).lower() or len(crops) <= 1:
                    raise
                cleaned_crops = []
                retry_size = max(1, len(crops) // 2)
                for start in range(0, len(crops), retry_size):
                    if cancellation is not None:
                        cancellation.raise_if_cancelled()
                    cleaned_crops.extend(
                        inpainter.inpaint_crop(crops[start : start + retry_size])
                    )
            if len(cleaned_crops) != len(frames):
                raise SubtitleRemovalError("STTN 返回的帧数与输入不一致")
            for frame, clean_crop in zip(frames, cleaned_crops):
                output = composite_crop(
                    frame, clean_crop, crop_top, crop_bottom, alpha
                )
                if process.stdin is None:
                    raise SubtitleRemovalError("FFmpeg 输入管道不可用")
                process.stdin.write(output.tobytes())
                processed += 1
            if on_progress:
                on_progress(processed, total)
        return_code, stderr = close_raw_video_writer(process)
        if return_code != 0:
            raise SubtitleRemovalError(f"FFmpeg 输出失败：\n{stderr.strip()}")
        if processed == 0:
            raise SubtitleRemovalError("输入视频没有可处理的画面帧")
        completed = True
    except (BrokenPipeError, OSError, STTNLiteError) as error:
        raise SubtitleRemovalError(str(error)) from error
    finally:
        capture.release()
        if not completed:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process.stdin is not None and not process.stdin.closed:
                try:
                    process.stdin.close()
                except BrokenPipeError:
                    pass
            if process.stderr is not None:
                process.stderr.close()
            destination.unlink(missing_ok=True)
    return SubtitleRemovalResult(
        source, destination, processed, str(inpainter.device), region
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="STTN Lite 硬字幕时序擦除工具。"
    )
    parser.add_argument("input", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument(
        "--region",
        type=parse_region,
        default=(0.68, 0.76, 0.04, 0.96),
        help="TOP:BOTTOM[:LEFT:RIGHT]，均为 0~1 比例",
    )
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--device", choices=DEVICES, default="auto")
    parser.add_argument("--chunk-size", type=int, default=20)
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    try:
        result = remove_hard_subtitles(
            args.input,
            args.output,
            region=args.region,
            model_path=args.model,
            device=args.device,
            chunk_size=args.chunk_size,
        )
    except SubtitleRemovalError as error:
        raise SystemExit(f"字幕擦除失败：{error}") from error
    print(f"擦除结果：{result.output_path}")
    print(f"处理帧数：{result.frame_count}")
    print(f"推理设备：{result.device}")
