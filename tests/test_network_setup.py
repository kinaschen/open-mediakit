import io
import ssl
import threading
import urllib.error

import pytest

from open_mediakit import configuration, downloads, managed_runtimes, network
from open_mediakit.preparation_context import preparing


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    monkeypatch.setattr(downloads, "_wait", lambda seconds: None)


class Response(io.BytesIO):
    def __init__(self, content, status=200, headers=None):
        super().__init__(content)
        self.status = status
        self.headers = headers or {"Content-Length": str(len(content)), "ETag": '"fixture"'}


def test_auto_selects_reachable_source_and_international_never_probes_china():
    called = []
    def probe(url):
        called.append(url)
        return {network.PYPI: 2, network.TUNA: None, network.USTC: 0.3}[url]
    candidates = [network.PYPI, network.TUNA, network.USTC]
    assert network.choose_source("auto", candidates, probe=probe) == network.USTC
    called.clear()
    assert network.choose_source("global", candidates, probe=probe) == network.PYPI
    assert called == [network.PYPI]
    assert network.package_sources("global", network.PYPI) == [network.PYPI]
    assert network.package_sources("auto", "https://private.invalid/simple") == ["https://private.invalid/simple"]


def test_read_timeout_resumes_partial_file_without_repeating_bytes(tmp_path, monkeypatch):
    content = b"synthetic" * 20000
    requests, transfers = [], []
    class Interrupted(Response):
        def read1(self, count):
            if self.tell():
                raise TimeoutError("fixture read timeout")
            return super().read1(count)
    def fetch(request, **kwargs):
        requests.append(request)
        assert kwargs["timeout"] == 45
        if len(requests) == 1:
            return Interrupted(content)
        offset = int(request.get_header("Range").removeprefix("bytes=").rstrip("-"))
        return Response(content[offset:], status=206, headers={"Content-Range": f"bytes {offset}-{len(content)-1}/{len(content)}"})
    monkeypatch.setattr(downloads.urllib.request, "urlopen", fetch)
    target = tmp_path / "fixture.bin"
    with preparing(threading.Event(), transfers.append):
        downloads.download("https://fixture.invalid/model", target, lambda message: None)
    assert target.read_bytes() == content
    assert len(requests) == 2
    assert transfers[-1]["resumed"] > 0


def test_github_proxy_failure_falls_back_to_official_and_keeps_logical_cache_key(tmp_path, monkeypatch):
    configuration.save({"OPEN_MEDIAKIT_GITHUB_PROXY": "https://proxy.invalid"})
    requests, messages = [], []
    url = "https://github.com/fixture/releases/model.bin"
    def fetch(request, **kwargs):
        requests.append(request.full_url)
        if len(requests) == 1:
            raise urllib.error.HTTPError(request.full_url, 403, "forbidden", {}, None)
        return Response(b"fixture")
    monkeypatch.setattr(downloads.urllib.request, "urlopen", fetch)
    target = tmp_path / "model.bin"
    downloads.download(url, target, messages.append)
    assert requests == ["https://proxy.invalid/" + url, url]
    assert target.read_bytes() == b"fixture"
    assert any("官方源" in message for message in messages)
    assert network.model_sources("https://dl.fbaipublicfiles.com/model") == ["https://dl.fbaipublicfiles.com/model"]


@pytest.mark.parametrize("failure", [urllib.error.HTTPError("https://fixture.invalid", 404, "missing", {}, None),
    urllib.error.URLError(ssl.SSLCertVerificationError("fixture certificate"))])
def test_permanent_or_certificate_failure_is_not_retried(tmp_path, monkeypatch, failure):
    calls = []
    def fetch(*args, **kwargs):
        calls.append(1)
        raise failure
    monkeypatch.setattr(downloads.urllib.request, "urlopen", fetch)
    with pytest.raises((ValueError, RuntimeError)):
        downloads.download("https://fixture.invalid/model", tmp_path / "output", lambda message: None)
    assert calls == [1]


