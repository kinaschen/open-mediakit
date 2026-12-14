"""Official MCP SDK adapters: stdio bridge and mounted Streamable HTTP."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import WithJsonSchema

from . import __version__
from .client import Client
from .registry import get_tool, list_tools


def allowed_names():
    domains = {
        x.strip() for x in os.getenv("OPEN_MEDIAKIT_MCP_DOMAINS", "").split(",") if x.strip()
    }
    names = {x.strip() for x in os.getenv("OPEN_MEDIAKIT_MCP_TOOLS", "").split(",") if x.strip()}
    return {
        tool["name"]
        for tool in list_tools()
        if (not domains or tool["domain"] in domains) and (not names or tool["name"] in names)
    }


def build_mcp(service=None, client=None, *, local_files=False):
    client = client or (None if service else Client())
    names = allowed_names()
    server = MCPServer(
        "Open MediaKit",
        version=__version__,
        instructions="Discover media tools and schemas, submit a job, query its ID until terminal, and return artifacts. A job ID is not a completed result. Use list_media_jobs to find an existing task and media_queue_status to diagnose waiting; never resubmit because of a wait timeout or zero workers. The configured API selects local or Redis execution; MCP clients do not connect to Redis. Tools operate on uploaded file IDs; no automatic model downloads or cloud fallback.",
    )

    def permit(name):
        if name not in names:
            raise ValueError("该工具未在此 MCP 配置中启用")

    def submit(name, inputs, parameters):
        permit(name)
        if service:
            return service.submit(name, inputs, parameters or {})
        return client.submit(name, inputs, parameters or {})

    @server.tool(
        structured_output=True,
        name="list_media_tools",
        description="按 image/video/audio 能力域发现工具与输入参数 Schema。",
    )
    def discover(domain: str | None = None) -> dict[str, Any]:
        tools = list_tools(domain) if service else client.tools(domain)["tools"]
        return {"tools": [tool for tool in tools if tool["name"] in names]}

    @server.tool(
        structured_output=True,
        name="media_tool_schema",
        description="查看一个已启用工具的参数、默认值和依赖状态。",
    )
    def schema(tool: str) -> dict[str, Any]:
        permit(tool)
        if service:
            return get_tool(tool).schema()
        return client.request("/api/v1/tools/" + tool)

    @server.tool(
        structured_output=True,
        name="submit_media_job",
        description="用上传后的文件 ID 提交处理任务；返回 job ID，随后查询状态。",
    )
    def submit_job(tool: str, inputs: dict, parameters: dict | None = None) -> dict[str, Any]:
        return submit(tool, inputs, parameters)

    @server.tool(
        structured_output=True,
        name="query_media_job",
        description="查询已有任务；succeeded 才表示完成，产物位于 artifacts。不要因等待超时重新提交。",
    )
    def query_job(job_id: str) -> dict[str, Any]:
        return service.store.job(job_id) if service else client.job(job_id)

    @server.tool(
        structured_output=True,
        name="list_media_jobs",
        description="列出共享工作空间任务，找回已有任务 ID；include_active 保留全部排队与运行任务，再加 limit 个已结束任务。",
    )
    def list_jobs(limit: int = 50, include_active: bool = True) -> dict[str, Any]:
        if service:
            return {"jobs": service.store.jobs(max(1, min(limit, 100)), include_active=include_active)}
        return client.jobs(limit, include_active=include_active)

    @server.tool(
        structured_output=True,
        name="media_queue_status",
        description="查看本地或 Redis 队列状态。Redis workers 为近期心跳数；0 表示暂未观察到 worker，不能据此重复提交任务或自行启动服务。",
    )
    def queue_status() -> dict[str, Any]:
        return service.queue_status() if service else client.queue()

    @server.tool(
        structured_output=True,
        name="cancel_media_job",
        description="取消排队或运行中的任务及其处理子进程。",
    )
    def cancel_job(job_id: str) -> dict[str, Any]:
        return service.cancel(job_id) if service else client.cancel(job_id)

    for name in sorted(names):
        specification = get_tool(name).schema()

        def make_handler(tool_name, specification):
            def handler(inputs, parameters=None):
                return submit(tool_name, inputs, parameters)

            handler.__annotations__ = {
                "inputs": Annotated[dict, WithJsonSchema(specification["inputs"])],
                "parameters": Annotated[dict | None, WithJsonSchema(specification["parameters"])],
                "return": dict[str, Any],
            }
            return handler

        server.add_tool(
            make_handler(name, specification),
            name=name.replace(".", "_"),
            title=specification["title"],
            structured_output=True,
            description=specification["description"] + " 返回异步任务 ID。",
        )

    if local_files:
        root = Path(os.environ.get("OPEN_MEDIAKIT_IMPORT_ROOT", Path.cwd())).expanduser().resolve()

        def local_path(value):
            path = Path(value).expanduser().resolve()
            if not path.is_relative_to(root):
                raise ValueError("文件路径超出 OPEN_MEDIAKIT_IMPORT_ROOT")
            return path

        @server.tool(
            structured_output=True,
            name="import_media_file",
            description="将允许目录内的本地媒体上传到配置的 API，返回 file ID。远程服务器会收到文件内容。",
        )
        def import_file(path: str) -> dict[str, Any]:
            return client.upload(local_path(path))

        @server.tool(
            structured_output=True,
            name="download_media_file",
            description="将任务产物保存到允许的本地目录，不覆盖已有文件。",
        )
        def download_file(file_id: str, output_path: str) -> dict[str, Any]:
            return client.download(file_id, local_path(output_path))

    return server


def create_http_app(service):
    hosts = os.getenv(
        "OPEN_MEDIAKIT_MCP_ALLOWED_HOSTS",
        "localhost,localhost:*,127.0.0.1,127.0.0.1:*,[::1],[::1]:*",
    )
    origins = os.getenv("OPEN_MEDIAKIT_MCP_ALLOWED_ORIGINS", "")
    return build_mcp(service=service).streamable_http_app(
        streamable_http_path="/",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[x.strip() for x in hosts.split(",") if x.strip()],
            allowed_origins=[x.strip() for x in origins.split(",") if x.strip()],
        ),
    )


def main():
    parser = argparse.ArgumentParser(
        description="Open MediaKit MCP；stdio 桥接 API，HTTP 由统一服务提供"
    )
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--api-url", help="stdio 连接的 API 地址；默认 OPEN_MEDIAKIT_API_URL")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.transport == "streamable-http":
        from .server import Settings, create_app
        import uvicorn

        settings = Settings(mcp=True)
        if args.host not in {"127.0.0.1", "localhost", "::1"} and not settings.api_key:
            parser.error("对外监听必须设置 OPEN_MEDIAKIT_API_KEY")
        uvicorn.run(create_app(settings), host=args.host, port=args.port, workers=1)
    else:
        build_mcp(client=Client(args.api_url), local_files=True).run(transport="stdio")


if __name__ == "__main__":
    main()
