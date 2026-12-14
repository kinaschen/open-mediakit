# Real-ESRGAN 本地超清

网络结构改编自 [xinntao/Real-ESRGAN SRVGGNetCompact](https://github.com/xinntao/Real-ESRGAN/blob/master/realesrgan/archs/srvgg_arch.py)，Copyright (c) 2021, Xintao Wang，按本目录 BSD-3-Clause `LICENSE` 分发。

预训练权重使用官方 [realesr-general-x4v3.pth](https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth)，单独准备，不随源码包分发；不在推理期间下载。SHA-256：`8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292`。

移除了 BasicSR 注册和在线下载依赖，只保留对应权重的 32 层、64 通道、4 倍网络；用重叠分块限制显存，并把完整输出放在 CPU 内存，最后等比缩放至目标尺寸。自然模式将模型结果与原帧缩放结果按 65:35 混合。逐帧增强不保证时序一致性，也不代表恢复真实丢失细节。
