# 硬件与常见问题

## 没有独显可以用吗？

可以。初次使用建议先试图片编辑。视频和音频处理需要 FFmpeg 与 FFprobe。下表列出当前实现可用的推理路径，实际设备支持取决于驱动、运行时和具体算子。文件大小来自[模型清单](../src/open_mediakit/model_catalog.json)，仅计算固定权重，不含运行环境。

| 用途 | 设备路径 | 需另行准备 |
| --- | --- | --- |
| 图片编辑、剪辑、抽帧、故事板 | CPU | 无模型 |
| 视频超分辨率 | CPU、CUDA、MPS | Real-ESRGAN 约 4.7 MiB |
| 去字幕、小标志擦除 | CPU、CUDA、MPS | STTN 约 63.2 MiB |
| 图片修复 | CPU | LaMa 约 196.3 MiB |
| 人脸模糊 | CPU | YuNet 约 227 KiB，图片另需 BiSeNet 约 50.7 MiB |
| 视频相对深度 | 默认 CUDA，CPU 适合短片调试 | [Small 权重和推理代码](video-depth.md)，人物模式另需分割权重 |
| 离线转写 | 默认 CPU | SenseVoiceSmall、FSMN-VAD |
| 人声分离 | CPU、CUDA、MPS | Demucs 和 htdemucs_ft 模型仓库 |

MPS 指 Apple 的 Metal 后端。暂无统一的最低显存实测值。显存不足时，先停止并发推理，用较小分辨率的短片验证。支持 CPU 的工具可以尝试切换设备。提交性能反馈时请附设备、驱动、输入分辨率、帧数和耗时。

## 素材会上传吗？能断网使用吗？

CLI 和 Python 使用本地文件。WebUI、HTTP 和 MCP 将文件交给所连接的服务器处理。安装依赖和准备模型可能需要联网，准备完成后可离线处理。共享实例中的用户可以访问同一批任务和文件，请只向可信成员开放。

## 下载失败或需要离线导入怎么办？

在「模型与环境」检查磁盘空间、下载源和错误信息，来源支持时可断点续传。离线机器可按[模型指南](models.md)用 `python scripts/import_models.py /path/to/prepared-models` 导入五种固定指纹文件。深度、转写和人声分离需要各自的目录结构。运行 `mediakit models check` 只核对固定指纹文件，未使用的权重缺失也会返回非零状态。

## 如何迁移、升级或卸载？

先等处理和下载完成，停止 API 和所有 worker，备份数据目录、模型、配置和令牌。复制完整数据目录以保留数据库及配套文件。用 `--data-dir` 和 `OPEN_MEDIAKIT_MODEL_DIR` 指向新位置，确保 API 与 worker 共用路径并检查权限。用一份测试素材验证后再清理旧副本。

源码安装可切换到目标版本，按原有 extras 重新执行 `uv sync --locked`。Ubuntu 向导安装请按[安装说明](installation.md)在同一前缀重新运行。卸载时先停用对应的服务和自启动配置，只移除本实例独占的环境。保留共享 Python、模型和用户数据。

## 能否商用？

项目 MIT 许可覆盖自有代码。选模型前请逐项查阅[第三方声明与上游链接](../licenses/THIRD_PARTY_NOTICES.md)，尤其关注 Demucs 预训练权重、BiSeNet 训练数据和未明确单独授权的权重。

## 如何反馈故障？

先运行 `mediakit doctor`，删除令牌、地址、绝对路径和素材名称后再[提交问题](https://github.com/kinaschen/open-mediakit/issues/new/choose)。安全问题请走[私下报告流程](../.github/SECURITY.md)。
