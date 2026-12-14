from __future__ import annotations

import argparse
import hashlib
import importlib.util
from importlib.metadata import PackageNotFoundError, version
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .configuration import get as setting

from .media_tools import ffmpeg_command, require_ok, resolve_existing_path, run_command
from .models import model_file

DEFAULT_MODEL = "htdemucs_ft"
WEIGHTS = (
    "f7e0c4bc-ba3fe64a.th",
    "d12395a8-e57c48e6.th",
    "92cfc3b6-ef3bcb9c.th",
    "04573f0d-f3cf25b2.th",
)
BAG_YAML = """models: ['f7e0c4bc', 'd12395a8', '92cfc3b6', '04573f0d']
weights: [
  [1., 0., 0., 0.],
  [0., 1., 0., 0.],
  [0., 0., 1., 0.],
  [0., 0., 0., 1.],
]
"""
WEIGHT_URL = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/"


@dataclass(frozen=True)
class SeparationResult:
    vocals_path: Path
    bgm_path: Path
    stems_dir: Path
    device: str


def repository_directory() -> Path:
    configured = setting("OPEN_MEDIAKIT_DEMUCS_REPO")
    if configured:
        return Path(configured).expanduser().resolve()
    return model_file("demucs")


def runtime_python() -> str:
    from .managed_runtimes import inference_python

    return inference_python()


def runtime_ready() -> bool:
    """Check the interpreter used for separation, without importing Torch or downloading."""
    modules = ("demucs", "torch", "sphn")
    if runtime_python() == sys.executable:
        try:
            compatible = tuple(int(part) for part in version("demucs").split(".")[:2]) >= (4, 1)
            return compatible and all(importlib.util.find_spec(name) is not None for name in modules)
        except (PackageNotFoundError, ValueError):
            return False
    try:
        result = subprocess.run(
            [runtime_python(), "-c", "import importlib.util,importlib.metadata,json; "
             "compatible=tuple(int(p) for p in importlib.metadata.version('demucs').split('.')[:2]) >= (4,1); "
             "print(json.dumps(compatible and all("
             "importlib.util.find_spec(name) is not None "
             "for name in ('demucs','torch','sphn'))))"],
            capture_output=True, text=True, timeout=5,
        )
        return result.returncode == 0 and json.loads(result.stdout) is True
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False


def _checksum_ok(path: Path, checksum: str) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().startswith(checksum)


def repository_ready(path: Path | None = None) -> bool:
    directory = path or repository_directory()
    names = ("htdemucs_ft.yaml", *WEIGHTS)
    return all((directory / name).is_file() and (directory / name).stat().st_size > 0 for name in names)


def install_demucs_model(output: Path | None = None, *, progress=None) -> Path:
    """Download the htdemucs_ft bag. Separation never calls this."""
    target = (output or repository_directory()).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    yaml_path = target / "htdemucs_ft.yaml"
    if not yaml_path.is_file():
        yaml_path.write_text(BAG_YAML, encoding="utf-8")
    progress = progress or (lambda message: None)
    for index, name in enumerate(WEIGHTS, 1):
        destination = target / name
        checksum = name.split("-", 1)[1].removesuffix(".th")
        if _checksum_ok(destination, checksum):
            progress(f"复用 Demucs 权重（{index}/{len(WEIGHTS)}）：{name}")
            continue
        temporary = destination.with_suffix(".partial")
        try:
            from .downloads import download

            progress(f"下载 Demucs 权重（{index}/{len(WEIGHTS)}）：{name}")
            download(WEIGHT_URL + name, temporary, lambda message: None,
                     transfer_info={"file": name, "file_index": index, "file_count": len(WEIGHTS)})
            if not _checksum_ok(temporary, checksum):
                raise RuntimeError(f"Demucs 权重校验失败：{name}")
            temporary.replace(destination)
            progress(f"Demucs 权重已校验（{index}/{len(WEIGHTS)}）：{name}")
        finally:
            temporary.unlink(missing_ok=True)
    if not repository_ready(target):
        raise RuntimeError(f"Demucs 模型目录不完整：{target}")
    return target


