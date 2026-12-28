from __future__ import annotations

import argparse
import hashlib
import math
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .regions import parse_region
from .models import model_file


MODEL_URL = (
    "https://github.com/enesmsahin/simple-lama-inpainting/releases/download/v0.1.0/big-lama.pt"
)
MODEL_SHA256 = "7ba7aa7ac37a4d41fdbbeba3a2af7ead18058552997e3a3cd1a3b2210c9e6b4c"


class ImageWatermarkError(RuntimeError):
    """图片去水印失败。"""


@dataclass(frozen=True)
class ImageWatermarkResult:
    output_path: Path
    region: tuple[float, float, float, float]


def model_path() -> Path:
    return model_file("big-lama.pt")


def install_model() -> Path:
    """仅安装命令联网下载；业务任务只读取已经准备好的本地权重。"""
    path = model_path()
    if path.is_file():
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == MODEL_SHA256:
                return path
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as target:
            temporary = Path(target.name)
        from .downloads import download

        download(MODEL_URL, temporary, lambda message: None, maximum=205803670)
        with temporary.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != MODEL_SHA256:
                raise ImageWatermarkError("图片修复模型校验失败，请重新下载")
        temporary.replace(path)
    except OSError as error:
        raise ImageWatermarkError(f"图片修复模型下载失败：{error}") from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def region_bounds(
    width: int, height: int, region: tuple[float, float, float, float],
) -> tuple[int, int, int, int]:
    top, bottom, left, right = region
    if not all(math.isfinite(value) for value in region) or not (
        0 <= top < bottom <= 1 and 0 <= left < right <= 1
    ):
        raise ValueError("选区比例必须在 0~1，且起点小于终点")
    x1, y1 = math.floor(left * width), math.floor(top * height)
    x2, y2 = math.ceil(right * width), math.ceil(bottom * height)
    if x2 - x1 < 2 or y2 - y1 < 2:
        raise ValueError("去水印选区太小，请重新框选")
    if (x2 - x1) * (y2 - y1) > width * height * 0.5:
        raise ValueError("去水印选区不能超过图片面积的一半，请缩小到水印附近")
    return x1, y1, x2, y2


