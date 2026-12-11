# Uoink agent CLI

Use `has` before a batch to find the links you still need to save. A single save can name its shelf. Read its `item_id` when it finishes, or check the exit code to decide whether to wait.

## Commands

| Command | What it does |
|---|---|
| `has URL ...` | Looks up links locally. Accepts `--file`, `--shelf` and `--text`. |
| `shelves counts` | Counts live items on each shelf, largest first. |
| `shelves tidy / apply / move / undo` | Proposes shelf changes, applies a group, moves named items, or reverses a batch. |
| `capture URL` | Selects the capture tool for a link. Use `--shelf NAME` for one save. |
| `note TEXT` | Saves a note with an optional `--title`. |
| `call TOOL` | Invokes a registry tool with typed arguments. |
| `tools` | Lists the tools. Add `--json` for their input schemas or `--toolset` to select an inventory. |
| `search QUERY` | Finds saved items and matching timestamps. |
| `recent` | Lists the newest saves. |
| `get ID` | Reads an item by ID, or by slug with `--slug`. |
| `cues [ID]` | Lists items by show or publish date, or returns timed cues for one item. |
| `queue` | Shows capture progress, retry times and the estimated time left. |
| `jobs [cancel ID]` | Lists active jobs or requests cancellation. |
| `import FILE` | Imports a supported saves file in batches. |
| `import-list URL` | Previews or queues a batch of links. |
| `research` | Starts a research run or lists, checks, opens and publishes runs. |
| `repair-captions ID` | Checks or repairs repeated words in one video's captions. |
| `tidy-transcripts` | Reviews, applies or restores held transcript lines. |
| `backfill status / start / pause / resume` | Controls transcription of saved videos through the helper. |
| `models list / download / delete / use` | Manages local transcription models. |
| `status` | Shows the version, data folder, tool counts, helper status and when an active YouTube bot-check pause ends. |
| `connect` | Lists clients or prints a connection recipe. Supported clients accept `--write`. |
| `skill path / install` | Locates the portable skill or copies it to a skills folder. |
| `serve` | Starts the helper or forwards a helper command. |
| `mcp` | Runs the stdio MCP server for a client. |

## Exit codes

| Exit | Meaning | When to use it |
|---|---|---|
| 0 | Success | Use the result. An X text save can succeed while its video waits. |
| 1 | Failure | Read `error`. Single-save results also include `code`. An unreadable index gives `has` and `shelves counts` the code `library_unreadable`. |
| 2 | Usage error | Fix the command, flag or arguments. The parser writes its diagnostic to stderr. |
| 3 | Missing link | At least one input to `has` is missing. The lookup itself succeeded. |
| 4 | Queued or retryable | If the whole save is queued, Uoink kept the request. A retryable failure also exits 4, even when the post text already landed. |
| 5 | Partly saved | The text landed and the video failed. Read `video.error` before trying again. |

JSON commands print one object on stdout. Diagnostics go to stderr. Use `--text` for a terminal display. Connection recipes and the stdio server have their own output formats.

## Queue a list

```sh
uoink queue add --file links.txt --shelf Research --priority low --light
uoink queue --shelf Research --all --text
uoink jobs
```

`queue add [URL ...] [--file PATH]` reads links the same way as `has`. Saved links match across shelves and URL spellings. `--shelf NAME` applies to new saves. `--priority high|normal|low` defaults to normal. `--light` stores `detail: light` and passes it to a save tool when that tool accepts detail. The single-save tools in this version have no detail input.

Read `results` in input order. Each `url` has a `status` of `queued`, `already_queued`, `already_saved` or `rejected`. Queued links include a `pending_id`. Rejections carry `invalid` for malformed links or `unsupported` for sources that need a different command. `summary` counts the outcomes. Adding works offline. If another writer keeps the library busy, the command returns `busy`. If `helper_running` is false, open Uoink or use `queue run`. Adding exits 0 on success, 1 for rejected links and 2 for a usage error.

| Command | What happens |
|---|---|
| `queue [--all] [--failed] [--shelf NAME] [--limit N] [--text]` | Shows up to N rows (default 50, maximum 1000). The default view shows active rows. |
| `queue cancel ID_OR_URL ...` or `queue cancel --all` | Cancels waiting or running rows. |
| `queue retry ID_OR_URL ...` or `queue retry --failed` | Makes rows eligible now. Failed list entries start a fresh set of attempts. |
| `queue pause` and `queue resume` | Stops or restarts new claims across processes. |
| `queue clear --done` | Forgets successful entries. Saved library items stay on their shelves. |
| `queue run` | Drains the queue until empty or paused. Ctrl+C or cancelling its `queue_run` job leaves unfinished rows for the next run. |
| `jobs [--text]` and `jobs cancel ID` | Shows active jobs and requests cancellation by the displayed ID. |

