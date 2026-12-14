"""Private subprocess entrypoint; stdout is a job log, never an MCP channel."""

import json
import os
from pathlib import Path
import shutil
import signal
import sys
import threading
import time

from .jobs import Store, identifier, public_result
from .registry import execute
from .progress import reporting, report


def main():
    parent = os.getenv("OPEN_MEDIAKIT_PARENT_PID")
    if parent and os.name == "posix":
        def watch_parent():
            while True:
                if os.getppid() != int(parent):
                    # The supervisor cannot enforce timeout or cancellation any
                    # longer. Stop this entire media process group on its loss.
                    os.killpg(os.getpgrp(), signal.SIGKILL)
                time.sleep(0.5)

        threading.Thread(target=watch_parent, daemon=True).start()
    store = Store(sys.argv[1])
    job_id = identifier(sys.argv[2])
    job = store.job(job_id)
    directory = store.tasks / job_id
    output = directory / "output"
    inputs = {
        key: [store.file(file_id)["path"] for file_id in value]
        if isinstance(value, list)
        else store.file(value)["path"]
        for key, value in job["inputs"].items()
    }
    try:
        with reporting(directory / "progress.json"):
            report("validating", "检查素材与运行环境")
            result = execute(job["tool"], inputs, job["parameters"], output)
            report("saving", "整理处理结果")
        if isinstance(result, Path) and not result.is_relative_to(output):
            # Publish a job-local copy when a tool returns a file outside the job directory.
            shutil.copyfile(result, output / result.name)
        body = {"success": True, "result": public_result(result, output)}
    except Exception as error:
        body = {"success": False, "error": str(error)}
    (directory / "result.json").write_text(
        json.dumps(body, ensure_ascii=False, default=str), encoding="utf-8"
    )
    raise SystemExit(0 if body["success"] else 1)


if __name__ == "__main__":
    main()
