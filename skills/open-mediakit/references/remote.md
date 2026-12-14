# Remote calls

For authorized Ubuntu server setup, the source distribution provides `sudo bash install.sh` and a read-only `python3 scripts/install.py --plan`. The wizard installs basic interfaces, reuses a shared Python/Torch environment and prints a protected access token; it does not download models. Model preparation and network-source settings remain explicit actions on the Model & Environment page. If a preparation POST response is lost, query `GET /api/v1/setup` for an accepted record before considering another write.

Configure `OPEN_MEDIAKIT_API_URL` and, when required, `OPEN_MEDIAKIT_API_KEY` in the environment. Do not place credentials in task parameters or shared transcripts.

Use `mediakit remote upload INPUT` to obtain a file ID, `mediakit remote submit TOOL --inputs '{"image":"FILE_ID"}' --parameters '{...}'` to obtain a job ID, and `mediakit remote job JOB_ID --wait` to poll without resubmitting. Download the returned artifact with `mediakit remote download FILE_ID -o OUTPUT`.

MCP exposes discovery, job submission/query/cancellation and direct per-tool submission using the same file IDs. The local stdio adapter can import an authorized file; an HTTP MCP server accepts only uploaded file IDs. A failed task is distinct from an HTTP or MCP transport error.

For task tracking and queue diagnosis:

| Need | Remote CLI | MCP |
| --- | --- | --- |
| Find existing tasks | `mediakit remote jobs --include-active --limit 50` | `list_media_jobs(limit=50, include_active=true)` |
| Check dispatch | `mediakit remote queue` | `media_queue_status()` |
| Query a known task | `mediakit remote job JOB_ID` | `query_media_job(job_id=...)` |
| Cancel when requested | `mediakit remote cancel JOB_ID` | `cancel_media_job(job_id=...)` |

The Python client has `Client.jobs(limit=50, include_active=True)` and `Client.queue()`. HTTP uses `GET /api/v1/jobs?limit=50&include_active=true` and `GET /api/v1/queue`. Listings cover the shared workspace, not only the current caller; correlate source names, tool, parameters and timestamps before adopting an existing task.

The server chooses the execution mode. Default local mode processes one task at a time. Optional Redis mode runs independent workers on the same Linux/macOS host as the API, sharing its data directory. These modes use identical file IDs, job IDs, status values and downloads; an Agent client does not connect to Redis or need the service extra. A stdio bridge can run on a different machine, including Windows, while using a Redis-mode API.

In Redis mode, `connected` describes Redis connectivity and `workers` counts heartbeats within the last fifteen seconds; it is not a count of idle workers. Zero workers or a disconnected queue explains possible delay but does not prove task failure. Running media can continue during a Redis outage, and accepted queued tasks are recovered from the SQLite ledger after connectivity returns. Keep the task ID and report the observed state; start/restart workers or change infrastructure only when that administration is within the user's request.

Restarting a Redis-mode API does not cancel independent workers. Stopping a worker normally cancels its current task; after an unexpected worker exit, a live or subsequently started worker marks the interrupted task failed without automatic retry. Cancellation may become visible before the media process finishes exiting. Only `succeeded` is a completed result; polling or transport errors do not change the task's status.
