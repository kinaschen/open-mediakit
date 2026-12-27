"""Explicit preparation in one shared Python; no per-tool virtual environments."""
from __future__ import annotations

import importlib
from functools import lru_cache
import platform
from importlib.metadata import requires
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from . import configuration

DEMUCS_PACKAGES = ("demucs==4.1.0",)


def run(command, progress, on_process=None, *, cwd=None, env=None):
    from .preparation_context import check_cancelled

    check_cancelled()
    process = subprocess.Popen(
        [str(part) for part in command], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        errors="replace", start_new_session=os.name != "nt",
    )
    if on_process:
        on_process(process)
    tail = []
    assert process.stdout is not None
    for line in process.stdout:
        value = " ".join(line.split())
        if value:
            tail.append(value)
            del tail[:-12]
            progress(value[:240])
    check_cancelled()
    if process.wait():
        raise RuntimeError("安装或校验未完成：" + "；".join(tail[-6:]))
    importlib.invalidate_caches()


def inference_python() -> str:
    """All media tasks and optional tools use this same interpreter."""
    # Resolving symlinks here would turn a venv's Python into the base Python.
    return str(Path(configuration.get("OPEN_MEDIAKIT_PYTHON") or sys.executable).expanduser())


@lru_cache(maxsize=8)
def _external_platform(python):
    script = "import platform; print(platform.system(), platform.machine())"
    result = subprocess.run([python, "-c", script], capture_output=True, text=True, timeout=5, check=True)
    system, machine = result.stdout.strip().split()
    return system, machine


def unsupported_runtime(missing):
    """Only block missing runtimes. Custom builds already present take precedence."""
    demucs = "prepare demucs runtime" in missing
    if not demucs and "install package: torch" not in missing:
        return None
    python = inference_python()
    try:
        system, machine = ((platform.system(), platform.machine()) if python == sys.executable
                           else _external_platform(python))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None  # An unreachable interpreter is a configuration issue.
    arch = machine.lower()
    if system == "Darwin" and arch == "x86_64":
        if demucs:
            return "Intel Mac 上 Demucs 4.1 要求 NumPy < 2，与本项目的 NumPy ≥ 2 冲突。"
        return "Intel Mac 没有与本项目 NumPy 2 兼容的官方 PyTorch 安装包。"
    if system == "Linux" and arch in {"armv6l", "armv7l", "i386", "i686", "riscv64", "ppc64le", "s390x"}:
        component = "Demucs 的 sphn 依赖" if demucs else "PyTorch"
        return f"Linux {machine} 缺少{component}的官方预编译包，请切换到已配置依赖的推理环境。"
    return None


def _installed_packages(python):
    script = ("import importlib.metadata as m,json; result={}; "
              "names=('torch','torchaudio','torchvision','fastapi','mcp','redis','funasr');\n"
              "for name in names:\n"
              " try: result[name]=m.version(name)\n"
              " except m.PackageNotFoundError: pass\n"
              "print(json.dumps(result))")
    try:
        result = subprocess.run([python, "-c", script], capture_output=True, text=True, timeout=15)
        if result.returncode:
            raise ValueError("公共 Python 环境无法运行，请检查环境设置")
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise ValueError("无法检查公共 Python 环境：" + str(error)) from error


def _environment_changed(python):
    _probes.clear()
    _external_platform.cache_clear()
    config = configuration.settings_path()
    if config:
        config.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=config.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"python": python, "changed": time.time_ns()}, stream)
        temporary.replace(config.parent / "environment.json")


def _shared_dependencies(installed):
    # Resolve optional inference dependencies together with the installed API/MCP
    # interfaces, so pip cannot silently leave those interfaces incompatible.
    extras = {extra for extra, package in (("server", "fastapi"), ("mcp", "mcp"),
              ("service", "redis"), ("offline-asr", "funasr")) if package in installed}
    dependencies = []
    for specification in requires("open-mediakit") or []:
        requirement, _, marker = specification.partition(";")
        if not marker or extras.intersection(re.findall(r"extra\s*==\s*['\"]([^'\"]+)", marker)):
            dependencies.append(requirement.strip())
    return dependencies


def _pip_with_fallback(command, progress, on_process, *, explicit_source=False):
    from .network import package_sources, source_error

    index = command.index("--index-url") + 1
    selected = command[index]
    sources = [selected] if explicit_source else package_sources(primary=selected)
    for number, source in enumerate(sources):
        command[index] = source
        try:
            run(command, progress, on_process)
            return
        except RuntimeError as error:
            if number + 1 == len(sources) or not source_error(error):
                raise
            progress("当前 Python 包源未能完成请求，保留缓存并尝试：" + sources[number + 1])


