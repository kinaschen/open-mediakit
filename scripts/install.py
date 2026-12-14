"""Ubuntu setup wizard. Standard library only; model downloads stay in the WebUI."""
from __future__ import annotations

import argparse
import configparser
import json
import os
from pathlib import Path
import platform
import pwd
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import urllib.request

BUNDLE = Path(__file__).resolve().parents[1]
SOURCE = BUNDLE if (BUNDLE / "src").is_dir() else BUNDLE / "app"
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
    root.add_argument("--host", choices=("127.0.0.1", "0.0.0.0"), default="0.0.0.0")
    root.add_argument("--port", type=int, default=8000)
    root.add_argument("--redis-port", type=int, default=16379)
    root.add_argument("--public-url", type=url_value, help="浏览器实际访问地址，用于提示和 MCP 主机校验")
    root.add_argument("--torch", choices=("later", "cpu", "cuda"), default="later",
                      help="无现有 Torch 时，稍后按需安装/现在安装 CPU/NVIDIA 版；已有版本始终保留")
    root.add_argument("--wheel", type=Path, help="使用本地发布 wheel，减少构建依赖下载")
    root.add_argument("--service-name", default="open-mediakit")
    return root


def make_plan(args):
    import re

    args.prefix = args.prefix.expanduser().resolve()
    if not args.prefix.is_absolute() or any(c.isspace() for c in str(args.prefix)) or args.prefix == Path("/"):
        raise ValueError("安装目录须为不含空白的绝对目录，且不能为根目录")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", args.service_name):
        raise ValueError("服务名称仅支持小写英文、数字和短横线")
    if not 1 <= args.port <= 65535 or not 1024 <= args.redis_port <= 65535 or args.port == args.redis_port:
        raise ValueError("端口设置无效；Redis 端口须为 1024–65535 且不同于 Web 端口")
    if args.wheel and (not args.wheel.is_file() or not args.wheel.name.startswith("open_mediakit-") or args.wheel.suffix != ".whl"):
        raise ValueError("请提供本地 open_mediakit 发布 wheel 文件")
    candidates = python_candidates(args.prefix, args.python)
    if args.python and not candidates:
        raise ValueError("所选 Python 无法运行，或不是 3.11–3.14")
    selected = candidates[0] if candidates else None
    return {"prefix": str(args.prefix), "python": selected, "manager": service_manager(args.manager),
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
        import sqlite3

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
        with tempfile.TemporaryDirectory(prefix="app-next-", dir=self.root) as work:
            staging = Path(work) / "app"
            staging.mkdir()
            for name in ("pyproject.toml", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md", "src", "skills", "licenses"):
                origin = SOURCE / name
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
                self.run(["supervisorctl", "update"])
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
        base = f"http://127.0.0.1:{self.args.port}"
        for _ in range(40):
            try:
                with urllib.request.urlopen(base + "/health", timeout=2) as response:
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
        self.run([self.python, "-c", script], env={"PYTHONPATH": str(self.root / "app/src")})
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
        if not previous:
            for port in [self.args.port, *([self.args.redis_port] if self.args.mode == "redis" else [])]:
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
            if previous and (self.root / "manage").exists():
                self.run([self.root / "manage", "stop"])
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
        print("访问页面：" + (self.args.public_url or f"http://服务器公网IP:{self.args.port}"))
        print("访问令牌：" + self.token)
        print("令牌保存位置：" + str(self.root / "access-token"))
        print(f"如公网打不开，请在云防火墙放行 TCP {self.args.port}；安装器不会修改云安全组。")
        print("服务管理：sudo " + str(self.root / "manage") + " status|start|stop|restart")
        print("再次检查或修复：sudo bash " + str(self.root / "install.sh"))
        if self.plan["manager"] == "standalone":
            print("容器使用独立 Supervisor；容器重启时请由平台启动 supervisord -c " + str(self.root / "supervisord.conf"))
        print("接着在网页「模型与环境」按需准备功能；此次未下载任何模型。")


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    args = parser().parse_args(arguments)
    try:
        if not args.plan:
            args.prefix = Path(prompt("安装目录", args.prefix, yes=args.yes))
        previous = read_json(args.prefix.expanduser() / "installation.json")
        if previous:
            for field in ("port", "mode", "manager", "public_url", "host", "redis_port", "service_name", "network", "index_url"):
                flag = "--" + field.replace("_", "-")
                if flag not in arguments and not any(item.startswith(flag + "=") for item in arguments) and previous.get(field) is not None:
                    if field == "index_url" and any(item == "--network" or item.startswith("--network=") for item in arguments):
                        continue
                    setattr(args, field, previous[field])
        if not args.plan:
            args.network = prompt("网络区域 auto=测速 / china=国内 / global=国际", args.network, yes=args.yes)
            if args.network not in {"auto", "china", "global"}:
                raise ValueError("网络区域只能是 auto、china 或 global")
            args.mode = prompt("运行方式 local=单进程 / redis=API 与 worker 分开", args.mode, yes=args.yes)
            if args.mode not in {"local", "redis"}:
                raise ValueError("运行方式只能是 local 或 redis")
            args.port = int(prompt("Web 端口", args.port, yes=args.yes))
            if not args.yes and not args.public_url:
                value = input("公网 IP 或完整访问地址（留空则仅本机访问）：").strip()
                if value:
                    args.public_url = url_value(value if "://" in value else f"http://{value}:{args.port}")
                else:
                    args.host = "127.0.0.1"
        plan = make_plan(args)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        if args.plan:
            return 0
        if not args.yes and prompt("按以上计划安装？y/n", "y", yes=False).lower() != "y":
            print("已取消，未开始安装。")
            return 0
        Installer(args, plan).apply()
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("安装未完成：" + str(error), file=sys.stderr)
        print("修复原因后可再次执行相同安装命令；数据、模型、令牌和公共环境会保留。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
