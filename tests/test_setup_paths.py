"""Readiness must describe the files and interpreter actually used by a job."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from open_mediakit import audio_separation
from open_mediakit.image_watermark import model_path
from open_mediakit.models import model_file
from open_mediakit.prepare import classify
from open_mediakit.registry import get_tool


def test_lama_override_controls_readiness_and_inference(monkeypatch, tmp_path):
    default = tmp_path / "models"
    default.mkdir()
    custom = tmp_path / "custom.pt"
    monkeypatch.setenv("OPEN_MEDIAKIT_MODEL_DIR", str(default))
    monkeypatch.setenv("IMAGE_INPAINT_MODEL_PATH", str(custom))
    # File presence only: this is not an inference fixture or a downloaded weight.
    with custom.open("wb") as fixture:
        fixture.truncate(205803670)
    assert model_file("big-lama.pt") == model_path() == custom
    assert "model: big-lama.pt" not in get_tool("image.inpaint").availability()["missing"]
    custom.unlink()
    (default / "big-lama.pt").write_bytes(b"wrong location")
    assert "model: big-lama.pt" in get_tool("image.inpaint").availability()["missing"]


def test_demucs_requires_runtime_even_when_models_are_ready():
    with patch.object(audio_separation, "repository_ready", return_value=True), patch.object(
        audio_separation, "runtime_ready", return_value=False
    ):
        status = get_tool("audio.separate").schema()
    assert not status["available"]
    assert "prepare demucs runtime" in status["missing"]
    assert not status["setup"]["manual"]
    assert [step["phase"] for step in status["setup"]["automatic"]] == ["install", "check"]
    plan = classify(["prepare demucs runtime", "prepare demucs repository"])
    assert not plan["manual"] and plan["automatic"][-1]["kind"] == "demucs"


def test_demucs_uses_configured_interpreter_for_checks_and_execution(monkeypatch):
    monkeypatch.setenv("OPEN_MEDIAKIT_PYTHON", "/custom/demucs/bin/python")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "cpu\n" if "import torch;" in command[-1] else "true\n", "")

    monkeypatch.setattr(audio_separation.subprocess, "run", run)
    assert audio_separation.runtime_ready()
    assert audio_separation.resolve_device() == "cpu"
    command = audio_separation.demucs_command(
        Path("audio.wav"), Path("output"), "cpu", repository=Path("models")
    )
    assert all(call[0] == command[0] == "/custom/demucs/bin/python" for call in calls)


def test_invalid_demucs_interpreter_is_reported_as_not_ready(monkeypatch, tmp_path):
    monkeypatch.setenv("OPEN_MEDIAKIT_PYTHON", str(tmp_path / "missing-python"))
    assert not audio_separation.runtime_ready()
    monkeypatch.delenv("OPEN_MEDIAKIT_PYTHON")
    assert audio_separation.runtime_python() == sys.executable


def test_old_demucs_is_not_reused_even_when_modules_exist(monkeypatch):
    monkeypatch.setattr(audio_separation, "version", lambda name: "4.0.1")
    monkeypatch.setattr(audio_separation.importlib.util, "find_spec", lambda name: object())
    assert not audio_separation.runtime_ready()


def test_shared_python_preserves_venv_symlink(monkeypatch, tmp_path):
    from open_mediakit.managed_runtimes import inference_python

    python = tmp_path / "venv-python"
    python.symlink_to(sys.executable)
    monkeypatch.setenv("OPEN_MEDIAKIT_PYTHON", str(python))
    assert inference_python() == str(python)
