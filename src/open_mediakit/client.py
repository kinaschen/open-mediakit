"""Remote API client using the standard library. Never resubmits a timed-out job."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from .jobs import TERMINAL, identifier
from .paths import input_file, output_file


class Client:
    def __init__(self, base_url=None, api_key=None, *, timeout=60):
        self.base_url = (
            base_url or os.getenv("OPEN_MEDIAKIT_API_URL", "http://127.0.0.1:8000")
        ).rstrip("/")
        parsed = urlparse(self.base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username
            or parsed.password
        ):
            raise ValueError("API 地址必须是无内嵌凭证的 HTTP / HTTPS URL")
        self.api_key = api_key if api_key is not None else os.getenv("OPEN_MEDIAKIT_API_KEY", "")
        self.timeout = timeout

    def request(self, path, *, method="GET", body=None, data=None, headers=None, raw=False):
        combined = {"Accept": "application/json", **(headers or {})}
        if self.api_key:
            combined["Authorization"] = f"Bearer {self.api_key}"
        if body is not None:
            data = json.dumps(body, allow_nan=False).encode("utf-8")
            combined["Content-Type"] = "application/json"
        request = Request(self.base_url + path, data=data, headers=combined, method=method)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                if raw:
                    return response.read()
                return json.load(response)
        except HTTPError as error:
            try:
                detail = json.load(error)
            except (ValueError, OSError):
                detail = {"error": f"HTTP {error.code}"}
            raise RuntimeError(detail.get("error", detail.get("detail", str(error.code)))) from None

    def tools(self, domain=None):
        return self.request(
            "/api/v1/tools" + ("?" + urlencode({"domain": domain}) if domain else "")
        )

    def upload(self, path):
        source = input_file(path)
        with source.open("rb") as stream:
            return self.request(
                "/api/v1/files?" + urlencode({"filename": source.name}),
                method="POST",
                data=stream,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(source.stat().st_size),
                },
            )

    def submit(self, tool, inputs, parameters=None):
        return self.request(
            "/api/v1/jobs",
            method="POST",
            body={"tool": tool, "inputs": inputs, "parameters": parameters or {}},
        )

    def job(self, job_id):
        return self.request("/api/v1/jobs/" + identifier(job_id))

    def jobs(self, limit=50, *, include_active=False):
        return self.request("/api/v1/jobs?" + urlencode({
            "limit": limit, "include_active": str(include_active).lower(),
        }))

    def queue(self):
        return self.request("/api/v1/queue")

    def cancel(self, job_id):
        return self.request("/api/v1/jobs/" + identifier(job_id) + "/cancel", method="POST")

    def wait(self, job_id, *, timeout=7200, interval=1):
        started = time.monotonic()
        while True:
            job = self.job(job_id)
            if job["status"] in TERMINAL:
                return job
            if time.monotonic() - started >= timeout:
                raise TimeoutError(
                    f"等待超时；任务 {job_id} 状态为 {job['status']}，未取消或重新提交"
                )
            time.sleep(interval)

    def download(self, file_id, destination):
        # Stream to a temporary file rather than retaining a complete video in memory.
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        request = Request(self.base_url + "/api/v1/files/" + identifier(file_id), headers=headers)
        with output_file(destination) as temporary:
            try:
                with (
                    urlopen(request, timeout=self.timeout) as response,
                    temporary.open("wb") as target,
                ):
                    while chunk := response.read(1024 * 1024):
                        target.write(chunk)
            except HTTPError as error:
                raise RuntimeError(f"下载失败：HTTP {error.code}") from None
        return {"output_path": str(Path(destination).expanduser().resolve())}
