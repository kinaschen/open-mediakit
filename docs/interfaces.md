# 接口与 CLI 指南

## 统一契约

`registry.py` 定义工具名、输入、参数 JSON Schema、默认值和依赖状态；API、MCP、领域 CLI、通用 CLI 和 WebUI 共享这些定义。原有单工具 CLI 和底层 Python 函数继续可用，但部分入口有不同的参数命名，新增集成应以统一 Schema 为准。

```text
CLI / API / WebUI / Skill / MCP
                │
          工具目录与参数校验
                │
       本地媒体函数 / 可选模型
```

本地 CLI 直接处理文件；远程入口通过上传后的文件 ID 工作。API 的 `inputs` 不能使用服务器文件路径、URL 或模型路径。

## 工具发现

```bash
mediakit doctor
mediakit tools
mediakit tools --domain video
mediakit schema video.trim
mediakit video trim --schema
mediakit video-trim --schema
```

`doctor` 和 `GET /api/v1/status` 检查解释器、FFmpeg / FFprobe、PyTorch、接口依赖和模型准备情况，不下载模型，也不调用远程供应商。WebUI 右上角的「模型与环境」展示这些信息，并提供本地模型的显式完整性校验。页面能打开只表示浏览器连上了本机服务。`mediakit serve` 与 `mediakit web` 在监听端口前把清单打到终端；`--skip-startup-check` 跳过打印。缺 FFmpeg 或模型时服务仍会启动。`tools` 输出中的 `available` / `missing` 反映当前环境的准备情况，不代表已完成真实素材效果测试。

统一处理工具：

| 域 | 工具名 |
| --- | --- |
| image | `image.compress`、`image.edit`、`image.face_blur`、`image.inpaint` |
| video | `video.trim`、`video.merge`、`video.mute`、`video.extract_frame`、`video.shot_split`、`video.storyboard`、`video.upscale`、`video.face_blur`、`video.remove_subtitles`、`video.erase` |
| audio | `audio.transcribe`、`audio.separate` |

## 本地命令

```bash
mediakit image edit --image input.png --rotation 90 --brightness 10 --output-dir output/edit-1
mediakit image edit --image input.png --format webp --max-bytes 512000
mediakit video trim --video input.mp4 --start 1 --end 4
mediakit video merge --videos first.mp4 second.mp4
mediakit video extract-frame --video input.mp4 --position frame --frame-number 31
mediakit audio transcribe --media input.mp4 --language zh --hotwords '["示例词"]'
```

参数中的下划线转成命令行连字符，例如 `max_bytes` 对应 `--max-bytes`。数组参数使用 JSON：

```bash
mediakit image edit --image input.png --crop '[0,0,400,300]'
mediakit image edit --image input.png --lasso '[[0,0],[200,0],[0,200]]'
mediakit video remove-subtitles --video input.mp4 --region '[0.68,0.80,0.04,0.96]'
```

领域入口里的 `region` 是四元素数组。原有 `mediakit-remove-subtitles --region 0.68:0.80` 则使用冒号文本，不能混用。

通过通用契约调用：

```bash
mediakit run image.edit \
  --inputs '{"image":"input.png"}' \
  --parameters '{"format":"webp","max_width":1200,"max_bytes":512000}' \
  --output-dir output/export-1
```

本地命令同步执行，输出 JSON 包含 `status`、`result`、`output_dir` 和相对产物名。目标目录须为新目录或空目录。原有 `mediakit image-edit input.png -o output.webp` 等命令仍支持直接指定输出文件。

## WebUI

```bash
uv sync --extra server
uv run --no-sync mediakit web
```

访问 `http://127.0.0.1:8000/`。选择工具和素材后进入「素材与设置」：左侧预览素材，右侧为处理参数和固定操作栏。提交后切换到独立全宽「处理结果」，显示任务状态、预览、对比和下载；点击「调整参数」保留素材、参数和选区返回编辑，已有结果保持不变，重新提交才会创建新任务。常用参数直接显示，设备、批次帧数等高级参数折叠；裁剪、套索、剪辑、抽帧、区域和合并顺序仍写回同一套 Schema。

各工具分别保留素材、参数和选区，切换工具与刷新页面后可恢复。草稿通过 IndexedDB 保存在当前浏览器，既不是服务端素材库，也不是可复用预设；浏览器存储受限或容量不足时明确提示。可在「模型与环境」清空工作区缓存，服务器任务与产物不受影响。

任务队列只有顶部入口，持续更新排队位置、处理阶段、实际计数和耗时，支持取消和结果查看。FFmpeg 有确定输出时长时显示实际编码进度；超分、字幕修复和视频人脸模糊报告已处理帧数。未知总量时只显示阶段和耗时，进度满格不等于任务成功。旧数据库自动增加起止时间列，旧任务仍可读取，但不补造历史耗时。

