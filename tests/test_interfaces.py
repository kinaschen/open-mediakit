"""Cross-interface contracts and authorization using real local processing."""

import asyncio
from io import BytesIO
import sys
import time
from urllib.error import HTTPError

import pytest
from PIL import Image

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from open_mediakit.client import Client as APIClient
from open_mediakit.jobs import JobService, Store, TERMINAL
from open_mediakit.registry import list_tools, validate_call
from open_mediakit.server import Settings, create_app


def test_startup_report_matches_doctor_and_does_not_use_the_network(monkeypatch):
    import socket

    from open_mediakit.interfaces_cli import doctor, startup_report

    def fail(*args, **kwargs):
        raise AssertionError("startup check must not open a network connection")

    monkeypatch.setattr(socket.socket, "connect", fail)
    report = doctor()
    text = startup_report(report)
    basic = [tool for tool in report["tools"] if tool["basic"]]
    assert report["version"]
    assert report["python"]
    assert "torch" in report
    assert f"基础处理  {sum(tool['available'] for tool in basic)}/{len(basic)} 可用" in text
    assert "模型工具" in text
    assert "离线字幕识别" in text
    assert "人声伴奏分离" in text
    if report["torch"]["installed"]:
        assert report["torch"]["device"] in {"cpu", "cuda", "mps"}
    else:
        assert "基础处理不需要 PyTorch" in text
    help_text = __import__("subprocess").run(
        [sys.executable, "-m", "open_mediakit", "serve", "--help"],
        check=True, capture_output=True, text=True,
    ).stdout
    assert "--skip-startup-check" in help_text


def png():
    buffer = BytesIO()
    Image.new("RGBA", (80, 40), (130, 50, 80, 180)).save(buffer, format="PNG")
    return buffer.getvalue()


