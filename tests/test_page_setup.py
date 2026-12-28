"""Web preparation uses temporary fixtures; these tests never download models."""
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest
pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from open_mediakit import configuration, managed_runtimes, models, model_setup
from open_mediakit.prepare import classify
from open_mediakit.server import Settings, create_app


@pytest.fixture(autouse=True)
def workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    monkeypatch.setenv("OPEN_MEDIAKIT_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("setup test attempted network"))


def test_page_settings_persist_override_environment_and_reach_workers(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_INPAINT_MODEL_PATH", "/inherited/model.pt")
    root = tmp_path / "custom-models"
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        assert client.put("/api/v1/settings", json={"arbitrary_command": "anything"}).status_code == 400
        assert client.put("/api/v1/settings", json={"FFMPEG_BIN": "/missing/file"}).status_code == 400
        result = client.put("/api/v1/settings", json={
            "OPEN_MEDIAKIT_MODEL_DIR": str(root), "IMAGE_INPAINT_MODEL_PATH": "",
        })
        assert result.status_code == 200, result.text
        assert models.model_file("big-lama.pt") == root / "big-lama.pt"
        fields = {field["name"]: field for field in result.json()["fields"]}
        assert fields["IMAGE_INPAINT_MODEL_PATH"]["source"] == "page"
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        assert client.get("/api/v1/settings").status_code == 200
        assert models.model_directory() == root
    result = subprocess.run([sys.executable, "-c", "from open_mediakit.models import model_file; print(model_file('big-lama.pt'))"],
                            env={**os.environ, **configuration.worker_environment()},
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == str(root / "big-lama.pt")


def test_import_checks_size_hash_and_preserves_existing_file(tmp_path, monkeypatch):
    content = b"synthetic model import fixture"
    entry = {"file": "infer_model.pth", "size_bytes": len(content),
             "sha256": hashlib.sha256(content).hexdigest()}
    def catalog():
        return [{"id": "sttn-lite", "artifacts": [dict(entry)]}]
    monkeypatch.setattr(models, "catalog", catalog)
    monkeypatch.setattr(model_setup, "catalog", catalog)
    destination = models.model_file(entry["file"])
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"previous intact file")
    with TestClient(create_app(Settings(data_dir=tmp_path, api_key="fixture-token"))) as client:
        endpoint = "/api/v1/models/sttn-lite/import?filename=infer_model.pth"
        headers = {"content-type": "application/octet-stream"}
        assert client.post(endpoint, content=content, headers=headers).status_code == 401
        client.headers["Authorization"] = "Bearer fixture-token"
        for invalid in (content + b"extra", b"x" * len(content), b""):
            assert client.post(endpoint, content=invalid, headers=headers).status_code == 400
            assert destination.read_bytes() == b"previous intact file"
        result = client.post(endpoint, content=content, headers=headers)
        assert result.status_code == 201, result.text
        assert result.json()["model"]["artifacts"][0]["integrity"] == "ok"
        assert client.post("/api/v1/models/sttn-lite/import?filename=../file.pth",
                           content=content, headers=headers).status_code == 400
        assert destination.read_bytes() == content
        assert not list(destination.parent.glob("*.import"))


def test_environment_changes_wait_for_active_preparation(tmp_path, monkeypatch):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        service = client.app.state.setup
        original_list = service.list
        monkeypatch.setattr(service, "list", lambda: [{"status": "running"}])
        assert client.put("/api/v1/settings", json={"OPEN_MEDIAKIT_MODEL_DIR": "new"}).status_code == 400
        response = client.post("/api/v1/models/sttn-lite/import?filename=infer_model.pth",
                               content=b"fixture", headers={"content-type": "application/octet-stream"})
        assert response.status_code == 400
        assert "正在进行" in response.json()["error"]
        assert not (tmp_path / "settings.json").exists()
        monkeypatch.setattr(service, "list", original_list)


def test_every_known_readiness_gap_has_a_page_action():
    requirements = ["ffmpeg", "ffprobe", "prepare demucs runtime", "prepare demucs repository",
                    "prepare sensevoice directory",
                    "install package: torch", "install package: funasr"]
    requirements.extend("model: " + entry["file"] for model in models.catalog()
                        for entry in model.get("artifacts", []))
    plan = classify(requirements)
    assert not plan["manual"]
    assert len([step for step in plan["automatic"] if step["kind"] == "ffmpeg"]) == 1
    assert all("OPEN_MEDIAKIT_" not in step["label"] for step in plan["automatic"])


def test_demucs_uses_shared_environment_without_legacy_torch_pins(monkeypatch):
    monkeypatch.setattr("open_mediakit.audio_separation.runtime_ready", lambda: False)
    calls = []
    monkeypatch.setattr(managed_runtimes, "install_shared", lambda packages, *args: calls.append(tuple(packages)))
    monkeypatch.setattr(managed_runtimes, "run", lambda command, *args, **kwargs: calls.append(command))
    managed_runtimes.install_demucs("install", lambda message: None)
    managed_runtimes.install_demucs("check", lambda message: None)
    assert calls[0] == ("demucs==4.1.0",)
    assert all(command[0] == sys.executable for command in calls[1:])
    assert calls[-1] == [sys.executable, "-m", "demucs", "--help"]


def test_shared_install_preserves_existing_cuda_torch_and_never_creates_env(monkeypatch, tmp_path):
    target = tmp_path / "shared-python"
    target.touch()
    configuration.save({"OPEN_MEDIAKIT_PYTHON": str(target)})
    monkeypatch.setattr(managed_runtimes, "_installed_packages", lambda python: {"torch": "2.13.0+cu132"})
    calls, constraints = [], []

    def run(command, *args, **kwargs):
        calls.append(command)
        if "--constraint" in command:
            constraints.append(Path(command[command.index("--constraint") + 1]).read_text())

    monkeypatch.setattr(managed_runtimes, "run", run)
    managed_runtimes.install_inference(("funasr>=1.5,<1.6",), lambda message: None)
    assert all(command[0] == str(target) for command in calls)
    assert all("venv" not in command and "create" not in command for command in calls)
    assert constraints == ["torch==2.13.0+cu132\n"] * 2
    assert not (tmp_path / "environment.json").exists()
    assert not (tmp_path / "models/.runtimes/inference/env").exists()


def test_legacy_managed_environments_are_not_selected_implicitly(tmp_path):
    legacy = managed_runtimes.configuration.runtime_directory() / "inference/env"
    (legacy / "bin").mkdir(parents=True)
    (legacy / "bin/python").touch()
    (legacy / "ready").touch()
    assert managed_runtimes.inference_python() == sys.executable
    assert managed_runtimes.inference_python() == __import__("open_mediakit.audio_separation", fromlist=["runtime_python"]).runtime_python()


def test_partial_install_only_invalidates_modified_package(monkeypatch, tmp_path):
    from open_mediakit.readiness import fingerprint
    from open_mediakit.registry import get_tool

    monkeypatch.setattr(managed_runtimes, "_installed_packages", lambda python: {})
    metadata = tmp_path / "METADATA"
    metadata.write_text("Version: 1")
    packages = [{"name": "fixture", "version": "1", "files": [models.file_stamp(metadata)]}]
    tool = get_tool("image.inpaint")
    before = fingerprint(tool, packages)
    unrelated = fingerprint(get_tool("image.edit"))

    def run(command, *args, **kwargs):
        if "install" in command and "--dry-run" not in command:
            metadata.unlink()
            raise RuntimeError("fixture: partial package install")

    monkeypatch.setattr(managed_runtimes, "run", run)
    with pytest.raises(RuntimeError, match="partial"):
        managed_runtimes.install_shared(["fixture"], lambda message: None)
    assert fingerprint(tool, packages) != before
    assert fingerprint(get_tool("image.edit")) == unrelated


def test_satisfied_dependencies_keep_cached_selfchecks(monkeypatch, tmp_path):
    monkeypatch.setattr(managed_runtimes, "_installed_packages", lambda python: {})
    calls = []

    def run(command, *args, **kwargs):
        calls.append(command)
        if "--report" in command:
            Path(command[command.index("--report") + 1]).write_text('{"install": []}')

    monkeypatch.setattr(managed_runtimes, "run", run)
    managed_runtimes.install_shared(["torch>=2.2,<3"], lambda message: None)
    assert not (tmp_path / "environment.json").exists()
    assert not any("install" in command and "--dry-run" not in command for command in calls)


def test_existing_interfaces_participate_in_dependency_resolution():
    requirements = managed_runtimes._shared_dependencies({"fastapi": "0.115", "mcp": "2", "redis": "8"})
    for package in ("fastapi", "uvicorn", "mcp", "redis", "numpy"):
        assert any(requirement.startswith(package) for requirement in requirements)
    assert not any(requirement.startswith("funasr") for requirement in requirements)
