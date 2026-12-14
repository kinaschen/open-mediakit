"""Python image transforms and exports; no browser or network is required."""
from __future__ import annotations

from io import BytesIO
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageOps

from .paths import input_file, output_file


def _positive_integer(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label}须为正整数")
    return value


def _encode(image, extension, quality):
    buffer = BytesIO()
    if extension in {".jpg", ".jpeg"}:
        # Match an explicit white background when exporting transparency to JPEG.
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        background.save(buffer, format="JPEG", quality=quality, optimize=True)
    elif extension == ".webp":
        image.save(buffer, format="WEBP", quality=quality, method=6)
    else:
        image.save(buffer, format="PNG", compress_level=9)
    return buffer.getvalue()


def _encoded_with_limit(image, extension, quality, max_bytes):
    result = _encode(image, extension, quality)
    if max_bytes is None or len(result) <= max_bytes:
        return result, quality
    if extension == ".png":
        raise ValueError("PNG 编码超过字节上限，请缩小图片或改用 JPEG / WebP")
    smallest_quality = min(35, quality)
    smallest = _encode(image, extension, smallest_quality)
    if len(smallest) > max_bytes:
        raise ValueError("在允许的编码质量内无法满足字节上限，请缩小图片")
    low, high = smallest_quality, quality
    result, selected = smallest, smallest_quality
    while high - low > 1:
        candidate_quality = (low + high) // 2
        candidate = _encode(image, extension, candidate_quality)
        if len(candidate) <= max_bytes:
            low, result, selected = candidate_quality, candidate, candidate_quality
        else:
            high = candidate_quality
    return result, selected


def edit_image(input_path, output_path, *, rotation=0, flip_horizontal=False, flip_vertical=False,
               brightness=0, contrast=0, saturation=0, crop=None, lasso=None,
               longest_edge=None, max_width=None, max_height=None, quality=92, max_bytes=None):
    """Orient, mirror, rotate clockwise, adjust, select, resize and encode an image.

    Crop (x, y, width, height) and lasso points refer to the transformed image.
    Color edits operate in 8-bit sRGB-style channel values, preserving alpha.
    A byte cap is strict: no output is written when it cannot be met.
    """
    source = input_file(input_path)
    extension = Path(output_path).suffix.lower()
    if extension not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("输出格式须为 PNG、JPEG 或 WebP")
    if not isinstance(rotation, (int, float)) or not math.isfinite(rotation) or rotation % 90:
        raise ValueError("旋转角度须为 90 的整数倍")
    for value in (brightness, contrast, saturation):
        if not math.isfinite(value) or not -100 <= value <= 100:
            raise ValueError("调整值须为 -100 到 100 的有限数值")
    if crop is not None and lasso is not None:
        raise ValueError("矩形裁剪和套索裁剪互斥")
    _positive_integer(quality, "质量")
    if quality > 100:
        raise ValueError("质量不能超过 100")
    if max_bytes is not None:
        _positive_integer(max_bytes, "字节上限")
    for value in (longest_edge, max_width, max_height):
        if value is not None:
            _positive_integer(value, "尺寸上限")
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGBA")
    if flip_horizontal:
        image = ImageOps.mirror(image)
    if flip_vertical:
        image = ImageOps.flip(image)
    angle = int(rotation % 360)
    if angle:
        image = image.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                                 270: Image.Transpose.ROTATE_90}[angle])
    if any(value != 0 for value in (brightness, contrast, saturation)):
        values = np.asarray(image).copy()
        rgb = values[..., :3].astype(np.float32)
        rgb = np.clip(rgb * (1 + brightness / 100), 0, 255)
        rgb = np.clip((rgb - 127.5) * (1 + contrast / 100) + 127.5, 0, 255)
        luminance = rgb @ np.array([0.213, 0.715, 0.072], dtype=np.float32)
        rgb = luminance[..., None] + (rgb - luminance[..., None]) * (1 + saturation / 100)
        values[..., :3] = np.rint(np.clip(rgb, 0, 255)).astype(np.uint8)
        image = Image.fromarray(values)
    if crop is not None:
        if len(crop) != 4 or not all(isinstance(v, int) and not isinstance(v, bool) for v in crop):
            raise ValueError("矩形须为整数 X Y WIDTH HEIGHT")
        x, y, width, height = crop
        if min(x, y) < 0 or min(width, height) < 1 or x + width > image.width or y + height > image.height:
            raise ValueError("矩形超出变换后的图片范围")
        image = image.crop((x, y, x + width, y + height))
    if lasso is not None:
        if len(lasso) < 3 or not all(len(p) == 2 and all(math.isfinite(v) for v in p) for p in lasso):
            raise ValueError("套索至少需要三个有效的 X Y 坐标点")
        if any(not (0 <= x <= image.width and 0 <= y <= image.height) for x, y in lasso):
            raise ValueError("套索超出变换后的图片范围")
        left, top = math.floor(min(p[0] for p in lasso)), math.floor(min(p[1] for p in lasso))
        right, bottom = math.ceil(max(p[0] for p in lasso)), math.ceil(max(p[1] for p in lasso))
        area = abs(sum(lasso[i][0] * lasso[(i + 1) % len(lasso)][1]
                       - lasso[(i + 1) % len(lasso)][0] * lasso[i][1] for i in range(len(lasso))))
        if right <= left or bottom <= top or area < 1:
            raise ValueError("套索区域面积太小或退化为线段")
        mask = Image.new("L", image.size, 0)
        ImageDraw.Draw(mask).polygon([tuple(p) for p in lasso], fill=255)
        image.putalpha(ImageChops.multiply(image.getchannel("A"), mask))
        image = image.crop((left, top, right, bottom))
    ratio = 1.0
    if longest_edge is not None:
        ratio = min(ratio, longest_edge / max(image.size))
    if max_width is not None:
        ratio = min(ratio, max_width / image.width)
    if max_height is not None:
        ratio = min(ratio, max_height / image.height)
    if ratio < 1:
        size = (max(1, math.floor(image.width * ratio)), max(1, math.floor(image.height * ratio)))
        image = image.resize(size, Image.Resampling.LANCZOS)
    data, selected_quality = _encoded_with_limit(image, extension, quality, max_bytes)
    with output_file(output_path, sources=[source]) as temporary:
        temporary.write_bytes(data)
    return {"output_path": str(Path(output_path).resolve()), "width": image.width,
            "height": image.height, "size_bytes": len(data),
            "quality": selected_quality if extension != ".png" else None}


def export_image(input_path, output_path, **options):
    """Convert format or export within dimensions and an actual byte cap."""
    return edit_image(input_path, output_path, **options)
