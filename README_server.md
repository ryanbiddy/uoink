# Local Server (`server.py`)

The browser extension talks to this server at `http://127.0.0.1:5179`.
It runs the same yt-dlp + ffmpeg pipeline as the GUI, but exposed as JSON
endpoints with CORS allowed for youtube.com.

## Dependencies

Pure Python stdlib — **no fastapi/flask/uvicorn install required**. Windows
desktop notifications use the built-in PowerShell/NotifyIcon path; no optional
toast package is required.

You also still need the same external tools as the GUI:

```
pip install yt-dlp
winget install Gyan.FFmpeg
```

## Running

Double-click **`start_server.bat`**, or:

```
pythonw server.py
```

(Use `python server.py` instead if you want logs streaming to a console.)

PowerShell equivalent:

```
.\start_server.ps1
```

Verify it's alive at `http://127.0.0.1:5179/ping`. A live helper returns HTTP
200 with `"ok": true`; the full response shape is documented below.

Logs are written to `server.log` next to `server.py`.

## Command line

The repository includes a small `uoink` wrapper. On Windows, replace `uoink`
below with `.\uoink.cmd`; on macOS or Linux, use `./uoink`.

```text
uoink doctor
uoink rebuild-index
uoink search <query>
uoink clips <query>
```

`doctor` prints helper health, schema-migration state, and the existing
diagnostics as JSON. `rebuild-index` runs the existing on-disk rebuild and
accepts an optional corpus root. `search` and `clips` send the query to the
running helper's authenticated HTTP tool registry and print its JSON response.
With no arguments the wrapper starts the helper. Agent subcommands such as
`uoink status`, `uoink tools` and `uoink call` run the agent CLI
(`uoink_cli.py`) instead; see [Connect your agent](docs/connect-your-agent.md).

## Install the Windows watchdog

