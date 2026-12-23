# Uoink v2 API contract

Status: implemented through v2.0 Sprint 15
Scope: Playlist Mode, settings, file serving, MCP HTTP backend contract, and SQLite library-index endpoints
Non-goal: UI design, Channel Decoder, Niche Corpus, or Mac installer work

## Overview

Uoink v2 adds an async job model for playlist extraction while preserving the v1 single-video flow exactly as-is. `/extract` and `/session/add` remain synchronous and keep their current request and response shapes for backward compatibility; as of v2.0, `/extract` also writes a side-effect `kind: "single"` job record for recent-activity UI. Playlist Mode uses new `/playlist/*` and `/jobs/*` endpoints: the client previews a playlist, starts a job, polls progress, and can cancel mid-flight. This job model is the foundation for later Channel Decoder and Niche Corpus work, but those endpoints are intentionally out of scope for this contract.

## Auth and protocol baseline

All new endpoints use the same local-server auth model as v1:

- `/health`, `/ping`, and `/index/backfill-status` stay public and unauthenticated.
- `/token` stays the token-issuance endpoint and requires `X-Uoink-Client: yoink-extension`.
- All other endpoints in this document require `X-Uoink-Token: <token>`.
- POST endpoints require `Content-Type: application/json`.
- POST request bodies must be top-level JSON objects and remain under the existing 64 KB body limit.
- `POST /workbench` (3.21) is the dashboard's owner-only action route. Besides the token it requires an `Origin` equal to the dashboard's own origin, and it accepts bodies up to 1 MiB.
- The connected library's reader is a separate listener on `127.0.0.1:5386`. Tailscale Serve forwards your private address to it. It doesn't use `X-Uoink-Token`. See [connected-library.md](connected-library.md).

Protocol/validation failures use non-200 HTTP status codes:

```json
{ "ok": false, "error": "missing or invalid token" }
```

Handled application failures use the v1 pattern: HTTP 200 with `{"ok": false, "error": "..."}`.

For `/tools/get_playbook_input`, `/tools/discover_candidates` and
`/tools/queue_discovered`, argument-schema failures return HTTP 400 with the
Phase 4 `invalid_request` envelope (`schema_version`, `contract_version` and
structured `error`). Their domain validators run before tool dispatch.

## URL formats supported

Single-video entry points (`/extract`, MCP `uoink_video`, and v1 session adds) accept these YouTube video URL shapes and canonicalize them to `https://www.youtube.com/watch?v=<id>` before extraction:

- `https://www.youtube.com/watch?v=<id>`
- `https://youtu.be/<id>`
- `https://www.youtube.com/shorts/<id>`
- `https://www.youtube.com/embed/<id>`

Playlist entry points accept `youtube.com/playlist?list=<id>` and `youtube.com/watch?v=<id>&list=<id>`, but intentionally drop the selected video position and process the playlist from the first item after applying the 10-video cap.

## Single-video multimodal clipboard cap

Single-video `/extract` still writes the complete screenshot set to disk. The clipboard paste intentionally embeds a smaller, evenly distributed subset so long videos fit real Claude/ChatGPT context windows. Default: `clipboard_screenshot_cap: 4`; valid range: `0-12`. When a video has more screenshots than the cap, the clipboard corpus includes a near-top note:

```text
[Showing 4 of 18 screenshots in clipboard; full set on disk]
```

The setting is returned by `GET /settings` and accepted by `POST /settings`. Setting it to `0` produces a text-only clipboard corpus while keeping all screenshots on disk.

## Web page sites (3.20)

`GET /settings` returns and `POST /settings` accepts three page capture settings:

| Field | Values | Default |
|---|---|---|
| `page_capture_sites` | For the user's own saves. `public`: any public http or https page saves. `listed`: only sites under Settings > Capture > Sites Uoink works on (`/extract/page/allowlist`). | `public` |
| `agent_page_capture` | For agents: MCP, CLI, `/tools`, `/mcp/v1`, the phone inbox, other local apps, and any token holder whose request does not carry the dashboard or extension `Origin`. `listed`: agents use the list. `public`: agents follow `page_capture_sites`. A stored `same` reads as `public`. | `listed` |
| `page_blocked_sites` | A list of up to 500 hostname rules, matched like the site list. Refused with `host_blocked` in both modes. | `[]` |

Invalid values return HTTP 400. `GET /settings` returns the effective policy and `page_site_settings_unreadable`. An unreadable policy suspends page capture. The page and DOM routes return 403 for `host_not_allowed` or `host_blocked`, and 400 for `port_not_allowed` or `unsupported_source`. An authenticated `GET /detect?url=...` or `POST /detect?url=...` returns the refusal code when known. The dashboard posts an empty JSON object so the preview carries its browser Origin. Site-list edits and writes to the three page settings require the dashboard or configured extension Origin. A native HTTP client with the token can imitate those headers. See [security](security.md).

## Background model calls (D-17)

The helper performs no model reasoning on the user's behalf except through
named, default-off, metered feature flags. Three background jobs exist and
each has its own boolean in `GET /settings` / `POST /settings`:

| Flag | Job | Default |
|---|---|---|
| `comment_intelligence_enabled` | Comment Intelligence after a capture with comments | `false` |
| `hook_type_enabled` | Hook Type classification after a capture | `false` |
| `entity_extraction_enabled` | Entity extraction off the transcript after a capture (added 2026-09-04) | `false` |

A saved Anthropic key alone never starts any of them; the spawn gate reads
the flag. Existing installs that predate `entity_extraction_enabled` resolve
it to `false` (no grandfathering). User-initiated MCP tools (`analyze_comments`,
`classify_hook`) require only a valid key. The `usage` block of every response
is metered; see `GET /settings/pricing` → `actual`.

## Endpoint reference

### GET /research and GET /research/<run_id>

Read-only dashboard routes. Both require the helper token and the dashboard
origin checks used by confirmation routes. No new MCP tools are added.

`GET /research` returns `{ok:true, runs:[...]}` for the 20 most recent runs.
Each entry has `run_id`, `question`, `created_at` and `candidate_count`.
`GET /research/<run_id>` returns the scope, ranked candidates, heuristic queries,
continuation prompt, verification ledger, quote-free report display, share text
and an `exports` object with `html` and `md` availability. It omits stored evidence
excerpts. A receipt’s `start` is the cue time in seconds, including fractions.
**Read at** opens the saved transcript at that cue. The source link starts
playback two seconds earlier where possible. Older reports can lack the display
or cue times. Republish the same claims to add them.

### GET /research/<run_id>/report

Serves only `DATA_ROOT/research/<run_id>/report.html`. Run IDs must match
`rr_[0-9]{14}_[0-9a-f]{8}` exactly. Paths, encoded traversal and linked report
locations are refused. Missing reports return 404. The route requires the
helper token and dashboard origin checks, and sends:

```text
Content-Type: text/html; charset=utf-8
Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; img-src 'none'
X-Content-Type-Options: nosniff
Cache-Control: no-store
```

The dashboard downloads this response as an HTML file. It renders claim text
and receipt links from JSON with DOM text nodes, never report HTML in its DOM.

### GET /research/<run_id>/markdown

Returns `{ok:true, content:"..."}` from the fixed `report.md` file in the run.
It uses the same token, origin, run-ID and path checks as the HTML route. The
dashboard downloads `content` as Markdown. Other filenames are not accepted.
Discovery and capture use the existing `/mcp/v1/tools/call` transport, with the
existing `/tools/<name>` fallback. Consent changes use `POST /settings` with
`research_network_sources`; CLI research never writes that setting.

### GET /health and GET /ping

On macOS only, both probes also return `capabilities`, with `library_mirror`
and `media` entries containing `available`, `code`, and `reason`. Windows and
Linux use the response shape shown below.

Public liveness probes. `/health` and `/ping` return the same payload and intentionally do not require `X-Uoink-Token`, so the extension can detect whether the helper is running before it has a token.

Auth: none.

Request body: none.

Success response: HTTP 200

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

Fields:

| Field | Type | Notes |
|---|---:|---|
| `ok` | boolean | Always `true` for a healthy helper. |
| `version` | string | Helper version from the top-level `VERSION` file. |
| `pid` | integer | Process ID of the helper answering this request. |
| `supervisor_run_id` | string or null | Fresh identifier for each supervised child; `null` for a direct start. The supervisor checks this and `pid` on `/health` before declaring its child ready. This public identifier grants no access. |
| `helper_recovery` | object | Last recorded recovery state on all platforms. Includes `available`, `schema_version`, `status`, `last_exit_code`, `restart_count`, UTC `last_start_at`, `last_stop_at`, and `ready_at` timestamps, plus a short `reason` and `action`. Missing state has `available: false` and null values, as shown above. Unreadable state returns only `available: false`, `status: "unreadable"`, `reason`, and `action`. Excludes paths, tokens, command lines, raw exceptions, login identity, process IDs, and retry timestamps. See [helper recovery](helper-recovery.md) for the restart policy and states. |
| `migration_version` | integer | Newest SQLite schema migration opened by this helper process. |
| `migration_pending` | boolean | `true` if the checkout contains a newer migration than the running helper opened. |
| `last_successful_tick_at` | string or null | RFC 3339 UTC time of the last source-scheduler pass in which no feed poll failed; `null` before the first such pass. |
| `transcription_worker` | object | Reports `running` while either slot is busy, `loaded` while a model stays warm, and `not_loaded` after both children exit. |
| `heartbeat` | object | Scheduler heartbeat with separate stamps: `last_tick_completed_at` (a pass finished, any outcome), `last_successful_tick_at` (zero failed polls), `last_successful_poll_at`, `last_failed_poll_at` + `last_poll_error` (a failed poll never advances a success stamp), `last_ingest_completed_at` (an episode was published into the corpus by the watch pipeline), `last_tick` and `counts` tallies, `tick_interval_sec`, and `freshness` (`state` is `never` / `fresh` / `stale`, with `age_sec` since the last completed pass and the `stale_after_sec` bound). `uoink serve doctor` reports the same block and fails on `stale`. The offline `uoink doctor` doesn't contact the helper and marks its Scheduler row `skipped`. |
| `whisperx_available` | boolean | Whether the Whisper transcription runtime can be imported. |
| `whisper_model` | string | Normalized model selected in settings. |
| `whisper_model_downloaded` | boolean | Whether the selected model's files are on this computer. It does not say whether a model is in memory; see `transcription_worker`. |
| `whisperx_model_loaded` | boolean | Deprecated alias of `whisper_model_downloaded` with the same value, kept for older readers. Despite the name it reports files on disk, not a model in memory. |
| `index_recovering` | boolean | `true` while a corrupt `index.db` has been quarantined and the replacement database is being backfilled from disk. |
| `output_root_fallback` | boolean | `true` if the helper fell back to writing outputs to `%LOCALAPPDATA%\Uoink\output` because the primary `DESKTOP_ROOT` was unwritable. |
| `path_integrity` | object | Aggregate `ok`, `checked`, and `missing` values for indexed corpus paths. Missing files add a generic `hint`; a failed scan adds the generic `error` value `index unavailable; see server.log`. |
| `library` | object | Living Library work-queue status (Phase 2 contract `phase2-v1-2026-09-04`). `status` is `waiting_for_client` (staged Librarian work and no connected client holds a lease; the helper never runs the Librarian itself), `collecting`, `idle`, `recovery_pending`, `unavailable` (the `library_work` service is not installed), `unknown` (index not opened yet) or `error`. `waiting_for_client` repeats the first case as a boolean. `ready` / `leased` are work-row counts, `run_revision` the current run's revision or `null`, `recovery_state` the journal replay state or `null`, `error_code` the service error code when `status` is `error`, `apply_enabled` the default-off `librarian_apply_enabled` setting. Counts only, never item titles or evidence text. |

### GET /index/backfill-status

Return the current SQLite library-index backfill progress. This powers the popup's "Indexing your yoinks" banner on first boot or after index recovery.

Auth: none. This endpoint is public like `/health`; it reveals only progress counts and no user corpus data.

