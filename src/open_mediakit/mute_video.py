from __future__ import annotations

import argparse
import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .media_tools import ffmpeg_command, ffprobe_command, require_ok, run_command


class VideoMuteError(RuntimeError):
    """视频静音处理失败。"""


class NoAudioStreamError(VideoMuteError):
    """输入文件没有音轨。"""


@dataclass(frozen=True)
class VideoMuteResult:
    input_path: Path
    output_path: Path
    removed_audio_streams: int


def probe_stream_types(
    input_path: Path,
    *,
    runner: Callable = run_command,
) -> tuple[int, int]:
    result = runner(
        ffprobe_command(
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "json",
            str(input_path),
        )
    )
    try:
        require_ok(result, "读取媒体流信息")
        body = json.loads(result.stdout)
    except (RuntimeError, json.JSONDecodeError, TypeError) as error:
        raise VideoMuteError(str(error)) from error
    stream_types = [stream.get("codec_type") for stream in body.get("streams", [])]
    return stream_types.count("video"), stream_types.count("audio")


def temporary_output_path(destination: Path) -> Path:
    return destination.with_name(
        f".{destination.stem}.muting-{uuid.uuid4().hex}{destination.suffix}"
    )


def mute_video(
    input_path: Path,
    output_path: Path,
    *,
    overwrite: bool = False,
    runner: Callable = run_command,
) -> VideoMuteResult:
    source = input_path.expanduser().resolve()
    destination = output_path.expanduser().resolve()
    if not source.is_file():
        raise VideoMuteError(f"输入视频不存在：{source}")
    if source == destination:
        raise VideoMuteError("输出路径不能覆盖输入视频")
    if destination.exists() and not overwrite:
        raise VideoMuteError(f"输出文件已存在：{destination}；传入 --overwrite 可覆盖")
    video_streams, audio_streams = probe_stream_types(source, runner=runner)
    if video_streams == 0:
        raise VideoMuteError("输入文件中没有视频流")
    if audio_streams == 0:
        raise NoAudioStreamError("输入视频没有音轨，无需静音")

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = temporary_output_path(destination)
    command = ffmpeg_command(
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v",
        "-map",
        "0:s?",
        "-map_metadata",
        "0",
        "-map_chapters",
        "0",
        "-c",
        "copy",
        "-an",
        str(temporary),
    )
    try:
        result = runner(command)
        require_ok(result, "视频静音")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise VideoMuteError("FFmpeg 未生成有效的静音视频")
        os.replace(temporary, destination)
    except RuntimeError as error:
        raise VideoMuteError(str(error)) from error
    finally:
        temporary.unlink(missing_ok=True)
    return VideoMuteResult(source, destination, audio_streams)


def default_output_path(input_path: Path) -> Path:
    source = input_path.expanduser()
    return source.with_name(f"{source.stem}_muted{source.suffix}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="删除视频中的全部音轨，不重新编码视频。"
    )
    parser.add_argument("input", type=Path, help="输入视频")
    parser.add_argument("-o", "--output", type=Path, help="输出视频")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="允许覆盖已存在的输出文件，不允许覆盖输入文件",
    )
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    output = args.output or default_output_path(args.input)
    try:
        result = mute_video(args.input, output, overwrite=args.overwrite)
    except VideoMuteError as error:
        raise SystemExit(f"视频静音失败：{error}") from error
    print(f"静音视频：{result.output_path}")
    print(f"已删除音轨：{result.removed_audio_streams} 条")
