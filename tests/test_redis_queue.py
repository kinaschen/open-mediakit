"""Real Redis and independent worker processes; synthetic media, no models."""

import contextlib
from io import BytesIO
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time

import pytest
from PIL import Image

pytest.importorskip("redis")
pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from open_mediakit import configuration
from open_mediakit.jobs import JobService, TERMINAL
from open_mediakit.redis_queue import RedisJobService
from open_mediakit.server import Settings, create_app
from open_mediakit.storage import StorageManager

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Service mode requires POSIX locks")


def eventually(check, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    pytest.fail("condition did not become true")


@pytest.fixture
def redis_server(tmp_path):
    import redis

    binary = shutil.which("redis-server")
    if not binary:
        pytest.skip("redis-server required for service-mode integration")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"redis://127.0.0.1:{port}/0"
    client = redis.Redis.from_url(url)
    class Server:
        process = None

        def start(self):
            self.process = subprocess.Popen(
                [binary, "--bind", "127.0.0.1", "--port", str(port), "--save", "", "--appendonly", "no", "--dir", str(tmp_path)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            def ready():
                try:
                    return client.ping()
                except redis.RedisError:
                    assert self.process.poll() is None
                    return False
            eventually(ready)

        def stop(self):
            if self.process and self.process.poll() is None:
                self.process.terminate()
                self.process.wait(timeout=10)

    server = Server()
    server.url = url
    try:
        server.start()
        yield server
    finally:
        server.stop()
        client.close()


@pytest.fixture
def redis_url(redis_server):
    return redis_server.url


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    configuration.configure(root / "settings.json")
    yield root
    configuration.configure(Path(tmp_path / "unused-settings.json"))


def add_job(service):
    file_id, name, path = service.store.new_upload("fixture.png")
    Image.new("RGB", (80, 40), "blue").save(path)
    service.store.add_file(file_id, name, path)
    return service.submit("image.compress", {"image": file_id}, {"scale": 0.5})


@contextlib.contextmanager
def worker(root, url, tmp_path, *, delay=0, timeout=30):
    # sitecustomize wraps the real media operation only in fixture children. This
    # gives deterministic time to restart API / cancel / kill a supervisor.
    hook = tmp_path / "hook"
    hook.mkdir(exist_ok=True)
    (hook / "sitecustomize.py").write_text('''
import os, time
if os.getenv("OPEN_MEDIAKIT_WORKER") == "1":
    import open_mediakit.registry as registry
    original = registry.execute
    def execute(*args, **kwargs):
        with open(os.environ["OMK_TEST_STARTS"], "a") as stream:
            stream.write(str(os.getpid()) + "\\n")
        time.sleep(float(os.environ["OMK_TEST_DELAY"]))
        return original(*args, **kwargs)
    registry.execute = execute
''')
    source = str(Path(__file__).resolve().parents[1] / "src")
    starts = tmp_path / "starts.txt"
    env = {**os.environ, "PYTHONPATH": source, "OMK_TEST_DELAY": str(delay),
           "OMK_TEST_HOOK": str(hook), "OMK_TEST_STARTS": str(starts)}
    script = '''
import os
from open_mediakit.redis_queue import RedisJobService, main
original = RedisJobService.execution_environment
def environment(self):
    env = original(self)
    env["PYTHONPATH"] = os.environ["OMK_TEST_HOOK"] + os.pathsep + env["PYTHONPATH"]
    return env
RedisJobService.execution_environment = environment
main()
'''
    log = (tmp_path / f"worker-{time.time_ns()}.log").open("w+")
    process = subprocess.Popen(
        [sys.executable, "-c", script, "--data-dir", str(root), "--redis-url", url, "--timeout", str(timeout)],
        env=env, stdout=log, stderr=log,
    )
    try:
        yield process, starts
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=15)
        log.seek(0)
        output = log.read()
        log.close()
        assert process.returncode in {0, -signal.SIGKILL}, output


def terminal(service, job_id):
    job = service.store.job(job_id)
    return job if job["status"] in TERMINAL else None


def test_real_api_worker_download_and_restart(redis_url, workspace, tmp_path):
    settings = Settings(data_dir=workspace, queue_backend="redis", redis_url=redis_url, api_key="fixture-token")
    headers = {"Authorization": "Bearer fixture-token"}
    with worker(workspace, redis_url, tmp_path, delay=2):
        with TestClient(create_app(settings)) as api:
            assert api.get("/api/v1/queue").status_code == 401
            eventually(lambda: api.get("/api/v1/queue", headers=headers).json()["workers"] == 1)
            data = BytesIO()
            Image.new("RGB", (80, 40), "red").save(data, format="PNG")
            upload = api.post("/api/v1/files?filename=fixture.png", content=data.getvalue(),
                              headers={**headers, "Content-Type": "application/octet-stream"}).json()
            response = api.post("/api/v1/jobs", headers=headers,
                                json={"tool": "image.compress", "inputs": {"image": upload["id"]}, "parameters": {"scale": 0.5}})
            assert response.status_code == 202
            job_id = response.json()["id"]
            eventually(lambda: api.get(f"/api/v1/jobs/{job_id}", headers=headers).json()["status"] == "running")
        # Exiting the API lifespan must not interrupt an independent worker.
        with TestClient(create_app(settings)) as api:
            service = api.app.state.service
            result = eventually(lambda: terminal(service, job_id))
            assert result["status"] == "succeeded", result
            assert result["progress"]["stage"] == "saving"
            assert result["elapsed_seconds"] >= 0
            content = api.get(result["artifacts"][0]["download_url"], headers=headers).content
            assert Image.open(BytesIO(content)).size == (40, 20)


def test_two_workers_execute_in_parallel_once_and_repair_lost_dispatch(redis_url, workspace, tmp_path):
    service = RedisJobService(workspace, redis_url=redis_url)
    service.start()
    try:
        first = add_job(service)
        second = add_job(service)
        service.redis.delete(service.key)  # Ledger must recover Redis data loss.
        with worker(workspace, redis_url, tmp_path, delay=2), worker(workspace, redis_url, tmp_path, delay=2) as (_, starts):
            eventually(lambda: all(service.store.job(job["id"])["status"] == "running" for job in (first, second)))
            # Duplicate queue entries must never launch a second processing tree.
            service.redis.zadd(service.key, {first["id"]: first["created"]})
            for job in (first, second):
                result = eventually(lambda: terminal(service, job["id"]))
                assert result["status"] == "succeeded", result
                assert len(result["artifacts"]) == 1
            assert len(starts.read_text().splitlines()) == 2
    finally:
        service.shutdown()


def test_remote_cancel_protects_busy_files_and_worker_timeout(redis_url, workspace, tmp_path):
    service = RedisJobService(workspace, redis_url=redis_url)
    service.start()
    try:
        queued = add_job(service)
        service.cancel(queued["id"])
        running = add_job(service)
        with worker(workspace, redis_url, tmp_path, delay=20):
            eventually(lambda: service.store.job(running["id"])["status"] == "running")
            service.cancel(running["id"])
            # Even if the DB already says cancelled, cleanup must keep files while
            # the remote worker still holds its processing lock.
            if service.job_busy(running["id"]):
                assert running["id"] not in StorageManager(service)._selection(0, False)["job_ids"]
            eventually(lambda: not service.job_busy(running["id"]))
            assert service.store.job(running["id"])["artifacts"] == []
        timed = add_job(service)
        with worker(workspace, redis_url, tmp_path, delay=20, timeout=1):
            result = eventually(lambda: terminal(service, timed["id"]))
            assert result["status"] == "failed"
            assert "执行时限" in result["error"]
    finally:
        service.shutdown()


def test_killed_supervisor_stops_child_and_marks_interrupted_without_retry(redis_url, workspace, tmp_path):
    service = RedisJobService(workspace, redis_url=redis_url)
    service.start()
    try:
        job = add_job(service)
        with worker(workspace, redis_url, tmp_path, delay=30) as (process, starts):
            eventually(lambda: starts.exists())
            assert service.job_busy(job["id"])
            process.kill()
            process.wait(timeout=10)
            eventually(lambda: not service.job_busy(job["id"]))
        with worker(workspace, redis_url, tmp_path) as (_, starts):
            result = eventually(lambda: terminal(service, job["id"]))
            assert result["status"] == "failed"
            assert "未自动重试" in result["error"]
            assert len(starts.read_text().splitlines()) == 1
    finally:
        service.shutdown()


def test_workspace_rejects_mixed_backends_and_other_redis_config(redis_url, workspace):
    local = JobService(workspace)
    local.start()
    try:
        with pytest.raises(RuntimeError, match="已有服务"):
            RedisJobService(workspace, redis_url=redis_url).start()
    finally:
        local.shutdown()
    service = RedisJobService(workspace, redis_url=redis_url)
    service.start()
    try:
        with pytest.raises(RuntimeError, match="已有服务"):
            JobService(workspace).start()
        with pytest.raises(RuntimeError, match="Redis 配置"):
            RedisJobService(workspace, redis_url=redis_url.replace("/0", "/1"), worker=True).start()
    finally:
        service.shutdown()


def test_submit_redis_failure_is_accepted_once_and_reconciled(redis_url, workspace, monkeypatch):
    service = RedisJobService(workspace, redis_url=redis_url)
    service.start()
    try:
        def disconnected(*args, **kwargs):
            raise service.redis_error("fixture offline")
        with monkeypatch.context() as patch:
            patch.setattr(service.redis, "zadd", disconnected)
            job = add_job(service)
        assert job["status"] == "queued"
        assert len(service.store.jobs()) == 1
        service._reconcile()
        assert service.redis.zpopmin(service.key)[0][0] == job["id"]
    finally:
        service.shutdown()


def test_actual_redis_restart_preserves_running_and_dispatches_accepted_jobs(redis_server, workspace, tmp_path):
    service = RedisJobService(workspace, redis_url=redis_server.url)
    service.start()
    try:
        first = add_job(service)
        with worker(workspace, redis_server.url, tmp_path, delay=2):
            eventually(lambda: service.store.job(first["id"])["status"] == "running")
            redis_server.stop()
            second = add_job(service)
            assert service.queue_status()["connected"] is False
            assert eventually(lambda: terminal(service, first["id"]))["status"] == "succeeded"
            assert service.store.job(second["id"])["status"] == "queued"
            redis_server.start()
            assert eventually(lambda: terminal(service, second["id"]))["status"] == "succeeded"
    finally:
        service.shutdown()


def test_startup_failure_is_sanitized_and_releases_workspace(redis_url, workspace, monkeypatch):
    service = RedisJobService(workspace, redis_url=redis_url)
    def unavailable():
        raise service.redis_error("fixture-secret-credential")
    monkeypatch.setattr(service.redis, "ping", unavailable)
    with pytest.raises(RuntimeError) as error:
        service.start()
    assert "无法连接 Redis" in str(error.value)
    assert "fixture-secret" not in str(error.value)
    local = JobService(workspace)
    try:
        local.start()
    finally:
        local.shutdown()


@pytest.mark.parametrize("transport", ["http", "stdio"])
def test_mcp_transports_and_python_client_share_redis_jobs(redis_url, workspace, tmp_path, transport):
    """Use a real API listener, protocol client, Redis and independent worker."""
    import asyncio
    from urllib.error import URLError

    pytest.importorskip("mcp")
    import httpx2
    from mcp import Client as MCPClient
    from mcp.client.stdio import StdioServerParameters
    from mcp.client.streamable_http import streamable_http_client
    from open_mediakit.client import Client as APIClient

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    source = tmp_path / "local.png"
    Image.new("RGB", (80, 40), "red").save(source)
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
           "OPEN_MEDIAKIT_DATA_DIR": str(workspace), "OPEN_MEDIAKIT_QUEUE_BACKEND": "redis",
           "OPEN_MEDIAKIT_REDIS_URL": redis_url, "OPEN_MEDIAKIT_API_KEY": "fixture-token",
           "OPEN_MEDIAKIT_API_URL": url, "OPEN_MEDIAKIT_IMPORT_ROOT": str(tmp_path),
           "OPEN_MEDIAKIT_MCP_DOMAINS": "image"}
    log = (tmp_path / "api.log").open("w+")
    process = subprocess.Popen(
        [sys.executable, "-m", "open_mediakit", "serve", "--mcp", "--port", str(port), "--skip-startup-check"],
        env=env, stdout=log, stderr=log,
    )
    api = APIClient(url, "fixture-token", timeout=2)
    try:
        def ready():
            try:
                return api.queue()
            except URLError:
                assert process.poll() is None
                return False
        assert eventually(ready) == {"backend": "redis", "connected": True, "workers": 0}

        async def scenario():
            async with contextlib.AsyncExitStack() as stack:
                if transport == "stdio":
                    session = MCPClient(StdioServerParameters(
                        command=sys.executable, args=["-m", "open_mediakit", "mcp"], env=env,
                    ))
                else:
                    http = await stack.enter_async_context(httpx2.AsyncClient(
                        headers={"Authorization": "Bearer fixture-token"},
                    ))
                    session = MCPClient(streamable_http_client(url + "/mcp/", http_client=http))
                mcp = await stack.enter_async_context(session)
                names = {tool.name for tool in (await mcp.list_tools()).tools}
                assert {"media_queue_status", "list_media_jobs", "submit_media_job", "image_edit"} <= names
                assert "video_trim" not in names
                queue = await mcp.call_tool("media_queue_status", {})
                assert queue.structured_content == api.queue()
                if transport == "stdio":
                    imported = await mcp.call_tool("import_media_file", {"path": str(source)})
                    file_id = imported.structured_content["id"]
                    denied_path = await mcp.call_tool("import_media_file", {"path": str(tmp_path.parent / "outside.png")})
                    assert denied_path.is_error
                else:
                    assert "import_media_file" not in names
                    file_id = api.upload(source)["id"]
                denied = await mcp.call_tool("submit_media_job", {"tool": "video.mute", "inputs": {"video": file_id}})
                assert denied.is_error
                submitted = await mcp.call_tool("submit_media_job", {
                    "tool": "image.compress", "inputs": {"image": file_id}, "parameters": {"scale": 0.5},
                })
                first = submitted.structured_content["id"]
                direct = await mcp.call_tool("image_edit", {"inputs": {"image": file_id}, "parameters": {"rotation": 90}})
                second = direct.structured_content["id"]
                listing = await mcp.call_tool("list_media_jobs", {"limit": 1, "include_active": True})
                assert {job["id"] for job in listing.structured_content["jobs"]} == {first, second}
                # Waiting with no worker must preserve both IDs without resubmission.
                with pytest.raises(TimeoutError, match=first):
                    api.wait(first, timeout=0)
                assert len(api.jobs(include_active=True)["jobs"]) == 2
                with worker(workspace, redis_url, tmp_path, delay=1):
                    for _ in range(200):
                        queried = await mcp.call_tool("query_media_job", {"job_id": first})
                        if queried.structured_content["status"] == "running":
                            break
                        await asyncio.sleep(0.05)
                    assert queried.structured_content["status"] == "running"
                    cancelled = await mcp.call_tool("cancel_media_job", {"job_id": first})
                    assert cancelled.structured_content["status"] == "cancelled"
                    for _ in range(200):
                        queried = await mcp.call_tool("query_media_job", {"job_id": second})
                        result = queried.structured_content
                        if result["status"] in TERMINAL:
                            break
                        await asyncio.sleep(0.05)
                    assert result["status"] == "succeeded", result
                    assert result["progress"]["stage"] == "saving"
                    assert api.job(second)["artifacts"] == result["artifacts"]
                    artifact_id = result["artifacts"][0]["id"]
                    output = tmp_path / "download.png"
                    if transport == "stdio":
                        downloaded = await mcp.call_tool("download_media_file", {"file_id": artifact_id, "output_path": str(output)})
                        assert not downloaded.is_error
                    else:
                        api.download(artifact_id, output)
                    assert Image.open(output).size == (40, 80)
        asyncio.run(scenario())
    finally:
        process.terminate()
        process.wait(timeout=15)
        log.seek(0)
        output = log.read()
        log.close()
        # Uvicorn can re-raise SIGTERM after finishing its graceful shutdown.
        assert process.returncode in {0, -signal.SIGTERM}, output