Request body: none.

Success response: HTTP 200

```json
{
  "ok": true,
  "state": "running",
  "current": 47,
  "total": 200
}
```

Fields:

| Field | Type | Notes |
|---|---:|---|
| `state` | string | `idle`, `running`, or `complete`. |
| `current` | integer | Number of folders scanned in the current backfill run. |
| `total` | integer | Total folders discovered for the current backfill run. |

Notes:

- A missing `index.db`, a newly-created database, or a recovered corrupt database can trigger a background scan.
- The scan is idempotent and skips already-indexed `video_id`s.
- `state: "complete"` can mean finished normally or stopped after cancellation.

### POST /index/backfill-cancel

Request cancellation of the current background library-index backfill scan. Already-indexed rows stay in `index.db`; future boot/backfill runs can pick up anything left unindexed.

Auth: `X-Uoink-Token` required.

Request body: `{}` or omitted JSON object.

Success response: HTTP 200

```json
{
  "ok": true,
  "cancelled": true
}
```

Error responses:

- HTTP 403: missing or invalid token.

```json
{ "ok": false, "error": "missing or invalid token" }
```

### GET /settings/pricing

Return the local cost-estimator constants used by setup.html for optional BYO Anthropic features, plus the measured usage for the current UTC month (D-17 "metered", 2026-09-04). This endpoint does not call Anthropic and does not inspect the saved API key.

Auth: `X-Uoink-Token` required.

Request body: none.

Success response: HTTP 200

```json
{
  "ok": true,
  "pricing": {
    "model": "claude-haiku-4-5-20251001",
    "display_model": "Claude Haiku 4.5",
    "input_per_million": 1.0,
    "output_per_million": 5.0,
    "cache_read_per_million": 0.1,
    "cache_create_per_million": 1.25,
    "est_tokens": {
      "ci": { "input": 5000, "output": 500 },
      "hook": { "input": 1200, "output": 80 }
    },
    "est_per_video": {
      "ci": 0.0075,
      "hook": 0.0016,
      "both": 0.0091
    },
    "actual": {
      "month": "2026-09",
      "by_feature": {
        "hook_type": {
          "calls": 41, "unavailable_calls": 1,
          "input_tokens": 48200, "output_tokens": 3100,
          "cache_read": 1000, "cache_create": 0, "usd": 0.0638,
          "models": ["claude-haiku-4-5-20251001"]
        }
      },
      "total_usd": 0.0638,
      "unavailable_calls": 1,
      "estimate": true,
      "rates": {
        "input_per_million": 1.0, "output_per_million": 5.0,
        "cache_read_per_million": 0.1, "cache_create_per_million": 1.25,
        "source": "https://docs.claude.com/en/docs/about-claude/pricing",
        "source_checked": "2026-09-04"
      },
      "status": {
        "ok": true, "write_failures": 0, "last_error": null,
        "last_failure_at": null, "last_failed_feature": null
      }
    },
    "source": "https://docs.claude.com/en/docs/about-claude/pricing",
    "source_checked": "2026-09-04"
  }
}
```

`est_per_video` is an estimate from hardcoded token guesses and list prices.
`actual` is the meter: the `usage` block of every Comment Intelligence, Hook
Type, and entity-extraction response is accumulated into the local index
(`memory_layer` rows keyed `usage.anthropic.<feature>.<model>.<YYYY-MM>`), one
row per feature, model, and month. The 4-token key probe in
`POST /settings/test-key` is excluded on purpose.

The meter hides nothing (run F acceptance, case 3, 2026-09-04):

- `usd` and `total_usd` are estimates (`estimate: true`): list price applied to
  the reported counters, including cache reads and cache writes, never an
  invoice. `rates` is the table used, with the page it was read from and the
  date it was checked; the same record is stored next to every bucket's
  `est_usd`. Cache writes are priced at the 5-minute-TTL rate because the
  response counter does not distinguish the 1-hour TTL.
- `unavailable_calls` (per feature, and the month total) counts successful
  responses whose `usage` block was missing, malformed, or all-zero. Those
  calls happened and are not in `calls`, `usd`, or the token counters.
- `status` reports meter writes that failed since the helper started
  (`write_failures`, the last error type, time, and feature). `ok` is `false`
  as soon as one write was lost, so an empty meter cannot be read as
  "nothing was spent". Successful inference and meter failure are reported
  separately: the call's own result is never affected.
- When the index itself cannot be read, `by_feature` is empty,
  `unavailable_calls` is `null` (unknown, not zero), `status` is still
  present, and `error` is `usage unavailable`.

### GET /reliability/model/status

Return the local Whisper model status for the selected size, used by local
transcription of caption-less videos and by transcript reliability detection.

Auth: `X-Uoink-Token` required.

Success response: HTTP 200

```json
{
  "ok": true,
  "model": {
    "model": "base",
    "model_root": "C:\\Users\\<you>\\AppData\\Local\\Uoink\\models\\whisper",
    "cached": true,
    "source": "bundled",
    "downloaded": false,
    "bundled_model": "base",
    "bundled_revision": "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
    "bundled_path": "C:\\Users\\<you>\\AppData\\Local\\Uoink\\models\\whisper-bundled\\base",
    "estimated_download_mb": null
  }
}
```

