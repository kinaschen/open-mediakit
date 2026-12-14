import json
from pathlib import Path
import time
from uuid import uuid4

import pytest

from open_mediakit import configuration
from open_mediakit.jobs import JobService, result_name
from open_mediakit.storage import StorageManager


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    monkeypatch.setenv("OPEN_MEDIAKIT_MODEL_DIR", str(tmp_path / "models"))
    return JobService(tmp_path / "data")


def upload(store, data=b"synthetic fixture"):
    file_id, name, path = store.new_upload("input.png")
    path.write_bytes(data)
    store.add_file(file_id, name, path)
    return file_id


def add_job(store, *, status="succeeded", inputs=None):
    job_id = uuid4().hex
    now = time.time() - 86400 * 40
    with store.connect() as db:
        db.execute("INSERT INTO jobs(id,tool,status,inputs,parameters,created,updated) VALUES(?,?,?,?,?,?,?)",
                   (job_id, "image.edit", status, json.dumps(inputs or {}), "{}", now, now))
    output = store.tasks / job_id / "output"
    output.mkdir(parents=True)
    file = output / "result.png"
    file.write_bytes(b"synthetic output")
    file_id = uuid4().hex
    store.add_file(file_id, "result.png", file, job_id=job_id)
    return job_id, file_id


def test_cleanup_protects_running_jobs_and_referenced_outputs(workspace):
    store = workspace.store
    source = upload(store)
    with store.connect() as db:
        db.execute("UPDATE files SET created=? WHERE id=?", (time.time() - 86400 * 40, source))
    parent, output = add_job(store, inputs={"image": source})
    active, _ = add_job(store, status="running", inputs={"image": output})
    removable, removable_output = add_job(store)
    manager = StorageManager(workspace)
    plan = manager.preview(30)
    assert plan["jobs"] == 1
    assert store.file(removable_output)
    assert (store.tasks / removable).exists(), "preview deleted data"
    result = manager.cleanup(plan["id"])
    assert result["jobs"] == 1
    assert not (store.tasks / removable).exists()
    assert store.job(parent) and store.job(active)
    assert store.file(source) and store.file(output)
    with pytest.raises(KeyError):
        store.job(removable)


def test_changed_references_invalidate_cleanup_preview(workspace):
    store = workspace.store
    old, output = add_job(store)
    manager = StorageManager(workspace)
    plan = manager.preview(30)
    active, _ = add_job(store, status="queued", inputs={"image": output})
    with pytest.raises(ValueError, match="引用关系"):
        manager.cleanup(plan["id"])
    assert store.job(old) and store.job(active) and store.file(output)


def test_cleanup_removes_unused_uploads_and_download_cache_but_keeps_models(workspace):
    store = workspace.store
    file_id = upload(store)
    with store.connect() as db:
        db.execute("UPDATE files SET created=? WHERE id=?", (time.time() - 86400 * 40, file_id))
    model = Path(configuration.get("OPEN_MEDIAKIT_MODEL_DIR")) / "model.pt"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"protected model fixture")
    cache = store.root / "downloads"
    cache.mkdir()
    (cache / "partial.part").write_bytes(b"partial")
    manager = StorageManager(workspace)
    plan = manager.preview(30, cache=True)
    assert plan["unused_files"] == 1
    assert manager.usage()["models"] == model.stat().st_size
    result = manager.cleanup(plan["id"])
    assert result["unused_files"] == 1
    assert model.read_bytes() == b"protected model fixture"
    assert not cache.exists()
    with pytest.raises(KeyError):
        store.file(file_id)


def test_custom_model_root_inside_cache_is_protected(workspace):
    manager = StorageManager(workspace)
    model_root = configuration.runtime_directory() / "cache"
    configuration.save({"OPEN_MEDIAKIT_MODEL_DIR": str(model_root),
                        "OPEN_MEDIAKIT_RUNTIME_DIR": str(model_root.parent)})
    assert model_root not in manager.cache_paths()


def test_result_names_follow_target_media_and_keep_extension():
    job = {"id": "a" * 32, "created": 1000, "tool": "video.upscale", "source_names": ["face.jpg", "目标视频.mp4"],
           "sources": [{"name": "face.jpg", "media_type": "image/jpeg"}, {"name": "目标视频.mp4", "media_type": "video/mp4"}]}
    result = result_name(job, Path("result.mp4"))
    assert result.startswith("目标视频_视频超分辨率_")
    assert result.endswith(".mp4")
    assert '/' not in result


def test_cleanup_keeps_job_directory_used_as_a_model_location(workspace):
    store = workspace.store
    job_id, output_id = add_job(store)
    model = store.tasks / job_id / "output" / "big-lama.pt"
    model.write_bytes(b"protected model fixture")
    configuration.save({"IMAGE_INPAINT_MODEL_PATH": str(model)})
    manager = StorageManager(workspace)
    assert manager.preview(0)["jobs"] == 0
    assert store.file(output_id)
    assert model.is_file()


def test_failed_move_rolls_back_files_and_database(workspace, monkeypatch):
    store = workspace.store
    first, first_file = add_job(store)
    second, second_file = add_job(store)
    manager = StorageManager(workspace)
    plan = manager.preview(30)
    original = Path.replace
    moves = []

    def replace(path, destination):
        if path.parent == store.tasks:
            moves.append(path)
            if len(moves) == 2:
                raise PermissionError("fixture move failure")
        return original(path, destination)

    monkeypatch.setattr(Path, "replace", replace)
    with pytest.raises(PermissionError):
        manager.cleanup(plan["id"])
    assert store.job(first) and store.job(second)
    assert store.file(first_file) and store.file(second_file)


def test_changed_cache_directory_requires_a_new_preview(workspace):
    manager = StorageManager(workspace)
    plan = manager.preview(30, cache=True)
    configuration.save({"OPEN_MEDIAKIT_RUNTIME_DIR": str(workspace.store.root / "other-runtime")})
    with pytest.raises(ValueError, match="重新预览"):
        manager.cleanup(plan["id"])
