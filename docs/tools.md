# 工具说明

统一工具名、领域 CLI、Schema、WebUI 和任务语义见 [接口指南](interfaces.md)。远程调用见 [HTTP API](http-api.md)，Agent 接入见 [MCP 与 Skill](agents.md)。本页补充底层 Python 函数及各处理后端的细节。

所有工具均可通过 `mediakit --help` 发现；例如 `mediakit image-inpaint --help`、`mediakit shot-split --help`。独立的 `mediakit-image-inpaint` 等入口同样保留，便于脚本直接调用。

## Python 接口

```python
from pathlib import Path
from open_mediakit.image_compress import compress_image
from open_mediakit.video_trim import trim_video
from open_mediakit.video_extract_frame import extract_frame
from open_mediakit.video_merge import merge_videos
from open_mediakit.image_edit import edit_image

compress_image("photo.png", "small.png", longest_edge=1200)
trim_video("input.mp4", "clip.mp4", start=1, end=4)
extract_frame("input.mp4", "last.png", position="last")
merge_videos([Path("a.mp4"), Path("b.mp4")], Path("merged.mp4"))
edit_image("photo.png", "rotated.png", rotation=90, brightness=10)
edit_image("photo.png", "selected.png", lasso=[(0, 0), (200, 0), (0, 200)])
edit_image("photo.png", "small.webp", max_width=1200, max_bytes=512000)
```

`edit_image` 的处理顺序为 EXIF 方向修正、按源图坐标翻转、顺时针旋转、调色、选区裁剪、等比缩小和编码。旋转为 90 度整数倍；亮度／对比度／饱和度均为 -100 到 100，0 表示不变。调色和选区使用 8 位 RGBA；此接口不是高位深或 ICC 色彩管理工作流。

矩形 `crop=(x,y,width,height)` 和套索 `lasso=[(x,y), ...]` 使用旋转后的画面像素坐标，二者互斥。套索结果保留原透明度，选区外透明，建议保存 PNG / WebP；JPEG 导出明确将透明部分铺为白底。尺寸上限只缩小、不放大，不默认套用浏览器的 4096px 限制。

CLI 对应 `mediakit image-edit`。`--crop X Y WIDTH HEIGHT` 提供整数矩形；`--lasso points.json` 读取 `[[x,y], ...]`。`--max-width`、`--max-height`、`--longest-edge` 可组合限制尺寸。`--max-bytes` 为严格上限，JPEG / WebP 在请求质量与最低 35 之间寻找可行编码；PNG 只做无损压缩，无法满足上限时拒绝写文件。输出不会保留原始 EXIF 元数据。

基本输出默认拒绝覆盖已有文件。少数独立命令提供显式 `--overwrite`；不能覆盖输入文件。CLI 的剪辑、抽帧、图片压缩、合并与故事板先写临时文件，成功后发布结果。直接调用底层合并函数时，应由调用方处理失败文件清理。调用方可向支持的 Python 接口传入取消令牌（提供 `cancelled` 和 `raise_if_cancelled()`），无需后台队列。

`shot_split.split_shots` 生成片段、关键帧及 `scenes.json` / `scenes.csv`；`storyboard.create_storyboard` 将已有镜头关键帧组合成故事板，不含 AI 分析。

## 视频增强后端

- `mediakit video-upscale`：PyTorch Real-ESRGAN，支持自然／清晰风格和 720p／1080p，以短边决定目标分辨率。输入限 120 秒、207 万像素、60fps，输出长边最多 4096px。VFR 输入按平均帧率输出。

## 视频深度提取

`video.depth` 使用 Video Depth Anything Small，支持黑白／彩色、增强对比度及仅保留人物；输入限 30 秒、900 帧、4K、30fps，输出无声深度 MP4。模型需要显式准备，完整参数、Python 调用与离线安装见[视频深度提取](video-depth.md)。

## Demucs

模型默认放在模型根目录的 `demucs/`。页面「开始下载」或下面的命令会写入 `htdemucs_ft` 的说明和四个权重；分离任务本身不会下载。

```bash
uv run mediakit-separate-audio --download-model
uv run mediakit-separate-audio input.mp4 -o separated
```

人声分离使用公共 Python 环境里的 Demucs 4.1；默认使用当前解释器，可通过 `OPEN_MEDIAKIT_PYTHON` 统一指定。要换模型目录再用 `OPEN_MEDIAKIT_DEMUCS_REPO` 或 `--repo`。默认只生成 `vocals.wav` 和混合背景音 `clean_bgm.wav`；需要鼓、贝斯和其他伴奏分轨时加 `--include-stems`。输出目录须为空。模型权重的许可限制见[第三方声明](../licenses/THIRD_PARTY_NOTICES.md)。

## 浏览器图片模块

`browser/` 提供无框架 ES 模块：图片尺寸估算、裁剪参数、按实际编码结果控制体积，以及旋转、翻转、亮度／对比度／饱和度、矩形／套索裁剪的 Canvas 处理。输入由调用方提供，不包含上传和账号逻辑。它们可接入任意前端，不依赖 Python 服务。见 [浏览器模块用法](../browser/README.md)。
