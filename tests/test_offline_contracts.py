import importlib
import json
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from open_mediakit.audio_separation import demucs_command
from open_mediakit.models import catalog
from open_mediakit.offline_asr import validate_model_directory
from open_mediakit.srt import build_srt, split_word_subtitles


def test_modules_import_without_network_or_torch(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("unexpected network connection")
    monkeypatch.setattr(socket.socket, "connect", fail)
    for name in ("image_edit", "image_watermark", "face_blur", "face_parsing", "local_upscale",
                 "video_depth", "video_depth_worker", "video_depth_setup", "video_face_blur", "subtitle_removal", "offline_asr"):
        importlib.import_module(f"open_mediakit.{name}")


def test_demucs_requires_local_repository(monkeypatch, tmp_path):
    command = demucs_command(Path("input.wav"), Path("output"), "cpu", repository=Path("local-models"))
    assert command[command.index("--repo") + 1] == "local-models"
    monkeypatch.delenv("OPEN_MEDIAKIT_DEMUCS_REPO", raising=False)
    monkeypatch.setenv("OPEN_MEDIAKIT_MODEL_DIR", str(tmp_path))
    from open_mediakit.audio_separation import repository_directory, repository_ready

    assert repository_directory() == (tmp_path / "demucs").resolve()
    assert repository_ready(tmp_path) is False


def test_sensevoice_rejects_missing_models_and_preserves_word_times(tmp_path):
    with pytest.raises(ValueError, match="缺少"):
        validate_model_directory(tmp_path)
    words = [{"text": "Hello ", "begin_time": 100, "end_time": 500},
             {"text": "world.", "begin_time": 600, "end_time": 1100}]
    sentences = split_word_subtitles(words)
    assert sentences[0]["begin_time"] == 100
    assert sentences[-1]["end_time"] == 1100
    assert "00:00:00,100 --> 00:00:01,100" in build_srt(sentences)


def test_sensevoice_import_requires_and_preserves_model_path_metadata(tmp_path, monkeypatch):
    from open_mediakit.sensevoice_setup import main

    def deny_network(*args, **kwargs):
        raise AssertionError("offline import attempted network")

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    source = tmp_path / "source"
    vad_source = tmp_path / "vad-source"
    source.mkdir()
    vad_source.mkdir()
    for name in ("model.pt", "config.yaml", "am.mvn", "chn_jpn_yue_eng_ko_spectok.bpe.model"):
        (source / name).write_bytes(b"synthetic fixture")
    for name in ("model.pt", "config.yaml", "am.mvn"):
        (vad_source / name).write_bytes(b"synthetic fixture")
    with pytest.raises(ValueError, match="configuration.json"):
        validate_model_directory(source, vad_source)
    metadata = {"file_path_metas": {
        "init_param": "model.pt", "tokenizer_conf": {
            "bpemodel": "chn_jpn_yue_eng_ko_spectok.bpe.model"}}}
    vad_metadata = {"file_path_metas": {"init_param": "model.pt",
                                      "frontend_conf": {"cmvn_file": "am.mvn"}}}
    (source / "configuration.json").write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="fsmn-vad/configuration.json"):
        validate_model_directory(source, vad_source)
    (vad_source / "configuration.json").write_text(json.dumps(vad_metadata))
    target, vad_target = tmp_path / "model", tmp_path / "vad"
    monkeypatch.setattr(sys, "argv", ["setup", "--import-dir", str(source),
                        "--vad-import-dir", str(vad_source), "--output", str(target),
                        "--vad-output", str(vad_target)])
    main()
    assert validate_model_directory(target, vad_target) == target
    assert json.loads((target / "configuration.json").read_text()) == metadata
    assert json.loads((vad_target / "configuration.json").read_text()) == vad_metadata


def test_catalog_and_cli_do_not_require_inference_dependencies():
    items = catalog()
    assert len(items) == 9
    assert len([artifact for item in items for artifact in item["artifacts"]]) == 5
    result = subprocess.run([sys.executable, "-m", "open_mediakit", "models", "list"],
                            check=True, capture_output=True, text=True)
    assert len(json.loads(result.stdout)) == 9
    help_result = subprocess.run([sys.executable, "-m", "open_mediakit", "image-inpaint", "--help"],
                                 check=True, capture_output=True, text=True)
    assert "--region" in help_result.stdout
