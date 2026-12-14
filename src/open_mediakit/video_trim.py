from __future__ import annotations

import math
from pathlib import Path

from .media_tools import probe_av_info, split_clip
from .paths import input_file, output_file


def trim_video(input_path, output_path, *, start=0.0, end, strip_audio=False, quality="balanced"):
    source = input_file(input_path)
    start, end = float(start), float(end)
    if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end - start < 0.1:
        raise ValueError("开始时间须非负，片段至少为 0.1 秒，时间须为有限秒数")
    if quality not in {"fast", "balanced", "high"}:
        raise ValueError("quality 必须是 fast、balanced 或 high")
    if Path(output_path).suffix.lower() != ".mp4":
        raise ValueError("剪辑输出请使用 .mp4")
    duration, has_audio = probe_av_info(source)
    if start >= duration or end > duration + 0.05:
        raise ValueError(f"剪辑时间超出视频范围（{duration:.3f} 秒）")
    end = min(end, duration)
    with output_file(output_path, sources=[source]) as temporary:
        split_clip(source, temporary, start, end, accurate=True, normalize=False,
                   keep_audio=not strip_audio, encoder="libx264",
                   quality="quality" if quality == "high" else quality,
                   source_has_audio=has_audio, cpu_threads=2)
    return {"output_path": str(Path(output_path).resolve()), "start": start, "end": end}