def inpaint_crop(image: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """优先使用 CUDA 运行 LaMa；最大 768px 上下文，避免大图耗尽工作进程内存。"""
    path = model_path()
    if not path.is_file():
        raise ImageWatermarkError("缺少图片修复模型，请先运行 mediakit-image-inpaint --download-model")
    try:
        import torch
    except ImportError as error:
        raise ImageWatermarkError("缺少 PyTorch，请安装 image-inpaint 可选依赖") from error
    height, width = image.shape[:2]
    scale = min(1.0, 768 / max(height, width))
    working_width, working_height = max(8, round(width * scale)), max(8, round(height * scale))
    working = cv2.resize(image, (working_width, working_height), interpolation=cv2.INTER_AREA)
    working_mask = cv2.resize(mask, (working_width, working_height), interpolation=cv2.INTER_AREA)
    padding = ((0, -working_height % 8), (0, -working_width % 8))
    rgb = np.pad(working[..., ::-1], (*padding, (0, 0)), mode="symmetric")
    padded_mask = np.pad(working_mask, padding, mode="symmetric")
    tensor = torch.from_numpy(rgb.astype(np.float32).transpose(2, 0, 1)[None] / 255)
    mask_tensor = torch.from_numpy((padded_mask[None, None] > 0).astype(np.float32))
    try:
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = torch.jit.load(str(path), map_location=device).eval()
        tensor, mask_tensor = tensor.to(device), mask_tensor.to(device)
        with torch.inference_mode():
            prediction = model(tensor, mask_tensor)[0].permute(1, 2, 0).cpu().numpy()
    except (RuntimeError, ValueError, OSError) as error:
        raise ImageWatermarkError(f"图片去水印失败：{error}") from error
    restored = np.clip(prediction[:working_height, :working_width] * 255, 0, 255).astype(np.uint8)
    return cv2.resize(restored[..., ::-1], (width, height), interpolation=cv2.INTER_CUBIC)


def remove_image_watermark(
    input_path: Path,
    output_path: Path,
    *,
    region: tuple[float, float, float, float],
) -> ImageWatermarkResult:
    source, destination = input_path.expanduser().resolve(), output_path.expanduser().resolve()
    if source == destination:
        raise ImageWatermarkError("输出图片不能覆盖输入图片")
    if destination.exists():
        raise ImageWatermarkError(f"输出文件已存在：{destination}")
    if destination.suffix.lower() != ".png":
        raise ImageWatermarkError("去水印输出请使用 PNG 格式")
    try:
        raw = np.fromfile(source, np.uint8)
        flags = cv2.IMREAD_COLOR if raw[:2].tobytes() == b"\xff\xd8" else cv2.IMREAD_UNCHANGED
        image = cv2.imdecode(raw, flags)
    except (OSError, cv2.error) as error:
        raise ImageWatermarkError("无法读取图片，请使用 PNG、JPG 或 WebP") from error
    if image is None:
        raise ImageWatermarkError("无法读取图片，请使用 PNG、JPG 或 WebP")
    height, width = image.shape[:2]
    x1, y1, x2, y2 = region_bounds(width, height, region)
    # 小水印也保留足够上下文，用周围的发丝、衣物或背景推断缺失内容。
    padding = max(96, x2 - x1, y2 - y1)
    left, top = max(0, x1 - padding), max(0, y1 - padding)
    right, bottom = min(width, x2 + padding), min(height, y2 + padding)
    crop = image[top:bottom, left:right]
    maximum = np.iinfo(image.dtype).max
    working = np.rint(crop.astype(np.float32) * (255 / maximum)).astype(np.uint8)
    if working.ndim == 2:
        working = cv2.cvtColor(working, cv2.COLOR_GRAY2BGR)
    else:
        working = working[..., :3]
    mask = np.zeros(crop.shape[:2], np.uint8)
    mask[y1 - top : y2 - top, x1 - left : x2 - left] = 255
    restored = inpaint_crop(working, mask)
    if image.ndim == 2:
        restored = cv2.cvtColor(restored, cv2.COLOR_BGR2GRAY)
    restored = np.rint(restored.astype(np.float32) * (maximum / 255)).astype(image.dtype)
    output = image.copy()
    replacement = restored[y1 - top : y2 - top, x1 - left : x2 - left]
    if image.ndim == 3 and image.shape[2] == 4:
        output[y1:y2, x1:x2, :3] = replacement
    else:
        output[y1:y2, x1:x2] = replacement
    # PNG 避免重新编码改变选区外的头发、脸和背景。
    try:
        success, encoded = cv2.imencode(".png", output)
        if not success:
            raise ImageWatermarkError("图片编码失败")
        destination.parent.mkdir(parents=True, exist_ok=True)
        encoded.tofile(destination)
    except (OSError, cv2.error) as error:
        raise ImageWatermarkError(f"无法保存图片：{error}") from error
    return ImageWatermarkResult(destination, region)


def main() -> None:
    parser = argparse.ArgumentParser(description="框选图片水印，使用本地 LaMa 修复并输出 PNG。")
    parser.add_argument("input", type=Path, nargs="?")
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument("--region", type=parse_region, help="TOP:BOTTOM:LEFT:RIGHT，均为 0~1 比例")
    parser.add_argument("--download-model", action="store_true", help="下载并校验本地图片修复模型")
    args = parser.parse_args()
    try:
        if args.download_model:
            print(f"图片修复模型已准备：{install_model()}")
            return
        if not args.input or not args.output or not args.region:
            parser.error("需提供 input、--output 和 --region")
        result = remove_image_watermark(args.input, args.output, region=args.region)
    except (ImageWatermarkError, ValueError) as error:
        raise SystemExit(f"图片去水印失败：{error}") from error
    print(f"去水印图片：{result.output_path}")


if __name__ == "__main__":
    main()