def resolve_device(requested: str = "auto") -> str:
    if requested != "auto":
        return requested
    if runtime_python() != sys.executable:
        result = subprocess.run(
            [runtime_python(), "-c", "import torch; print('cuda' if torch.cuda.is_available() "
             "else 'mps' if getattr(torch.backends, 'mps', None) and "
             "torch.backends.mps.is_available() else 'cpu')"],
            capture_output=True, text=True, timeout=30,
        )
        device = result.stdout.strip()
        if result.returncode != 0 or device not in {"cpu", "cuda", "mps"}:
            raise RuntimeError("无法检测 Demucs 运行环境的设备，请检查 OPEN_MEDIAKIT_PYTHON")
        return device
    if importlib.util.find_spec("torch") is None:
        return "cpu"
    import torch

    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def demucs_command(
    audio_path: Path,
    output_dir: Path,
    device: str,
    model: str = DEFAULT_MODEL,
    *,
    segment: float | None = None,
    include_stems: bool = False,
    repository: Path,
) -> list[str]:
    command = [
        runtime_python(),
        "-m",
        "demucs",
        "--repo",
        str(repository),
        "--device",
        device,
        "-n",
        model,
        "-o",
        str(output_dir),
    ]
    if segment is not None:
        command.extend(["--segment", str(segment)])
    if not include_stems:
        command.extend(["--two-stems", "vocals"])
    command.append(str(audio_path))
    return command


def separate_audio(
    input_path: Path,
    output_dir: Path,
    device: str = "auto",
    model: str = DEFAULT_MODEL,
    segment: float | None = None,
    cancellation=None,
    *,
    repository: Path,
    include_stems: bool = False,
) -> SeparationResult:
    """Separate vocals and BGM; optionally retain Demucs's intermediate stems."""
    if not runtime_ready():
        raise ValueError(
            "Demucs 运行环境未准备好：请安装 Demucs 4.1、torch 和 sphn，"
            "或设置 OPEN_MEDIAKIT_PYTHON 指向已安装它们的 Python。"
        )
    repository = Path(repository).expanduser().resolve()
    if not repository.is_dir():
        raise ValueError("请用 --repo 提供含 YAML 和全部权重的本地 Demucs 模型目录")
    if not model or Path(model).name != model:
        raise ValueError("模型名称不能包含路径")
    source = resolve_existing_path(input_path)
    output_dir = output_dir.expanduser().resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError("分离输出目录须为空，避免覆盖已有结果")
    output_dir.mkdir(parents=True, exist_ok=True)
    audio_path = output_dir / "extracted_audio.wav"

    extract_result = run_command(
        ffmpeg_command(
            "-y",
            "-i",
            str(source),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(audio_path),
        ),
        cancellation=cancellation,
    )
    require_ok(extract_result, "提取原始音频")

    actual_device = resolve_device(device)
    separation_result = run_command(
        demucs_command(audio_path, output_dir, actual_device, model, segment=segment,
                       include_stems=include_stems, repository=repository),
        cancellation=cancellation,
    )
    require_ok(separation_result, "Demucs 四轨分离")

    stems_dir = output_dir / model / audio_path.stem
    vocals_path = stems_dir / "vocals.wav"
    bgm_source = stems_dir / ("no_vocals.wav" if not include_stems else "drums.wav")
    if not vocals_path.is_file() or not bgm_source.is_file():
        raise RuntimeError("Demucs 输出不完整：缺少人声或伴奏文件")
    bgm_path = stems_dir / "clean_bgm.wav"
    if include_stems:
        bass_path = stems_dir / "bass.wav"
        other_path = stems_dir / "other.wav"
        missing = [path.name for path in (bass_path, other_path) if not path.is_file()]
        if missing:
            raise RuntimeError(f"Demucs 输出不完整：{', '.join(missing)}")
        mix_result = run_command(
            ffmpeg_command("-y", "-i", str(bgm_source), "-i", str(bass_path), "-i", str(other_path),
                           "-filter_complex", "amix=inputs=3:duration=first:dropout_transition=2", str(bgm_path)),
            cancellation=cancellation,
        )
        require_ok(mix_result, "合成纯净 BGM")
    else:
        bgm_source.replace(bgm_path)
    return SeparationResult(vocals_path, bgm_path, stems_dir, actual_device)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="分离视频或音频中的人声与 BGM。")
    parser.add_argument("input", type=Path, nargs="?")
    parser.add_argument("-o", "--output", type=Path, default=Path("output/separated"))
    parser.add_argument(
        "--device", choices=("auto", "mps", "cuda", "cpu"), default="auto"
    )
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--include-stems", action="store_true", help="额外保留 drums、bass、other 中间分轨")
    parser.add_argument("--repo", type=Path, help="模型目录，默认是模型根目录下的 demucs")
    parser.add_argument("--download-model", action="store_true", help="下载 htdemucs_ft 到模型目录；分离任务不会下载")
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    if args.download_model:
        print(f"模型已就绪：{install_demucs_model(args.repo)}")
        return
    if args.input is None:
        raise SystemExit("请提供输入文件，或使用 --download-model")
    result = separate_audio(
        args.input, args.output, args.device, args.model, repository=args.repo or repository_directory(),
        include_stems=args.include_stems,
    )
    print(f"设备：{result.device}")
    print(f"人声：{result.vocals_path}")
    print(f"BGM：{result.bgm_path}")


if __name__ == "__main__":
    main()
