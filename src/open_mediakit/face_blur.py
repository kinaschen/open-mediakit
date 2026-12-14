from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .face_parsing import FaceParser, FaceParsingError
from .models import model_file


class FaceBlurError(RuntimeError):
    """图片人脸打码失败。"""


class FaceNotFoundError(FaceBlurError):
    """图片中没有检测到人脸。"""


@dataclass(frozen=True)
class FaceBlurResult:
    input_path: Path
    output_path: Path
    faces: tuple[tuple[int, int, int, int], ...]


def read_image(path: Path) -> np.ndarray:
    source = path.expanduser().resolve()
    if not source.is_file():
        raise FaceBlurError(f"图片不存在：{source}")
    data = np.fromfile(source, dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if image is None or image.size == 0:
        raise FaceBlurError(f"无法读取图片：{source}")
    if image.ndim not in (2, 3):
        raise FaceBlurError("不支持的图片通道格式")
    return image


def detect_faces(
    image: np.ndarray,
    *,
    scale_factor: float = 1.08,
    min_neighbors: int = 4,
    min_face_ratio: float = 0.015,
    max_detection_dimension: int = 1600,
    model_path: Path | None = None,
) -> tuple[tuple[int, int, int, int], ...]:
    """使用 YuNet 检测正脸、侧脸及仰俯视人脸，返回原图坐标。"""
    if scale_factor <= 1:
        raise ValueError("scale_factor 必须大于 1")
    if min_neighbors < 1:
        raise ValueError("min_neighbors 必须大于 0")
    if not 0 < min_face_ratio < 1:
        raise ValueError("min_face_ratio 必须在 (0, 1) 内")

    height, width = image.shape[:2]
    longest = max(height, width)
    detection_scale = (
        max_detection_dimension / longest
        if longest > max_detection_dimension
        else 1.0
    )
    if detection_scale < 1:
        working = cv2.resize(
            image,
            (max(1, round(width * detection_scale)), max(1, round(height * detection_scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        working = image

    selected_model = model_path or model_file("face_detection_yunet_2023mar.onnx")
    if not selected_model.is_file():
        raise FaceBlurError(f"缺少 YuNet 人脸检测模型：{selected_model}")
    try:
        from .video_face_blur import YuNetFaceDetector

        detected = YuNetFaceDetector(selected_model, score_threshold=0.35,
                                     max_detection_dimension=max_detection_dimension).detect(working)
    except (cv2.error, RuntimeError, ValueError) as error:
        raise FaceBlurError(f"YuNet 人脸检测失败：{error}") from error
    inverse_scale = 1.0 / detection_scale
    faces = [
        (
            max(0, round(float(x) * inverse_scale)),
            max(0, round(float(y) * inverse_scale)),
            min(width, round(float(face_width) * inverse_scale)),
            min(height, round(float(face_height) * inverse_scale)),
        )
        for x, y, face_width, face_height in detected
    ]
    return tuple(sorted(faces, key=lambda face: (face[1], face[0])))


def expand_face_box(
    face: tuple[int, int, int, int],
    image_width: int,
    image_height: int,
    margin_ratio: float,
) -> tuple[int, int, int, int]:
    x, y, width, height = face
    margin_x = round(width * margin_ratio)
    margin_y = round(height * margin_ratio)
    left = max(0, x - margin_x)
    top = max(0, y - margin_y)
    right = min(image_width, x + width + margin_x)
    bottom = min(image_height, y + height + margin_y)
    return left, top, right - left, bottom - top


def apply_blur(
    image: np.ndarray,
    face: tuple[int, int, int, int],
    blur_strength: int,
    mask: np.ndarray,
) -> None:
    if not 1 <= blur_strength <= 100:
        raise ValueError("blur_strength 必须在 [1, 100] 内")
    x, y, width, height = face
    if width <= 0 or height <= 0:
        return
    region = image[y : y + height, x : x + width]
    minimum_dimension = min(cv2.boundingRect((mask > 0).astype(np.uint8))[2:])
    maximum_kernel = (
        minimum_dimension if minimum_dimension % 2 == 1 else minimum_dimension - 1
    )
    if maximum_kernel < 3:
        return
    kernel = max(3, round(minimum_dimension * blur_strength / 100))
    if kernel % 2 == 0:
        kernel += 1
    kernel = min(kernel, maximum_kernel)
    # 归一化卷积只采样脸部颜色，避免把黑色头发和背景颜色混入脸部边缘。
    weights = (mask > 0).astype(np.float32)
    if region.ndim == 3:
        weights = weights[..., None]
        mask = mask[..., None]
    sigma = max(1.0, kernel / 3)
    numerator = cv2.GaussianBlur(region * weights, (kernel, kernel), sigmaX=sigma)
    denominator = cv2.GaussianBlur(weights, (kernel, kernel), sigmaX=sigma)
    if region.ndim == 3:
        denominator = denominator[..., None]
    blurred = numerator / np.maximum(denominator, 1e-6)
    blended = np.rint(region * (1.0 - mask) + blurred * mask)
    blended = np.clip(blended, 0, np.iinfo(region.dtype).max).astype(region.dtype)
    if region.ndim == 3 and region.shape[2] == 4:
        blended[..., 3] = region[..., 3]
    region[:] = blended


def write_image(path: Path, image: np.ndarray, jpeg_quality: int = 95) -> None:
    suffix = path.suffix.lower()
    extension = ".jpg" if suffix in (".jpg", ".jpeg") else suffix
    if extension not in (".jpg", ".png", ".webp"):
        raise FaceBlurError("输出格式只支持 JPG、PNG 或 WebP")
    parameters: list[int] = []
    if extension == ".jpg":
        parameters = [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality]
    elif extension == ".webp":
        parameters = [cv2.IMWRITE_WEBP_QUALITY, jpeg_quality]
    ok, encoded = cv2.imencode(extension, image, parameters)
    if not ok:
        raise FaceBlurError(f"无法编码输出图片：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded.tobytes())


def blur_faces(
    input_path: Path,
    output_path: Path,
    *,
    blur_strength: int = 45,
    margin_ratio: float = 0.0,
    jpeg_quality: int = 95,
) -> FaceBlurResult:
    source = input_path.expanduser().resolve()
    destination = output_path.expanduser().resolve()
    if source == destination:
        raise FaceBlurError("输出图片不能覆盖输入图片")
    if destination.exists():
        raise FaceBlurError(f"输出文件已存在：{destination}")
    if not 0 <= margin_ratio <= 1:
        raise ValueError("margin_ratio 必须在 [0, 1] 内")
    if not 1 <= jpeg_quality <= 100:
        raise ValueError("jpeg_quality 必须在 [1, 100] 内")

    image = read_image(source)
    detected_faces = detect_faces(image)
    if not detected_faces:
        raise FaceNotFoundError("未检测到人脸，打码失败")

    height, width = image.shape[:2]
    output = image.copy()
    try:
        parser = FaceParser()
        for face in detected_faces:
            # 分割需要包含发际线和下颌的上下文，外扩只影响识别范围，不扩大打码范围。
            box = expand_face_box(face, width, height, max(0.2, margin_ratio))
            x, y, crop_width, crop_height = box
            crop = image[y : y + crop_height, x : x + crop_width]
            local_face = (face[0] - x, face[1] - y, face[2], face[3])
            mask = parser.create_mask(crop, local_face)
            apply_blur(output, box, blur_strength, mask)
    except FaceParsingError as error:
        raise FaceBlurError(str(error)) from error
    write_image(destination, output, jpeg_quality)
    return FaceBlurResult(source, destination, detected_faces)


def default_output_path(input_path: Path) -> Path:
    source = input_path.expanduser()
    suffix = source.suffix if source.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") else ".jpg"
    return source.with_name(f"{source.stem}_blur{suffix}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="检测图片中的人脸并应用模糊。")
    parser.add_argument("input", type=Path, help="输入图片")
    parser.add_argument("-o", "--output", type=Path, help="输出图片")
    parser.add_argument(
        "--blur-strength",
        type=int,
        default=45,
        help="模糊强度，范围 1-100",
    )
    parser.add_argument(
        "--margin-ratio", type=float, default=0.0,
        help="分割上下文外扩比例；内部自动留出识别上下文，不扩大打码范围",
    )
    parser.add_argument("--quality", type=int, default=95, help="JPG/WebP 输出质量")
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    output = args.output or default_output_path(args.input)
    try:
        result = blur_faces(
            args.input,
            output,
            blur_strength=args.blur_strength,
            margin_ratio=args.margin_ratio,
            jpeg_quality=args.quality,
        )
    except FaceBlurError as error:
        print(f"打码失败：{error}", file=sys.stderr)
        raise SystemExit(2) from error
    print(f"检测到 {len(result.faces)} 张人脸")
    print(f"输出：{result.output_path}")


if __name__ == "__main__":
    main()
