"""HTTP API and packaged WebUI for one trusted media workspace."""

from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hmac
import logging
import os
from pathlib import Path
import tempfile
import secrets
import time
import re
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import __version__
from . import configuration
from .jobs import JobService
from .models import model_status, model_directory
from .prepare import SetupService
from .registry import REGISTRY, get_tool, list_tools


class DownloadLogFilter(logging.Filter):
    """Access logs must not retain temporary file download grants."""

    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            if isinstance(args[2], str):
                args[2] = re.sub(r"(/api/v1/downloads/)[^/]+", r"\1[redacted]", args[2])
                record.args = tuple(args)
        return True


def validate_upload(path):
    """Reject playlists and executable-looking uploads before media processing."""
    from .jobs import EXTENSIONS

    if path.suffix.lower() in EXTENSIONS["image"]:
        from PIL import Image

        try:
            with Image.open(path) as image:
                image.verify()
        except Exception:
            raise ValueError("无法识别有效图片文件") from None
    else:
        import subprocess
        from .media_tools import ffprobe_command, require_ok, run_command

        try:
            result = run_command(
                ffprobe_command(
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-format_whitelist",
                    "mov,matroska,avi,wav,mp3,flac,ogg,aac",
                    "-show_entries",
                    "stream=codec_type",
                    "-of",
                    "json",
                    str(path),
                ),
                timeout=30,
            )
            require_ok(result, "校验媒体容器")
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            raise ValueError("无法识别有效音视频容器；不接受播放列表或网络媒体引用") from None


@dataclass
class Settings:
    data_dir: Path = field(
        default_factory=lambda: Path(os.getenv("OPEN_MEDIAKIT_DATA_DIR", "data/mediakit"))
    )
    api_key: str = field(default_factory=lambda: os.getenv("OPEN_MEDIAKIT_API_KEY", ""))
    max_upload_bytes: int = field(
        default_factory=lambda: int(
            os.getenv("OPEN_MEDIAKIT_MAX_UPLOAD_BYTES", str(500 * 1024 * 1024))
        )
    )
    max_queued: int = field(
        default_factory=lambda: int(os.getenv("OPEN_MEDIAKIT_MAX_QUEUED", "32"))
    )
    job_timeout: int = field(
        default_factory=lambda: int(os.getenv("OPEN_MEDIAKIT_JOB_TIMEOUT", "7200"))
    )
    queue_backend: str = field(default_factory=lambda: os.getenv("OPEN_MEDIAKIT_QUEUE_BACKEND", "local"))
    redis_url: str = field(default_factory=lambda: os.getenv("OPEN_MEDIAKIT_REDIS_URL", "redis://127.0.0.1:6379/0"))
    webui: bool = True
    mcp: bool = False

    def __post_init__(self):
        self.data_dir = Path(self.data_dir).expanduser().resolve()
        if self.queue_backend not in {"local", "redis"}:
            raise ValueError("队列后端须为 local 或 redis")
        if min(self.max_upload_bytes, self.max_queued, self.job_timeout) <= 0:
            raise ValueError("上传、队列和任务超时配置须为正整数")


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str = Field(min_length=1, max_length=80)
    inputs: dict = Field(default_factory=dict)
    parameters: dict = Field(default_factory=dict)


