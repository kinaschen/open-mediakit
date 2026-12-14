from __future__ import annotations
import math
from pathlib import Path
from typing import Any, Sequence
import cv2
import numpy as np

def _fit_frame(image: np.ndarray, width: int, height: int) -> np.ndarray:
    canvas = np.full((height, width, 3), 22, dtype=np.uint8)
    source_height, source_width = image.shape[:2]
    scale = min(width / source_width, height / source_height)
    resized = cv2.resize(
        image,
        (max(1, round(source_width * scale)), max(1, round(source_height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    y = (height - resized.shape[0]) // 2
    x = (width - resized.shape[1]) // 2
    canvas[y : y + resized.shape[0], x : x + resized.shape[1]] = resized
    return canvas

def _time_label(seconds: float) -> str:
    total = max(0.0, float(seconds))
    minutes = int(total // 60)
    remainder = total % 60
    return f"{minutes:02d}:{remainder:05.2f}"

def create_storyboard(
    scenes: Sequence[dict[str, Any]],
    output_path: Path,
    *,
    columns: int = 4,
) -> Path:
    if not scenes:
        raise ValueError("没有可生成故事板的镜头")
    tile_width, image_height, label_height = 360, 203, 42
    columns = max(1, min(columns, len(scenes)))
    rows = math.ceil(len(scenes) / columns)
    board = np.full((rows * (image_height + label_height), columns * tile_width, 3), 245, dtype=np.uint8)
    for position, scene in enumerate(scenes):
        image = cv2.imread(str(scene["keyframe"]))
        if image is None:
            raise ValueError(f"无法读取代表帧：{scene['keyframe']}")
        row, column = divmod(position, columns)
        x, y = column * tile_width, row * (image_height + label_height)
        board[y : y + image_height, x : x + tile_width] = _fit_frame(image, tile_width, image_height)
        label = f"SHOT {int(scene['index']):03d}  {_time_label(scene['start'])} - {_time_label(scene['end'])}"
        cv2.putText(
            board,
            label,
            (x + 12, y + image_height + 27),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.48,
            (35, 42, 55),
            1,
            cv2.LINE_AA,
        )
    destination = output_path.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(destination), board, [cv2.IMWRITE_JPEG_QUALITY, 90]):
        raise ValueError(f"故事板保存失败：{destination}")
    return destination
