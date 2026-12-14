import hashlib
import time

import pytest

from open_mediakit import configuration, models
from open_mediakit.registry import get_tool


def test_known_bad_checksum_blocks_readiness_and_file_changes_invalidate_it(tmp_path, monkeypatch):
    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    monkeypatch.setenv("OPEN_MEDIAKIT_MODEL_DIR", str(tmp_path / "models"))
    correct = b"known synthetic fixture"
    entry = {"file": "infer_model.pth", "size_bytes": len(correct), "sha256": hashlib.sha256(correct).hexdigest()}
    monkeypatch.setattr(models, "catalog", lambda: [{"id": "sttn-lite", "artifacts": [dict(entry)]}])
    path = models.model_file(entry["file"])
    path.parent.mkdir()
    path.write_bytes(b"x" * len(correct))
    assert models.artifact_ready(entry["file"])
    assert models.model_status("sttn-lite", verify=True)[0]["artifacts"][0]["integrity"] == "checksum-mismatch"
    assert not models.artifact_ready(entry["file"])
    assert "model: " + entry["file"] in get_tool("video.remove_subtitles").availability()["missing"]
    path.write_bytes(correct)
    assert models.model_status()[0]["artifacts"][0]["integrity"] == "unchecked"
    assert models.model_status(verify=True)[0]["artifacts"][0]["integrity"] == "ok"
    assert models.artifact_ready(entry["file"])
    path.write_bytes(b"short")
    assert not models.artifact_ready(entry["file"])


def test_explicit_basic_selfcheck_is_local_persistent_and_invalidated_by_settings(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from open_mediakit.server import Settings, create_app

    monkeypatch.setattr(configuration, "_path", None)
    with TestClient(create_app(Settings(data_dir=tmp_path, api_key="fixture-token"))) as client:
        assert client.post("/api/v1/tools/image.edit/check").status_code == 401
        client.headers["Authorization"] = "Bearer fixture-token"
        assert client.get("/api/v1/tools/image.edit").json()["readiness"]["state"] == "prepared"
        job = client.post("/api/v1/tools/image.edit/check").json()
        for _ in range(200):
            record = client.get(f"/api/v1/setup/{job['id']}").json()
            if record["status"] != "running":
                break
            time.sleep(0.02)
        assert record["status"] == "succeeded", record
        assert client.get("/api/v1/tools/image.edit").json()["readiness"]["state"] == "verified"
        response = client.put("/api/v1/settings", json={"OPEN_MEDIAKIT_MODEL_DIR": str(tmp_path / "other")})
        assert response.status_code == 200
        assert client.get("/api/v1/tools/image.edit").json()["readiness"]["state"] == "prepared"
    assert (tmp_path / "selfchecks.json").is_file()