Queue status exits 0. `counts`, `queue` and `next_retry_at` retain their original meanings. `state_counts` counts waiting, running, done, failed and cancelled rows. `running` includes `elapsed_seconds`. `next.starts_at` estimates when the next eligible save can start. `eta_seconds` estimates the wait to start the last item at the current pace. Capture duration varies. When a waiting link has already been saved, its receipt includes `already_saved: true`. `paused_reason` reports `paused_by_user`, `helper_not_running`, `bot_check` or `rate_limited`. Read `pacer.until` for the end of a network pause. On `uoink status` and `/health`, the field is `youtube_pacer.until`.

A video queued from a session keeps its `session_id`. When it finishes, Uoink adds it to that session. If you already closed the session, open its saved notes to see the video. Cancelling the session cancels its waiting videos.

Each row includes its `queue_state` (waiting, running, done, failed or cancelled), shelf, detail, priority, source, attempt count, last error message and code, next retry, and creation, start and update times. A busy slot, network failure, 429 or bot check schedules another try. Five retryable failures end a list entry with `gave_up`. Permanent failures keep the save's code. Bulk changes report `changed`, the number of rows affected.

Uoink backs up the library index before upgrading an existing queue. A helper from before 3.20 can still process its older video retries. It leaves the new queue entries for 3.20 to finish.

Set `youtube_pace_seconds` in settings to an integer from 0 to 900. The default gap is 60 seconds with up to 20% jitter. A dashboard or extension save skips the normal gap and advances the clock. During a shared cooldown the helper can queue the save immediately. Channel verification also observes the shared cooldown. `status` and `/health` expose `youtube_pacer` with `gap_seconds`, `reason`, `next_allowed_at`, `until` and recent bot-check `hits`. Pacer times are Unix seconds. A CLI capture that uses or waits for a YouTube slot includes `waited_seconds` in its result. It reports waits on stderr.

## Check a batch

`has` accepts positional links, a UTF-8 file with one link per line, or both. It skips blank lines and lines starting with `#` after leading whitespace. A shelf filter uses the library's case-insensitive shelf spelling. This lookup ran on a fixture library.

```sh
uoink has https://example.test/tides --shelf Research
```

```json
{"ok": true, "results": [{"url": "https://example.test/tides", "key": "url:example.test/tides", "saved": false, "items": []}], "summary": {"checked": 1, "saved": 0, "missing": 1, "items": 0, "by_shelf": {}}}
```

With `https://example.test/tides` in `links.txt`:

```text
uoink has --file links.txt --text
not saved | https://example.test/tides
```

A batch with one match and one miss exits 3. Agents can run the same lookup with `uoink_has` in the full MCP toolset. A missing link is a successful tool result, so `uoink call uoink_has` exits 0.

```text
uoink has "https://example.test/story?id=4999" "https://example.test/missing" --shelf Research --text
saved | Research | Story 4999 [4999]
not saved | https://example.test/missing
```

JSON lists all matching items, including separate X text and video saves. Each item has `item_id`, `title`, `shelf`, `source_type` and `saved_at`. Text prints the first match per input. The format of `saved_at` follows the save type. The summary counts input links under `checked`, `saved` and `missing`. `items` counts distinct saved items. `by_shelf` counts each matched item once on its shelf, even when several input links match it. An unrecognizable link has a null key and a note.

YouTube, X, Reddit and Hacker News links match by source ID. Web links match across HTTP and HTTPS, default ports, a leading www, trailing slashes, fragments and tracking parameters. Other query parameters and path capitalization matter. A redirected page can match either the pasted or final URL.

```text
uoink shelves counts
{"ok": true, "total": 6, "shelves": [{"shelf": "Uncategorized", "count": 6}]}
```

Counts include unshelved items under the library's fallback name, usually Uncategorized.

## Single-save results

`uoink_video`, `uoink_url`, `uoink_x`, `uoink_page` and `uoink_reddit_thread` accept an optional string `shelf`. The name follows the same rules as a manual shelf move. If every shelf hint slot belongs to a waiting save, a new named save returns `busy` and can be retried later. Naming a shelf on a re-save moves the item. An invalid `capture --shelf` is a CLI usage error (exit 2). The same name passed to `call` or MCP returns `invalid_shelf`. `uoink_note` and `uoink_image` also return the common result fields. Playlists, podcast feeds, list imports and research keep their job or batch replies.

Uoink records the shelf in the library index. X and Hacker News text files stay in their own folders on disk. Videos go in the shelf's folder.

