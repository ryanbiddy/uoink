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
| `queue` | Lists pending captures and when Uoink will try them. |
| `import FILE` | Imports a supported saves file in batches. |
| `import-list URL` | Previews or queues a batch of links. |
| `research` | Starts a research run or lists, checks, opens and publishes runs. |
| `repair-captions ID` | Checks or repairs repeated words in one video's captions. |
| `tidy-transcripts` | Reviews, applies or restores held transcript lines. |
| `backfill status / start / pause / resume` | Controls transcription of saved videos through the helper. |
| `models list / download / delete / use` | Manages local transcription models. |
| `status` | Shows the version, data folder, tool counts and helper status. |
| `connect` | Lists clients or prints a connection recipe. Supported clients accept `--write`. |
| `skill path / install` | Locates the portable skill or copies it to a skills folder. |
| `serve` | Starts the helper or forwards a helper command. |
| `mcp` | Runs the stdio MCP server for a client. |

## Exit codes

| Exit | Meaning | When to use it |
|---|---|---|
| 0 | Success | Use the result. An X text save can succeed while its video waits. |
| 1 | Failure | Read `code` and `error`. An unreadable lookup index returns `library_unreadable`. |
| 2 | Usage error | Fix the command, flag or arguments. The parser writes its diagnostic to stderr. |
| 3 | Missing link | At least one input to `has` is missing. The lookup itself succeeded. |
| 4 | Queued or retryable | Nothing has landed yet. If `queued` is true, Uoink kept the request. If only `retryable` is true, submit it later. |

JSON commands print one object on stdout. Diagnostics go to stderr. Use `--text` for a terminal display. Connection recipes and the stdio server have their own output formats.

## Check a batch

`has` accepts positional links, a UTF-8 file with one link per line, or both. It skips blank lines and lines starting with `#` after leading whitespace. A shelf filter uses the library's case-insensitive shelf spelling. This lookup ran on a fixture library.

```sh
uoink has https://example.test/tides --shelf Research
```

```json
{"ok": true, "results": [{"url": "https://example.test/tides", "key": "url:example.test/tides", "saved": false, "items": []}], "summary": {"checked": 1, "saved": 0, "missing": 1, "by_shelf": {}}}
```

With `https://example.test/tides` in `links.txt`:

```text
uoink has --file links.txt --text
not saved | https://example.test/tides
```

A batch with one match and one miss exits 3.

```text
uoink has "https://example.test/story?id=4999" "https://example.test/missing" --shelf Research --text
saved | Research | Story 4999 [4999]
not saved | https://example.test/missing
```

JSON lists all matching items, including separate X text and video saves. Each item has `item_id`, `title`, `shelf`, `source_type` and `saved_at`. Text prints the first match per input. The summary counts input links. A link with two matches on one shelf counts once on that shelf. An unrecognizable link has a null key and a note.

YouTube, X and Reddit links match by source ID. Web links match across HTTP and HTTPS, default ports, a leading www, trailing slashes, fragments and tracking parameters. Other query parameters and path capitalization matter. A redirected page can match either the pasted or final URL.

```text
uoink shelves counts
{"ok": true, "total": 5, "shelves": [{"shelf": "Uncategorized", "count": 5}]}
```

Counts include unshelved items under the library's fallback name, usually Uncategorized.

## Single-save results

`uoink_video`, `uoink_url`, `uoink_x`, `uoink_page` and `uoink_reddit_thread` accept an optional string `shelf`. The name follows the same rules as a manual shelf move. Naming a shelf on a re-save moves the item. `uoink_note` and `uoink_image` also return the common result fields. Playlists, podcast feeds, list imports and research keep their job or batch replies.

