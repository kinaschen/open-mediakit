# HTTP API 与 Python 客户端

## 启动与认证

```bash
uv sync --extra server
uv run --no-sync mediakit serve
```

默认仅监听 `127.0.0.1:8000`。设置 `OPEN_MEDIAKIT_API_KEY` 后，所有 `/api/` 和 `/mcp` 请求都需要 `Authorization: Bearer <token>`。对外监听时 CLI 要求配置令牌。API 文档位于 `/docs`，OpenAPI JSON 位于 `/openapi.json`，健康检查为 `/health`。

此服务为一个共享工作空间，同一个令牌可以访问该实例中的全部任务和文件。当前没有用户、租户或逐文件访问控制。

## 接口列表

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 健康状态与版本，无需令牌 |
| GET | `/api/v1/tools?domain=image` | 工具目录；domain 可省略 |
| GET | `/api/v1/tools/image.edit` | 单工具 Schema 与依赖状态 |
| GET | `/api/v1/models` | 模型方案清单 |
| POST | `/api/v1/files?filename=input.png` | 直接上传原始文件字节 |
| GET | `/api/v1/files/{file_id}` | 下载输入文件或成功产物 |
| POST | `/api/v1/jobs` | 提交异步处理任务，成功为 HTTP 202 |
| GET | `/api/v1/queue` | 查询队列后端及 worker 状态 |
| GET | `/api/v1/jobs?limit=50` | 最近任务列表，limit 上限 100 |
| GET | `/api/v1/jobs/{job_id}` | 查询状态与产物 |
| POST | `/api/v1/jobs/{job_id}/cancel` | 取消任务 |

## 上传、提交、查询、下载

上传不是 multipart；请求体直接是文件内容，`Content-Type` 必须为 `application/octet-stream`。名称为查询参数；服务生成不透明的文件 ID。文件默认上限 500 MiB，图片与音视频会进行基础格式检查，不接受播放列表。

```bash
curl -X POST 'http://127.0.0.1:8000/api/v1/files?filename=input.png' \
  -H "Authorization: Bearer $OPEN_MEDIAKIT_API_KEY" \
  -H 'Content-Type: application/octet-stream' \
  --data-binary @input.png
```

记录返回的 `id`，作为下一步的 `FILE_ID`：

```bash
curl -X POST 'http://127.0.0.1:8000/api/v1/jobs' \
  -H "Authorization: Bearer $OPEN_MEDIAKIT_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"tool":"image.edit","inputs":{"image":"FILE_ID"},"parameters":{"format":"webp","max_width":1200,"max_bytes":512000}}'
```

响应包括 `id`、`tool`、`status`、`inputs`、`parameters`、`result`、`error`、时间戳和 `artifacts`。提交成功通常为 `queued`；不得将 HTTP 202 当成处理完成。

```bash
curl 'http://127.0.0.1:8000/api/v1/jobs/JOB_ID' \
  -H "Authorization: Bearer $OPEN_MEDIAKIT_API_KEY"
```

`status=succeeded` 时，从 `artifacts` 取得产物 `id` 和 `download_url`。每项还包括名称、字节数、媒体类型。使用相同认证下载：

```bash
curl 'http://127.0.0.1:8000/api/v1/files/ARTIFACT_ID' \
  -H "Authorization: Bearer $OPEN_MEDIAKIT_API_KEY" \
  -o result.webp
```

未设置令牌的本机服务可省略认证头。客户端应以文件 ID 取文件，不拼接服务器磁盘路径；媒体处理请求不接受自定义模型文件或运行时目录；工作空间管理员通过下面的设置接口统一配置；`OPEN_MEDIAKIT_PYTHON` 指定所有本地工具共用的解释器。

## Python 客户端

客户端使用 Python 标准库，不要求安装 MCP SDK。

