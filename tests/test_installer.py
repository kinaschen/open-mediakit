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