`cached` is true when the selected size can run now. `source` says which copy
runs: `downloaded` (the user's cache under `model_root`, which wins) or
`bundled` (the read-only copy the installer or macOS app ships, 3.12+; on macOS
under `Uoink.app/Contents/Resources/models/whisper-bundled`). It is `null` when
the selected size is not on the device. `bundled_model` names the size this
install ships regardless of the selection, or `null` for a source checkout.
`estimated_download_mb` is the selected size's approximate download, or `null`
when the bundled copy runs, since that copy is never downloaded.

### POST /reliability/model/download

Download/cache the selected local model used by `faster-whisper`. This is user-triggered from the dashboard. Since 3.12 the installer and the macOS app ship the default `base` model, so this is only needed for another size; a downloaded copy of a size takes precedence over the bundled one.

Auth: `X-Uoink-Token` required.

Optional request body:

```json
{
  "model": "tiny"
}
```

`model` may be `tiny`, `base`, `small`, `medium`, `large`, `large-v3-turbo`,
`distil-small.en`, or `distil-large-v3.5`. When it is omitted, Uoink uses the
model selected in Settings.

Success response: HTTP 200

```json
{
  "ok": true,
  "downloaded": true,
  "model": {
    "model": "tiny",
    "model_root": "C:\\Users\\<you>\\AppData\\Local\\Uoink\\models\\whisper",
    "cached": true,
    "estimated_download_mb": 150
  }
}
```

### GET /reliability/<video_id>

Return cached transcript reliability data for a saved uoink. Does not compute or download anything.

Auth: `X-Uoink-Token` required.

Success response: HTTP 200

```json
{
  "ok": true,
  "video_id": "abc123DEF45",
  "reliability": {
    "status": "completed",
    "model": "tiny",
    "threshold": 0.5,
    "span_count": 2,
    "spans": [
      {
        "start_word_idx": 124,
        "end_word_idx": 126,
        "confidence": 0.37,
        "reason": "proper_noun_suspect",
        "text": "example phrase",
        "start": 42.1,
        "end": 43.4
      }
    ],
    "computed_at": "2026-05-28T12:34:56"
  }
}
```

`status: "not_computed"` means the yoink exists but reliability detection has not run.

### POST /reliability/<video_id>/compute

Compute transcript reliability for a saved uoink, cache it in the sidecar JSON, and append/update the `## Transcript Reliability` section in the per-video markdown. If the model is not cached, callers must pass `allow_model_download: true`; otherwise the helper refuses rather than silently downloading ~150 MB.

Auth: `X-Uoink-Token` required.

Request body:

```json
{
  "threshold": 0.5,
  "allow_model_download": false,
  "force": false
}
```

Success response: HTTP 200 with the same `reliability` shape as `GET /reliability/<video_id>`.

Notes:

- Estimates are deliberately conservative approximations for trust/UX, not billing guarantees.
- Comment Intelligence estimate assumes 5,000 input tokens and 500 output tokens.
- Hook Type estimate assumes 1,200 input tokens and 80 output tokens.

### POST /playlist/preview

Preview a playlist without extracting anything. Used by the popup to show the user what Uoink will process before starting.

Auth: `X-Uoink-Token` required.

Request body:

| Field | Type | Required | Notes |
|---|---:|---:|---|
| `url` | string | yes | YouTube playlist URL. Must canonicalize to a playlist accepted by yt-dlp. |

Success response: HTTP 200

```json
{
  "ok": true,
  "playlist": {
    "url": "https://www.youtube.com/playlist?list=PLexample123",
    "title": "Creator Strategy Interviews",
    "uploader": "Example Channel",
    "video_count": 23,
    "cap": 10,
    "will_process_count": 10,
    "truncated": true,
    "message": "Playlist has 23 videos -- yoinking the first 10.",
    "warnings": ["playlist exceeds cap"],
    "videos": [
      {
        "index": 1,
        "id": "dQw4w9WgXcQ",
        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "title": "How creators build durable content systems",
        "channel": "Example Channel",
        "duration_seconds": 1842
      }
    ]
  }
}
```

Error responses:

- HTTP 400: body is missing `url`, `url` is not a string, or URL fails basic playlist validation.

```json
{ "ok": false, "error": "playlist URL invalid" }
```

- HTTP 200: yt-dlp could not preview the playlist.

```json
{ "ok": false, "error": "yt-dlp playlist preview failed" }
```

- HTTP 200: playlist preview succeeded but no videos were returned.

```json
{ "ok": false, "error": "playlist has no videos" }
```

Notes:

- Playlist Mode is hard-capped at 10 videos for the first v2 ship.
- A playlist with more than 10 videos is not an error. The response truncates `videos` to 10 and includes `warnings: ["playlist exceeds cap"]`.
- `channel` and `duration_seconds` are nullable. Preview uses fast `yt-dlp --flat-playlist` data and does not hydrate each video individually.
- Clients should show `message` when present.

Example request:

```http
POST /playlist/preview HTTP/1.1
Content-Type: application/json
X-Uoink-Token: <token>

{
  "url": "https://www.youtube.com/playlist?list=PLexample123"
}
```

Example response:

```json
{
  "ok": true,
  "playlist": {
    "url": "https://www.youtube.com/playlist?list=PLexample123",
    "title": "Creator Strategy Interviews",
    "uploader": "Example Channel",
    "video_count": 12,
    "cap": 10,
    "will_process_count": 10,
    "truncated": true,
    "message": "Playlist has 12 videos -- yoinking the first 10.",
    "warnings": ["playlist exceeds cap"],
    "videos": [
      {
        "index": 1,
        "id": "abc123DEF45",
        "url": "https://www.youtube.com/watch?v=abc123DEF45",
        "title": "A practical guide to creator research",
        "channel": "Example Channel",
        "duration_seconds": 1550
      }
    ]
  }
}
```

### POST /playlist/start

Start playlist extraction asynchronously. Returns immediately with a `job_id`; the client polls `/jobs/<id>`.

Auth: `X-Uoink-Token` required.

Request body:

| Field | Type | Required | Notes |
|---|---:|---:|---|
| `url` | string | yes | YouTube playlist URL. |
| `interval` | integer | no | Screenshot interval in seconds. Same bounds as v1: 5 to 300. Defaults to 30 if omitted. |

Success response: HTTP 200

```json
{
  "ok": true,
  "job_id": "job_20260510_143012_a1b2c3",
  "job": {
    "id": "job_20260510_143012_a1b2c3",
    "kind": "playlist",
    "state": "queued",
    "source_url": "https://www.youtube.com/playlist?list=PLexample123",
    "playlist_title": "Creator Strategy Interviews",
    "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
    "videos_total": 10,
    "videos_done": 0,
    "videos_failed": 0,
    "current_video": null,
    "current_video_phase": null,
    "started_at": null,
    "updated_at": "2026-05-10T14:30:12",
    "completed_at": null,
    "error": null,
    "result": null,
    "warnings": ["playlist exceeds cap"],
    "message": "Playlist has 12 videos -- yoinking the first 10."
  }
}
```

Error responses:

- HTTP 400: missing/invalid `url`, invalid JSON body, or invalid `interval`.

```json
{ "ok": false, "error": "playlist URL invalid" }
```

```json
{ "ok": false, "error": "interval must be between 5 and 300" }
```

- HTTP 200: yt-dlp could not preview the playlist before creating a job.

```json
{ "ok": false, "error": "yt-dlp playlist preview failed" }
```

- HTTP 200: playlist preview returned no videos.

```json
{ "ok": false, "error": "playlist has no videos" }
```

Example request:

```http
POST /playlist/start HTTP/1.1
Content-Type: application/json
X-Uoink-Token: <token>

{
  "url": "https://www.youtube.com/playlist?list=PLexample123",
  "interval": 30
}
```

Example response:

```json
{
  "ok": true,
  "job_id": "job_20260510_143012_a1b2c3",
  "job": {
    "id": "job_20260510_143012_a1b2c3",
    "kind": "playlist",
    "state": "queued",
    "source_url": "https://www.youtube.com/playlist?list=PLexample123",
    "playlist_title": "Creator Strategy Interviews",
    "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
    "videos_total": 10,
    "videos_done": 0,
    "videos_failed": 0,
    "current_video": null,
    "current_video_phase": null,
    "started_at": null,
    "updated_at": "2026-05-10T14:30:12",
    "completed_at": null,
    "error": null,
    "result": null,
    "warnings": ["playlist exceeds cap"],
    "message": "Playlist has 12 videos -- yoinking the first 10."
  }
}
```

### GET /jobs/<id>

Return the latest state for one async job.

Auth: `X-Uoink-Token` required.

Request body: none.

Success response: HTTP 200

```json
{
  "ok": true,
  "job": {
    "id": "job_20260510_143012_a1b2c3",
    "kind": "playlist",
    "state": "running",
    "source_url": "https://www.youtube.com/playlist?list=PLexample123",
    "playlist_title": "Creator Strategy Interviews",
    "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
    "videos_total": 10,
    "videos_done": 3,
    "videos_failed": 0,
    "current_video": {
      "index": 4,
      "title": "A practical guide to creator research",
      "url": "https://www.youtube.com/watch?v=abc123DEF45"
    },
    "current_video_phase": "screenshots",
    "started_at": "2026-05-10T14:30:13",
    "updated_at": "2026-05-10T14:38:41",
    "completed_at": null,
    "error": null,
    "result": null,
    "warnings": ["playlist exceeds cap"],
    "message": "Uoinking video 4 of 10."
  }
}
```

Error responses:

- HTTP 400: `id` has invalid characters or length.

```json
{ "ok": false, "error": "job id invalid" }
```

- HTTP 404: no job exists with that ID.

```json
{ "ok": false, "error": "job not found" }
```

Example request:

```http
GET /jobs/job_20260510_143012_a1b2c3 HTTP/1.1
X-Uoink-Token: <token>
```

Example response:

```json
{
  "ok": true,
  "job": {
    "id": "job_20260510_143012_a1b2c3",
    "kind": "playlist",
    "state": "completed",
    "source_url": "https://www.youtube.com/playlist?list=PLexample123",
    "playlist_title": "Creator Strategy Interviews",
    "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
    "videos_total": 10,
    "videos_done": 10,
    "videos_failed": 0,
    "current_video": null,
    "current_video_phase": null,
    "started_at": "2026-05-10T14:30:13",
    "updated_at": "2026-05-10T15:01:22",
    "completed_at": "2026-05-10T15:01:22",
    "error": null,
    "result": {
      "combined_md_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\corpus.md",
      "combined_md_text": "# Playlist Corpus: Creator Strategy Interviews\n\n...",
      "per_video": [
        {
          "index": 1,
          "title": "A practical guide to creator research",
          "url": "https://www.youtube.com/watch?v=abc123DEF45",
          "folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\video-1",
          "md_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\video-1\\video-1.md",
          "json_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\video-1\\video-1.json",
          "ok": true,
          "error": null
        }
      ]
    },
    "warnings": ["playlist exceeds cap"],
    "message": "Playlist complete."
  }
}
```

### POST /jobs/<id>/cancel

Cancel a queued or running async job.

Auth: `X-Uoink-Token` required.

Request body: `{}` or omitted JSON object.

Success response: HTTP 200

```json
{
  "ok": true,
  "job": {
    "id": "job_20260510_143012_a1b2c3",
    "kind": "playlist",
    "state": "cancelled",
    "source_url": "https://www.youtube.com/playlist?list=PLexample123",
    "playlist_title": "Creator Strategy Interviews",
    "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
    "videos_total": 10,
    "videos_done": 3,
    "videos_failed": 0,
    "current_video": null,
    "current_video_phase": null,
    "started_at": "2026-05-10T14:30:13",
    "updated_at": "2026-05-10T14:40:02",
    "completed_at": "2026-05-10T14:40:02",
    "error": null,
    "result": null,
    "warnings": ["playlist exceeds cap"],
    "message": "Playlist job cancelled. Partial outputs were left on disk."
  }
}
```

Cancel semantics:

- Cancel aborts the current video's yt-dlp/ffmpeg subprocess immediately.
- Job state becomes `cancelled`.
- Already-completed videos stay where they are.
- Partial outputs remain on disk for inspection.
- No combined playlist clipboard payload is produced for cancelled jobs.

Error responses:

- HTTP 400: invalid job ID.

```json
{ "ok": false, "error": "job id invalid" }
```

- HTTP 404: job does not exist.

```json
{ "ok": false, "error": "job not found" }
```

- HTTP 200: job is already in `completed`, `cancelled`, or `failed`.

```json
{ "ok": false, "error": "job is already finished" }
```

- HTTP 200: cancellation was requested but the worker could not stop the current process.

```json
{ "ok": false, "error": "job cancel failed" }
```

Example request:

```http
POST /jobs/job_20260510_143012_a1b2c3/cancel HTTP/1.1
Content-Type: application/json
X-Uoink-Token: <token>

{}
```

Example response:

```json
{
  "ok": true,
  "job": {
    "id": "job_20260510_143012_a1b2c3",
    "kind": "playlist",
    "state": "cancelled",
    "source_url": "https://www.youtube.com/playlist?list=PLexample123",
    "playlist_title": "Creator Strategy Interviews",
    "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
    "videos_total": 10,
    "videos_done": 3,
    "videos_failed": 0,
    "current_video": null,
    "current_video_phase": null,
    "started_at": "2026-05-10T14:30:13",
    "updated_at": "2026-05-10T14:40:02",
    "completed_at": "2026-05-10T14:40:02",
    "error": null,
    "result": null,
    "warnings": ["playlist exceeds cap"],
    "message": "Playlist job cancelled. Partial outputs were left on disk."
  }
}
```

### GET /jobs

List recent jobs so the popup can recover playlist state after close/reopen and show recent single-video yoinks.

Auth: `X-Uoink-Token` required.

Query params:

| Field | Type | Required | Notes |
|---|---:|---:|---|
| `kind` | string | no | Optional filter: `playlist`, `single`, or `podcast_transcribe`. Omit to return all kinds. |

Request body: none.

Persistence: jobs persist across helper restarts via `%LOCALAPPDATA%\Uoink\index.db` on Windows. Legacy `%LOCALAPPDATA%\Uoink\jobs.json` is imported once on first Sprint 15 boot, then renamed to `jobs.json.migrated`. Interrupted playlist and single-video records become failed because those workers cannot resume. Interrupted `podcast_transcribe` jobs return to `queued` and start again from their local MP3. Jobs are returned sorted by `updated_at` descending. Job records keep only paths and small metadata; full corpus text and base64 clipboard payloads are never persisted in the index row.

Success response: HTTP 200

```json
{
  "ok": true,
  "jobs": [
    {
      "id": "job_20260510_143012_a1b2c3",
      "kind": "playlist",
      "state": "running",
      "source_url": "https://www.youtube.com/playlist?list=PLexample123",
      "title": null,
      "playlist_title": "Creator Strategy Interviews",
      "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
      "videos_total": 10,
      "videos_done": 3,
      "videos_failed": 0,
      "current_video": {
        "index": 4,
        "title": "A practical guide to creator research",
        "url": "https://www.youtube.com/watch?v=abc123DEF45"
      },
      "current_video_phase": "download",
      "started_at": "2026-05-10T14:30:13",
      "updated_at": "2026-05-10T14:36:10",
      "completed_at": null,
      "error": null,
      "result": null,
      "warnings": ["playlist exceeds cap"],
      "message": "Uoinking video 4 of 10."
    },
    {
      "id": "job_20260510_151010_d4e5f6",
      "kind": "single",
      "state": "completed",
      "source_url": "https://www.youtube.com/watch?v=abc123DEF45",
      "title": "A practical guide to creator research",
      "playlist_title": null,
      "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research",
      "videos_total": 1,
      "videos_done": 1,
      "videos_failed": 0,
      "current_video": null,
      "current_video_phase": null,
      "started_at": "2026-05-10T15:10:10",
      "updated_at": "2026-05-10T15:11:04",
      "completed_at": "2026-05-10T15:11:04",
      "error": null,
      "result": {
        "combined_md_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research\\a-practical-guide-to-creator-research.md",
        "combined_md_text": "",
        "folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research"
      },
      "warnings": [],
      "message": "Single-video yoink complete."
    }
  ]
}
```

Error responses:

- HTTP 403: missing or invalid token.
- HTTP 400: invalid `kind` filter.

```json
{ "ok": false, "error": "missing or invalid token" }
```

Example request:

```http
GET /jobs?kind=playlist HTTP/1.1
X-Uoink-Token: <token>
```

Example response:

```json
{
  "ok": true,
  "jobs": [
    {
      "id": "job_20260510_143012_a1b2c3",
      "kind": "playlist",
      "state": "completed",
      "source_url": "https://www.youtube.com/playlist?list=PLexample123",
      "title": null,
      "playlist_title": "Creator Strategy Interviews",
      "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
      "videos_total": 10,
      "videos_done": 10,
      "videos_failed": 0,
      "current_video": null,
      "current_video_phase": null,
      "started_at": "2026-05-10T14:30:13",
      "updated_at": "2026-05-10T15:01:22",
      "completed_at": "2026-05-10T15:01:22",
      "error": null,
      "result": {
        "combined_md_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\corpus.md",
        "combined_md_text": "# Playlist Corpus: Creator Strategy Interviews\n\n...",
        "per_video": []
      },
      "warnings": ["playlist exceeds cap"],
      "message": "Playlist complete."
    }
  ]
}
```

### GET /file?path=<absolute-path>

Serve an image file from the Uoink output root so the MV3 extension popup can render screenshot thumbnails without relying on `file://` URLs.

Auth: `X-Uoink-Token` required.

Request body: none.

Query parameters:

| Field | Type | Required | Notes |
|---|---:|---:|---|
| `path` | string | yes | Absolute path to an image file under the Uoink output root. URL-encode the value. |

Success response: HTTP 200

Headers:

```http
Content-Type: image/jpeg
Cache-Control: private, max-age=300
```

Body: raw image bytes.

Example request:

```http
GET /file?path=C%3A%5CUsers%5CRyan%5CDesktop%5CYoink%5CMarketing%5Cvideo-1%5Cscreenshots%5Cshot_0001.jpg HTTP/1.1
X-Uoink-Token: <token>
```

Path validation rules:

- Resolve the absolute path before serving.
- Reject missing, relative, malformed, or parent-directory paths.
- Reject any raw or resolved path containing a `..` path segment.
- Reject paths that do not resolve under the Uoink output root (`Desktop\Uoink`, resolved through the same Windows known-folder logic used for single-video and session output, or `UOINK_OUTPUT_DIR` when explicitly set in dev/support mode).
- Reject missing paths and non-regular files.
- Reject files larger than 10 MB.
- Allow only `.png`, `.jpg`, `.jpeg`, and `.webp`.
- Validate magic bytes match the extension-derived MIME type before serving.

Error responses:

| HTTP status | Error string | Meaning |
|---:|---|---|
| 400 | `path required` | Query string omitted `path`. |
| 400 | `path invalid` | Path is relative, malformed, or contains a parent-directory segment. |
| 400 | `file too large` | File exceeds the 10 MB cap. |
| 403 | `missing or invalid token` | `X-Uoink-Token` missing or stale. |
| 403 | `path escapes Uoink root` | Resolved path is outside the Uoink output root. |
| 404 | `file not found` | File is missing or not a regular file. |
| 415 | `unsupported file type` | Extension or magic bytes are not an allowed image type. |

### GET /recent

Return the recent-yoinks list used by the popup. Sprint 15 moved this read path to `index.db`; Sprint 18 keeps the behavior compatible while enriching rows for popup health/entity/thumbnail surfaces. Soft-deleted yoinks are excluded.

Auth: `X-Uoink-Token` required.

Request body: none.

Success response: HTTP 200

```json
{
  "ok": true,
  "recent": [
    {
      "title": "A practical guide to creator research",
      "topic": "Creator Research",
      "folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research",
      "video_id": "abc123DEF45",
      "channel": "Example Channel",
      "yoinked_at": "2026-05-18T14:30:22",
      "hook_type": "curiosity_gap",
      "hook_type_confidence": 4,
      "entity_count": 8,
      "top_entities": ["Claude", "Anthropic", "MCP"],
      "thumbnail_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research\\thumbnail.jpg",
      "health": {
        "transcript": "ok",
        "screenshots": "ok",
        "comments": "ok",
        "hook": "ok",
        "comment_intelligence": "skipped"
      }
    }
  ]
}
```

Notes:

- Rows are newest-first and come from `index.db`.
- The popup may use extra fields when present, but older clients can still read `title`, `topic`, and `folder`.
- Soft-deleted rows (`deleted_at IS NOT NULL`) are hidden.

### GET /memory/search

Search and filter the local Uoink library for the standalone Uoink Memory page.

Auth: `X-Uoink-Token` required.

Rate limit: 60 calls/minute per helper process.

Request body: none.

Query parameters:

| Field | Type | Required | Notes |
|---|---:|---:|---|
| `q` | string | no | Full-text query. Sanitized before FTS5 `MATCH`; unusable queries return zero results instead of crashing. |
| `channel` | string | no | Exact channel-name filter. |
| `topic` | string | no | Exact topic-folder filter. |
| `hook_type` | string | no | One of the 9 Hook Type categories. |
| `date_from` | string | no | Inclusive lower bound, `YYYY-MM-DD`. |
| `date_to` | string | no | Inclusive upper bound, `YYYY-MM-DD`. Internally implemented as `< next day`. |
| `published_from` | string | no | Inclusive lower bound on the original publish date (not the capture date), `YYYY-MM-DD`. Items with no known publish date never match. |
| `published_to` | string | no | Inclusive upper bound on the original publish date, `YYYY-MM-DD`. A `published_from` after `published_to` returns 400 with `state: "invalid_range"`. |
| `limit` | integer | no | Defaults to 50. Clamped to 1-200. |
| `offset` | integer | no | Defaults to 0. Must be 0 or greater. |
| `skip_sponsors` | string | no | `true` or `false` (default). `true` leaves out transcript lines inside tagged sponsor reads. Any other value returns 400. |

Filters combine with AND logic. With `q`, rows are ranked by FTS5 `bm25`; without `q`, rows sort by `yoinked_at DESC`.
With `skip_sponsors=true`, the response adds the filtered search fields `skip_sponsors`, `excluded_cues`, `excluded_seconds`, `skipped_items`, `candidates_checked` and `candidates_truncated`.
A publish-date bound uses keyword search (semantic and hybrid requests fall back with `fallback_reason`). Library rows carry `published_at` (`YYYY-MM-DD` or null), read from the stored `published_at` or yt-dlp `upload_date` (YYYYMMDD) or an RSS `pubDate`.

Success response: HTTP 200

```json
{
  "ok": true,
  "total": 137,
  "limit": 50,
  "offset": 0,
  "results": [
    {
      "title": "A practical guide to creator research",
      "topic": "Creator Research",
      "folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research",
      "video_id": "abc123DEF45",
      "channel": "Example Channel",
      "yoinked_at": "2026-05-18T14:30:22",
      "hook_type": "curiosity_gap",
      "hook_type_confidence": 4,
      "health": {
        "transcript": "ok",
        "screenshots": "ok",
        "comments": "ok",
        "hook": "ok",
        "comment_intelligence": "skipped"
      },
      "entity_count": 8,
      "top_entities": ["Claude", "Anthropic", "MCP"],
      "thumbnail_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research\\thumbnail.jpg"
    }
  ]
}
```

Behavior:

- Results use the same enriched row shape as `/recent`.
- Since 3.21 each row from `/recent` and `/memory/search` also carries `completeness` (`complete`, `partial`, `empty` or `unknown`) and `missing` (any of `transcript`, `body`, `thread`, `video`), read from the index. Items from the timed-cues search route `GET /api/cues/v1/items` carry the same two fields.
- Soft-deleted rows are filtered out with `deleted_at IS NULL`.
- `thumbnail_path` is an absolute local path. The extension loads it through token-gated `GET /file?path=<absolute-path>`.
- The endpoint does not return corpus markdown; use MCP `get_uoink_corpus` or open the folder for the full corpus.

Error responses:

| HTTP status | Error string | Meaning |
|---:|---|---|
| 400 | `hook_type invalid` | `hook_type` is not one of the allowed categories. |
| 400 | `date_from must be YYYY-MM-DD` | Date lower bound is malformed. |
| 400 | `date_to must be YYYY-MM-DD` | Date upper bound is malformed. |
| 400 | `limit/offset must be integers` | Pagination values could not be parsed. |
| 403 | `missing or invalid token` | `X-Uoink-Token` missing or stale. |
| 429 | `too many requests` | More than 60 memory searches/minute. |
| 500 | `search failed` | SQLite/index failure. |

### POST /memory/delete

Soft-delete a yoink from Uoink Memory.

Auth: `X-Uoink-Token` required.

Request body:

```json
{ "video_id": "abc123DEF45" }
```

Success response: HTTP 200

```json
{
  "ok": true,
  "restored_at": null,
  "deleted_at": "2026-05-18T14:30:22"
}
```

Side effects:

- Sets `yoinks.deleted_at`.
- Moves the yoink folder to `_yoink-trash/<topic>/<slug>__deleted-<timestamp>/` under the Uoink output root.
- Normal read paths hide the row immediately.
- If the folder move fails, the helper rolls back the index row by clearing `deleted_at`.

Error responses:

| HTTP status | Error string | Meaning |
|---:|---|---|
| 400 | `video_id required` | Missing or empty video ID. |
| 403 | `missing or invalid token` | `X-Uoink-Token` missing or stale. |
| 404 | `uoink not found` | No indexed uoink exists for that video ID. |
| 409 | `already deleted` | The row already has `deleted_at`. |
| 409 | `uoink folder missing on disk` | The index row exists, but its folder is missing. |
| 500 | `could not move folder to trash` | Windows/filesystem move failed; the index row is rolled back. |

### POST /memory/restore

Restore a soft-deleted yoink while it is still inside `_yoink-trash/`.

Auth: `X-Uoink-Token` required.

Request body:

```json
{ "video_id": "abc123DEF45" }
```

Success response: HTTP 200

```json
{
  "ok": true,
  "restored_at": "2026-05-18T14:35:10"
}
```

Side effects:

- Moves the folder back from `_yoink-trash/` to its original topic/slug location.
- Clears `yoinks.deleted_at`.
- Makes the row visible to `/recent`, `/memory/search`, MCP search, and other normal read paths again.

Error responses:

| HTTP status | Error string | Meaning |
|---:|---|---|
| 400 | `video_id required` | Missing or empty video ID. |
| 403 | `missing or invalid token` | `X-Uoink-Token` missing or stale. |
| 404 | `uoink not found` | No indexed uoink exists for that video ID. |
| 409 | `uoink is not deleted` | The row has no `deleted_at` value. |
| 409 | `trash folder not found` | The trash folder no longer exists. |
| 409 | `original location is occupied` | Restore would overwrite an existing folder. |
| 500 | `could not restore folder` | Windows/filesystem move failed. |

### Background trash auto-purge

The helper starts a daemon trash-purge thread during startup. It runs one purge pass immediately, then repeats every 24 hours.

Rows older than the 30-day retention window are hard-deleted:

- The matching `_yoink-trash/` folder is removed.
- The `yoinks` row is deleted.
- Foreign-key cascades remove related `citations`, `entity_mentions`, and `taxonomy_corrections` rows.
- `index.delete_yoink(video_id)` also removes the `yoinks_fts`, `taxonomy`, `item_opens` and `claims` rows, which have no foreign key.

There is no public "purge now" endpoint in Sprint 18.

### GET /taxonomy

Return Hook Type taxonomy rows captured from successful classifications. This is the HTTP mirror of the MCP `get_taxonomy` tool and is intended as the foundation for future taxonomy viewer/export work. Sprint 15 stores these rows in the `taxonomy` table in `%LOCALAPPDATA%\Uoink\index.db`; legacy `taxonomy.json` is imported once and renamed to `taxonomy.json.migrated`.

Auth: `X-Uoink-Token` required.

Request body: none.

Query parameters:

| Field | Type | Required | Notes |
|---|---:|---:|---|
| `channel` | string | no | Exact channel-name filter, case-insensitive. |
| `hook_type` | string | no | One of the Hook Type categories. |
| `limit` | integer | no | Defaults to 50. Clamped to 1-500. |

Success response: HTTP 200

```json
{
  "ok": true,
  "taxonomy": [
    {
      "video_id": "abc123DEF45",
      "hook_type": "curiosity_gap",
      "hook_explanation": "The opening withholds the payoff while promising a counter-intuitive reveal.",
      "channel": "Example Channel",
      "title": "How creators build durable content systems",
      "classified_at": "2026-05-12T10:30:00",
      "confidence": 4
    }
  ]
}
```

Rows sort by `classified_at` descending. An empty taxonomy table returns an empty array.

Error responses:

| HTTP status | Error string | Meaning |
|---:|---|---|
| 400 | `hook_type invalid` | `hook_type` is not one of the allowed categories. |
| 400 | `limit invalid` | `limit` cannot be parsed as an integer. |
| 403 | `missing or invalid token` | `X-Uoink-Token` missing or stale. |

### POST /taxonomy/correct

Record a user correction for a Hook Type classification. This powers the popup's "wrong?" affordance and feeds future Hook Type classifications with similarity-matched few-shot examples.

Auth: `X-Uoink-Token` required.

Rate limit: 30 calls/minute per helper process. Corrections are user-initiated, so hitting this limit usually indicates an extension loop or automation bug.

Request body:

```json
{
  "video_id": "abc123DEF45",
  "corrected_hook_type": "story_open",
  "user_reason": ""
}
```

Fields:

| Field | Type | Required | Notes |
|---|---:|---:|---|
| `video_id` | string | yes | YouTube video ID whose classification is being corrected. |
| `corrected_hook_type` | string | yes | One of the 9 Hook Type categories. |
| `user_reason` | string | no | Optional free-text reason. Sprint 17 popup sends `""`; richer reason capture is deferred. |

Success response: HTTP 200

```json
{
  "ok": true,
  "correction_id": 42
}
```

Behavior:

- Inserts one append-only row into `taxonomy_corrections`.
- Updates `taxonomy.hook_type` for the same `video_id` so the corrected category is canonical.
- Stores denormalized channel/topic when available so future classifications can retrieve same-channel and same-topic calibration anchors quickly.

Error responses:

| HTTP status | Error string | Meaning |
|---:|---|---|
| 400 | `video_id required` | Missing or empty video ID. |
| 400 | `corrected_hook_type invalid` | Category is not one of the 9 Hook Type values. |
| 403 | `missing or invalid token` | `X-Uoink-Token` missing or stale. |
| 404 | `taxonomy row not found` | The video has not been classified/indexed yet. |
| 429 | `rate limit exceeded` | More than 30 corrections/minute. |

### GET /taxonomy/corrections

Return recent Hook Type correction rows for setup.html's "Hook Type calibration" review list. This endpoint is the read companion to `POST /taxonomy/correct`; if it is not exposed in a given Sprint 17 build, the setup page should show a non-blocking "history unavailable" state and the endpoint can land in Sprint 17.5.

Auth: `X-Uoink-Token` required.

Request body: none.

Query parameters:

| Field | Type | Required | Notes |
|---|---:|---:|---|
| `limit` | integer | no | Defaults to 20 for setup history. Clamp recommended to 1-100. |
| `channel` | string | no | Optional exact channel filter. |
| `topic` | string | no | Optional exact topic filter. |

Success response: HTTP 200

```json
{
  "ok": true,
  "total": 12,
  "corrections": [
    {
      "correction_id": 42,
      "video_id": "abc123DEF45",
      "title": "How creators build durable content systems",
      "original_hook_type": "promise_list",
      "corrected_hook_type": "story_open",
      "user_reason": "",
      "corrected_at": "2026-05-17T10:30:00",
      "channel": "Example Channel",
      "topic": "Creator Research"
    }
  ]
}
```

Rows sort by `corrected_at` descending.

### GET /skill/system-prompt

Return the copyable Uoink Operator Skill fallback prompt for setup.html. This is for AI clients that do not load `SKILL.md` natively.

Auth: `X-Uoink-Token` required.

Request body: none.

Success response: HTTP 200

Headers:

```http
Content-Type: text/markdown; charset=utf-8
Cache-Control: private, max-age=300
```

Body: raw markdown text from `%LOCALAPPDATA%\Uoink\skills\uoink\system-prompt.md` in installed builds, or `skills\uoink\system-prompt.md` in dev mode.

Error responses:

| HTTP status | Error string | Meaning |
|---:|---|---|
| 403 | `missing or invalid token` | `X-Uoink-Token` missing or stale. |
| 404 | `skill system prompt not found` | Skill files are missing from the install layout. |

### Podcast feed and episode endpoints

All podcast routes require `X-Uoink-Token`. The helper checks for due feeds
every 30 seconds and polls each enabled feed when its `poll_interval_min` has
elapsed. Registration authorizes metadata polling only. Audio download,
transcription, and corpus publishing stay off unless that feed's `auto_ingest`
flag is explicitly enabled. A first-time Whisper model download still needs
separate consent.

| Method | Route | Purpose |
|---|---|---|
| GET | `/podcasts/feeds` | List registered feeds. |
| POST | `/podcasts/feeds` | Register `{feed_url, poll_interval_min?, auto_ingest?}`; `auto_ingest` defaults to `false`. |
| POST | `/podcasts/feeds/remove` | Remove `{feed_id}` and tracked episodes. |
| POST | `/podcasts/feeds/set-enabled` | Set `{feed_id, enabled}`. |
| POST | `/podcasts/feeds/set-auto-ingest` | Set `{feed_id, auto_ingest}` for episodes discovered after opt-in. |
| POST | `/podcasts/feeds/poll` | Fetch one feed now with `{feed_id}`. |
| GET | `/podcasts/episodes` | List episodes; accepts `feed_id`, `status`, and `limit`. |
| POST | `/podcasts/episodes/set-status` | Set `{episode_id, status}`. |
| POST | `/podcasts/episodes/download` | Download one episode MP3 synchronously. |
| POST | `/podcasts/episodes/transcribe` | Queue local transcription and return HTTP 202. |
| POST | `/podcasts/episodes/to-corpus` | Publish a completed transcript into the corpus. |
| GET | `/transcribe/status` | Read WhisperX/model/diarization availability. |

Transcription request:

```json
{
  "episode_id": 42,
  "model": "base",
  "language": "en",
  "diarize": false,
  "consent_given": false
}
```

The accepted response contains `job_id` and a durable job snapshot. Use
`GET /jobs/<job_id>` for progress. One below-normal-priority worker processes
podcast transcription jobs sequentially on Windows; CPU inference uses int8.
If the selected model is absent, the endpoint returns HTTP 412 with
`consent_required: true` until the caller explicitly authorizes the download.

Publishing request:

```json
{ "episode_id": 42 }
```

The success response contains the stable `episode_<hash>` ID, slug, Markdown
and sidecar paths, source URL, citation count, segment count, and any speaker
labels. The publisher writes a per-episode folder while leaving the MP3 flat in
the feed folder. Repeating the operation is idempotent and repairs a prior
partial write. Podcast citations use the retained episode page URL with
`#t=<seconds>`; an opaque GUID is never turned into a fabricated URL.

When Auto-ingest is on, the watch tick advances one durable episode candidate
per due feed poll. It downloads the MP3, queues the same serialized
transcription worker, and publishes the finished transcript. Remaining marked
episodes wait for later polls, so subscribing to a large archive cannot start
dozens of media jobs at once. Turning Auto-ingest on does not sweep episode
rows that were discovered before the opt-in.

### MCP HTTP JSON-RPC helper endpoints

Uoink v2 Sprint 4 adds MCP over stdio plus an experimental local HTTP JSON-RPC helper. Stdio clients launch `uoink_mcp.py` and are the officially supported MCP transport for launch. HTTP clients can use the existing helper server under `/mcp/v1` for direct JSON-RPC POST calls, but this is not a spec-complete SSE or Streamable HTTP implementation.

Auth: `X-Uoink-Token` required for every HTTP JSON-RPC helper endpoint, including config and SSE discovery.

#### GET /mcp/v1/config

Returns helper-generated config values for setup.html.

Success response: HTTP 200

```json
{
  "ok": true,
  "stdio": {
    "command": "C:\\Users\\Ryan\\AppData\\Local\\Uoink\\python\\python.exe",
    "args": ["C:\\Users\\Ryan\\AppData\\Local\\Uoink\\uoink_mcp.py"]
  },
  "http": {
    "url": "http://127.0.0.1:5179/mcp/v1",
    "sse_url": "http://127.0.0.1:5179/mcp/v1/sse",
    "auth_header": "X-Uoink-Token"
  }
}
```

#### POST /mcp/v1/initialize

MCP JSON-RPC initialize helper path. Also supported as `POST /mcp/v1` with method `initialize`.

Request body:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "initialize",
  "params": {
    "protocolVersion": "2025-11-25",
    "capabilities": {},
    "clientInfo": { "name": "ExampleClient", "version": "1.0.0" }
  }
}
```

Success response:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "protocolVersion": "2025-11-25",
    "capabilities": {
      "tools": { "listChanged": false }
    },
    "serverInfo": {
      "name": "yoink",
      "version": "1.0.0"
    },
    "instructions": "Uoink exposes local YouTube extraction tools. Outputs are stored under the user's Uoink output folder on this machine."
  }
}
```

