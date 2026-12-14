from __future__ import annotations

import argparse
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .face_blur import expand_face_box
from .raw_video import close_raw_video_writer, start_raw_video_writer


from .models import model_file

DEFAULT_MODEL_PATH = model_file("face_detection_yunet_2023mar.onnx")


class VideoFaceBlurError(RuntimeError):
    """视频人脸打码失败。"""


class VideoFaceNotFoundError(VideoFaceBlurError):
    """整段视频中没有检测到人脸。"""


@dataclass(frozen=True)
class VideoFaceBlurResult:
    input_path: Path
    output_path: Path
    frame_count: int
    frames_with_detection: int
    tracked_faces: int


@dataclass
class FaceTrack:
    track_id: int
    box: np.ndarray
    velocity: np.ndarray
    missed: int = 0


def box_iou(left: np.ndarray, right: np.ndarray) -> float:
    """计算两个 x/y/w/h 人脸框的 IoU。"""
    left_x2, left_y2 = left[0] + left[2], left[1] + left[3]
    right_x2, right_y2 = right[0] + right[2], right[1] + right[3]
    intersection_width = max(0.0, min(left_x2, right_x2) - max(left[0], right[0]))
    intersection_height = max(0.0, min(left_y2, right_y2) - max(left[1], right[1]))
    intersection = intersection_width * intersection_height
    union = left[2] * left[3] + right[2] * right[3] - intersection
    return intersection / union if union > 0 else 0.0


class FaceTracker:
    """轻量 IoU 跟踪器，用来平滑检测框并补偿短时漏检。"""

    def __init__(
        self,
        *,
        iou_threshold: float = 0.2,
        smoothing: float = 0.65,
        max_missed: int = 5,
    ) -> None:
        self.iou_threshold = iou_threshold
        self.smoothing = smoothing
        self.max_missed = max_missed
        self.tracks: list[FaceTrack] = []
        self.next_track_id = 1
        self.created_track_ids: set[int] = set()

    def update(
        self, detections: tuple[tuple[int, int, int, int], ...]
    ) -> tuple[tuple[int, int, int, int], ...]:
        detection_boxes = [np.asarray(box, dtype=np.float32) for box in detections]
        pairs = sorted(
            (
                (box_iou(track.box + track.velocity, detection), track_index, detection_index)
                for track_index, track in enumerate(self.tracks)
                for detection_index, detection in enumerate(detection_boxes)
            ),
            reverse=True,
        )
        matched_tracks: set[int] = set()
        matched_detections: set[int] = set()
        for overlap, track_index, detection_index in pairs:
            if overlap < self.iou_threshold:
                break
            if track_index in matched_tracks or detection_index in matched_detections:
                continue
            track = self.tracks[track_index]
            detection = detection_boxes[detection_index]
            previous = track.box.copy()
            track.box = previous * (1 - self.smoothing) + detection * self.smoothing
            track.velocity = (track.box - previous) * 0.5
            track.missed = 0
            matched_tracks.add(track_index)
            matched_detections.add(detection_index)

        for track_index, track in enumerate(self.tracks):
            if track_index not in matched_tracks:
                track.box += track.velocity
                track.velocity *= 0.7
                track.missed += 1

        self.tracks = [track for track in self.tracks if track.missed <= self.max_missed]
        for detection_index, detection in enumerate(detection_boxes):
            if detection_index in matched_detections:
                continue
            track = FaceTrack(
                self.next_track_id,
                detection.copy(),
                np.zeros(4, dtype=np.float32),
            )
            self.tracks.append(track)
            self.created_track_ids.add(track.track_id)
            self.next_track_id += 1

        return tuple(
            tuple(max(0, round(float(value))) for value in track.box)
            for track in self.tracks
        )


