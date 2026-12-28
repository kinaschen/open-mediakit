"""Explicit download sources; never change the machine's global package settings."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import platform
import shutil
import re
import subprocess
import time
import urllib.request

from . import configuration

PYPI = "https://pypi.org/simple"
TUNA = "https://pypi.tuna.tsinghua.edu.cn/simple"
USTC = "https://mirrors.ustc.edu.cn/pypi/simple"
TORCH = "https://download.pytorch.org/whl"
SJTU_TORCH = "https://mirror.sjtu.edu.cn/pytorch-wheels"


def probe_source(url, timeout=5):
    started = time.monotonic()
    try:
        request = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                return None
        return time.monotonic() - started
    except (OSError, ValueError):
        return None


def choose_source(profile, candidates, *, probe=probe_source):
    """Race small index requests, not package downloads or geographic lookups."""
    ordered = list(dict.fromkeys(candidates))
    if profile == "global":
        ordered = ordered[:1]
    with ThreadPoolExecutor(max_workers=len(ordered)) as executor:
        results = list(executor.map(probe, ordered))
    available = [(elapsed, url) for url, elapsed in zip(ordered, results) if elapsed is not None]
    if not available:
        raise ValueError("下载源暂时无法连接，请检查 DNS、代理和网络，或指定其他 HTTPS 软件源")
    if profile == "china" and len(ordered) > 1:
        mirrors = [(elapsed, url) for elapsed, url in available if url != ordered[0]]
        available = mirrors or available
    return min(available)[1]


def package_index():
    default = TUNA if configuration.get("OPEN_MEDIAKIT_NETWORK", "global") == "china" else PYPI
    return configuration.get("OPEN_MEDIAKIT_PIP_INDEX_URL", default)


def package_sources(profile=None, primary=None):
    profile = profile or configuration.get("OPEN_MEDIAKIT_NETWORK", "global")
    primary = primary or package_index()
    if primary not in {PYPI, TUNA, USTC} or profile == "global":
        return [primary]
    return list(dict.fromkeys([primary, *([TUNA, USTC, PYPI] if profile == "china" else [PYPI, TUNA, USTC])]))


def source_error(message):
    return bool(re.search(r"timeout|timed out|could not fetch|connection|network|no matching distribution|could not find a version", str(message), re.I))


def torch_build():
    """Choose a conservative official CUDA build from the installed driver."""
    if platform.system() != "Linux":
        return None
    smi = shutil.which("nvidia-smi")
    if not smi and Path("/usr/lib/wsl/lib/nvidia-smi").is_file():
        smi = "/usr/lib/wsl/lib/nvidia-smi"
    try:
        result = subprocess.run([smi or "nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                                capture_output=True, text=True, timeout=5)
        driver = int(result.stdout.strip().splitlines()[0].split(".")[0])
        if result.returncode:
            return "cpu"
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return "cpu"
    for minimum, build in ((580, "cu130"), (570, "cu128"), (560, "cu126"), (550, "cu124"), (525, "cu121")):
        if driver >= minimum:
            return build
    raise ValueError("NVIDIA 驱动过旧；请升级驱动，或在环境设置中选择 PyTorch CPU 源")


def torch_index():
    configured = configuration.get("OPEN_MEDIAKIT_TORCH_INDEX_URL")
    if configured:
        return configured
    build = torch_build()
    if build is None:
        return package_index()
    root = SJTU_TORCH if configuration.get("OPEN_MEDIAKIT_NETWORK") == "china" else TORCH
    return root + "/" + build


def torch_sources():
    selected = torch_index().rstrip("/")
    for root in (TORCH, SJTU_TORCH):
        if selected.startswith(root + "/"):
            build = selected[len(root) + 1:]
            if "/" not in build and build in {"cpu", "cu121", "cu124", "cu126", "cu128", "cu130", "cu132"}:
                other = (SJTU_TORCH if root == TORCH else TORCH) + "/" + build
                if configuration.get("OPEN_MEDIAKIT_NETWORK", "global") == "global" and root == TORCH:
                    return [selected]
                return [selected, other]
    return [selected]


def model_sources(url):
    proxy = configuration.get("OPEN_MEDIAKIT_GITHUB_PROXY").rstrip("/")
    if proxy and url.startswith(("https://github.com/", "https://raw.githubusercontent.com/",
                                 "https://media.githubusercontent.com/")):
        return [proxy + "/" + url, url]
    return [url]