def test_package_source_fallback_does_not_change_constraints(monkeypatch):
    configuration.save({"OPEN_MEDIAKIT_NETWORK": "china", "OPEN_MEDIAKIT_PIP_INDEX_URL": network.TUNA})
    commands = []
    def run(command, *args):
        commands.append(list(command))
        if network.TUNA in command:
            raise RuntimeError("fixture connection timed out")
    monkeypatch.setattr(managed_runtimes, "run", run)
    command = ["python", "-m", "pip", "install", "--index-url", network.TUNA,
               "--constraint", "existing-torch.txt", "demucs==4.1.0"]
    managed_runtimes._pip_with_fallback(command, lambda message: None, None)
    assert len(commands) == 2 and commands[-1][5] == network.USTC
    assert all(value[-3:] == ["--constraint", "existing-torch.txt", "demucs==4.1.0"] for value in commands)


def test_first_torch_install_uses_special_index_separately_from_project_packages(monkeypatch):
    calls = []
    monkeypatch.setattr(managed_runtimes, "_installed_packages", lambda python: {})
    monkeypatch.setattr(network, "torch_sources", lambda: [network.TORCH + "/cu130"])
    monkeypatch.setattr(managed_runtimes, "install_shared", lambda packages, *args, **kwargs: calls.append((packages, kwargs)))
    monkeypatch.setattr(managed_runtimes, "run", lambda *args: None)
    managed_runtimes.install_inference(("torch>=2.2,<3",), lambda message: None)
    assert calls[0][0] == ["torch>=2.2,<2.11"]
    assert calls[0][1] == {"index_url": network.TORCH + "/cu130", "project_dependencies": False}
    assert calls[1][1] == {}


def test_changing_download_sources_does_not_invalidate_successful_model_checks(tmp_path):
    import json
    from open_mediakit import readiness
    from open_mediakit.registry import get_tool

    tool = get_tool("image.edit")
    record = {"fingerprint": readiness.fingerprint(tool), "state": "verified", "message": "fixture verified"}
    (tmp_path / "selfchecks.json").write_text(json.dumps({tool.name: record}))
    configuration.save({"OPEN_MEDIAKIT_NETWORK": "china", "OPEN_MEDIAKIT_PIP_INDEX_URL": network.TUNA})
    assert readiness.status(tool, True)["state"] == "verified"
    python = tmp_path / "another-python"
    python.touch()
    configuration.save({"OPEN_MEDIAKIT_PYTHON": str(python)})
    assert readiness.status(tool, True)["state"] == "prepared"


@pytest.mark.parametrize("values", [{"OPEN_MEDIAKIT_PIP_INDEX_URL": "http://bad.invalid"},
    {"OPEN_MEDIAKIT_DOWNLOAD_TIMEOUT": "0"}, {"OPEN_MEDIAKIT_DOWNLOAD_ATTEMPTS": "100"},
    {"OPEN_MEDIAKIT_GITHUB_PROXY": "https://user:secret@bad.invalid"}])
def test_invalid_network_settings_are_rejected_before_saving(values, tmp_path):
    with pytest.raises(ValueError):
        configuration.save(values)
    assert not (tmp_path / "settings.json").exists()


def test_wsl_gpu_without_shell_path(monkeypatch):
    from subprocess import CompletedProcess

    monkeypatch.setattr(network.platform, "system", lambda: "Linux")
    monkeypatch.setattr(network.shutil, "which", lambda name: None)
    monkeypatch.setattr(network.Path, "is_file", lambda path: str(path) == "/usr/lib/wsl/lib/nvidia-smi")

    def probe(command, **kwargs):
        assert command[0] == "/usr/lib/wsl/lib/nvidia-smi"
        return CompletedProcess(command, 0, stdout="621.47")

    monkeypatch.setattr(network.subprocess, "run", probe)
    assert network.torch_build() == "cu130"
