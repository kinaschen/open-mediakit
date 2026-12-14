# 视频深度提取

`video.depth` 使用 [Video Depth Anything Small](https://github.com/DepthAnything/Video-Depth-Anything) 在本地生成相对深度视频。支持黑白、Inferno 彩色、增强对比度及仅保留人物，通过统一 CLI、HTTP API、WebUI 和 MCP 调用。

## 准备

仅安装可选依赖不会下载模型：

```bash
uv sync --extra server --extra mcp --extra video-depth
```

已有 GPU 环境应先确认 torch / torchvision 版本与 CUDA 匹配，再补齐缺失依赖，避免重建现有环境。页面准备使用公共 Python 并保留已有 Torch 版本；不匹配时报告失败，需选择兼容的 torchvision。默认模型目录为 `models/video-depth-small/`，随 `OPEN_MEDIAKIT_MODEL_DIR` 设置变化。公共推理环境通过 `OPEN_MEDIAKIT_PYTHON` 配置。

联网准备需要用户显式执行以下命令：

```bash
uv run --no-sync mediakit-setup-video-depth --download
# 人物模式需另外准备约 42 MiB 的分割权重：
uv run --no-sync mediakit-setup-video-depth --download --with-person
```

WebUI 的「模型与环境」可显式准备基础深度模型；人物分割权重通过上面的命令补齐。离线机器可使用已下载的固定版本文件，全程不传 `--download`：

```bash
uv run --no-sync mediakit-setup-video-depth \
  --source-archive source.tar.gz --weights-file video_depth_anything_vits.pth \
  --person-weights-file deeplabv3_mobilenet_v3_large-fc3c493d.pth
```

准备过程校验源码归档和权重的 SHA-256，并原子安装目录；重复执行会检查现有文件。未知或损坏目录需先由用户移走，程序不覆盖。保留上游 LICENSE、README 和源码校验清单。推理前再次校验源码及权重，不自动联网、不回退云端。

固定源码版本为 `4f5ae23172ba60fd7bc11ef671cca678842c7072`；权重版本为 `256875362cff76724b920335dfb4b29dd611f66e`。源码、Small 权重和人物权重的 SHA-256 均记录在 `video_depth.py` 与模型目录清单中。Small 源码与[权重模型卡](https://huggingface.co/depth-anything/Video-Depth-Anything-Small)标注 Apache-2.0；人物分割使用 [TorchVision DeepLabV3 MobileNetV3](https://docs.pytorch.org/vision/stable/models/generated/torchvision.models.segmentation.deeplabv3_mobilenet_v3_large.html)，代码采用 BSD-3-Clause，预训练权重及训练数据遵循其各自条款。

## 调用

```bash
uv run --no-sync mediakit schema video.depth
uv run --no-sync mediakit video depth --video input.mp4 --input-size 392 --color-mode color --enhance-contrast
uv run --no-sync mediakit video depth --video input.mp4 --person-only
```

统一 CLI 默认写入新的 `output/<ID>/result.mp4`；可用 `--output-dir` 指定新目录或空目录。独立命令与 Python 支持直接指定输出文件：

```bash
uv run --no-sync mediakit-video-depth input.mp4 depth.mp4 --input-size 392
```

```python
from open_mediakit.video_depth import extract_video_depth

result = extract_video_depth("input.mp4", "depth.mp4", input_size=392,
                             color_mode="color", enhance_contrast=True)
```

API / MCP 使用工具名 `video.depth`，输入为 `{"video": "上传文件ID"}`。参数：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `input_size` | `518` | 仅支持 392 / 518；CUDA 518 显存不足时以 392 重试一次 |
| `device` | `cuda` | 支持 `cuda` / `cpu`，不静默回退；CPU 适合手动小样本调试 |
| `color_mode` | `grayscale` | `grayscale` 黑白或 `color` 彩色 |
| `enhance_contrast` | `false` | 全片抽样第 1、99 百分位增强显示对比度 |
| `person_only` | `false` | 使用独立人物权重，保留所有人物，背景置黑；未检出人物的帧为黑帧 |

## 处理边界与验证

输入最多 30 秒、900 帧、30fps、3840×2160 像素，超限失败，不静默截断。输出最长边最多 768px，保持显示方向和宽高比，取偶数尺寸；不放大小尺寸素材。VFR 按源平均帧率转恒定帧率。输出为无声 H.264 MP4、`yuv420p`、`color_range=tv`。

全片使用统一深度范围，保留上游 32 帧时序窗口、关键帧和对齐逻辑。相对深度没有米制距离，不输出骨骼或替换人物；人物分割在遮挡、快速动作和细小肢体处可能漏分。离线推理保留全片帧和深度，仍可能占用数 GB 内存，处理上限为 30 分钟。

模型在独立子进程加载，结束后释放；服务模式中留在任务进程组内，沿用本项目的取消、超时与父进程失联清理。直接 Python / 独立 CLI 失败或取消会删除半成品。任务由 Open MediaKit 调度器管理；Redis 多 worker 会并发，没有单 GPU 互斥限制，单卡部署应控制 worker 数量。

回归测试使用合成权重和模拟深度结果，验证真实视频编解码、配色、音轨、参数、离线准备校验与取消清理。没有下载真实权重，真实 Small CUDA 推理、效果、旋转素材与长片资源峰值需在目标机器验收。
