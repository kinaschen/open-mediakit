import threading
import time
import sys

import pytest

from open_mediakit import prepare


@pytest.mark.parametrize("fail_check", [False, True])
def test_model_preparation_checks_once_after_download(monkeypatch, fail_check):
    calls = []

    class Tool:
        def availability(self):
            return {"missing": [] if calls else ["model: big-lama.pt"]}

    def run(action, *args):
        calls.append(action["kind"])
        if fail_check and action["kind"] == "selfcheck":
            raise RuntimeError("model load failed")

    monkeypatch.setattr("open_mediakit.registry.get_tool", lambda name: Tool())
    monkeypatch.setattr(prepare, "_run_action", run)
    service = prepare.SetupService()
    job = service.start("image.inpaint")
    for _ in range(200):
        job = service.get(job["id"])
        if job["status"] != "running":
            break
        time.sleep(0.01)
    assert calls == ["model", "selfcheck"]
    assert job["steps"][0]["status"] == "succeeded"
    assert job["status"] == ("failed" if fail_check else "succeeded")
    assert job["ready"] is not fail_check


def test_asr_preparation_detects_missing_feature_backend(monkeypatch):
    from open_mediakit import managed_runtimes

    original = managed_runtimes.importlib.util.find_spec
    missing = {"kaldi_native_fbank"}

    def find_spec(name):
        if name in {"funasr", "modelscope", "kaldi_native_fbank"}:
            return None if name in missing else object()
        return original(name)

    monkeypatch.setattr(managed_runtimes, "inference_python", lambda: sys.executable)
    monkeypatch.setattr(managed_runtimes.importlib.util, "find_spec", find_spec)
    assert not prepare.package_ready("funasr")
    action = prepare.classify(["install package: funasr"])["automatic"][0]
    assert "kaldi-native-fbank>=1.22,<2" in action["packages"]
    missing.clear()
    assert prepare.package_ready("funasr")


def test_step_progress_preserves_completed_actions_after_failure(monkeypatch):
    calls, states = [], []
    actions = [
        {"kind": "package", "lane": "env", "label": "package"},
        {"kind": "model", "lane": "file", "label": "model"},
        {"kind": "model", "lane": "file", "label": "later"},
    ]

    def run(action, progress, on_process=None):
        calls.append(action["label"])
        if action["label"] == "model":
            raise RuntimeError("fixture connection failed")

    monkeypatch.setattr(prepare, "_run_action", run)
    with pytest.raises(RuntimeError, match="connection"):
        prepare.execute(actions, lambda message: None, on_step=lambda index, status: states.append((index, status)))
    assert calls == ["package", "model"]
    assert states == [(0, "waiting"), (0, "running"), (0, "succeeded"), (1, "running"), (1, "failed")]


def test_package_steps_report_waiting_before_shared_environment_is_available(monkeypatch):
    waiting, ran = threading.Event(), threading.Event()
    monkeypatch.setattr(prepare, "_run_action", lambda *args: ran.set())
    with prepare._env_lock:
        worker = threading.Thread(target=prepare.execute, args=(
            [{"lane": "env", "label": "package"}], lambda message: None,
        ), kwargs={"on_step": lambda index, status: waiting.set() if status == "waiting" else None})
        worker.start()
        assert waiting.wait(2)
        assert not ran.is_set()
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert ran.is_set()


def test_readiness_check_failure_ends_preparation_and_snapshots_are_independent(monkeypatch):
    class Tool:
        calls = 0

        def availability(self):
            self.calls += 1
            if self.calls > 1:
                raise RuntimeError("fixture readiness failure")
            return {"missing": ["install package: torch"]}

    tool = Tool()
    monkeypatch.setattr("open_mediakit.registry.get_tool", lambda name: tool)
    monkeypatch.setattr(prepare, "_run_action", lambda *args: None)
    service = prepare.SetupService()
    snapshot = service.start("fixture")
    assert snapshot["steps"][0]["status"] == "queued"
    for _ in range(100):
        job = service.get(snapshot["id"])
        if job["status"] != "running":
            break
        time.sleep(0.01)
    assert job["status"] == "failed"
    assert "readiness" in job["error"]
    assert job["steps"][0]["status"] == "succeeded"
    job["steps"][0]["status"] = "tampered"
    assert service.get(job["id"])["steps"][0]["status"] == "succeeded"
    assert snapshot["steps"][0]["status"] == "queued"
