"""Isolated upstream inference; importing this module never loads torch."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import signal
import subprocess
import sys

import cv2
import numpy as np

from .raw_video import close_raw_video_writer, start_raw_video_writer
from .video_depth import (
    COLOR_MODES, INPUT_SIZES, MAX_FRAMES, MAX_RESOLUTION, PERSON_SHA256, PERSON_WEIGHTS,
    UPSTREAM_REVISION, WEIGHTS_SHA256,
    VideoDepthError, file_sha256, source_files, validate_video,
)


def load_predictor(root, device, input_size, progress):
    import torch

    if device == "cuda" and not torch.cuda.is_available():
        raise VideoDepthError("当前机器没有可用的 CUDA；CPU 仅适合手动小样本调试")
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest.get("revision") != UPSTREAM_REVISION:
        raise VideoDepthError("深度模型源码版本不匹配，请重新准备模型")
    # Check every source file before importing code from the prepared directory.
    for path, digest in source_files(root, manifest):
        if file_sha256(path) != digest:
            raise VideoDepthError("深度模型源码校验失败，请重新准备模型")
    weights = root / "video_depth_anything_vits.pth"
    if file_sha256(weights) != WEIGHTS_SHA256:
        raise VideoDepthError("Small 权重校验失败，请重新准备模型")
    sys.path.insert(0, str(root / "upstream"))
    from video_depth_anything import video_depth as upstream

    model = upstream.VideoDepthAnything(encoder="vits", features=64,
                                       out_channels=[48, 96, 192, 384], metric=False)
    model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True), strict=True)
    model.to(device).eval()
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()

    def report_windows(windows):
        for index, window in enumerate(windows):
            progress({"progress": .15 + .65 * index / max(1, len(windows)),
                      "stage": "正在提取视频深度", "window": index + 1, "windows": len(windows)})
            yield window

    # Keep upstream's temporal windows, keyframes and alignment unchanged.
    upstream.tqdm = report_windows

    def infer(frames, fps, size):
        with torch.inference_mode():
            return model.infer_video_depth(frames, fps, input_size=size,
                                           device=device, fp32=device != "cuda")[0]

    def predict(frames, fps):
        size = input_size
        try:
            depths = infer(frames, fps, size)
        except torch.OutOfMemoryError:
            if device != "cuda" or size != 518:
                raise
            size = 392
        if size != input_size:
            # Leave the exception scope so the traceback no longer holds CUDA tensors.
            progress({"progress": .15, "stage": "正在切换至省显存模式", "input_size": size})
            torch.cuda.empty_cache()
            depths = infer(frames, fps, size)
        peak = torch.cuda.max_memory_allocated() / 1024 ** 2 if device == "cuda" else 0
        return depths, peak, size

    return predict


def load_person_mask(root, device):
    import torch
    from torchvision.models.segmentation import (
        DeepLabV3_MobileNet_V3_Large_Weights, deeplabv3_mobilenet_v3_large,
    )

    path = root / PERSON_WEIGHTS
    if not path.is_file() or file_sha256(path) != PERSON_SHA256:
        raise VideoDepthError("人物分割权重缺失或校验失败，请重新准备模型")
    categories = DeepLabV3_MobileNet_V3_Large_Weights.COCO_WITH_VOC_LABELS_V1.meta["categories"]
    person_index = categories.index("person")
    model = deeplabv3_mobilenet_v3_large(weights=None, weights_backbone=None,
                                         num_classes=len(categories), aux_loss=True)
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    model.to(device).eval()
    mean = torch.tensor([.485, .456, .406], device=device).view(3, 1, 1)
    std = torch.tensor([.229, .224, .225], device=device).view(3, 1, 1)

    @torch.inference_mode()
    def mask(rgb):
        height, width = rgb.shape[:2]
        scale = min(520 / min(height, width), 928 / max(height, width))
        scaled = cv2.resize(rgb, (max(1, round(width * scale)), max(1, round(height * scale))))
        tensor = torch.from_numpy(scaled).to(device).permute(2, 0, 1).float().div_(255)
        logits = model(tensor.sub_(mean).div_(std).unsqueeze(0))["out"][0]
        confidence = logits.softmax(0)[person_index].cpu().numpy()
        confidence = cv2.resize(confidence, (width, height))
        # A narrow transition keeps fine edges while making background pixels fully black.
        return np.clip((confidence - .35) / .30, 0, 1)

    return mask


def depth_range(depths, enhance_contrast):
    if enhance_contrast:
        # Sample each frame at bounded spatial resolution to avoid copying the whole clip.
        samples = depths[:, ::max(1, (depths.shape[1] + 63) // 64),
                         ::max(1, (depths.shape[2] + 63) // 64)]
        low, high = np.percentile(samples, (1, 99))
        if high > low:
            return float(low), float(high)
    return float(depths.min()), float(depths.max())


def process_video(source, destination, *, predictor, device, progress,
                  color_mode="grayscale", enhance_contrast=False, person_model_root=None):
    info = validate_video(source)
    fps = float(info["fps"])
    capture = cv2.VideoCapture(str(source))
    frames = []
    try:
        if not capture.isOpened():
            raise VideoDepthError("无法解码输入视频")
        expected = round(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if len(frames) >= MAX_FRAMES:
                raise VideoDepthError("深度提取最多支持 900 帧，请先剪辑视频")
            height, width = frame.shape[:2]
            scale = min(1, MAX_RESOLUTION / max(width, height))
            size = tuple(max(2, round(value * scale / 2) * 2) for value in (width, height))
            frames.append(cv2.cvtColor(cv2.resize(frame, size), cv2.COLOR_BGR2RGB))
            if len(frames) % 30 == 0:
                progress({"progress": .05 + .1 * len(frames) / max(expected, len(frames)),
                          "stage": "正在读取视频", "processed_frames": len(frames)})
    finally:
        capture.release()
    if not frames or (expected > 0 and len(frames) != expected):
        raise VideoDepthError("输入视频解码不完整")
    frames = np.stack(frames)
    depths, peak, size = predictor(frames, fps)
    height, width = frames.shape[1:3]
    count = len(frames)
    person_mask = None
    if person_model_root is None:
        del frames
    else:
        progress({"progress": .8, "stage": "正在加载人物分割模型"})
        person_mask = load_person_mask(person_model_root, device)
    if depths.shape != (count, height, width) or not all(np.isfinite(depth).all() for depth in depths):
        raise VideoDepthError("模型返回的深度数据不完整或无效")
    low, high = depth_range(depths, enhance_contrast)
    # One range for the whole clip avoids introducing per-frame brightness flicker.
    span = max(high - low, 1e-6)
    process = None
    completed = False
    try:
        process = start_raw_video_writer(source, destination, width, height, fps,
                                         strip_audio=True, grayscale=color_mode == "grayscale")
        for index, depth in enumerate(depths):
            gray = np.clip((depth - low) / span * 255, 0, 255).astype(np.uint8)
            frame = (cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO) if color_mode == "color"
                     else cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR))
            if person_mask is not None:
                alpha = person_mask(frames[index])
                frame = (frame * alpha[:, :, None]).astype(np.uint8)
            process.stdin.write(frame.tobytes())
            if index % 10 == 0:
                progress({"progress": .8 + .15 * (index + 1) / count,
                          "stage": "正在保留人物深度" if person_mask else "正在编码深度视频",
                          "processed_frames": index + 1,
                          "total_frames": count})
        code, stderr = close_raw_video_writer(process)
        if code:
            raise VideoDepthError(f"深度视频编码失败：{stderr[-500:]}")
        completed = True
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if process is not None:
            for stream in (process.stdin, process.stderr):
                if stream and not stream.closed:
                    try:
                        stream.close()
                    except BrokenPipeError:
                        pass
        if not completed:
            destination.unlink(missing_ok=True)
    return {"frame_count": count, "device": device, "width": width, "height": height,
            "fps": fps, "input_size": size, "peak_vram_mib": round(peak, 2)}


def main():
    # The parent may time out only this worker while the job group stays alive.
    # Unwind process_video so its encoder is reaped before this process exits.
    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--status", required=True, type=Path)
    parser.add_argument("--input-size", choices=INPUT_SIZES, type=int, default=518)
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    parser.add_argument("--color-mode", choices=COLOR_MODES, default="grayscale")
    parser.add_argument("--enhance-contrast", action="store_true")
    parser.add_argument("--person-only", action="store_true")
    args = parser.parse_args()

    def progress(status):
        temporary = args.status.with_suffix(".tmp")
        temporary.write_text(json.dumps(status, ensure_ascii=False))
        temporary.replace(args.status)

    try:
        progress({"progress": .02, "stage": "正在加载 Small 深度模型"})
        predictor = load_predictor(args.root, args.device, args.input_size, progress)
        result = process_video(args.source, args.output, predictor=predictor,
                               device=args.device, progress=progress, color_mode=args.color_mode,
                               enhance_contrast=args.enhance_contrast,
                               person_model_root=args.root if args.person_only else None)
        if args.person_only and args.device == "cuda":
            import torch
            result["peak_vram_mib"] = round(torch.cuda.max_memory_allocated() / 1024 ** 2, 2)
        progress({"progress": .98, "stage": "深度视频已生成", "result": result})
    except Exception as error:
        args.output.unlink(missing_ok=True)
        message = str(error)
        if "out of memory" in message.lower():
            message = "省显存模式下可用显存仍不足，请确认 GPU 有空余显存后再试"
        progress({"error": message[:1000] or type(error).__name__})
        raise


if __name__ == "__main__":
    main()
