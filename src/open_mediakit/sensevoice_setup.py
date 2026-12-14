"""Explicit one-time SenseVoice setup, separate from offline inference tasks."""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from .offline_asr import MODEL_FILES, VAD_FILES, model_directory, vad_directory, validate_model_directory

SENSEVOICE_ID = "iic/SenseVoiceSmall"
VAD_ID = "iic/speech_fsmn_vad_zh-cn-16k-common-pytorch"


def _find(source: Path, name: str) -> Path | None:
    direct = source / name
    if direct.is_file():
        return direct
    matches = [path for path in source.rglob(name) if path.is_file()]
    return matches[0] if matches else None


def _place(source: Path, target: Path, names: tuple[str, ...]) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in names:
        found = _find(source, name)
        if found is not None:
            shutil.copy2(found, target / name)


def _ready(path: Path, vad: Path) -> bool:
    try:
        validate_model_directory(path, vad)
    except ValueError:
        return False
    return True


def install_sensevoice_model(output: Path | None = None, vad_output: Path | None = None) -> Path:
    """Download SenseVoiceSmall and FSMN-VAD. Transcription never calls this."""
    target = (output or model_directory()).expanduser().resolve()
    vad = (vad_output or vad_directory()).expanduser().resolve()
    if _ready(target, vad):
        return target
    from modelscope import snapshot_download

    if any(not (target / name).is_file() for name in MODEL_FILES):
        _place(Path(snapshot_download(SENSEVOICE_ID)), target, MODEL_FILES)
    if any(not (vad / name).is_file() for name in VAD_FILES):
        _place(Path(snapshot_download(VAD_ID)), vad, VAD_FILES)
    return validate_model_directory(target, vad)


def main() -> None:
    parser = argparse.ArgumentParser(description="准备离线 SenseVoice 与 VAD 模型")
    parser.add_argument("--import-dir", type=Path, help="从已下载的 SenseVoice 目录导入，不联网")
    parser.add_argument("--vad-import-dir", type=Path, help="从已下载的 FSMN-VAD 目录导入")
    parser.add_argument("--download", action="store_true", help="明确授权下载模型；识别任务不会下载")
    parser.add_argument("--output", type=Path, help="默认使用 OFFLINE_ASR_MODEL_DIR")
    parser.add_argument("--vad-output", type=Path, help="默认使用 OFFLINE_ASR_VAD_DIR 或模型根目录下的 fsmn-vad")
    args = parser.parse_args()
    if bool(args.import_dir) == bool(args.download):
        parser.error("请选择 --import-dir 或 --download 其中一种准备方式")
    target = (args.output or model_directory()).expanduser().resolve()
    vad = (args.vad_output or vad_directory()).expanduser().resolve()
    if args.download:
        try:
            print(f"模型已就绪：{install_sensevoice_model(target, vad)}")
        except ValueError as error:
            parser.error(str(error))
        return
    if args.vad_import_dir is None:
        parser.error("导入时请同时提供 --vad-import-dir")
    _place(args.import_dir.expanduser().resolve(), target, MODEL_FILES)
    _place(args.vad_import_dir.expanduser().resolve(), vad, VAD_FILES)
    try:
        print(f"模型已就绪：{validate_model_directory(target, vad)}")
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
