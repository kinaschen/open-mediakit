import sys

import pytest

from open_mediakit import audio_separation, managed_runtimes, prepare
from open_mediakit.registry import get_tool


@pytest.mark.parametrize("system,arch,blocked", [
    ("Darwin", "x86_64", True), ("Darwin", "arm64", False),
    ("Linux", "armv7l", True), ("Linux", "aarch64", False), ("Linux", "x86_64", False),
])
def test_platform_support(monkeypatch, system, arch, blocked):
    monkeypatch.setattr(managed_runtimes, "inference_python", lambda: sys.executable)
    monkeypatch.setattr(managed_runtimes.platform, "system", lambda: system)
    monkeypatch.setattr(managed_runtimes.platform, "machine", lambda: arch)
    monkeypatch.setattr(prepare, "package_ready", lambda component: False)
    monkeypatch.setattr(audio_separation, "runtime_ready", lambda: False)
    for name in ("audio.separate", "image.inpaint"):
        status = get_tool(name).schema()
        assert bool(status.get("unsupported_reason")) == blocked
        assert bool(status["setup"]["automatic"]) != blocked
        if blocked:
            assert status["readiness"]["state"] == "unsupported"
            for check in (True, False):
                with pytest.raises(ValueError, match="Intel Mac|Linux"):
                    prepare.SetupService().start(name, check=check)
    assert not get_tool("video.trim").schema().get("unsupported_reason")
    monkeypatch.setattr(prepare, "package_ready", lambda component: True)
    assert not get_tool("image.inpaint").schema().get("unsupported_reason")


def test_configured_python_platform(monkeypatch):
    monkeypatch.setattr(managed_runtimes, "inference_python", lambda: "/custom/python")
    monkeypatch.setattr(managed_runtimes, "_external_platform", lambda python: ("Darwin", "x86_64"))
    assert "NumPy" in managed_runtimes.unsupported_runtime(["prepare demucs runtime"])
