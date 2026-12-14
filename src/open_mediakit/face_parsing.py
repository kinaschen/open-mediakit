from __future__ import annotations


import cv2
import numpy as np


from .models import model_file

MODEL_PATH = model_file("face_parsing_bisenet_resnet18.onnx")
# CelebAMask-HQ：面部皮肤、眉眼、眼镜、鼻子、口腔和嘴唇；排除头发、耳朵和脖子。
FACE_LABELS = (1, 2, 3, 4, 5, 6, 10, 11, 12, 13)


class FaceParsingError(RuntimeError):
    """无法可靠分割脸部时停止，避免退回会覆盖头发的粗略遮罩。"""


class FaceParser:
    def __init__(self) -> None:
        if not MODEL_PATH.is_file():
            raise FaceParsingError(f"缺少人脸分割模型：{MODEL_PATH}")
        try:
            self.net = cv2.dnn.readNetFromONNX(str(MODEL_PATH))
            self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
            self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        except cv2.error as error:
            raise FaceParsingError(f"无法加载人脸分割模型：{error}") from error

    def create_mask(
        self,
        image: np.ndarray,
        face: tuple[int, int, int, int],
    ) -> np.ndarray:
        """在带上下文的裁图内分割目标脸部；头发和背景的权重始终为零。"""
        if image.ndim == 2:
            rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
        elif image.shape[2] == 4:
            rgb = cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
        else:
            rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        normalized = cv2.resize(rgb, (512, 512)).astype(np.float32)
        normalized /= np.iinfo(image.dtype).max
        normalized = (normalized - np.array([0.485, 0.456, 0.406], np.float32)) / np.array(
            [0.229, 0.224, 0.225], np.float32
        )
        try:
            self.net.setInput(normalized.transpose(2, 0, 1)[None])
            output = self.net.forward()
        except cv2.error as error:
            raise FaceParsingError(f"人脸分割失败：{error}") from error
        labels = output[0].argmax(axis=0).astype(np.uint8)
        binary = cv2.resize(
            np.isin(labels, FACE_LABELS).astype(np.uint8),
            (image.shape[1], image.shape[0]),
            interpolation=cv2.INTER_NEAREST,
        )
        # 只保留与当前检测框重叠最多的脸，防止裁图中的邻近人脸被重复处理。
        count, components = cv2.connectedComponents(binary)
        x, y, width, height = face
        overlaps = np.bincount(
            components[y : y + height, x : x + width].ravel(), minlength=count
        )
        overlaps[0] = 0
        if overlaps.max() < max(16, width * height * 0.02):
            raise FaceParsingError("无法可靠分割脸部，请换用更清晰的图片")
        binary = (components == overlaps.argmax()).astype(np.uint8)
        # 仅向脸部内部羽化，禁止模糊权重向发丝或背景扩散。
        distance = cv2.distanceTransform(binary, cv2.DIST_L2, 5)
        feather = max(1.0, min(width, height) * 0.008)
        return np.clip(distance / feather, 0.0, 1.0)
