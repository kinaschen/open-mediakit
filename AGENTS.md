# Open MediaKit

本地图片、视频和音频处理工具。说明以这些文件为准：

- [README.md](README.md)：安装、命令和工具目录。
- [CONTRIBUTING.md](CONTRIBUTING.md)：开发、测试和提交约定。

常用命令从仓库根目录执行：

```bash
uv sync --extra server --extra mcp
uv run mediakit doctor
uv run pytest
uv run ruff check src tests
```

不要提交密钥、权重、本地媒体、`.env` 或 `.venv`。模型下载只在用户明确要求时进行。
