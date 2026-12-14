"""Resize images while preserving aspect ratio and transparency."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping

import cv2
import numpy as np

from .paths import input_file, output_file


def compression_dimensions(width: int, height: int, parameters: Mapping[str, Any]) -> tuple[int, int]:
    if min(width, height) <= 0:
        raise ValueError("图片尺寸必须为正数")
    mode = str(parameters.get("mode", "scale"))
    if mode == "scale":
        scale = float(parameters.get("scale", 0.5))
        if not math.isfinite(scale) or not 0 < scale <= 1:
            raise ValueError("缩放比例应大于 0 且不超过 1")
    elif mode == "longest_edge":
        edge = float(parameters.get("longest_edge", 2048))
        if not math.isfinite(edge) or edge < 1 or not edge.is_integer():
            raise ValueError("最长边应为正整数像素")
        scale = min(1.0, edge / max(width, height))
    else:
        raise ValueError("不支持的图片压缩方式")
    return max(1, int(width * scale + 0.5)), max(1, int(height * scale + 0.5))


def compress_image(input_path, output_path, *, scale=0.5, longest_edge=None) -> dict:
    source = input_file(input_path)
    raw = np.fromfile(source, dtype=np.uint8)
    flags = cv2.IMREAD_COLOR if raw[:2].tobytes() == b"\xff\xd8" else cv2.IMREAD_UNCHANGED
    image = cv2.imdecode(raw, flags)
    if image is None:
        raise ValueError("无法读取图片，请使用 PNG、JPEG 或 WebP")
    height, width = image.shape[:2]
    parameters = ({"mode": "longest_edge", "longest_edge": longest_edge}
                  if longest_edge is not None else {"mode": "scale", "scale": scale})
    size = compression_dimensions(width, height, parameters)
    suffix = Path(output_path).suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise ValueError("输出格式须为 PNG、JPEG 或 WebP")
    if image.ndim == 3 and image.shape[2] == 4 and suffix in {".jpg", ".jpeg"}:
        raise ValueError("透明图片请输出 PNG 或 WebP")
    if size != (width, height):
        image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    options = {".png": [cv2.IMWRITE_PNG_COMPRESSION, 9],
               ".webp": [cv2.IMWRITE_WEBP_QUALITY, 90]}.get(suffix, [cv2.IMWRITE_JPEG_QUALITY, 90])
    with output_file(output_path, sources=[source]) as temporary:
        success, encoded = cv2.imencode(suffix, image, options)
        if not success:
            raise RuntimeError("图片压缩编码失败")
        encoded.tofile(temporary)
    return {"output_path": str(Path(output_path).resolve()), "width": size[0], "height": size[1],
            "original_width": width, "original_height": height}
