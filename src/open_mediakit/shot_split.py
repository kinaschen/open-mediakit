#!/usr/bin/env python3
"""用 PySceneDetect 把单个 MP4 按镜头切成 clip。

脚本会输出一个可复用的切片目录：

clips/      切出来的镜头视频
keyframes/  每个镜头的一张代表帧
scenes.*    给 mix_shots.py 使用的时间码元数据
"""

import argparse
from dataclasses import dataclass
import statistics
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np
from scenedetect import AdaptiveDetector, ContentDetector, SceneManager, open_video

from .media_tools import (
    detect_boundary_overlap,
    extract_keyframe,
    probe_video_info,
    resolve_existing_path,
    scene_record,
    seconds_to_timecode,
    split_clip,
    write_scene_reports,
)


LONG_SCENE_DURATION = 18.0
LONG_SCENE_THRESHOLD_RATIO = 0.8
LOCAL_SCAN_GRID_SIZE = 3
LOCAL_SCAN_MAX_DIMENSION = 480
LOCAL_SCAN_THRESHOLD_RATIO = 0.4
LOCAL_SCAN_EDGE_WEIGHT = 0.15


def log(message):
    print(message, flush=True)


def detect_scenes(input_path, detector, threshold, min_scene_len, adaptive_threshold):
    """返回一个输入视频的 PySceneDetect 镜头边界。"""
    video = open_video(str(input_path))
    try:
        scene_manager = SceneManager()
        min_len_frames = max(1, round(min_scene_len * video.frame_rate))

        if detector == "adaptive":
            # AdaptiveDetector 会把当前帧变化分数和附近帧对比。
            # 如果视频里有很多镜头运动，它通常会更稳一点。
            scene_manager.add_detector(
                AdaptiveDetector(
                    adaptive_threshold=adaptive_threshold,
                    min_scene_len=min_len_frames,
                )
            )
        else:
            # ContentDetector 是默认方案：简单、可预期，也容易用 --threshold 调参。
            # 阈值越高，切得越少。
            scene_manager.add_detector(
                ContentDetector(
                    threshold=threshold,
                    min_scene_len=min_len_frames,
                )
            )

        log(f"正在分析画面变化，查找镜头边界（文件：{input_path.name}）...")
        scene_manager.detect_scenes(video=video, show_progress=False)
        return scene_manager.get_scene_list()
    finally:
        # PySceneDetect 不提供统一 close()，OpenCV 后端需要显式释放解码器，
        # 否则同一进程复检长视频时可能无法再次打开硬件解码资源。
        capture = getattr(video, "capture", None)
        if capture is not None:
            capture.release()


def detect_scenes_with_fallback(input_path, detector, threshold, min_scene_len, adaptive_threshold, duration):
    scene_list = detect_scenes(input_path, detector, threshold, min_scene_len, adaptive_threshold)
    effective_detector = detector
    effective_threshold = threshold

    if scene_list or detector != "content" or duration < min_scene_len * 2:
        return scene_list, effective_detector, effective_threshold

    fallback_threshold = min(threshold, 30.0)
    if fallback_threshold < threshold:
        log(f"未检测到明显镜头边界，降低检测阈值到 {fallback_threshold:g} 重试")
        fallback_scene_list = detect_scenes(input_path, "content", fallback_threshold, min_scene_len, adaptive_threshold)
        if fallback_scene_list:
            return fallback_scene_list, "content", fallback_threshold

    log("降低阈值后仍未检测到明显镜头边界，改用自适应检测重试")
    fallback_scene_list = detect_scenes(input_path, "adaptive", threshold, min_scene_len, adaptive_threshold)
    if fallback_scene_list:
        return fallback_scene_list, "adaptive", adaptive_threshold

    return scene_list, effective_detector, effective_threshold


def build_scenes(scene_list, duration):
    """把 PySceneDetect 的帧时间转换成我们自己的 JSON/CSV 镜头结构。"""
    if not scene_list:
        scene_list = []

    scenes = []
    for index, (start_time, end_time) in enumerate(scene_list, start=1):
        start = max(0.0, start_time.get_seconds())
        end = min(duration, end_time.get_seconds())
        if end - start >= 0.05:
            scenes.append(scene_record(index, start, end))
    if not scenes:
        scenes.append(scene_record(1, 0.0, duration))
    return scenes


