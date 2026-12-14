"""Resumable HTTP setup downloads. Never imported by media processing."""
import hashlib
import http.client
import ssl
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.request

from . import configuration
from .configuration import settings_path
from .preparation_context import check_cancelled, transfer


def _download_once(url, target, progress, *, maximum, transfer_info, cache_url, timeout):
    def report(value):
        transfer({**(transfer_info or {}), **value})

    target.parent.mkdir(parents=True, exist_ok=True)
    configuration = settings_path()
    cache = configuration.parent / "downloads" if configuration else target.parent / ".downloads"
    cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(cache_url.encode()).hexdigest()
    partial, metadata = cache / f"{key}.part", cache / f"{key}.json"
    try:
        previous = json.loads(metadata.read_text())
    except (OSError, ValueError):
        previous = {}
    offset = partial.stat().st_size if partial.is_file() else 0
    if offset > maximum:
        partial.unlink()
        offset = 0
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
        validator = previous.get("etag") or previous.get("modified")
        if validator:
            headers["If-Range"] = validator
    check_cancelled()
    try:
        response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)
    except urllib.error.HTTPError as error:
        size = re.fullmatch(r"bytes \*/(\d+)", error.headers.get("Content-Range", ""))
        if error.code == 416 and size and offset == int(size[1]) and offset > 0:
            partial.replace(target)
            metadata.unlink(missing_ok=True)
            report({"received": offset, "total": offset, "speed": 0, "resumed": offset})
            return
        raise
    with response:
        status = response.status
        total = None
        if status == 206:
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+|\*)", response.headers.get("Content-Range", ""))
            if not match or int(match[1]) != offset:
                partial.unlink(missing_ok=True)
                metadata.unlink(missing_ok=True)
                raise ValueError("下载源返回的续传位置无效，请重试")
            total = int(match[3]) if match[3] != "*" else None
        elif status == 200:
            offset = 0
            length = response.headers.get("Content-Length", "")
            total = int(length) if length.isdigit() else None
        else:
            raise ValueError(f"下载源响应异常：HTTP {status}")
        if total and total > maximum:
            raise ValueError("下载文件超过大小限制")
        metadata.write_text(json.dumps({"etag": response.headers.get("ETag"),
                                       "modified": response.headers.get("Last-Modified")}), encoding="utf-8")
        received = offset
        started = time.monotonic()
        previous_update = 0.0
        with partial.open("ab" if offset else "wb") as stream:
            while True:
                check_cancelled()
                chunk = getattr(response, "read1", response.read)(64 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > maximum:
                    raise ValueError("下载文件超过大小限制")
                stream.write(chunk)
                now = time.monotonic()
                if now - previous_update >= 0.25:
                    speed = (received - offset) / max(0.001, now - started)
                    report({"received": received, "total": total, "speed": speed, "resumed": offset})
                    progress(f"下载中 · {received / 1024**2:.1f} MB" + (f" / {total / 1024**2:.1f} MB" if total else ""))
                    previous_update = now
        check_cancelled()
        if total is not None and received != total:
            raise IncompleteDownload("下载连接提前结束，已保留文件，将尝试续传")
        report({"received": received, "total": total, "speed": 0, "resumed": offset})
        partial.replace(target)
        metadata.unlink(missing_ok=True)


class IncompleteDownload(RuntimeError):
    pass


def _wait(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        check_cancelled()
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))


def _number(name, default, low, high):
    try:
        value = int(configuration.get(name, str(default)))
    except ValueError:
        raise ValueError(f"下载设置 {name} 必须为整数") from None
    if not low <= value <= high:
        raise ValueError(f"下载设置 {name} 须为 {low}–{high}")
    return value


def download(url: str, target: Path, progress, *, maximum=2 * 1024**3, transfer_info=None):
    from .network import model_sources

    timeout = _number("OPEN_MEDIAKIT_DOWNLOAD_TIMEOUT", 45, 10, 300)
    attempts = _number("OPEN_MEDIAKIT_DOWNLOAD_ATTEMPTS", 3, 1, 6)
    sources = model_sources(url)
    for attempt in range(attempts):
        check_cancelled()
        source = sources[min(attempt, len(sources) - 1)]
        try:
            return _download_once(source, target, progress, maximum=maximum,
                                  transfer_info=transfer_info, cache_url=url, timeout=timeout)
        except (OSError, http.client.IncompleteRead, IncompleteDownload) as error:
            reason = getattr(error, "reason", error)
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise ValueError("下载源的 HTTPS 证书校验失败，请检查系统时间、证书或代理设置") from error
            permanent = isinstance(error, urllib.error.HTTPError) and error.code not in {408, 429} and error.code < 500
            fallback = source != url and attempt + 1 < attempts
            if (permanent and not fallback) or attempt + 1 == attempts:
                raise RuntimeError("下载未完成，已保留进度；请检查网络或在环境设置中更换下载源。详情：" + str(error)) from error
            progress(f"下载连接中断，保留已有进度；正在重试（{attempt + 2}/{attempts}）" + ("，切换回上游官方源" if fallback else ""))
            _wait(min(2 ** attempt, 4))
