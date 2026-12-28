# 自托管与运行配置

## 当前支持边界

Ubuntu 22.04+ 首次安装可使用 `sudo bash install.sh` 交互向导，覆盖 systemd、已有 Supervisor 和独立 Supervisor 三种服务管理方式。软件源、运行时复用、重复安装和实际验证范围见 [Ubuntu 安装向导](installation.md)。下面保留手动部署方法。

默认模式启动一个 Python 服务，提供 API、WebUI，以及可选的 HTTP MCP；可选 Redis 服务模式允许同机独立 worker 执行媒体任务，见下文。Ubuntu GPU 容器的安装、重复执行和真实处理已验收。仓库提供 systemd / Nginx 示例，但普通虚拟机的开机恢复和 HTTPS 仍需在目标部署环境验收。当前未提供经过验收的 Dockerfile、Compose 或自动发布流程。Ubuntu 安装范围和其他平台边界见[安装向导](installation.md)。

服务为一个可信共享工作空间：一个访问令牌对应实例中的全部任务与文件。不能将它作为已有多用户隔离的公共上传站点。

## 本机启动

```bash
uv sync --extra server --extra mcp
uv run --no-sync mediakit serve --mcp --host 127.0.0.1 --port 8000 --data-dir ./data/mediakit
```

省略 `--mcp` 可只运行 API / WebUI；`--no-webui` 可不挂载页面。`mediakit web` 是统一服务的另一个启动入口，不自动打开浏览器。

访问 `/health` 检查版本与状态，`/docs` 查看 API。安装接口 extras 不会自动安装 PyTorch 或准备模型。需要模型工具时，将相应 extras 加入同一次 `uv sync`；例如：

```bash
uv sync --extra server --extra mcp --extra local-upscale --extra subtitle-removal --extra image-inpaint
uv run --no-sync mediakit doctor
uv run --no-sync mediakit serve
```

`serve` 与 `web` 在监听前打印和 `doctor` 相同的自检清单。`--skip-startup-check` 只跳过打印。

`uv sync` 会按所选 extras 同步环境；重新同步时应保留仍需使用的 extras。

如果已通过网页在公共环境增加运行包，精确 `uv sync` 可能移除未在所选 extras 中声明的包。保留页面准备的包可用 `uv sync --inexact`，或按安装向导维护环境；不要在正式服务处理任务时同步依赖。

## 对外监听

通过进程环境设置自己的访问令牌，再启动：

```bash
export OPEN_MEDIAKIT_API_KEY='replace-with-your-own-long-random-token'
uv run --no-sync mediakit serve --host 0.0.0.0 --port 8000 --mcp
```

CLI 会拒绝未设置令牌的非本机监听。若自行使用 Uvicorn 或其他进程管理器装配 `create_app()`，部署者需自行确保认证和监听配置一致。服务不自动加载 `.env`；变量必须由 shell、进程管理器或容器环境传入。

对外使用建议通过 HTTPS 反向代理。代理需要允许长任务查询与所需的上传体积，并转发原始 Host；不要将访问令牌放在 URL 中。可参考 `deploy/nginx.conf.example`，替换域名和证书路径后运行 `nginx -t` 检查。

HTTP MCP 默认启用 Host / Origin 校验。若通过自己的域名访问，例如 `media.example.com`：

```bash
export OPEN_MEDIAKIT_MCP_ALLOWED_HOSTS='media.example.com,media.example.com:443'
export OPEN_MEDIAKIT_MCP_ALLOWED_ORIGINS='https://media.example.com'
```

只配置实际使用的主机和 Origin。MCP 返回 421 时检查 Host 配置；API 返回 401 时检查 Bearer 令牌。普通 MCP 服务端客户端通常不发送 Origin，但 Host 仍需匹配。

## Linux 首次部署（systemd + Nginx）

以下示例约定源码在 `/opt/open-mediakit`、服务用户为 `mediakit`，且系统已安装 Python 3.11–3.14、uv、FFmpeg / FFprobe 和 Nginx。先创建服务用户并放置源码；让该用户可读源码、可写 `.venv`，使页面显式安装依赖能够工作。不要以 root 运行媒体服务。

先创建系统用户（已存在则跳过）：

```bash
sudo useradd --system --user-group --home-dir /var/lib/open-mediakit --create-home --shell /usr/sbin/nologin mediakit
```

