"""Import known model files from a local directory; no network or platform dependency."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description="校验并导入本地模型文件；不联网")
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path,
                        default=Path(os.environ.get("OPEN_MEDIAKIT_MODEL_DIR", "models")))
    parser.add_argument("--model", help="只导入指定模型 ID")
    args = parser.parse_args()
    catalog_path = Path(__file__).resolve().parents[1] / "src/open_mediakit/model_catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    if args.model and not any(item["id"] == args.model and item["artifacts"] for item in catalog):
        parser.error("此模型 ID 不支持单文件导入，请按模型说明单独准备")
    source, target = args.source.expanduser().resolve(), args.output.expanduser().resolve()
    if not source.is_dir():
        parser.error("来源必须是已准备模型的本地目录")
    target.mkdir(parents=True, exist_ok=True)
    imported = 0
    for item in catalog:
        if args.model and item["id"] != args.model:
            continue
        for artifact in item["artifacts"]:
            origin, destination = source / artifact["file"], target / artifact["file"]
            if not origin.is_file():
                continue
            if digest(origin) != artifact["sha256"]:
                parser.error(f"来源文件校验失败：{origin.name}")
            if destination.exists():
                if digest(destination) != artifact["sha256"]:
                    parser.error(f"目标存在不同文件，拒绝覆盖：{destination}")
            else:
                with tempfile.TemporaryDirectory(prefix=".model-import-", dir=target) as folder:
                    temporary = Path(folder) / artifact["file"]
                    shutil.copyfile(origin, temporary)
                    if digest(temporary) != artifact["sha256"]:
                        parser.error(f"复制校验失败：{origin.name}")
                    temporary.replace(destination)
            imported += 1
            print(f"OK {item['id']}: {destination}")
    if not imported:
        parser.error("来源目录没有匹配的模型文件")


if __name__ == "__main__":
    main()
