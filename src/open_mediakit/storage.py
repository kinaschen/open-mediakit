"""Workspace usage and previewed cleanup of completed jobs and unused files."""
import json
import os
from pathlib import Path
import secrets
import shutil
import time

from .configuration import runtime_directory, get as setting
from .models import model_directory


def disk_size(path):
    path = Path(path)
    if path.is_symlink():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    if path.is_dir():
        for root, directories, files in os.walk(path, followlinks=False):
            directories[:] = [name for name in directories if not (Path(root) / name).is_symlink()]
            for name in files:
                file = Path(root) / name
                try:
                    if not file.is_symlink():
                        total += file.stat().st_size
                except OSError:
                    pass
    return total


class StorageManager:
    def __init__(self, service):
        self.service = service
        self.store = service.store
        self._plans = {}

    def protected_paths(self):
        from .models import catalog, model_file
        from .offline_asr import model_directory as asr_directory, vad_directory
        from .audio_separation import repository_directory

        protected = [self.store.uploads, self.store.tasks, model_directory(), asr_directory(),
                     vad_directory(), repository_directory(), runtime_directory()]
        protected += [model_file(entry["file"]) for model in catalog() for entry in model.get("artifacts", [])]
        protected += [Path(value).expanduser().absolute() for name in ("OPEN_MEDIAKIT_PYTHON",) if (value := setting(name))]
        return protected

    def cache_paths(self):
        candidates = [self.store.root / "downloads", runtime_directory() / "cache"]
        protected = self.protected_paths()
        return [path for path in candidates if not path.is_symlink()
                and not any(folder.is_relative_to(path) for folder in protected)]

    def usage(self):
        runtime = runtime_directory()
        models = model_directory()
        runtime_bytes = disk_size(runtime)
        model_bytes = disk_size(models)
        if runtime.is_relative_to(models):
            model_bytes = max(0, model_bytes - runtime_bytes)
        return {"uploads": disk_size(self.store.uploads), "results": disk_size(self.store.tasks),
                "download_cache": sum(disk_size(path) for path in self.cache_paths()),
                "models": model_bytes, "runtimes": runtime_bytes,
                "free_bytes": shutil.disk_usage(self.store.root).free}

    def _selection(self, days, cache):
        cutoff = time.time() - days * 86400
        with self.store.connect() as db:
            jobs = [dict(row) for row in db.execute("SELECT id,status,inputs,updated FROM jobs")]
            files = [dict(row) for row in db.execute("SELECT id,path,name,job_id,created FROM files")]
        candidates = {job["id"] for job in jobs if job["status"] in {"succeeded", "failed", "cancelled"}
                      and job["updated"] < cutoff}
        # A remote cancellation becomes visible before its worker has reaped the
        # processing tree. Keep its input and output files until it really exits.
        candidates = {job_id for job_id in candidates if not self.service.job_busy(job_id)}
        protected_paths = self.protected_paths()
        candidates = {job_id for job_id in candidates if not any(path.is_relative_to(self.store.tasks / job_id) for path in protected_paths)}
        inputs = {}
        for job in jobs:
            inputs[job["id"]] = {file_id for value in json.loads(job["inputs"]).values()
                                 for file_id in (value if isinstance(value, list) else [value])}
        while True:
            referenced = set().union(*(value for key, value in inputs.items() if key not in candidates)) if inputs else set()
            protected = {file["job_id"] for file in files if file["id"] in referenced}
            reduced = candidates - protected
            if reduced == candidates:
                break
            candidates = reduced
        referenced = set().union(*(value for key, value in inputs.items() if key not in candidates)) if inputs else set()
        unused = [file for file in files if file["job_id"] is None and file["id"] not in referenced
                  and file["created"] < cutoff and Path(file["path"]) not in protected_paths]
        paths = [self.store.tasks / job_id for job_id in sorted(candidates)]
        for file in unused:
            path = Path(file["path"])
            # Uploads are flat, generated file IDs. Never follow DB paths elsewhere.
            if path.parent == self.store.uploads and not path.is_symlink():
                paths.append(path)
        if cache:
            paths.extend(self.cache_paths())
        return {"job_ids": sorted(candidates), "file_ids": [file["id"] for file in unused],
                "paths": paths, "protected_jobs": len(jobs) - len(candidates),
                "bytes": sum(disk_size(path) for path in paths)}

    def preview(self, days=30, cache=False):
        if type(days) is not int or not 0 <= days <= 3650 or type(cache) is not bool:
            raise ValueError("保留天数须为 0～3650 的整数")
        with self.service._mutex:
            selected = self._selection(days, cache)
            plan_id = secrets.token_urlsafe(20)
            self._plans = {key: value for key, value in self._plans.items() if value["expires"] > time.time()}
            self._plans[plan_id] = {"days": days, "cache": cache, "job_ids": selected["job_ids"],
                                    "file_ids": selected["file_ids"], "paths": [str(path) for path in selected["paths"]],
                                    "expires": time.time() + 600}
            return {"id": plan_id, "jobs": len(selected["job_ids"]), "unused_files": len(selected["file_ids"]),
                    "bytes": selected["bytes"], "protected_jobs": selected["protected_jobs"],
                    "cache": cache, "days": days}

    def cleanup(self, plan_id):
        if not isinstance(plan_id, str) or len(plan_id) > 100:
            raise ValueError("无效的清理预览")
        with self.service._mutex:
            plan = self._plans.get(plan_id)
            if not plan or plan["expires"] <= time.time():
                raise ValueError("清理预览已失效，请重新预览")
            current = self._selection(plan["days"], plan["cache"])
            if (current["job_ids"] != plan["job_ids"] or current["file_ids"] != plan["file_ids"]
                    or [str(path) for path in current["paths"]] != plan["paths"]):
                raise ValueError("任务或引用关系已变化，请重新预览清理范围")
            # Move within the data filesystem before committing DB deletions, so a
            # failure can restore the original workspace without partial cleanup.
            trash = self.store.root / ".cleanup" / secrets.token_hex(12)
            trash.mkdir(parents=True)
            moved = []
            try:
                with self.store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for index, path in enumerate(current["paths"]):
                        if not path.exists() or path.is_symlink():
                            continue
                        # Package caches may be on another filesystem; leave those
                        # for a separate, explicitly selected cache removal below.
                        try:
                            target = trash / str(index)
                            path.replace(target)
                            moved.append((path, target))
                        except OSError:
                            if path not in self.cache_paths():
                                raise
                    for job_id in current["job_ids"]:
                        db.execute("DELETE FROM files WHERE job_id=?", (job_id,))
                        db.execute("DELETE FROM jobs WHERE id=? AND status IN ('succeeded','failed','cancelled')", (job_id,))
                    for file_id in current["file_ids"]:
                        db.execute("DELETE FROM files WHERE id=? AND job_id IS NULL", (file_id,))
            except Exception:
                for original, target in reversed(moved):
                    target.replace(original)
                shutil.rmtree(trash, ignore_errors=True)
                raise
            shutil.rmtree(trash)
            if plan["cache"]:
                for path in self.cache_paths():
                    if path.exists() and not path.is_symlink():
                        shutil.rmtree(path)
            self._plans.pop(plan_id, None)
            return {"jobs": len(current["job_ids"]), "unused_files": len(current["file_ids"]),
                    "bytes": current["bytes"]}
