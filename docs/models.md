# 模型与算法方案

Open MediaKit 将普通媒体处理与模型推理分开。基础命令不安装 PyTorch；模型、外部运行时和许可证分别管理。

## 方案清单

| 方案 | 用途 | 运行方式 | 准备内容 |
| --- | --- | --- | --- |
| [Video Depth Anything Small](video-depth.md) | 视频相对深度 | CUDA、CPU | 固定版本推理代码和 Small 权重，人物模式另需分割权重；`video-depth` extra |
| [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) general x4v3 | 视频增强 | PyTorch，CPU / CUDA / MPS，分块推理 | `realesr-general-x4v3.pth`；`local-upscale` extra |
| [STTN Lite](https://github.com/YaoFANGUK/video-subtitle-remover)，派生自 [STTN](https://github.com/researchmm/STTN) | 框选字幕和小 Logo 擦除 | PyTorch，CPU / CUDA / MPS，按批次处理视频帧 | `infer_model.pth`；`subtitle-removal` extra |
| [BiSeNet ResNet18](https://github.com/yakhyo/face-parsing) + [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | 图片脸部轮廓模糊，尽量保留头发 | OpenCV DNN，CPU | `face_parsing_bisenet_resnet18.onnx`、`face_detection_yunet_2023mar.onnx` |
| [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | 视频人脸检测与跟踪模糊 | OpenCV DNN，CPU | `face_detection_yunet_2023mar.onnx` |
| [LaMa](https://github.com/advimman/lama) / [TorchScript 发行](https://github.com/enesmsahin/simple-lama-inpainting) | 框选图片去水印 | PyTorch，优先使用 CUDA，不可用时使用 CPU，限制修复上下文大小 | `big-lama.pt`；`image-inpaint` extra |
| [SenseVoiceSmall](https://github.com/QwenAudio/SenseVoice) | 本地语音转写、逐词时间戳、字幕分段 | FunASR，默认 CPU；长音频用 FSMN-VAD 分段 | [SenseVoiceSmall](https://www.modelscope.cn/models/iic/SenseVoiceSmall) 与 [FSMN-VAD](https://www.modelscope.cn/models/iic/speech_fsmn_vad_zh-cn-16k-common-pytorch)；`offline-asr` extra |
| [Demucs](https://github.com/adefossez/demucs) htdemucs_ft | 人声与伴奏分离 | Demucs 4.1 CLI，复用公共 Python / PyTorch | `htdemucs_ft.yaml` 与四个 `.th` 权重；页面或 `--download-model` 可下载 |
| FFmpeg / OpenCV / PySceneDetect | 裁切、拼接、缩放、静音、抽帧、镜头检测、故事板 | CPU；部分编码器可选硬件加速 | 无需神经网络权重 |

## 本地文件与校验

默认模型目录为运行命令时的 `./models`。WebUI 可在「模型与环境 → 运行环境 → 环境设置」更改绝对路径；命令行仍兼容 `OPEN_MEDIAKIT_MODEL_DIR`，安装包目录无需可写。

```bash
export OPEN_MEDIAKIT_MODEL_DIR=/absolute/path/to/models
uv run mediakit models list
uv run mediakit models check
python scripts/import_models.py /path/to/prepared-models
```

`models list` 输出机器可读的完整方案清单。`models check` 对清单中带固定指纹的五个单文件模型核对 SHA-256；缺失或不一致时返回非零退出码。SenseVoice 的目录校验、Demucs 模型仓库由各自工具检查，不属于这个五文件校验结果。

完整文件名、字节数和 SHA-256 见 [`model_catalog.json`](../src/open_mediakit/model_catalog.json)。`import_models.py` 只导入已在本地且指纹匹配的单文件模型，不下载、不覆盖已有的不同文件。只导入某一方案可加 `--model sttn-lite`。

SenseVoice 单独准备：

```bash
uv run mediakit-setup-sensevoice --import-dir /path/to/SenseVoiceSmall --vad-import-dir /path/to/fsmn-vad
# 显式下载选项；执行这个命令会访问 ModelScope。
uv run mediakit-setup-sensevoice --download
```

SenseVoice 与 FSMN-VAD 目录均需保留上游 `configuration.json`，用于把权重、分词模型和归一化文件映射到本地路径；只有 `config.yaml` 和权重还不完整。早期准备的目录若缺少该文件，重新执行显式准备命令或重新导入完整目录即可补齐；已有下载缓存会复用。

语音特征提取使用 `kaldi-native-fbank`，随 `offline-asr` extra 或页面的 FunASR 准备步骤安装。自检同时验证模型加载与音频特征提取；旧环境缺少此依赖时会提示重新准备。

### LaMa 与 PyTorch 兼容性

LaMa 模型依赖 `torch.jit.load`。工作台通过 PyTorch 专用源首次安装时要求 `torch>=2.2,<2.11`。已有 PyTorch 会被保留。直接使用 `uv sync --extra image-inpaint` 走项目锁文件，可能安装缺少该接口的版本。可在服务使用的 Python 环境中运行以下命令排查。

```bash
python -c "import torch; print(torch.__version__, hasattr(torch.jit, 'load'), torch.cuda.is_available())"
```

输出依次为版本、TorchScript 加载接口是否可用、CUDA 是否可用。第二项为 False 时可选用已验证的 PyTorch 2.10.0 环境，再运行自检。第三项为 False 时使用 CPU。Python 3.14 下该接口可能产生兼容性警告。

`IMAGE_INPAINT_MODEL_PATH` 可覆盖 LaMa 权重路径；就绪检查、模型校验、下载和推理使用同一路径。

如需下载 LaMa 权重，运行 `uv run mediakit-image-inpaint --download-model`。WebUI 的准备面板支持在公共环境安装推理依赖，并显式下载 LaMa、Real-ESRGAN、YuNet、BiSeNet、SenseVoice 与 Demucs。STTN 支持固定上游提交中的 `infer_model.pth` 下载，也可在准备面板上传；所有五种固定单文件模型也可在模型卡片中上传导入，大小和 SHA-256 必须匹配清单，失败不会覆盖已有文件。SenseVoice 的模型目录、Demucs 的模型目录和公共 Python 均可通过页面配置。

FFmpeg / FFprobe 可在页面安装便携版。Demucs 依赖安装到公共 Python 环境。具体目录和运行方式见[页面准备与配置](deployment.md#页面准备与配置)。仅打开面板不会安装；媒体处理不调用准备下载器。

Demucs 的 `htdemucs_ft` 包含四个权重，准备面板按文件显示序号、名称和字节进度；切换文件后当前文件进度会重新计数，不表示重复下载整个模型。已校验完成的权重会复用。网络重试、国内/国际软件源与可信代理设置见[安装向导](installation.md#国内与国际网络)。仅更改下载源或重试设置不需要重做已通过的模型自检；实际模型、运行依赖或环境变化后再检查。

## 许可边界

项目自身代码是 MIT。Real-ESRGAN 网络是 BSD-3-Clause；STTN 推理网络保留 Apache-2.0 与 MIT 来源；LaMa 是 Apache-2.0；BiSeNet、YuNet、SenseVoice 和 Demucs 的上游代码许可见各自项目。SenseVoiceSmall 官方模型卡声明权重为 Apache-2.0。完整保留的许可文本见 [`licenses/`](../licenses/) 和 [第三方说明](../licenses/THIRD_PARTY_NOTICES.md)。

代码许可、权重发布说明和训练数据条款是不同信息，不会把模型统一标成 MIT。BiSeNet 上游说明其权重基于仅供非商业研究的 CelebAMask-HQ 训练；Demucs 维护者说明预训练权重不受 MIT 代码许可覆盖，仅供科学用途。权重不会随仓库发布，但安装器可按用户操作从上游准备模型。使用这些功能前请先阅读[第三方声明](../licenses/THIRD_PARTY_NOTICES.md)和上游条款。

FFmpeg 的实际许可取决于用户安装的构建。本仓库和发布包排除权重、外部可执行文件、用户素材与运行缓存。

## 效果与资源

Real-ESRGAN 逐帧增强可能产生闪烁，不能恢复真实丢失细节；自然模式会混合原始缩放帧。STTN 的固定比例修复条带适合字幕和小标志，不保证复杂运动背景上的修复质量。LaMa 的语义修复也可能产生伪影。人脸检测及分割可能漏检，隐私处理结果需人工复核。

CPU 支持表示可执行，不代表实时；GPU 的可用性取决于驱动与框架构建。所有工具使用公共 Python，准备时保留现有 PyTorch 版本，依赖冲突会显式报错。

## Video Depth Anything Small

`video.depth` 的固定版本源码、Small 深度权重与可选人物分割权重在处理前离线校验。依赖使用 `video-depth` extra，模型保存在模型根目录的 `video-depth-small/`。准备命令、离线导入、固定版本及许可见[深度提取说明](video-depth.md)；原始 SHA-256 也记录在 `src/open_mediakit/model_catalog.json`。仅显式执行准备命令或页面准备才联网，任务不下载。
