import io
import hashlib
import json
import threading
import time
import sys

import pytest

from open_mediakit import configuration, downloads, prepare
from open_mediakit.preparation_context import PreparationCancelled, check_cancelled, preparing


class Response(io.BytesIO):
    def __init__(self, content, *, status=200, headers=None):
        super().__init__(content)
        self.status = status
        self.headers = headers or {"Content-Length": str(len(content)), "ETag": '"fixture-v1"'}


def test_demucs_progress_identifies_each_weight_and_reuses_completed_files(tmp_path, monkeypatch):
    from open_mediakit import audio_separation

    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    fixtures = {f"model{i}-{hashlib.sha256(bytes([i]) * 32).hexdigest()[:8]}.th": bytes([i]) * 32
                for i in range(4)}
    monkeypatch.setattr(audio_separation, "WEIGHTS", tuple(fixtures))
    target = tmp_path / "demucs"
    target.mkdir()
    first = next(iter(fixtures))
    (target / first).write_bytes(fixtures[first])
    requests, transfers, messages = [], [], []

    def fetch(request, **kwargs):
        name = request.full_url.rsplit("/", 1)[-1]
        requests.append(name)
        return Response(fixtures[name])

    monkeypatch.setattr(downloads.urllib.request, "urlopen", fetch)
    with preparing(threading.Event(), transfers.append):
        audio_separation.install_demucs_model(target, progress=messages.append)
    assert requests == list(fixtures)[1:]
    assert {item["file_index"] for item in transfers} == {2, 3, 4}
    assert all(item["file_count"] == 4 and item["file"] == list(fixtures)[item["file_index"] - 1]
               for item in transfers)
    assert all((target / name).read_bytes() == content for name, content in fixtures.items())
    assert any("已校验（4/4）" in message for message in messages)
    audio_separation.install_demucs_model(target, progress=messages.append)
    assert requests == list(fixtures)[1:]
    assert all("复用" in message for message in messages[-4:])


def test_cancelled_download_resumes_by_range_and_preserves_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    content = b"synthetic fixture" * 40000
    requests = []

    def fetch(request, **kwargs):
        requests.append(request)
        value = request.get_header("Range")
        if value:
            offset = int(value.removeprefix("bytes=").removesuffix("-"))
            assert request.get_header("If-range") == '"fixture-v1"'
            return Response(content[offset:], status=206, headers={"Content-Range": f"bytes {offset}-{len(content)-1}/{len(content)}"})
        return Response(content)

    monkeypatch.setattr(downloads.urllib.request, "urlopen", fetch)
    event = threading.Event()
    target = tmp_path / "target.bin"
    with preparing(event, lambda progress: event.set()):
        with pytest.raises(PreparationCancelled):
            downloads.download("https://fixture.invalid/model", target, lambda text: None)
    assert not target.exists()
    partial = next((tmp_path / "downloads").glob("*.part"))
    assert 0 < partial.stat().st_size < len(content)
    downloads.download("https://fixture.invalid/model", target, lambda text: None)
    assert requests[-1].get_header("Range")
    assert target.read_bytes() == content
    assert not list((tmp_path / "downloads").glob("*.part"))


def test_source_ignoring_range_restarts_without_duplicating_content(tmp_path, monkeypatch):
    monkeypatch.setattr(configuration, "_path", tmp_path / "settings.json")
    content = b"x" * 600000
    monkeypatch.setattr(downloads.urllib.request, "urlopen", lambda *args, **kwargs: Response(content))
    event = threading.Event()
    with preparing(event, lambda progress: event.set()):
        with pytest.raises(PreparationCancelled):
            downloads.download("https://fixture.invalid/no-range", tmp_path / "result", lambda text: None)
    downloads.download("https://fixture.invalid/no-range", tmp_path / "result", lambda text: None)
    assert (tmp_path / "result").read_bytes() == content


def wait_done(service, job_id):
    for _ in range(300):
        record = service.get(job_id)
        if record["status"] not in service.ACTIVE:
            return record
        time.sleep(0.01)
    raise AssertionError("preparation did not stop")


def test_cancel_while_waiting_for_installer_and_recover_after_restart(tmp_path, monkeypatch):
    class Tool:
        def availability(self):
            return {"missing": ["install package: torch"]}

    monkeypatch.setattr("open_mediakit.registry.get_tool", lambda name: Tool())
    calls = []
    monkeypatch.setattr(prepare, "_run_action", lambda action, *args: calls.append(action["kind"]))
    service = prepare.SetupService(tmp_path)
    with prepare._env_lock:
        job = service.start("fixture")
        for _ in range(100):
            if service.get(job["id"])["steps"][0]["status"] == "waiting":
                break
            time.sleep(0.01)
        service.cancel(job["id"])
        stopped = wait_done(service, job["id"])
        assert stopped["status"] == "cancelled"
    assert calls == []
    assert prepare.SetupService(tmp_path).get(job["id"])["status"] == "cancelled"
    saved = json.loads((tmp_path / "preparations.json").read_text())
    saved[0]["status"] = "running"
    saved[0]["steps"][0]["status"] = "running"
    (tmp_path / "preparations.json").write_text(json.dumps(saved))
    restarted = prepare.SetupService(tmp_path)
    assert restarted.get(job["id"])["status"] == "interrupted"
    assert not calls
    resumed = restarted.resume(job["id"])
    assert resumed["id"] != job["id"]
    assert wait_done(restarted, resumed["id"])["status"] == "succeeded"
    assert calls == ["package", "selfcheck"]


def test_cancel_running_cooperative_download_stays_active_until_stopped(tmp_path, monkeypatch):
    class Tool:
        def availability(self):
            return {"missing": ["model: big-lama.pt"]}

    monkeypatch.setattr("open_mediakit.registry.get_tool", lambda name: Tool())
    started = threading.Event()

    def work(*args):
        started.set()
        while True:
            check_cancelled()
            time.sleep(0.01)

    monkeypatch.setattr(prepare, "_run_action", work)
    service = prepare.SetupService(tmp_path)
    job = service.start("fixture")
    assert started.wait(2)
    assert service.cancel(job["id"])["status"] in {"cancelling", "cancelled"}
    assert wait_done(service, job["id"])["status"] == "cancelled"


def test_cancelling_installer_terminates_its_process_group(tmp_path, monkeypatch):
    from open_mediakit.managed_runtimes import run

    class Tool:
        def availability(self):
            return {"missing": ["install package: torch"]}

    monkeypatch.setattr("open_mediakit.registry.get_tool", lambda name: Tool())
    processes = []
    started = threading.Event()

    def install(action, progress, on_process):
        def remember(process):
            processes.append(process)
            on_process(process)
            started.set()
        run([sys.executable, "-u", "-c", "import time; print('fixture installer'); time.sleep(45)"], progress, remember)

    monkeypatch.setattr(prepare, "_run_action", install)
    service = prepare.SetupService(tmp_path)
    job = service.start("fixture")
    assert started.wait(3)
    service.cancel(job["id"])
    assert wait_done(service, job["id"])["status"] == "cancelled"
    assert processes[0].poll() is not None