#### POST /mcp/v1/tools/list

MCP tool listing helper path. Also supported as `POST /mcp/v1` with method `tools/list`.

Request body:

```json
{ "jsonrpc": "2.0", "id": 2, "method": "tools/list" }
```

Success response:

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "result": {
    "tools": [
      {
        "name": "uoink_video",
        "description": "Extract a single YouTube video into a Uoink corpus. Returns the saved folder, markdown corpus, and screenshot paths.",
        "inputSchema": {
          "type": "object",
          "properties": {
            "url": { "type": "string", "description": "YouTube video URL." },
            "interval": { "type": "integer", "minimum": 5, "maximum": 300, "default": 30 }
          },
          "required": ["url"],
          "additionalProperties": false
        }
      }
    ]
  }
}
```

Tools currently exposed:

- `uoink_video`
- `uoink_playlist`
- `get_job_status`
- `cancel_job`
- `list_recent_uoinks`
- `search_uoinks`
- `search_clips`
- `get_evidence_card`
- `get_uoink_corpus`
- `analyze_comments`
- `classify_hook`
- `get_taxonomy`
- `get_citation_map`
- `get_uoink_health`
- `find_mentions`
- `get_transcript_reliability`

The full HTTP/OpenAPI registry is generated from `TOOL_REGISTRY` and contains
100 tools, including `research_start`, `research_discover`, `research_capture`
`research_status`, `research_evidence` and `research_publish`. The two Phase 4
brief tools, `get_library_brief_input` and the
local-write `publish_library_brief`, joined it on 2026-09-08, run AV-2; the
read-only Phase 6 cited export `export_cited_range` joined it on 2026-09-08,
run BC-2, and is also on stdio; `get_playbook_input` adds local research packets,
and `discover_candidates` / `queue_discovered` add opt-in discovery; `import_list` queues the videos from a HackerTube list, an HN or Reddit thread, or a YouTube playlist.

`get_playbook_input` is available through `/tools/get_playbook_input` and MCP
`tools/call`, with `{"playbook":"comment-mining","arguments":{"author":"Example creator","lens":"demand"}}`.
It returns `{ok, playbook, instruction, packet, packet_hash}` without calling a
model or the network. Errors use the Phase 4 structured envelope. Its six
playbooks and string arguments are documented in
[the MCP reference](v2-mcp.md#get_playbook_input). Native playbook prompts are
stdio-only; HTTP clients use this tool. The existing token gate still applies.

`discover_candidates` and `queue_discovered` are available through both
`/tools/<name>` and MCP `tools/call`, with the same strict argument validation,
consent checks, rate limits and standard error envelopes as stdio. See
[discovery arguments and results](v2-mcp.md#discover_candidates).

Research runs use `research_start`, `research_discover`, `research_capture`
`research_status`, `research_evidence` and `research_publish` through the same
tool routes. The user enables network kinds with
`POST /settings {"research_network_sources":["youtube","hn"]}`. This list defaults
to `[]`; settings keep only known network kinds and remove duplicates.
Research tools cannot change it. Reddit search remains deferred even with consent.
`UOINK_MCP_TOOLSET=research` serves the six research tools plus `uoink_url`.

All 100 registry tools are also available over stdio by default since 3.13.0, with
the same handlers and client schemas. Both MCP transports flatten the three
top-level `oneOf` schemas for client compatibility; the server still validates
the exact frozen schemas. `UOINK_MCP_TOOLSET=core` keeps 42 core tools.

The six Living Library work-queue tools added on 2026-09-04 (Phase 2 stage 1,
contract `phase2-v1-2026-09-04`) are available on both HTTP and default stdio:
`list_library_work`, `claim_library_work`, `submit_library_result`,
`apply_reshelving`, `pin_shelf` and `undo_library_apply`. Their input schemas
are the frozen `tests/fixtures/phase2-contract/tool-schemas.json` (JSON Schema
2020-12 with `$defs`, `$ref`, `oneOf` and `const`), embedded verbatim in
`uoink_mcp_tools.py`. Every response carries `schema_version: 1`; errors use
`{"ok": false, "schema_version": 1, "error": {"code", "message", "retryable",
"details"}}` rather than the plain string `error` the older tools return.
Requests on `/tools/<name>` and `/mcp/v1` are decoded strictly (NaN, Infinity
and duplicate object keys are HTTP 400), then checked against the frozen
schema before the `library_work` service is asked anything; a malformed
request gets the same `invalid_request` envelope on every transport (HTTP 400
on `/tools/<name>`, inside the JSON-RPC result on `/mcp/v1`). When the
`library_work` module is not installed the tools answer
`service_unavailable`; `apply_reshelving` with `mode: "apply"` answers
`apply_disabled` while the default-off `librarian_apply_enabled` setting is
off. `pin_shelf` and `undo_library_apply` also need a `user_intent_token`
from `POST /library/intent` (below); no registry tool can mint one.

### GET /discovery/runs/<run_id>

Read one saved discovery run with `X-Uoink-Token`. Returns `{ok:true, run}`,
where `run` has the same shape as the saved `discover_candidates` result,
including any provider error from a partial or failed run. The read updates
candidate states from the local library and capture queue, then saves the
receipt. Queued picks become `captured` or `failed` as their jobs finish.

This route makes no provider request, spends no credits, and never queues a
capture. It needs no discovery intent, enabled setting or saved provider key.
Run IDs resolve to one dated file and cannot contain paths. Invalid IDs return
HTTP 400, missing runs return 404, and unexpected failures return 500, all with
the standard error envelope.

### POST /discovery/intent and POST /discovery/test-key

Both require the helper token and the same browser-origin checks as
`/library/intent`: supplied Origin must be loopback HTTP on the helper's port,
and Sec-Fetch-Site must be same-origin or none. Extension and web origins are
refused. An HTTP client holding the helper token can omit Origin and fetch
metadata and mint an intent; these checks do not prove a human click.
No MCP tool can mint a discovery intent. The dashboard flow mints one after
the user confirms the displayed operation:

```json
{"confirmed":true,"operation":{"tool":"discover_candidates","arguments":{"mode":"creator","platform":"youtube","handle":"ExampleCreator","pages":1}}}
```

The result contains `user_intent_token` and `expires_at`. Pass that token in the
subsequent tool call, along with the exact arguments and `confirm_credits`
equal to `credits_planned`. Tokens are single-use, bound to the operation,
origin and helper session, expire after five minutes, and mint at most 30 per
minute. For queueing, use `operation.tool:"queue_discovered"` and the chosen
`run_id` and `keys`. An agent without a dashboard intent requires
`scrapecreators_agent_calls_enabled:true`.

For key testing, mint an operation with `tool:"test_key", arguments:{}` and
send `{confirm_credits:1, user_intent_token}` to `/discovery/test-key`. A balance
check may use a credit; it uses the same cap and consent gate. Omit
`confirm_credits` to get a free plan.

`POST /settings` accepts `scrapecreators_enabled` (default false),
`scrapecreators_agent_calls_enabled` (default false),
`scrapecreators_daily_credit_cap` (1–500, default 25) and the write-only
`scrapecreators_key` (at most 4096 characters, or null to clear).
`GET /settings` returns only key presence and invalid status. A 401/403 marks
the current key invalid and keeps it; a response for a replaced key cannot
mark the replacement invalid. Dashboard discovery controls are pending.

### POST /library/intent

Mint a five-minute `user_intent_token` for exactly one pin/move/unpin or undo
(Phase 2 contract, "Pins and authoritative recovery"). The dashboard calls
this from the confirmation control of a displayed delta; the token binds the
canonical operation, the expected projection revision and the dashboard
session, and the service consumes it atomically with the operation.

Auth: `X-Uoink-Token`, plus an origin gate: `Origin`, when present, must be a
loopback `http` origin on the helper's own port, and `Sec-Fetch-Site`, when
present, must be `same-origin` or `none`. Extension and web origins are
refused even with a valid token. Bodies are decoded strictly (no NaN,
Infinity or duplicate keys). Rate limit: 30 per minute.

Request body: `kind` is `pin` or `undo`; `operation` is the `pin_shelf` or
`undo_library_apply` request without its `user_intent_token`; `confirmed` must
be the JSON boolean `true`.

```json
{
  "kind": "pin",
  "operation": {
    "video_id": "dQw4w9WgXcQ",
    "shelf_id": "shelf-ai-agents",
    "action": "pin",
    "expected_projection_revision": 4,
    "operation_key": "pin-2026-09-04T16:30:00Z-1"
  },
  "confirmed": true
}
```

Success response: HTTP 200 with `{"ok": true, "schema_version": 1,
"user_intent_token": "<43-128 url-safe chars>", "expires_ms": <server epoch
ms>, "kind": "pin", "request_hash": "<sha256 hex>"}` as returned by the
service. A malformed body is HTTP 400 with the `invalid_request` envelope,
a wrong origin HTTP 403, a throttled caller HTTP 429, and a helper without
the `library_work` service HTTP 200 with `service_unavailable`.

Full schemas and return shapes live in `docs/v2-mcp.md`.

#### POST /mcp/v1/tools/call

MCP tool call helper path. Also supported as `POST /mcp/v1` with method `tools/call`.

Request body:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "tools/call",
  "params": {
    "name": "search_uoinks",
    "arguments": {
      "query": "creator strategy",
      "limit": 5
    }
  }
}
```