class YuNetFaceDetector:
    def __init__(
        self,
        model_path: Path = DEFAULT_MODEL_PATH,
        *,
        score_threshold: float = 0.8,
        nms_threshold: float = 0.3,
        max_detection_dimension: int = 960,
    ) -> None:
        path = model_path.expanduser().resolve()
        if not path.is_file() or path.stat().st_size < 10_000:
            raise VideoFaceBlurError(f"YuNet 人脸检测模型不存在或无效：{path}")
        if not 0 < score_threshold <= 1:
            raise VideoFaceBlurError("score_threshold 必须在 (0, 1] 内")
        self.max_detection_dimension = max_detection_dimension
        try:
            self.detector = cv2.FaceDetectorYN_create(
                str(path), "", (320, 320), score_threshold, nms_threshold, 5000
            )
        except cv2.error as error:
            raise VideoFaceBlurError(f"无法加载 YuNet 人脸检测模型：{error}") from error

    def detect(self, frame: np.ndarray) -> tuple[tuple[int, int, int, int], ...]:
        height, width = frame.shape[:2]
        scale = min(1.0, self.max_detection_dimension / max(width, height))
        if scale < 1:
            working = cv2.resize(
                frame,
                (max(1, round(width * scale)), max(1, round(height * scale))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            working = frame
        working_height, working_width = working.shape[:2]
        self.detector.setInputSize((working_width, working_height))
        _, faces = self.detector.detect(working)
        if faces is None:
            return ()
        inverse_scale = 1.0 / scale
        boxes = []
        for face in faces:
            x, y, face_width, face_height = face[:4]
            boxes.append(
                (
                    max(0, round(float(x) * inverse_scale)),
                    max(0, round(float(y) * inverse_scale)),
                    min(width, round(float(face_width) * inverse_scale)),
                    min(height, round(float(face_height) * inverse_scale)),
                )
            )
        return tuple(sorted(boxes, key=lambda box: (box[1], box[0])))


def apply_video_blur(
    image: np.ndarray,
    face: tuple[int, int, int, int],
    blur_strength: int,
) -> None:
    """通过低分辨率高斯模糊实现稳定的强模糊，避免超大卷积核拖慢视频。"""
    if not 1 <= blur_strength <= 100:
        raise ValueError("blur_strength 必须在 [1, 100] 内")
    x, y, width, height = face
    if width <= 2 or height <= 2:
        return
    region = image[y : y + height, x : x + width]
    minimum_dimension = min(width, height)
    target_short_edge = min(minimum_dimension, max(12, 115 - blur_strength))
    scale = target_short_edge / minimum_dimension
    small_width = max(2, round(width * scale))
    small_height = max(2, round(height * scale))
    reduced = cv2.resize(
        region, (small_width, small_height), interpolation=cv2.INTER_AREA
    )
    kernel = min(15, min(small_width, small_height))
    if kernel % 2 == 0:
        kernel -= 1
    if kernel >= 3:
        reduced = cv2.GaussianBlur(reduced, (kernel, kernel), sigmaX=kernel / 3)
    blurred = cv2.resize(
        reduced, (width, height), interpolation=cv2.INTER_LINEAR
    )
    mask = np.zeros((height, width), dtype=np.uint8)
    cv2.ellipse(
        mask,
        (width // 2, height // 2),
        (max(1, width // 2 - 1), max(1, height // 2 - 1)),
        0,
        0,
        360,
        255,
        -1,
    )
    feather = max(3, round(minimum_dimension * 0.025))
    if feather % 2 == 0:
        feather += 1
    mask = cv2.GaussianBlur(mask, (feather, feather), 0)
    alpha = mask.astype(np.float32)[:, :, None] / 255
    blended = blurred.astype(np.float32) * alpha + region.astype(np.float32) * (1 - alpha)
    image[y : y + height, x : x + width] = np.clip(blended, 0, 255).astype(np.uint8)


def _temporary_output_path(destination: Path) -> Path:
    return destination.with_name(
        f".{destination.stem}.face-blur-{uuid.uuid4().hex}{destination.suffix}"
    )


def blur_video_faces(
    input_path: Path,
    output_path: Path,
    *,
    model_path: Path = DEFAULT_MODEL_PATH,
    blur_strength: int = 55,
    margin_ratio: float = 0.02,
    score_threshold: float = 0.6,
    max_missed: int = 5,
    overwrite: bool = False,
) -> VideoFaceBlurResult:
    from .progress import frames

    source = input_path.expanduser().resolve()
    destination = output_path.expanduser().resolve()
    if not source.is_file():
        raise VideoFaceBlurError(f"输入视频不存在：{source}")
    if source == destination:
        raise VideoFaceBlurError("输出路径不能覆盖输入视频")
    if destination.exists() and not overwrite:
        raise VideoFaceBlurError(f"输出文件已存在：{destination}；传入 --overwrite 可覆盖")
    if not 1 <= blur_strength <= 100:
        raise VideoFaceBlurError("blur_strength 必须在 [1, 100] 内")
    if not 0 <= margin_ratio <= 1:
        raise VideoFaceBlurError("margin_ratio 必须在 [0, 1] 内")
    if not 0 <= max_missed <= 30:
        raise VideoFaceBlurError("max_missed 必须在 [0, 30] 内")

    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        raise VideoFaceBlurError(f"无法读取视频：{source}")
    width = round(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = float(capture.get(cv2.CAP_PROP_FPS))
    total = round(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    if width <= 0 or height <= 0 or fps <= 0:
        capture.release()
        raise VideoFaceBlurError("无法读取视频尺寸或帧率")

    detector = YuNetFaceDetector(model_path, score_threshold=score_threshold)
    tracker = FaceTracker(max_missed=max_missed)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary_output_path(destination)
    process = start_raw_video_writer(source, temporary, width, height, fps)
    processed = 0
    frames_with_detection = 0
    progress_interval = max(1, round(fps * 2))
    processing_error: Exception | None = None
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            detections = detector.detect(frame)
            if detections:
                frames_with_detection += 1
            boxes = tracker.update(detections)
            for box in boxes:
                expanded = expand_face_box(box, width, height, margin_ratio)
                apply_video_blur(frame, expanded, blur_strength)
            if process.stdin is None:
                raise VideoFaceBlurError("FFmpeg 输入管道不可用")
            process.stdin.write(frame.tobytes())
            processed += 1
            frames(processed, total)
            if processed % progress_interval == 0:
                print(f"视频人脸打码：{processed}/{total} 帧", flush=True)
    except (BrokenPipeError, OSError, cv2.error, VideoFaceBlurError) as error:
        processing_error = error
    finally:
        capture.release()
    return_code, stderr = close_raw_video_writer(process)
    if processing_error is not None:
        temporary.unlink(missing_ok=True)
        raise VideoFaceBlurError(str(processing_error)) from processing_error
    if return_code != 0:
        temporary.unlink(missing_ok=True)
        raise VideoFaceBlurError(f"FFmpeg 输出失败：\n{stderr.strip()}")
    if processed == 0:
        temporary.unlink(missing_ok=True)
        raise VideoFaceBlurError("输入视频没有可处理的画面帧")
    if frames_with_detection == 0:
        temporary.unlink(missing_ok=True)
        raise VideoFaceNotFoundError("整段视频未检测到人脸，打码失败")
    os.replace(temporary, destination)
    return VideoFaceBlurResult(
        source,
        destination,
        processed,
        frames_with_detection,
        len(tracker.created_track_ids),
    )


def default_output_path(input_path: Path) -> Path:
    source = input_path.expanduser()
    return source.with_name(f"{source.stem}_face_blur{source.suffix}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="检测并模糊视频中的全部人脸。")
    parser.add_argument("input", type=Path, help="输入视频")
    parser.add_argument("-o", "--output", type=Path, help="输出视频")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--blur-strength", type=int, default=55, help="模糊强度 1-100")
    parser.add_argument("--margin-ratio", type=float, default=0.08, help="人脸框扩张比例")
    parser.add_argument("--score-threshold", type=float, default=0.6, help="检测置信度阈值")
    parser.add_argument("--max-missed", type=int, default=5, help="漏检后继续跟踪的帧数")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已有输出文件")
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    output = args.output or default_output_path(args.input)
    try:
        result = blur_video_faces(
            args.input,
            output,
            model_path=args.model,
            blur_strength=args.blur_strength,
            margin_ratio=args.margin_ratio,
            score_threshold=args.score_threshold,
            max_missed=args.max_missed,
            overwrite=args.overwrite,
        )
    except VideoFaceBlurError as error:
        raise SystemExit(f"视频人脸打码失败：{error}") from error
    print(f"打码视频：{result.output_path}")
    print(f"处理帧数：{result.frame_count}")
    print(f"检测到人脸的帧数：{result.frames_with_detection}")
    print(f"人脸轨迹数：{result.tracked_faces}")


if __name__ == "__main__":
    main()