「模型与环境」集中展示设备、磁盘可用量、路径、依赖、模型体积与许可。常规刷新检查文件存在性和大小；点击「校验本地文件」才计算对应模型的 SHA-256。模型或依赖下载必须由用户点击准备按钮发起，媒体任务不触发下载。服务进程内仍在运行的准备任务可在页面刷新后继续查看状态。公共 Python 的依赖、便携视频引擎和外部工具均可由页面准备；固定模型支持上传并校验，路径与启用开关可在页面保存，无需编辑环境变量。

产物支持带文件名的下载；较小的图片、音视频可加载预览。结果预览与文件区下载使用带真实文件名和扩展名的 HTTP 附件链接，避免浏览器或内嵌下载器将 blob UUID 当作文件名。视频剪辑无法在浏览器预览时，可手动填写秒数，交给服务器处理。

本机默认不设置访问令牌，页面也不显示连接设置。若服务配置了 `OPEN_MEDIAKIT_API_KEY`，右上角会出现连接设置；令牌保存在当前浏览器的 sessionStorage，文件下载也通过带认证的请求完成。页面没有登录账号或多用户权限系统。

桌面交互检查见 `browser/e2e/workspace.check.js`；移动端不属于当前产品验收目标。

## 异步任务

| 状态 | 含义 |
| --- | --- |
| `queued` | 已保存、等待调度执行 |
| `running` | 独立子进程正在处理 |
| `succeeded` | 处理完成，`artifacts` 可下载 |
| `failed` | 处理失败或执行超时，查看 `error` |
| `cancelled` | 排队或运行中的任务已取消 |

服务将任务与文件索引保存在 SQLite，文件在配置的工作目录中。任务默认串行运行，默认最多接收 32 个排队或运行任务，单任务默认超时 7200 秒。成功状态和文件索引可跨服务重启保留；本地模式重启时遗留的 `running` 标记为失败，不自动重跑；已排队任务继续排队。可选 Redis 模式由同机独立 worker 领取任务，多个 worker 可并发执行，API 重启不影响其任务。配置与恢复约定见 [部署说明](deployment.md#可选-redis-服务模式同机独立-worker)。

客户端等待超时不改变任务状态。保留任务 ID，继续查询同一个任务。当前没有幂等请求键或自动重试提交机制。


## 本地自检、结果对比与空间管理

工具的 `available` 表示所需文件与依赖已准备。固定权重还检查预期大小，并记住显式 SHA-256 校验结果；文件变化后旧校验失效。`readiness.state` 为 `missing`、`prepared`、`verified` 或 `failed`，页面分别显示待准备、已准备待自检、自检通过或自检未通过。页面自检独立运行，验证本地模型加载和基础编码；常规状态刷新不加载模型，自检也不会触发下载。服务重启后会保留自检结果。工具使用的模型、解释器、依赖或媒体程序发生变化时，需重新检查该工具。自检通过不等同于所有参数、设备或真实素材效果已验收。

准备记录保存在数据目录的 `preparations.json`。页面可取消进行中的准备；安装子进程随之停止，网络读取会在下一次读取检查时退出。服务重启后旧活动记录显示已中断，由用户检查后继续，不会自动执行安装。下载缓存位于数据目录的 `downloads/`，支持 Range 的下载源可续传；源忽略 Range 时重新下载，完成后仍执行原有的固定指纹校验。第三方包管理器的进度由其输出提供，不估造总下载量。

「模型与环境」提供首次使用向导和当前服务地址。下载配置区分别设置通用包源、PyTorch 专用源、可信代理、超时与尝试次数；只更改这些下载设置不会使已通过的模型自检失效。准备 POST 响应丢失时页面会先查询已接受的准备任务，不自动重复写请求。服务地址与网络错误提示用于确认当前页面实际连接的设备。

图片结果支持并排查看原素材与结果，共享缩放和滚动位置；适用于检查处理差异，不进行自动配准。单段视频支持同步播放和定位，剪辑对比将原视频定位加上剪辑起点；多片段合并不提供容易误导的同步对比。视频与音频使用 HTTP 按需读取，取消原来的 100 MiB 预览门槛。下载名包含素材名、处理类型、任务时间与短标识，旧任务文件名保持原记录。

服务器空间页分别显示上传、任务结果与日志、下载缓存、权重和程序目录。选择保留最近 7 / 30 / 90 天或全部已结束任务，先预览范围与预计释放空间，再明确确认删除。保留天数用于手动清理筛选，不后台自动删除。清理保护进行中的任务、其他保留任务仍引用的文件，以及配置的模型与运行环境；清理预览后引用关系变化时需重新预览。