| Field | Meaning |
|---|---|
| `ok` | Whether Uoink accepted or completed the operation. |
| `item_id` | ID of the saved item, or null before a save lands. |
| `title` | Item title when known. |
| `shelf` | Shelf read from the saved row. Null when no shelf was recorded or nothing was saved. |
| `source_type` | Saved item's source kind when known. |
| `url` | The tool’s canonical link or the link stored with the item. Falls back to the requested link. |
| `requested_url` | Link exactly as supplied. Null for notes and images. |
| `code` | Stable error code on failure, or `video_failed` for a partial save. Null on complete and queued saves. |
| `error` | Human message or the tool's existing structured error on failure. Normally null on success. |
| `queued` | Uoink kept the request for completion. Check `queue` before resubmitting. |
| `partial` | True when the post text landed and the video failed. False for complete, queued and wholly failed saves. |
| `retryable` | True when a save fails with a bot check, rate limit, network error or busy capture. A partial save uses the video failure's value. |

On a partial save, `ok` stays true and `item_id` identifies the text. Read `partial_reason` for the outcome and `video.error` for the cause. `uoink_url` and `capture` use the single-video codes for `video.code`, including `bot_check` and `rate_limited`. Those refusals include `retry_after_seconds` when the shared YouTube pacer has an active cooldown for this profile. On partial saves the wait appears in both the top-level and video results.

When YouTube asks for a bot check on a video, Uoink can queue the link (`ok: true`, `queued: true`, `reason: youtube_bot_check`) or refuse the save (`code: bot_check`). Both exit 4. Wait, then run the save again, or let Uoink retry a queued link. To see when the running helper's pause ends, use `uoink status`.

A post with saved text and a queued video has a top-level item ID, exit 0 and `video.queued` set to true. Earlier tool-specific fields such as `video_id`, `slug`, `metadata` and `pending_id` remain available.

## Pass arguments to uoink call

Choose one argument form per call. In `key=value` form the first equals sign separates the key. Each value is parsed as JSON if valid. Numbers, booleans, null, arrays, objects and quoted JSON strings retain their JSON types. Other values stay strings. Quote a whole pair containing spaces so the shell passes one argument.

**Bash** preserves the double quotes inside single-quoted inline JSON. This call saved a note.

```bash
uoink call uoink_note --args '{"text":"Keep the tide tables","title":"Harbor notes"}'
```

```json
{"ok": true, "video_id": "note_05db097b9cb", "slug": "harbor-notes-05db097b", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "url": null, "item_id": "note_05db097b9cb", "shelf": null, "requested_url": null, "code": null, "queued": false, "partial": false, "retryable": false, "error": null}
```

**Windows PowerShell 5.1** can strip inner double quotes when invoking native commands. Use pairs for simple values and a file for nested JSON.

```powershell
uoink call uoink_note "text=Read the tide tables" "title=Harbor notes"
```

```json
{"ok": true, "video_id": "note_1a84d4cccac", "slug": "harbor-notes-1a84d4cc", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "url": null, "item_id": "note_1a84d4cccac", "shelf": null, "requested_url": null, "code": null, "queued": false, "partial": false, "retryable": false, "error": null}
```

**cmd.exe** also accepts an arguments file. This invocation ran from the folder containing `uoink.cmd`. This example used a UTF-8 file named `arguments.json` containing `{"text":"Read the tide tables","title":"Harbor notes"}`.

```bat
.\uoink.cmd call uoink_note --args-file arguments.json
```

```json
{"ok": true, "video_id": "note_5d679223914", "slug": "harbor-notes-5d679223", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "url": null, "item_id": "note_5d679223914", "shelf": null, "requested_url": null, "code": null, "queued": false, "partial": false, "retryable": false, "error": null}
```

Inline JSON and files must contain an object. Files may include a UTF-8 BOM. Duplicate keys at any nesting level, repeated argument names, NaN, Infinity, -Infinity and numbers that overflow to infinity are usage errors. Malformed JSON supplied to `--args` is also a usage error.

This X call failed before extraction because Windows reserves the name CON.

```sh
uoink call uoink_x url=https://x.com/harborfixture/status/123 shelf=CON
```

```json
{"ok": false, "error": "shelf must be a folder name of 1 to 64 characters", "code": "invalid_shelf", "url": "https://x.com/harborfixture/status/123", "item_id": null, "title": null, "source_type": null, "shelf": null, "requested_url": "https://x.com/harborfixture/status/123", "queued": false, "partial": false, "retryable": false}
```

## Codes by save tool

When the extractor reports an HTTP status, 429 maps to `rate_limited`, 408 to `network`, 502–504 to `busy`, and 404 or 410 to `not_found`. An X post that returns 404 reports `fetch_failed`. Reddit's own refusal (403 or 429) stays `reddit_blocked`. Connection failures and download timeouts can return `network` when the extractor supplies the exception. An unclassified failure returns `failed`.

