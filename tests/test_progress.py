import json
import sqlite3
import shutil
from io import BytesIO

from PIL import Image
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from open_mediakit.jobs import Store
from open_mediakit.models import model_status
from open_mediakit.progress import report, reporting
from open_mediakit.server import Settings, create_app


def test_existing_job_database_is_upgraded_without_losing_records(tmp_path):
    with sqlite3.connect(tmp_path / "state.sqlite3") as db:
        db.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, tool TEXT, status TEXT, inputs TEXT, parameters TEXT, result TEXT, error TEXT, created REAL, updated REAL)")
        db.execute("INSERT INTO jobs VALUES (?, 'image.compress', 'succeeded', '{}', '{}', NULL, NULL, 1, 2)", ("a" * 32,))
    store = Store(tmp_path)
    job = store.job("a" * 32)
    assert job["status"] == "succeeded"
    assert job["started"] is None
    assert job["elapsed_seconds"] is None


def test_queue_positions_and_progress_snapshots(tmp_path):
    store = Store(tmp_path)
    image_path = store.uploads / "image.png"
    Image.new("RGB", (20, 20)).save(image_path)
    file = store.add_file("a" * 32, "image.png", image_path)
    first = store.submit("image.compress", {"image": file["id"]}, {}, 32)
    second = store.submit("image.compress", {"image": file["id"]}, {}, 32)
    assert second["queue_position"] == 2
    assert second["source_names"] == ["image.png"]
    with store.connect() as db:
        db.execute("UPDATE jobs SET status='cancelled' WHERE id=?", (second["id"],))
    assert store.jobs(1, include_active=True)[0]["id"] == first["id"]
    directory = store.tasks / first["id"]
    directory.mkdir()
    with reporting(directory / "progress.json"):
        report("processing", "处理视频帧", 5, 10, "帧")
    assert store.job(first["id"])["progress"]["completed"] == 5
    (directory / "progress.json").write_text("incomplete")
    assert store.job(first["id"])["progress"] is None


def test_model_check_reports_corrupt_files_without_downloading(monkeypatch, tmp_path):
    monkeypatch.setenv("OPEN_MEDIAKIT_MODEL_DIR", str(tmp_path))
    monkeypatch.delenv("IMAGE_INPAINT_MODEL_PATH", raising=False)
    (tmp_path / "big-lama.pt").write_bytes(b"invalid model fixture")
    item = model_status("lama")[0]["artifacts"][0]
    assert item["integrity"] == "size-mismatch"
    with TestClient(create_app(Settings(data_dir=tmp_path / "service", api_key="test"))) as client:
        assert client.post("/api/v1/models/lama/check").status_code == 401
        result = client.post("/api/v1/models/lama/check", headers={"Authorization": "Bearer test"})
        assert result.json()["model"]["artifacts"][0]["integrity"] == "checksum-mismatch"
    assert (tmp_path / "big-lama.pt").read_bytes() == b"invalid model fixture"


def test_real_worker_publishes_terminal_timing_and_progress(tmp_path):
    import time

    data = BytesIO()
    Image.new("RGB", (100, 60)).save(data, format="PNG")
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        file = client.post("/api/v1/files?filename=test.png", content=data.getvalue(), headers={"Content-Type": "application/octet-stream"}).json()
        job = client.post("/api/v1/jobs", json={"tool": "image.compress", "inputs": {"image": file["id"]}}).json()
        for _ in range(200):
            job = client.get(f"/api/v1/jobs/{job['id']}").json()
            if job["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.05)
        assert job["status"] == "succeeded", json.dumps(job)
        assert job["started"] <= job["finished"]
        assert job["elapsed_seconds"] >= 0
        assert job["progress"]["stage"] == "saving"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")
def test_ffmpeg_progress_uses_real_output_timestamps(tmp_path):
    from open_mediakit.media_tools import ffmpeg_command, run_command, require_ok

    with reporting(tmp_path / "progress.json"):
        result = run_command(ffmpeg_command(
            "-y", "-f", "lavfi", "-i", "testsrc2=size=96x64:rate=10", "-t", "1",
            "-c:v", "libx264", "-threads", "1", str(tmp_path / "video.mp4"),
        ))
        require_ok(result, "fixture encode")
    progress = json.loads((tmp_path / "progress.json").read_text())
    assert progress["stage"] == "encoding"
    assert progress["total"] == 1
    assert progress["completed"] > 0
    assert progress["unit"] == "秒"
