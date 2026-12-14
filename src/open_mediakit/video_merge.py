from __future__ import annotations

import json
import math
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .media_tools import ffmpeg_command, ffprobe_command, require_ok, run_command


class VideoMergeError(RuntimeError):
    """视频合并失败。"""


@dataclass(frozen=True)
class VideoMergeResult:
    output_path: Path
    duration: float
    input_count: int
    width: int
    height: int
    processing_mode: str = "transcode"


def _probe(path: Path, runner: Callable) -> dict:
    result = runner(ffprobe_command(
        "-v", "error", "-show_streams", "-show_format", "-show_data_hash", "sha256",
        "-of", "json", str(path),
    ))
    require_ok(result, "读取合并视频信息")
    data = json.loads(result.stdout)
    video = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"), None)
    if not video:
        raise VideoMergeError(f"文件不包含视频流：{path.name}")
    duration = float(data.get("format", {}).get("duration") or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise VideoMergeError(f"无法读取视频时长：{path.name}")
    return {
        "duration": duration,
        "has_audio": any(stream.get("codec_type") == "audio" for stream in data.get("streams", [])),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "streams": data.get("streams", []),
    }


def _copy_signature(item: dict) -> list[dict] | None:
    """只有已符合输出标准且时间轴、编解码参数明确的片段才允许免转码。"""
    streams = item["streams"]
    if [s.get("codec_type") for s in streams] != ["video", "audio"]:
        return None
    video, audio = streams
    if (
        video.get("codec_name") != "h264"
        or video.get("pix_fmt") != "yuv420p"
        or video.get("color_range") != "tv"
        or video.get("sample_aspect_ratio") != "1:1"
        or video.get("r_frame_rate") != "30/1"
        or video.get("avg_frame_rate") != "30/1"
        or video.get("side_data_list") or video.get("tags", {}).get("rotate")
        or item["width"] % 2 or item["height"] % 2
        or audio.get("codec_name") != "aac"
        or audio.get("sample_rate") != "48000"
        or audio.get("channel_layout") != "stereo"
    ):
        return None
    signature = []
    for stream in streams:
        if not stream.get("extradata_hash") or not stream.get("time_base"):
            return None
        try:
            start = float(stream["start_time"])
            duration = float(stream["duration"])
        except (KeyError, ValueError, TypeError):
            return None
        if not math.isfinite(start) or abs(start) > 0.002:
            return None
        if not math.isfinite(duration) or abs(duration - item["duration"]) > 0.002:
            return None
        signature.append({key: stream.get(key) for key in (
            "codec_name", "codec_tag_string", "profile", "level", "extradata_hash",
            "time_base", "width", "height", "coded_width", "coded_height",
            "pix_fmt", "sample_aspect_ratio", "r_frame_rate", "avg_frame_rate",
            "color_range", "color_space", "color_transfer", "color_primaries",
            "chroma_location", "field_order", "has_b_frames", "sample_fmt",
            "sample_rate", "channels", "channel_layout",
        )})
    return signature


def _try_stream_copy(sources: list[Path], destination: Path, info: list[dict], runner: Callable) -> bool:
    from .exceptions import TaskCancelledError

    signature = _copy_signature(info[0])
    if signature is None or any(_copy_signature(item) != signature for item in info[1:]):
        return False
    # FFconcat 不支持文件名中的换行；这类文件仍可走普通转码。
    if any("\n" in str(source) or "\r" in str(source) for source in sources):
        return False
    with tempfile.TemporaryDirectory(prefix="video-merge-", dir=destination.parent) as directory:
        manifest = Path(directory) / "inputs.ffconcat"
        lines = ["ffconcat version 1.0"]
        for source in sources:
            escaped = str(source).replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        copied = Path(directory) / "merged.mp4"
        result = runner(ffmpeg_command(
            "-y", "-copyts", "-f", "concat", "-safe", "0", "-i", str(manifest),
            "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
            "-avoid_negative_ts", "disabled",
            "-movflags", "+faststart", str(copied),
        ))
        if result.returncode != 0 or not copied.is_file() or not copied.stat().st_size:
            return False
        try:
            output = _probe(copied, runner)
        except TaskCancelledError:
            raise
        except (RuntimeError, ValueError, TypeError):
            return False
        if (_copy_signature(output) != signature
                or abs(output["duration"] - sum(item["duration"] for item in info)) > 0.04):
            return False
        copied.replace(destination)
        return True


def merge_videos(
    input_paths: Sequence[Path],
    output_path: Path,
    *,
    runner: Callable = run_command,
) -> VideoMergeResult:
    from .exceptions import TaskCancelledError

    sources = [Path(path).expanduser().resolve() for path in input_paths]
    destination = Path(output_path).expanduser().resolve()
    if len(sources) < 2:
        raise VideoMergeError("视频合并至少需要 2 个视频")
    if any(not source.is_file() for source in sources):
        missing = next(source for source in sources if not source.is_file())
        raise VideoMergeError(f"输入视频不存在：{missing}")
    if destination in sources:
        raise VideoMergeError("输出路径不能覆盖输入视频")

    if destination.exists():
        raise VideoMergeError(f"输出文件已存在：{destination}")

    try:
        info = [_probe(source, runner) for source in sources]
        if any(item["width"] <= 0 or item["height"] <= 0 for item in info):
            raise VideoMergeError("无法读取一个或多个视频的画面尺寸")
        # 按首段画面规格统一画布，奇数边长向下调整为 H.264 兼容尺寸。
        width = max(2, info[0]["width"] - info[0]["width"] % 2)
        height = max(2, info[0]["height"] - info[0]["height"] % 2)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.suffix.lower() == ".mp4" and _try_stream_copy(sources, destination, info, runner):
            return VideoMergeResult(destination, sum(item["duration"] for item in info), len(sources),
                                    width, height, "stream_copy")
        filters = []
        for index, item in enumerate(info):
            filters.append(
                f"[{index}:v:0]setpts=PTS-STARTPTS,"
                f"scale={width}:{height}:force_original_aspect_ratio=decrease:out_range=tv,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,"
                f"format=yuv420p[v{index}]"
            )
            if item["has_audio"]:
                filters.append(
                    f"[{index}:a:0]aresample=48000,aformat=sample_fmts=fltp:"
                    f"channel_layouts=stereo,asetpts=PTS-STARTPTS[a{index}]"
                )
            else:
                filters.append(
                    f"anullsrc=r=48000:cl=stereo,atrim=duration={item['duration']:.6f},"
                    f"asetpts=PTS-STARTPTS[a{index}]"
                )
        concat_inputs = "".join(f"[v{i}][a{i}]" for i in range(len(sources)))
        filters.append(f"{concat_inputs}concat=n={len(sources)}:v=1:a=1[vout][aout]")
        command = ffmpeg_command("-y", "-filter_complex_threads", "1")
        for source in sources:
            command.extend(["-threads", "1", "-i", str(source)])
        command.extend([
            "-filter_complex", ";".join(filters),
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-threads:v", "2", "-threads:a", "1",
            "-pix_fmt", "yuv420p", "-color_range", "tv",
            "-bsf:v", "h264_metadata=video_full_range_flag=0",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            str(destination),
        ])
        result = runner(command)
        require_ok(result, "合并视频")
        if not destination.is_file() or destination.stat().st_size == 0:
            raise VideoMergeError("FFmpeg 未生成有效的合并视频")
    except TaskCancelledError:
        raise
    except (RuntimeError, ValueError, TypeError, json.JSONDecodeError) as error:
        if isinstance(error, VideoMergeError):
            raise
        raise VideoMergeError(str(error)) from error

    return VideoMergeResult(
        output_path=destination,
        duration=sum(item["duration"] for item in info),
        input_count=len(sources),
        width=width,
        height=height,
    )
