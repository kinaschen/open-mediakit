"""Small CLI with lazy imports so basic tools do not require Torch."""
from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
import importlib
import json
from pathlib import Path
import sys


DIRECT_COMMANDS = {
    "shot-split": ("shot_split", "main", "本地镜头切分"),
    "image-face-blur": ("face_blur", "main", "本地图片人脸模糊"),
    "image-inpaint": ("image_watermark", "main", "LaMa 图片去水印"),
    "video-face-blur": ("video_face_blur", "main", "本地视频人脸跟踪模糊"),
    "video-erase": ("watermark_removal", "main", "STTN 框选文字／小标志擦除"),
    "remove-subtitles": ("subtitle_removal", "main", "STTN 本地字幕擦除"),
    "separate-audio": ("audio_separation", "main", "Demucs 人声与伴奏分离"),
    "setup-sensevoice": ("sensevoice_setup", "main", "显式导入或下载 SenseVoice 模型"),
}


def parser():
    root = argparse.ArgumentParser(description="Open MediaKit：离线图片、视频工具")
    from . import __version__
    root.add_argument("--version", action="version", version=f"open-mediakit {__version__}")
    commands = root.add_subparsers(dest="command", required=True)
    model = commands.add_parser("models", help="模型清单与本地完整性检查（不联网）")
    model.add_argument("action", choices=["list", "check"])

    def media(name, help):
        command = commands.add_parser(name, help=help)
        command.add_argument("input", type=Path)
        command.add_argument("-o", "--output", type=Path, required=True)
        return command

    image = media("image-compress", "图片等比缩小，保留透明通道")
    sizes = image.add_mutually_exclusive_group()
    sizes.add_argument("--scale", type=float, default=0.5)
    sizes.add_argument("--longest-edge", type=int)
    edit = media("image-edit", "旋转、翻转、调色、裁剪、格式转换和文件大小限制")
    edit.add_argument("--rotation", type=int, default=0)
    edit.add_argument("--flip-horizontal", action="store_true")
    edit.add_argument("--flip-vertical", action="store_true")
    edit.add_argument("--brightness", type=float, default=0)
    edit.add_argument("--contrast", type=float, default=0)
    edit.add_argument("--saturation", type=float, default=0)
    selection = edit.add_mutually_exclusive_group()
    selection.add_argument("--crop", nargs=4, type=int, metavar=("X", "Y", "WIDTH", "HEIGHT"))
    selection.add_argument("--lasso", type=Path, help="JSON 文件，内容为 [[x,y], ...]")
    edit.add_argument("--longest-edge", type=int)
    edit.add_argument("--max-width", type=int)
    edit.add_argument("--max-height", type=int)
    edit.add_argument("--quality", type=int, default=92)
    edit.add_argument("--max-bytes", type=int)
    trim = media("video-trim", "按秒精确剪辑，重新编码")
    trim.add_argument("--start", type=float, default=0)
    trim.add_argument("--end", type=float, required=True)
    trim.add_argument("--strip-audio", action="store_true")
    trim.add_argument("--quality", choices=["fast", "balanced", "high"], default="balanced")
    mute = media("video-mute", "移除音轨，保留视频编码")
    mute.add_argument("--overwrite", action="store_true")
    merge = commands.add_parser("video-merge", help="按顺序合并视频")
    merge.add_argument("inputs", nargs="+", type=Path)
    merge.add_argument("-o", "--output", type=Path, required=True)
    frame = media("video-frame", "首帧、尾帧、时间或实际帧号抽取 PNG")
    frame.add_argument("--position", choices=["first", "last", "time", "frame"], default="first")
    frame.add_argument("--time", type=float, default=0)
    frame.add_argument("--frame-number", type=int, default=1)
    upscale = media("video-upscale", "本地 Real-ESRGAN 逐帧增强")
    upscale.add_argument("--resolution", choices=["720p", "1080p"], default="1080p")
    upscale.add_argument("--style", choices=["natural", "hd"], default="natural")
    upscale.add_argument("--device", choices=["auto", "cpu", "cuda", "mps"], default="auto")
    board = commands.add_parser("storyboard", help="用镜头切分的 scenes.json 生成故事板")
    board.add_argument("scenes", type=Path)
    board.add_argument("-o", "--output", type=Path, required=True)
    board.add_argument("--columns", type=int, default=4)
    transcribe = media("transcribe", "SenseVoice 本地识别，输出 TXT、SRT、JSON 目录")
    transcribe.add_argument("--model-dir", type=Path)
    transcribe.add_argument("--language", default="zh")
    transcribe.add_argument("--hotwords", nargs="*", default=[])
    for name, (_, _, description) in DIRECT_COMMANDS.items():
        commands.add_parser(name, help=description, add_help=False)
    for name, description in {'tools': '统一工具目录', 'schema': '工具 JSON Schema',
                               'doctor': '依赖和模型自检', 'run': '按统一契约本地执行',
                               'remote': '远程文件和任务调用', 'serve': '启动 API / WebUI',
                               'web': '启动 WebUI 与 API', 'mcp': '启动 MCP',
                               'worker': '启动 Redis 服务模式的独立媒体 worker',
                               'skills': '查看或安装 Agent Skill',
                               'image': '图片领域命令', 'video': '视频领域命令',
                               'audio': '音频领域命令'}.items():
        commands.add_parser(name, help=description, add_help=False)
    return root