```python
from open_mediakit.client import Client

# 默认从 OPEN_MEDIAKIT_API_URL、OPEN_MEDIAKIT_API_KEY 读取配置。
client = Client()
# 可选：查看执行后端或查找已有任务，避免重复提交。
# print(client.queue())
# print(client.jobs(limit=50, include_active=True))
source = client.upload("input.png")
job = client.submit(
    "image.edit",
    {"image": source["id"]},
    {"format": "webp", "max_width": 1200, "max_bytes": 512000},
)
result = client.wait(job["id"], timeout=600)
if result["status"] != "succeeded":
    raise RuntimeError(result.get("error") or result["status"])
client.download(result["artifacts"][0]["id"], "result.webp")
```

`Client(base_url="http://127.0.0.1:8000", api_key=...)` 可显式指定配置。不要将凭证写入公共脚本或仓库。`wait` 超时会抛出异常，保留原任务 ID，不取消任务也不重新提交；`download` 流式写临时文件并拒绝覆盖已有文件。

## 远程 CLI

```bash
export OPEN_MEDIAKIT_API_URL=http://127.0.0.1:8000
mediakit remote tools --domain image
mediakit remote queue
mediakit remote jobs --include-active --limit 50
mediakit remote upload input.png
mediakit remote submit image.edit --inputs '{"image":"FILE_ID"}' --parameters '{"format":"webp"}'
mediakit remote job JOB_ID --wait --timeout 600
mediakit remote download ARTIFACT_ID -o result.webp
mediakit remote cancel JOB_ID
```

地址覆盖参数位于子命令前：`mediakit remote --api-url http://127.0.0.1:8000 tools`。

## 错误与限制

认证错误为 401；不支持的上传 Content-Type 为 415；超限请求为 413；不存在的文件或任务为 404。业务参数校验通常为 400；FastAPI 请求体结构错误为 422。已提交任务的处理失败通过任务状态 `failed` 和 `error` 表示，查询接口仍可返回 200。

