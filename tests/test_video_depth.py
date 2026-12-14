"""Depth contracts with synthetic models and real video IO; no weights or downloads."""
import io
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile

import cv2
import numpy as np
import pytest

from open_mediakit import video_depth as depth
from open_mediakit import video_depth_setup as setup
from open_mediakit import video_depth_worker as worker
from open_mediakit.media_tools import ffmpeg_command, ffprobe_command
from open_mediakit.registry import get_tool, validate_call


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("network is forbidden")
    monkeypatch.setattr(socket.socket, "connect", fail)


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    archive = tmp_path / "source.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name in ("video_depth_anything/video_depth.py", "utils/util.py", "LICENSE"):
            payload = b"synthetic test source"
            item = tarfile.TarInfo("source/" + name)
            item.size = len(payload)
            tar.addfile(item, io.BytesIO(payload))
    weights = tmp_path / "weights"
    weights.write_bytes(b"synthetic test weights")
    monkeypatch.setattr(setup, "ARCHIVE_SHA256", depth.file_sha256(archive))
    monkeypatch.setattr(setup, "WEIGHTS_SHA256", depth.file_sha256(weights))
    monkeypatch.setattr(depth, "WEIGHTS_SHA256", depth.file_sha256(weights))
    root = tmp_path / "models" / "video-depth-small"
    monkeypatch.setenv("OPEN_MEDIAKIT_MODEL_DIR", str(root.parent))
    monkeypatch.setattr(depth, "model_root", lambda: root)
    return root, archive, weights


def test_offline_preparation_is_atomic_checked_and_reusable(bundle):
    root, archive, weights = bundle
    setup.prepare(root, source_archive=archive, weights_file=weights)
    assert depth.source_ready()
    setup.prepare(root)  # Validate existing installation without network or overwrite.
    (root / "upstream/utils/util.py").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="不匹配"):
        setup.prepare(root)


def test_preparation_requires_explicit_download_and_rejects_bad_checksum(bundle):
    root, archive, weights = bundle
    with pytest.raises(ValueError, match="--download"):
        setup.prepare(root)
    assert not root.exists()
    weights.write_bytes(b"wrong weights")
    with pytest.raises(ValueError, match="SHA-256"):
        setup.prepare(root, source_archive=archive, weights_file=weights)
    assert not root.exists()
    assert not list(root.parent.glob("video-depth-prepare-*"))


def test_source_manifest_rejects_missing_entries_escape_and_extra_code(bundle):
    root, archive, weights = bundle
    setup.prepare(root, source_archive=archive, weights_file=weights)
    manifest = json.loads((root / "manifest.json").read_text())
    with pytest.raises(depth.VideoDepthError, match="不完整"):
        depth.source_files(root, {"source_sha256": {}})
    manifest["source_sha256"]["../../escape.py"] = "0" * 64
    with pytest.raises(depth.VideoDepthError, match="无效"):
        depth.source_files(root, manifest)
    (root / "upstream/extra.py").write_text("unexpected")
    assert not depth.source_ready()


def test_schema_defaults_and_optional_person_model(bundle):
    root, _, _ = bundle
    options = validate_call("video.depth", {"video": "clip.mp4"}, {})
    assert options == dict(input_size=518, device="cuda", color_mode="grayscale",
                           enhance_contrast=False, person_only=False)
    for parameters in ({"input_size": 256}, {"device": "auto"}, {"person_only": "true"}):
        with pytest.raises(ValueError):
            validate_call("video.depth", {"video": "clip.mp4"}, parameters)
    assert "prepare video depth directory" in get_tool("video.depth").availability()["missing"]
    source = root.parent / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"source")
    with pytest.raises(depth.VideoDepthError, match="人物分割权重"):
        depth.extract_video_depth(source, root.parent / "out.mp4", person_only=True)


@pytest.mark.parametrize("field,value", [("duration", 31), ("fps", 31), ("fps", float("nan")),
                                         ("width", 5000), ("duration", 0)])
def test_invalid_input_limits(monkeypatch, field, value):
    info = dict(duration=1, fps=10, width=3840, height=2160)
    info[field] = value
    monkeypatch.setattr(depth, "probe_video_reference_info", lambda _: info)
    with pytest.raises(depth.VideoDepthError, match="30 秒"):
        depth.validate_video(Path("unused"))


