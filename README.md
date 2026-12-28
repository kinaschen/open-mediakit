# Open MediaKit

简体中文 · [English](docs/README.en.md)

[![Checks](https://github.com/kinaschen/open-mediakit/actions/workflows/checks.yml/badge.svg)](https://github.com/kinaschen/open-mediakit/actions/workflows/checks.yml)
[![Release](https://img.shields.io/github/v/release/kinaschen/open-mediakit)](https://github.com/kinaschen/open-mediakit/releases/latest)
[![Python 3.11–3.14](https://img.shields.io/badge/python-3.11–3.14-blue)](pyproject.toml)
[![MIT](https://img.shields.io/badge/code-MIT-green)](LICENSE)

在自己的电脑或服务器上处理图片、视频和音频。用 **WebUI** 预览和调整素材，用 **Python、CLI、HTTP API** 批量处理，或让 AI Agent 通过 **MCP 和 Skill** 调用同一套工具。

[快速开始](#快速开始) · [17 个工具](#已有工具) · [接入 Agent](docs/agents.md) · [硬件与常见问题](docs/faq.md) · [版本下载](https://github.com/kinaschen/open-mediakit/releases)

![Open MediaKit 工作台的 17 个图片、视频和音频工具](docs/images/catalog.png)

基础处理可在 CPU 上运行，无需云端 API 或模型权重。连接远程服务器时，素材会上传到该服务器。项目代码采用 [MIT](LICENSE)，模型和运行时另有[许可条款](licenses/THIRD_PARTY_NOTICES.md)。

## 已有工具

| 类别 | 能力 |
| --- | --- |
| 图片 | 等比压缩、旋转、翻转、亮度／对比度／饱和度、矩形与透明套索裁剪、格式转换、尺寸及实际字节上限 |
| 视频 | 精确剪辑、按序合并、移除音轨、按时间或帧号抽帧、镜头切分、故事板 |
| 本地模型 | Real-ESRGAN 超清、[视频深度提取](docs/video-depth.md)、STTN 字幕／小标志擦除、LaMa 图片去水印、图片／视频人脸模糊、SenseVoice 转写 |
| 外部集成 | Demucs 人声分离 |

运行 `mediakit tools` 查看工具状态和缺失依赖，用 `mediakit schema TOOL` 查看参数。

## 快速开始

### 在本机试用 WebUI

安装 [uv](https://docs.astral.sh/uv/) 和 Git 后运行以下命令。已解压源码的用户直接在项目根目录从第三行开始。

```bash
git clone https://github.com/kinaschen/open-mediakit.git
cd open-mediakit
uv sync --locked --extra server
uv run --no-sync mediakit web
```

打开 [本地工作台](http://127.0.0.1:8000/)，点击「试用示例图片」或进入「图片编辑」上传自己的图片，选择 1:1 裁剪并点击「开始处理」。在「处理结果」中下载成品。按 Ctrl+C 停止服务。

### 在服务器上部署

**Ubuntu 22.04+ 的新手部署**：下载源码并解压，在项目目录运行 `sudo bash install.sh`。选择快速安装，按需选仅本机、局域网共享或云服务器。向导会检查现有环境、选择下载源、生成令牌、注册服务并验证一次真实处理；不默认下载模型。详细步骤和国内 / 国际网络设置见 [Ubuntu 安装向导](docs/installation.md)。

### 从命令行处理文件

以下示例使用当前目录的 `input.png`。若已安装其他可选依赖，请保留对应的 `--extra` 并使用 `uv run --no-sync`。

需要 Python 3.11–3.14。锁定的 OpenCV 5.1 预编译包在 Intel Mac 和 Apple Silicon 上均要求 macOS 15 或更高版本。视频与音频处理使用支持 H.264 / AAC 的 FFmpeg 与 FFprobe，可在 WebUI 的「模型与环境」中安装便携版，也可复用系统已有程序。命令行用户可自行安装并加入 PATH。

```bash
uv sync
uv run mediakit doctor
uv run mediakit tools --domain image
uv run mediakit schema image.edit
uv run mediakit image edit --image input.png --format webp --max-width 1200 --max-bytes 512000
```

本地 CLI 同步返回结果，默认输出到新的 `output/<随机ID>/` 目录。使用 `--output-dir` 指定新目录或空目录。也可用 `python -m pip install -e .` 安装。

## 调用入口

| 入口 | 使用方式 | 说明 |
| --- | --- | --- |
| CLI | `mediakit image edit --help` | 按 image / video / audio 能力域调用 |
| 通用 CLI | `mediakit run TOOL --inputs JSON --parameters JSON` | 与 API 使用相同工具名、输入和参数结构 |
| Python | 导入 `open_mediakit` 模块 | 直接使用本地文件路径 |
| HTTP API | `mediakit serve` | 上传文件、提交任务、查询、取消、下载 |
| WebUI | `mediakit web` | 桌面预览与参数分栏，保留素材和选区；提供任务队列及模型与环境管理 |
| MCP | `mediakit mcp` 或 `mediakit serve --mcp` | stdio 桥接 API，或提供 Streamable HTTP |
| Skill | `mediakit skills install --path TARGET` | 将 Skill 安装到指定父目录，拒绝覆盖已有版本 |

启动 API、WebUI 和 HTTP MCP：

```bash
uv sync --extra server --extra mcp
uv run --no-sync mediakit serve --mcp
```

默认地址：WebUI `http://127.0.0.1:8000/`，API 文档 `/docs`，HTTP MCP `/mcp/`。stdio MCP 需要先有可访问的 API 服务，不会自行启动媒体服务。

团队集中使用可安装 `service` extra，通过 `mediakit serve --queue-backend redis` 和 `mediakit worker` 分开运行 API 与媒体处理；支持同机多个 worker、API 独立重启和队列恢复。默认本地模式无需 Redis。配置与启动步骤见 [可选服务模式](docs/deployment.md#可选-redis-服务模式同机独立-worker)。

- [接口与 CLI 指南](docs/interfaces.md)
- [HTTP API 与 Python 客户端](docs/http-api.md)
- [MCP 与 Skill 接入](docs/agents.md)
- [自托管与环境配置](docs/deployment.md)（含 systemd / Nginx 首次部署模板）
- [Ubuntu 安装向导](docs/installation.md)（含国内/国际网络、令牌和失败恢复）
- [工具细节与 Python 媒体接口](docs/tools.md)
- [模型、来源与许可](docs/models.md)
- [第三方软件与模型声明](licenses/THIRD_PARTY_NOTICES.md)
- [变更记录](docs/CHANGELOG.md)

## 本地模型

在「模型与环境」中选择工具，查看所需依赖和权重后点击「准备」。下载可取消或重试。文件齐备后工作台会自动自检。如需手动导入，请在导入后点击「自检」。

自检只使用本地文件，按工具保存结果。从 0.3.1 以前的版本升级时，已准备的工具需重新自检一次，可复用已有权重。常规处理不会自动下载模型或转到云端。

权重默认保存在 `./models`，可用 `OPEN_MEDIAKIT_MODEL_DIR` 更改目录。命令行用户可用以下命令检查本地文件。安装选项、SenseVoice 转写和 LaMa 兼容性见[模型指南](docs/models.md)。

```bash
uv run --no-sync mediakit models list
uv run --no-sync mediakit models check
```

## 处理约定

- 图片编辑及导出均可通过 Python 执行，无需浏览器。`--max-bytes` 检查实际编码大小，不能满足时失败，不将估算值当作保证。
- 抽帧的帧号从 1 开始；剪辑以秒为单位，精度受源帧率限制。重新编码的视频使用 H.264、`yuv420p`、有限范围 `tv`；静音通过流复制保留原视频编码。
- HTTP 和 MCP 处理返回异步任务 ID，`succeeded` 才表示完成。等待超时不等于任务失败，不应自动重复提交。
- 模型修复不保证恢复真实细节，人脸检测可能漏检。自托管服务采用单工作空间、共享令牌，不提供多租户隔离。默认本地队列串行执行；可选 Redis 服务模式支持同机独立 worker 并发。

## 开源致谢

感谢 [FFmpeg](https://ffmpeg.org/)、[PySceneDetect](https://github.com/Breakthrough/PySceneDetect)、[OpenCV](https://github.com/opencv/opencv) 和各模型项目的贡献者。点击 WebUI 侧栏底部的「Open MediaKit」，可查看产品介绍和主要组件的用途、版本和协议。模型权重及训练数据的使用条件见[第三方软件与模型声明](licenses/THIRD_PARTY_NOTICES.md)。

## 参与项目

[开发、测试与发布](docs/CONTRIBUTING.md) · [社区规范](docs/CODE_OF_CONDUCT.md) · [私下报告安全问题](.github/SECURITY.md)
