"""Tile-by-tile inference keeps the full 4x output off GPU memory."""
import hashlib

import cv2
import numpy as np

from ..models import model_file

DEFAULT_MODEL_PATH = model_file("realesr-general-x4v3.pth")
MODEL_SHA256 = "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292"
DEVICES = ("auto", "cuda", "mps", "cpu")


class UpscaleError(RuntimeError):
    pass


class LocalUpscaler:
    def __init__(self, *, device="auto", tile_size=128):
        try:
            import torch
            from .network import SRVGGNetCompact
        except ImportError as error:
            raise UpscaleError("缺少本地超清依赖，请执行 uv sync --extra local-upscale") from error
        if device not in DEVICES:
            raise UpscaleError("无效的本地超清设备")
        if device == "auto":
            device = ("cuda" if torch.cuda.is_available() else
                      "mps" if torch.backends.mps.is_available() else "cpu")
        if device == "cuda" and not torch.cuda.is_available():
            raise UpscaleError("当前服务器没有可用的 CUDA")
        if device == "mps" and not torch.backends.mps.is_available():
            raise UpscaleError("当前机器没有可用的 Apple MPS")
        self.torch = torch
        self.device = torch.device(device)
        self.tile_size = tile_size
        self.half = device == "cuda"
        try:
            if hashlib.sha256(DEFAULT_MODEL_PATH.read_bytes()).hexdigest() != MODEL_SHA256:
                raise ValueError("权重校验失败")
            saved = torch.load(DEFAULT_MODEL_PATH, map_location="cpu", weights_only=True)
            self.model = SRVGGNetCompact()
            self.model.load_state_dict(saved.get("params_ema", saved.get("params")), strict=True)
            self.model.eval().to(self.device)
            if self.half:
                self.model.half()
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
            raise UpscaleError("本地超清权重缺失、损坏或与当前设备不兼容，请联系管理员") from error

    def enhance(self, frame, size, *, style="natural", cancellation=None):
        height, width = frame.shape[:2]
        # 34 convolutions: a 40-pixel halo covers the receptive field at tile joins.
        pad, scale = 40, 4
        output = np.empty((height * scale, width * scale, 3), dtype=np.uint8)
        torch = self.torch
        try:
            with torch.inference_mode():
                for y in range(0, height, self.tile_size):
                    for x in range(0, width, self.tile_size):
                        if cancellation:
                            cancellation.raise_if_cancelled()
                        right, bottom = min(x + self.tile_size, width), min(y + self.tile_size, height)
                        left_pad, top_pad = max(0, x - pad), max(0, y - pad)
                        patch = frame[top_pad:min(height, bottom + pad), left_pad:min(width, right + pad)]
                        rgb = cv2.cvtColor(patch, cv2.COLOR_BGR2RGB)
                        tensor = torch.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).to(self.device)
                        tensor = (tensor.half() if self.half else tensor.float()).div_(255)
                        predicted = self.model(tensor)[0].float().clamp_(0, 1).mul_(255).round_().byte()
                        tile = predicted.permute(1, 2, 0).cpu().numpy()[:, :, ::-1]
                        top, left = (y - top_pad) * scale, (x - left_pad) * scale
                        output[y * scale:bottom * scale, x * scale:right * scale] = tile[
                            top:top + (bottom - y) * scale, left:left + (right - x) * scale]
                        del tensor, predicted
            enhanced = cv2.resize(output, size, interpolation=cv2.INTER_AREA)
            if style == "natural":
                original = cv2.resize(frame, size, interpolation=cv2.INTER_CUBIC)
                enhanced = cv2.addWeighted(enhanced, .65, original, .35, 0)
            return enhanced
        except RuntimeError as error:
            if cancellation:
                cancellation.raise_if_cancelled()
            raise UpscaleError("本地超清推理失败，可能显存不足；请降低输入分辨率后重试") from error

    def close(self):
        self.model = None
        if self.device.type == "cuda":
            self.torch.cuda.empty_cache()
        elif self.device.type == "mps":
            self.torch.mps.empty_cache()
