# Contributing

Use Python 3.11–3.14 and install FFmpeg / FFprobe with H.264 and AAC support.

```bash
uv sync --group dev
uv run ruff check src tests scripts
uv run pytest
uv build
uv run python scripts/verify_dist.py
```

For API, WebUI or MCP changes, install the interface extras and keep the environment while checking:

```bash
uv sync --extra server --extra mcp
uv run --no-sync ruff check src tests scripts
uv run --no-sync pytest -q
node --check src/open_mediakit/web/app.js
```

Without FastAPI installed, the interface test module skips. Do not report interface validation based only on the base environment. CI installs the server, mcp and service extras before pytest, then builds and runs `scripts/verify_dist.py`. Desktop browser flows and Ubuntu GPU-container installation have been checked. The currently supported installation path and platform verification boundaries are documented in [deployment](docs/deployment.md) and the [Ubuntu installation guide](docs/installation.md).

The lockfile records the PyPI index at `https://pypi.org/simple`. If `uv sync --locked` says that index is no longer configured, unset `UV_DEFAULT_INDEX` for that command.

Keep processing independent of hosted accounts and services. Load optional inference dependencies lazily, and make model downloads explicit setup operations. The WebUI prepare button is one of those operations: it may install allowlisted packages into the shared Python environment, acquire portable programs, or download catalogued models, and media jobs must not call it. Do not add network fallbacks to media processing.

Use four-space Python indentation, descriptive `snake_case` functions and modules, and `PascalCase` classes. Preserve notices in third-party inference code. Avoid reformatting vendored network implementations unnecessarily.

Put regression tests in `tests/test_*.py`. Use generated temporary fixtures; cover observable media properties and failure handling. Real-model tests must skip when optional dependencies or local models are absent. Do not download weights during tests. Browser utility and draft-state tests use `node --test browser/tests/*.test.mjs`. The desktop interaction check is `browser/e2e/workspace.check.js`; `browser/e2e/run.mjs` runs it with optional Playwright against a running service in an isolated context. See `browser/README.md`. It generates media fixtures and does not download models. Preparation and settings checks intercept setup/import writes; runtime tests mock commands and block network access.

Real inference checks are opt-in: prepare the five fixed model artifacts, install the relevant Torch extras, then run `OPEN_MEDIAKIT_TEST_MODELS=1 uv run --extra local-upscale --extra subtitle-removal --extra image-inpaint pytest tests/test_local_models.py`. These checks use synthetic inputs and do not establish output quality on real media.

Use focused, imperative commit subjects, optionally prefixed by `feat:`, `fix:`, or `docs:`. Pull requests should describe the user-visible change and verification, link relevant issues, and include screenshots when adding visible interfaces.

Update README and relevant tool/model docs with behavior or configuration changes. A new model must have its upstream source, separate code/weight license information, local preparation instructions, and a checksum when a fixed artifact is supported. Keep weights, downloaded runtimes, credentials and user media out of commits and release archives.

Keep tool names and parameter schemas in `registry.py` as the shared interface contract. Remote requests use uploaded file IDs; local CLI/Python calls use paths. Preserve subprocess group handling and MCP stdout discipline when changing execution code.

Service-mode integration tests (`tests/test_redis_queue.py`) require Linux/macOS, the `service` extra and a `redis-server` executable. They start isolated loopback Redis instances and independent worker processes, generate image fixtures, and cover concurrent execution, API restart, cancellation, timeouts, supervisor death, Redis restart and dispatch recovery. Run `uv sync --extra server --extra mcp --extra service` then `uv run --no-sync pytest -q`; no models are downloaded. CI installs Redis so these checks run rather than skip.

The Ubuntu installer is `install.sh` plus `scripts/install.py`. Its `--plan` mode must remain read-only and must not probe download sources. Installer tests mock system changes; real installation checks need a separate prefix, ports and service names, must preserve any reused Torch installation, and must remove their temporary services/environments afterward. Keep model downloads explicit. Download tests use synthetic responses and cover source selection, retries, resume, certificate failures and accepted-request recovery. Close isolated browser contexts and temporary test services when finished.

## Publishing a release

Update the version in pyproject.toml and the Python package, refresh uv.lock and put a dated heading such as `## 0.2.0 — 2026-12-15` first in CHANGELOG.md. Preview the notes with `uv run python scripts/release_notes.py v0.2.0` using the target tag. Build in a clean checkout and verify the archives. After main passes Checks, push an annotated tag for that commit. A v-prefixed tag triggers the release job in Checks after the test matrix and browser utilities pass. It publishes the wheel, source archive and SHA256SUMS to GitHub Releases. Verify downloaded assets with `sha256sum -c SHA256SUMS` or `shasum -a 256 -c SHA256SUMS` on macOS.