不提供远程 URL 素材导入、外部回调、跨主机调度或后台自动存储清理。可选 Redis 后端支持同机独立 worker 并发执行，见 [部署说明](deployment.md#可选-redis-服务模式同机独立-worker)。文件和任务保留到用户通过空间管理显式清理。

## 队列进度与模型管理

`GET /api/v1/jobs?limit=50&include_active=true` 返回全部进行中任务，再加最近 `limit` 个已结束任务；默认不带 `include_active` 时维持按创建时间倒序截取的行为。

任务响应新增 `source_names`、`queue_position`、`started`、`finished`、`elapsed_seconds` 和 `progress`。`progress` 可包含 `stage`、`message`、`completed`、`total`、`unit`、`updated`；未知总量时不提供比例。百分比仅描述当前处理阶段，最终是否成功仍以 `status` 为准。没有历史计时数据的旧任务返回空耗时。

`GET /api/v1/models` 返回本地文件路径、实际大小和完整性状态；`POST /api/v1/models/{model_id}/check` 显式校验对应单文件模型的 SHA-256，不下载、不修改文件。目录模型和外部运行环境依赖各工具的就绪检查。

`GET /api/v1/setup` 返回当前服务进程内最近的准备任务，供页面刷新后恢复状态观察；不会启动新的准备操作。以上接口遵守同一 Bearer 认证。


## 页面设置、导入与原生下载

`GET /api/v1/settings` 返回可配置项及其来源；`PUT /api/v1/settings` 接受允许列表中的键值，保存到数据目录的 `settings.json` 并返回工具状态。页面配置优先于环境变量，空值恢复自动选择；不接受任意环境变量或命令。准备、导入或媒体任务活动期间修改设置返回 400。

下载配置包括 `OPEN_MEDIAKIT_NETWORK`（auto / china / global）、`OPEN_MEDIAKIT_PIP_INDEX_URL`、`OPEN_MEDIAKIT_TORCH_INDEX_URL`、`OPEN_MEDIAKIT_GITHUB_PROXY`、`OPEN_MEDIAKIT_DOWNLOAD_TIMEOUT`（10–300 秒）和 `OPEN_MEDIAKIT_DOWNLOAD_ATTEMPTS`（1–6 次）。自定义源须为不带账号密码的 HTTPS 地址，不写全局 pip 配置。准备请求响应丢失时，客户端应先通过 `GET /api/v1/setup` 查找已接受任务，不能自动重复 POST。

`POST /api/v1/models/{model_id}/import?filename=...` 使用 `application/octet-stream` 上传清单中的单文件权重。目的路径由清单与工作空间配置决定，上传名称不能指定其他路径。服务验证固定大小与 SHA-256，通过后原子替换；失败保留旧文件并清理临时文件。模型导入单独受 4 GiB 请求上限及每个权重的精确大小限制。

`POST /api/v1/files/{file_id}/download` 要求正常工作空间认证，返回 `download_url`、`filename`、`expires_at`。链接的最后一段包含真实文件名及扩展名，使用 HTTP 附件响应，支持 HEAD 和 Range；下载器不依赖浏览器的 blob URL 或 `download` 属性。该链接在一小时内仅允许读取指定文件，GET 链接本身不再要求 Bearer 头，服务重启后失效。不要将临时链接作为持久文件地址。原有 `/api/v1/files/{file_id}` 的 Bearer 认证和客户端行为不变。


## 自检、准备恢复与清理接口

- `POST /api/v1/tools/{name}/check` 创建显式本地自检任务，返回 202，沿用 `/api/v1/setup/{id}` 查询。普通 Schema 与状态读取不加载模型。
- `POST /api/v1/setup/{id}/cancel` 请求取消；`cancelling` 期间仍视为活动，退出后为 `cancelled`。重启遗留记录为 `interrupted`。
- `POST /api/v1/setup/{id}/resume` 按当前缺失项重新计划准备，返回新记录；已有活动任务去重返回原记录。不会自动重新提交媒体处理。
- `GET /api/v1/storage` 返回 `uploads`、`results`、`download_cache`、`models`、`runtimes` 和 `free_bytes` 的字节数。
- `POST /api/v1/storage/preview` 接受 `days`（0～3650，0 表示全部已结束任务）和 `cache`（是否包含下载缓存），仅预览，返回临时计划 ID、任务数、未引用素材数与预计字节数。
- `POST /api/v1/storage/cleanup` 接受预览返回的 `id`，重新检查引用后执行，预览十分钟后失效；引用变化需重新预览。模型、运行环境及进行中任务受保护。

这些接口均要求正常工作空间认证。准备记录包含 `purpose`、步骤状态、有限长度的 `log` 与可选的 `transfer`（`received`、`total`、`speed`、`resumed`）。多文件下载还可包含 `file`、`file_index`、`file_count`；字节进度对应当前文件，文件序号从 1 开始。源未提供总大小时 `total` 为空。任务响应增加 `sources`，提供原素材 ID、名称、类型与大小，供结果对比使用。

## 队列状态与服务模式

`GET /api/v1/queue` 需要正常 Bearer 认证，本地模式返回：

```json
{"backend": "local", "workers": 1}
```

这里的 `workers` 表示内置调度线程是否运行。Redis 模式示例：

```json
{"backend": "redis", "connected": true, "workers": 2}
```

`connected` 表示 Redis 可达，`workers` 为最近十五秒内的心跳数，不表示空闲数量；连接不可达时返回 `connected=false, workers=0`，此时无法据此判断 worker 是否仍在处理媒体。`GET /api/v1/status` 中的 `queue` 字段提供相同信息。队列状态接口不会启动 worker、安装依赖或暴露 Redis 凭证。

默认模式与 Redis 模式使用相同的上传、提交、列表、查询、取消和下载接口，客户端不直接访问 Redis。Redis 在运行期间中断时，提交仍以 SQLite 保存成功为准，返回 202；恢复后 worker 自动补齐待处理队列。客户端应查询原任务 ID，零 worker、连接错误或等待超时均不是重新提交的理由。API 重启不取消独立 worker 的任务；worker 异常退出的任务由仍在或随后运行的 worker 标记失败，不自动重试。

Python 客户端提供 `Client.queue()` 和 `Client.jobs(limit=50, include_active=True)`，CLI 对应 `mediakit remote queue` 与 `mediakit remote jobs --include-active --limit 50`。它们读取相同的 API；完整启动配置与同机边界见 [部署说明](deployment.md#可选-redis-服务模式同机独立-worker)。