def create_app(settings: Settings | None = None):
    settings = settings or Settings()
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, DownloadLogFilter) for item in access_logger.filters):
        access_logger.addFilter(DownloadLogFilter())
    configuration.configure(settings.data_dir / "settings.json")
    service_options = {"max_queued": settings.max_queued, "timeout": settings.job_timeout}
    if settings.queue_backend == "redis":
        from .redis_queue import RedisJobService

        service = RedisJobService(settings.data_dir, redis_url=settings.redis_url, **service_options)
    else:
        service = JobService(settings.data_dir, **service_options)
    mcp_app = None
    if settings.mcp:
        from .mcp_server import create_http_app

        mcp_app = create_http_app(service)

    @asynccontextmanager
    async def lifespan(app):
        service.start()
        try:
            if mcp_app is not None:
                async with mcp_app.router.lifespan_context(mcp_app):
                    yield
            else:
                yield
        finally:
            setup.shutdown()
            service.shutdown()

    from .storage import StorageManager

    storage = StorageManager(service)
    setup = SetupService(settings.data_dir)
    environment_lock = service._mutex
    importing = set()
    downloads = {}

    def preparations_active():
        return any(record["status"] in setup.ACTIVE for record in setup.list())

    def media_active():
        return service.has_active_work()

    def permit_submission():
        if preparations_active() or importing:
            raise ValueError("正在准备运行环境或导入模型，请完成后再开始处理")

    service.submission_guard = permit_submission

    def require_idle():
        if preparations_active() or media_active() or importing:
            raise ValueError("有处理、准备或导入正在进行，请等待完成后再修改环境或导入文件")
    app = FastAPI(
        title="Open MediaKit",
        version=__version__,
        lifespan=lifespan,
        description="上传媒体文件，以 file ID 提交本地处理任务，查询状态并下载产物。单工作空间服务。",
    )
    app.state.service, app.state.settings, app.state.setup = service, settings, setup

    @app.middleware("http")
    async def access(request: Request, call_next):
        protected = request.url.path.startswith("/api/") or request.url.path.startswith("/mcp")
        scoped_download = request.url.path.startswith("/api/v1/downloads/") and request.method in {"GET", "HEAD"}
        if protected and settings.api_key and not scoped_download:
            supplied = request.headers.get("authorization", "")
            if not hmac.compare_digest(
                supplied.encode("utf-8"), f"Bearer {settings.api_key}".encode("utf-8")
            ):
                return JSONResponse(
                    {"error": "需要有效的 Bearer Token"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
        length = request.headers.get("content-length")
        if length:
            try:
                limit = 4 * 1024**3 if request.url.path.startswith("/api/v1/models/") else settings.max_upload_bytes
                if int(length) < 0 or int(length) > limit:
                    return JSONResponse({"error": "请求超过文件大小限制"}, status_code=413)
            except ValueError:
                return JSONResponse({"error": "无效的 Content-Length"}, status_code=400)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if protected:
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path in {"/", "/jobs", "/status"} or request.url.path.startswith("/ui/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        return JSONResponse({"error": str(error)}, status_code=400)

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse({"error": str(error.args[0])}, status_code=404)

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__, "auth": bool(settings.api_key)}

    @app.get("/api/v1/status")
    def status():
        from .interfaces_cli import doctor
        import shutil

        report = doctor()
        report["storage"] = {
            "data_dir": str(settings.data_dir), "model_dir": str(model_directory()),
            "free_bytes": shutil.disk_usage(settings.data_dir).free,
        }
        report["queue"] = service.queue_status()
        return report

    @app.get("/api/v1/queue")
    def queue_status():
        return service.queue_status()

    @app.get("/api/v1/tools")
    def tools(domain: str | None = None):
        return {"tools": list_tools(domain)}

    @app.get("/api/v1/tools/{name}")
    def schema(name: str):
        return get_tool(name).schema()

    @app.post("/api/v1/tools/{name}/prepare", status_code=202)
    def prepare_tool(name: str):
        with environment_lock:
            if media_active() or importing:
                raise ValueError("有素材正在处理或导入，请完成后再准备环境")
            return setup.start(name)

    @app.post("/api/v1/tools/{name}/check", status_code=202)
    def check_tool(name: str):
        with environment_lock:
            if media_active() or importing:
                raise ValueError("有素材正在处理或导入，请完成后再自检")
            return setup.start(name, check=True)

    @app.post("/api/v1/setup/{setup_id}/cancel")
    def cancel_preparation(setup_id: str):
        return setup.cancel(setup_id)

    @app.post("/api/v1/setup/{setup_id}/resume", status_code=202)
    def resume_preparation(setup_id: str):
        with environment_lock:
            if media_active() or importing:
                raise ValueError("有素材正在处理或导入，请完成后继续准备")
            return setup.resume(setup_id)

    @app.get("/api/v1/settings")
    def environment_settings():
        return configuration.describe()

    @app.put("/api/v1/settings")
    def save_environment(body: dict):
        with environment_lock:
            require_idle()
            configuration.save(body)
            from .managed_runtimes import _probes

            _probes.clear()
            return {**configuration.describe(), "tools": list_tools()}

    @app.get("/api/v1/setup/{setup_id}")
    def prepare_status(setup_id: str):
        return setup.get(setup_id)

    @app.get("/api/v1/setup")
    def preparations():
        return {"setups": setup.list()}

    @app.get("/api/v1/storage")
    def storage_usage():
        return storage.usage()

    @app.post("/api/v1/storage/preview")
    def preview_cleanup(body: dict):
        with environment_lock:
            if preparations_active() or importing:
                raise ValueError("准备或导入进行中，请完成后管理缓存")
            if set(body) - {"days", "cache"}:
                raise ValueError("不支持的清理选项")
            return storage.preview(body.get("days", 30), body.get("cache", False))

    @app.post("/api/v1/storage/cleanup")
    def cleanup_storage(body: dict):
        with environment_lock:
            if preparations_active() or importing:
                raise ValueError("准备或导入进行中，请完成后清理")
            return storage.cleanup(body.get("id"))

    @app.get("/api/v1/models")
    def models():
        return {"models": model_status()}

    @app.post("/api/v1/models/{model_id}/check")
    def check_model(model_id: str):
        return {"model": model_status(model_id, verify=True)[0]}

    @app.post("/api/v1/models/{model_id}/import", status_code=201)
    async def import_model(model_id: str, filename: str, request: Request):
        from .model_setup import artifact, validate
        from .models import model_file

        entry = artifact(model_id, filename)
        if request.headers.get("content-type", "").split(";")[0] != "application/octet-stream":
            return JSONResponse({"error": "请选择要导入的模型文件"}, status_code=415)
        with environment_lock:
            require_idle()
            importing.add(model_id)
        temporary = None
        try:
            destination = model_file(entry["file"])
            destination.parent.mkdir(parents=True, exist_ok=True)
            size = 0
            with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".import", delete=False) as output:
                temporary = Path(output.name)
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > entry["size_bytes"]:
                        raise ValueError("模型文件超过预期大小")
                    output.write(chunk)
            await run_in_threadpool(validate, temporary, entry)
            temporary.replace(destination)
            return {"model": model_status(model_id, verify=True)[0]}
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)
            with environment_lock:
                importing.discard(model_id)

    @app.post(
        "/api/v1/files",
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            }
        },
    )
    async def upload(request: Request, filename: str):
        if request.headers.get("content-type", "").split(";")[0] != "application/octet-stream":
            return JSONResponse(
                {"error": "使用 application/octet-stream 直接上传文件内容"}, status_code=415
            )
        file_id, name, destination = service.store.new_upload(filename)
        size = 0
        saved = False
        try:
            with destination.open("xb") as target:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        return JSONResponse({"error": "上传文件超过大小限制"}, status_code=413)
                    target.write(chunk)
            if not size:
                raise ValueError("文件为空")
            await run_in_threadpool(validate_upload, destination)
            result = service.store.add_file(file_id, name, destination)
            saved = True
            return result
        finally:
            if not saved:
                destination.unlink(missing_ok=True)

    @app.get("/api/v1/files/{file_id}")
    def download(file_id: str):
        record = service.store.file(file_id)
        return FileResponse(
            record["path"],
            media_type=record["media_type"],
            filename=record["name"],
            content_disposition_type="attachment",
        )

    @app.post("/api/v1/files/{file_id}/download")
    def prepare_download(file_id: str):
        record = service.store.file(file_id)
        token = secrets.token_urlsafe(32)
        expires = time.time() + 3600
        with environment_lock:
            for old, value in list(downloads.items()):
                if value["expires"] < time.time():
                    downloads.pop(old, None)
            if len(downloads) >= 2048:
                downloads.pop(next(iter(downloads)))
            downloads[token] = {"file_id": file_id, "expires": expires, "name": record["name"]}
        return {"download_url": f"/api/v1/downloads/{token}/{quote(record['name'], safe='')}",
                "filename": record["name"], "expires_at": expires}

    @app.api_route("/api/v1/downloads/{token}/{filename:path}", methods=["GET", "HEAD"])
    def named_download(token: str, filename: str):
        with environment_lock:
            grant = downloads.get(token)
            if not grant or grant["expires"] <= time.time() or filename != grant["name"]:
                raise KeyError("下载链接已失效，请回到结果区重新下载")
            file_id = grant["file_id"]
        return download(file_id)

    @app.post("/api/v1/jobs", status_code=202)
    def submit(body: JobRequest):
        return service.submit(body.tool, body.inputs, body.parameters)

    @app.get("/api/v1/jobs")
    def jobs(limit: int = 50, include_active: bool = False):
        return {"jobs": service.store.jobs(max(1, min(limit, 100)), include_active=include_active)}

    @app.get("/api/v1/jobs/{job_id}")
    def job(job_id: str):
        return service.store.job(job_id)

    @app.post("/api/v1/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        return service.cancel(job_id)

    if mcp_app is not None:
        app.mount("/mcp", mcp_app)
    if settings.webui:
        web = Path(__file__).with_name("web")
        app.mount("/ui", StaticFiles(directory=web), name="webui")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(web / "index.html")

        @app.get("/jobs", include_in_schema=False)
        def jobs_page():
            return FileResponse(web / "index.html")

        @app.get("/status", include_in_schema=False)
        def status_page():
            return FileResponse(web / "index.html")

        @app.get("/{tool_name}", include_in_schema=False)
        def tool_page(tool_name: str):
            if tool_name not in REGISTRY:
                return JSONResponse({"error": "未知页面"}, status_code=404)
            return FileResponse(web / "index.html")

    original_openapi = app.openapi

    def openapi():
        specification = original_openapi()
        specification.setdefault("components", {}).setdefault("securitySchemes", {})[
            "BearerAuth"
        ] = {"type": "http", "scheme": "bearer"}
        for path, operations in specification["paths"].items():
            if path.startswith("/api/") and not path.startswith("/api/v1/downloads/"):
                for operation in operations.values():
                    if isinstance(operation, dict):
                        operation["security"] = [{"BearerAuth": []}]
        return specification

    app.openapi = openapi
    return app


def main():
    parser = argparse.ArgumentParser(description="启动 Open MediaKit API / WebUI")
    parser.add_argument("--host", default=os.getenv("OPEN_MEDIAKIT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("OPEN_MEDIAKIT_PORT", "8000")))
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--queue-backend", choices=["local", "redis"])
    parser.add_argument("--no-webui", action="store_true")
    parser.add_argument("--mcp", action="store_true", help="在 /mcp/ 挂载 Streamable HTTP MCP")
    parser.add_argument("--skip-startup-check", action="store_true", help="启动前不打印环境自检")
    args = parser.parse_args()
    settings = Settings(webui=not args.no_webui, mcp=args.mcp)
    if args.queue_backend:
        settings.queue_backend = args.queue_backend
    if args.data_dir:
        settings.data_dir = args.data_dir.expanduser().resolve()
    if args.host not in {"127.0.0.1", "localhost", "::1"} and not settings.api_key:
        parser.error("对外监听必须设置 OPEN_MEDIAKIT_API_KEY；本机使用默认 127.0.0.1")
    configuration.configure(settings.data_dir / "settings.json")
    if not args.skip_startup_check:
        from .interfaces_cli import doctor, startup_report

        print(startup_report(doctor()), flush=True)
    import uvicorn

    uvicorn.run(create_app(settings), host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
