#!/usr/bin/env python3
"""Explicitly download pinned upstream sources and Apache-2.0 Small weights only."""
from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile

from .video_depth import (
    ARCHIVE_SHA256, PERSON_SHA256, PERSON_WEIGHTS, UPSTREAM_REVISION, WEIGHTS_REVISION, WEIGHTS_SHA256,
    file_sha256, model_root, source_files,
)


def copy_or_download(local, url, destination, expected, *, allow_download=False, progress=print):
    if local:
        shutil.copyfile(local, destination)
    else:
        if not allow_download:
            raise ValueError("缺少本地文件；联网准备须显式传 --download")
        from .downloads import download

        download(url, destination, progress, maximum=512 * 1024**2)
    if file_sha256(destination) != expected:
        raise ValueError(f"文件 SHA-256 校验失败：{destination.name}")


def prepare(root, *, source_archive=None, weights_file=None, allow_download=False, progress=print):
    root = Path(root).expanduser().resolve()
    if root.exists():
        manifest = json.loads((root / "manifest.json").read_text())
        if (manifest["revision"] == UPSTREAM_REVISION
                and file_sha256(root / "video_depth_anything_vits.pth") == WEIGHTS_SHA256
                and manifest["weights_sha256"] == WEIGHTS_SHA256
                and all(file_sha256(path) == digest for path, digest in source_files(root, manifest))):
            progress(f"Small 模型已准备且校验通过：{root}")
            return
        raise ValueError("模型目录内容不匹配，请先将原目录移走再重新准备")
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="video-depth-prepare-", dir=root.parent) as temporary:
        staging = Path(temporary) / "model"
        staging.mkdir()
        archive = Path(temporary) / "source.tar.gz"
        copy_or_download(source_archive,
                         f"https://codeload.github.com/DepthAnything/Video-Depth-Anything/tar.gz/{UPSTREAM_REVISION}",
                         archive, ARCHIVE_SHA256, allow_download=allow_download, progress=progress)
        source_hashes = {}
        with tarfile.open(archive) as bundle:
            for entry in bundle:
                path = PurePosixPath(entry.name)
                relative = PurePosixPath(*path.parts[1:])
                if (not entry.isfile() or path.is_absolute() or ".." in path.parts
                        or "\\" in entry.name or not relative.parts):
                    continue
                if not (relative.parts[0] == "video_depth_anything"
                        or str(relative) in {"utils/util.py", "LICENSE", "README.md"}):
                    continue
                target = staging / "upstream" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(entry) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
                source_hashes[str(relative)] = file_sha256(target)
        source_files(staging, {"source_sha256": source_hashes})
        weights = staging / "video_depth_anything_vits.pth"
        copy_or_download(weights_file,
                         f"https://huggingface.co/depth-anything/Video-Depth-Anything-Small/resolve/{WEIGHTS_REVISION}/video_depth_anything_vits.pth",
                         weights, WEIGHTS_SHA256, allow_download=allow_download, progress=progress)
        (staging / "manifest.json").write_text(json.dumps({
            "revision": UPSTREAM_REVISION, "weights_revision": WEIGHTS_REVISION,
            "weights_sha256": WEIGHTS_SHA256, "source_sha256": source_hashes,
            "model": "Video-Depth-Anything-Small", "license": "Apache-2.0",
        }, indent=2))
        staging.rename(root)
    progress(f"Small 模型已准备：{root}")


def prepare_person(root, local=None, *, allow_download=False, progress=print):
    target = root / PERSON_WEIGHTS
    if target.exists():
        if file_sha256(target) != PERSON_SHA256:
            raise ValueError("人物分割权重校验失败，请先移走原文件")
        return
    with tempfile.TemporaryDirectory(prefix="person-prepare-", dir=root) as temporary:
        staged = Path(temporary) / PERSON_WEIGHTS
        copy_or_download(local, f"https://download.pytorch.org/models/{PERSON_WEIGHTS}", staged, PERSON_SHA256,
                         allow_download=allow_download, progress=progress)
        staged.replace(target)
    progress(f"人物分割权重已准备：{target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="允许下载固定版本源码与权重")
    parser.add_argument("--root", type=Path, default=model_root())
    parser.add_argument("--source-archive", type=Path, help="使用已下载的固定版本源码归档")
    parser.add_argument("--weights-file", type=Path, help="使用已下载的 Small 权重")
    parser.add_argument("--with-person", action="store_true", help="另行准备仅保留人物所需的分割权重")
    parser.add_argument("--person-weights-file", type=Path, help="从本地文件准备人物分割权重")
    args = parser.parse_args()
    try:
        prepare(args.root.expanduser().resolve(), source_archive=args.source_archive,
                weights_file=args.weights_file, allow_download=args.download)
        if args.with_person or args.person_weights_file:
            prepare_person(args.root.expanduser().resolve(), args.person_weights_file, allow_download=args.download)
    except (OSError, ValueError, KeyError, RuntimeError, tarfile.TarError) as error:
        parser.exit(1, f"模型准备失败：{error}\n")


if __name__ == "__main__":
    main()
