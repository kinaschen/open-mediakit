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


def test_basic_check_survives_unrelated_model_directory_change(tmp_path, monkeypatch):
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
        assert client.get("/api/v1/tools/image.edit").json()["readiness"]["state"] == "verified"
    assert (tmp_path / "selfchecks.json").is_file()

    import json
    packages = json.loads((tmp_path / "selfchecks.json").read_text())["image.edit"]["fingerprint"]["packages"]
    assert {"numpy", "pillow"} <= {p["name"].lower() for p in packages}


def test_only_tools_using_changed_package_lose_verification(tmp_path, monkeypatch):
    import json
    from open_mediakit import readiness

    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    tools = [get_tool(name) for name in ("image.inpaint", "audio.transcribe", "video.trim")]
    shared = tmp_path / "shared"
    speech = tmp_path / "indirect"
    shared.touch()
    speech.touch()

    def package(path):
        return {"name": path.name, "version": "1", "files": [models.file_stamp(path)]}

    groups = [[package(shared)], [package(shared), package(speech)], []]
    reports = {tool.name: {"state": "verified", "fingerprint": readiness.fingerprint(tool, deps)}
               for tool, deps in zip(tools, groups)}
    (tmp_path / "selfchecks.json").write_text(json.dumps(reports))

    def states():
        return [readiness.status(tool, True)["state"] for tool in tools]

    (tmp_path / "unrelated").touch()
    assert states() == ["verified", "verified", "verified"]
    speech.write_text("upgraded")
    assert states() == ["verified", "prepared", "verified"]
    shared.unlink()
    assert states() == ["prepared", "prepared", "verified"]


def test_worker_records_only_loaded_distributions(tmp_path, monkeypatch):
    import json
    import sys
    from types import ModuleType
    from open_mediakit.selfcheck import record_packages

    monkeypatch.syspath_prepend(str(tmp_path))
    for name in ("fixture_indirect", "fixture_unused"):
        module = tmp_path / f"{name}.py"
        module.touch()
        info = tmp_path / f"{name}-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Name: {name}\nVersion: 1.0\n")
        (info / "RECORD").write_text(f"{module.name},,\n{info.name}/METADATA,,\n")
    loaded = ModuleType("fixture_indirect")
    loaded.__file__ = str(tmp_path / "fixture_indirect.py")
    monkeypatch.setitem(sys.modules, loaded.__name__, loaded)
    manifest = tmp_path / "packages.json"
    record_packages(manifest)
    packages = {p["name"]: p for p in json.loads(manifest.read_text())}
    assert "fixture_unused" not in packages
    assert packages["fixture_indirect"]["version"] == "1.0"
    assert len(packages["fixture_indirect"]["files"]) == 2


def test_legacy_checks_are_not_assumed_valid(tmp_path, monkeypatch):
    import json
    from open_mediakit import readiness

    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    tool = get_tool("image.edit")
    old = {tool.name: {"state": "verified", "fingerprint": {"files": []}}}
    (tmp_path / "selfchecks.json").write_text(json.dumps(old))
    assert readiness.status(tool, True)["state"] == "prepared"
