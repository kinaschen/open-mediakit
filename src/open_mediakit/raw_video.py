from __future__ import annotations

import subprocess
from pathlib import Path

from .media_tools import ffmpeg_command


def start_raw_video_writer(
    source: Path,
    destination: Path,
    width: int,
    height: int,
    fps: float,
    *,
    preset: str = "veryfast",
    crf: int = 18,
    strip_audio: bool = False,
    grayscale: bool = False,
) -> subprocess.Popen:
    """将 BGR24 帧编码为有限范围 H.264，可选保留源音轨。"""
    command = ffmpeg_command(
        "-loglevel", "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        f"{fps:.6f}",
        "-i",
        "pipe:0",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "1:a?",
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-vf",
        "scale=max(2\\,trunc(iw/2)*2):max(2\\,trunc(ih/2)*2):out_range=tv,format=yuv420p",
        "-pix_fmt",
        "yuv420p",
        "-color_range", "tv",
        "-bsf:v", "h264_metadata=video_full_range_flag=0",
        "-movflags", "+faststart",
        "-c:a",
        "aac",
        "-shortest",
        str(destination),
    )
    if strip_audio:
        second_input = command.index("-i", command.index("-i") + 1)
        del command[second_input:second_input + 2]
        audio_map = command.index("1:a?")
        del command[audio_map - 1:audio_map + 1]
        audio_codec = command.index("-c:a")
        del command[audio_codec:audio_codec + 2]
        command.remove("-shortest")
        command.insert(-1, "-an")
    if grayscale:
        # Encode monochrome depth with neutral chroma in the standard yuv420p stream.
        index = command.index("-vf") + 1
        command[index] = "format=gray," + command[index]
    return subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def close_raw_video_writer(process: subprocess.Popen) -> tuple[int, str]:
    """关闭帧管道，等待 FFmpeg，并返回退出码和可读错误文本。"""
    from .progress import report

    report("encoding", "完成视频编码与音轨封装")
    if process.stdin is not None and not process.stdin.closed:
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
    stderr = (
        process.stderr.read().decode("utf-8", errors="replace")
        if process.stderr
        else ""
    )
    if process.stderr is not None:
        process.stderr.close()
    return process.wait(), stderr
