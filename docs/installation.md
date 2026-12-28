# Ubuntu 安装向导

面向 Ubuntu 22.04 及更新版本。下载安装包或源码并解压后，在项目目录执行：

```bash
sudo bash install.sh
```

安装器需要 root 安装系统组件和注册服务，实际媒体服务使用 `mediakit` 普通账号运行。默认只安装基础功能，不下载模型。已有 PyTorch 会优先复用，保留其版本和 CUDA 构建。

## 第一次安装怎么选？

直接回车选择「快速安装」，再选择访问方式。确认前可以查看 Python、显卡与驱动、FFmpeg、磁盘、服务管理器和访问地址。输入 `n` 取消。需要调整目录、下载区域、队列或端口时，选「自定义安装」。

| 场景 | 填写内容 | 监听范围 |
| --- | --- | --- |
| 仅本机（默认） | 无需填写 IP | 只监听 127.0.0.1 |
| 局域网共享 | 服务器网卡上的固定私有 IPv4，例如 192.168.1.20 | 只绑定该地址，浏览器也用此地址访问 |
| 云服务器 | 服务器 IP 或完整 URL | 默认监听所有网卡，务必限制访问来源 |

首次交互式快速安装在本机和局域网模式下从 8000 开始寻找空闲端口。固定端口请显式指定 `--port`。局域网模式支持 10/8、172.16/12 和 192.168/16 的 HTTP 直连。地址变更后需更新配置。请勿把局域网服务映射到公网。使用 HTTPS 反向代理时可指定 `--host 127.0.0.1 --public-url https://media.example.com`，并单独[配置代理](deployment.md)。

在工作台点「试用示例图片」即可在浏览器生成日落插画。选择 1:1 裁剪，再点「开始处理」才会上传。已有图片编辑草稿时会先询问是否替换。点「跳过」可隐藏首页提示，之后可从「模型与环境」重新展开引导。

首次使用向导显示当前服务地址、基础环境与推理设备。可勾选多个功能，对照所需文件、已知权重大小及许可，逐项点「核对准备项」并在面板确认。仅勾选、打开面板和保存网络设置不会启动模型下载。已就绪的功能可直接打开。

## 你会看到什么

1. **安装计划**：准备使用的 Python、现有 PyTorch、安装目录、访问端口、systemd / Supervisor 和队列方式。确认后才安装。
2. **基础安装**：复用可用的 Python 3.11–3.14；缺少时补充 Python 3.12。按需安装 FFmpeg、服务组件和 Python 包。
3. **启动检查**：启动服务后，真实上传一张合成图片、提交压缩任务、查询并下载结果；有 PyTorch 时另做一次小规模设备检查。
4. **访问地址和令牌**：复制地址到浏览器，在「连接设置」填入令牌，再打开「模型与环境」的首次使用向导。
5. **按需启用**：选择需要的模型工具，查看下载项目后点击准备。可以收起面板，后台继续；模型可手动上传导入。自动准备完成后，若无需再导入文件，工作台会自动运行一次本地自检。手动导入后可点击「自检」。处理素材时不会重复执行自检。

浏览器会显示当前连接的服务地址。准备、上传和处理发生在该地址对应的设备，避免把本地测试页面和线上服务混用。

## 国内与国际网络

安装时可以选：

| 选项 | 行为 |
| --- | --- |
| `auto` | 检查官方 PyPI、清华和中科大索引的连通性与响应时间，选择可用源；包源请求失败时可回退到其他内置来源 |
| `china` | 优先可用的国内大学镜像；请求失败可回退到其他内置镜像或官方源 |
| `global` | 仅使用官方 Python 包源，避免海外网络受国内镜像区域限制影响 |

这只是连通性和响应时间检查，不承诺整个大文件下载的带宽。后续可以在网页「环境设置 → 下载与网络」中修改，配置只作用于本项目，不改全局 pip 配置。

Python 包、PyTorch 和模型是三种不同的下载：

- **Python 包**：官方 PyPI 或大学镜像。自定义机构源必须使用 HTTPS；不会自动把私有源切换到公共源。
- **PyTorch**：CPU / CUDA 使用独立的官方索引或上海交大 PyTorch 镜像。无已有 Torch 时根据 NVIDIA 驱动选择兼容的 CUDA 构建；国内、自动模式可在相同 CPU/CUDA 构建的源之间回退，不会悄悄换成另一种构建。已安装版本作为约束保留。
- **模型**：默认走清单列出的上游来源。可填入自有或可信 GitHub 下载代理的 HTTPS 前缀；代理失败尝试上游来源，固定权重仍按大小与 SHA-256 校验。不会默认接入不明公共代理。

下载默认最多尝试 3 次，连接与读取超时为 45 秒；可在网页调整。断连后保留部分文件，来源支持 Range 时续传；不支持时重新下载当前文件。不要仅因进度暂时不动就连续点击准备。

HTTPS 证书异常会停止并给出说明，不会关闭证书校验来强行下载。

APT 沿用机器现有的、由发行版签名验证的软件源，并设置超时和重试，不替换系统软件源或显卡驱动。若系统源本身不可达，日志会保留错误，修复该源后重跑即可。

Ubuntu 24.04 的系统 Python 3.12 和 Ubuntu 26.04 的系统 Python 3.14 可直接复用。纯净 Ubuntu 22.04 自带的 Python 3.10 不符合应用运行要求，安装器会通过固定版本 uv 获取 Python 3.12；若所在网络无法访问 Python 上游，可指定已有 Python 或可信的运行时镜像：