From the repository or installed Uoink directory, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install-watchdog.ps1
```

The script creates or updates the current user's `Uoink Helper` Scheduled Task.
It starts the helper at logon and, if the process fails, retries three times at
one-minute intervals. Re-run the same command after moving the install folder.
Use `-WhatIf` to inspect the intended registration without changing the task.

Desktop notifications default on. Turn off **Show desktop notifications** in
Dashboard → Settings → Local app to keep background work invisible. Suppressed
events remain in Activity, and Uoink suppresses balloons automatically while a
foreground window covers its monitor. The authenticated settings equivalent is
`POST /settings` with `{"notifications_enabled": false}`; no restart is needed.

## Endpoints

### `GET /ping`

On macOS only, `/ping` and `/health` also return `capabilities`, with
`library_mirror` and `media` entries containing `available`, `code`, and
`reason`. Windows and Linux use the response shape shown below.

Values vary with the installed version, selected Whisper model, downloaded
models, output-root recovery, and corpus state. The response shape is:

```json
{
  "ok": true,
  "version": "<current version>",
  "pid": 1234,
  "supervisor_run_id": null,
  "helper_recovery": {
    "available": false,
    "schema_version": null,
    "status": null,
    "last_exit_code": null,
    "restart_count": null,
    "last_start_at": null,
    "last_stop_at": null,
    "ready_at": null,
    "reason": null,
    "action": null
  },
  "migration_version": 25,
  "migration_pending": false,
  "last_successful_tick_at": "2026-09-04T16:30:00Z",
  "transcription_engine": "whisperx",
  "transcription_worker": {
    "offloaded": true,
    "state": "not_loaded",
    "pid": null,
    "op": null,
    "idle_release_seconds": 120,
    "release_at": null,
    "jobs_run": 0,
    "last_exit": null,
    "line": "Transcription engine: idle (not loaded)."
  },
  "heartbeat": {
    "last_tick_completed_at": "2026-09-04T16:30:00Z",
    "last_successful_tick_at": "2026-09-04T16:30:00Z",
    "last_successful_poll_at": "2026-09-04T16:29:58Z",
    "last_failed_poll_at": null,
    "last_poll_error": null,
    "last_ingest_completed_at": null,
    "last_tick": {"ok": true, "polls": 1, "failed_polls": 0},
    "counts": {"ticks": 12, "polls_ok": 3, "polls_failed": 0, "ingests": 0},
    "tick_interval_sec": 30,
    "freshness": {"state": "fresh", "age_sec": 4.0, "stale_after_sec": 300}
  },
  "whisperx_available": false,
  "whisper_model": "base",
  "whisper_model_downloaded": false,
  "whisperx_model_loaded": false,
  "index_recovering": false,
  "output_root_fallback": false,
  "path_integrity": {
    "ok": true,
    "checked": 0,
    "missing": 0
  },
  "library": {
    "status": "idle",
    "waiting_for_client": false,
    "ready": 0,
    "leased": 0,
    "run_revision": null,
    "recovery_state": null,
    "error_code": null,
    "apply_enabled": false,
    "contract_version": "phase2-v1-2026-09-04"
  },
  "youtube_pacer": {"gap_seconds": 60, "reason": "pace", "next_allowed_at": 0, "until": null, "hits": 0},
  "youtube_bot_check": {
    "active": false,
    "until": null,
    "hits": 0,
    "seconds_left": 0
  }
}
```

`whisperx_model_loaded` is a deprecated alias for `whisper_model_downloaded`. Both report whether the model files are on disk. Use `transcription_worker.state` to check whether the model is in memory.

`pid` identifies the responding helper process. `supervisor_run_id` is a fresh
identifier for each supervised child, or `null` for a direct start. The
supervisor checks both on `/health` before declaring its child ready. The
identifier is public readiness metadata and grants no access.

`helper_recovery` reports the last recorded recovery state on all platforms.
The example shows missing state. With state present, `available` is `true`;
the block includes schema version 1, status, exit code, restart count, UTC
start/stop/readiness timestamps, and a short reason and action. An unreadable
state returns only `available: false`, `status: "unreadable"`, `reason`, and
`action`. The block excludes paths, tokens, command lines, raw exceptions,
login identity, process IDs, and retry timestamps. See
[helper recovery](docs/helper-recovery.md) for the restart policy and states.

`path_integrity` always contains `ok`, `checked`, and `missing`. When indexed
files are missing it also contains a human-readable `hint`; if the index scan
itself fails it instead contains an `error` string.

`library` is the Living Library work-queue status (Phase 2 contract
`phase2-v1-2026-09-04`). `status` is one of `waiting_for_client` (staged
Librarian work exists and no connected client holds a lease; the helper never
runs the Librarian itself), `collecting` (a client holds leases), `idle` (no
staged work), `recovery_pending` (the authoritative journal must be replayed
before the queue mutates again), `unavailable` (the `library_work` service is
not installed in this build), `unknown` (the index has not been opened yet) or
`error` (the status read failed; see `server.log`). `ready` and `leased` are
work-row counts, `run_revision` is the current run's revision or `null`, and
`apply_enabled` mirrors the default-off `librarian_apply_enabled` setting.
Counts only; no item titles or evidence text are disclosed.

`migration_version` is the newest schema migration opened by this helper.
`migration_pending` becomes `true` if newer migration files appear while it is
running. `last_successful_tick_at` is an RFC 3339 UTC timestamp; it is `null`
until the background source scheduler completes a pass in which no feed poll
failed.

`heartbeat` separates four things the old single timestamp conflated:
`last_tick_completed_at` (the scheduler loop finished a pass, any outcome),
`last_successful_tick_at` (a pass with zero failed polls),
`last_successful_poll_at` (one feed poll returned ok) and
`last_ingest_completed_at` (one episode was published into the corpus by the
watch pipeline). A failed poll stamps `last_failed_poll_at` and
`last_poll_error` and never advances a success stamp. `freshness.state` is
`never` before the first completed pass, `fresh` while the last pass completed
within `stale_after_sec`, and `stale` otherwise; `stale` means the scheduler
thread is dead or hung even though the HTTP process still answers.
`uoink doctor` reports the same block under `heartbeat` and fails on `stale`.

### `POST /extract`

Body:

```json
{"url": "https://www.youtube.com/watch?v=...", "interval": 30}
```

Response on success:

```json
{
  "ok": true,
  "folder": "C:\\Users\\you\\Desktop\\Uoink\\<slug>",
  "combined_md": "# Title\n\n...",
  "screenshot_count": 12,
  "title": "Original video title"
}
```

The result folder remains available from the dashboard and tray menu; a
background capture does not pop File Explorer open.

Response on failure:

```json
{"ok": false, "error": "ffmpeg failed: ..."}
```

## CORS

Allowed origins: `https://www.youtube.com`, `https://youtube.com`.
Methods: `GET, POST, OPTIONS`. Headers: `Content-Type`. Preflight handled.

If you hit a CORS error from somewhere else, edit `ALLOWED_ORIGINS` in
`server.py`.
