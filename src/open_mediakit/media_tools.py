import csv
import json
import locale
import os
import platform
import shutil
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path

from .configuration import get as setting

PROJECT_DIR = Path(__file__).resolve().parent
SCENE_FIELDS = ["index", "start", "end", "duration", "start_timecode", "end_timecode", "video", "keyframe"]

def configure_stdio():
    """Force UTF-8 text pipes so Windows file names survive stdout/stderr."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:
                pass


def local_executable_candidates(name):
    suffixes = [".exe", ""] if platform.system().lower() == "windows" else [""]
    roots = []
    for root in [
        PROJECT_DIR,
        Path.cwd(),
        Path(sys.executable).resolve().parent,
        Path(sys.executable).resolve().parent.parent.parent,
    ]:
        if root not in roots:
            roots.append(root)

    folders = []
    for root in roots:
        folders.extend(
            [
                root / "tools" / "ffmpeg" / "bin",
                root / "tools" / "ffmpeg",
                root / "bin",
            ]
        )
    for folder in folders:
        for suffix in suffixes:
            yield folder / f"{name}{suffix}"


def executable(name):
    """确定 ffmpeg/ffprobe 路径。

    macOS 优先用 Homebrew/PATH，避免 Apple Silicon 机器误用项目内的 x86_64 包。
    Windows 优先用项目内置 exe，方便把项目拷到新机器后直接运行。
    """
    env_name = f"{name.upper()}_BIN"
    env_value = setting(env_name)
    if env_value:
        candidate = Path(env_value).expanduser()
        if candidate.is_file():
            return str(candidate)
        raise FileNotFoundError(f"配置的 {name} 程序不存在：{candidate}")

    system = platform.system().lower()
    if system == "darwin":
        found = shutil.which(name)
        if found:
            return found

    for candidate in local_executable_candidates(name):
        if candidate.is_file():
            return str(candidate)

    found = shutil.which(name)
    if found:
        return found

    raise FileNotFoundError(
        f"找不到 {name}，请在模型与环境页面安装或配置程序路径。"
    )


def ffmpeg_bin():
    return executable("ffmpeg")


def ffprobe_bin():
    return executable("ffprobe")


def subprocess_options():
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "check": False,
    }
    if platform.system().lower() == "windows":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    return options


def decode_process_output(value):
    if value is None or isinstance(value, str):
        return value

    encodings = ["utf-8", locale.getpreferredencoding(False)]
    if platform.system().lower() == "windows":
        encodings.extend(["mbcs", "gbk"])

    tried = set()
    for encoding in encodings:
        if not encoding or encoding in tried:
            continue
        tried.add(encoding)
        try:
            return value.decode(encoding)
        except UnicodeDecodeError:
            continue
        except LookupError:
            continue
    return value.decode("utf-8", errors="replace")


def decode_completed_process(result):
    result.stdout = decode_process_output(result.stdout)
    result.stderr = decode_process_output(result.stderr)
    return result


def _stop_process_tree(process):
    if process.poll() is not None:
        return
    try:
        if platform.system().lower() == "windows" or os.getenv('OPEN_MEDIAKIT_WORKER') == '1':
            process.terminate()
        else:
            os.killpg(process.pid, 15)
        process.wait(timeout=5)
    except Exception:
        try:
            if platform.system().lower() == "windows" or os.getenv('OPEN_MEDIAKIT_WORKER') == '1':
                process.kill()
            else:
                os.killpg(process.pid, 9)
        except Exception:
            pass


def run_command(cmd, timeout=None, cancellation=None, cwd=None, *, decode_output=True):
    """运行外部命令，并支持取消整个子进程组。"""
    options = subprocess_options()
    from .progress import EncoderProgress, enabled

    progress = EncoderProgress(cmd) if enabled() and cmd[0] == ffmpeg_bin() else None
    if progress:
        cmd = progress.command
    # ``check`` belongs to subprocess.run(), not Popen().  Keep it in the
    # shared options for legacy callers while removing it for the cancellable
    # Popen path.
    options.pop("check", None)
    if platform.system().lower() == "windows":
        options["creationflags"] = options.get("creationflags", 0) | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = os.getenv('OPEN_MEDIAKIT_WORKER') != '1'
    process = subprocess.Popen(cmd, cwd=cwd, **options)
    started = time.monotonic()
    while True:
        if cancellation is not None and cancellation.cancelled:
            _stop_process_tree(process)
            if progress:
                progress.close()
            cancellation.raise_if_cancelled()
        elapsed = time.monotonic() - started
        if timeout is not None and elapsed >= timeout:
            _stop_process_tree(process)
            if progress:
                progress.close()
            raise subprocess.TimeoutExpired(cmd, timeout)
        wait = 0.25 if timeout is None else min(0.25, max(0.01, timeout - elapsed))
        try:
            stdout, stderr = process.communicate(timeout=wait)
            if progress:
                progress.close()
            result = subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
            return decode_completed_process(result) if decode_output else result
        except subprocess.TimeoutExpired:
            if progress:
                progress.update()
            continue
        except BaseException:
            _stop_process_tree(process)
            process.communicate()
            if progress:
                progress.close()
            raise


def run_binary_command(cmd, timeout=None, cancellation=None):
    result = run_command(
        cmd,
        timeout=timeout,
        cancellation=cancellation,
        decode_output=False,
    )
    result.stderr = decode_process_output(result.stderr)
    return result


def ffmpeg_command(*args):
    return [ffmpeg_bin(), "-hide_banner", "-nostdin", *args]


def ffprobe_command(*args):
    return [ffprobe_bin(), *args]


def require_ok(result, label):
    if result.returncode != 0:
        raise RuntimeError(f"{label}执行失败：\n{result.stderr.strip()}")


def run_with_auto_encoder_fallback(cmd_factory, label, encoder, runner=None):
    """Run an encode command, retrying auto hardware choices with libx264."""
    runner = runner or run_command
    actual = resolve_encoder(encoder)
    result = runner(cmd_factory(encoder))
    if result.returncode == 0:
        return

    if encoder == "auto" and actual != "libx264":
        fallback_result = runner(cmd_factory("libx264"))
        if fallback_result.returncode == 0:
            return
        raise RuntimeError(
            f"{label}使用 {actual} 编码失败，改用 libx264 后仍然失败：\n"
            f"{fallback_result.stderr.strip()}\n\n"
            f"{actual} 的原始错误：\n{result.stderr.strip()}"
        )

    require_ok(result, label)


@lru_cache(maxsize=1)
def ffmpeg_encoders():
    result = run_command(ffmpeg_command("-encoders"), timeout=10)
    require_ok(result, "读取 FFmpeg 编码器列表")
    return result.stdout


def has_encoder(name):
    return name in ffmpeg_encoders()


def encoder_probe_args(encoder):
    if encoder == "h264_videotoolbox":
        return ["-c:v", "h264_videotoolbox", "-b:v", "5000k", "-allow_sw", "1"]
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-b:v", "0"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-global_quality", "25"]
    if encoder == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"]
    raise ValueError(f"不支持的编码器：{encoder}")


@lru_cache(maxsize=None)
def encoder_works(encoder):
    """实际试编码一小段测试视频，确认硬件编码器真的能用。"""
    if not has_encoder(encoder):
        return False
    try:
        result = run_command(
            ffmpeg_command(
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=1080x1920:rate=30",
                "-t",
                "0.2",
                *encoder_probe_args(encoder),
                "-f",
                "null",
                "-",
            ),
            timeout=12,
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def resolve_encoder(encoder):
    """根据用户选择和当前机器能力，确定实际使用的视频编码器。"""
    if encoder != "auto":
        return encoder

    system = platform.system().lower()
    if system == "darwin" and encoder_works("h264_videotoolbox"):
        return "h264_videotoolbox"
    if encoder_works("h264_nvenc"):
        return "h264_nvenc"
    if encoder_works("h264_qsv"):
        return "h264_qsv"
    return "libx264"


def video_encode_args(encoder="auto", quality="balanced", frame_rate=30.0):
    """返回 ffmpeg 视频编码参数。

    quality 只表达大致取向：fast 更快，balanced 默认平衡，quality 更清晰。
    不同硬件编码器支持的参数不同，所以这里集中维护，避免各脚本散落魔法参数。
    """
    actual = resolve_encoder(encoder)
    if actual == "libx264":
        presets = {"fast": "ultrafast", "balanced": "veryfast", "quality": "slow"}
        crfs = {"fast": "22", "balanced": "18", "quality": "16"}
        return ["-c:v", "libx264", "-preset", presets[quality], "-crf", crfs[quality], "-pix_fmt", "yuv420p"]

    if actual == "h264_videotoolbox":
        bitrates = {"fast": 4500, "balanced": 7000, "quality": 10000}
        # 60fps 不能继续沿用 30fps 的固定码率，否则每帧可用数据会明显下降。
        rate_scale = min(2.0, max(1.0, float(frame_rate) / 30.0))
        bitrate = round(bitrates[quality] * rate_scale)
        return ["-c:v", "h264_videotoolbox", "-b:v", f"{bitrate}k", "-allow_sw", "1", "-pix_fmt", "yuv420p"]

    if actual == "h264_nvenc":
        presets = {"fast": "p1", "balanced": "p4", "quality": "p6"}
        cqs = {"fast": "24", "balanced": "21", "quality": "18"}
        return ["-c:v", "h264_nvenc", "-preset", presets[quality], "-cq", cqs[quality], "-b:v", "0", "-pix_fmt", "yuv420p"]

    if actual == "h264_qsv":
        qualities = {"fast": "28", "balanced": "23", "quality": "20"}
        return ["-c:v", "h264_qsv", "-global_quality", qualities[quality], "-pix_fmt", "yuv420p"]

    raise ValueError(f"不支持的编码器：{actual}")


def seconds_to_timecode(seconds):
    ms = round(seconds * 1000)
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def format_frame_rate(frame_rate):
    """生成足够精确且 FFmpeg 可直接使用的帧率文本。"""
    return f"{float(frame_rate):.6f}".rstrip("0").rstrip(".")


def probe_video_info(input_path):
    """一次 ffprobe 调用同时取时长和帧率，比分两次调用更快。"""
    result = run_command(
        ffprobe_command(
            "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "format=duration:stream=r_frame_rate",
            "-of", "json",
            str(input_path),
        )
    )
    require_ok(result, "读取视频信息")
    data = json.loads(result.stdout)
    duration = float(data["format"]["duration"])
    rate_str = data["streams"][0]["r_frame_rate"]
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        frame_rate = float(num) / float(den)
    else:
        frame_rate = float(rate_str)
    return duration, frame_rate


def probe_av_info(input_path):
    """Return duration and whether the file contains at least one audio stream."""
    result = run_command(
        ffprobe_command(
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type",
            "-of",
            "json",
            str(input_path),
        )
    )
    require_ok(result, "读取视频音频信息")
    data = json.loads(result.stdout)
    duration = float(data["format"]["duration"])
    has_audio = any(stream.get("codec_type") == "audio" for stream in data.get("streams", []))
    return duration, has_audio


def probe_video_reference_info(input_path):
    """Return the properties required to inspect a local video."""
    result = run_command(
        ffprobe_command(
            "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "format=duration:stream=width,height,avg_frame_rate,color_transfer",
            "-of", "json",
            str(input_path),
        )
    )
    require_ok(result, "读取参考视频信息")
    data = json.loads(result.stdout)
    streams = data.get("streams") or []
    if not streams:
        raise RuntimeError("参考视频不包含视频流")
    stream = streams[0]
    rate = str(stream.get("avg_frame_rate") or "0")
    if "/" in rate:
        numerator, denominator = rate.split("/", 1)
        fps = float(numerator) / float(denominator) if float(denominator) else 0.0
    else:
        fps = float(rate)
    return {
        "duration": float(data["format"]["duration"]),
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "fps": fps,
        "color_transfer": stream.get("color_transfer"),
    }


def scene_record(index, start, end):
    duration = end - start
    return {
        "index": index,
        "start": round(start, 3),
        "end": round(end, 3),
        "duration": round(duration, 3),
        "start_timecode": seconds_to_timecode(start),
        "end_timecode": seconds_to_timecode(end),
    }


def split_clip(
    input_path,
    output_path,
    start,
    end,
    accurate,
    encoder="auto",
    quality="balanced",
    normalize=True,
    keep_audio=True,
    target_width=1080,
    target_height=1920,
    target_frame_rate=30.0,
    source_has_audio=None,
    cpu_threads=None,
):
    """从原视频里导出一段指定时间范围，默认开启 1080x1920 归一化以支持后续秒级 Stream Copy 混剪。"""
    duration = max(0.001, end - start)
    if accurate:
        # 检查原始文件是否有音频
        has_audio = source_has_audio
        if has_audio is None:
            _, has_audio = probe_av_info(input_path)

        def build_cmd(selected_encoder):
            cmd = [
                *ffmpeg_command(
                    "-y",
                    "-filter_threads", "1",
                    "-filter_complex_threads", "1",
                    "-threads", "1",
                    "-ss",
                    str(start),
                    "-t",
                    str(duration),
                    "-i",
                    str(input_path),
                )
            ]

            if keep_audio and not has_audio and normalize:
                # FFmpeg 的所有输入必须放在输出滤镜/编码参数之前。
                cmd.extend([
                    "-f",
                    "lavfi",
                    "-t",
                    str(duration),
                    "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=48000",
                ])

            if normalize:
                vf = (
                    f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease:out_range=tv,"
                    f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2,"
                    f"setsar=1,fps={format_frame_rate(target_frame_rate)},format=yuv420p"
                )
                cmd.extend(["-vf", vf])
            else:
                # 真正转换 full range，不能只改色彩标签；奇数边长兼容 yuv420p。
                cmd.extend(["-vf", "scale=max(2\\,trunc(iw/2)*2):max(2\\,trunc(ih/2)*2):out_range=tv,format=yuv420p"])

            cmd.extend([
                "-map",
                "0:v:0",
                *video_encode_args(selected_encoder, quality, target_frame_rate),
                "-color_range", "tv",
                "-bsf:v", "h264_metadata=video_full_range_flag=0",
            ])
            if cpu_threads is not None:
                cmd.extend(["-threads:v", str(cpu_threads), "-threads:a", "1"])

            if keep_audio and has_audio:
                cmd.extend([
                    "-map",
                    "0:a:0",
                    "-c:a",
                    "aac",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-b:a",
                    "160k",
                ])
            elif keep_audio and normalize:
                # 原始视频无音频时生成静音音轨，保持编码统一性
                cmd.extend([
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-map",
                    "1:a:0",
                    "-shortest",
                ])

            cmd.extend([
                "-t",
                str(duration),
                str(output_path),
            ])
            return cmd

        run_with_auto_encoder_fallback(build_cmd, f"导出切片 {output_path.name}", encoder)
        return
    else:
        cmd = [
            *ffmpeg_command(
                "-y",
                "-ss",
                str(start),
                "-t",
                str(duration),
                "-i",
                str(input_path),
            ),
        ]
        cmd.extend(["-c", "copy", "-avoid_negative_ts", "make_zero"])
        cmd.append(str(output_path))
    require_ok(run_command(cmd), f"导出切片 {output_path.name}")


def extract_keyframe(input_path, output_path, timestamp):
    cmd = [
        *ffmpeg_command(
        "-y",
        "-ss",
        str(timestamp),
        "-i",
        str(input_path),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(output_path),
        ),
    ]
    require_ok(run_command(cmd), f"导出关键帧 {output_path.name}")


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(path, fieldnames, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_scene_reports(output_dir, scenes):
    write_json(output_dir / "scenes.json", scenes)
    write_csv(output_dir / "scenes.csv", SCENE_FIELDS, scenes)


def edge_frames(input_path, edge, frame_count, frame_rate=30.0, size=64):
    """抽取 clip 开头或结尾的少量小图帧，用来做边界相似度比较。"""
    seconds = max(0.2, frame_count / frame_rate + 0.1)
    frame_bytes = size * size * 3
    cmd = ffmpeg_command("-loglevel", "error")
    if edge == "tail":
        cmd.extend(["-sseof", f"-{seconds}"])
    cmd.extend(["-i", str(input_path)])
    if edge == "head":
        cmd.extend(["-t", str(seconds)])
    cmd.extend(
        [
            "-vf",
            f"scale={size}:{size}:force_original_aspect_ratio=decrease,"
            f"pad={size}:{size}:(ow-iw)/2:(oh-ih)/2",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    result = run_binary_command(cmd)
    require_ok(result, f"edge frames {input_path}")
    raw = result.stdout
    frames = [
        raw[index : index + frame_bytes]
        for index in range(0, len(raw), frame_bytes)
        if len(raw[index : index + frame_bytes]) == frame_bytes
    ]
    if edge == "tail":
        return frames[-frame_count:]
    return frames[:frame_count]


def normalized_mse(left, right):
    return sum((a - b) * (a - b) for a, b in zip(left, right)) / (len(left) * 255 * 255)


def detect_boundary_overlap(prev_clip, next_clip, max_frames=5, threshold=0.003, frame_rate=30.0):
    """比较前一个 clip 尾部和后一个 clip 头部，返回重复帧数量。"""
    prev_frames = edge_frames(prev_clip, "tail", max_frames, frame_rate=frame_rate)
    next_frames = edge_frames(next_clip, "head", max_frames, frame_rate=frame_rate)
    limit = min(len(prev_frames), len(next_frames), max_frames)
    best = 0
    for count in range(1, limit + 1):
        pairs = zip(prev_frames[-count:], next_frames[:count])
        scores = [normalized_mse(left, right) for left, right in pairs]
        if scores and max(scores) <= threshold:
            best = count
    return best


def resolve_existing_path(path):
    resolved = path.expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(resolved)
    return resolved

configure_stdio()