| Tool | Possible codes |
|---|---|
| `uoink_video` | `blocked`, `bot_check`, `busy`, `failed`, `invalid_arguments`, `invalid_shelf`, `invalid_url`, `media_requires_ffmpeg`, `network`, `not_found`, `rate_limited`, `save_failed`, `unsupported_url` |
| `uoink_url` | `bad_url`, `blocked`, `bot_check`, `busy`, `disabled`, `failed`, `fetch_failed`, `invalid_arguments`, `invalid_shelf`, `invalid_url`, `media_requires_ffmpeg`, `network`, `not_found`, `parse_failed`, `rate_limited`, `save_failed`, `unsupported_item`, `video_failed` |
| `uoink_x` | `bad_url`, `busy`, `disabled`, `empty`, `failed`, `fetch_failed`, `invalid_arguments`, `invalid_shelf`, `invalid_url`, `parse_failed`, `rate_limited`, `save_failed` |
| `uoink_page` | `article_body_not_found`, `blocked`, `busy`, `failed`, `feed_unreachable`, `fetch_failed`, `host_not_allowed`, `invalid_arguments`, `invalid_shelf`, `invalid_url`, `network`, `not_found`, `page_fetch_failed`, `page_fetch_too_large`, `page_redirect`, `parse_failed`, `rate_limited`, `save_failed`, `unsupported_item`, `unsupported_source`, `upstream_http_error`, `validation_error`, `x_login_wall` |
| `uoink_reddit_thread` | `bad_url`, `blocked`, `busy`, `failed`, `fetch_failed`, `invalid_arguments`, `invalid_shelf`, `invalid_url`, `network`, `not_found`, `parse_failed`, `rate_limited`, `reddit_blocked`, `save_failed` |
| `uoink_note` | `empty`, `failed`, `invalid_arguments`, `rate_limited`, `save_failed` |
| `uoink_image` | `empty`, `failed`, `invalid_arguments`, `rate_limited`, `save_failed`, `too_large`, `unsupported` |

## Save error codes

| Code | Meaning and next action |
|---|---|
| `article_body_not_found` | No readable article body was found. Check the page and try the extension. |
| `bad_url` | The extractor expected a different link format. Use the post, thread or item URL. |
| `blocked` | The source requires access it did not grant. Check the page in your own browser. |
| `bot_check` | YouTube asked for a bot check. Retry after the reported cooldown, or back off if no wait is known. |
| `busy` | Another capture or a storage lock prevented this save. Try again later. |
| `disabled` | The owner switched off this capture type. Check the capture setting. |
| `empty` | The note, image or post contains nothing to save. Supply content. |
| `failed` | Read the message for the specific failure before submitting the call again. |
| `feed_unreachable` | DNS did not provide a usable address. Check the hostname and local connection. |
| `fetch_failed` | The source-specific extractor could not fetch the item. Read the source’s message. |
| `host_not_allowed` | The site needs capture approval. Review its hostname in the dashboard. |
| `invalid_arguments` | Correct the tool arguments, including base64 image data. |
| `invalid_shelf` | Use a folder-safe name of 1–64 characters. Reserved device names such as CON are invalid. |
| `invalid_url` | A link is missing or malformed. Supply the full URL. |
| `media_requires_ffmpeg` | The media runtime is unavailable. Follow the platform instructions in the error. |
| `network` | The connection failed or timed out. Retry when the source is reachable. |
| `not_found` | The source returned 404 or 410. Check whether the link still opens. |
| `page_fetch_failed` | Check the page address and the fetch diagnostic. |
| `page_fetch_too_large` | The page exceeded the fetch limit. Choose a smaller source. |
| `page_redirect` | The redirect could not be followed. Check the reported destination or copy the link from your browser. |
| `parse_failed` | The extractor could not read the response. Check that the page still contains the item. |
| `rate_limited` | The source or tool reached its request limit. Space out calls and retry later. |
| `reddit_blocked` | Reddit refused the automatic read. If the thread is visible in your browser, use the extension. |
| `save_failed` | Uoink could not store the item. Check available space and the library folder. |
| `too_large` | The image exceeds the size limit. Submit a smaller image. |
| `unsupported` | Use a PNG, JPEG or WebP image. |
| `unsupported_item` | This Hacker News item has no supported story thread. Use a story or comment link. |
| `unsupported_source` | The requested source or destination is outside the supported public URL rules. Check the link. |
| `unsupported_url` | The tool cannot save this kind of link. Choose the matching capture tool. |
| `upstream_http_error` | The source returned an unsuccessful HTTP response. Check the reported status. |
| `validation_error` | The source address was rejected. Correct the URL before retrying. |
| `video_failed` | The post text is saved. Read `video.code` for the video failure. |
| `x_login_wall` | Open the X Article in a signed-in browser and use the extension. |