Success response:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"ok\": true, \"results\": []}"
      }
    ],
    "structuredContent": {
      "ok": true,
      "results": []
    },
    "isError": false
  }
}
```

Handled tool failures still return JSON-RPC success with `isError: true` and a structured payload:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "content": [
      {
        "type": "text",
        "text": "{\"ok\": false, \"error\": \"anthropic key not configured\"}"
      }
    ],
    "structuredContent": {
      "ok": false,
      "error": "anthropic key not configured"
    },
    "isError": true
  }
}
```

Protocol errors use JSON-RPC error envelopes:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "error": { "code": -32602, "message": "invalid tool call" }
}
```

#### GET /mcp/v1/sse

Experimental one-shot SSE compatibility endpoint. It emits an `endpoint` event pointing to `/mcp/v1` and then closes. It is useful for lightweight discovery, but it is not a long-lived spec-complete MCP SSE transport.

Headers:

```http
Content-Type: text/event-stream; charset=utf-8
Cache-Control: no-cache
```

Event:

```text
event: endpoint
data: /mcp/v1
```

### POST /extract

Extract a single YouTube video.

Auth: `X-Uoink-Token` required (or unauthenticated in v1 backward-compatible mode, but generally token-gated).

Request body:

```json
{
  "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
  "interval": 10
}
```

Success response (immediate): HTTP 200

```json
{
  "ok": true,
  "folder": "C:\\Users\\<you>\\Desktop\\Uoink\\Music\\rick-astley-never-gonna-give-you-up",
  "slug": "rick-astley-never-gonna-give-you-up"
}
```

Success response (queued due to rate limiting): HTTP 200

If YouTube rate limits the helper during extraction, the helper automatically enqueues the request in a local queue to be retried in the background instead of returning a terminal error.

```json
{
  "ok": true,
  "queued": true,
  "pending_id": 5,
  "retry_after": "2026-05-19T23:55:00Z",
  "reason": "youtube_rate_limit"
}
```

Fields:

| Field | Type | Notes |
|---|---:|---|
| `ok` | boolean | Always `true` for a successful request. |
| `queued` | boolean | `true` if the request was enqueued due to YouTube rate limiting; omitted or `false` otherwise. |
| `pending_id` | integer | The ID of the queued request in `pending_yoinks` if `queued` is `true`. |
| `retry_after` | string | ISO timestamp indicating when the next retry will occur if `queued` is `true`. |
| `reason` | string | Why it was queued: `"youtube_rate_limit"` (HTTP 429) or `"youtube_bot_check"` (YouTube asked for a bot check; the first retry waits at least 30 minutes and never runs inside the cooldown). |

### GET /diagnose

Public endpoint for diagnosing helper installation, credentials, dependencies, and environment status. Used by the extension setup page to guide users through troubleshooting.

Auth: None.

Request body: None.

Success response: HTTP 200

```json
{
  "ok": true,
  "status": "warning",
  "checks": [
    {
      "name": "anthropic_key_set",
      "status": "warning",
      "message": "Anthropic API key is missing. AI features will be disabled.",
      "action": "Add key"
    },
    {
      "name": "ffmpeg_installed",
      "status": "ok",
      "message": "FFmpeg is installed and accessible.",
      "action": null
    },
    {
      "name": "yt_dlp_installed",
      "status": "ok",
      "message": "yt-dlp is installed and accessible.",
      "action": null
    },
    {
      "name": "desktop_root_writable",
      "status": "ok",
      "message": "Desktop root directory is writable.",
      "action": null
    }
  ],
  "warnings": [
    "No Anthropic API key found. Comment Intelligence and Hook Type classification will be skipped."
  ]
}
```

Fields:

| Field | Type | Notes |
|---|---:|---|
| `ok` | boolean | `true` if the diagnostic check itself succeeded. |
| `status` | string | Overall health status: `"ok"` (all checks pass), `"warning"` (non-critical checks fail), or `"error"` (critical dependencies or writable checks fail). |
| `checks` | array | List of individual diagnostic check objects. |
| `warnings` | array | List of friendly warning strings derived from failed check status. |

Each check object in the `checks` array contains:

| Field | Type | Notes |
|---|---:|---|
| `name` | string | The identifier of the check: `"anthropic_key_set"`, `"ffmpeg_installed"`, `"yt_dlp_installed"`, or `"desktop_root_writable"`. |
| `status` | string | The result of the check: `"ok"`, `"warning"`, `"error"`, or `"skipped"`. |
| `message` | string | A human-readable description of the status or error. |
| `action` | string | Action name to show in the UI for recovery (e.g., `"Add key"`, `"Install FFmpeg"`, `"Install yt-dlp"`, `"Check permissions"`), or `null`. |

### POST /session/add during a YouTube pause

The response is HTTP 200 with `ok: true`, `queued: true`, the original `session_id` and the current `video_count`. The count increases when the video joins the session. `pending_id` identifies the queued save. `reason` is `youtube_bot_check` or `youtube_rate_limit`. `retry_after` gives the next retry time and `retry_after_seconds` gives the wait in seconds. Adding the same video to that session during the pause returns the same ID with `already_queued: true`.

Closing the session keeps the queued save. Uoink updates the session’s saved notes when the video finishes. Cancelling the session cancels its waiting saves.

### GET /queue/status

Read active captures in `pending`. `paused` reports the user pause. `recent_failed` lists up to 50 failed list entries, newest first. A pending row has `queue_state: waiting`, including a legacy retry that retains its previous error. For an explicit list entry, `reason` gives the previous refusal code.

Auth: `X-Uoink-Token` required.

Rate limit: 60 requests/minute.

Request body: None.

Success response: HTTP 200

```json
{
  "ok": true,
  "paused": false,
  "recent_failed": [],
  "pending": [
    {
      "pending_id": 5,
      "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
      "interval_seconds": 30,
      "queued_at": "2026-05-19T23:51:00Z",
      "retry_after": "2026-05-19T23:52:00Z",
      "attempt_count": 1,
      "status": "pending",
      "last_error": "youtube_rate_limit: ERROR: [youtube] dQw4w9WgXcQ: HTTP Error 429: Too Many Requests",
      "succeeded_job_id": null
    }
  ]
}
```

Fields:

| Field | Type | Notes |
|---|---:|---|
| `ok` | boolean | `true` if the query succeeded. |
| `pending` | array | List of pending yoink queue rows. |
| `pending[].last_error` | string or null | For a YouTube rate limit, `youtube_rate_limit: ` followed by the last sanitized yt-dlp `ERROR:` line. Match on the reason code before the first colon, not on the whole string. |

### POST /queue/cancel

Cancel a pending queued yoink. If the yoink is currently running, the background job will be cancelled.

Auth: `X-Uoink-Token` required.

Rate limit: 60 requests/minute.

Request body:

```json
{
  "pending_id": 5
}
```

Success response: HTTP 200

```json
{
  "ok": true,
  "pending_id": 5,
  "status": "cancelled"
}
```

Fields:

| Field | Type | Notes |
|---|---:|---|
| `ok` | boolean | `true` if the cancellation succeeded. |
| `pending_id` | integer | The ID of the cancelled yoink. |
| `status` | string | Set to `"cancelled"`. |

### POST /queue/retry-now

Force an immediate retry of a queued pending yoink that is in a `pending` or `failed` state. This bypasses the exponential backoff timer and sets `retry_after` to the current time, making it eligible for immediate processing by the next queue poll.

Auth: `X-Uoink-Token` required.

Rate limit: 30 requests/minute.

Request body:

```json
{
  "pending_id": 5
}
```

Success response: HTTP 200

```json
{
  "ok": true,
  "pending_id": 5,
  "status": "pending",
  "message": "Scheduled for immediate retry."
}
```

Fields:

| Field | Type | Notes |
|---|---:|---|
| `ok` | boolean | `true` if the request succeeded. |
| `pending_id` | integer | The ID of the yoink. |
| `status` | string | Reset status to `"pending"`. |
| `message` | string | Confirmation message. |

### GET /relay/status and POST /relay/check

The phone inbox ([docs/relay.md](relay.md)). Both require `X-Uoink-Token`.
`GET /relay/status` reads the poller's state. `POST /relay/check` (body `{}`)
wakes the poller to check the relay now, waits up to 8 seconds for that check
and returns the same status. A sleeping free relay can take longer; `polling`
stays `true` until the check ends. When the phone inbox is off or missing its
address or pull token, the check contacts nothing and returns the status.

```json
{
  "ok": true,
  "enabled": true,
  "configured": true,
  "last_poll_at": "2026-10-30T09:15:02",
  "last_ok_at": "2026-10-30T09:15:03",
  "last_error": null,
  "last_capture_error": null,
  "picked_up_total": 4,
  "last_pending_count": 1,
  "polling": false
}
```

| Field | Notes |
|---|---|
| `enabled` | `relay_enabled` in settings. |
| `configured` | A relay address and a pull token are both saved. |
| `last_poll_at`, `last_ok_at` | Local time of the last check and the last successful one, or `null`. |
| `last_error` | Why the last check failed, in plain words, or `null`. Never contains the token. |
| `last_capture_error` | The last capture that returned an error, or `null` after a clean check. |
| `picked_up_total` | Links handed to a capture tool since the helper started. |
| `last_pending_count` | Links the relay listed at the last successful check. |

`POST /settings` accepts `relay_enabled` (boolean, default false),
`relay_url` (`https://`, or `http://` only for `127.0.0.1` and `localhost`; a
trailing slash is removed; `""` or null clears), `relay_poll_minutes` (1-60,
default 5) and the write-only `relay_token` (the relay's pull token, 32-4096
characters without spaces; `""` or null clears). The token goes to the
system credential store as `relay_pull_token`; `GET /settings` returns only
`relay_token_set`. A credential store that can't keep the token answers
`{"ok": false, "error": "credential store unavailable"}`.

