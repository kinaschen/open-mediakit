"""Discovery, typed domain commands and transport entrypoints."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import uuid

from . import __version__
from .media_tools import executable
from .client import Client
from .jobs import public_result
from .registry import get_tool, list_tools, execute

COMMANDS = {
    "tools",
    "schema",
    "doctor",
    "run",
    "remote",
    "skills",
    "serve",
    "web",
    "mcp",
    "worker",
    "image",
    "video",
    "audio",
}
ALIASES = {
    "image-compress": "image.compress",
    "image-edit": "image.edit",
    "video-trim": "video.trim",
    "video-merge": "video.merge",
    "video-mute": "video.mute",
    "video-frame": "video.extract_frame",
    "video-upscale": "video.upscale",
    "video-depth": "video.depth",
    "shot-split": "video.shot_split",
    "image-face-blur": "image.face_blur",
    "image-inpaint": "image.inpaint",
    "video-face-blur": "video.face_blur",
    "video-erase": "video.erase",
    "remove-subtitles": "video.remove_subtitles",
    "separate-audio": "audio.separate",
    "transcribe": "audio.transcribe",
}


def output(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str, allow_nan=False))


def torch_status():
    from .managed_runtimes import inference_python

    if inference_python() != sys.executable:
        import subprocess

        script = ("import torch,json; print(json.dumps(dict(installed=True,version=torch.__version__,"
                  "device='cuda' if torch.cuda.is_available() else 'mps' if "
                  "getattr(torch.backends,'mps',None) and torch.backends.mps.is_available() else 'cpu')))")
        try:
            result = subprocess.run([inference_python(), "-c", script], capture_output=True,
                                    text=True, timeout=30)
            if result.returncode == 0:
                return json.loads(result.stdout)
            return {"installed": False, "version": None, "device": None,
                    "error": result.stderr[-500:]}
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            return {"installed": False, "version": None, "device": None, "error": str(error)}
    if importlib.util.find_spec("torch") is None:
        return {"installed": False, "version": None, "device": None}
    try:
        import torch
    except Exception as error:
        return {"installed": False, "version": None, "device": None, "error": str(error)}
    if torch.cuda.is_available():
        device = "cuda"
    elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        device = "mps"
    else:
        device = "cpu"
    return {"installed": True, "version": torch.__version__, "device": device}


def doctor():
    from .registry import TOOLS

    tools = []
    for tool in TOOLS:
        status = tool.schema()
        setup = status["setup"]
        tools.append({
            "name": tool.name,
            "title": tool.title,
            **{key: status[key] for key in ("available", "missing", "readiness", "unsupported_reason") if key in status},
            "basic": not tool.extra and not tool.models and not tool.external,
            "downloadable": bool(setup["automatic"]),
            "manual": [step["label"] for step in setup["manual"]],
            "steps": [step["label"] for step in setup["automatic"]] + [step["label"] for step in setup["manual"]],
        })
    return {
        "version": __version__,
        "python": sys.version.split()[0],
        "ffmpeg": binary_path("ffmpeg"),
        "ffprobe": binary_path("ffprobe"),
        "torch": torch_status(),
        "interfaces": {
            name: importlib.util.find_spec(module) is not None
            for name, module in [("api_webui", "fastapi"), ("mcp", "mcp")]
        },
        "tools": tools,
    }


def binary_path(name):
    try:
        return executable(name)
    except FileNotFoundError:
        return None


def _binary_line(name, path):
    if path:
        return f"{name}  {path}"
    return f"{name}  未找到。视频和音频工具暂不可用。"


def _tool_lines(tool):
    if tool["available"]:
        return [f"  {tool['title']}  已就绪"]
    if tool.get("unsupported_reason"):
        return [f"  {tool['title']}  不可用：{tool['unsupported_reason']}"]
    steps = tool.get("steps") or []
    if len(steps) <= 1:
        return [f"  {tool['title']}  {steps[0] if steps else '未准备'}"]
    return [f"  {tool['title']}", *(f"    {step}" for step in steps)]


def startup_report(report):
    """Readable checklist for the same facts as doctor(). Does not install or download."""
    basic = [tool for tool in report["tools"] if tool["basic"]]
    ready = sum(bool(tool["available"]) for tool in basic)
    torch = report["torch"]
    if torch.get("installed"):
        torch_line = f"PyTorch  {torch['version']}  {torch['device']}"
    else:
        torch_line = "PyTorch  未安装。基础处理不需要 PyTorch。"
    lines = [
        f"Open MediaKit {report['version']}",
        f"Python  {report['python']}",
        _binary_line("FFmpeg", report["ffmpeg"]),
        _binary_line("FFprobe", report["ffprobe"]),
        torch_line,
        "",
        "接口",
        f"  API / WebUI  {'已安装' if report['interfaces']['api_webui'] else '未安装'}",
        f"  MCP          {'已安装' if report['interfaces']['mcp'] else '未安装'}",
        "",
        f"基础处理  {ready}/{len(basic)} 可用",
        "",
        "模型工具",
    ]
    for tool in report["tools"]:
        if not tool["basic"]:
            lines.extend(_tool_lines(tool))
    return "\n".join(lines)


def local_run(name, inputs, parameters, destination):
    destination = Path(destination or ("output/" + uuid.uuid4().hex)).expanduser().resolve()
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError("输出目录必须为新目录或空目录")
    result = execute(name, inputs, parameters, destination)
    if isinstance(result, Path) and not result.is_relative_to(destination):
        shutil.copyfile(result, destination / result.name)
    return {
        "tool": name,
        "status": "succeeded",
        "result": public_result(result, destination),
        "output_dir": str(destination),
        "artifacts": [
            str(path.relative_to(destination))
            for path in sorted(destination.rglob("*"))
            if path.is_file()
        ],
    }


def skill_source():
    packaged = Path(__file__).with_name("skills") / "open-mediakit"
    checkout = Path(__file__).resolve().parents[2] / "skills/open-mediakit"
    return packaged if packaged.is_dir() else checkout


def domain(argv):
    if len(argv) < 2 or argv[1] in {"--help", "-h"}:
        output({"tools": list_tools(argv[0])})
        return
    name = argv[0] + "." + argv[1].replace("-", "_")
    tool = get_tool(name)
    if "--schema" in argv[2:]:
        output(tool.schema())
        return
    parser = argparse.ArgumentParser(
        prog="mediakit " + " ".join(argv[:2]), description=tool.description
    )
    parser.add_argument("--output-dir")
    for key, schema in tool.inputs.items():
        parser.add_argument(
            "--" + key.replace("_", "-"),
            required=True,
            nargs="+" if schema["type"] == "array" else None,
            help=schema["title"],
        )
    for key, schema in tool.parameters.items():
        kind = schema["type"]
        kwargs = {
            "help": schema["title"],
            "default": argparse.SUPPRESS,
            "required": key in tool.required,
        }
        if kind == "boolean":
            kwargs["action"] = argparse.BooleanOptionalAction
        else:
            kwargs["type"] = {"integer": int, "number": float, "array": json.loads}.get(kind, str)
            if "enum" in schema:
                kwargs["choices"] = schema["enum"]
        parser.add_argument("--" + key.replace("_", "-"), **kwargs)
    args = vars(parser.parse_args(argv[2:]))
    destination = args.pop("output_dir")
    inputs = {key: args.pop(key) for key in tool.inputs}
    output(local_run(name, inputs, args, destination))


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])
    if argv[0] in {"serve", "web", "mcp", "worker"}:
        module = {"mcp": "mcp_server", "worker": "redis_queue"}.get(argv[0], "server")
        sys.argv = ["mediakit " + argv[0], *argv[1:]]
        import importlib

        importlib.import_module("open_mediakit." + module).main()
        return 0
    if argv[0] in {"image", "video", "audio"}:
        domain(argv)
        return 0
    parser = argparse.ArgumentParser(prog="mediakit", description="工具发现、统一调用和服务管理")
    commands = parser.add_subparsers(dest="command", required=True)
    tools = commands.add_parser("tools")
    tools.add_argument("--domain", choices=["image", "video", "audio"])
    schema = commands.add_parser("schema")
    schema.add_argument("tool")
    commands.add_parser("doctor")
    run = commands.add_parser("run")
    run.add_argument("tool")
    run.add_argument("--inputs", type=json.loads, required=True)
    run.add_argument("--parameters", type=json.loads, default={})
    run.add_argument("--output-dir")
    skills = commands.add_parser("skills")
    skills.add_argument("action", choices=["show", "install"])
    skills.add_argument("--path", type=Path, help="安装到指定父目录；拒绝覆盖已有 Skill")
    remote = commands.add_parser("remote")
    remote.add_argument("--api-url")
    remote_commands = remote.add_subparsers(dest="action", required=True)
    remote_tools = remote_commands.add_parser("tools")
    remote_tools.add_argument("--domain")
    remote_commands.add_parser("queue", help="查看队列后端、连接和 worker 状态")
    remote_jobs = remote_commands.add_parser("jobs", help="查看任务列表，找回已有任务 ID")
    remote_jobs.add_argument("--limit", type=int, default=50)
    remote_jobs.add_argument("--include-active", action="store_true", help="保留全部进行中任务")
    upload = remote_commands.add_parser("upload")
    upload.add_argument("path", type=Path)
    submit = remote_commands.add_parser("submit")
    submit.add_argument("tool")
    submit.add_argument("--inputs", type=json.loads, required=True)
    submit.add_argument("--parameters", type=json.loads, default={})
    job = remote_commands.add_parser("job")
    job.add_argument("id")
    job.add_argument("--wait", action="store_true")
    job.add_argument("--timeout", type=int, default=7200)
    cancel = remote_commands.add_parser("cancel")
    cancel.add_argument("id")
    download = remote_commands.add_parser("download")
    download.add_argument("id")
    download.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "tools":
        output({"tools": list_tools(args.domain)})
    elif args.command == "schema":
        output(get_tool(args.tool).schema())
    elif args.command == "doctor":
        output(doctor())
    elif args.command == "run":
        output(local_run(args.tool, args.inputs, args.parameters, args.output_dir))
    elif args.command == "skills":
        source = skill_source()
        if args.action == "show":
            print((source / "SKILL.md").read_text(encoding="utf-8"))
        else:
            if not args.path:
                parser.error("安装 Skill 需要 --path 指定目标父目录")
            destination = args.path.expanduser().resolve() / source.name
            if destination.exists():
                raise ValueError("目标 Skill 已存在，拒绝覆盖")
            shutil.copytree(source, destination)
            output({"installed": str(destination)})
    elif args.command == "remote":
        client = Client(args.api_url)
        if args.action == "tools":
            result = client.tools(args.domain)
        elif args.action == "queue":
            result = client.queue()
        elif args.action == "jobs":
            result = client.jobs(args.limit, include_active=args.include_active)
        elif args.action == "upload":
            result = client.upload(args.path)
        elif args.action == "submit":
            result = client.submit(args.tool, args.inputs, args.parameters)
        elif args.action == "job":
            result = (
                client.wait(args.id, timeout=args.timeout) if args.wait else client.job(args.id)
            )
        elif args.action == "cancel":
            result = client.cancel(args.id)
        else:
            result = client.download(args.id, args.output)
        output(result)
        if args.action == "job" and result["status"] in {"failed", "cancelled"}:
            return 1
    return 0
