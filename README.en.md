# Open MediaKit

[简体中文](README.md) · English

[![Checks](https://github.com/kinaschen/open-mediakit/actions/workflows/checks.yml/badge.svg)](https://github.com/kinaschen/open-mediakit/actions/workflows/checks.yml)
[![Release](https://img.shields.io/github/v/release/kinaschen/open-mediakit)](https://github.com/kinaschen/open-mediakit/releases/latest)
[![Python 3.11–3.14](https://img.shields.io/badge/python-3.11–3.14-blue)](pyproject.toml)
[![MIT](https://img.shields.io/badge/code-MIT-green)](LICENSE)

Edit images, video and audio on your computer or a self-hosted server. Preview changes in the **WebUI**, automate batches with **Python, CLI or HTTP**, or connect an agent via **MCP or Skill**. All interfaces share the same catalog of 17 tools.

![Open MediaKit workspace with 17 image, video and audio tools](docs/images/catalog.png)

## Try it locally

Use [uv](https://docs.astral.sh/uv/) and Python 3.11–3.14. The locked OpenCV 5.1 wheels for Intel and Apple Silicon Macs require macOS 15 or later. Clone the repository or unpack a [release](https://github.com/kinaschen/open-mediakit/releases) and start at the sync step.

```bash
git clone https://github.com/kinaschen/open-mediakit.git
cd open-mediakit
uv sync --locked --extra server
uv run --no-sync mediakit web
```

Open [the workspace](http://127.0.0.1:8000/). The UI is in Chinese. Select **试用示例图片** to generate an example in your browser, or open **图片编辑** (image editor) and choose your own file. Then select **1:1** and click **开始处理** (run). Download the square crop from **处理结果** (results). Stop the server with Ctrl+C.

For a CLI-only install, run `uv sync --locked` in the repository. Try these commands with your own input file.

```bash
uv run --no-sync mediakit doctor
uv run --no-sync mediakit tools
uv run --no-sync mediakit schema image.edit
uv run --no-sync mediakit image edit --image input.png --format webp --max-width 1200 --max-bytes 512000
```

The CLI writes each result to a new directory under `output/`. The byte limit is checked against the encoded file. An impossible limit returns an error.

On Ubuntu 22.04+, run `sudo bash install.sh` from an extracted source release. Choose quick setup, then local-only, LAN or cloud access. For a local-only install with defaults use `sudo bash install.sh --action quick --access local --yes`. Check the plan first with `--plan`. Use the new source directory for `--action upgrade`. Service removal (`--action uninstall`) preserves data and models. See the [maintenance instructions](docs/installation.md).

## What runs where

- **CPU** — crop, adjust and compress images. Trim and join video, extract frames, detect shots, build storyboards and mute clips. Install FFmpeg and FFprobe with H.264 and AAC support for video and audio.
- **Optional models** — upscale video, estimate relative depth, remove subtitles, inpaint images, blur faces, transcribe speech and separate vocals. Prepare the required runtimes and weights explicitly. Review [third-party terms](THIRD_PARTY_NOTICES.md) before selecting a model.
- **Remote service** — files are uploaded to the server you choose. Each instance shares one workspace and token. Keep it private and use authentication and HTTPS for remote access.

## Model preparation and upgrades

The workspace runs a local check after automatic preparation finishes. If files still need to be imported, complete that step and run the check manually. Each tool tracks the packages and files used by its check. When upgrading from a version earlier than 0.3.1, run the check once for previously prepared tools to rebuild their records. Existing weights can be reused.

LaMa image inpainting uses CUDA when PyTorch detects it and otherwise runs on the CPU. The workspace preserves existing PyTorch installations. If LaMa reports a missing `torch.jit.load`, see the [model compatibility notes](docs/models.md).

## HTTP and MCP

```bash
uv sync --locked --extra server --extra mcp
uv run --no-sync mediakit serve --mcp
```

Explore [API docs](http://127.0.0.1:8000/docs) or connect a Streamable HTTP client to `http://127.0.0.1:8000/mcp/`. The stdio bridge (`mediakit mcp`) requires an existing API server. HTTP and MCP return job IDs. Check the original job after a timeout before submitting again.

## More information

The detailed guides are in Chinese. See [Ubuntu installation](docs/installation.md), [deployment and Redis workers](docs/deployment.md), [HTTP API](docs/http-api.md), [agent setup](docs/agents.md), [hardware and FAQ](docs/faq.md) and [model preparation](docs/models.md).

[Contributing](docs/CONTRIBUTING.md) · [Code of conduct](docs/CODE_OF_CONDUCT.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

Open MediaKit code is [MIT licensed](LICENSE). Model weights and third-party programs are distributed separately.