The poller wakes every 30 seconds and checks when the phone inbox is on and
due. It sends `GET <relay_url>/v1/links` with the pull token as a Bearer token
(90-second timeout, redirects refused), then handles links one at a time,
oldest first: classify with the `/detect` rules, call the same registry tool
as `uoink capture`, and `DELETE <relay_url>/v1/links/<id>` once the tool
returns. A registry rate limit leaves the link for the next check. A tool
that raises keeps its link for the next check. A link that can't be captured
(unsupported, a capture that returns `ok: false`, or a second raise) is saved
with `uoink_note` as "From my phone (not captured)": the shared note, the URL
and a sanitized "Uoink couldn't capture this link: <reason>" line. The link
is deleted only after that note saves; otherwise it stays, and the next check
retries the note without capturing again. A note on a captured link is also
saved with `uoink_note`, titled "From my phone".

### POST /import-list/preview and POST /import-list

Import a list. Both require `X-Uoink-Token` and take
`{"url": "...", "offset": 0, "limit": 50}`; `offset` and `limit` are optional
and `limit` is clamped to 1-50. Supported links:

| Source | Link | Read through |
|---|---|---|
| HackerTube playlist, category, area, video | `hackertube.org/p/<slug>`, `/c/<id>`, `/a/<id>`, `/watch/<id>` | `/api/playlist?slug=`, `/api/list?cat=` or `?area=`, `/api/video?vid=` |
| HackerTube, best first (top N by quality) | `hackertube.org/`, `/browse` (sort and filter parameters kept), or `hackertube` | `/api/list` |
| Hacker News thread | `news.ycombinator.com/item?id=<n>` | `hn.algolia.com/api/v1/items/<n>` (whole comment tree) |
| Reddit thread | `reddit.com/r/<sub>/comments/...` | the thread's public `.json` |
| YouTube playlist | `youtube.com/playlist?list=...` | `yt-dlp --flat-playlist --playlist-items <offset+1>:<offset+limit>` |