| Field | Meaning |
|---|---|
| `ok` | Whether Uoink accepted or completed the operation. |
| `item_id` | ID of the saved item, or null before a save lands. |
| `title` | Item title when known. |
| `shelf` | Shelf read from the saved row. Null when no shelf was recorded or nothing was saved. |
| `source_type` | Saved item's source kind when known. |
| `url` | Requested link. Null for notes and images. |
| `code` | Stable error code on failure. Null on success, including accepted queue entries. |
| `error` | Human message or the tool's existing structured error on failure. Normally null on success. |
| `queued` | Uoink kept the request for completion. Check `queue` before resubmitting. |
| `retryable` | True for a rate limit, a network error or a busy capture. |

A post with saved text and a queued video has a top-level item ID, exit 0 and `video.queued` set to true. Earlier tool-specific fields such as `video_id`, `slug`, `metadata` and `pending_id` remain available.

## Pass arguments to uoink call

Choose one argument form per call. In `key=value` form the first equals sign separates the key. Each value is parsed as JSON if valid. Numbers, booleans, null, arrays, objects and quoted JSON strings retain their JSON types. Other values stay strings. Quote a whole pair containing spaces so the shell passes one argument.

**Bash** preserves the double quotes inside single-quoted inline JSON. This call saved a note.

```bash
uoink call uoink_note --args '{"text":"Keep the tide tables","title":"Harbor notes"}'
```

```json
{"ok": true, "video_id": "note_45897057dcb", "slug": "harbor-notes-45897057", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "item_id": "note_45897057dcb", "shelf": null, "url": null, "code": null, "queued": false, "retryable": false, "error": null}
```

**Windows PowerShell 5.1** can strip inner double quotes when invoking native commands. Use pairs for simple values and a file for nested JSON.

```powershell
uoink call uoink_note "text=Read the tide tables" "title=Harbor notes"
```

```json
{"ok": true, "video_id": "note_d298bde53dd", "slug": "harbor-notes-d298bde5", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "item_id": "note_d298bde53dd", "shelf": null, "url": null, "code": null, "queued": false, "retryable": false, "error": null}
```

**cmd.exe** also accepts an arguments file. This invocation ran from the folder containing `uoink.cmd`. This example used a UTF-8 file named `arguments.json` containing `{"text":"Read the tide tables","title":"Harbor notes"}`.

```bat
.\uoink.cmd call uoink_note --args-file arguments.json
```

```json
{"ok": true, "video_id": "note_18545e29ab7", "slug": "harbor-notes-18545e29", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "item_id": "note_18545e29ab7", "shelf": null, "url": null, "code": null, "queued": false, "retryable": false, "error": null}
```

Inline JSON and files must contain an object. Files may include a UTF-8 BOM. Duplicate keys at any nesting level, repeated argument names, NaN, Infinity, -Infinity and numbers that overflow to infinity are usage errors. Malformed JSON supplied to `--args` is also a usage error.

This X call failed before extraction because Windows reserves the name CON.

```sh
uoink call uoink_x url=https://x.com/harborfixture/status/123 shelf=CON
```

```json
{"ok": false, "error": "shelf must be a folder name of 1 to 64 characters", "code": "invalid_shelf", "item_id": null, "title": null, "source_type": null, "shelf": null, "url": "https://x.com/harborfixture/status/123", "queued": false, "retryable": false}
```

## Save error codes

| Code | Meaning and next action |
|---|---|
| `article_body_not_found` | No readable article body was found. Check the page and try the extension. |
| `article_extraction_limit` | The article exceeded the extraction limit. Choose a shorter source. |
| `article_extractor_failed` | The article reader failed. Try saving the open page with the extension. |
| `bad_url` | The extractor expected a different link format. Use the post, thread or item URL. |
| `blocked` | The source requires access it did not grant. Check the page in your own browser. |
| `busy` | Another capture or a storage lock prevented this save. Try again later. |
| `consent_required` | Capture needs approval. Review the setting in the dashboard. |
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
| `persist_failed` | The extracted content could not be written. Check the library folder. |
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
| `x_login_wall` | Open the X Article in a signed-in browser and use the extension. |
