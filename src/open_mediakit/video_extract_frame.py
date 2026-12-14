from __future__ import annotations
import bisect
import json
import math
from pathlib import Path
from .media_tools import ffmpeg_command, ffprobe_command, require_ok, run_command
from .paths import input_file, output_file

def _select_frame(source: Path, position: str, timestamp: float, frame_number: int = 1) -> tuple[int, float | None]:
    if position == "first":
        return 0, 0.0
    # Count decoded frames rather than guessing the last frame from duration/fps.
    # Presentation timestamps also keep arbitrary-time selection correct for VFR.
    result = run_command(ffprobe_command(
        "-v", "error", "-threads", "2", "-select_streams", "v:0",
        "-show_frames", "-show_entries", "frame=best_effort_timestamp_time",
        "-of", "json", str(source),
    ), timeout=300)
    require_ok(result, "读取视频帧")
    frames = json.loads(result.stdout).get("frames", [])
    if not frames:
        raise ValueError("视频中没有可提取的画面")
    if position == "frame":
        if frame_number > len(frames):
            raise ValueError("所选帧超出视频范围")
        return frame_number - 1, None
    if position == "last":
        return len(frames) - 1, None
    try:
        times = [float(frame["best_effort_timestamp_time"]) for frame in frames]
        if not all(math.isfinite(value) for value in times) or times != sorted(times):
            raise ValueError("invalid timestamps")
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("视频缺少有效的画面时间信息，请选择首帧或尾帧") from error
    relative_times = [value - times[0] for value in times]
    index = max(0, bisect.bisect_right(relative_times, timestamp + 0.000001) - 1)
    return index, relative_times[index]


def extract_frame(input_path, output_path, *, position="first", timestamp=0.0, frame_number=1):
    source = input_file(input_path)
    if position not in {"first", "last", "time", "frame"}:
        raise ValueError("position 必须是 first、last、time 或 frame")
    if Path(output_path).suffix.lower() != ".png":
        raise ValueError("抽帧输出请使用 .png")
    if position == "frame" and (isinstance(frame_number, bool) or not isinstance(frame_number, int)
                                or frame_number < 1):
        raise ValueError("帧号必须是从 1 开始的整数")
    if position == "time" and (not math.isfinite(timestamp) or timestamp < 0):
        raise ValueError("时间须为非负有限秒数")
    index, actual_time = _select_frame(source, position, timestamp, frame_number)
    with output_file(output_path, sources=[source]) as temporary:
        result = run_command(ffmpeg_command(
            "-y", "-v", "error", "-threads", "2", "-filter_threads", "1",
            "-i", str(source), "-map", "0:v:0", "-an",
            "-vf", f"select=eq(n\\,{index}),setsar=1", "-frames:v", "1",
            "-fps_mode", "vfr", "-pix_fmt", "rgb24", "-threads:v", "1", str(temporary),
        ), timeout=300)
        require_ok(result, "视频抽帧")
    result = {"output_path": str(Path(output_path).resolve()), "frame_number": index + 1,
              "position": position}
    if actual_time is not None:
        result["timestamp"] = actual_time
    return result
