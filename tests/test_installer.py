"""Installer plans are read-only; service rendering never touches the host."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

spec = importlib.util.spec_from_file_location("mediakit_installer", Path(__file__).resolve().parents[1] / "scripts/install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def test_plan_never_installs_downloads_or_writes(tmp_path, monkeypatch, capsys):
    prefix = tmp_path / "installation"
    monkeypatch.setattr(installer, "python_candidates", lambda *args: [])
    monkeypatch.setattr(installer, "choose_source", lambda *args: pytest.fail("plan attempted network"))
    monkeypatch.setattr(installer.Installer, "apply", lambda *args: pytest.fail("plan attempted install"))
    assert installer.main(["--plan", "--prefix", str(prefix), "--manager", "standalone"]) == 0
    assert not prefix.exists()
    assert json.loads(capsys.readouterr().out)["model_downloads"] is False


def test_python_selection_keeps_existing_torch_and_venv_entrypoint(tmp_path, monkeypatch):
    base = {"version": [3, 12, 0], "packages": {}}
    paths = {str(tmp_path / ".venv/bin/python"): {**base, "executable": str(tmp_path / ".venv/bin/python")},
             sys.executable: {**base, "executable": sys.executable, "packages": {"torch": "2.13.0+cu132"}}}
    monkeypatch.setattr(installer, "probe_python", lambda path: paths.get(str(path)))
    monkeypatch.setattr(installer.shutil, "which", lambda name: None)
    # An owned installation's Python always wins on repeated installs.
    assert installer.python_candidates(tmp_path)[0]["executable"] == str(tmp_path / ".venv/bin/python")
    paths.pop(str(tmp_path / ".venv/bin/python"))
    assert installer.python_candidates(tmp_path)[0]["packages"]["torch"] == "2.13.0+cu132"


@pytest.mark.parametrize("minor,supported", [(10, False), (11, True), (12, True),
                                          (13, True), (14, True), (15, False)])
def test_python_probe_accepts_supported_interpreters(monkeypatch, minor, supported):
    info = {"version": [3, minor, 0], "executable": "/usr/bin/python3", "packages": {}}
    monkeypatch.setattr(installer.subprocess, "run", lambda command, **kwargs:
                        subprocess.CompletedProcess(command, 0, json.dumps(info), ""))
    assert installer.probe_python("/usr/bin/python3") == (info if supported else None)


def test_repeat_plan_retains_existing_private_listener_and_queue_mode(tmp_path, monkeypatch, capsys):
    record = tmp_path / "installation.json"
    payload = json.dumps({"mode": "redis", "host": "127.0.0.1", "manager": "standalone", "port": 18081})
    record.write_text(payload)
    monkeypatch.setattr(installer, "python_candidates", lambda *args: [])
    assert installer.main(["--plan", "--prefix", str(tmp_path)]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert (plan["host"], plan["mode"], plan["port"]) == ("127.0.0.1", "redis", 18081)
    assert record.read_text() == payload


@pytest.mark.parametrize("option,value", [("--port", "0"), ("--redis-port", "80"),
    ("--service-name", "bad name"), ("--prefix", "/tmp/bad directory"), ("--prefix", "/../")])
def test_invalid_installation_settings_fail_before_actions(option, value, monkeypatch):
    monkeypatch.setattr(installer, "python_candidates", lambda *args: [])
    with pytest.raises(ValueError):
        installer.make_plan(installer.parser().parse_args([option, value]))


def test_update_refuses_active_media_without_changing_files(tmp_path):
    args = installer.parser().parse_args(["--prefix", str(tmp_path)])
    app = installer.Installer(args, {"manager": "standalone"})
    directory = app.state / "data"
    directory.mkdir(parents=True)
    with sqlite3.connect(directory / "state.sqlite3") as db:
        db.execute("CREATE TABLE jobs(status TEXT)")
        db.execute("INSERT INTO jobs VALUES ('running')")
    with pytest.raises(ValueError, match="任务尚未结束"):
        app.assert_idle()
    assert not (tmp_path / "server.env").exists()


@pytest.mark.parametrize("manager", ["systemd", "supervisor", "standalone"])
def test_service_configs_use_unprivileged_account_and_private_redis(tmp_path, monkeypatch, manager):
    args = installer.parser().parse_args(["--prefix", str(tmp_path), "--mode", "redis"])
    app = installer.Installer(args, {"manager": manager})
    app.python = tmp_path / ".venv/bin/python"
    written, commands = {}, []
    app.write = lambda path, content, *args, **kwargs: written.update({str(path): content})
    app.run = lambda command, **kwargs: commands.append([str(part) for part in command])
    monkeypatch.setattr(installer.subprocess, "run", lambda command, **kwargs:
                        subprocess.CompletedProcess(command, 0, "RUNNING", ""))
    monkeypatch.setattr(installer.shutil, "which", lambda name: "/usr/bin/" + name)
    app.services()
    config = "\n".join(written.values())
    assert "User=mediakit" in config if manager == "systemd" else "user=mediakit" in config
    assert "run-service serve --mcp" in config
    assert str(tmp_path / "redis.conf") in config
    assert str(tmp_path / "manage") in written
    assert not any("shutdown" in command or "killall" in command for command in commands)
    if manager == "standalone":
        assert not any(command[0] == "supervisord" for command in commands), "running daemon was started twice"


def test_source_url_rejects_credentials_and_plaintext_package_mirrors():
    for value in ("http://mirror.invalid/simple", "https://name:secret@mirror.invalid/simple"):
        with pytest.raises(ValueError):
            installer.https_value(value)
    assert installer.url_value("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"


@pytest.mark.parametrize("access,url,host", [
    ("local", None, "127.0.0.1"),
    ("lan", "http://192.168.1.22:8000", "192.168.1.22"),
    ("cloud", "https://media.example.com", "0.0.0.0"),
])
def test_access_plan_never_binds_or_downloads(tmp_path, monkeypatch, capsys, access, url, host):
    monkeypatch.setattr(installer, "python_candidates", lambda *args: [])
    monkeypatch.setattr(installer, "available_port", lambda *args: pytest.fail("port probe"))
    monkeypatch.setattr(installer, "choose_source", lambda *args: pytest.fail("network probe"))
    args = ["--prefix", str(tmp_path), "--action", "quick", "--plan", "--access", access]
    assert installer.main(args + (["--public-url", url] if url else [])) == 0
    plan = json.loads(capsys.readouterr().out)
    assert (plan["host"], plan["public_url"]) == (host, url)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("address", ["http://127.0.0.1:8000", "http://0.0.0.0:8000",
    "http://8.8.8.8:8000", "http://10.1.2.3:8888", "https://10.1.2.3:8000"])
def test_lan_rejects_other_networks_and_mismatched_urls(address):
    assert installer.main(["--plan", "--access", "lan", "--public-url", address]) == 1


def test_quick_menu_keeps_local_default_and_cancel_is_read_only(tmp_path, monkeypatch, capsys):
    answers = iter(["", "", "n"])
    monkeypatch.setattr("builtins.input", lambda label: next(answers))
    monkeypatch.setattr(installer, "available_port", lambda host, start, reserved: 8001)
    monkeypatch.setattr(installer, "gpu_summary", lambda: "GPU")
    monkeypatch.setattr(installer, "python_candidates", lambda *args: [])
    monkeypatch.setattr(installer.Installer, "apply", lambda self: pytest.fail("cancelled"))
    assert installer.main(["--prefix", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "http://127.0.0.1:8001" in output and "服务器公网IP" not in output
    assert not list(tmp_path.iterdir())


def managed_installation(root, manager="standalone"):
    previous = dict(prefix=str(root), service_name="demo", mode="local", manager=manager,
                    host="127.0.0.1", port=18888, status="ready")
    (root / "installation.json").write_text(json.dumps(previous))
    return previous


@pytest.mark.parametrize("action", ["repair", "upgrade"])
def test_maintenance_preserves_old_installation_defaults(tmp_path, monkeypatch, capsys, action):
    previous = managed_installation(tmp_path)
    monkeypatch.setattr(installer, "python_candidates", lambda *args: [])
    assert installer.main(["--prefix", str(tmp_path), "--action", action, "--plan"]) == 0
    plan = json.loads(capsys.readouterr().out)
    for key in ("manager", "service_name", "mode", "port", "host"):
        assert plan[key] == previous[key]
    assert installer.read_json(tmp_path / "installation.json") == previous


def test_uninstall_requires_known_prefix_confirmation_and_idle_state(tmp_path, monkeypatch, capsys):
    command = ["--prefix", str(tmp_path), "--action", "uninstall"]
    assert installer.main([*command, "--yes"]) == 1
    previous = managed_installation(tmp_path)
    monkeypatch.setattr(installer.subprocess, "run", lambda *a, **kw: pytest.fail("unsafe stop"))
    assert installer.main([*command, "--plan"]) == 0
    assert json.loads(capsys.readouterr().out)["keep_data"]
    monkeypatch.setattr("builtins.input", lambda _: "wrong")
    assert installer.main(command) == 0
    monkeypatch.setattr(installer.platform, "system", lambda: "Linux")
    monkeypatch.setattr(installer.os, "geteuid", lambda: 0)
    config = tmp_path / "supervisord.conf"
    config.write_text("directory=/other/app\n")
    assert installer.main([*command, "--yes"]) == 1
    config.write_text(f"directory={tmp_path}/app\n")
    state = tmp_path / "state/data"
    state.mkdir(parents=True)
    (state / "preparations.json").write_text('[{"status":"running"}]')
    assert installer.main([*command, "--yes"]) == 1
    assert installer.read_json(tmp_path / "installation.json") == previous
    assert config.exists()


@pytest.mark.parametrize("manager", ["standalone", "systemd", "supervisor"])
def test_service_uninstall_archives_only_instance_config(tmp_path, monkeypatch, manager):
    managed_installation(tmp_path, manager)
    monkeypatch.setattr(installer.platform, "system", lambda: "Linux")
    monkeypatch.setattr(installer.os, "geteuid", lambda: 0)
    commands = []
    monkeypatch.setattr(installer.subprocess, "run", lambda args, **kw: commands.append(args))
    real_path = Path
    monkeypatch.setattr(installer, "Path", lambda path: tmp_path if str(path).startswith("/etc/") else real_path(path))
    config = tmp_path / {"standalone": "supervisord.conf", "systemd": "demo-api.service",
                         "supervisor": "demo.conf"}[manager]
    marker = "WorkingDirectory" if manager == "systemd" else "directory"
    config.write_text(f"{marker}={tmp_path}/app\n")
    for item in ("access-token", "state/models/example", "state/data/example", ".venv/example"):
        file = tmp_path / item
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("preserve")
    (tmp_path / "state/supervisor.sock").touch()
    command = ["--prefix", str(tmp_path), "--action", "uninstall", "--yes"]
    assert installer.main(command) == 0
    assert not config.exists() and list(tmp_path.glob("disabled-*/" + config.name))
    assert installer.read_json(tmp_path / "installation.json")["status"] == "uninstalled"
    assert all((tmp_path / item).read_text() == "preserve" for item in
               ("access-token", "state/models/example", "state/data/example", ".venv/example"))
    assert ("shutdown" in commands[0]) == (manager == "standalone")
    count = len(commands)
    assert installer.main(command) == 0 and len(commands) == count


def test_repair_skips_stopped_supervisor_programs(tmp_path, monkeypatch):
    args = installer.parser().parse_args(["--prefix", str(tmp_path), "--mode", "redis"])
    app = installer.Installer(args, {"manager": "supervisor"})
    stopped = []
    app.run = lambda command: stopped.append(command[-1])

    def status(command, **kwargs):
        state = "STOPPED" if command[-1].endswith("-api") else "RUNNING"
        return subprocess.CompletedProcess(command, 0, f"{command[-1]} {state}", "")

    monkeypatch.setattr(installer.subprocess, "run", status)
    app.stop_existing()
    assert stopped == ["open-mediakit-worker", "open-mediakit-redis"]