Preview reads one batch and marks videos the library already has. It never
queues anything:

```json
{
  "ok": true,
  "source": {"kind": "hackertube", "label": "HackerTube", "title": "The HN canon",
             "url": "https://hackertube.org/p/hn-canon",
             "credit": "From HackerTube (hackertube.org), ODC-By 1.0. Built on the open-index/hacker-news dataset; Hacker News data by Y Combinator."},
  "offset": 0, "limit": 50, "total": 10, "found": 10, "already": 2, "new": 8,
  "has_more": false, "next_offset": null,
  "message": "Found 10 videos, 2 already in your library.",
  "videos": [{"video_id": "jbkSRLYSojo", "url": "https://www.youtube.com/watch?v=jbkSRLYSojo",
              "title": "...", "channel": "BBC", "note": "HN commenters send it as ...",
              "duration_seconds": 288, "quality_score": 13.5, "in_library": false}]
}
```

`POST /import-list` returns the same fields plus `queued`, `already_queued`,
`skipped` and `import_id`. Each new video goes on the download queue
(`pending_yoinks`, see `GET /queue/status`) through `enqueue_pending_once`, so
a URL already waiting is not queued twice; the retry worker captures one video
per 30-second pass. Uoink records each queued video's origin in
`list-imports.json` in the data folder. When the capture is indexed it gets a
library tag (`hackertube`, `hn thread`, `reddit thread` or
`youtube playlist`), and `/recent`, `/memory/search` and For You rows carry
`import_origin` (`label`, `list_title`, `list_url`, `note`, `credit`).
`/resurface` and `/discovery` add `from_imports`: indexed imports with no
engagement events, ranked by the taste score (the profile leaves the imports
themselves out), then HackerTube's quality score.

Refusals: 400 with `code` `empty`, `invalid_url` or `unsupported`; 501
`unavailable` when a YouTube playlist needs media tools this install lacks;
502 `not_found`, `fetch_failed`, `rate_limited` or `too_large` when the
source can't be read.

#### POST /import-list/stage

Stage saves locally with the same `X-Uoink-Token` gate. Send either
`{"csv_text":"...","filename":"saved_posts.csv"}` (source auto-detected), or
`{"source":"x_bookmarks","items":["https://x.com/example/status/10001"]}`.
`source` may also be `watch_later` or `reddit_saved`; it is required with
`items`, which accepts strings or objects with `url`/`id`, `title`, `channel`,
and `author`. Every request uses the normal 64 KB (65,536-byte) JSON body
limit, including JSON escaping and UTF-8 encoding. Larger bodies return 413.
Text uploads can total up to 5 MB; staging keeps at most 5,000 valid, unique
items. The newest 20 staged lists are retained.

For larger text files, send chunks in order:

1. Send `{"csv_text":"Video ID\nsave0000001\n","done":false}` to start an
   upload. The response is `{ok: true, upload_id, received_bytes}`;
   `received_bytes` is the accumulated UTF-8 text size.
2. Send more chunks with `done: false` and the returned `upload_id`, a
   16-character lowercase hex ID.
3. Send the last chunk with that `upload_id` and `done: true`. Supply any
   `filename` or explicit `source` on this final request. Omitting `done`
   also finishes the upload. Without `upload_id`, it stages just that request's
   text, so small files still need only one request.

The final request concatenates the chunks, removes the temporary upload, and
stages the text. Exceeding the accumulated 5 MB limit returns 400 with
`too_large` and removes the upload. Creating a new upload removes parts older
than one hour and retains at most five unfinished uploads, dropping the
oldest first. The dashboard sends at most 48,000 characters per chunk,
prefers line boundaries, and shrinks chunks further when needed to fit the
encoded body limit.

For item batches, stage the first batch normally, then include its token as
`append_to` in later requests, for example
`{"source":"x_bookmarks","items":["https://x.com/example/status/10002"],"append_to":"uoink-saves:0123456789abcdef"}`.
The source must match the existing stage. New items follow the existing
ones, duplicates are skipped by `item_key`, and the result keeps the same
URL with the total count. Items beyond 5,000 set `truncated: true`.

Completed text uploads and item batches return
`{ok, url, count, source, label, truncated}`. Feed the
`uoink-saves:<id>` URL into `/import-list/preview` and `/import-list`, reusing
`next_offset` for later batches of at most 50. No capture happens during
staging. Invalid input or an empty file returns 400; a missing staged list
returns 502 with `not_found`, matching other list lookups.

Preview rows in `videos` can now have `kind: "post"` and a stable `item_key`.
X/Reddit imports queue posts in the local import registry, with captures at
least 15 seconds apart. YouTube Watch Later uses the video queue. Source tags
are `watch later`, `x bookmarks`, and `reddit saved`. X text capture must be
enabled. Reddit comments share the library item for their parent post.

Library rows also carry `card_image_source` (`middle`, `thumbnail` or null)
and `original_thumbnail_path`. With the `card_image` setting at `middle` (the
default; the other value is `thumbnail`), `thumbnail_path` points at the saved
screenshot nearest the middle of a video, within 20% of its duration, when
one exists.

### Save a whole show: /shows

Save every episode of a YouTube channel, a YouTube playlist, a podcast RSS
feed or a pasted list of YouTube links as transcripts only. Every route needs
`X-Uoink-Token`. Runs live in `show-captures/<id>.json` in the data folder,
one state per episode (`queued`, `running`, `done`, `failed` with a reason,
`skipped` with a reason), written after every change.

| Method | Path | Does |
|---|---|---|
| POST | `/shows/preview` `{"text": "..."}` | Classifies the paste and lists every episode in the background (202). Saves nothing. |
| GET | `/shows` | Every run, newest first, each with `counts`, `estimate` and up to 50 `failures`. |
| GET | `/shows/<id>` | One run. `?episodes=1` adds every episode. |
| POST | `/shows/<id>/start` `{"asr": false}` | Starts a listed run. `asr: true` lets videos without captions be transcribed locally. Podcast feeds need `asr: true`. |
| POST | `/shows/<id>/pause`, `/resume`, `/cancel` | Pause keeps the episode in flight and starts no more. Cancel removes a queued episode from the download queue. |
| POST | `/shows/<id>/retry-failed` `{"asr": true}` | Queues the failed episodes again (`asr` optional). |
| POST | `/shows/<id>/dismiss` | Removes a finished, cancelled or never-started run from the list. Saved items stay. |

Run states: `listing`, `ready`, `running`, `waiting` (YouTube's bot-check
cooldown or a queued episode waiting out a bot check or a 429, with
`wait_until`), `paused` (with `reason` when a setup problem stopped it),
`done`, `cancelled`, `failed` (listing failed, with `reason`). Errors are
`{ok: false, code, error}`: 400 `empty`, `invalid_url`, `unsupported`,
`invalid`; 404 `not_found`; 409 `invalid_state`, `needs_asr`,
`asr_unavailable`.

Listing reuses the list import's `yt-dlp --flat-playlist` window (500 at a
time, up to 5,000 episodes; live and upcoming streams are left out) and the
podcast feed parser. Each YouTube episode is one row on the download queue
(`pending_yoinks`) with `long_video_mode` `transcript` or `transcript_asr`,
so the queue's own 429 and bot-check back-off apply. A run adds one episode
only when the queue has no other work due, no capture is running and the
bot-check cooldown is off, so a single capture always goes first. A podcast
episode is registered under its feed (the show is not followed) and goes
through the normal podcast download and transcription job. Example payloads:
[`docs/integrations/timed-cues.md`](integrations/timed-cues.md).