def run(args):
    if args.command == "models":
        from .models import catalog, check_models
        result = catalog() if args.action == "list" else check_models()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if args.action == "check" and any(x["status"] != "ok" for x in result) else 0
    if args.command == "image-compress":
        from .image_compress import compress_image
        result = compress_image(args.input, args.output, scale=args.scale, longest_edge=args.longest_edge)
    elif args.command == "image-edit":
        from .image_edit import edit_image
        points = json.loads(args.lasso.read_text(encoding="utf-8")) if args.lasso else None
        result = edit_image(args.input, args.output, rotation=args.rotation,
                            flip_horizontal=args.flip_horizontal, flip_vertical=args.flip_vertical,
                            brightness=args.brightness, contrast=args.contrast, saturation=args.saturation,
                            crop=args.crop, lasso=points, longest_edge=args.longest_edge,
                            max_width=args.max_width, max_height=args.max_height,
                            quality=args.quality, max_bytes=args.max_bytes)
    elif args.command == "video-trim":
        from .video_trim import trim_video
        result = trim_video(args.input, args.output, start=args.start, end=args.end,
                            strip_audio=args.strip_audio, quality=args.quality)
    elif args.command == "video-mute":
        from .mute_video import mute_video
        result = mute_video(args.input, args.output, overwrite=args.overwrite)
    elif args.command == "video-merge":
        from dataclasses import replace
        from .paths import output_file
        from .video_merge import merge_videos
        with output_file(args.output, sources=args.inputs) as temporary:
            result = merge_videos(args.inputs, temporary)
        result = replace(result, output_path=args.output.resolve())
    elif args.command == "video-frame":
        from .video_extract_frame import extract_frame
        result = extract_frame(args.input, args.output, position=args.position,
                               timestamp=args.time, frame_number=args.frame_number)
    elif args.command == "video-upscale":
        from .local_upscale import upscale_video
        result = upscale_video(args.input, args.output, target_resolution=args.resolution,
                               enhance_style=args.style, device=args.device)
    elif args.command == "storyboard":
        from .paths import output_file
        from .storyboard import create_storyboard
        scenes = json.loads(args.scenes.read_text(encoding="utf-8"))
        with output_file(args.output) as temporary:
            create_storyboard(scenes, temporary, columns=args.columns)
        result = {"output_path": str(args.output.resolve())}
    elif args.command == "transcribe":
        return transcribe(args)
    else:
        raise ValueError("未知命令")
    print(json.dumps(asdict(result) if is_dataclass(result) else result,
                     ensure_ascii=False, indent=2, default=str))
    return 0


def transcribe(args):
    import tempfile
    from .media_tools import ffmpeg_command, require_ok, run_command
    from .offline_asr import model_directory, recognize
    from .paths import input_file
    from .srt import build_srt

    source = input_file(args.input)
    destination = args.output.expanduser().resolve()
    if destination.exists():
        raise ValueError("字幕输出目录已存在，请换一个新目录")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".mediakit-asr-", dir=destination.parent) as folder:
        working = Path(folder)
        audio = working / "audio.wav"
        result = run_command(ffmpeg_command("-y", "-i", str(source), "-map", "0:a:0",
                             "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio)))
        require_ok(result, "提取识别音频")
        payload = recognize(audio, args.model_dir or model_directory(), args.language, args.hotwords)
        outputs = working / "transcript"
        outputs.mkdir()
        (outputs / "transcript.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (outputs / "transcript.srt").write_text(build_srt(payload["sentences"]), encoding="utf-8")
        (outputs / "transcript.txt").write_text("\n".join(x["text"] for x in payload["sentences"]), encoding="utf-8")
        outputs.replace(destination)
    print(destination)
    return 0


def main():
    try:
        from .interfaces_cli import COMMANDS, ALIASES, main as interface_main, output
        if len(sys.argv) > 1 and '--schema' in sys.argv and sys.argv[1] in ALIASES:
            from .registry import get_tool
            output(get_tool(ALIASES[sys.argv[1]]).schema())
            raise SystemExit(0)
        if len(sys.argv) > 1 and sys.argv[1] in COMMANDS:
            raise SystemExit(interface_main())
        if len(sys.argv) > 1 and sys.argv[1] in DIRECT_COMMANDS:
            module, entrypoint, _ = DIRECT_COMMANDS[sys.argv[1]]
            sys.argv = [f"mediakit {sys.argv[1]}", *sys.argv[2:]]
            getattr(importlib.import_module(f"open_mediakit.{module}"), entrypoint)()
            status = 0
        else:
            status = run(parser().parse_args())
    except (ValueError, RuntimeError, OSError, ImportError) as error:
        raise SystemExit(f"处理失败：{error}") from error
    raise SystemExit(status)