在源码目录准备环境。这里使用服务用户可访问的系统 Python，避免虚拟环境引用管理员私有目录中的 uv 托管 Python：

```bash
uv sync --python /usr/bin/python3 --locked --extra server --extra mcp
sudo -u mediakit .venv/bin/mediakit doctor
sudo install -d -m 700 /etc/open-mediakit
sudo install -m 600 deploy/mediakit.env.example /etc/open-mediakit/mediakit.env
```

编辑 `/etc/open-mediakit/mediakit.env`：替换访问令牌，以及实际域名的 MCP Host / Origin；保留绝对数据和模型路径。该文件由 systemd 读取，无需服务用户直接读取。示例令牌不能用于正式服务。服务单元中的 `StateDirectory` 会创建并授权 `/var/lib/open-mediakit`，上传、模型和缓存不会写进源码目录。

```bash
sudo install -m 644 deploy/open-mediakit.service /etc/systemd/system/open-mediakit.service
sudo systemctl daemon-reload
sudo systemctl enable --now open-mediakit
sudo systemctl status open-mediakit
sudo journalctl -u open-mediakit -n 100 --no-pager
curl --fail http://127.0.0.1:8000/health
```

按 `deploy/nginx.conf.example` 配置 HTTPS：替换域名和现有证书路径，放入系统的 Nginx 站点目录，执行 `sudo nginx -t` 后再重载。服务监听本机 8000 端口，通过域名根路径访问页面；模板不适用于 `/mediakit/` 子路径。代理上传上限默认 500 MiB，如修改服务上传上限，也同步修改 `client_max_body_size`。

第一次验收应在浏览器输入令牌，上传小图片完成一次压缩并下载结果；再执行 `sudo systemctl restart open-mediakit`，确认历史记录和下载仍可访问。默认本地模式重启会取消正在处理的任务，安排在无任务运行时进行。模型工具按状态页提示另行准备，页面可打开不代表模型已就绪。

## 页面准备与配置

服务启动后打开「模型与环境」。在「运行环境」查看设备、使用向导和设置，在「模型管理」查看准备项、展开「文件与许可」导入权重，在「存储管理」检查空间占用。对于可自动准备的工具，只有确认后才安装运行包或下载模型。页面可完成 FFmpeg / FFprobe、PyTorch / FunASR、Demucs 的准备；STTN 可下载固定上游版本，也可直接上传，服务验证大小和 SHA-256 后放入正确位置。固定的其他单文件模型也支持上传替换；校验失败保留原文件。

「环境设置」可指定模型与程序存储目录、FFmpeg / FFprobe 程序、公共 Python。路径指服务所在设备，留空恢复自动选择，保存后立即检查工具状态。设置写入数据目录下的 `settings.json`，优先于同名环境变量，处理子进程使用同一份设置，无需修改环境文件或重启服务。修改存储位置不会自动搬移已有文件。

所有 Python 能力共用一个解释器，默认是启动 API / worker 的 Python。可在页面「公共 Python 环境」或 `OPEN_MEDIAKIT_PYTHON` 中指定已有环境，PyTorch、FunASR 和 Demucs 都使用它。程序源码、模型和下载缓存仍按目录管理，不会为每个工具创建 venv 或 Conda 环境。

公共 Python 需要已有 pip，并允许服务用户安装包；无 pip 时页面尝试在该环境用 `ensurepip` 补齐。源码可以只读，但要准备依赖，公共环境、数据、模型和程序目录必须可写。准备只在用户明确点击后执行，不会使用 sudo，也不自动新建备用 Python。已安装的 PyTorch、TorchAudio、TorchVision 版本作为安装约束保留；遇到冲突会报错，避免悄悄升级或重复下载 CUDA。新建部署也可先用 `python -m pip install -e '.[server,mcp,service,local-upscale,subtitle-removal,image-inpaint,offline-asr]' demucs==4.1.0` 一次准备公共环境，再按需下载权重。

Demucs 使用原作者维护的 4.1 版本，推理不再依赖旧 TorchAudio，因此无需降级 PyTorch 或另外安装 Python 3.11。FFmpeg 优先复用已有程序，缺失时仅在公共 Python 安装便携程序获取器。