def upload(client):
    response = client.post(
        "/api/v1/files?filename=输入.png",
        content=png(),
        headers={"content-type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def wait_job(client, job_id):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        job = client.get("/api/v1/jobs/" + job_id).json()
        if job["status"] in TERMINAL:
            return job
        time.sleep(0.02)
    pytest.fail(f"job {job_id} did not finish")


def test_schema_and_local_domain_cli(tmp_path):
    from open_mediakit.interfaces_cli import main

    assert len(list_tools()) == 17
    with pytest.raises(ValueError):
        validate_call("image.edit", {"image": "image.png"}, {"arbitrary_path": "/etc/passwd"})
    with pytest.raises(ValueError):
        validate_call("video.trim", {"video": "video.mp4"}, {"end": float("nan")})
    source = tmp_path / "input.png"
    source.write_bytes(png())
    output = tmp_path / "result"
    assert (
        main(
            [
                "image",
                "edit",
                "--image",
                str(source),
                "--rotation",
                "90",
                "--output-dir",
                str(output),
            ]
        )
        == 0
    )
    with Image.open(output / "result.png") as image:
        assert image.size == (40, 80)
    with pytest.raises(ValueError, match="输出目录"):
        main(["image", "edit", "--image", str(source), "--output-dir", str(output)])


def test_install_packages_uses_an_isolated_runtime_and_validated_specs(monkeypatch):
    from open_mediakit.prepare import install_packages

    calls = []

    monkeypatch.setattr("open_mediakit.managed_runtimes.install_inference",
                        lambda packages, *args: calls.append(packages))
    install_packages(("torch>=2.2,<3",), lambda message: None)
    assert calls == [("torch>=2.2,<3",)]
    with pytest.raises(RuntimeError, match="依赖规格无效"):
        install_packages(("torch; rm -rf /",), lambda message: None)
    assert len(calls) == 1


def test_webui_prepare_downloads_only_allowlisted_setup(tmp_path, monkeypatch):
    import threading

    from open_mediakit.prepare import classify
    from open_mediakit.registry import Tool

    lama = classify(["install extra: image-inpaint", "model: big-lama.pt", "ffmpeg"])
    assert [item["kind"] for item in lama["automatic"]] == ["ffmpeg", "package", "model"]
    assert lama["automatic"][1]["label"] == "安装 PyTorch"
    assert lama["automatic"][0]["lane"] == "env"
    speech = classify(["install extra: offline-asr", "prepare sensevoice directory"])
    assert [item["label"] for item in speech["automatic"]] == ["安装 PyTorch", "安装 FunASR", "下载 SenseVoice 与 VAD 模型"]
    assert [item["lane"] for item in speech["automatic"]] == ["env", "env", "file"]
    assert lama["manual"] == []
    assert classify(["model: infer_model.pth"])["automatic"][0]["model"] == "infer_model.pth"
    assert classify(["prepare sensevoice directory"])["automatic"][0]["kind"] == "sensevoice"
    assert classify(["prepare demucs repository"])["automatic"][0]["kind"] == "demucs"

    original = Tool.availability

    def availability(self):
        if self.name == "image.inpaint":
            return {
                "available": False,
                "missing": ["install extra: image-inpaint", "model: big-lama.pt"],
            }
        if self.name == "video.upscale":
            return {
                "available": False,
                "missing": ["install extra: local-upscale", "model: realesr-general-x4v3.pth"],
            }
        if self.name == "audio.separate":
            return {"available": False, "missing": ["set OPEN_MEDIAKIT_DEMUCS_REPO"]}
        return original(self)

    monkeypatch.setattr(Tool, "availability", availability)
    started = threading.Event()
    release = threading.Event()
    seen = []

    def runner(actions, progress, on_process=None, on_step=None):
        seen.append([(item["kind"], item.get("component") or item.get("model") or item.get("kind")) for item in actions])
        progress("测试下载中")
        if len(seen) == 1:
            started.set()
            assert release.wait(5)

    monkeypatch.setattr("open_mediakit.prepare.execute", runner)
    try:
        with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
            page = client.get("/image.inpaint")
            assert 'id="prepare"' in page.text
            assert '查看准备项' in page.text
            assert 'id="preparation-dialog"' in page.text
            assert 'preparation-dialog' in client.get("/ui/setup.css").text
            assert "/prepare" in client.get("/ui/app.js").text
            schema = client.get("/api/v1/tools/image.inpaint").json()
            assert [item["kind"] for item in schema["setup"]["automatic"]] == ["package", "model"]
            assert [item["label"] for item in schema["setup"]["automatic"]] == [
                "安装 PyTorch",
                "下载图片去水印模型 big-lama.pt",
            ]
            assert client.post("/api/v1/tools/not-a-tool/prepare").status_code == 400
            assert client.post("/api/v1/tools/audio.separate/prepare").status_code == 400
            assert client.get("/api/v1/setup/missing").status_code == 404
            first = client.post("/api/v1/tools/image.inpaint/prepare")
            assert first.status_code == 202, first.text
            assert started.wait(2)
            assert any(item["id"] == first.json()["id"] and item["status"] == "running"
                       for item in client.get("/api/v1/setup").json()["setups"])
            assert seen == [[("package", "torch"), ("model", "big-lama.pt"), ("selfcheck", "selfcheck")]]
            assert client.post("/api/v1/tools/image.inpaint/prepare").json()["id"] == first.json()["id"]
            other = client.post("/api/v1/tools/video.upscale/prepare")
            assert other.status_code == 202
            assert other.json()["id"] != first.json()["id"]
            other_deadline = time.monotonic() + 5
            other_body = {}
            while time.monotonic() < other_deadline:
                other_body = client.get("/api/v1/setup/" + other.json()["id"]).json()
                if other_body["status"] != "running":
                    break
                time.sleep(0.02)
            assert other_body["status"] == "succeeded", other_body
            assert ("package", "torch") in seen[1]
            file_id = upload(client)
            submitted = client.post(
                "/api/v1/jobs",
                json={"tool": "image.edit", "inputs": {"image": file_id}, "parameters": {}},
            )
            assert submitted.status_code == 400
            assert "准备" in submitted.json()["error"]
            assert len(seen) == 2
            release.set()
            deadline = time.monotonic() + 5
            body = {}
            while time.monotonic() < deadline:
                body = client.get("/api/v1/setup/" + first.json()["id"]).json()
                if body["status"] != "running":
                    break
                time.sleep(0.02)
            assert body["status"] == "succeeded", body
            second = client.post("/api/v1/tools/video.upscale/prepare")
            assert second.status_code == 202
            assert second.json()["id"] != first.json()["id"]
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                body = client.get("/api/v1/setup/" + second.json()["id"]).json()
                if body["status"] != "running":
                    break
                time.sleep(0.02)
            assert body["status"] == "succeeded", body
            assert any(item[0] == "package" for item in seen[1])
    finally:
        release.set()


def test_prepare_requires_the_api_token(tmp_path, monkeypatch):
    monkeypatch.setattr("open_mediakit.prepare.execute", lambda *args: None)
    with TestClient(create_app(Settings(data_dir=tmp_path, api_key="test-only-token"))) as client:
        assert client.post("/api/v1/tools/image.inpaint/prepare").status_code == 401
        client.headers["Authorization"] = "Bearer test-only-token"
        response = client.post("/api/v1/tools/audio.separate/prepare")
        assert response.status_code == 202
        assert response.json()["steps"][0]["kind"] == "demucs-runtime"


def test_webui_tool_paths_do_not_use_a_hash(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        page = client.get("/image.inpaint")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert 'href="/"' in page.text
        assert client.get("/not-a-tool").status_code == 404
        jobs = client.get("/jobs")
        assert jobs.status_code == 200
        assert jobs.headers["content-type"].startswith("text/html")
        html = page.text
        assert html.index('id="workspace"') < html.index('id="gate"') < html.index('id="stage"') < html.index('id="jobs"') < html.index('id="history"')
        script = client.get("/ui/app.js").text
        assert "name === 'jobs'" in script
        assert "from './gestures.js'" in script
        assert "from './estimate.js'" in script
        assert "export function containedMediaRect" in client.get("/ui/gestures.js").text
        assert "export function imageCompressionEstimate" in client.get("/ui/estimate.js").text
        assert ".region-box" in client.get("/ui/style.css").text
        health = client.get("/health").json()
        assert health["status"] == "ok"
        assert health["auth"] is False
        assert 'id="jobs-link"' in html
        assert 'id="status-link"' in html
        assert 'id="connection"' not in html
        assert client.get("/status").status_code == 200
        status = client.get("/api/v1/status").json()
        assert status["version"]
        assert "tools" in status and "torch" in status
        assert 'id="auth-toggle"' in html and "hidden" in html.split('id="auth-toggle"', 1)[1].split(">", 1)[0]
        assert client.get("/ui/style.css").status_code == 200


def test_api_auth_upload_execute_download_and_restart(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-only-token")
    with TestClient(create_app(settings)) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/v1/tools").status_code == 401
        client.headers["Authorization"] = "Bearer test-only-token"
        file_id = upload(client)
        response = client.post(
            "/api/v1/jobs",
            json={
                "tool": "image.edit",
                "inputs": {"image": file_id},
                "parameters": {"format": "webp", "max_width": 20},
            },
        )
        assert response.status_code == 202
        job_id = response.json()["id"]
        job = wait_job(client, job_id)
        assert job["status"] == "succeeded", job
        artifact = job["artifacts"][0]
        result = client.get(artifact["download_url"])
        assert Image.open(BytesIO(result.content)).size == (20, 10)
        client.headers.clear()
        assert client.get(artifact["download_url"]).status_code == 401
    with TestClient(
        create_app(settings), headers={"Authorization": "Bearer test-only-token"}
    ) as client:
        assert client.get("/api/v1/jobs/" + job_id).json()["status"] == "succeeded"
        assert client.get(artifact["download_url"]).status_code == 200


def test_removed_export_tool_migrates_queued_jobs_to_image_edit(tmp_path):
    store = Store(tmp_path)
    file_id, name, path = store.new_upload("legacy.png")
    path.write_bytes(png())
    store.add_file(file_id, name, path)
    queued = store.submit("image.edit", {"image": file_id},
                          {"format": "webp", "max_width": 20, "max_bytes": 5000})
    with store.connect() as db:
        db.execute("UPDATE jobs SET tool='image.export' WHERE id=?", (queued["id"],))
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        names = {tool["name"] for tool in client.get("/api/v1/tools").json()["tools"]}
        assert "image.export" not in names
        assert client.get("/image.export").status_code == 404
        assert client.post("/api/v1/jobs", json={
            "tool": "image.export", "inputs": {"image": file_id},
        }).status_code == 400
        result = wait_job(client, queued["id"])
        assert result["tool"] == "image.edit"
        assert result["status"] == "succeeded", result
        assert result["parameters"] == queued["parameters"]
        image = Image.open(BytesIO(client.get(result["artifacts"][0]["download_url"]).content))
        assert image.size == (20, 10) and image.format == "WEBP"


def test_api_rejects_paths_invalid_inputs_and_oversized_files(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        file_id = upload(client)
        for inputs in [{"image": "/etc/passwd"}, {"image": "../secret"}, {"image": "f" * 32}]:
            response = client.post("/api/v1/jobs", json={"tool": "image.edit", "inputs": inputs})
            assert response.status_code in {400, 404}
        assert (
            client.post(
                "/api/v1/jobs",
                json={
                    "tool": "image.edit",
                    "inputs": {"image": file_id},
                    "parameters": {"model_path": "/secret"},
                },
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/files?filename=bad.png",
                content=b"not an image",
                headers={"content-type": "application/octet-stream"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/files?filename=bad.mp4",
                content=b"ffconcat version 1.0\nfile /secret.mp4\n",
                headers={"content-type": "application/octet-stream"},
            ).status_code
            == 400
        )
    with TestClient(
        create_app(Settings(data_dir=tmp_path / "limited", max_upload_bytes=16))
    ) as client:
        assert (
            client.post(
                "/api/v1/files?filename=large.png",
                content=png(),
                headers={"content-type": "application/octet-stream"},
            ).status_code
            == 413
        )
        assert not list((tmp_path / "limited/files").iterdir())


def test_cancel_and_single_process_lock(tmp_path):
    service = JobService(tmp_path)
    file_id, name, path = service.store.new_upload("input.png")
    path.write_bytes(png())
    service.store.add_file(file_id, name, path)
    queued = service.submit("image.edit", {"image": file_id}, {})
    assert service.cancel(queued["id"])["status"] == "cancelled"
    service.start()
    try:
        with pytest.raises(RuntimeError, match="已有服务"):
            JobService(tmp_path).start()
        running = service.submit("image.edit", {"image": file_id}, {})
        deadline = time.monotonic() + 10
        while (
            service.store.job(running["id"])["status"] == "queued" and time.monotonic() < deadline
        ):
            time.sleep(0.005)
        assert service.cancel(running["id"])["status"] == "cancelled"
        time.sleep(0.2)
        assert service.store.job(running["id"])["artifacts"] == []
    finally:
        service.shutdown()


def test_remote_client_matches_http_contract(tmp_path, monkeypatch, capsys):
    import open_mediakit.client as module

    with TestClient(
        create_app(Settings(data_dir=tmp_path / "server", api_key="test-only-token"))
    ) as http:

        def urlopen(request, timeout=None):
            content = request.data.read() if hasattr(request.data, "read") else request.data
            response = http.request(
                request.get_method(),
                request.full_url,
                content=content,
                headers=dict(request.header_items()),
            )
            data = BytesIO(response.content)
            if response.status_code >= 400:
                raise HTTPError(
                    request.full_url, response.status_code, "error", response.headers, data
                )
            return data

        monkeypatch.setattr(module, "urlopen", urlopen)
        api = APIClient("http://testserver", "test-only-token")
        assert api.queue() == {"backend": "local", "workers": 1}
        source = tmp_path / "local.png"
        source.write_bytes(png())
        record = api.upload(source)
        job = api.submit("image.compress", {"image": record["id"]}, {"scale": 0.5})
        result = api.wait(job["id"], timeout=15, interval=0.02)
        assert result["status"] == "succeeded"
        assert api.jobs(1, include_active=True)["jobs"][0]["id"] == job["id"]
        from open_mediakit.interfaces_cli import main
        import json

        # Exercise argument routing and authentication through the real API.
        monkeypatch.setenv("OPEN_MEDIAKIT_API_KEY", "test-only-token")
        assert main(["remote", "--api-url", "http://testserver", "queue"]) == 0
        assert json.loads(capsys.readouterr().out)["backend"] == "local"
        assert main(["remote", "--api-url", "http://testserver", "jobs", "--include-active", "--limit", "1"]) == 0
        assert json.loads(capsys.readouterr().out)["jobs"][0]["id"] == job["id"]
        output = tmp_path / "download.png"
        api.download(result["artifacts"][0]["id"], output)
        assert Image.open(output).size == (40, 20)
        with pytest.raises(ValueError, match="已存在"):
            api.download(result["artifacts"][0]["id"], output)


def test_skill_install_is_explicit_and_does_not_overwrite(tmp_path):
    from open_mediakit.interfaces_cli import main

    assert main(["skills", "install", "--path", str(tmp_path)]) == 0
    assert (tmp_path / "open-mediakit/SKILL.md").is_file()
    with pytest.raises(ValueError, match="已存在"):
        main(["skills", "install", "--path", str(tmp_path)])


def test_mcp_http_schema_filter_and_job(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    monkeypatch.setenv("OPEN_MEDIAKIT_MCP_DOMAINS", "image")

    async def scenario():
        app = create_app(Settings(data_dir=tmp_path, api_key="test-only-token", mcp=True))
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="http://localhost",
                headers={"Authorization": "Bearer test-only-token"},
            ) as http:
                assert (
                    await http.post("/mcp/", headers={"Authorization": "Bearer invalid"}, json={})
                ).status_code == 401
                response = await http.post(
                    "/api/v1/files?filename=test.png",
                    content=png(),
                    headers={"Content-Type": "application/octet-stream"},
                )
                file_id = response.json()["id"]
                async with Client(
                    streamable_http_client("http://localhost/mcp/", http_client=http)
                ) as mcp:
                    listing = await mcp.list_tools()
                    names = {tool.name for tool in listing.tools}
                    assert "image_edit" in names and "video_trim" not in names
                    assert "image_export" not in names
                    assert {"list_media_jobs", "media_queue_status"} <= names
                    queue = await mcp.call_tool("media_queue_status", {})
                    assert queue.structured_content == {"backend": "local", "workers": 1}
                    assert "import_media_file" not in names
                    tool = next(tool for tool in listing.tools if tool.name == "image_edit")
                    assert "rotation" in tool.input_schema["properties"]["parameters"]["properties"]
                    denied = await mcp.call_tool(
                        "submit_media_job", {"tool": "video.mute", "inputs": {"video": file_id}}
                    )
                    assert denied.is_error
                    submission = await mcp.call_tool(
                        "image_edit", {"inputs": {"image": file_id}, "parameters": {"rotation": 90}}
                    )
                    job_id = submission.structured_content["id"]
                    for _ in range(200):
                        response = await mcp.call_tool("query_media_job", {"job_id": job_id})
                        job = response.structured_content
                        if job["status"] in TERMINAL:
                            break
                        await asyncio.sleep(0.02)
                    assert job["status"] == "succeeded", job
                    listing = await mcp.call_tool("list_media_jobs", {"limit": 1})
                    assert listing.structured_content["jobs"][0]["id"] == job_id
                    artifact = await http.get(job["artifacts"][0]["download_url"])
                    assert Image.open(BytesIO(artifact.content)).size == (40, 80)

    asyncio.run(scenario())


def test_mcp_stdio_protocol_does_not_mix_logs_with_json():
    pytest.importorskip("mcp")
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    async def scenario():
        async with Client(
            StdioServerParameters(command=sys.executable, args=["-m", "open_mediakit", "mcp"])
        ) as client:
            listing = await client.list_tools()
            assert "import_media_file" in {tool.name for tool in listing.tools}
            assert "download_media_file" in {tool.name for tool in listing.tools}

    asyncio.run(scenario())
