---
name: open-mediakit
description: Process local images, video and audio with Open MediaKit, including edits, format and size exports, clip extraction, merging, frame extraction, local enhancement and transcription. Use when the user wants media files transformed or an existing processing task checked.
---
# Open MediaKit

Use the installed `mediakit` command or configured MCP tools. Discover the actual tool schema before constructing an unfamiliar call; do not infer that all advertised optional models are ready.

- For local processing, use `mediakit doctor`, `mediakit tools --domain image` (or `video` / `audio`) and `mediakit schema TOOL`. For remote processing, discover the server's tools and schemas through remote CLI or MCP; a local doctor report does not establish remote model readiness.
- For local files, use `mediakit run TOOL --inputs '{"image":"/absolute/input.png"}' --parameters '{...}' --output-dir /new/output`. Paths belong in inputs; output paths are controlled by the caller.
- For an HTTP deployment, upload files first; then submit a task using the returned file IDs. Use `mediakit remote --help` or [remote usage](references/remote.md).
- A returned task ID means accepted, not completed. Query the same task until succeeded, failed or cancelled; a client timeout does not authorize resubmission. Preserve the existing task ID and report the last observed status.
- If a remote task stays queued or its ID was lost, use the queue diagnostics and task listing in [remote usage](references/remote.md). Local and Redis execution use the same API/MCP contract; callers need the API address, not Redis credentials.
- Do not overwrite inputs, download missing models, enable external backends or transmit local media to another server unless that action is within the user's request. Remote mode uploads files to the configured server; local processing does not imply remote upload authorization.
- Report final artifacts and relevant processing limits. Do not claim model repair reconstructs true detail or that face detection guarantees complete anonymization.

Use [media guidance](references/media.md) for selecting image, video and audio workflows.
