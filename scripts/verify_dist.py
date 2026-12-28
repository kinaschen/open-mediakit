"""Check wheel and sdist contents, then install the wheel built from the sdist."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
PACKAGE_FILES = (
    "web/index.html",
    "web/app.js",
    "web/gestures.js",
    "web/estimate.js",
    "web/style.css",
    "web/dom.js",
    "web/drafts.js",
    "web/tasks.js",
    "web/results.js",
    "web/environment.js",
    "web/workspace.css",
    "web/setup.js",
    "web/setup.css",
    "video_depth.py",
    "video_depth_worker.py",
    "video_depth_setup.py",
    "progress.py",
    "configuration.py",
    "managed_runtimes.py",
    "network.py",
    "model_setup.py",
    "web/settings.js",
    "web/preview.js",
    "web/storage.js",
    "downloads.py",
    "preparation_context.py",
    "readiness.py",
    "selfcheck.py",
    "storage.py",
    "redis_queue.py",
    "workspace_locks.py",
    "model_catalog.json",
    "licenses/THIRD_PARTY_NOTICES.md",
    "licenses/face_parsing_LICENSE.txt",
    "licenses/lama_LICENSE.txt",
    "licenses/STTN-Apache-2.0.txt",
    "licenses/STTN-MIT.txt",
    "licenses/YuNet-MIT.txt",
    "realesrgan_lite/LICENSE",
    "realesrgan_lite/NOTICE.md",
    "skills/open-mediakit/SKILL.md",
    "skills/open-mediakit/references/media.md",
    "skills/open-mediakit/references/remote.md",
)
SDIST_FILES = (
    "docs/CHANGELOG.md",
    "docs/README.en.md",
    ".github/SECURITY.md",
    "src/open_mediakit/video_depth.py",
    "src/open_mediakit/video_depth_worker.py",
    "src/open_mediakit/video_depth_setup.py",
    "docs/CODE_OF_CONDUCT.md",
    "docs/CONTRIBUTING.md",
    "docs/video-depth.md",
    "install.sh",
    "scripts/install.py",
    "src/open_mediakit/network.py",
    "deploy/open-mediakit.service",
    "deploy/open-mediakit-worker@.service",
    "deploy/mediakit.env.example",
    "deploy/nginx.conf.example",
    "skills/open-mediakit/SKILL.md",
    "skills/open-mediakit/references/media.md",
    "skills/open-mediakit/references/remote.md",
    "src/open_mediakit/web/index.html",
    "src/open_mediakit/web/app.js",
    "src/open_mediakit/web/gestures.js",
    "src/open_mediakit/web/estimate.js",
    "src/open_mediakit/web/style.css",
    "src/open_mediakit/web/dom.js",
    "src/open_mediakit/web/drafts.js",
    "src/open_mediakit/web/tasks.js",
    "src/open_mediakit/web/results.js",
    "src/open_mediakit/web/environment.js",
    "src/open_mediakit/web/workspace.css",
    "src/open_mediakit/web/setup.js",
    "src/open_mediakit/web/setup.css",
    "src/open_mediakit/web/settings.js",
    "src/open_mediakit/configuration.py",
    "src/open_mediakit/managed_runtimes.py",
    "src/open_mediakit/model_setup.py",
    "browser/e2e/workspace.check.js",
    "browser/e2e/preparation.check.js",
    "browser/e2e/settings.check.js",
    "browser/e2e/installation.check.js",
    "browser/e2e/guide.check.js",
    "browser/e2e/product.check.js",
    "src/open_mediakit/web/preview.js",
    "src/open_mediakit/web/storage.js",
    "src/open_mediakit/downloads.py",
    "src/open_mediakit/preparation_context.py",
    "src/open_mediakit/readiness.py",
    "src/open_mediakit/selfcheck.py",
    "src/open_mediakit/storage.py",
    "browser/e2e/run.mjs",
    "src/open_mediakit/model_catalog.json",
    "src/open_mediakit/realesrgan_lite/LICENSE",
    "src/open_mediakit/realesrgan_lite/NOTICE.md",
    "licenses/face_parsing_LICENSE.txt",
    "licenses/lama_LICENSE.txt",
    "licenses/STTN-Apache-2.0.txt",
    "licenses/STTN-MIT.txt",
    "licenses/YuNet-MIT.txt",
    "licenses/THIRD_PARTY_NOTICES.md",
    "models/README.md",
    "pyproject.toml",
)
WEIGHT_SUFFIXES = {".pth", ".pt", ".onnx", ".bin", ".th", ".pyc", ".pyo"}
TEXT_SUFFIXES = {".py", ".md", ".toml", ".yml", ".yaml", ".json", ".html", ".js", ".css", ".txt", ".mjs"}
# Assemble markers at runtime so this checker does not embed a local home path.
FORBIDDEN_TEXT = ("/" + "Users" + "/", "\\" + "Users" + "\\")


def fail(message):
    raise SystemExit(message)


def project_version():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["project"]["version"]


def member_problem(name):
    lowered = name.replace("\\", "/").lower()
    filename = lowered.rsplit("/", 1)[-1]
    if filename in {".env"} or filename.startswith(".env."):
        return "environment file"
    if any(part in lowered for part in ("__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "node_modules")):
        return "local cache"
    if "/users/" in f"/{lowered}" or lowered.startswith("users/"):
        return "local home path"
    if filename.endswith(tuple(WEIGHT_SUFFIXES)):
        return "weight, bytecode, or binary artifact"
    return None


def text_problem(name, payload):
    if Path(name).suffix.lower() not in TEXT_SUFFIXES or len(payload) > 2_000_000:
        return None
    text = payload.decode("utf-8", errors="replace")
    for marker in FORBIDDEN_TEXT:
        if marker in text:
            return marker
    return None


def require_suffixes(names, required, label):
    missing = [item for item in required if not any(name.endswith(item) for name in names)]
    if missing:
        fail(f"{label} is missing: {', '.join(missing)}")


def check_members(label, entries):
    names = []
    for name, payload in entries:
        names.append(name)
        problem = member_problem(name)
        if problem:
            fail(f"{label} contains {problem}: {name}")
        marker = text_problem(name, payload)
        if marker:
            fail(f"{label} file {name} contains {marker}")
    return names


def wheel_entries(path):
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            yield info.filename, archive.read(info)


def sdist_entries(path):
    with tarfile.open(path) as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            extracted = archive.extractfile(member)
            yield member.name, extracted.read() if extracted is not None else b""


def check_wheel(path):
    names = check_members(path.name, wheel_entries(path))
    require_suffixes(names, tuple(f"open_mediakit/{item}" for item in PACKAGE_FILES), path.name)


def check_sdist(path):
    names = check_members(path.name, sdist_entries(path))
    require_suffixes(names, SDIST_FILES, path.name)


def run(command, cwd=None):
    result = subprocess.run(command, cwd=cwd, text=True, capture_output=True)
    if result.returncode != 0:
        fail(
            f"command failed ({result.returncode}): {' '.join(command)}\n"
            f"{result.stdout}\n{result.stderr}"
        )
    return result


def venv_executable(venv, name):
    folder = "Scripts" if os.name == "nt" else "bin"
    suffix = ".exe" if os.name == "nt" and name == "python" else ""
    return venv / folder / f"{name}{suffix}"


def install_smoke(wheel, version):
    with tempfile.TemporaryDirectory(prefix="open-mediakit-install-") as temporary:
        root = Path(temporary)
        venv = root / "venv"
        run(["uv", "venv", str(venv), "--python", sys.executable])
        python = venv_executable(venv, "python")
        run(["uv", "pip", "install", "--python", str(python), str(wheel)])
        required = ", ".join(repr(item) for item in PACKAGE_FILES)
        run(
            [
                str(python),
                "-c",
                (
                    "import open_mediakit\n"
                    "from pathlib import Path\n"
                    f"assert open_mediakit.__version__ == {version!r}\n"
                    "root = Path(open_mediakit.__file__).resolve().parent\n"
                    f"required = [{required}]\n"
                    "missing = [item for item in required if not (root / item).is_file()]\n"
                    "assert not missing, missing\n"
                    "weights = [str(path) for path in root.rglob('*') "
                    "if path.suffix.lower() in {'.pth', '.pt', '.onnx', '.bin'}]\n"
                    "assert not weights, weights\n"
                ),
            ]
        )
        mediakit = venv_executable(venv, "mediakit")
        # A base install must still expose help without importing the optional
        # Redis client or requiring a running broker.
        run([str(mediakit), "worker", "--help"])
        tools = run([str(mediakit), "tools", "--domain", "image"])
        if "image.edit" not in tools.stdout:
            fail("installed mediakit tools did not list image.edit")
        parent = root / "skill-parent"
        parent.mkdir()
        run([str(mediakit), "skills", "install", "--path", str(parent)])
        installed = parent / "open-mediakit" / "SKILL.md"
        if not installed.is_file():
            fail("skill install did not write SKILL.md")


def wheel_from_sdist(sdist):
    with tempfile.TemporaryDirectory(prefix="open-mediakit-sdist-") as temporary:
        root = Path(temporary)
        with tarfile.open(sdist) as archive:
            archive.extractall(root, filter="data")
        projects = [path.parent for path in root.rglob("pyproject.toml")]
        if len(projects) != 1:
            fail(f"expected one project in {sdist.name}, found {len(projects)}")
        output = root / "wheel"
        run(["uv", "build", "--wheel", "--out-dir", str(output), str(projects[0])])
        wheels = list(output.glob("*.whl"))
        if len(wheels) != 1:
            fail(f"sdist rebuild produced {len(wheels)} wheels")
        check_wheel(wheels[0])
        install_smoke(wheels[0], project_version())


def main():
    version = project_version()
    if not DIST.is_dir():
        fail("dist/ does not exist; run uv build first")
    wheels = sorted(DIST.glob(f"open_mediakit-{version}-*.whl"))
    sdists = sorted(DIST.glob(f"open_mediakit-{version}.tar.gz"))
    extras = sorted(
        path.name
        for path in DIST.iterdir()
        if path.name not in {item.name for item in (*wheels, *sdists)}
        and (path.suffix == ".whl" or path.name.endswith(".tar.gz"))
    )
    if extras:
        fail(f"dist/ contains archives other than {version}: {', '.join(extras)}")
    if len(wheels) != 1 or len(sdists) != 1:
        fail(f"expected one wheel and one sdist for {version} in dist/")
    check_wheel(wheels[0])
    check_sdist(sdists[0])
    wheel_from_sdist(sdists[0])
    print(f"verified {wheels[0].name} and {sdists[0].name}")


if __name__ == "__main__":
    main()
