# MCP 与 Agent Skill

## 入口选择

Skill 提供任务编排指导；CLI 执行命令；MCP 提供协议工具。安装 Skill 不代表已经启动服务或配置了 MCP。

Ubuntu 新服务器可先运行 `sudo bash install.sh`，由[安装向导](installation.md)生成服务、访问令牌和实际访问地址，再接入 MCP。共享服务器可选 Redis 模式；`--public-url` 用于生成正确的 MCP Host / Origin 配置。安装操作仍需处于用户授权范围内，不能因调用媒体工具而自动安装运行包或下载模型。

```bash
uv sync --extra server --extra mcp
uv run --no-sync mediakit serve --mcp
```

这会启动 API、WebUI 和 `/mcp/` 的 Streamable HTTP。stdio MCP 则是独立桥接进程，需要先有可访问的 API。

API 的执行后端也可以是可选 Redis 服务模式：安装 `service` extra，在同一 Linux/macOS 主机分别启动 `mediakit serve --mcp --queue-backend redis` 与 `mediakit worker`，完整配置见 [部署说明](deployment.md#可选-redis-服务模式同机独立-worker)。HTTP MCP 与 stdio 桥接都继续使用同一套 file ID、job ID 和任务状态；Agent 只连接 API/MCP，不需要 Redis 地址、凭证或客户端依赖。stdio 桥接可以在另一台机器（包括 Windows）运行。Redis 模式的 API 重启不取消独立 worker 的任务。

## stdio MCP

以下配置仅为标准 MCP 客户端示例，具体配置文件位置由客户端决定。将 Python 路径、媒体目录与服务地址替换为自己的实际值：

```json
{
  "mcpServers": {
    "open-mediakit": {
      "command": "/absolute/path/to/venv/bin/python",
      "args": ["-m", "open_mediakit", "mcp", "--api-url", "http://127.0.0.1:8000"],
      "env": {
        "OPEN_MEDIAKIT_API_KEY": "replace-if-required",
        "OPEN_MEDIAKIT_IMPORT_ROOT": "/absolute/path/to/media",
        "OPEN_MEDIAKIT_MCP_DOMAINS": "image,video"
      }
    }
  }
}
```

Windows 的解释器通常位于 `venv/Scripts/python.exe`。无令牌本机服务可省略 `OPEN_MEDIAKIT_API_KEY`。SDK 使用 stdio 传输 JSON-RPC，不能往协议 stdout 写普通日志。

stdio 模式额外提供：

- `import_media_file(path)`：从允许目录内读取媒体并上传到所配置的 API，返回 file ID。
- `download_media_file(file_id, output_path)`：将产物写到允许目录内，不覆盖已有文件。

这两种路径都限制在 `OPEN_MEDIAKIT_IMPORT_ROOT` 内；默认是桥接进程的当前目录。若 API 地址是远程服务器，导入会传输文件内容，不能把“本地 MCP 进程”理解成“媒体一定不离开本机”。

## Streamable HTTP MCP

启动：

```bash
uv run --no-sync mediakit serve --mcp
# 或独立入口，仍同时提供统一服务：
uv run --no-sync mediakit mcp --transport streamable-http --port 8000
```

客户端连接配置示例：

```json
{
  "mcpServers": {
    "open-mediakit": {
      "url": "http://127.0.0.1:8000/mcp/",
      "headers": {
        "Authorization": "Bearer replace-if-required"
      }
    }
  }
}
```

使用结尾带斜线的 `/mcp/`，避免客户端与代理对重定向处理不同。HTTP 模式只接受通过 API 上传后的 file ID，不提供读取服务器任意路径的工具。它与 API 共用任务队列、工作目录和认证。

域名部署需配置 `OPEN_MEDIAKIT_MCP_ALLOWED_HOSTS`；默认仅允许本机 Host。浏览器型客户端若发送 Origin，还需相应配置 `OPEN_MEDIAKIT_MCP_ALLOWED_ORIGINS`。详见 [部署说明](deployment.md)。

## MCP 工具与任务流程

共有控制工具：

| MCP 工具 | 作用 |
| --- | --- |
| `list_media_tools` | 按能力域返回目录、Schema 和服务端可用状态 |
| `media_tool_schema` | 查看单工具输入、参数及模型要求 |
| `submit_media_job` | 按统一工具名提交异步任务 |
| `query_media_job` | 查询已有 job ID，返回状态和产物 |
| `list_media_jobs` | 查找共享工作空间任务，默认保留全部进行中任务及最近 50 个已结束任务 |
| `media_queue_status` | 查询队列后端；Redis 模式包含连接状态与近期 worker 心跳数 |
| `cancel_media_job` | 取消排队或运行中的任务 |

处理工具还以独立 MCP 名称暴露，点号转为下划线，例如 `image.edit` 对应 `image_edit`。其参数包括嵌套的 `inputs` 和 `parameters`，由统一 Schema 描述：

```json
{
  "inputs": {"image": "UPLOADED_FILE_ID"},
  "parameters": {"rotation": 90, "format": "png"}
}
```

先发现工具和实际参数，再提交；记录返回的任务 `id`，用 `query_media_job` 查询。仅 `succeeded` 表示完成，产物位于 `artifacts`。失败不自动重试，等待超时不自动重交任务。处理不会在 MCP 协议回合中等待整段模型推理。

`list_media_jobs(limit=50, include_active=true)` 对齐 `GET /api/v1/jobs`：`limit` 限制到 1～100；开启 `include_active` 后返回全部排队／运行任务，再加最近 `limit` 个已结束任务。列表覆盖共享工作空间，找回任务时需核对素材、工具、参数及创建时间。工具过滤不隔离任务列表，不能将其作为用户权限边界。

`media_queue_status()` 在本地模式返回 `backend=local` 与内置调度线程数量；Redis 模式返回 `backend=redis`、`connected` 和 `workers`。worker 数为最近十五秒内的心跳数，不是空闲 worker 数。`workers=0` 或 Redis 暂不可达时，查询原任务 ID 并报告等待情况；不要重复提交或自行启动基础设施。已接受任务保存在 SQLite，worker 在 Redis 恢复后补齐队列。任务的执行状态始终以 `query_media_job` 为准。

## 工具过滤

服务启动前配置：

```bash
export OPEN_MEDIAKIT_MCP_DOMAINS=image,video
# 也可进一步按统一工具名筛选：
export OPEN_MEDIAKIT_MCP_TOOLS=image.edit,video.trim
```

两项同时配置时取交集。过滤作用于 MCP 工具发现及提交；通用 `submit_media_job` 也不能绕过过滤调用被禁用的处理工具。共有任务控制工具仍保留。过滤不影响 HTTP API，也不是多用户权限系统。修改配置后需要重启相应 MCP 或统一服务进程。

## Skill

Skill 源码位于 [`skills/open-mediakit/`](../skills/open-mediakit/)，包含入口与远程调用、媒体选择参考文件。

```bash
mediakit skills show
mediakit skills install --path ~/.agents/skills
# 或安装到某个客户端自己的技能父目录：
mediakit skills install --path ~/.codex/skills
```

目标是父目录，实际写入 `TARGET/open-mediakit/`。已有同名目录时拒绝覆盖，不自动修改其他 Agent 的配置。不希望写全局目录时，可以先安装到项目内的临时父目录检查。

Skill 指导 Agent 检查对应本地或远程环境、发现 Schema、执行命令、跟踪同一个任务 ID，并通过任务列表和队列状态诊断等待；不会自行安装缺失模型或授权上传。服务模式的等待、恢复与取消约定位于 Skill 自带的 `references/remote.md`，安装后的 Skill 不依赖仓库文档链接。当前只有一个整合 Skill，尚未拆成多个能力域 Skill。

## 设计参考

参考了官方 [MediaKit CLI](https://github.com/volcengine/mediakit-cli) 的工具发现、能力域、`--schema` 及任务查询习惯，以及其 [MCP Server](https://github.com/volcengine/mcp-server/tree/main/server/mcp_server_mediakit) 的分组过滤和异步任务方式。Open MediaKit 的契约和处理内核独立维护，并不提供官方云端能力或与其参数完全兼容的承诺。
