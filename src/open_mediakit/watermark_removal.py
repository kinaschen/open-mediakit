from __future__ import annotations

import argparse
from pathlib import Path

from .subtitle_removal import (
    DEFAULT_MODEL_PATH,
    DEVICES,
    SubtitleRemovalError,
    parse_region,
    remove_hard_subtitles,
)


class WatermarkRemovalError(RuntimeError):
    """视频水印擦除失败。"""


def remove_watermark(
    input_path: Path,
    output_path: Path,
    *,
    region: tuple[float, float, float, float],
    model_path: Path = DEFAULT_MODEL_PATH,
    device: str = "auto",
    chunk_size: int = 20,
    cancellation=None,
):
    try:
        return remove_hard_subtitles(
            input_path,
            output_path,
            region=region,
            model_path=model_path,
            device=device,
            chunk_size=chunk_size,
            cancellation=cancellation,
        )
    except SubtitleRemovalError as error:
        raise WatermarkRemovalError(str(error)) from error


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="使用 STTN Lite 擦除手动框选的文字或小 Logo 水印。"
    )
    parser.add_argument("input", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument(
        "--region",
        type=parse_region,
        required=True,
        help="TOP:BOTTOM:LEFT:RIGHT，均为 0~1 比例",
    )
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--device", choices=DEVICES, default="auto")
    parser.add_argument("--chunk-size", type=int, default=20)
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    try:
        result = remove_watermark(
            args.input,
            args.output,
            region=args.region,
            model_path=args.model,
            device=args.device,
            chunk_size=args.chunk_size,
        )
    except WatermarkRemovalError as error:
        raise SystemExit(f"水印擦除失败：{error}") from error
    print(f"擦除结果：{result.output_path}")
    print(f"处理帧数：{result.frame_count}")
    print(f"推理设备：{result.device}")
