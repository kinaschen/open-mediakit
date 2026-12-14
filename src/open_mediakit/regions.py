"""Normalized media selection rectangles, shared by image and cloud tools."""
import argparse


def parse_region(value: str) -> tuple[float, float, float, float]:
    try:
        values = [float(item) for item in value.split(":")]
    except (ValueError, AttributeError) as error:
        raise argparse.ArgumentTypeError(
            "区域格式应为 TOP:BOTTOM 或 TOP:BOTTOM:LEFT:RIGHT"
        ) from error
    if len(values) == 2:
        top, bottom = values
        left, right = 0.0, 1.0
    elif len(values) == 4:
        top, bottom, left, right = values
    else:
        raise argparse.ArgumentTypeError(
            "区域格式应为 TOP:BOTTOM 或 TOP:BOTTOM:LEFT:RIGHT"
        )
    if not 0 <= top < bottom <= 1 or not 0 <= left < right <= 1:
        raise argparse.ArgumentTypeError("区域比例必须在 0~1，且起点小于终点")
    return top, bottom, left, right