@pytest.fixture
def video(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg / FFprobe required")
    path = tmp_path / "input.mp4"
    subprocess.run(ffmpeg_command("-v", "error", "-f", "lavfi", "-i", "testsrc2=s=96x64:r=10",
                                 "-f", "lavfi", "-i", "sine=frequency=440", "-t", "1",
                                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)),
                   check=True, capture_output=True)
    return path


@pytest.mark.parametrize("mode,person", [("grayscale", False), ("color", False), ("color", True)])
def test_real_video_encoding_with_synthetic_depth(video, tmp_path, monkeypatch, mode, person):
    target = tmp_path / "output.mp4"
    def predictor(frames, fps):
        assert frames.shape == (10, 64, 96, 3)
        values = np.broadcast_to(np.linspace(0, 1, 96), (10, 64, 96)).copy()
        return values, 0, 392
    monkeypatch.setattr(worker, "load_person_mask", lambda *args: lambda frame: np.zeros((64, 96)))
    result = worker.process_video(video, target, predictor=predictor, device="cpu", progress=lambda s: None,
                                  color_mode=mode, enhance_contrast=True,
                                  person_model_root=tmp_path if person else None)
    assert result["frame_count"] == 10 and result["input_size"] == 392
    probe = subprocess.run(ffprobe_command("-v", "error", "-show_streams", "-show_format",
                                           "-of", "json", str(target)), check=True, capture_output=True)
    info = json.loads(probe.stdout)
    assert len(info["streams"]) == 1  # No audio, even when source includes it.
    stream = info["streams"][0]
    assert (stream["codec_name"], stream["pix_fmt"], stream["color_range"]) == ("h264", "yuv420p", "tv")
    assert (stream["width"], stream["height"], int(stream["nb_frames"])) == (96, 64, 10)
    assert abs(float(info["format"]["duration"]) - 1) < .12
    cap = cv2.VideoCapture(str(target))
    ok, frame = cap.read()
    cap.release()
    assert ok
    if person:
        assert frame.max() < 5
    elif mode == "grayscale":
        assert np.abs(frame[:, :, 0].astype(int) - frame[:, :, 2]).max() < 5
        assert frame[:, -10:].mean() > frame[:, :10].mean() + 100
    else:
        assert np.abs(frame[:, :, 0].astype(int) - frame[:, :, 2]).max() > 50


def test_failed_prediction_preserves_source_and_removes_partial_output(video, tmp_path):
    target = tmp_path / "failed.mp4"
    def invalid(frames, fps):
        return np.full((10, 64, 96), np.nan), 0, 392
    with pytest.raises(depth.VideoDepthError, match="无效"):
        worker.process_video(video, target, predictor=invalid, device="cpu", progress=lambda s: None)
    assert not target.exists() and video.is_file()


@pytest.mark.parametrize("in_worker", [False, True])
def test_cancel_stops_depth_process_and_removes_partial_output(video, tmp_path, monkeypatch, in_worker):
    target = tmp_path / "cancelled.mp4"
    monkeypatch.setattr(depth, "availability", lambda: (True, None))
    monkeypatch.setenv("OPEN_MEDIAKIT_WORKER", "1" if in_worker else "0")
    real_popen = subprocess.Popen
    processes = []
    def launch(command, **kwargs):
        if command[0] != sys.executable:
            return real_popen(command, **kwargs)
        assert kwargs["start_new_session"] == (not in_worker)
        assert command[2] == "open_mediakit.video_depth_worker"
        process = real_popen([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)
        processes.append(process)
        target.write_bytes(b"partial output")
        return process
    monkeypatch.setattr(depth.subprocess, "Popen", launch)
    class Cancelled(Exception):
        pass
    class Cancellation:
        def raise_if_cancelled(self):
            if processes:
                raise Cancelled()
    with pytest.raises(Cancelled):
        depth.extract_video_depth(video, target, cancellation=Cancellation())
    assert processes[0].poll() is not None
    assert not target.exists() and video.is_file()
    assert not list(tmp_path.glob("video-depth-*"))