A transcript-only capture saves captions first (the uploaded track wins over
YouTube's automatic one), skips the video download, screenshots, comments,
entity extraction and channel details, and keeps the thumbnail. Without
captions, `transcript` saves nothing and fails with a reason; `transcript_asr`
downloads the audio alone, runs local Whisper, and deletes the audio. It never
replaces an item already in the library. Every save, transcript-only or not,
now records the original publish date (`published_at`) and the description
in its sidecar, apart from the capture time, plus `caption_kind`
(`captions` or `auto_captions`) when captions were used.

## Job state machine

All async jobs use the same state machine:

```text
queued -> running -> completed
                  -> cancelled
                  -> failed
```

States:

| State | Meaning | Required populated fields |
|---|---|---|
| `queued` | Job has been accepted but no video is currently extracting. | `id`, `kind`, `state`, `source_url`, `session_folder`, `videos_total`, `videos_done`, `videos_failed`, `updated_at`. `started_at`, `completed_at`, `current_video`, `current_video_phase`, `error`, and `result` are null. |
| `running` | Job is actively extracting one playlist video. | `started_at`, `updated_at`, `current_video`, `current_video_phase`. `result` is null. |
| `completed` | Job finished and produced a combined corpus. | `completed_at`, `result`, `videos_done`. `current_video`, `current_video_phase`, and `error` are null. |
| `cancelled` | User requested cancellation. Current subprocess was aborted if one was active. Partial outputs remain on disk. | `completed_at`, `videos_done`, `videos_failed`, `message`. `result` is null. |
| `failed` | Job cannot produce a useful playlist corpus. This happens when playlist preview/start fails before useful work begins, when a fatal worker-level error occurs, or when zero selected videos succeed. Individual per-video failures increment `videos_failed` and do not fail the job if at least one video succeeds. | `completed_at`, `error`. `result` is null unless an implementation later chooses to expose partial results. |

Allowed transitions:

- `queued -> running`
- `queued -> cancelled`
- `running -> completed`
- `running -> cancelled`
- `running -> failed`

No terminal state transitions back to `queued` or `running`.

## Progress reporting shape

Every job object returned by `/playlist/start`, `/jobs/<id>`, `/jobs/<id>/cancel`, and `/jobs` uses this shape. Playlist jobs populate `playlist_title`; single-video jobs populate `title`.

```json
{
  "id": "job_20260510_143012_a1b2c3",
  "kind": "playlist",
  "state": "queued|running|completed|cancelled|failed",
  "source_url": "https://www.youtube.com/playlist?list=PLexample123",
  "title": null,
  "playlist_title": "Creator Strategy Interviews",
  "session_folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews",
  "videos_total": 10,
  "videos_done": 0,
  "videos_failed": 0,
  "current_video": {
    "index": 1,
    "title": "A practical guide to creator research",
    "url": "https://www.youtube.com/watch?v=abc123DEF45"
  },
  "current_video_phase": "metadata|download|screenshots|comments|done",
  "started_at": "2026-05-10T14:30:13",
  "updated_at": "2026-05-10T14:31:00",
  "completed_at": null,
  "error": null,
  "result": null,
  "warnings": [],
  "message": "Uoinking video 1 of 10."
}
```

Field rules:

- `state` is always one of `queued`, `running`, `completed`, `cancelled`, `failed`.
- `kind` is `playlist` for async playlist jobs, `single` for synchronous
  `/extract` side-effect records, and `podcast_transcribe` for queued local
  episode transcription.
- `title` is populated for `single` jobs; `playlist_title` is populated for `playlist` jobs.
- `session_folder` is the absolute path to the output folder on disk. Playlist jobs populate it from `queued` onwards; single jobs populate it when a folder is known.
- `videos_total` is the number of videos selected for processing after the 10-video cap for playlists, or `1` for single jobs.
- `videos_done` counts successful per-video extractions.
- `videos_failed` counts per-video failures. Playlist jobs continue after private, age-restricted, geoblocked, deleted, or otherwise failed individual videos. Single-video failures set `videos_failed` to `1`.
- `current_video` is `{ "title": string, "index": number, "url": string }` while running, otherwise null.
- `current_video_phase` is one of `metadata`, `download`, `screenshots`, `comments`, `done`, or null.
- `started_at`, `updated_at`, `completed_at` are ISO timestamps, null when not applicable.
- `error` is a string only when `state` is `failed`; otherwise null.
- `result` is populated only when `state` is `completed`. Playlist results include `per_video`; single-video results include `folder` and no `per_video` list.

Completed `result` shape:

```json
{
  "combined_md_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\corpus.md",
  "combined_md_text": "# Playlist Corpus: Creator Strategy Interviews\n\n...",
  "per_video": [
    {
      "index": 1,
      "title": "A practical guide to creator research",
      "url": "https://www.youtube.com/watch?v=abc123DEF45",
      "folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\video-1",
      "md_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\video-1\\video-1.md",
      "json_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\video-1\\video-1.json",
      "ok": true,
      "error": null
    },
    {
      "index": 2,
      "title": "Private or rate-limited video",
      "url": "https://www.youtube.com/watch?v=def456GHI78",
      "folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\private-or-rate-limited-video",
      "md_path": null,
      "json_path": null,
      "failed_marker_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\_sessions\\creator-strategy-interviews\\private-or-rate-limited-video\\FAILED.txt",
      "ok": false,
      "error": "yt-dlp failed: sign in to confirm you're not a bot"
    }
  ]
}
```

Completed single-video `result` shape:

```json
{
  "combined_md_path": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research\\a-practical-guide-to-creator-research.md",
  "combined_md_text": "",
  "folder": "C:\\Users\\Ryan\\Desktop\\Uoink\\Creator Research\\a-practical-guide-to-creator-research"
}
```

Single-video `combined_md_text` is intentionally empty in persisted job records. The full multimodal clipboard payload with base64 screenshots is not stored in `index.db` or returned by `/jobs`; clients that need the full saved corpus should open `combined_md_path` or call `get_uoink_corpus`.

## Combined corpus delivery

When a playlist job completes, `/jobs/<id>` returns `result.combined_md_text`. The extension copies that value to the clipboard.

Important transport rule:

- `combined_md_text` is text-only and strips screenshot image blocks from the clipboard payload.
- Per-video corpora on disk retain screenshot references.
- The combined `.md` at `combined_md_path` also retains screenshot references.
- Only the clipboard string is stripped, because a 10-video playlist with v1 screenshot density can exceed 5 MB and overflow practical Claude/ChatGPT context.
- Comments follow the v1 fire-and-forget behavior. The combined corpus snapshots each per-video `.md` when the job completes; comments may still show the pending placeholder there. The per-video files continue updating as background comment fetches finish.
- Comment Intelligence follows the same background semantics. If a per-video `.md` already has a Comment Intelligence section when the playlist job transitions to `completed`, that section is included in both the on-disk combined corpus and the text-only clipboard payload. If the analysis finishes later, it appears only in the per-video `.md`.

Clients must not infer that `combined_md_text` is byte-for-byte identical to the file at `combined_md_path`.

## Playlist pacing and per-video failures

Playlist extraction deliberately sleeps between videos before the next yt-dlp/ffmpeg pass. Default: `5` seconds, configurable for dev/support via `YOINK_PLAYLIST_SLEEP_SEC` (`0-120`). This makes 10-video playlist jobs slower, but lowers the chance that YouTube rate-limits a burst of back-to-back downloads.

If yt-dlp returns a rate-limit-like error (`429`, `too many requests`, `rate limit`, `sign in to confirm you're not a bot`, captcha/bot checks), the worker continues the playlist after exponential backoff: 30s, 60s, 120s, 240s, then capped at 300s. Individual failures increment `videos_failed`; the job still completes if at least one selected video succeeds.

When a playlist item fails after creating or reserving an output folder, Uoink writes `FAILED.txt` into that per-video folder with the URL, playlist index, timestamp, and short failure reason. This keeps the disk output honest: a user inspecting the folder can distinguish a failed partial from a successful corpus.

## Backward compatibility

The following v1 endpoints keep their current shapes and semantics:

- `POST /extract`
- `POST /session/start`
- `POST /session/add`
- `POST /session/close`
- `POST /session/cancel`
- `POST /session/open`
- `GET /session/list`
- `GET /session/active`
- `GET /ping`
- `GET /health`
- `GET /token`
- `GET /open-prompts`
- `GET /open-index`
- `GET /recent`
- `GET /open-folder`

No v2 playlist work may break existing single-video, session, health, token, recent-yoinks, or open-folder clients.

Sprint 15 adds `GET /index/backfill-status` and `POST /index/backfill-cancel` without changing the existing v1 endpoint shapes.

Sprint 18 adds `GET /memory/search`, `POST /memory/delete`, and `POST /memory/restore` for the standalone Uoink Memory page. These are additive and do not change the v1 extraction/session contracts.

## Client-side helpers needed from Claude Code

Claude Code owns `extension/lib/extract.js`. Backend contracts now need these client helpers:

- `getScreenshotThumbnail(path)` wraps authenticated `GET /file?path=<absolute-path>`, validates the response is an image, and returns a blob URL for use in `<img src>`.
- `getSettings`, `updateSettings`, and `testAnthropicKey` already exist. Confirm their settings shape includes `hook_type_enabled`, `smart_screenshot_picker_enabled`, and `clipboard_screenshot_cap` alongside `comment_intelligence_enabled` and `anthropic_key_set`.
- Sprint 4 MCP needs no new `extract.js` helpers. setup.html uses existing `STC.getToken()` plus authenticated fetch to `GET /mcp/v1/config`.
- Sprint 12 Skill install needs no new `extract.js` helpers. setup.html uses existing `STC.getToken()` plus authenticated fetch to `GET /skill/system-prompt`.

## Error model

Reuse the v1 split:

- Protocol/auth/body validation errors use non-200 HTTP status codes.
- Handled application errors use HTTP 200 with `{"ok": false, "error": "..."}`.
- Clients should display `error` directly unless a friendlier mapped message exists in the extension.

Protocol/auth/body errors:

| HTTP status | Error string | Meaning |
|---:|---|---|
| 400 | `Bad JSON: ...` | Body is not valid JSON. |
| 400 | `Top-level JSON must be an object` | Body parsed as array/string/number instead of object. |
| 400 | `playlist URL invalid` | URL is missing, malformed, or not a supported YouTube playlist URL. |
| 400 | `interval must be an integer` | `interval` cannot be parsed as integer. |
| 400 | `interval must be between 5 and 300` | `interval` outside existing v1 bounds. |
| 400 | `job id invalid` | Job ID fails validation. |
| 403 | `missing or invalid token` | `X-Uoink-Token` missing or stale. |
| 413 | `Body too large (>65536 bytes)` | Body exceeds 64 KB cap. |
| 415 | `Content-Type must be application/json` | POST without JSON content type. |
| 404 | `job not found` | Job ID is valid but unknown. |

Handled application errors and warnings:

| String | Kind | Client behavior |
|---|---|---|
| `yt-dlp playlist preview failed` | error | Show failure; user can retry or choose another playlist. |
| `playlist has no videos` | error | Show failure; do not start job. |
| `playlist exceeds cap` | warning | Not fatal. Show that only the first 10 videos will be processed. |
| `playlist extraction failed: zero videos succeeded` | error | Show failure. Per-video outputs may exist on disk, but there is no completed combined clipboard payload. |
| `job is already finished` | error | Cancel button should stop showing after terminal states. |
| `job cancel failed` | error | Show failure; keep polling job state. |

## Known limitations and resolved decisions

- Per-video failures continue. The job completes if at least one video succeeds and fails only when zero selected videos succeed or the playlist itself cannot preview/start.
- Job state persists across helper restarts via `index.db`. In-flight jobs are marked failed on restart; users restart them manually.
- `jobs.json` and `taxonomy.json` are legacy migration inputs only. After successful Sprint 15 migration they are renamed with `.migrated` suffixes and the SQLite index is authoritative.
- Comments remain background/fire-and-forget.
- Preview `channel` and `duration_seconds` fields are nullable.
- Sprint 17 Hook Type corrections are append-only in `taxonomy_corrections`; the corrected category is also promoted to `taxonomy.hook_type`.