平台判断以服务端配置的推理 Python 为准。Intel Mac 上 Demucs 4.1 要求 NumPy 低于 2，与本项目的依赖冲突。Intel Mac 缺少 PyTorch，或部分 Linux 架构缺少对应的 PyTorch 或 Demucs 预编译依赖时，菜单与模型卡片会标记「不可用」。可在运行环境中指定已有兼容依赖的 Python，再执行自检。

环境安装和本地自检共用环境锁；实际修改依赖时，自检等待完成后再加载模型。准备记录仍支持取消、检查后继续及复用下载缓存。历史自动生成的 `inference/env`、`demucs/env` 不再自动选用；可把经验证的已有环境显式设为公共 Python，迁移验收完成后再清理旧环境。不要直接删除仍被进程使用的环境。

### 自检记录与 WSL 服务

自检结果保存在数据目录的 `selfchecks.json`。自检进程记录加载的软件包版本和文件信息，状态页按工具核对解释器、相关模型文件及音视频工具使用的 FFmpeg 和 FFprobe。共享依赖变化可能影响多个工具。旧版自检记录缺少依赖明细，首次升级后在「模型管理」对已准备的工具各运行一次自检即可。

WSL 后台服务的 PATH 可能与终端不同。工作台首先查找 `nvidia-smi`，找不到时再检查 `/usr/lib/wsl/lib/nvidia-smi`。这会影响首次安装时的 PyTorch 源选择。已有的 CPU 版不会自动替换。若终端能看到显卡而工作台显示 CPU，请在服务所用的 Python 中检查 [PyTorch 与 CUDA](models.md#lama-与-pytorch-兼容性)。

## 配置表

| 变量 | 默认值 | 用途 |
| --- | --- | --- |
| `OPEN_MEDIAKIT_HOST` | `127.0.0.1` | `serve` / `web` 的监听地址 |
| `OPEN_MEDIAKIT_PORT` | `8000` | `serve` / `web` 的端口 |
| `OPEN_MEDIAKIT_DATA_DIR` | `data/mediakit` | SQLite、上传文件、任务输出和日志 |
| `OPEN_MEDIAKIT_API_KEY` | 空 | 共享 Bearer 令牌；非本机监听必须配置 |
| `OPEN_MEDIAKIT_API_URL` | `http://127.0.0.1:8000` | 远程 CLI 和 stdio MCP 连接地址 |
| `OPEN_MEDIAKIT_MAX_UPLOAD_BYTES` | `524288000` | 单次上传字节上限，500 MiB |
| `OPEN_MEDIAKIT_MAX_QUEUED` | `32` | 排队与运行任务合计上限 |
| `OPEN_MEDIAKIT_JOB_TIMEOUT` | `7200` | 单任务执行超时秒数；独立 worker 读取自己的配置 |
| `OPEN_MEDIAKIT_QUEUE_BACKEND` | `local` | `local` 内置队列；`redis` 同机独立 worker |
| `OPEN_MEDIAKIT_REDIS_URL` | `redis://127.0.0.1:6379/0` | 可选服务模式的 Redis 地址，API 和 worker 必须一致 |
| `OPEN_MEDIAKIT_MODEL_DIR` | `./models` | 五个固定权重等本地模型根目录 |
| `OFFLINE_ASR_MODEL_DIR` | 模型根目录下 `sensevoice-small` | SenseVoice 模型目录覆盖 |
| `OFFLINE_ASR_VAD_DIR` | 模型根目录下 `fsmn-vad` | 长音频分段用的 VAD 模型目录 |
| `OFFLINE_ASR_DEVICE` | `cpu` | SenseVoice 推理设备，例如 `cuda:0` |
| `OPEN_MEDIAKIT_IMPORT_ROOT` | stdio MCP 当前目录 | MCP 本地导入与下载的允许目录 |
| `OPEN_MEDIAKIT_MCP_DOMAINS` | 全部 | MCP 能力域过滤，逗号分隔 |
| `OPEN_MEDIAKIT_MCP_TOOLS` | 全部 | MCP 统一工具名过滤，逗号分隔 |
| `OPEN_MEDIAKIT_MCP_ALLOWED_HOSTS` | 本机 Host 列表 | HTTP MCP Host 白名单，逗号分隔 |
| `OPEN_MEDIAKIT_MCP_ALLOWED_ORIGINS` | 空 | HTTP MCP Origin 白名单，逗号分隔 |
| `OPEN_MEDIAKIT_PYTHON` | 当前服务 Python | 所有本地工具共用的 Python，可指定已有环境 |
| `OPEN_MEDIAKIT_RUNTIME_DIR` | 模型根目录下 `.runtimes` | 外部程序与下载缓存目录，不为各工具另建 Python 环境 |
| `OPEN_MEDIAKIT_NETWORK` | `global`，安装器默认 `auto` | `auto` 允许内置源回退；`china` 优先国内镜像；`global` 使用官方默认源 |
| `OPEN_MEDIAKIT_PIP_INDEX_URL` | 依网络区域选择 | 本项目通用 Python 包源，显式 URL 优先，不改全局 pip 配置 |
| `OPEN_MEDIAKIT_TORCH_INDEX_URL` | 依设备、驱动和网络区域选择 | PyTorch CPU / CUDA 专用源，不能用通用 PyPI 镜像代替 |
| `OPEN_MEDIAKIT_GITHUB_PROXY` | 空 | 自有或可信 GitHub 下载代理 HTTPS 前缀，失败尝试上游源 |
| `OPEN_MEDIAKIT_DOWNLOAD_TIMEOUT` | `45` | 模型下载连接与读取超时秒数，可设 10–300 |
| `OPEN_MEDIAKIT_DOWNLOAD_ATTEMPTS` | `3` | 模型下载总尝试次数，可设 1–6；保留可续传进度 |
| `OPEN_MEDIAKIT_DEMUCS_REPO` | 模型根目录下 `demucs` | 可选，改用别的 Demucs 模型目录 |
| `FFMPEG_BIN` / `FFPROBE_BIN` | 自动查找 | 显式可执行文件路径 |
| `IMAGE_INPAINT_MODEL_PATH` | 模型根目录下 `big-lama.pt` | LaMa 模型路径覆盖 |

`mediakit mcp --transport streamable-http` 的 host / port 使用该入口的显式参数与默认值；不要假设它读取 `serve` 的全部环境启动参数。建议统一使用 `mediakit serve --mcp`。

## 数据、并发和退出

```text
data/mediakit/
  state.sqlite3
  files/                 上传文件
  jobs/<job-id>/output/   产物
  jobs/<job-id>/worker.log
  jobs/<job-id>/result.json
  service.lock
```

一个工作目录只能运行一个 API 服务进程，Uvicorn 使用一个 worker。默认本地模式内部串行执行处理任务；Redis 模式允许额外启动同机独立媒体 worker。不要增加 Uvicorn 的 `--workers` 或让多个 API 实例共享此目录。处理子进程继承任务进程组，使取消和超时可以终止关联媒体进程；跨平台与复杂外部运行时仍需进一步验收。

默认本地模式正常退出时取消当前运行任务；排队任务保留。重启后遗留运行任务标记为失败，不自动重试；已排队任务继续等待。Redis 模式的 API 退出不会取消独立 worker 的任务，详见下文。文件和任务不自动删除；可在页面按保留天数预览并确认清理，仍需监测磁盘容量，并在服务停止后统一备份数据库和媒体目录。

使用 Ctrl+C 或服务管理器正常停止。不要因为客户端超时就重复提交同一任务。

## 可选 Redis 服务模式（同机独立 worker）

个人使用仍可直接运行 `mediakit serve`，无需 Redis。Linux / macOS 上的团队服务可选择 Redis 后端：API 负责上传、提交、查询和下载，独立 worker 领取任务，每个 worker 同时执行一个任务。启动多个 worker 即可增加并发；GPU 任务建议先只启一个，按实际显存和负载增加。当前没有按工具或 GPU 自动分配资源的调度器。

第一版要求 **一个 API 进程和所有 worker 位于同一台主机**，使用同一个本地数据目录、同一代码版本、相同工作目录和环境配置。SQLite、素材、进度及模型仍在本机；不支持把 SQLite 放到 NFS/SMB 来跨机器运行，也不提供用户或租户隔离。默认本地模式继续支持 Windows；Redis 服务模式依赖 POSIX 文件锁与进程组，需要 Linux / macOS。

先自行安装并启动 Redis（建议 7.2 或更新版本，与锁定的 Redis 客户端支持范围一致），然后安装可选客户端依赖，不会安装 Redis 服务或下载模型：

```bash
uv sync --extra server --extra mcp --extra service
```

在 API 和每个 worker 的终端中都设置相同配置。以下路径需要换成实际绝对路径；有密码的 Redis 地址通过进程管理器的受保护环境文件传入：

```bash
export OPEN_MEDIAKIT_DATA_DIR=/absolute/path/open-mediakit-data
export OPEN_MEDIAKIT_MODEL_DIR=/absolute/path/open-mediakit-models
export OPEN_MEDIAKIT_QUEUE_BACKEND=redis
export OPEN_MEDIAKIT_REDIS_URL=redis://127.0.0.1:6379/0
```

终端一启动 API（也可显式传 `--queue-backend redis`）：

```bash
uv run --no-sync mediakit serve --mcp
```

终端二启动 worker：

```bash
uv run --no-sync mediakit worker
```

需要两个并发处理任务时，在第三个终端用相同配置再运行一次 `mediakit worker`。每个 worker 的默认任务执行超时为 7200 秒，可用 `OPEN_MEDIAKIT_JOB_TIMEOUT` 或 `worker --timeout 7200` 设置；API 中的同名配置不改变已经启动的独立 worker。`OPEN_MEDIAKIT_MAX_QUEUED` 仍由 API 限制整个工作空间中排队和运行任务的总数，默认 32。

`GET /api/v1/queue`（正常 Bearer 认证）返回 `backend`、Redis 的 `connected` 和近期心跳的 `workers` 数量；`/api/v1/status` 也包含 `queue`。worker 心跳每约两秒更新，十五秒未更新会从计数中移除。API 可以在没有 worker 时启动，此时任务保留在排队状态。Redis 初次不可达时 API / worker 启动失败，错误不会打印连接凭证。

任务生命周期与恢复约定：

- SQLite 保存完整任务账本，Redis 有序集合只保存待处理任务 ID，按创建时间领取。worker 通过原子领取、数据库状态检查和文件锁避免同一任务重复执行。
- 提交先保存 SQLite，再写 Redis。运行期间 Redis 暂不可用时，提交仍返回已接受的任务；worker 在恢复连接后定期从账本补齐队列。客户端不要因等待时间长而重复提交。已经开始的媒体处理和基于数据库的取消可以继续工作。
- worker 会补齐因 Redis 重启或队列丢失而缺失的排队记录；已结束或已删除的旧队列条目会跳过。Redis 恢复并不触发失败任务自动重试。
- API 重启不会取消独立 worker 中的媒体任务。正常停止 worker 会取消其当前任务，其他 worker 和排队任务不受影响。
- worker 异常死亡时，处理子进程监测父进程并终止自己的进程组；任务锁由子进程继承，退出前不会被另一个 worker 接管。仍有或随后启动的 worker 会把中断的运行任务标记失败，保留错误，不自动重跑。
- 取消状态可能先于进程实际退出可见；空间清理和环境修改会继续保护仍被处理进程占用的任务及素材。
- 同一目录可运行一个 Redis 模式 API 和多个 worker。模式与 Redis 连接配置不一致的进程会拒绝启动；切换回本地模式前须停止全部 API 和 worker。无活动进程后可切换模式，历史记录继续保留。

服务模式继续使用页面的模型准备和设置。worker 读取同一份 `settings.json`，每次启动处理子进程时使用最新配置；API 和 worker 的进程环境也应保持一致。不要在有任务执行时从命令行另行覆盖权重或运行环境。

### systemd 启动独立 worker

使用已有 API 服务模板，将 `/etc/open-mediakit/mediakit.env` 增加上述 `QUEUE_BACKEND=redis` 和 `REDIS_URL` 两项的完整变量名，并先为项目环境安装 `service` extra。Redis 服务由部署者单独管理。仓库增加了 `deploy/open-mediakit-worker@.service` 模板：

```bash
sudo install -m 644 deploy/open-mediakit-worker@.service /etc/systemd/system/open-mediakit-worker@.service
sudo systemctl daemon-reload
sudo systemctl restart open-mediakit
sudo systemctl enable --now open-mediakit-worker@1
sudo systemctl status open-mediakit-worker@1
```

需要额外并发时启动 `open-mediakit-worker@2`。更新代码或依赖时先安排停机，停止 worker 和 API，更新同一环境后一起启动；仅重启 API 的行为适用于代码与 worker 兼容的情况。systemd 模板仍需在目标 Linux 服务器实机验收。
