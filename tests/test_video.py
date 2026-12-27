import json
from pathlib import Path
import shutil

import pytest

from open_mediakit.media_tools import ffmpeg_command, ffprobe_command, require_ok, run_command
from open_mediakit.mute_video import mute_video
from open_mediakit.shot_split import build_scenes, detect_scenes, split_shots
from open_mediakit.storyboard import create_storyboard
from open_mediakit.video_extract_frame import extract_frame

from open_mediakit.video_merge import merge_videos
from open_mediakit.video_trim import trim_video

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                                reason="FFmpeg / FFprobe required")


def probe(path):
    result = run_command(ffprobe_command("-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)))
    require_ok(result, "probe")
    return json.loads(result.stdout)


@pytest.fixture
def video(tmp_path):
    output = tmp_path / "输入视频.mp4"
    result = run_command(ffmpeg_command("-y", "-f", "lavfi", "-i", "testsrc2=size=96x64:rate=10",
                         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                         "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                         "-color_range", "tv", "-c:a", "aac", "-threads", "1", str(output)))
    require_ok(result, "fixture")
    return output


def test_trim_mute_merge_media_properties(video, tmp_path):
    clip = tmp_path / "clip.mp4"
    trim_video(video, clip, start=0.2, end=0.7, quality="high")
    info = probe(clip)
    stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (stream["codec_name"], stream["pix_fmt"], stream["color_range"]) == ("h264", "yuv420p", "tv")
    assert abs(float(info["format"]["duration"]) - 0.5) < 0.12
    muted = tmp_path / "muted.mp4"
    mute_video(video, muted)
    assert all(s["codec_type"] != "audio" for s in probe(muted)["streams"])
    merged = tmp_path / "merged.mp4"
    merge_videos([clip, muted], merged)
    info = probe(merged)
    assert {s["codec_type"] for s in info["streams"]} == {"audio", "video"}
    assert abs(float(info["format"]["duration"]) - 1.5) < 0.15
    assert info["streams"][0]["color_range"] == "tv"


def test_actual_frame_selection(video, tmp_path):
    assert extract_frame(video, tmp_path / "last.png", position="last")["frame_number"] == 10
    assert extract_frame(video, tmp_path / "time.png", position="time", timestamp=0.35)["frame_number"] == 4
    assert extract_frame(video, tmp_path / "fifth.png", position="frame", frame_number=5)["frame_number"] == 5
    with pytest.raises(ValueError, match="超出"):
        extract_frame(video, tmp_path / "bad.png", position="frame", frame_number=500)


@pytest.mark.parametrize("detector", ["content", "adaptive"])
def test_shot_boundary_seconds(tmp_path, detector):
    source = tmp_path / "cut.mp4"
    result = run_command(ffmpeg_command(
        "-y", "-f", "lavfi", "-i", "color=black:s=96x64:r=10:d=1",
        "-f", "lavfi", "-i", "color=white:s=96x64:r=10:d=1",
        "-filter_complex", "concat=n=2:v=1:a=0", "-c:v", "libx264", "-threads", "1", str(source),
    ))
    require_ok(result, "fixture")
    boundaries = detect_scenes(source, detector, threshold=20, min_scene_len=0.2, adaptive_threshold=3)
    scenes = build_scenes(boundaries, 2)
    assert [(s["start"], s["end"]) for s in scenes] == [(0, 1), (1, 2)]


def test_shot_split_and_local_storyboard(video, tmp_path):
    result = split_shots(video, tmp_path / "shots", accurate=True, encoder="libx264",
                         boundary_dedupe_frames=0)
    assert result.scenes
    assert all(Path(scene["video"]).is_file() for scene in result.scenes)
    assert create_storyboard(result.scenes, tmp_path / "board.jpg").is_file()


def test_trim_rejects_invalid_time_and_existing_output(video, tmp_path):
    with pytest.raises(ValueError):
        trim_video(video, tmp_path / "bad.mp4", start=float("nan"), end=1)
    with pytest.raises(ValueError, match="超出"):
        trim_video(video, tmp_path / "bad.mp4", end=10)
    output = tmp_path / "existing.mp4"
    output.write_bytes(b"keep")
    with pytest.raises(ValueError, match="已存在"):
        trim_video(video, output, end=0.5)
    assert output.read_bytes() == b"keep"