```bash
sudo bash install.sh --python /absolute/path/python3.12
sudo bash install.sh --python-mirror https://your-trusted-python-mirror.example/releases/download
```

Python 3.14 的基础功能、API、MCP 和 Redis 服务模式已做回归检查；Ubuntu 26.04 / WSL2 的实际安装与 GPU 模型效果仍需目标机器验收。

镜像地址是运营者自己的配置，不是仓库提供的公共镜像。显卡驱动由机器管理员准备，安装器不会自动升级或替换驱动。

## 常用安装方式

先查看计划，不联网、不创建文件、不改服务：

```bash
python3 scripts/install.py --plan
```

本机快速安装和局域网直连示例，执行其中一条即可。将示例地址替换为实际内网地址。

```bash
sudo bash install.sh --action quick --access local --yes
sudo bash install.sh --action quick --access lan --public-url http://192.168.1.20:8000 --yes
```

工作室共享服务器，国内网络、API 和 worker 分开运行：

```bash
sudo bash install.sh --yes --network china --mode redis \
  --public-url http://YOUR_SERVER_IP:8000
```

国际网络：

```bash
sudo bash install.sh --yes --network global \
  --public-url http://YOUR_SERVER_IP:8000
```

本机使用：

```bash
sudo bash install.sh --yes --host 127.0.0.1
```

已有 GPU 镜像时，指定其 Python 即可复用 PyTorch：

```bash
sudo bash install.sh --python /usr/local/miniconda3/envs/py312/bin/python
```

没有 PyTorch 时，默认留到网页按需安装。想在基础安装时就准备运行包，可加 `--torch cpu` 或 `--torch cuda`；这些选项仍不下载模型。已有版本始终保留。`--index-url`、`--torch-index-url`、`--github-proxy` 可以指定机构镜像或可信代理；`--wheel` 可以使用本地发布 wheel，减少源码构建下载，但不代表全部依赖都能离线安装。

不要把其他项目的 venv 当作随时可删除的临时目录；被复用的 Python 和 Torch 需要在之后保持可读。服务环境下的包可写，基础 Python 与已复用的包不会被卸载或覆盖。

## 服务、令牌与恢复

默认目录：

```text
/opt/open-mediakit/
  app/                    应用源码
  .venv/                  唯一的公共运行环境
  state/data/             数据库、上传文件、下载缓存和准备记录
  state/models/           模型
  state/runtimes/         外部程序和缓存
  state/logs/             运行日志
  access-token            访问令牌，仅 root 可读
  server.env              受保护的部署配置
  installation.json       安装状态，不包含令牌
  install.log             安装日志，仅 root 可读
  install.sh              再次运行安装向导
  manage                  管理本安装实例
```

```bash
sudo /opt/open-mediakit/manage status
sudo /opt/open-mediakit/manage restart
sudo bash /opt/open-mediakit/install.sh
```

### 升级、修复和卸载

以下命令适用于本安装器管理的目录。操作前先备份安装目录和独立挂载的数据。使用自定义路径时请替换 `--prefix`。可先加 `--plan` 只读查看计划。

```bash
# 在解压后的新版本源码目录执行，包括从 0.2.0 升级
sudo bash install.sh --action upgrade --prefix /opt/open-mediakit

# 在已安装实例上重装依赖、重新注册服务并运行处理检查
sudo bash /opt/open-mediakit/install.sh --action repair --prefix /opt/open-mediakit

# 注销服务，按提示输入服务名
sudo bash /opt/open-mediakit/install.sh --action uninstall --prefix /opt/open-mediakit
```

升级使用当前解压的源码，不会自动获取最新版。修复优先使用实例已有源码。服务卸载会将配置移入安装目录下的 `disabled-*`，保留数据、令牌、模型、Python 环境、系统软件包和安装文件。执行修复可以重新注册。容器若配置过平台启动命令，卸载时请同步撤下，恢复后再启用。自动化传入 `--yes` 会跳过服务名确认。

再次执行会保留已有令牌、数据、模型和公共环境，并重新检查服务。存在排队、运行或准备中的任务时会拒绝更新，避免中断工作。不能直接用安装器覆盖另一种方式部署的同名目录；迁移旧部署时先备份并按部署文档处理。

普通 Ubuntu 云主机使用 systemd；已有 Supervisor 的容器复用它；没有服务管理器的容器生成独立 Supervisor 配置。独立 Supervisor 的容器需在云平台启动命令中配置 `supervisord -c /opt/open-mediakit/supervisord.conf`，容器重建也需要保留持久化目录。安装器无法替平台配置启动命令或保留临时磁盘。

安装检查只证明机内服务可用，**不代表云防火墙已放行**。外网打不开时：

1. 在云平台放行所选 Web TCP 端口，默认 8000。
2. 检查访问 IP、端口和 `manage status`。
3. 查看安装日志或 `state/logs/`。systemd 部署也可用 `journalctl -u open-mediakit-api`。

令牌通过终端和受保护文件交付，不放在 URL 里。对外服务仍建议配置 HTTPS；反向代理示例和手动部署说明见 [部署文档](deployment.md)。

## 验证范围

自动化测试覆盖只读计划、参数检查、运行中任务保护、服务配置生成、下载超时续传、区域源选择、证书失败和代理回退。Ubuntu GPU 容器上还验证了独立安装、重复执行、已有 CUDA PyTorch 复用和真实图片 API 处理；生成的 systemd 单元通过 `systemd-analyze verify`。普通 systemd 云主机重启、纯净无合适 Python 的自动补装路径仍应在对应目标机器验收；不把配置生成测试当作全部平台已验收。
