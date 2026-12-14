"""Allowlisted workspace settings shared by the server and its media workers."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit

FIELDS = [
    ("OPEN_MEDIAKIT_NETWORK", "网络区域", "下载与网络", "network"),
    ("OPEN_MEDIAKIT_PIP_INDEX_URL", "Python 包源（HTTPS）", "下载与网络", "url"),
    ("OPEN_MEDIAKIT_TORCH_INDEX_URL", "PyTorch 专用源（HTTPS，可留空自动选择）", "下载与网络", "url"),
    ("OPEN_MEDIAKIT_GITHUB_PROXY", "自有或可信 GitHub 下载代理（可选 HTTPS 前缀）", "下载与网络", "url"),
    ("OPEN_MEDIAKIT_DOWNLOAD_TIMEOUT", "下载连接与读取超时（秒，10–300）", "下载与网络", "timeout"),
    ("OPEN_MEDIAKIT_DOWNLOAD_ATTEMPTS", "下载尝试次数（1–6）", "下载与网络", "attempts"),
    ("OPEN_MEDIAKIT_PYTHON", "公共 Python 环境（留空使用服务环境）", "公共运行环境", "file"),
    ("OPEN_MEDIAKIT_MODEL_DIR", "模型根目录", "存储", "path"),
    ("OPEN_MEDIAKIT_RUNTIME_DIR", "程序与下载缓存目录", "存储", "path"),
    ("FFMPEG_BIN", "FFmpeg 程序", "视频引擎", "file"),
    ("FFPROBE_BIN", "FFprobe 程序", "视频引擎", "file"),
    ("IMAGE_INPAINT_MODEL_PATH", "LaMa 权重文件", "模型路径", "file"),
    ("OFFLINE_ASR_MODEL_DIR", "SenseVoice 模型目录", "模型路径", "path"),
    ("OFFLINE_ASR_VAD_DIR", "FSMN-VAD 模型目录", "模型路径", "path"),
    ("OPEN_MEDIAKIT_DEMUCS_REPO", "Demucs 模型目录", "Demucs", "path"),
]
NETWORK_FIELDS = {name for name, _, group, _ in FIELDS if group == "下载与网络"}
_path: Path | None = None
_lock = threading.RLock()


def configure(path: Path) -> None:
    global _path
    _path = path.expanduser().resolve()


def settings_path() -> Path | None:
    value = os.getenv("OPEN_MEDIAKIT_CONFIG_FILE")
    return _path or (Path(value).expanduser().resolve() if value else None)


def saved() -> dict:
    path = settings_path()
    if path is None or not path.is_file():
        return {}
    with _lock:
        return json.loads(path.read_text(encoding="utf-8"))


def get(name: str, default: str = "") -> str:
    # An explicitly cleared field also overrides an inherited environment variable.
    value = saved().get(name, os.getenv(name, default))
    return value or default


def save(values: dict) -> None:
    known = {name: kind for name, _, _, kind in FIELDS}
    if not isinstance(values, dict) or set(values) - known.keys():
        raise ValueError("包含不支持的环境设置")
    normalized = {}
    for name, value in values.items():
        if not isinstance(value, str) or len(value) > 4096 or "\x00" in value:
            raise ValueError("环境设置必须为有效文本")
        value = value.strip()
        if known[name] == "network" and value not in {"", "auto", "global", "china"}:
            raise ValueError("网络区域须为 auto、global 或 china")
        if value and known[name] == "url":
            parsed = urlsplit(value)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment or any(char.isspace() for char in value):
                raise ValueError("下载源须为不含账号密码的有效 HTTPS 地址")
        if value and known[name] in {"timeout", "attempts"}:
            low, high = (10, 300) if known[name] == "timeout" else (1, 6)
            if not value.isdigit() or not low <= int(value) <= high:
                raise ValueError(f"此下载设置须为 {low}–{high} 的整数")
        if value and known[name] in {"path", "file"}:
            value = str(Path(value).expanduser().absolute())
        if value and name in {"FFMPEG_BIN", "FFPROBE_BIN", "OPEN_MEDIAKIT_PYTHON"}:
            if not Path(value).is_file():
                raise ValueError(f"程序文件不存在：{value}；可留空使用自动安装")
            if name in {"FFMPEG_BIN", "FFPROBE_BIN"}:
                try:
                    result = subprocess.run([value, "-version"], capture_output=True, timeout=10)
                    expected = "ffmpeg" if name == "FFMPEG_BIN" else "ffprobe"
                    if result.returncode or not result.stdout.lower().startswith(expected.encode() + b" version"):
                        raise ValueError(f"{expected} 程序校验失败，请选择正确的可执行文件")
                except (OSError, subprocess.TimeoutExpired) as error:
                    raise ValueError(f"程序无法运行：{value}；{error}") from error
        normalized[name] = value
    path = settings_path()
    if path is None:
        raise ValueError("服务尚未初始化配置目录")
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        current = saved()
        current.update(normalized)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(current, stream, ensure_ascii=False, indent=2)
            temporary.replace(path)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)


def describe() -> dict:
    values = saved()
    return {"fields": [
        {"name": name, "label": label, "group": group, "kind": kind,
         "value": values.get(name, os.getenv(name, "")),
         "source": "page" if name in values else "environment" if os.getenv(name) else "automatic"}
        for name, label, group, kind in FIELDS
    ]}


def runtime_directory() -> Path:
    from .models import model_directory

    return Path(get("OPEN_MEDIAKIT_RUNTIME_DIR") or model_directory() / ".runtimes").expanduser().resolve()


def worker_environment() -> dict:
    path = settings_path()
    result = {"OPEN_MEDIAKIT_CONFIG_FILE": str(path)} if path else {}
    # An isolated worker can import the installed wheel or editable source without
    # inheriting the service's packages ahead of its own dependencies.
    result["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    return result
