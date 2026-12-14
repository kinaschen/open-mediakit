from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


class STTNLiteError(RuntimeError):
    """STTN Lite 初始化或推理失败。"""


def require_torch():
    try:
        import torch
    except ImportError as error:
        raise STTNLiteError(
            "缺少 PyTorch，请先执行：uv sync --extra subtitle-removal"
        ) from error
    return torch


def select_device(requested: str = "auto"):
    torch = require_torch()
    if requested == "auto":
        if torch.cuda.is_available():
            return torch.device("cuda")
        if torch.backends.mps.is_available() and torch.backends.mps.is_built():
            return torch.device("mps")
        return torch.device("cpu")
    if requested == "cuda" and not torch.cuda.is_available():
        raise STTNLiteError("当前环境没有可用的 CUDA")
    if requested == "mps" and not (
        torch.backends.mps.is_available() and torch.backends.mps.is_built()
    ):
        raise STTNLiteError("当前环境没有可用的 Apple MPS")
    return torch.device(requested)


class STTNLite:
    input_width = 640
    input_height = 120

    def __init__(
        self,
        model_path: Path,
        *,
        device: str = "auto",
        neighbor_stride: int = 5,
        reference_length: int = 10,
    ) -> None:
        torch = require_torch()
        from .network import InpaintGenerator

        path = model_path.expanduser().resolve()
        if not path.is_file():
            raise STTNLiteError(f"STTN 模型不存在：{path}")
        self.torch = torch
        self.device = select_device(device)
        self.neighbor_stride = neighbor_stride
        self.reference_length = reference_length
        self.model = InpaintGenerator().to(self.device)
        try:
            checkpoint = torch.load(path, map_location="cpu", weights_only=True)
            self.model.load_state_dict(checkpoint["netG"])
        except Exception as error:
            raise STTNLiteError(f"无法加载 STTN 模型：{error}") from error
        self.model.eval()

    def _reference_indices(self, neighbors: list[int], length: int) -> list[int]:
        return [
            index
            for index in range(0, length, self.reference_length)
            if index not in neighbors
        ]

    def inpaint_crop(self, crops: list[np.ndarray]) -> list[np.ndarray]:
        if not crops:
            return []
        torch = self.torch
        resized = [
            cv2.resize(crop, (self.input_width, self.input_height))
            for crop in crops
        ]
        rgb = np.stack([cv2.cvtColor(frame, cv2.COLOR_BGR2RGB) for frame in resized])
        tensor = (
            torch.from_numpy(rgb)
            .permute(0, 3, 1, 2)
            .contiguous()
            .float()
            .div(255)
            .mul(2)
            .sub(1)
            .to(self.device)
        )
        length = len(crops)
        completed: list[np.ndarray | None] = [None] * length
        try:
            with torch.inference_mode():
                features = self.model.encoder(tensor)
                _, channels, feature_height, feature_width = features.shape
                features = features.view(
                    1, length, channels, feature_height, feature_width
                )
                for center in range(0, length, self.neighbor_stride):
                    neighbors = list(
                        range(
                            max(0, center - self.neighbor_stride),
                            min(length, center + self.neighbor_stride + 1),
                        )
                    )
                    references = self._reference_indices(neighbors, length)
                    selected = neighbors + references
                    inferred = self.model.infer(features[0, selected])
                    predicted = torch.tanh(self.model.decoder(inferred[: len(neighbors)]))
                    predicted = (
                        predicted.add(1)
                        .div(2)
                        .clamp(0, 1)
                        .mul(255)
                        .byte()
                        .cpu()
                        .permute(0, 2, 3, 1)
                        .numpy()
                    )
                    for offset, frame_index in enumerate(neighbors):
                        image = cv2.cvtColor(predicted[offset], cv2.COLOR_RGB2BGR)
                        if completed[frame_index] is None:
                            completed[frame_index] = image
                        else:
                            completed[frame_index] = cv2.addWeighted(
                                completed[frame_index], 0.5, image, 0.5, 0
                            )
        except RuntimeError as error:
            raise STTNLiteError(f"STTN 推理失败（设备 {self.device}）：{error}") from error
        finally:
            del tensor
            if self.device.type == "cuda":
                torch.cuda.empty_cache()
            elif self.device.type == "mps":
                torch.mps.empty_cache()
        if any(frame is None for frame in completed):
            raise STTNLiteError("STTN 没有返回完整帧序列")
        return [frame for frame in completed if frame is not None]
