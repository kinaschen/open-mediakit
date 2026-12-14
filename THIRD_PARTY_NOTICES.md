# Third-party notices

The original Open MediaKit code is licensed under the MIT License in [`LICENSE`](LICENSE). This license does not relicense third-party source, pretrained weights, training datasets, external executables, or their outputs. Open MediaKit does not bundle model weights in the source tree or Python distributions; setup downloads or imports them separately. Review the upstream terms before use or redistribution.

## Adapted code and model assets

| Component | Upstream and use | Code / asset terms |
| --- | --- | --- |
| Video Depth Anything Small | [Source](https://github.com/DepthAnything/Video-Depth-Anything), pinned at `4f5ae23172ba60fd7bc11ef671cca678842c7072`; [Small checkpoint](https://huggingface.co/depth-anything/Video-Depth-Anything-Small) | Upstream source and Small weights: Apache-2.0. Only the Open MediaKit adapter is included; setup fetches the pinned source and model separately and verifies hashes. See [video depth docs](docs/video-depth.md). |
| STTN Lite | Inference network adapted from [video-subtitle-remover](https://github.com/YaoFANGUK/video-subtitle-remover), derived from [STTN](https://github.com/researchmm/STTN) | Source notices are retained in [`licenses/STTN-Apache-2.0.txt`](licenses/STTN-Apache-2.0.txt) and [`licenses/STTN-MIT.txt`](licenses/STTN-MIT.txt). Weights are external; their separate license grant is not confirmed here. |
| Real-ESRGAN | SRVGGNetCompact adapted from [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN); original tiling and blending logic retained | BSD-3-Clause source notice and attribution are retained in [`realesrgan_lite`](src/open_mediakit/realesrgan_lite/NOTICE.md). The released checkpoint is external; do not infer its separate terms solely from the source license. |
| BiSeNet face parsing | [yakhyo/face-parsing](https://github.com/yakhyo/face-parsing) | Upstream code is MIT; text is retained in [`licenses/face_parsing_LICENSE.txt`](licenses/face_parsing_LICENSE.txt). Upstream says the released weights were trained on CelebAMask-HQ, which is for non-commercial research only. The code license does not remove that weight/dataset restriction; check the upstream notice before use or redistribution. |
| YuNet | [OpenCV Zoo model directory](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), detector weights used for image and video blur | The model directory, including the 2023mar artifact, is MIT; text is retained in [`licenses/YuNet-MIT.txt`](licenses/YuNet-MIT.txt). |
| LaMa | [Original project](https://github.com/advimman/lama); TorchScript checkpoint distributed by [simple-lama-inpainting](https://github.com/enesmsahin/simple-lama-inpainting) | Apache-2.0. Text retained in [`licenses/lama_LICENSE.txt`](licenses/lama_LICENSE.txt). External source package is not bundled. |
| SenseVoiceSmall | [Source](https://github.com/QwenAudio/SenseVoice); [official ModelScope card](https://modelscope.cn/models/iic/SenseVoiceSmall) | Source: MIT. The official model card declares Apache-2.0 for SenseVoiceSmall weights. FunASR and other runtime dependencies are installed separately under their own licenses. |
| Demucs htdemucs_ft | [Demucs runtime](https://github.com/adefossez/demucs) and [original model project](https://github.com/facebookresearch/demucs) | Runtime source: MIT. The upstream maintainer states the pretrained weights are not covered by MIT and are provided only for scientific purposes ([upstream issue #327](https://github.com/facebookresearch/demucs/issues/327)). Weights are external and are not included here; this feature must not be represented as having MIT-licensed weights. |
| Optional person segmentation for video depth | TorchVision DeepLabV3 MobileNetV3 | TorchVision source code is BSD-3-Clause; the downloaded pretrained weights and their training data remain subject to their respective upstream terms. |

## Other runtime and preparation projects

- [FFmpeg](https://ffmpeg.org/legal.html) is an external executable. Its LGPL/GPL obligations depend on the build selected by the operator; portable builds are obtained only through explicit setup.
- [OpenCV](https://github.com/opencv/opencv) is distributed under Apache-2.0. [PySceneDetect](https://github.com/Breakthrough/PySceneDetect) is BSD-3-Clause. NumPy, Pillow, PyTorch, TorchVision, FastAPI, Uvicorn, Redis, MCP, FunASR, ModelScope and other Python dependencies retain the licenses declared by their respective projects and package distributions.
- Setup may acquire [uv](https://github.com/astral-sh/uv) (MIT OR Apache-2.0), [micromamba](https://github.com/mamba-org/micromamba) (BSD-3-Clause), or [static-ffmpeg](https://github.com/zackees/static_ffmpeg) (MIT). These tools and their downloaded environments are external and are not included in project archives.

## Academic references

The following papers describe model families used by this project. Citation is attribution and does not change the associated code, model, or dataset terms.

- Video Depth Anything: [paper](https://arxiv.org/abs/2501.12375).
- STTN: [paper](https://arxiv.org/abs/2007.10247).
- Real-ESRGAN: [paper](https://arxiv.org/abs/2107.10833).
- LaMa: [paper](https://arxiv.org/abs/2109.07161).
- YuNet: [paper](https://doi.org/10.1007/s11633-023-1423-y).
- Demucs: [paper](https://arxiv.org/abs/1911.13254).
- BiSeNet: [paper](https://arxiv.org/abs/1808.00897); face-parsing implementation and dataset notes are in [yakhyo/face-parsing](https://github.com/yakhyo/face-parsing).
- SenseVoice: [FunAudioLLM paper](https://arxiv.org/abs/2407.04051).

The model catalog records upstream locations, fixed revisions where applicable, file sizes, and hashes. A matching checksum establishes file identity, not license clearance. Check the individual upstream project and model card for updates before publishing weights or offering a service that relies on them.
