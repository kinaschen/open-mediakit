"""One discoverable contract for local CLI, HTTP, WebUI and agent adapters."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .models import artifact_ready
from .prepare import classify


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    inputs: dict
    parameters: dict
    required: tuple[str, ...] = ()
    defaults: dict | None = None
    extra: str | None = None
    models: tuple[str, ...] = ()
    external: bool = False

    def schema(self):
        status = self.availability()
        reason = status.get("unsupported_reason")
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "domain": self.name.split(".")[0],
            "async": True,
            "execution": "local",
            "inputs": {
                "type": "object",
                "properties": deepcopy(self.inputs),
                "required": list(self.inputs),
                "additionalProperties": False,
            },
            "parameters": {
                "type": "object",
                "properties": deepcopy(self.parameters),
                "required": list(self.required),
                "additionalProperties": False,
            },
            "extra": self.extra,
            "external": self.external,
            **status,
            "setup": classify([] if reason else status["missing"]),
            "readiness": ({"state": "unsupported", "message": reason} if reason
                          else self.readiness(status["available"])),
        }

    def readiness(self, available):
        from .readiness import status

        return status(self, available)

    def availability(self):
        from .managed_runtimes import unsupported_runtime

        missing = []
        if self.extra:
            from .prepare import EXTRA_PARTS, package_ready

            for component in EXTRA_PARTS[self.extra]:
                if not package_ready(component):
                    missing.append(f"install package: {component}")
        missing.extend(f"model: {name}" for name in self.models if not artifact_ready(name))
        if self.name == "audio.separate":
            from .audio_separation import repository_ready, runtime_ready

            if not runtime_ready():
                missing.append("prepare demucs runtime")
            if not repository_ready():
                missing.append("prepare demucs repository")
        if self.name == "audio.transcribe":
            from .offline_asr import model_directory, validate_model_directory

            try:
                validate_model_directory(model_directory())
            except ValueError:
                missing.append("prepare sensevoice directory")
        if self.name == "video.depth":
            from .video_depth import source_ready

            if not source_ready():
                missing.append("prepare video depth directory")
        if self.name.startswith("video.") or self.name.startswith("audio."):
            from .media_tools import executable

            for binary in ("ffmpeg", "ffprobe"):
                try:
                    executable(binary)
                except FileNotFoundError:
                    missing.append(binary)
        reason = unsupported_runtime(missing)
        if reason:
            return {"available": False, "missing": [reason], "unsupported_reason": reason}
        return {"available": not missing, "missing": missing}


def prop(kind, title, default=None, **kwargs):
    item = {"type": kind, "title": title, **kwargs}
    if default is not None:
        item["default"] = default
    return item


def number(title, default=None, **kwargs):
    return prop("number", title, default, **kwargs)


def integer(title, default=None, **kwargs):
    return prop("integer", title, default, **kwargs)


def choice(title, values, default=None):
    return prop("string", title, default, enum=values)


def media(kind, title, multiple=False):
    item = {"type": "string", "minLength": 1, "title": title, "x-media-type": kind}
    if multiple:
        return {
            "type": "array",
            "title": title,
            "items": item,
            "minItems": 2,
            "maxItems": 32,
            "x-media-type": kind,
        }
    return item


IMAGE = {"image": media("image", "输入图片")}
VIDEO = {"video": media("video", "输入视频")}
DEVICE = choice("推理设备", ["auto", "cpu", "cuda", "mps"], "auto")
FORMAT = choice("输出格式", ["png", "jpg", "webp"], "png")
REGION = prop(
    "array",
    "区域 [top,bottom,left,right]",
    [0.68, 0.8, 0.04, 0.96],
    items={"type": "number", "minimum": 0, "maximum": 1},
    minItems=4,
    maxItems=4,
)
EDIT = {
    "rotation": choice("顺时针旋转", [0, 90, 180, 270], 0),
    "flip_horizontal": prop("boolean", "水平翻转", False),
    "flip_vertical": prop("boolean", "垂直翻转", False),
    **{
        k: number(v, 0, minimum=-100, maximum=100)
        for k, v in [("brightness", "亮度"), ("contrast", "对比度"), ("saturation", "饱和度")]
    },
    "crop": prop(
        "array",
        "矩形 [x,y,width,height]",
        items={"type": "integer", "minimum": 0},
        minItems=4,
        maxItems=4,
    ),
    "lasso": prop(
        "array",
        "套索 [[x,y],...]",
        minItems=3,
        maxItems=2048,
        items={
            "type": "array",
            "items": {"type": "number", "minimum": 0},
            "minItems": 2,
            "maxItems": 2,
        },
    ),
    **{
        k: integer(v, minimum=1, maximum=32768)
        for k, v in [
            ("longest_edge", "最长边"),
            ("max_width", "宽度上限"),
            ("max_height", "高度上限"),
        ]
    },
    "quality": integer("编码质量", 92, minimum=1, maximum=100),
    "max_bytes": integer("实际字节上限", minimum=1),
    "format": FORMAT,
}
# Rotation is an integer enum, rather than a string enum in generated forms.
EDIT["rotation"]["type"] = "integer"
TOOLS = [
    Tool(
        "image.compress",
        "图片压缩",
        "按比例或最长边等比缩小图片，保留透明度。",
        IMAGE,
        {
            "scale": number("缩放比例", 0.5, exclusiveMinimum=0, maximum=1),
            "longest_edge": integer("最长边", minimum=1, maximum=32768),
            "format": FORMAT,
        },
    ),
    Tool("image.edit", "图片编辑", "旋转、翻转、调色、矩形或透明套索裁剪，支持格式转换、尺寸和实际字节上限。", IMAGE, EDIT),
    Tool(
        "image.face_blur",
        "图片人脸模糊",
        "检测正脸并按脸部轮廓模糊，结果需人工检查。",
        IMAGE,
        {
            "blur_strength": integer("模糊强度", 45, minimum=1, maximum=100),
            "margin_ratio": number("识别范围外扩", 0.0, minimum=0, maximum=1),
        },
        models=("face_detection_yunet_2023mar.onnx", "face_parsing_bisenet_resnet18.onnx"),
    ),
    Tool(
        "image.inpaint",
        "图片去水印",
        "在画面上框选水印，用本地 LaMa 补掉这块区域，输出 PNG。",
        IMAGE,
        {"region": REGION},
        ("region",),
        extra="image-inpaint",
        models=("big-lama.pt",),
    ),
    Tool(
        "video.trim",
        "视频剪辑",
        "按秒精确剪辑并重新编码为标准 H.264 视频。",
        VIDEO,
        {
            "start": number("开始秒数", 0, minimum=0),
            "end": number("结束秒数", exclusiveMinimum=0),
            "strip_audio": prop("boolean", "移除音轨", False),
            "quality": choice("输出质量", ["fast", "balanced", "high"], "balanced"),
        },
        ("end",),
    ),
    Tool(
        "video.merge",
        "视频合并",
        "按输入顺序拼接视频，统一画布并为无音轨片段补静音。",
        {"videos": media("video", "按顺序选择视频", True)},
        {},
    ),
    Tool("video.mute", "视频静音", "移除音轨，直接复制原视频流。", VIDEO, {}),
    Tool(
        "video.extract_frame",
        "视频抽帧",
        "按首帧、尾帧、时间或从 1 开始的实际帧号抽取 PNG。",
        VIDEO,
        {
            "position": choice("抽取位置", ["first", "last", "time", "frame"], "first"),
            "timestamp": number("时间（秒）", 0, minimum=0),
            "frame_number": integer("帧号", 1, minimum=1),
        },
    ),
    Tool(
        "video.shot_split",
        "镜头切分",
        "检测镜头边界，输出片段、关键帧及场景报告。",
        VIDEO,
        {
            "threshold": number("切分阈值", 50, exclusiveMinimum=0),
            "min_scene_len": number("最短镜头（秒）", 1.6, exclusiveMinimum=0),
            "accurate": prop("boolean", "精确切分（重编码）", True),
        },
    ),
    Tool(
        "video.storyboard",
        "视频故事板",
        "从视频检测镜头并生成关键帧故事板，不使用云端分析。",
        VIDEO,
        {
            "columns": integer("每行列数", 4, minimum=1, maximum=12),
            "threshold": number("切分阈值", 50, exclusiveMinimum=0),
        },
    ),
    Tool(
        "video.upscale",
        "视频超分辨率",
        "Real-ESRGAN 逐帧增强；输入限 120 秒、207 万像素和 60fps。",
        VIDEO,
        {
            "target_resolution": choice("目标分辨率", ["720p", "1080p"], "1080p"),
            "enhance_style": choice("增强风格", ["natural", "hd"], "natural"),
            "device": DEVICE,
        },
        extra="local-upscale",
        models=("realesr-general-x4v3.pth",),
    ),
    Tool(
        "video.depth",
        "视频深度提取",
        "Small 相对深度视频，支持黑白、彩色及仅保留人物；输入限 30 秒、900 帧、4K 和 30fps。",
        VIDEO,
        {
            "input_size": prop("integer", "推理尺寸", 518, enum=[392, 518]),
            "device": choice("推理设备", ["cuda", "cpu"], "cuda"),
            "color_mode": choice("深度配色", ["grayscale", "color"], "grayscale"),
            "enhance_contrast": prop("boolean", "增强对比度", False),
            "person_only": prop("boolean", "仅保留人物（需另备分割权重）", False),
        },
        extra="video-depth",
    ),
    Tool(
        "video.face_blur",
        "视频人脸模糊",
        "使用本地 YuNet 检测与跟踪人脸后模糊，可能漏检。",
        VIDEO,
        {
            "blur_strength": integer("模糊强度", 55, minimum=1, maximum=100),
            "margin_ratio": number("人脸范围外扩", 0.02, minimum=0, maximum=1),
            "score_threshold": number("检测阈值", 0.6, exclusiveMinimum=0, maximum=1),
        },
        models=("face_detection_yunet_2023mar.onnx",),
    ),
    Tool(
        "video.remove_subtitles",
        "去字幕",
        "使用 STTN 修复手动框选的硬字幕区域。",
        VIDEO,
        {
            "region": REGION,
            "device": DEVICE,
            "chunk_size": integer("批次帧数", 20, minimum=6, maximum=50),
        },
        extra="subtitle-removal",
        models=("infer_model.pth",),
    ),
    Tool(
        "video.erase",
        "视频小标志擦除",
        "使用 STTN 修复手动框选的文字或小 Logo。",
        VIDEO,
        {
            "region": REGION,
            "device": DEVICE,
            "chunk_size": integer("批次帧数", 20, minimum=6, maximum=50),
        },
        ("region",),
        extra="subtitle-removal",
        models=("infer_model.pth",),
    ),
    Tool(
        "audio.transcribe",
        "离线字幕识别",
        "SenseVoice 本地识别中文、粤语、英文、日文和韩文，输出 TXT、SRT 和逐词时间戳 JSON。",
        {"media": media("audio,video", "音频或视频")},
        {
            "language": prop("string", "语言代码 / auto", "zh", pattern=r"^(auto|zh|en|yue|ja|ko)$"),
            "hotwords": prop(
                "array", "热词列表", [], items={"type": "string", "maxLength": 100}, maxItems=100
            ),
        },
        extra="offline-asr",
    ),
    Tool(
        "audio.separate",
        "人声伴奏分离",
        "把人声和伴奏分开。模型放在模型目录的 demucs 下，可以在页面下载。",
        {"media": media("audio,video", "音频或视频")},
        {
            "device": DEVICE,
            "model": prop("string", "本地模型名", "htdemucs_ft", pattern=r"^[A-Za-z0-9_-]+$"),
        },
        external=True,
    ),
]
REGISTRY = {tool.name: tool for tool in TOOLS}


def get_tool(name: str) -> Tool:
    try:
        return REGISTRY[name]
    except KeyError:
        raise ValueError(f"未知工具：{name}") from None


def list_tools(domain=None):
    return [tool.schema() for tool in TOOLS if not domain or tool.name.startswith(domain + ".")]


def validate_call(name: str, inputs: dict, parameters: dict) -> dict:
    tool = get_tool(name)
    schema = tool.schema()
    for label, value, specification in [
        ("inputs", inputs, schema["inputs"]),
        ("parameters", parameters, schema["parameters"]),
    ]:
        errors = sorted(
            Draft202012Validator(specification).iter_errors(value), key=lambda e: str(e.path)
        )
        if errors:
            raise ValueError(f"{label}: {errors[0].message}")

    def finite(value):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("参数须为有限数值")
        if isinstance(value, dict):
            for item in value.values():
                finite(item)
        if isinstance(value, list):
            for item in value:
                finite(item)

    finite(parameters)
    result = {
        key: deepcopy(value["default"])
        for key, value in tool.parameters.items()
        if "default" in value
    }
    result.update(deepcopy(parameters))
    if "region" in result:
        top, bottom, left, right = result["region"]
        if not (top < bottom and left < right):
            raise ValueError("区域须满足 top < bottom、left < right")
    if "crop" in result and "lasso" in result:
        raise ValueError("矩形和套索裁剪互斥")
    if name == "video.trim" and (result["end"] - result["start"] < 0.1):
        raise ValueError("剪辑结束须晚于开始，片段至少 0.1 秒")
    return result


def execute(name: str, inputs: dict, parameters: dict, output: Path) -> Any:
    from .progress import report, frames

    tool = get_tool(name)
    options = validate_call(name, inputs, parameters)
    availability = tool.availability()
    if not availability["available"]:
        raise RuntimeError("工具未准备好：" + "; ".join(availability["missing"]))
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    src = {
        key: [Path(p).resolve() for p in value]
        if isinstance(value, list)
        else Path(value).resolve()
        for key, value in inputs.items()
    }
    for value in src.values():
        for path in value if isinstance(value, list) else [value]:
            if not path.is_file():
                raise ValueError(f"输入文件不存在：{path.name}")
    report("processing", f"正在执行{tool.title}")
    if name.startswith("image."):
        image = src["image"]
        suffix = options.pop("format", "png")
        target = output / f"result.{suffix}"
        if name == "image.compress":
            from .image_compress import compress_image

            return compress_image(image, target, **options)
        if name == "image.edit":
            from .image_edit import edit_image

            return edit_image(image, target, **options)
        if name == "image.face_blur":
            from .face_blur import blur_faces

            return blur_faces(image, target, **options)
        from .image_watermark import remove_image_watermark

        return remove_image_watermark(image, target, region=tuple(options["region"]))
    target = output / "result.mp4"
    video = src.get("video")
    if name == "video.trim":
        from .video_trim import trim_video

        return trim_video(video, target, **options)
    if name == "video.merge":
        from .video_merge import merge_videos

        return merge_videos(src["videos"], target)
    if name == "video.mute":
        from .mute_video import mute_video

        return mute_video(video, target)
    if name == "video.extract_frame":
        from .video_extract_frame import extract_frame

        return extract_frame(video, output / "frame.png", **options)
    if name in {"video.shot_split", "video.storyboard"}:
        from .shot_split import split_shots
        from .media_tools import write_scene_reports

        columns = options.pop("columns", 4)
        scenes = split_shots(
            video,
            output / "shots",
            encoder="libx264",
            no_split=name == "video.storyboard",
            **options,
        )
        if name == "video.storyboard":
            from .storyboard import create_storyboard

            create_storyboard(scenes.scenes, output / "storyboard.jpg", columns=columns)
        # Public reports use relative artifact names, not server filesystem paths.
        for scene in scenes.scenes:
            for field in ("video", "keyframe"):
                if scene.get(field):
                    scene[field] = str(Path(scene[field]).relative_to(output))
        write_scene_reports(output / "shots", scenes.scenes)
        return {"scenes": scenes.scenes, "scene_count": len(scenes.scenes)}
    if name == "video.upscale":
        from .local_upscale import upscale_video

        report("loading_model", "加载超分辨率模型")
        return upscale_video(video, target, on_progress=frames, **options)
    if name == "video.face_blur":
        from .video_face_blur import blur_video_faces

        return blur_video_faces(video, target, **options)
    if name == "video.depth":
        from .video_depth import extract_video_depth

        def depth_progress(status):
            report("processing", status.get("stage", "提取视频深度"),
                   status.get("progress", 0) * 100, 100, "%")

        return extract_video_depth(video, target, on_progress=depth_progress, **options)
    if name in {"video.remove_subtitles", "video.erase"}:
        from .subtitle_removal import remove_hard_subtitles

        report("loading_model", "加载字幕修复模型")
        return remove_hard_subtitles(video, target, on_progress=frames, **options)
    if name == "audio.separate":
        from .audio_separation import repository_directory, separate_audio

        return separate_audio(
            src["media"],
            output / "stems",
            repository=repository_directory(),
            **options,
        )
    if name == "audio.transcribe":
        from argparse import Namespace
        from .cli import transcribe

        transcribe(
            Namespace(input=src["media"], output=output / "transcript", model_dir=None, **options)
        )
        return {"output": "transcript"}
    raise ValueError(f"工具未实现：{name}")
