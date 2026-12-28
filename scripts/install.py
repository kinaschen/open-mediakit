"""Ubuntu setup wizard. Standard library only; model downloads stay in the WebUI."""
from __future__ import annotations

import argparse
import configparser
import errno
import ipaddress
import json
import os
from pathlib import Path
import platform
import pwd
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import urllib.request

BUNDLE = Path(__file__).resolve().parents[1]
SOURCE = BUNDLE if (BUNDLE / "src").is_dir() else BUNDLE / "app"
if "--plan" in sys.argv:
    sys.dont_write_bytecode = True
sys.path.insert(0, str(SOURCE / "src"))
from open_mediakit.network import choose_source, package_sources, source_error, PYPI, TUNA, USTC, TORCH, SJTU_TORCH  # noqa: E402

PROBE = """import sys,json,importlib.metadata as m
versions={}
for name in ('torch','torchaudio','torchvision'):
 try: versions[name]=m.version(name)
 except m.PackageNotFoundError: pass
print(json.dumps(dict(version=list(sys.version_info[:3]),executable=sys.executable,
 prefix=sys.prefix,base_prefix=sys.base_prefix,packages=versions,
 site_paths=[p for p in sys.path if p.endswith(('site-packages','dist-packages'))])))
"""


def read_json(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def probe_python(path):
    try:
        result = subprocess.run([str(path), "-c", PROBE], capture_output=True, text=True, timeout=15)
        info = json.loads(result.stdout) if result.returncode == 0 else None
        return info if info and (3, 11) <= tuple(info["version"][:2]) < (3, 15) else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def python_candidates(prefix, explicit=None):
    paths = [explicit] if explicit else [prefix / ".venv/bin/python", sys.executable,
        shutil.which("python"), shutil.which("python3"), "/usr/bin/python3"]
    if not explicit:
        for root in (Path("/usr/local/miniconda3/envs"), Path("/opt/conda/envs")):
            paths.extend(root.glob("*/bin/python"))
    found = []
    for path in dict.fromkeys(str(path) for path in paths if path):
        info = probe_python(path)
        if info:
            found.append(info)
    # Prefer this installation's environment, then reuse a preinstalled Torch.
    installed = str(prefix / ".venv/bin/python")
    return sorted(found, key=lambda item: (item["executable"] != installed,
                  "torch" not in item["packages"]))


def service_manager(requested="auto"):
    if requested != "auto":
        return requested
    if Path("/run/systemd/system").is_dir() and shutil.which("systemctl"):
        return "systemd"
    config = Path("/etc/supervisor/supervisord.conf")
    if shutil.which("supervisorctl") and config.is_file():
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(config)
        if "/etc/supervisor/conf.d/" in parser.get("include", "files", fallback=""):
            result = subprocess.run(["supervisorctl", "pid"], capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                return "supervisor"
    return "standalone"


def url_value(value):
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("访问地址应为 http(s)://主机:端口，不含路径、令牌或账号密码")
    if parsed.port == 0 or any(ch.isspace() for ch in value):
        raise ValueError("访问地址或端口无效")
    return value.rstrip("/")


def https_value(value):
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or any(c.isspace() for c in value):
        raise ValueError("软件源必须是无账号密码的 HTTPS 地址")
    return value.rstrip("/")


def prompt(label, default, *, yes):
    if yes:
        return str(default)
    return input(f"{label} [{default}]：").strip() or str(default)


def parser():
    root = argparse.ArgumentParser(description="Open MediaKit Ubuntu 安装向导（不自动下载模型）")
    root.add_argument("--plan", action="store_true", help="只显示计划，不安装、不联网、不写文件")
    root.add_argument("--action", choices=("quick", "custom", "repair", "upgrade", "uninstall"),
                      help="快速安装、自定义、修复、从新源码升级、卸载服务并保留数据")
    root.add_argument("--access", choices=("local", "lan", "cloud"), help="本机、局域网或云服务器")
    root.add_argument("--yes", action="store_true", help="接受所选软件安装计划；不包含模型下载")
    root.add_argument("--prefix", type=Path, default=BUNDLE if (BUNDLE / "installation.json").is_file() else Path("/opt/open-mediakit"))
    root.add_argument("--python", help="复用已有 Python 3.11–3.14，例如 GPU 镜像的 Conda Python")
    root.add_argument("--network", choices=("auto", "china", "global"), default="auto")
    root.add_argument("--index-url", type=https_value, help="自定义 Python HTTPS 软件源")
    root.add_argument("--torch-index-url", type=https_value, help="自定义 PyTorch 专用 HTTPS 源")
    root.add_argument("--github-proxy", type=https_value, help="可信 GitHub 下载代理前缀")
    root.add_argument("--python-mirror", type=https_value, help="uv Python 运行时下载镜像前缀")
    root.add_argument("--mode", choices=("local", "redis"), default="local")
    root.add_argument("--manager", choices=("auto", "systemd", "supervisor", "standalone"), default="auto")
    root.add_argument("--host", default="0.0.0.0", help="监听地址，默认由访问方式决定")
    root.add_argument("--port", type=int, default=8000)
    root.add_argument("--redis-port", type=int, default=16379)
    root.add_argument("--public-url", type=url_value, help="浏览器实际访问地址，用于提示和 MCP 主机校验")
    root.add_argument("--torch", choices=("later", "cpu", "cuda"), default="later",
                      help="无现有 Torch 时，稍后按需安装/现在安装 CPU/NVIDIA 版；已有版本始终保留")
    root.add_argument("--wheel", type=Path, help="使用本地发布 wheel，减少构建依赖下载")
    root.add_argument("--service-name", default="open-mediakit")
    return root


def make_plan(args):
    args.prefix = args.prefix.expanduser().resolve()
    if not args.prefix.is_absolute() or any(c.isspace() for c in str(args.prefix)) or args.prefix == Path("/"):
        raise ValueError("安装目录须为不含空白的绝对目录，且不能为根目录")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", args.service_name):
        raise ValueError("服务名称仅支持小写英文、数字和短横线")
    if not 1 <= args.port <= 65535 or not 1024 <= args.redis_port <= 65535 or args.port == args.redis_port:
        raise ValueError("端口设置无效；Redis 端口须为 1024–65535 且不同于 Web 端口")
    if args.host not in ("127.0.0.1", "0.0.0.0"):
        if args.access != "lan" or not private_ip(args.host):
            raise ValueError("局域网监听地址须为本机的内网 IPv4 地址")
    if args.wheel and (not args.wheel.is_file() or not args.wheel.name.startswith("open_mediakit-") or args.wheel.suffix != ".whl"):
        raise ValueError("请提供本地 open_mediakit 发布 wheel 文件")
    candidates = python_candidates(args.prefix, args.python)
    if args.python and not candidates:
        raise ValueError("所选 Python 无法运行，或不是 3.11–3.14")
    selected = candidates[0] if candidates else None
    return {"action": args.action, "access": args.access, "prefix": str(args.prefix), "python": selected, "manager": service_manager(args.manager),
            "network": args.network, "mode": args.mode, "port": args.port,
            "host": args.host, "redis_port": args.redis_port, "service_name": args.service_name,
            "public_url": args.public_url, "torch": args.torch, "index_url": args.index_url,
            "model_downloads": False}


class Installer:
    def __init__(self, args, plan):
        self.args, self.plan = args, plan
        self.root = args.prefix
        self.state = self.root / "state"
        self.account = "mediakit"
        self.log = None
        self.step = "开始"

    def run(self, command, *, service_user=False, capture=False, env=None):
        command = [str(value) for value in command]
        if service_user:
            command = ["runuser", "-u", self.account, "--", *command]
        self.step = " ".join(command[:6])
        environment = {**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_DEFAULT_TIMEOUT": "60",
                       "PIP_RETRIES": "3", "PIP_INDEX_URL": self.index,
                       "PIP_CACHE_DIR": str(self.state / "cache/pip"), **(env or {})}
        if capture:
            return subprocess.check_output(command, text=True, env=environment).strip()
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace", env=environment) as process:
            for line in process.stdout:
                self.log.write(line)
                self.log.flush()
                if line.lstrip().startswith(("Downloading ", "Collecting ", "Successfully ", "Fetched ", "INSTALL_CHECK_OK")):
                    print(line.strip()[:220], flush=True)
            code = process.wait()
        if code:
            raise RuntimeError(f"步骤未完成：{self.step}；日志：{self.root / 'install.log'}")

    def write(self, path, content, mode=0o640, *, service=False):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".next")
        temporary.write_text(content, encoding="utf-8")
        temporary.chmod(mode)
        if service:
            os.chown(temporary, 0, pwd.getpwnam(self.account).pw_gid)
        temporary.replace(path)

    def assert_idle(self):
        database = self.state / "data/state.sqlite3"
        if database.is_file():
            with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as db:
                if db.execute("SELECT 1 FROM jobs WHERE status IN ('running','queued') LIMIT 1").fetchone():
                    raise ValueError("有媒体任务尚未结束，请完成后再更新；数据和模型不会删除")
        preparations = self.state / "data/preparations.json"
        if any(job["status"] in {"running", "cancelling"} for job in read_json(preparations) or []):
            raise ValueError("有依赖或模型正在准备，请完成或取消后再更新")

    def system_packages(self):
        required = []
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            required.append("ffmpeg")
        if self.plan["manager"] != "systemd" and not shutil.which("supervisord"):
            required.append("supervisor")
        if self.args.mode == "redis" and not shutil.which("redis-server"):
            required.append("redis-server")
        if not required:
            return
        print("安装系统组件：" + "、".join(required), flush=True)
        options = ["-o", "Acquire::Retries=3", "-o", "Acquire::http::Timeout=30", "-o", "Acquire::https::Timeout=30"]
        self.run(["apt-get", *options, "update"])
        self.run(["apt-get", *options, "install", "-y", "--no-install-recommends", *required],
                 env={"DEBIAN_FRONTEND": "noninteractive"})

    def runtime(self):
        selected = self.plan["python"]
        if not selected:
            print("未找到合适的 Python，准备可复用的 Python 3.12（不修改系统 Python）", flush=True)
            bootstrap = self.root / "bootstrap"
            result = subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True)
            if result.returncode:
                self.run(["apt-get", "install", "-y", "python3-pip"])
            self.run([sys.executable, "-m", "pip", "install", "--target", bootstrap,
                      "--index-url", self.index, "uv==0.13.12"])
            uv = bootstrap / "bin/uv"
            environment = {"UV_PYTHON_INSTALL_DIR": str(bootstrap / "python"),
                           "UV_PYTHON_BIN_DIR": str(bootstrap / "bin"), "UV_HTTP_TIMEOUT": "60"}
            if self.args.python_mirror:
                environment["UV_PYTHON_INSTALL_MIRROR"] = self.args.python_mirror
            self.run([uv, "python", "install", "3.12"], env=environment)
            python = self.run([uv, "python", "find", "3.12"], capture=True, env=environment)
            selected = probe_python(python)
            if not selected:
                raise ValueError("Python 3.12 准备后无法运行，请检查安装日志")
        python = selected["executable"]
        subprocess.run(["runuser", "-u", self.account, "--", python, "-c", "pass"], check=True,
                       capture_output=True)
        venv = self.root / ".venv"
        if not (venv / "bin/python").is_file():
            self.run([python, "-m", "venv", "--system-site-packages", venv])
        # A selected existing venv can contain Torch outside the base Python's
        # global packages. Reuse those read-only paths after our writable venv.
        if selected["prefix"] != selected["base_prefix"] and selected["executable"] != str(venv / "bin/python"):
            site = next(venv.glob("lib/python*/site-packages"))
            (site / "mediakit-inherited.pth").write_text("\n".join(selected["site_paths"]) + "\n")
        self.run(["chown", "-R", "mediakit:mediakit", venv])
        self.python = venv / "bin/python"
        actual = probe_python(self.python)
        self.protected = actual["packages"]
        print("公共 Python：" + str(self.python), flush=True)
        if "torch" in self.protected:
            print("复用已有 PyTorch " + self.protected["torch"] + "，保留原 CUDA 构建", flush=True)

    def application(self):
        source = self.root / "app" if self.args.action == "repair" and (self.root / "app/src").is_dir() else SOURCE
        with tempfile.TemporaryDirectory(prefix="app-next-", dir=self.root) as work:
            staging = Path(work) / "app"
            staging.mkdir()
            for name in ("pyproject.toml", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md", "src", "skills", "licenses"):
                # Older repair sources keep the notice at the root. New ones copy it with licenses/.
                if name == "THIRD_PARTY_NOTICES.md" and (source / "licenses" / name).is_file():
                    continue
                origin = source / name
                if origin.is_dir():
                    shutil.copytree(origin, staging / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
                else:
                    shutil.copyfile(origin, staging / name)
            app = self.root / "app"
            if app.exists():
                app.rename(self.root / ("app-backup-" + str(time.time_ns())))
            staging.rename(app)
        (self.root / "scripts").mkdir(exist_ok=True)
        for origin, destination in ((BUNDLE / "install.sh", self.root / "install.sh"),
                                    (Path(__file__), self.root / "scripts/install.py")):
            if source != SOURCE and destination.is_file():
                continue
            if origin.resolve() != destination.resolve():
                shutil.copyfile(origin, destination)
            destination.chmod(0o755 if destination.name.endswith(".sh") else 0o644)
        constraints = self.state / "cache/existing-torch.txt"
        constraints.write_text("".join(f"{name}=={version}\n" for name, version in self.protected.items()))
        self.run(["chown", "mediakit:mediakit", constraints])
        package = str(self.args.wheel.absolute()) if self.args.wheel else str(self.root / "app")
        if self.args.wheel:
            destination = self.root / self.args.wheel.name
            shutil.copyfile(self.args.wheel, destination)
            destination.chmod(0o644)
            package = str(destination)
        extras = "server,mcp" + (",service" if self.args.mode == "redis" else "")
        print("安装 WebUI / API / MCP" + (" 与 Redis worker" if self.args.mode == "redis" else ""), flush=True)
        sources = package_sources(self.args.network, self.index)
        for number, source in enumerate(sources):
            try:
                self.run([self.python, "-m", "pip", "install", "--no-input", "--index-url", source,
                          "--timeout", "60", "--retries", "3", "--constraint", constraints, package + f"[{extras}]"],
                         service_user=True)
                self.index = source
                break
            except RuntimeError:
                self.log.flush()
                tail = (self.root / "install.log").read_text()[-6000:]
                if number + 1 == len(sources) or not source_error(tail):
                    raise
                print("包源请求失败，保留缓存并尝试：" + sources[number + 1], flush=True)

    def configuration(self):
        token_path = self.root / "access-token"
        if not token_path.exists():
            self.write(token_path, secrets.token_urlsafe(36) + "\n", 0o600)
        token_path.chmod(0o600)
        self.token = token_path.read_text().strip()
        public = self.args.public_url or f"http://127.0.0.1:{self.args.port}"
        origin = urlsplit(public)
        hosts = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", origin.netloc, origin.hostname]
        values = {"OPEN_MEDIAKIT_API_KEY": self.token, "OPEN_MEDIAKIT_DATA_DIR": str(self.state / "data"),
                  "OPEN_MEDIAKIT_MODEL_DIR": str(self.state / "models"),
                  "OPEN_MEDIAKIT_RUNTIME_DIR": str(self.state / "runtimes"),
                  "OPEN_MEDIAKIT_QUEUE_BACKEND": self.args.mode,
                  "OPEN_MEDIAKIT_REDIS_URL": f"redis://127.0.0.1:{self.args.redis_port}/0",
                  "OPEN_MEDIAKIT_CONFIG_FILE": str(self.state / "data/settings.json"),
                  "OPEN_MEDIAKIT_MCP_ALLOWED_HOSTS": ",".join(dict.fromkeys(hosts)),
                  "OPEN_MEDIAKIT_MCP_ALLOWED_ORIGINS": public,
                  "XDG_CACHE_HOME": str(self.state / "cache"), "PIP_INDEX_URL": self.index,
                  "PIP_CACHE_DIR": str(self.state / "cache/pip"), "PYTHONUNBUFFERED": "1",
                  "OMP_NUM_THREADS": "4", "OPENBLAS_NUM_THREADS": "4"}
        self.write(self.root / "server.env", "".join(f"{key}={shlex.quote(value)}\n" for key, value in values.items()), service=True)
        settings_path = self.state / "data/settings.json"
        settings = read_json(settings_path)
        if self.args.action in ("repair", "upgrade") and not self.args.change_network:
            settings.setdefault("OPEN_MEDIAKIT_PIP_INDEX_URL", self.index)
            settings.setdefault("OPEN_MEDIAKIT_NETWORK", self.args.network)
        else:
            settings.update(OPEN_MEDIAKIT_PIP_INDEX_URL=self.index, OPEN_MEDIAKIT_NETWORK=self.args.network)
        if self.args.github_proxy is not None:
            settings["OPEN_MEDIAKIT_GITHUB_PROXY"] = self.args.github_proxy
        if self.args.torch_index_url:
            settings["OPEN_MEDIAKIT_TORCH_INDEX_URL"] = self.args.torch_index_url
        self.write(settings_path, json.dumps(settings, ensure_ascii=False, indent=2))
        os.chown(settings_path, self.uid, self.gid)
        script = f'''#!/bin/bash
set -e
set -a
source {shlex.quote(str(self.root / 'server.env'))}
set +a
export PYTHONPATH={shlex.quote(str(self.root / 'app/src'))}
cd {shlex.quote(str(self.root / 'app'))}
exec {shlex.quote(str(self.python.parent / 'mediakit'))} "$@"
'''
        self.write(self.root / "run-service", script, 0o755)
        self.write(self.root / "redis.conf", f"bind 127.0.0.1\nport {self.args.redis_port}\nprotected-mode yes\ndaemonize no\nsupervised no\ndir {self.state / 'redis'}\nsave \"\"\nappendonly yes\nappendfsync everysec\n", service=True)
        if self.args.torch != "later" and "torch" not in self.protected:
            from open_mediakit import configuration
            from open_mediakit.network import torch_build

            configuration.configure(settings_path)
            build = "cpu" if self.args.torch == "cpu" else torch_build()
            if self.args.torch == "cuda" and build == "cpu":
                raise ValueError("未检测到 NVIDIA 驱动；可以先选择 --torch later 完成基础安装")
            candidates = [TORCH + "/" + build, SJTU_TORCH + "/" + build]
            source = self.args.torch_index_url or choose_source(self.args.network,
                [url + "/torch/" for url in candidates]).removesuffix("/torch/")
            settings["OPEN_MEDIAKIT_TORCH_INDEX_URL"] = source
            self.write(settings_path, json.dumps(settings, ensure_ascii=False, indent=2))
            os.chown(settings_path, self.uid, self.gid)
            print("准备 PyTorch（不下载模型）：" + source, flush=True)
            self.run([self.python, "-m", "pip", "install", "--index-url", source, "--timeout", "60",
                      "--retries", "3", "torch>=2.2,<3"], service_user=True)

    def programs(self):
        programs = {"api": [str(self.root / "run-service"), "serve", "--mcp", "--host", self.args.host,
                            "--port", str(self.args.port), "--skip-startup-check"]}
        if self.args.mode == "redis":
            programs = {"redis": [shutil.which("redis-server"), str(self.root / "redis.conf")],
                        **programs, "worker": [str(self.root / "run-service"), "worker"]}
        return programs

    def services(self):
        manager, name = self.plan["manager"], self.args.service_name
        programs = self.programs()
        if manager == "systemd":
            for kind, command in programs.items():
                unit = f'''[Unit]
Description=Open MediaKit {kind}
After=network-online.target
[Service]
Type=simple
User=mediakit
Group=mediakit
WorkingDirectory={self.root / 'app'}
Environment=HOME={self.state}
ExecStart={shlex.join(command)}
Restart=on-failure
RestartSec=3
TimeoutStopSec=30
KillMode=control-group
[Install]
WantedBy=multi-user.target
'''
                self.write(Path("/etc/systemd/system") / f"{name}-{kind}.service", unit, 0o644)
            self.run(["systemctl", "daemon-reload"])
            self.run(["systemctl", "enable", "--now", *[f"{name}-{kind}.service" for kind in programs]])
            manage = 'exec systemctl "$1" ' + " ".join(f"{name}-{kind}.service" for kind in programs)
        else:
            parts = []
            for priority, (kind, command) in enumerate(programs.items(), 10):
                parts.append(f'''[program:{name}-{kind}]
command={shlex.join(command)}
directory={self.root / 'app'}
user=mediakit
priority={priority}
autostart=true
autorestart=true
startsecs=2
stopwaitsecs=30
stopasgroup=true
killasgroup=true
redirect_stderr=true
stdout_logfile={self.state / 'logs' / (kind + '.log')}
stdout_logfile_maxbytes=10MB
stdout_logfile_backups=3
environment=HOME="{self.state}",PATH="{self.python.parent}:/usr/local/bin:/usr/bin:/bin"
''')
            if manager == "supervisor":
                self.write(Path("/etc/supervisor/conf.d") / (name + ".conf"), "\n".join(parts), 0o644)
                self.run(["supervisorctl", "reread"])
                self.run(["supervisorctl", "update", *[f"{name}-{kind}" for kind in programs]])
                control_args = ["supervisorctl"]
                control = "supervisorctl"
            else:
                config = self.root / "supervisord.conf"
                header = f'''[unix_http_server]
file={self.state / 'supervisor.sock'}
chmod=0700
[supervisord]
logfile={self.state / 'logs/supervisor.log'}
pidfile={self.state / 'supervisor.pid'}
[rpcinterface:supervisor]
supervisor.rpcinterface_factory=supervisor.rpcinterface:make_main_rpcinterface
[supervisorctl]
serverurl=unix://{self.state / 'supervisor.sock'}
'''
                self.write(config, header + "\n" + "\n".join(parts), 0o600)
                control_args = ["supervisorctl", "-c", str(config)]
                running = subprocess.run([*control_args, "pid"], capture_output=True, text=True)
                if running.returncode == 0:
                    self.run([*control_args, "reread"])
                    self.run([*control_args, "update"])
                else:
                    self.run(["supervisord", "-c", config])
                control = "supervisorctl -c " + shlex.quote(str(config))
            for kind in programs:
                program = f"{name}-{kind}"
                status = subprocess.run([*control_args, "status", program], capture_output=True, text=True)
                if not any(state in status.stdout for state in ("RUNNING", "STARTING")):
                    self.run([*control_args, "start", program])
            manage = f'exec {control} "$1" ' + " ".join(f"{name}-{kind}" for kind in programs)
        self.write(self.root / "manage", '#!/bin/bash\nset -e\n' + manage + '\n', 0o755)

    def verify(self):
        print("验证启动、认证、上传、图片处理及下载……", flush=True)
        base = local_endpoint(self.args)
        for _ in range(40):
            try:
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(base + "/health", timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("服务尚未成功监听，请查看日志和端口占用；不代表公网防火墙已放行")
        script = f'''from pathlib import Path
import tempfile
from PIL import Image
from open_mediakit.client import Client
api=Client({base!r},Path({str(self.root / 'access-token')!r}).read_text().strip())
with tempfile.TemporaryDirectory() as work:
 source=Path(work)/'install-check.png'
 Image.new('RGB',(32,24),'steelblue').save(source)
 uploaded=api.upload(source)
 job=api.submit('image.compress',{{'image':uploaded['id']}},{{'scale':0.5}})
 result=api.wait(job['id'],timeout=30,interval=0.25)
 assert result['status']=='succeeded',result
 output=Path(work)/'result.png'
 api.download(result['artifacts'][0]['id'],output)
 assert Image.open(output).size==(16,12)
print('INSTALL_CHECK_OK')
'''
        self.run([self.python, "-c", script], env={"PYTHONPATH": str(self.root / "app/src"), "no_proxy": "*"})
        check_torch = '''import importlib.util,json
result={'installed':False,'device':'cpu'}
if importlib.util.find_spec('torch'):
 try:
  import torch
  result.update(installed=True,version=torch.__version__)
  if torch.cuda.is_available():
   assert torch.ones(2,device='cuda').sum().item()==2
   result['device']='cuda'
 except Exception as error: result['error']=str(error)
print(json.dumps(result))
'''
        result = self.run([self.python, "-c", check_torch], capture=True, service_user=True)
        torch = json.loads(result.splitlines()[-1])
        if self.args.torch == "cuda" and (torch.get("error") or torch["device"] != "cuda"):
            raise ValueError("基础服务正常，但 NVIDIA 推理检查未通过：" + str(torch.get("error", "CUDA 不可用")))
        print("推理环境：" + ("PyTorch " + torch.get("version", "") + " / " + torch["device"].upper()
              if torch["installed"] and not torch.get("error") else "基础处理可用；模型依赖需在网页按需准备或修复"), flush=True)

    def stop_existing(self):
        manager = self.plan["manager"]
        if manager == "systemd":
            self.run([self.root / "manage", "stop"])
            return
        control = ["supervisorctl"]
        if manager == "standalone":
            control.extend(["-c", str(self.root / "supervisord.conf")])
            if not (self.state / "supervisor.sock").exists():
                return
        for kind in reversed(self.programs()):
            program = f"{self.args.service_name}-{kind}"
            status = subprocess.run([*control, "status", program], capture_output=True, text=True)
            fields = status.stdout.split()
            if len(fields) < 2 or fields[0] != program:
                raise ValueError(f"无法确认 {program} 状态，请先检查 Supervisor")
            if fields[1] not in {"STOPPED", "EXITED", "FATAL"}:
                self.run([*control, "stop", program])

    def apply(self):
        if platform.system() != "Linux" or not Path("/etc/os-release").is_file():
            raise ValueError("第一版自动安装面向 Ubuntu/Linux；可用 --plan 只查看计划")
        distribution = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
        if distribution.get("ID", "").strip('"') != "ubuntu":
            raise ValueError("自动系统组件安装目前只支持 Ubuntu；其他 Linux 请按部署文档手动安装")
        if int(distribution.get("VERSION_ID", "0").strip('"').split(".")[0]) < 22:
            raise ValueError("第一版安装器要求 Ubuntu 22.04 或更新版本")
        if os.geteuid() != 0:
            raise ValueError("注册服务和安装系统组件需要 root，请执行 sudo bash install.sh")
        if self.args.host == "0.0.0.0" and not self.args.public_url:
            raise ValueError("对外部署需要 --public-url http://服务器IP:端口，以生成正确的访问提示和 MCP 主机校验；仅本机使用可选 --host 127.0.0.1")
        self.assert_idle()
        manifest = self.root / "installation.json"
        previous = read_json(manifest)
        if previous and (previous["mode"] != self.args.mode or previous["manager"] != self.plan["manager"]):
            raise ValueError("已有安装的队列模式或服务管理方式不同；请使用原配置，或选择独立的新目录安装")
        if not previous and any((self.root / name).exists() for name in ("current", "server.env", ".venv")):
            raise ValueError("该目录已有非本安装器管理的部署，请换一个 --prefix；不会覆盖现有服务")
        if not previous or previous.get("status") == "uninstalled":
            name = self.args.service_name
            if self.plan["manager"] == "systemd":
                targets = [Path("/etc/systemd/system") / f"{name}-{kind}.service" for kind in self.programs()]
            elif self.plan["manager"] == "supervisor":
                targets = [Path("/etc/supervisor/conf.d") / (name + ".conf")]
            else:
                targets = [self.root / "supervisord.conf"]
            if any(target.exists() or target.is_symlink() for target in targets):
                raise ValueError("服务名称或配置已被占用，请检查 --service-name 和安装目录")
        if not previous or previous.get("status") == "uninstalled" or self.args.port != previous.get("port"):
            for port in [self.args.port, *([self.args.redis_port] if self.args.mode == "redis" and previous.get("status") != "ready" else [])]:
                with socket.socket() as listener:
                    listener.bind((self.args.host if port == self.args.port else "127.0.0.1", port))
        self.index = self.args.index_url or choose_source(self.args.network,
            [url + "/pip/" for url in (PYPI, TUNA, USTC)]).removesuffix("/pip/")
        self.plan["index_url"] = self.index
        print("Python 软件源：" + self.index, flush=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o755)
        log_path = self.root / "install.log"
        self.log = log_path.open("a", encoding="utf-8")
        log_path.chmod(0o600)
        try:
            if previous and previous.get("status") != "uninstalled" and (self.root / "manage").exists():
                self.stop_existing()
            try:
                account = pwd.getpwnam(self.account)
            except KeyError:
                self.run(["useradd", "--system", "--user-group", "--home-dir", self.state,
                          "--shell", "/usr/sbin/nologin", self.account])
                account = pwd.getpwnam(self.account)
            self.uid, self.gid = account.pw_uid, account.pw_gid
            for path in [self.state, *[self.state / name for name in ("data", "models", "runtimes", "cache", "redis", "logs")]]:
                path.mkdir(parents=True, exist_ok=True)
                os.chown(path, self.uid, self.gid)
                path.chmod(0o750)
            self.write(manifest, json.dumps({**self.plan, "status": "installing"}), 0o600)
            self.system_packages()
            self.runtime()
            self.application()
            self.plan["index_url"] = self.index
            self.configuration()
            self.services()
            self.verify()
            self.write(manifest, json.dumps({**self.plan, "status": "ready", "updated": time.time()}), 0o600)
        except BaseException:
            self.write(manifest, json.dumps({**self.plan, "status": "incomplete", "step": self.step}), 0o600)
            raise
        finally:
            self.log.close()
        print("\n安装和机内处理验证通过。")
        print_access(self.args)
        print("访问令牌：" + self.token)
        print("令牌保存位置：" + str(self.root / "access-token"))

        print("服务管理：sudo " + str(self.root / "manage") + " status|start|stop|restart")
        print("管理本实例：sudo bash " + shlex.quote(str(self.root / "install.sh")))
        if self.plan["manager"] == "standalone":
            print("容器使用独立 Supervisor；容器重启时请由平台启动 supervisord -c " + str(self.root / "supervisord.conf"))
        print("接着在网页「模型与环境」按需准备功能；此次未下载任何模型。")


def private_ip(value):
    address = ipaddress.IPv4Address(value)
    return any(address in ipaddress.ip_network(net) for net in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def local_endpoint(args):
    host = "127.0.0.1" if args.host == "0.0.0.0" else args.host
    return f"http://{host}:{args.port}"


def print_access(args):
    print("访问页面：" + (args.public_url or local_endpoint(args)))
    if args.access == "lan":
        print("仅监听指定内网地址。请限制来源为可信设备，勿将端口映射到公网。")
    elif args.host == "127.0.0.1":
        print("服务仅监听本机，无需开放公网端口。")
    else:
        print("服务监听所有网卡。请限制访问来源，远程使用建议配置 HTTPS。")


def configure_access(args, explicit_host=False):
    if args.access == "local":
        if args.public_url or (explicit_host and args.host != "127.0.0.1"):
            raise ValueError("本机模式不能指定对外地址")
        args.host = "127.0.0.1"
    elif args.access in ("lan", "cloud"):
        if not args.public_url:
            if args.yes or args.plan:
                raise ValueError("请通过 --public-url 提供访问地址")
            label = "本机的局域网 IPv4" if args.access == "lan" else "服务器 IP 或完整访问地址"
            value = input(label + "：").strip()
            args.public_url = url_value(value if "://" in value else f"http://{value}:{args.port}")
        if args.access == "lan":
            url = urlsplit(args.public_url)
            if (not private_ip(url.hostname) or url.scheme != "http"
                    or (url.port or 80) != args.port or (explicit_host and args.host != url.hostname)):
                raise ValueError("局域网直连请使用 http://内网IPv4:Web端口，反向代理请选择自定义部署")
            args.host = url.hostname
        elif not explicit_host:
            args.host = "0.0.0.0"


def available_port(host, start, reserved):
    for port in range(start, min(65536, start + 100)):
        if port == reserved:
            continue
        with socket.socket() as listener:
            try:
                listener.bind((host, port))
                return port
            except OSError as error:
                if error.errno != errno.EADDRINUSE:
                    raise ValueError("无法监听此地址，请确认地址属于当前设备") from error
    raise ValueError("未找到空闲端口，请用 --port 指定")


def gpu_summary():
    executable = shutil.which("nvidia-smi")
    if executable:
        try:
            info = subprocess.run([executable, "--query-gpu=name,driver_version",
                                   "--format=csv,noheader"], capture_output=True, text=True, timeout=4)
            if info.returncode == 0 and info.stdout.strip():
                return " / ".join(info.stdout.splitlines())
        except (OSError, subprocess.TimeoutExpired):
            pass
    return "未检测到可用的 NVIDIA 驱动信息，基础处理可用 CPU"


def display_plan(plan):
    runtime = plan["python"] or {}
    print("\nOpen MediaKit · " + ACTIONS[plan["action"]])
    print("安装目录  ", plan["prefix"])
    print("系统平台  ", platform.system(), platform.machine())
    print("Python    ", runtime.get("executable", "将准备 Python 3.12"), ".".join(map(str, runtime.get("version", []))))
    print("显卡与驱动", gpu_summary())
    print("PyTorch   ", runtime.get("packages", {}).get("torch") or
          {"later": "按需准备", "cpu": "安装 CPU 版", "cuda": "安装 NVIDIA 版"}[plan["torch"]])
    print("视频工具  ", "已检测到 FFmpeg 和 FFprobe" if all(shutil.which(x) for x in ("ffmpeg", "ffprobe")) else "将安装 FFmpeg")
    volume = Path(plan["prefix"])
    while not volume.exists():
        volume = volume.parent
    print("可用空间  ", round(shutil.disk_usage(volume).free / 2**30, 1), "GiB")
    print("服务管理  ", plan["manager"], "·", "独立 worker" if plan["mode"] == "redis" else "单进程")
    print("下载区域  ", plan["network"], "· 不下载模型")
    print("监听地址  ", plan["host"], "端口", plan["port"])


ACTIONS = {"quick": "快速安装", "custom": "自定义安装", "repair": "检查与修复",
           "upgrade": "从当前源码升级", "uninstall": "卸载服务（保留数据、模型、环境与安装文件）"}


def menu(options, default):
    for index, label in enumerate(options.values(), 1):
        print(f"  {index}. {label}")
    choice = prompt("请选择", list(options).index(default) + 1, yes=False)
    if not choice.isdecimal() or not 1 <= int(choice) <= len(options):
        raise ValueError("请选择列表中的编号")
    return list(options)[int(choice) - 1]


def uninstall(app, previous):
    """Unregister only services owned by this prefix. Keep all user files."""
    if platform.system() != "Linux" or os.geteuid() != 0:
        raise ValueError("请在 Ubuntu 使用 sudo 卸载服务")
    app.assert_idle()
    root = app.root
    name = previous["service_name"]
    kinds = ["api", "worker", "redis"] if previous["mode"] == "redis" else ["api"]
    manager = previous["manager"]
    archive = root / ("disabled-" + str(time.time_ns()))
    if manager == "systemd":
        files = [Path("/etc/systemd/system") / f"{name}-{kind}.service" for kind in kinds]
    elif manager == "supervisor":
        files = [Path("/etc/supervisor/conf.d") / (name + ".conf")]
    elif manager == "standalone":
        files = [root / "supervisord.conf"]
    else:
        raise ValueError("无法识别服务管理器")
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise ValueError("服务配置不存在或为链接，请先核实：" + str(path))
        lines = path.read_text().splitlines()
        marker = ("WorkingDirectory=" if manager == "systemd" else "directory=") + str(root / "app")
        if marker not in lines:
            raise ValueError("服务配置不属于当前目录，已停止卸载")
    archive.mkdir(mode=0o700)
    if manager == "systemd":
        subprocess.run(["systemctl", "disable", "--now", *[p.name for p in files]], check=True)
    elif manager == "standalone" and (app.state / "supervisor.sock").exists():
        subprocess.run(["supervisorctl", "-c", str(files[0]), "shutdown"], check=True)
    for path in files:
        shutil.move(str(path), str(archive / path.name))
    if manager == "systemd":
        subprocess.run(["systemctl", "daemon-reload"], check=True)
    elif manager == "supervisor":
        subprocess.run(["supervisorctl", "reread"], check=True)
        subprocess.run(["supervisorctl", "update", *[f"{name}-{kind}" for kind in kinds]], check=True)
    app.write(root / "installation.json", json.dumps({**previous, "status": "uninstalled"}), 0o600)
    print("服务已卸载，配置已归档至", archive)
    print("数据、模型、令牌和运行环境均保留。可用修复重新注册服务。")


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    args = parser().parse_args(arguments)
    try:
        interactive = not (args.yes or args.plan)

        def supplied(field):
            flag = "--" + field.replace("_", "-")
            return any(item == flag or item.startswith(flag + "=") for item in arguments)

        args.change_network = supplied("network") or supplied("index_url")
        if not args.action:
            if interactive:
                print("Open MediaKit · 安装与管理")
                args.action = menu(ACTIONS, "repair" if (args.prefix / "installation.json").exists() else "quick")
            else:
                args.action = "custom"
        if interactive and args.action != "quick" and not supplied("prefix"):
            args.prefix = Path(prompt("安装目录", args.prefix, yes=False))
        args.prefix = args.prefix.expanduser().resolve()
        previous = read_json(args.prefix / "installation.json")
        maintenance = args.action in ("repair", "upgrade", "uninstall")
        if maintenance and (not isinstance(previous, dict) or previous.get("prefix") != str(args.prefix)):
            raise ValueError("此目录没有匹配的安装记录，请检查 --prefix")
        if previous and not isinstance(previous, dict):
            raise ValueError("安装记录格式错误，请从备份恢复")
        if maintenance and not {"service_name", "mode", "manager", "host", "port"} <= previous.keys():
            raise ValueError("安装记录不完整，请从备份恢复")
        if previous:
            for field in ("port", "mode", "manager", "public_url", "host", "redis_port", "service_name", "network", "index_url", "access"):
                if supplied(field) or previous.get(field) is None:
                    continue
                if field == "index_url" and supplied("network"):
                    continue
                if field == "access" and (supplied("host") or supplied("public_url")):
                    continue
                if field in ("host", "public_url") and supplied("access"):
                    continue
                setattr(args, field, previous[field])
            if previous.get("service_name", args.service_name) != args.service_name:
                raise ValueError("已有实例不能更改服务名称")
        if args.action == "uninstall":
            if previous.get("status") == "uninstalled" and not args.plan:
                print("该服务已卸载。")
                return 0
            if any(supplied(k) for k in ("manager", "mode", "host", "port", "public_url", "access")):
                raise ValueError("卸载仅使用已有实例配置，请只指定 --prefix")
            if not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", previous["service_name"]):
                raise ValueError("无效的服务名")
            if args.plan:
                print(json.dumps({"action": "uninstall", "prefix": str(args.prefix), "keep_data": True}))
                return 0
            print(f"将停止并注销 {args.prefix} 的服务，保留全部安装文件和数据。")
            if not args.yes and input(f"输入服务名 {args.service_name} 确认卸载：").strip() != args.service_name:
                print("已取消。")
                return 0
            uninstall(Installer(args, previous), previous)
            return 0
        if args.action == "repair" and args.wheel:
            raise ValueError("修复使用已安装源码，请勿指定 --wheel")
        if args.action == "upgrade" and BUNDLE == args.prefix:
            raise ValueError("请在新版源码目录执行 install.sh --action upgrade --prefix 原安装目录")
        if interactive and args.action == "custom":
            old_network = args.network
            args.network = prompt("下载区域 auto=自动 / china=国内 / global=国际", args.network, yes=False)
            if old_network != args.network and not supplied("index_url"):
                args.index_url = None
            args.mode = prompt("运行方式 local=单进程 / redis=独立 worker", args.mode, yes=False)
            args.port = int(prompt("Web 端口", args.port, yes=False))
            if args.network not in {"auto", "china", "global"} or args.mode not in {"local", "redis"}:
                raise ValueError("无效的下载区域或运行方式")
        if not args.access and not previous and not args.public_url and not supplied("host"):
            if interactive:
                args.access = menu({"local": "仅本机使用", "lan": "局域网共享", "cloud": "云服务器"}, "local")
            else:
                args.access = "local"
        configure_access(args, supplied("host"))
        if (args.action == "quick" and not previous and interactive and not supplied("port")
                and not supplied("public_url") and args.access in ("local", "lan")):
            args.port = available_port(args.host, args.port, args.redis_port)
            if args.access == "lan":
                args.public_url = local_endpoint(args)
        plan = make_plan(args)
        if args.plan:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        display_plan(plan)
        print_access(args)
        if not args.yes and prompt("按以上计划执行？y/n", "y", yes=False).lower() != "y":
            print("已取消，未开始安装。")
            return 0
        Installer(args, plan).apply()
        return 0
    except (EOFError, KeyboardInterrupt):
        print("已中止，请检查安装状态。", file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as error:
        print("操作未完成：" + str(error), file=sys.stderr)
        if args.action != "uninstall":
            print("修复原因后可再次执行相同安装命令；数据、模型、令牌和公共环境会保留。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