def install_shared(packages, progress, on_process=None, *, index_url=None, project_dependencies=True):
    """Keep existing Torch/CUDA versions; install only in the selected Python."""
    python = inference_python()
    from .network import package_index
    installed = _installed_packages(python)
    protected = {name: installed[name] for name in ("torch", "torchaudio", "torchvision")
                 if name in installed}
    try:
        run([python, "-m", "pip", "--version"], progress, on_process)
    except RuntimeError:
        run([python, "-m", "ensurepip", "--upgrade"], progress, on_process)
    progress("使用公共 Python 环境：" + python)
    if protected.get("torch"):
        progress("复用已有 PyTorch " + protected["torch"] + "，不自动更换 CUDA 版本")
    with tempfile.TemporaryDirectory() as work:
        constraints = Path(work) / "installed-torch.txt"
        constraints.write_text("".join(f"{name}=={version}\n" for name, version in protected.items()))
        command = [python, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                   "--index-url", index_url or package_index(), "--timeout", "60", "--retries", "3"]
        if protected:
            command += ["--constraint", constraints]
        dependencies = _shared_dependencies(installed) if project_dependencies else []
        command += list(dict.fromkeys([*dependencies, *packages]))
        # Check whether the complete dependency set needs an install.
        report = Path(work) / "plan.json"
        probe_command = [*command, "--dry-run", "--report", report]
        _pip_with_fallback(probe_command, progress, on_process, explicit_source=index_url is not None)
        command[command.index("--index-url") + 1] = probe_command[probe_command.index("--index-url") + 1]
        if report.is_file() and not json.loads(report.read_text())["install"]:
            progress("公共环境中的依赖已满足要求，直接复用")
            return
        _environment_changed(python)
        try:
            _pip_with_fallback(command, progress, on_process, explicit_source=index_url is not None)
        finally:
            # A failed or cancelled pip command may have modified some packages.
            _environment_changed(python)


def install_inference(packages, progress, on_process=None):
    if any(value.startswith("torch") for value in packages) and "torch" not in _installed_packages(inference_python()):
        from .network import source_error, torch_sources

        sources = torch_sources()
        for number, source in enumerate(sources):
            progress("首次准备 PyTorch，使用专用源：" + source)
            try:
                install_shared(["torch>=2.2,<3"], progress, on_process, index_url=source,
                               project_dependencies=False)
                break
            except RuntimeError as error:
                if number + 1 == len(sources) or not source_error(error):
                    raise
                progress("PyTorch 专用源连接失败，保留相同 CPU/CUDA 构建并尝试其他来源")
    install_shared(["torch>=2.2,<3", *packages], progress, on_process)
    imports = "import cv2, numpy, PIL, jsonschema, scenedetect, torch"
    if any(value.startswith("funasr") for value in packages):
        imports += ", funasr, modelscope, kaldi_native_fbank"
    run([inference_python(), "-c", imports], progress, on_process)


def inference_modules_ready(modules) -> bool:
    python = inference_python()
    if python == sys.executable:
        return all(importlib.util.find_spec(name) is not None for name in modules)
    key = (python, *modules)
    cached = _probes.get(key)
    if cached and time.monotonic() - cached[0] < 15:
        return cached[1]
    try:
        script = ("import importlib.util,json; print(json.dumps(all(importlib.util.find_spec(name) "
                  f"is not None for name in {tuple(modules)!r})))")
        result = subprocess.run([python, "-c", script], capture_output=True, text=True, timeout=10)
        ready = result.returncode == 0 and json.loads(result.stdout) is True
    except (OSError, subprocess.TimeoutExpired, ValueError):
        ready = False
    _probes[key] = (time.monotonic(), ready)
    return ready


def install_demucs(phase, progress, on_process=None):
    if phase == "install":
        from .audio_separation import runtime_ready

        if runtime_ready():
            progress("复用公共环境中已有的 Demucs 4.1")
            return
        install_shared(DEMUCS_PACKAGES, progress, on_process)
    elif phase == "check":
        run([inference_python(), "-c", "import demucs, torch, sphn; print(torch.__version__)"],
            progress, on_process)
        run([inference_python(), "-m", "demucs", "--help"], progress, on_process)
    else:
        raise ValueError("未知的运行环境准备步骤")


def install_ffmpeg(progress, on_process=None):
    install_shared(["static-ffmpeg>=3,<4"], progress, on_process)
    root = configuration.runtime_directory()
    root.mkdir(parents=True, exist_ok=True)
    result = root / "ffmpeg-binaries.json"
    script = ("import json; from pathlib import Path; "
              "from static_ffmpeg.run import get_or_fetch_platform_executables_else_raise as fetch; "
              f"Path({str(result)!r}).write_text(json.dumps(fetch()))")
    run([inference_python(), "-c", script], progress, on_process)
    ffmpeg, ffprobe = json.loads(result.read_text())
    for binary in (ffmpeg, ffprobe):
        run([binary, "-version"], progress, on_process)
    configuration.save({"FFMPEG_BIN": ffmpeg, "FFPROBE_BIN": ffprobe})


_probes: dict[tuple, tuple[float, bool]] = {}
