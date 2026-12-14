"""Known model sources and validated imports, called only by setup endpoints."""
from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile

from .downloads import download
from .models import catalog, model_file

SOURCES = {
    "infer_model.pth": "https://raw.githubusercontent.com/YaoFANGUK/video-subtitle-remover/66241f64c1be5ea6673bb33d10862324258e97ad/backend/models/sttn-auto/infer_model.pth",
    "realesr-general-x4v3.pth": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
    "face_detection_yunet_2023mar.onnx": "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "face_parsing_bisenet_resnet18.onnx": "https://github.com/yakhyo/face-parsing/releases/download/weights/resnet18.onnx",
}


def artifact(model_id: str, filename: str) -> dict:
    for model in catalog():
        if model["id"] == model_id:
            for entry in model.get("artifacts", []):
                if entry["file"] == filename:
                    return entry
    raise ValueError("不支持的模型文件，请选择此模型列出的权重文件")


def validate(path: Path, entry: dict):
    if path.stat().st_size != entry["size_bytes"]:
        raise ValueError("模型文件大小不符，请选择上游发布的完整权重")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != entry["sha256"]:
        raise ValueError("模型文件校验失败，请选择与当前工具匹配的权重")


def install(filename: str, progress):
    entry = next(entry for model in catalog() for entry in model.get("artifacts", [])
                 if entry["file"] == filename)
    destination = model_file(filename)
    if destination.is_file():
        try:
            validate(destination, entry)
            return
        except ValueError:
            pass
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        temporary = Path(work) / filename
        download(SOURCES[filename], temporary, progress, maximum=entry["size_bytes"])
        validate(temporary, entry)
        temporary.replace(destination)