def merge_short_scenes(scenes, merge_shorter_than, log_merges=True):
    """把短片段并回前一个片段，减少动作/字幕/尾巴造成的误切。"""
    scenes = [dict(scene) for scene in scenes]
    if merge_shorter_than <= 0 or len(scenes) <= 2:
        return scenes, 0

    merged = [scenes[0]]
    merge_count = 0
    for index, scene in enumerate(scenes[1:], start=1):
        if scene["duration"] < merge_shorter_than:
            merged[-1]["end"] = scene["end"]
            refresh_scene(merged[-1])
            merge_count += 1
            if log_merges:
                log(f"合并过短片段：第 {scene['index']:03d} 个片段已并入前一个片段")
            continue
        merged.append(scene)

    for new_index, scene in enumerate(merged, start=1):
        scene["index"] = new_index
    return merged, merge_count


def oversegmented_merge_threshold(merged_scenes, merge_shorter_than, duration):
    """If a long video is cut into many tiny clips, merge short fragments more aggressively."""
    if merge_shorter_than >= 3.0 or len(merged_scenes) < 12:
        return merge_shorter_than

    average_duration = duration / len(merged_scenes)
    if average_duration >= 6.5:
        return merge_shorter_than

    fallback_merge_shorter_than = 3.0
    log(f"切片过碎，改为合并短于 {fallback_merge_shorter_than:g} 秒的片段")
    return fallback_merge_shorter_than


def refresh_scene(scene):
    scene["duration"] = round(scene["end"] - scene["start"], 3)
    scene["start_timecode"] = seconds_to_timecode(scene["start"])
    scene["end_timecode"] = seconds_to_timecode(scene["end"])


