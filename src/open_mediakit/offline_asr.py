"""SenseVoice inference worker. Model loading is strictly local; no cloud fallback."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import wave
from pathlib import Path

from .configuration import get as setting

from .models import model_file
from .srt import split_word_subtitles

DEFAULT_MODEL_DIR = model_file("sensevoice-small")
MODEL_FILES = ("model.pt", "config.yaml", "configuration.json", "am.mvn",
               "chn_jpn_yue_eng_ko_spectok.bpe.model")
VAD_FILES = ("model.pt", "config.yaml", "configuration.json", "am.mvn")
LANGUAGES = {"auto", "zh", "en", "yue", "ja", "ko"}
_TAG = re.compile(r"<\|([^|]+)\|>")


def model_directory() -> Path:
    return Path(setting("OFFLINE_ASR_MODEL_DIR") or model_file("sensevoice-small")).expanduser().resolve()


def vad_directory() -> Path:
    configured = setting("OFFLINE_ASR_VAD_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return model_file("fsmn-vad")


def _missing(path: Path, names: tuple[str, ...]) -> list[str]:
    return [
        name for name in names
        if not (path / name).is_file() or not (path / name).stat().st_size
    ]


def validate_model_directory(path: Path, vad: Path | None = None) -> Path:
    path = path.expanduser().resolve()
    vad_path = (vad or vad_directory()).expanduser().resolve()
    missing = [f"sensevoice-small/{name}" for name in _missing(path, MODEL_FILES)]
    missing.extend(f"fsmn-vad/{name}" for name in _missing(vad_path, VAD_FILES))
    if missing:
        raise ValueError(
            f"离线字幕模型未准备完整（缺少 {', '.join(missing)}）。"
            "请运行 mediakit-setup-sensevoice 导入或下载模型；识别时不会自动下载。"
        )
    return path


def availability() -> tuple[bool, str | None]:
    if any(importlib.util.find_spec(name) is None for name in ("funasr", "kaldi_native_fbank")):
        return False, "服务器未安装离线字幕依赖，请安装 offline-asr 可选依赖"
    try:
        validate_model_directory(model_directory())
    except ValueError as error:
        return False, str(error)
    return True, None


def validate_language(language: str) -> str:
    if language not in LANGUAGES:
        raise ValueError("识别语言须为 auto、zh、en、yue、ja 或 ko。")
    return language


def load_hotwords(extra: list[str] | None = None) -> list[str]:
    """Hotwords protect subtitle boundaries. They do not force token replacements."""
    if not isinstance(extra, (list, type(None))):
        raise ValueError("热词须为字符串列表。")
    words = list(dict.fromkeys(str(word).strip() for word in (extra or []) if str(word).strip()))
    if len(words) > 100 or sum(map(len, words)) > 1000:
        raise ValueError("热词过多，请控制在 100 个词、合计 1000 字符以内。")
    return words


def clean_text(text: str) -> str:
    try:
        from funasr.utils.postprocess_utils import rich_transcription_postprocess

        return rich_transcription_postprocess(text).strip()
    except Exception:
        return _TAG.sub("", text).strip()


def detected_language(raw: str, requested: str) -> str:
    for tag in _TAG.findall(raw):
        if tag in LANGUAGES - {"auto"} or tag == "nospeech":
            return tag
    return requested


def _words_from_result(item: dict) -> list[dict]:
    words = []
    tokens = item.get("words") or []
    times = item.get("timestamp") or []
    for token, span in zip(tokens, times):
        if not isinstance(span, (list, tuple)) or len(span) < 2:
            continue
        text = _TAG.sub("", str(token)).strip()
        start, end = max(0, round(float(span[0]))), max(0, round(float(span[1])))
        if not text or end <= start:
            continue
        words.append({"text": text, "begin_time": start, "end_time": end})
    return words


def wav_duration_ms(path: Path) -> int:
    with wave.open(str(path)) as source:
        rate = source.getframerate() or 1
        return max(1, round(source.getnframes() / rate * 1000))


def convert_results(results: list[dict], *, hotwords=(), fallback_text="", duration_ms=0) -> dict:
    words = [word for item in results for word in _words_from_result(item)]
    sentences = split_word_subtitles(words, protected_phrases=hotwords) if words else []
    if not sentences and fallback_text and duration_ms > 0:
        sentences = [{"text": fallback_text, "begin_time": 0, "end_time": duration_ms}]
    return {"sentences": sentences, "words": words}


def recognize(
    audio_path: Path, model_path: Path, language: str = "zh", hotwords: list[str] | None = None,
    vad_path: Path | None = None,
) -> dict:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["MODELSCOPE_OFFLINE"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    model_path = validate_model_directory(model_path, vad_path)
    vad = (vad_path or vad_directory()).expanduser().resolve()
    language = validate_language(language)
    try:
        from funasr import AutoModel
    except ImportError as error:
        raise RuntimeError("请先安装 offline-asr 可选依赖：uv sync --extra offline-asr") from error
    threads = max(1, min(16, int(os.environ.get("OFFLINE_ASR_THREADS", "2"))))
    try:
        import torch

        torch.set_num_threads(threads)
    except Exception:
        pass
    model = AutoModel(
        model=str(model_path),
        vad_model=str(vad),
        vad_kwargs={"max_single_segment_time": 30000},
        device=setting("OFFLINE_ASR_DEVICE", "cpu"),
        disable_update=True,
        disable_pbar=True,
        trust_remote_code=False,
    )
    hints = load_hotwords(hotwords)
    results = model.generate(
        input=str(audio_path),
        cache={},
        language=language,
        use_itn=True,
        batch_size_s=60,
        merge_vad=True,
        merge_length_s=15,
        output_timestamp=True,
    ) or []
    raw = "\n".join(str(item.get("text") or "") for item in results)
    payload = convert_results(
        results, hotwords=hints, fallback_text=clean_text(raw), duration_ms=wav_duration_ms(audio_path),
    )
    return {**payload, "language": detected_language(raw, language)}


def main() -> None:
    parser = argparse.ArgumentParser(description="离线 SenseVoice 识别子进程")
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--vad-dir", type=Path)
    parser.add_argument("--language", default="zh")
    parser.add_argument("--hotwords", nargs="*", default=[])
    args = parser.parse_args()
    payload = recognize(args.audio, args.model_dir, args.language, args.hotwords, args.vad_dir)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