def prepare_local_scan_frame(frame, max_dimension=LOCAL_SCAN_MAX_DIMENSION):
    """缩小并平滑画面，生成局部颜色与边缘变化检测所需的数据。"""
    height, width = frame.shape[:2]
    longest = max(height, width)
    if longest > max_dimension:
        scale = max_dimension / longest
        frame = cv2.resize(
            frame,
            (max(1, round(width * scale)), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    blurred = cv2.GaussianBlur(frame, (5, 5), 0)
    hsv = cv2.cvtColor(blurred, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(blurred, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 80, 160)
    return hsv, edges


def local_change_metrics(previous, current, grid_size=LOCAL_SCAN_GRID_SIZE, edge_weight=LOCAL_SCAN_EDGE_WEIGHT):
    """计算相邻帧的全局分数和 Top-K 局部分块突变分数。"""
    previous_hsv, previous_edges = previous
    current_hsv, current_edges = current

    previous_hsv_i16 = previous_hsv.astype(np.int16)
    current_hsv_i16 = current_hsv.astype(np.int16)
    hue_delta = np.abs(previous_hsv_i16[:, :, 0] - current_hsv_i16[:, :, 0])
    hue_delta = np.minimum(hue_delta, 180 - hue_delta) * (255.0 / 90.0)
    saturation_delta = np.abs(previous_hsv_i16[:, :, 1] - current_hsv_i16[:, :, 1])
    luminance_delta = np.abs(previous_hsv_i16[:, :, 2] - current_hsv_i16[:, :, 2])
    color_delta = (hue_delta + saturation_delta + luminance_delta) / 3.0
    edge_delta = cv2.absdiff(previous_edges, current_edges).astype(np.float32)
    combined = color_delta * (1.0 - edge_weight) + edge_delta * edge_weight

    height, width = combined.shape
    tile_scores = []
    for row in range(grid_size):
        y0 = height * row // grid_size
        y1 = height * (row + 1) // grid_size
        for column in range(grid_size):
            x0 = width * column // grid_size
            x1 = width * (column + 1) // grid_size
            tile = combined[y0:y1, x0:x1]
            if tile.size:
                tile_scores.append(float(tile.mean()))

    tile_scores.sort(reverse=True)
    top1 = tile_scores[0] if tile_scores else 0.0
    top2 = tile_scores[1] if len(tile_scores) > 1 else 0.0
    # 主要关注变化最大的区域，同时保留第二块区域作为空间支持，避免单点噪声。
    local_score = top1 * 0.7 + top2 * 0.3
    return {
        "score": local_score,
        "global_score": float(combined.mean()),
        "top1": top1,
        "top2": top2,
    }


def select_local_cut_frames(samples, frame_rate, threshold, min_gap_seconds=0.5):
    """从逐帧局部分数中挑选孤立突峰，并抑制连续动作和编码噪声。"""
    if not samples:
        return []

    score_threshold = max(20.0, threshold * LOCAL_SCAN_THRESHOLD_RATIO)
    window = max(2, min(8, round(frame_rate * 0.08)))
    minimum_gap_frames = max(1, round(frame_rate * min_gap_seconds))
    selected = []

    for index, sample in enumerate(samples):
        score = sample["score"]
        if score < score_threshold:
            continue

        # 两块区域都有变化时可信度更高；只有单块变化则要求它明显更强。
        has_spatial_support = (
            sample["top2"] >= score_threshold * 0.45
            or sample["top1"] >= score_threshold * 1.4
        )
        if not has_spatial_support:
            continue

        left = samples[max(0, index - window):index]
        right = samples[index + 1:index + 1 + window]
        neighbors = [item["score"] for item in (*left, *right)]
        neighbor_median = statistics.median(neighbors) if neighbors else 0.0
        if score < max(score_threshold, neighbor_median * 1.8 + 6.0):
            continue

        immediate = []
        if index > 0:
            immediate.append(samples[index - 1]["score"])
        if index + 1 < len(samples):
            immediate.append(samples[index + 1]["score"])
        if immediate and score < max(immediate):
            continue

        frame_number = sample["frame"]
        if selected and frame_number - selected[-1]["frame"] < minimum_gap_frames:
            if score > selected[-1]["score"]:
                selected[-1] = sample
            continue
        selected.append(sample)

    return [sample["frame"] for sample in selected]


def detect_local_boundaries(input_path, ranges, threshold, frame_rate):
    """只扫描指定长镜头区间，寻找被全画面平均分数掩盖的局部硬切。"""
    if not ranges or frame_rate <= 0:
        return []

    capture = cv2.VideoCapture(str(input_path))
    if not capture.isOpened():
        log("局部画面复检跳过：无法打开视频")
        return []

    boundaries = []
    try:
        for start, end in ranges:
            start_frame = max(0, int(start * frame_rate))
            end_frame = max(start_frame + 1, int(np.ceil(end * frame_rate)))
            capture.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
            ok, frame = capture.read()
            if not ok:
                continue
            previous = prepare_local_scan_frame(frame)
            samples = []
            frame_number = start_frame + 1
            while frame_number <= end_frame:
                ok, frame = capture.read()
                if not ok:
                    break
                current = prepare_local_scan_frame(frame)
                metrics = local_change_metrics(previous, current)
                metrics["frame"] = frame_number
                samples.append(metrics)
                previous = current
                frame_number += 1

            cut_frames = select_local_cut_frames(samples, frame_rate, threshold)
            boundaries.extend(frame / frame_rate for frame in cut_frames)
    finally:
        capture.release()

    return sorted({round(boundary, 6) for boundary in boundaries})


def refine_long_scenes(
    input_path,
    scenes,
    threshold,
    min_scene_len,
    merge_shorter_than,
    adaptive_threshold,
    max_scene_duration=LONG_SCENE_DURATION,
):
    """用较低阈值复检异常长镜头，只补充长镜头内部的可信切点。"""
    if not scenes or not any(scene["duration"] > max_scene_duration for scene in scenes):
        return scenes, 0

    retry_threshold = max(1.0, threshold * LONG_SCENE_THRESHOLD_RATIO)
    if retry_threshold >= threshold:
        return scenes, 0

    log(f"发现超长切片，使用阈值 {retry_threshold:g} 复检其内部镜头边界")
    retry_scene_list = detect_scenes(
        input_path,
        "content",
        retry_threshold,
        min_scene_len,
        adaptive_threshold,
    )
    retry_boundaries = sorted(
        {
            round(start_time.get_seconds(), 6)
            for start_time, _ in retry_scene_list
            if start_time.get_seconds() > 0
        }
    )
    frame_rate = probe_video_info(input_path)[1]
    long_ranges = [
        (scene["start"], scene["end"])
        for scene in scenes
        if scene["duration"] > max_scene_duration
    ]
    local_boundaries = detect_local_boundaries(
        input_path,
        long_ranges,
        threshold,
        frame_rate,
    )
    if local_boundaries:
        log(f"局部画面复检：发现 {len(local_boundaries)} 个候选切点")
    retry_boundaries = sorted({*retry_boundaries, *local_boundaries})
    minimum_piece_duration = max(min_scene_len, merge_shorter_than)
    refined = []
    added_cuts = 0

    for scene in scenes:
        if scene["duration"] <= max_scene_duration:
            refined.append(dict(scene))
            continue

        cuts = [
            boundary
            for boundary in retry_boundaries
            if scene["start"] + minimum_piece_duration
            <= boundary
            <= scene["end"] - minimum_piece_duration
        ]
        points = [scene["start"], *cuts, scene["end"]]
        for start, end in zip(points, points[1:]):
            refined.append(scene_record(len(refined) + 1, start, end))
        if cuts:
            added_cuts += len(cuts)
            log(f"超长切片复检：在 {scene['start_timecode']}–{scene['end_timecode']} 补充 {len(cuts)} 个切点")

    for index, scene in enumerate(refined, start=1):
        scene["index"] = index
    return refined, added_cuts


def export_scene(
    input_path,
    scene,
    clips_dir,
    keyframes_dir,
    accurate,
    no_split,
    no_keyframes,
    encoder,
    quality,
    output_frame_rate,
):
    name = f"shot_{scene['index']:03d}"
    if not no_split:
        clip_path = clips_dir / f"{name}.mp4"
        split_clip(
            input_path,
            clip_path,
            scene["start"],
            scene["end"],
            accurate,
            encoder,
            quality,
            target_frame_rate=output_frame_rate,
        )
        scene["video"] = str(clip_path)
    else:
        scene["video"] = ""

    if not no_keyframes:
        keyframe_path = keyframes_dir / f"{name}.jpg"
        extract_keyframe(input_path, keyframe_path, scene["start"] + scene["duration"] / 2)
        scene["keyframe"] = str(keyframe_path)
    else:
        scene["keyframe"] = ""


def dedupe_boundaries(input_path, scenes, clips_dir, keyframes_dir, accurate, no_keyframes, output_frame_rate, max_frames, encoder, quality):
    """相邻 clip 头尾有重复帧时，把重复帧只保留在后一个 clip。"""
    if max_frames <= 0:
        return 0

    fixes = 0
    frame_duration = 1.0 / output_frame_rate
    for index in range(len(scenes) - 1):
        prev_scene = scenes[index]
        next_scene = scenes[index + 1]
        prev_clip = clips_dir / f"shot_{prev_scene['index']:03d}.mp4"
        next_clip = clips_dir / f"shot_{next_scene['index']:03d}.mp4"
        trimmed_frames = 0
        while trimmed_frames < max_frames:
            overlap = detect_boundary_overlap(
                prev_clip,
                next_clip,
                max_frames=max_frames,
                frame_rate=output_frame_rate,
            )
            if overlap <= 0:
                break

            overlap = min(overlap, max_frames - trimmed_frames)
            new_end = round(prev_scene["end"] - overlap * frame_duration, 6)
            if new_end <= prev_scene["start"] + frame_duration:
                break

            prev_scene["end"] = new_end
            refresh_scene(prev_scene)
            export_scene(
                input_path,
                prev_scene,
                clips_dir,
                keyframes_dir,
                accurate,
                False,
                no_keyframes,
                encoder,
                quality,
                output_frame_rate,
            )
            trimmed_frames += overlap

        if trimmed_frames:
            fixes += 1
            log(f"去除边界重复帧：第 {prev_scene['index']:03d} 个片段裁掉 {trimmed_frames} 帧")
    return fixes


@dataclass(frozen=True)
class ShotSplitResult:
    input_path: Path
    output_dir: Path
    scenes: list[dict[str, Any]]
    effective_detector: str
    effective_threshold: float
    effective_merge_shorter_than: float
    merge_count: int
    long_scene_cut_count: int
    dedupe_count: int
    output_frame_rate: float


def split_shots(
    input_path: Path,
    output_dir: Path,
    *,
    detector: str = "content",
    threshold: float = 50.0,
    adaptive_threshold: float = 4.0,
    min_scene_len: float = 1.6,
    accurate: bool = False,
    no_split: bool = False,
    no_keyframes: bool = False,
    boundary_dedupe_frames: int = 5,
    merge_shorter_than: float = 2.0,
    encoder: str = "auto",
    quality: str = "balanced",
    frame_rate: str = "auto",
    target_frame_rate: float | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> ShotSplitResult:
    input_path = resolve_existing_path(input_path)
    output_dir = output_dir.expanduser().resolve()
    clips_dir = output_dir
    keyframes_dir = output_dir / "keyframes"
    output_dir.mkdir(parents=True, exist_ok=True)
    if not no_keyframes:
        keyframes_dir.mkdir(parents=True, exist_ok=True)

    def _report(progress: float, stage: str):
        if progress_callback:
            progress_callback(progress, stage)

    _report(0.1, "正在读取视频信息")
    log("正在读取视频信息")
    duration, video_frame_rate = probe_video_info(input_path)
    output_frame_rate = target_frame_rate
    if output_frame_rate is None:
        output_frame_rate = video_frame_rate if frame_rate == "auto" else float(frame_rate)
    log(f"视频时长：{seconds_to_timecode(duration)}")
    log(f"视频帧率：{video_frame_rate:.2f}")

    _report(0.2, "正在检测镜头边界")
    scene_list, effective_detector, effective_threshold = detect_scenes_with_fallback(
        input_path,
        detector,
        threshold,
        min_scene_len,
        adaptive_threshold,
        duration,
    )
    log(f"镜头检测完成：发现 {len(scene_list)} 个原始镜头")
    original_scenes = build_scenes(scene_list, duration)
    preliminary_scenes, _ = merge_short_scenes(original_scenes, merge_shorter_than, log_merges=False)
    effective_merge_shorter_than = oversegmented_merge_threshold(
        preliminary_scenes,
        merge_shorter_than,
        duration,
    )
    scenes, merge_count = merge_short_scenes(original_scenes, effective_merge_shorter_than)
    scenes, long_scene_cut_count = refine_long_scenes(
        input_path,
        scenes,
        effective_threshold,
        min_scene_len,
        effective_merge_shorter_than,
        adaptive_threshold,
    )
    log(f"准备导出 {len(scenes)} 个切片")

    total_scenes = len(scenes)
    for index, scene in enumerate(scenes, start=1):
        progress = 0.3 + 0.5 * (index / max(1, total_scenes))
        _report(progress, f"正在导出切片：{index}/{total_scenes}")
        log(f"正在导出切片：{index}/{total_scenes}")
        export_scene(
            input_path,
            scene,
            clips_dir,
            keyframes_dir,
            accurate,
            no_split,
            no_keyframes,
            encoder,
            quality,
            output_frame_rate,
        )

    dedupe_count = 0
    if not no_split:
        _report(0.85, "正在检查切片边界，去除重复帧")
        log("正在检查切片边界，去除重复帧")
        dedupe_count = dedupe_boundaries(
            input_path,
            scenes,
            clips_dir,
            keyframes_dir,
            accurate,
            no_keyframes,
            output_frame_rate,
            boundary_dedupe_frames,
            encoder,
            quality,
        )

    write_scene_reports(output_dir, scenes)
    _report(0.9, "生成报告完成")
    log(f"输入视频：{input_path}")
    log(f"切片目录：{output_dir}")
    log(f"最终切片数：{len(scenes)}")

    return ShotSplitResult(
        input_path=input_path,
        output_dir=output_dir,
        scenes=scenes,
        effective_detector=effective_detector,
        effective_threshold=effective_threshold,
        effective_merge_shorter_than=effective_merge_shorter_than,
        merge_count=merge_count,
        long_scene_cut_count=long_scene_cut_count,
        dedupe_count=dedupe_count,
        output_frame_rate=output_frame_rate,
    )


def split_video_from_args(args):
    input_path = resolve_existing_path(args.input)
    output_dir = (args.output or input_path.with_suffix("")).expanduser().resolve()
    result = split_shots(
        input_path=input_path,
        output_dir=output_dir,
        detector=args.detector,
        threshold=args.threshold,
        adaptive_threshold=args.adaptive_threshold,
        min_scene_len=args.min_scene_len,
        accurate=args.accurate,
        no_split=args.no_split,
        no_keyframes=args.no_keyframes,
        boundary_dedupe_frames=args.boundary_dedupe_frames,
        merge_shorter_than=args.merge_shorter_than,
        encoder=args.encoder,
        quality=args.quality,
        frame_rate=args.frame_rate,
        target_frame_rate=getattr(args, "target_frame_rate", None),
    )
    detector_labels = {"content": "内容变化检测", "adaptive": "自适应检测"}
    quality_labels = {"fast": "快速", "balanced": "均衡", "quality": "高质量"}
    encoder_label = "自动选择" if args.encoder == "auto" else args.encoder
    log(f"检测方式：{detector_labels.get(result.effective_detector, result.effective_detector)}")
    log(f"检测阈值：{result.effective_threshold}")
    log(f"最短镜头：{args.min_scene_len} 秒")
    log(f"短片段合并阈值：{result.effective_merge_shorter_than} 秒")
    log(f"合并过短片段：{result.merge_count} 个")
    log(f"超长切片补充切点：{result.long_scene_cut_count} 个")
    log(f"边界修复：{result.dedupe_count} 处")
    log(f"输出帧率：{result.output_frame_rate:.3f} fps")
    log(f"编码器：{encoder_label}")
    log(f"输出质量：{quality_labels.get(args.quality, args.quality)}")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Split a video into shots with PySceneDetect.")
    parser.add_argument("input", type=Path, help="Input video file")
    parser.add_argument("-o", "--output", type=Path, help="Output directory")
    parser.add_argument("--detector", choices=["content", "adaptive"], default="content")
    parser.add_argument("--threshold", type=float, default=50.0, help="ContentDetector threshold. Higher cuts less.")
    parser.add_argument(
        "--adaptive-threshold",
        type=float,
        default=4.0,
        help="AdaptiveDetector threshold. Higher cuts less.",
    )
    parser.add_argument("--min-scene-len", type=float, default=1.6, help="Minimum shot length in seconds.")
    parser.add_argument("--accurate", action="store_true", help="Re-encode for more accurate boundaries.")
    parser.add_argument("--no-split", action="store_true", help="Only write reports/keyframes; do not export clips.")
    parser.add_argument("--no-keyframes", action="store_true", help="Do not export keyframe images.")
    parser.add_argument("--boundary-dedupe-frames", type=int, default=5, help="Compare this many edge frames to remove duplicate boundary frames.")
    parser.add_argument("--merge-shorter-than", type=float, default=2.0, help="Merge shots shorter than this many seconds into the previous shot.")
    parser.add_argument("--encoder", default="auto", choices=["auto", "libx264", "h264_videotoolbox", "h264_nvenc", "h264_qsv"])
    parser.add_argument("--quality", default="balanced", choices=["fast", "balanced", "quality"])
    parser.add_argument("--frame-rate", default="auto", choices=["auto", "30", "60"])
    return parser.parse_args(argv)


def main():
    split_video_from_args(parse_args())


if __name__ == "__main__":
    main()
