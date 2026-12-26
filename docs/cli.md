# Uoink agent CLI

Use `has` before a batch to find the links you still need to save. A single save can name its shelf. Read its `item_id` when it finishes, or check the exit code to decide whether to wait.

## Commands

| Command | What it does |
|---|---|
| `doctor` | Checks the launcher, settings, output folder, index, helper and capture tools without saving anything. |
| `has URL ...` | Looks up links locally. Accepts `--file`, `--shelf`, `--complete`, `--strict`, `--connected` and `--text`. |
| `check URL ...` | Looks up links without saving them: there or gone, what each is, its numbers and whether it is saved. Accepts `--file`, `--max`, `--fail-on-dead`, `--connected` and `--text`. |
| `shelves counts` | Counts live items on each shelf, largest first. Add `--size` for file bytes and completeness. |
| `audit [--shelf NAME]` | Counts items with words and reports completeness, file bytes and duplicate links without changing the library. |
| `shelves tidy / apply / move / undo` | Proposes shelf changes, applies a group, moves named items, or reverses a batch. |
| `capture URL` | Selects the capture tool for a link. Use `--shelf NAME` for one save. A video takes `--light`, `--full` or `--captions-only`, plus `--original-language` or `--highlights` on YouTube. |
| `pack --shelf NAME --output DIR` | Writes cited Markdown parts and an index. Optional `--token-budget` bounds each part. `--skip-sponsors` leaves out tagged sponsor reads. |
| `export --shelf NAME --flat --output DIR` | Writes one text file per saved item and an index. |
| `note TEXT` | Saves a note with an optional `--title`. |
| `call TOOL` | Invokes a registry tool with typed arguments. |
| `tools` | Lists the tools. Add `--json` for their input schemas or `--toolset` to select an inventory. |
| `search QUERY` | Finds saved items and matching timestamps. Accepts `--skip-sponsors` or `--connected`. |
| `recent` | Lists the newest saves. |
| `get ID` | Reads an item by ID, or by slug with `--slug`. `--connected` reads the connected library's copy. |
| `cues [ID]` | Lists items by show or publish date, or returns timed cues for one item. Accepts `--skip-sponsors`. |
| `queue` | Shows capture progress, retry times and the estimated time left. |
| `queue status` | Shows queue rows, estimates and active jobs on this computer in one answer. |
| `jobs [cancel ID]` | Lists active jobs or requests cancellation. |
| `coverage` | Finds saves a digest or research run left out, then previews and confirms passage reads or retries. |
| `verify-script FILE` | Compares quotes and times in a script or saved note with saved timed passages. |
| `channels ACTION` | Records view snapshots, compares saved videos of similar ages and shows one video's timeline. Only `refresh` contacts YouTube. |
| `sponsors ACTION ID` | Lists, suggests, adds, deletes or counts sponsor-read tags on a saved transcript. |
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
| 1 | Failure | Read `error`. Single-save results also include `code`. `call` with a name no tool has gives the code `unknown_tool`. An unreadable index gives `has`, `audit` and `shelves counts` the code `library_unreadable`. `doctor` exits 1 when any check reports an error. |
| 2 | Usage error | Fix the command, flag or arguments. The parser writes its diagnostic to stderr. |
| 3 | Missing link | At least one input to `has` is missing. With `--complete`, also when a saved link has only partial or empty saves. With `--strict`, also when a link's saves are `unknown`. `check --fail-on-dead` also exits 3 when a link is gone. `audit --covered-by` exits 3 if an item is missing from the supplied files or the selection is empty. `coverage`, `verify-script`, `channels snapshot`, `channels refresh` and `channels report` exit 3 when the answer needs your review. Each section below says when. |
| 4 | Queued or retryable | If the whole save is queued, Uoink kept the request. A retryable failure also exits 4, even when the post text already landed. `check` exits 4 when some link has `retryable: true`. |
| 5 | Partly saved | The text landed and the video failed. Read `video.error` before trying again. |

JSON commands print one object on stdout. Diagnostics go to stderr. Use `--text` for a terminal display. Connection recipes and the stdio server have their own output formats.

## Check your setup

```sh
uoink doctor --text
```

`doctor` checks the process you run it from. It reads settings and tests a write in the output folder, which must already exist. It opens the index if there is one and checks up to 500 indexed files. It runs the local CLI with `--help`, yt-dlp with `--version`, and FFmpeg and FFprobe with `-version`. It sends no web request, loads no model, opens no credential store and creates no folder or index.

Each row in `checks` has an `id`, `label`, `status`, `message` and `fix`. The status is `ok`, `warning`, `error`, `unknown` or `skipped`. Warnings, unknowns and skips exit 0. Any error exits 1 with `code: doctor_failed`, and the answer still lists every check. A helper warning can appear while local commands keep working. The `agent_saves` row shows the default video detail that agents and the CLI will use.

If a scheduled Mac job fails, run `uoink doctor` from that job. Terminal can
have different permissions. Without an attached terminal on macOS, both
`doctor` and the dashboard’s **Setup checks** allow up to 15 seconds each for
CLI help and the yt-dlp version check. These checks run in parallel and
share a 20-second overall limit.
Other checks still have three seconds each. A timeout means the check didn't
finish in time. Try the same command at normal priority before reinstalling.

`uoink serve doctor` still runs the older helper report, with index migration status and the stdio MCP check. It writes its JSON to stderr.

## Export a shelf as text

```sh
uoink pack --shelf Research --output ./research-pack --token-budget 20000
uoink export --shelf Research --flat --output ./research-flat --text
uoink pack --shelf Research --output ./research-evidence --cues --comments
```

Both commands read saved files without starting the helper or changing a save.
They write Markdown source files, `INDEX.md` and `index.json` in a new directory.
The parent directory must exist. Existing destinations are refused.

`pack` splits long sources into numbered parts. Each part repeats the item's ID,
title, public source URL and saved completeness information. The default budget
is 20,000 estimated tokens per part; accepted budgets range from 128 to 1,000,000.
The estimate is UTF-8 bytes divided by four, rounded up. It is not a model-specific
token count. Attribution counts toward the budget, so a long URL or title may
require a larger budget. Splitting retains every character of the cleaned source
text, including long lines and Unicode. Each file's `body_bytes` records the body
length before its final added newline, allowing exact reconstruction across parts.

`export --flat` writes one Markdown file per item with a safe, stable filename.
Both formats prefer saved media transcripts, retain timestamp links, and exclude
held lines. Pages, posts and notes use their saved body. Local paths are redacted;
remote images and HTML tags are removed. Nothing is fetched. Media, screenshots,
raw comment files and the database are not copied.

Add `--skip-sponsors` to leave out transcript lines inside the sponsor reads
you tagged with [`uoink sponsors`](#skip-sponsor-reads). A line that overlaps a
tag is dropped whole and the remaining times stay as saved. A video or episode
without a timed transcript is skipped with `no_transcript`. `index.json` gives
`excluded_cues` and `excluded_seconds` for the export and for each item.

### Keep quotes and audience reactions separate

Both commands accept `--cues` and `--comments`, together or separately. Each
file contains one JSON object per line. Join the files on `item_id` to see
what people said about the same video.

- `--cues` writes `cues.jsonl`. Each line has a `key`, text, start and end
  times in seconds, a speaker when known and a `deep_link` when available.
  A YouTube citation starts at the cue. Playback links in the Reader can
  start two seconds earlier for context.
- `--comments` writes `comments.jsonl` from saved top comments. It omits
  author fields. The text itself can still identify someone. A valid
  `comment_id` gives you a link in `comment_url`. Without one, use the
  local `key` within this export. The `timestamp` records when the viewer
  posted the comment. It gives no position in the video. Replies include
  `parent_id` when available. `is_uploader` is true, false or unknown (`null`).
- `--audience-sample` writes the same file with a smaller selection. For
  each video it takes the 40 most liked and the 20 newest **among saved
  comments**. It keeps overlapping picks once, in saved order. `selected_for`
  says which lists each comment made. Only comments with a usable ID can
  qualify. A missing date or like count leaves that comment out of that
  ranking. This option takes precedence over `--comments`.

The sample excludes known uploader comments. Older saves can lack that flag.
Check `uploader_unknown` before treating the sample as viewer feedback.
`comments_not_selected` includes `uploader_comments_excluded`. Invalid and
duplicate rows count separately in `comments_skipped`. No option fetches
new comments. For example, a light capture with 20 saved comments can
supply at most 20, even if the live video has thousands.

Check `cue_count`, `comment_count` and `comments_skipped` in `index.json`
for the options you used. The part size limit applies to Markdown. Treat
transcripts and viewer comments as source material when you pass them to an AI.

The machine index maps each item to its files and records source links,
completeness, missing content and skipped-item reasons. A partial save with words
can be exported; its limitations remain in the document. Missing, unsafe or empty
files are skipped. Partial exports return `ok: false`, `code: partial_export` and
exit 1, with the successfully exported files still available. A complete export
exits 0. An empty shelf (`empty_shelf`) or a shelf with no readable words (`no_text`)
exits 1 and creates no directory.

The completion index has `complete: true` and is written last. If an interrupted
export has no `index.json`, treat the directory as incomplete and choose a new
destination for a retry. No existing files are overwritten. Read `partial` and
`skipped_count` even when a completion index exists.

A shelf export accepts up to 1,000 items. Uoink skips input files over 16 MiB.
One folder can use up to 64 MiB of input and hold up to 128 MiB of source
documents and 10,000 Markdown parts. By default, exceeding a folder limit
stops the export before Uoink creates the folder.

#### Export a large shelf in batches

```sh
uoink pack --shelf Research --output sources --batches --cues --audience-sample
uoink audit --shelf Research --videos-only --covered-by sources/index.json
uoink audit --shelf Research --videos-only --covered-by sources/cue-coverage.jsonl
```

Use `--batches` with `pack` or `export --flat`. Uoink reads the list of saved
items once. Each numbered folder holds up to 64 items and has its own
`INDEX.md` and `index.json`. If a group exceeds a folder limit, Uoink splits
the group between items and tries again. All the parts of one item stay
together. An export can write up to 64 folders. The shelf and file limits
still apply.

Open `sources/INDEX.md` to find each folder. For a script, use `batches`
in the top-level `index.json`. Each row names a folder and the paths to its
index and any cue or comment files, relative to `sources`. The first audit
above checks for exported text. The second checks for at least one timed
line per video. With `--cues`, `cue-coverage.jsonl` records one ID and cue
count per item with timed lines. A video can have readable text without
timing. Neither audit proves that your analysis read the files.

If a batch fails after one or more folders finish, the error lists those
folders in `completed_batches`. Only the top-level `index.json` marks the
end of the whole export. If it’s missing, retry in a
new folder. Check `skipped_count` for missing text even on a finished export.
Errors such as `output_exists`, `invalid_budget`, `library_unreadable`,
`input_limit`, `item_limit`, `batch_limit`, `output_limit` and `export_failed` exit 1. Invalid CLI
syntax or an empty shelf name exits 2. Add `--text` for a short terminal result.


## Audit a shelf

```sh
uoink audit --shelf Research --text
uoink shelves counts --size
```

Both commands read the saved index and measure files. They do not start the helper,
capture anything or change the library. Shelf matching ignores case and repeated
spaces. Omit `--shelf` to audit every shelf. Deleted items are excluded.

The audit returns these fields. Shelf summaries carry the same counts and sizes.

| Field | Meaning |
|---|---|
| `total` | Number of saved items selected. |
| `with_words` | Items with positive transcript or body evidence in saved metadata or indexed citations. |
| `words_unknown` | Items whose saved evidence does not establish whether they have words. |
| `completeness` | Counts of `complete`, `partial`, `empty` and `unknown`, using the same rules as `has`. |
| `size_bytes` | Sum of known file lengths in the selected capture folders. Shared files count once in each summary. |
| `size_complete` | False if a saved file is missing, unsafe or unreadable, or the scan reached its 50,000-entry limit. |
| `disk_incomplete_items` | Items whose file sizes could not be fully measured. |
| `duplicate_items` | Extra items in groups with matching normalized indexed links. |
| `duplicates` | Duplicate groups, each containing `item_ids`. |
| `items` | Item ID, title, shelf, source type, `has_words`, completeness, missing content and size results. |
| `shelves` | Counts and file sizes grouped by shelf. |

`has_words` is true, false or null. Old saves with no word evidence remain unknown.
These are saved facts, not a fresh transcription or an assertion that the source
is still online. Duplicate detection uses indexed URL aliases and YouTube IDs;
it does not compare file contents or remove anything.

File sizes include media and other files in each capture folder. They are file
lengths, not allocated filesystem blocks. Files outside configured library roots
and links beneath those roots are excluded. When `size_complete` is false,
`size_bytes` is a lower bound. A loose file directly in a library root contributes
only its own size. Shelf sizes can overlap when shelves share files; the overall
total counts each file once.

An audit returns `ok: true`, `audit: true` and the requested `shelf` (null for all
shelves). An incomplete disk measurement still exits 0 and carries the incomplete
flags. An unreadable index returns `library_unreadable` and exits 1. An empty shelf
name is a usage error and exits 2. A shelf with no matches returns zero counts.
`shelves counts --size` returns the summary fields and shelves, without item or
duplicate groups or totals. Size summaries sort by shelf name. Plain `shelves counts` keeps its original result and largest-first order.

### Check which saves made it into a digest

```sh
uoink audit --shelf Research --videos-only --covered-by digest-ids.txt --text
uoink audit --shelf Research --covered-by first/index.json --covered-by second/index.json
```

Use one saved item ID or YouTube video URL per line in a UTF-8 text file.
A `.jsonl` file can carry `item_id` or `video_id` on every row. For a pack
or flat export, use its completed `index.json`. Only exported items count.
Repeat `--covered-by` to combine files. Shared items count once in the total
and once on each shelf they belong to. `--videos-only` selects videos and Shorts.

Check `coverage.missing_ids` for the full list. `matched` counts saved IDs
in the supplied files, `missing` counts selected saves absent from them,
and `outside` counts distinct supplied IDs outside the selection. A match
establishes that the file names the item. Check each quote and its timestamp
separately. A stale digest can still list the right IDs.

With `--covered-by`, missing items or an empty selection give exit 3 even
when the audit itself succeeded. Invalid inputs give exit 2. Finish writing
each file before you run the audit. Uoink rejects duplicate JSON keys,
non-finite numbers and files whose length changes during the read. Supply at most
64 regular files, 128 MiB total, 100,000 distinct IDs, 8 MiB per JSON index
and 1 MiB per text or JSONL line. Uoink never follows links inside these files.

## Check the output folder before a batch

Run `uoink status --check-output` from the account and launcher that will
save the files. It shows the CLI's active `output_dir`, creates that folder
if needed, and writes and removes a small test file there. Check the path
as well as the exit code. A helper running under another account can have
different permissions.

| Result | Exit | `output_writable` |
|---|---|---|
| The write succeeded | 0 | `true` |
| `output_unwritable` | 1 | `false` |
| `output_check_timeout` | 1 | `null` |

The write check has a five-second limit. Allow extra time for startup.
Plain `status` reports the helper and version without requesting this test.
An audit can succeed on a read-only folder.

Before taking a waiting item, the queue worker checks the same folder.
A failed check leaves that item waiting with its attempts intact. The
resident helper checks again. `uoink queue run` returns the error so a
script can stop. Check disk space and permissions, then run it again.

## Queue a list

```sh
uoink queue add --file links.txt --shelf Research --priority low --light
uoink queue --shelf Research --all --text
uoink queue status --text
```

`queue add [URL ...] [--file PATH]` reads links the same way as `has`. Saved links match across shelves and URL spellings. `--shelf NAME` adds a membership to a saved item or records it on the waiting capture. `--priority high|normal|low` defaults to normal. A video without a detail flag uses `agent_default_detail`, as described in [Save a video for research](#save-a-video-for-research). `--light`, `--full`, `--captions-only`, `--original-language` and `--highlights` work as they do for `capture`. Each row keeps its options, so a retry saves the same way. A full request upgrades a waiting light video. A YouTube link already waiting with other captions-only, original-language or highlights options comes back `rejected` with `capture_policy_conflict`. Let that row finish or cancel it first. An impossible combination comes back with `invalid_capture_options`.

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
| `queue status [--all] [--failed] [--shelf NAME] [--limit N] [--text]` | Shows the same rows as `queue` plus every active job on this computer. `--shelf` filters rows and keeps all jobs. |
| `queue cancel --job ID` | Requests cancellation of one active job from `queue status`. It can't be combined with rows or `--all`. |

Queue status exits 0. `counts`, `queue` and `next_retry_at` retain their original meanings. `state_counts` counts waiting, running, done, failed and cancelled rows. `running` includes `elapsed_seconds`. `next.starts_at` estimates when the next eligible save can start. `eta_seconds` estimates the wait to start the last item at the current pace. Capture duration varies. When a waiting link has already been saved, its receipt includes `already_saved: true`. `paused_reason` reports `paused_by_user`, `helper_not_running`, `bot_check` or `rate_limited`. Read `pacer.until` for the end of a network pause. On `uoink status` and `/health`, the field is `youtube_pacer.until`. `queue status` adds `jobs`. Each job has `can_cancel`, which is false while Uoink writes a finished save into the library.

A video queued from a session keeps its `session_id`. When it finishes, Uoink adds it to that session. If you already closed the session, open its saved notes to see the video. Cancelling the session cancels its waiting videos.

Each row includes its `queue_state` (waiting, running, done, failed or cancelled), shelf, detail, priority, source, attempt count, last error message and code, next retry, and creation, start and update times. A busy slot, network failure, 429 or bot check schedules another try. A saved video receipt includes its detail, completeness and missing parts. For research, a video must have usable transcript text. A wordless result ends the entry with `missing_transcript`. Five retryable failures end a list entry with `gave_up`. Permanent failures keep the save's code. A full request that only ever produces a light copy is retried three times, then ends failed with `light_only`. The light copy stays in your library on the shelves you asked for. Bulk changes report `changed`, the number of rows affected.

Uoink backs up the library index before upgrading an existing queue. A helper from before 3.20 can still process its older video retries. It leaves the new queue entries for 3.20 to finish.

Set `youtube_pace_seconds` in settings to an integer from 0 to 900. The default gap is 60 seconds with up to 20% jitter. A dashboard or extension save skips the normal gap and advances the clock. During a shared cooldown the helper can queue the save immediately. Channel verification also observes the shared cooldown. `status` and `/health` expose `youtube_pacer` with `gap_seconds`, `reason`, `next_allowed_at`, `until` and recent bot-check `hits`. Pacer times are Unix seconds. A CLI capture that uses or waits for a YouTube slot includes `waited_seconds` in its result. It reports waits on stderr. During a shared bot-check or 429 cooldown, scraper checks return the reason and retry delay. Exit 4 means at least one link can be retried. Video and Short checks using the YouTube Data API can continue.

### Resume a light save

If YouTube pauses a caption download or the request fails, Uoink keeps
the light copy on its shelves and retries the missing words. A wait before
a request starts costs no attempt. After five failed attempts the row
reports `gave_up`. A confirmed absence of captions ends the caption retries.
Research still needs usable words, and missing comments alone never start
a retry.

You can run `uoink queue add --light --file links.txt` again to repair
older light saves that recorded a caption failure. There’s no need to
name a shelf again. A research run that picks a waiting light save keeps
it light. An explicit full capture can still upgrade it.

## Check a batch

`has` accepts positional links, a UTF-8 file with one link per line, or both. It skips blank lines and lines starting with `#` after leading whitespace. A shelf filter uses the library's case-insensitive shelf spelling. This lookup ran on a fixture library.

```sh
uoink has https://example.test/tides --shelf Research
```

```json
{"ok": true, "results": [{"url": "https://example.test/tides", "key": "url:example.test/tides", "saved": false, "complete": false, "items": []}], "summary": {"checked": 1, "saved": 0, "partial": 0, "unknown": 0, "missing": 1, "items": 0, "by_shelf": {}}}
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

JSON lists all matching items, including separate X text and video saves. Text prints the first match per input. Each item has `item_id`, `title`, `shelf`, `shelves`, `source_type`, `saved_at`, `completeness` and `missing`. The format of `saved_at` follows the save type. A link has `saved: true` when it matches any item. Its `complete` is `true` when at least one match is complete, `false` when none is complete and at least one is `partial` or `empty`, and `null` only when every match is `unknown`. A link with no match has `complete: false`. A queued or failed save answer for the link picks its match the same way. An older video, podcast, page or thread can report `unknown` when its index row lacks the facts needed to judge it. Saving it again records those facts.

A video ten minutes or longer whose captions stop before 90% of it also has `caption_coverage`: `state` (`cut_short` under 25%, `ends_early` from 25%), `reach_seconds`, `covered_seconds`, `duration_seconds` and a `note` such as "The captions stop at 0:39 of 30:00". Exactly 90% or more has no field. This is a warning only: it does not change `completeness`, `missing`, `complete` or the exit code of `--complete`, so a script that saves again on exit 3 behaves as before. Text mode adds the note after the item. Saving a `cut_short` link again usually fetches the same short track. The connected library doesn't carry `caption_coverage` yet.

For example, suppose the only match for `https://youtu.be/abcdefghijk` is a saved video with screenshots and no spoken words. Its item reports `"completeness": "partial"` and `"missing": ["transcript"]`. Running `uoink has https://youtu.be/abcdefghijk` exits 0. Adding `--complete` exits 3 and moves the link from `saved` to `missing` in the summary. The link itself still has `saved: true`, so the runner can distinguish a retry from a first save. Pass `complete_only: true` to `uoink_has` for the same counts.

`--complete` does not count a link whose matches are all `unknown` as missing, so a runner does not save a whole older library again. Add `--strict` (or `strict: true` on `uoink_has`) to count those links as missing too. `--strict` works on its own and implies `--complete`.

The summary always adds up: `checked` is `saved` plus `missing`. Without a flag, `saved` counts links with any match. With `--complete`, it counts links whose `complete` is `true` or `null`. With `--strict`, only `true`. `partial` counts saved links whose `complete` is `false`, and `unknown` counts links whose `complete` is `null`. Both are reported whatever flag you pass. `items` counts distinct matched items. `by_shelf` counts each matched item once on its shelf, even when several input links match it. An unrecognizable link has a null key and a note.

YouTube, X, Reddit and Hacker News links match by source ID. Web links match across HTTP and HTTPS, default ports, a leading www, trailing slashes, fragments and tracking parameters. Other query parameters and path capitalization matter. A redirected page can match either the pasted or final URL.

```text
uoink shelves counts
{"ok": true, "total": 6, "shelves": [{"shelf": "Uncategorized", "count": 6}]}
```

Counts include unshelved items under the library's fallback name, usually Uncategorized.

## Check links before saving

`check` tells you, before you spend a save on a link, whether the link is real, what it is and whether it is already saved. It never saves anything and never changes library items, the index or the retry queue. YouTube checks through yt-dlp load the helper code and may write to Uoink's own log. It takes links the same way `has` does: positional links, `--file` with one link per line, or both. Each distinct link is looked up once, so two spellings of one video cost one lookup.

```sh
uoink check https://youtu.be/abcdefghijk
```

```json
{"ok": true, "results": [{"url": "https://youtu.be/abcdefghijk", "key": "yt:abcdefghijk", "kind": "video", "alive": true, "title": "Tide tables explained", "author": "Harbor Fixture", "channel": "Harbor Fixture", "published": "2026-01-02", "duration_seconds": 754, "views": 250000, "subscribers": 1200, "outlier_score": 208.33, "saved": false, "items": [], "code": null, "error": null, "retryable": false}], "summary": {"checked": 1, "alive": 1, "dead": 0, "unknown": 0, "saved": 0, "youtube_lookups": 1, "max_youtube_lookups": 50}}
```

These answers came from test fixtures. `--text` prints one line per link and a count:

```text
uoink check --file links.txt --text
alive | video | not saved | Tide tables explained | Harbor Fixture | 250,000 views, 1,200 subscribers, outlier 208.33
gone | video | not saved | not_found | https://www.youtube.com/watch?v=zzzzzzzzzzz
1 alive, 1 gone, 0 unknown. 2 YouTube lookups.
```

How each kind of link is looked up:

- Without an API key, a YouTube video or Short costs one request: its watch page. If YouTube leaves data out of the page, yt-dlp may ask twice more, so never more than three. yt-dlp does not retry a failed request. No streams, comments, thumbnails or captions are fetched. A playlist or channel costs one request for its first page.
- yt-dlp lookups use the same queue as saves. A bot-check or rate-limit pause in the command or the running helper stops those lookups and returns `bot_check` or `rate_limited` with `retry_after_seconds`.
- To use your own YouTube Data API v3 quota, set `UOINK_YOUTUBE_API_KEY` in the environment of the CLI or helper that performs the lookup. Uoink sends video and channel IDs to Google in batches of up to 50. Video and Short checks work during a scrape pause. Playlists and channel pages still use yt-dlp. An API error stops further API requests in that command. Uoink reports it without fetching a watch page.
- API rows carry `metadata_source: youtube_data_api`. An omitted video gets `alive: null` and `unconfirmed`. Hidden or missing counts are null. If the channel call fails, the row keeps the video facts. `invalid_api_key` means Google rejected the key or its restrictions. `api_quota` means the quota or rate limit was reached. `network` covers connection and server failures. Those last two can be retried later. `api_error` covers other refusals and `invalid_response` covers malformed or oversized replies.
- `--max N` caps the YouTube lookups in one run, from 0 to 500 (default 50). Links past the cap come back `not_checked` with `retryable: true`. Run `check` again for them later. With `--max 0` they come back `retryable: false`, since running the same command again would not look them up either.
- An X post costs one request to X's public post endpoint, and one to X's embed service when that refuses. A Hacker News item costs one request to Algolia. A Reddit thread costs one request for its JSON. Uoink waits a second between X posts and between Reddit threads, and stops asking a site once it says slow down (HTTP 429). A post counts as gone (`alive: false`, `code: not_found`) when X's lookup says it was removed or X's embed has no public post at the link, which covers a deleted post and a protected or suspended account. A refusal X does not explain comes back `alive: null`. Reddit's 403 comes back `reddit_blocked`, a finished answer, and does not stop the other threads.
- A web page gets one HEAD request, and only when its site is on your list of sites Uoink may read and the address passes the same network checks a page save uses. A blocked page or Hacker News source or provider returns `host_blocked`. Unreadable site settings return `host_not_allowed` before either request. Unlisted pages come back `not_checked` with `retryable: false`. So do TikTok and Instagram links, X links that are not a post, and any YouTube link that is not a video, playlist or channel. No plain page request ever goes to a YouTube or X address. Redirects are not followed: a page that answers with one comes back `page_redirect`. A page that refuses (HTTP 401 or 403) comes back `blocked` with `alive: null`, since the site answered but not with the page.

| Field | Meaning |
|---|---|
| `url` | The link as you gave it. |
| `key` | The same lookup key `has` uses. Null when Uoink cannot read the link. |
| `kind` | `video`, `short`, `post`, `thread`, `page`, `playlist`, `channel` or `unknown`. |
| `alive` | True when the source answered with the item. False when it is gone (`not_found`) or a video will not be shown to Uoink (`blocked`: private, members only, paid, sign-in only, age or region limits). A stand-in record such as `[Deleted video]` is never alive. Null when Uoink could not tell. |
| `title` | Title when known. For an X post, the start of its text. |
| `author` | Who posted it: the channel, the X handle, the Hacker News or Reddit user. |
| `channel` | The YouTube channel, or the subreddit for a Reddit thread. |
| `published` | Publish date as YYYY-MM-DD when known. |
| `duration_seconds` | Length of a video when known. |
| `replay_peaks` | Up to five nonoverlapping ranges from the heatmap yt-dlp already returned. Each has `start_seconds`, `end_seconds` and relative `intensity` from 0 to 1. Stronger ranges come first. Captures also store these in the sidecar and index metadata. An absent field means the ranges are unknown. |
| `views` | View count when the source gives one. |
| `subscribers` | The channel's subscriber count when the source gives one. For Reddit, the subreddit's member count. |
| `outlier_score` | `views / max(subscribers, 1000)`, rounded to 2 places. Null when either count is unknown. A high score means far more views than the channel has subscribers. |
| `saved` | Whether the library has this link, from the same lookup `has` uses. Null when the library cannot be read; `library_error` then says why. |
| `items` | The saved items that match, as `has` lists them. |
| `code` | Why the check did not get a plain answer, or null. Uses the save error codes, plus `not_checked` (Uoink did not look it up) and `unconfirmed` (X could not confirm the post or Google omitted the video). |
| `error` | A short message to go with `code`, or null. |
| `retryable` | True when the same check may work later: `bot_check`, `rate_limited`, `network` (a timeout, a dropped or refused connection, a DNS or SSL failure), a server error (HTTP 5xx), `api_quota`, or `not_checked` past `--max`. False for everything else, which is a finished answer even when `alive` is null. When a YouTube lookup fails, its ERROR line decides: a 404 that only a warning mentions came from a side request. |
| `retry_after_seconds` | Present when Uoink knows how long to wait. |

`summary` counts `checked`, `alive`, `dead`, `unknown` and `saved` links, plus `youtube_lookups` made and `max_youtube_lookups` allowed. Each distinct video sent to Google counts as one lookup. When the API is configured for a lookup, `youtube_api_requests` counts HTTP attempts for videos and channels, including failed requests.

A gone link is a normal answer. `check` decides its exit in this order:

1. 4 when any link has `retryable: true`. Wait, then check those links again. A finished unknown never exits 4, so a script that loops on 4 always comes to a stop.
2. 3 with `--fail-on-dead` when any link is gone.
3. 0 otherwise.

A usage mistake exits 2. If yt-dlp cannot be started, or stops because a program is missing, the command fails: exit 1, with `ok: false` and the rows it did check. The code is `media_requires_ytdlp` or `media_requires_ffmpeg` when Uoink can tell which program is missing, else `failed`.

`uoink research QUESTION --sort outlier` lists research candidates by the same score, highest first, and with `--yes` captures the top ones in that order. Research candidates carry `outlier_score` when their search results include both counts. With the optional key and consent for YouTube discovery, Uoink requests counts for distinct YouTube search hits, up to twice `max_sources` per discovery call and within the per-query limit. It records `signals.metadata_source`, `signals.view_count` and `signals.subscribers`. Google rounds public subscriber counts down to three significant figures. Missing counts leave the score null. Enrichment errors appear in `errors`. If the video request fails, research keeps previously observed counts. A successful response with a hidden subscriber count clears the old score.

### Find videos that reached beyond their channel

```sh
uoink check --file links.txt --under-subscribers 250000 --min-views-per-subscriber 3
uoink research "Claude Code" --sources library --sort outlier --under-subscribers 250000 --min-views-per-subscriber 3
```

Use either filter or both. A channel with exactly 250,000 subscribers misses
this cutoff. A video with 1,200 views and 400 subscribers qualifies because it
has exactly three views per subscriber. Its outlier score is 1.2 because the
ranking formula uses a floor of 1,000 subscribers.

The filter uses the reported count. The YouTube Data API rounds
[`statistics.subscriberCount`](https://developers.google.com/youtube/data/reference/rest/v3/channels)
down to three significant figures. A channel with 12,349 subscribers can
show up as 12,300. Treat a views-per-subscriber ratio close to your cutoff
as an estimate.

`check` keeps every input and adds `filter_status` and `filter_reason` to
each result, plus a deduplicated `matching_urls` list. The statuses are
`match`, `no_match` and `unknown`. The filters only match YouTube videos.
An unavailable count stays unknown when the filter needs it. A ratio also
needs a positive subscriber count.

`research` returns `discovery.filter_counts` before channel and result
limits. `discovery.matching_urls` contains the shortlisted links, so its
length can be smaller than the number of matches. See the
[research guide](research.md#find-small-channels) for a repeatable search.

### Continue the same research run

With `--sources library`, Uoink uses saved transcripts only. A transcript
that disappeared after discovery shows up as `saved_transcript_unavailable`.
The same rule applies to `--yes` and the command in `next_step`. Use
`capture_args` from a preview as the input to `research_capture` to keep
the same picks. `saved_only` protects the whole selection. In a mixed
batch, `saved_keys` protects the saved picks while new videos can queue.

## Save a video for research

Choose how much of a video Uoink keeps and downloads.

```sh
uoink capture https://youtu.be/abcdefghijk --light
uoink capture https://youtu.be/abcdefghijk --captions-only --original-language
uoink capture https://youtu.be/abcdefghijk --highlights
```

Pick one detail for a video save. Over `uoink call` or MCP, pass the same choice as `detail` to `uoink_video` or `uoink_url`.

| Flag | `detail` | What the save keeps | What it downloads |
|---|---|---|---|
| `--light` | `light` | Metadata, the full transcript and up to 20 top comments in `top-comments.json`. No screenshots, contact sheet or raw comments dump. | Needs the local media runtime. When captions are missing it can download audio for the local transcription your settings allow. |
| `--full` | `full` | Everything in a light save plus screenshots and the other full video files. | Needs the local media runtime and downloads a video file. |
| `--captions-only` | `captions` | YouTube metadata and caption text. No comments. | No audio or video. Local transcription never runs. |

A captions-only save of a video with no usable captions fails with "No captions for this video, and local transcription is off for this save." and saves nothing. A light save of a video already saved in full keeps its files. A later full save can add the missing files.

When a call passes neither `detail` nor `long_video_mode`, agents and the CLI use `agent_default_detail` from `settings.json`. Without a stored preference, Uoink uses `light`. An upgrade keeps your saved preference. Uoink 3.20 wrote the default `full` whenever you saved settings, even if you changed only an unrelated option. The `agent_saves` row of `uoink doctor` shows the default in effect. Saves you start from the dashboard still default to full.

Every `uoink_video` and `uoink_url` answer carries `detail` as `light`, `full` or `captions`, including `uoink_url` saves that are not videos, such as a Hacker News thread or an X post's text. There it repeats the request. Other save tools do not carry `detail`.

On `uoink_url` for a site other than YouTube, X, TikTok or Instagram, a light save of a link already saved keeps that save as it is and only adds missing words or comments. A full save of a link already saved never marks it light. When the site lists a caption track, a full re-save reads the captions with the same reader a light save uses. If the new captions have no spoken words, every re-save keeps the stored words and held lines. Stored comments always stay. A first full save works as before: it records the caption tracks the site lists without reading them. If local transcription stalls, the save fails with `retryable: true` (code `busy`) and nothing is written.

### Original language and highlights

These options work only on a single YouTube video or Short. A live or upcoming stream returns `live_stream`.

Use a `/shorts/` link to identify a YouTube Short. Its watch link points to the same save. A full save keeps the clip only if `keep_media` is on. Light and captions-only saves never download the video.

- `--original-language` (`original_language: true`) works with light, full and captions-only saves. YouTube has to name the video's original language. If it doesn't, the save fails before any download. Translated and dubbed tracks are refused. A light or full save without original captions can transcribe the original audio track locally when your settings allow it. A full save in this mode uses silent video to make the screenshots.
- `--highlights` (`highlights: true`) needs a full save and makes `highlights.jpg`. The sheet holds up to 12 timestamped frames from the opening, up to five replay peaks and chapter starts. The saved note gains a Highlights section. The CLI flag implies `--full` and refuses `--light` or `--captions-only`. Over MCP, `highlights: true` with no `detail` also means full. Finish reviewing held transcript lines before you add highlights.

The answer adds `original_language`, `highlights`, `caption_language`, `transcript_source`, `contact_sheet` (a file name in the save folder, or null) and `highlight_frames` (`seconds` and `reason` for each frame). If a saved copy already holds what you asked for, Uoink returns it with `already_saved: true` and `reused: true` and downloads nothing. `saved_detail` names that copy's detail. An impossible combination returns `invalid_capture_options`. A link already waiting in the queue with other options returns `capture_policy_conflict`.

## Find evidence a digest left out

```sh
uoink coverage --shelf Editing --covered-by digest-ids.txt --text
uoink coverage --shelf Editing --covered-by digest-ids.txt --include abcDEF01235 --retry 17
uoink coverage --shelf Editing --covered-by digest-ids.txt --include abcDEF01235 --retry 17 --confirm PREVIEW_ID
```

`coverage` compares saves with the writing that should use them. Pass a digest with `--covered-by`, which reads the same files as `audit --covered-by`, or a research run with `--run-id`. A published run counts the saves its claims cite, including counterevidence. An unpublished run counts its returned excerpts. With neither, `coverage` reports which saves have timed text. Repeat `--shelf` to combine shelves, or add `--videos-only`.

Each row in `items` has a `status`.

| Status | Meaning |
|---|---|
| `represented` | The digest or report uses this save. |
| `omitted` | It's missing from the digest, or the run selected it without evidence of reading it. |
| `unused` | The run returned an excerpt from it, but no published claim cites it. |
| `unchosen` | The run's shortlist left it out. |
| `no_timed_text` | It has no usable timed lines. |
| `ready` | It has timed text. Used when there is no digest or run. |
| `unchecked` | The scan reached its 1 GiB limit before this save. `partial` is then true. |

`queue` lists capture rows in the same scope as `queued`, `waiting` or `failed`, with a `reason` such as `bot_check` or `rate_limited`. `pacer` says whether YouTube requests are paused. `coverage` exits 3 when the selection is empty or when any save is `omitted`, `no_timed_text` or `unchecked`, or a queue row is waiting, queued or failed.

To act on the gaps, add `--include ITEM` for an `omitted` or `unused` save and `--retry ROW` for a failed queue row. Select up to 100 in total. Uoink first returns a preview with a `preview_id` and the reason it would skip anything. Run the same command with `--confirm PREVIEW_ID` to carry it out. If the selection changed in between, the answer is `stale_preview`. Run `coverage` again before you confirm another preview. A confirmed read returns saved passages in `evidence`. Each passage's `selection` is `question_terms` when it shares words with the research question, or `sample`. Reading passages never changes a report's claims. A confirmed retry puts the failed rows back on the normal paced queue, and that is the only step that can lead to network requests. Rows owned by a session or another research run stay with their owner.

## Check quotes in a script

```sh
uoink verify-script draft.md --shelf Editing --text
uoink verify-script --note note_05db097b9cb
uoink verify-script - < draft.md
```

`verify-script` reads a UTF-8 file, standard input (`-`) or a saved note by ID, up to 100,000 characters. It checks each line against timed transcripts on the selected shelves and returns up to three `matches` with the title, the time, the surrounding context and a playback link. It reads only saved files. Quoted text is a `quote`. Other lines are a `claim`.

Cite a time as `[02:10]`, `(02:10)`, `[ID 02:10]` or a range such as `[00:30-00:40]`, or paste a playback link with `t=`. A typed time has to fall inside the matched lines. A link may start up to two seconds earlier, as Uoink's own links do. Stage tags such as `[VO]` and `[B-roll]` are ignored.

| `status` | Meaning |
|---|---|
| `exact` | The same words appear once, after case and punctuation are evened out. |
| `approximate` | Similar words appear. Treat it as a lead. |
| `ambiguous` | The words appear in more than one place. |
| `missing` | No saved line matches. |
| `redacted` | The line looks like it holds a credential, so Uoink didn't search it. |

`flags` can include `uncited`, `unsupported`, `wrong_time`, `wrong_source`, `check_numbers_or_negation` and `incomplete_scan`. Every claim also gets `verify_claim`, since matching words can't show that a claim is true. Read the flags on exact matches too. An exact quote can still carry the wrong time. When `partial` is true, the scan stopped at its 1 GiB limit and later saves went unchecked. The command exits 3 when any line is not `exact` or carries a flag, which is normal for a first draft.

## Compare videos from the same channel

```sh
uoink channels snapshot --shelf Editing
uoink channels report --shelf Editing --text
uoink channels timeline --video abcdefghijk --text
uoink channels refresh --shelf Editing --limit 10
```

- `snapshot` records the views, title and thumbnail hash from each saved capture. Run it before the first report and again after new saves. Repeats skip unchanged evidence. It sends nothing.
- `report` reads that history and compares videos. It sends nothing.
- `timeline --video ID` lists one video's dated observations, newest first.
- `refresh` is the only action that contacts YouTube. It checks public metadata for 10 videos per run by default, or one with `--video ID`. It uses your YouTube Data API key when one is configured, and the paced yt-dlp lookup otherwise. A failed API request never switches to reading the page. Hidden saves never reach YouTube. `--thumbnails` also downloads one thumbnail per video from YouTube's image host, which receives the video ID again.

Follow `next_offset` with `--offset` until it is null. A quota limit or cooldown leaves `next_offset` at the first video still to check, so wait before you run the same page again. `snapshot` and `refresh` exit 3 when they skip a video, report an `issue` or are cancelled. Read `issues` and `skipped` even when `ok` is true.

The report compares a video with 3 to 20 others from the same channel and format. Each peer contributes one observation. When the upload time and capture time zone are known, ages must be within 10% in hours. Otherwise the report estimates ages in calendar days (`estimate`). Estimates under seven days carry `uncertain`. If the newest observation lacks enough peers, `comparison_is_historical` marks an earlier comparison. The title and views belong to that observation. `latest_title`, `latest_views` and `latest_observed_at` describe the newer one. `local_title` records your own rename.

An outlier has at least twice the median views of its peers. Uoink uses exact counts to decide, then rounds the displayed ratio down to two decimal places. A null `ratio` means there isn't enough evidence. A Short needs a Short tag or a `/shorts/` link. Other videos need a length over three minutes to confirm the format. A missing channel ID, an unconfirmed format or an estimated age of three days or less prevents an outlier label. For a ratio of 2 or more, `outlier_suppressed` and `suppression_reasons` explain why. A report that runs out of comparisons sets `comparison_limited`, keeps finished results and exits 3. Try a smaller shelf.

Each report covers the first 1,000 videos in ID order. `changes` can list `title`, `local_title` (you renamed the save), `thumbnail` (two checked YouTube images differ) and `thumbnail_file` (two saved files differ, which can come from re-encoding alone). `creator_changed_count` counts only `title` and `thumbnail`. `caveats` repeats these limits in plain words. Opening labels describe the first 30 seconds of timed words, and comment questions come from saved comments only. Neither explains why a video did well.

## Skip sponsor reads

```sh
uoink sponsors suggest abcdefghijk --text
uoink sponsors add abcdefghijk --start 4 --end 10 --label Sponsor
uoink sponsors count abcdefghijk --skip-sponsors
uoink sponsors dismiss abcdefghijk --start 30 --end 55
uoink sponsors restore abcdefghijk --start 30 --end 55
uoink search "orbital" --skip-sponsors
uoink cues abcdefghijk --skip-sponsors
```

A sponsor tag is a time range on a saved video or episode. Tags never edit the saved words. Chapters titled as a sponsor, ad or paid promotion count as ranges on their own. `suggest` returns lines that sound like a disclosure. A suggestion changes nothing until you add it, and it covers only the disclosure line, so set its real end first. `add` takes `--start` and `--end` in seconds and an optional `--label`. Adding the same range again is safe. `delete` takes the start and end of a range you added. `list` and `count` show `ranges` with `cue_count`, `word_count`, `excluded_cues` and `excluded_seconds`. Add `--skip-sponsors` to `count` to see what remains.

If a chapter called “Ads - why they work” is part of the discussion, choose **Keep chapter** in Reader or use `dismiss` with the start and end from `list`. Use `--label` with its exact title if two chapters share the same times. `restore` turns automatic skipping back on for that range. Manual tags still apply. A change to the chapter title or timing ends the exception. `list` shows the old choice in `dismissed_chapters` with `active: false`. Use `restore` to clear it.

If the chapter is missing (`chapter_not_found`) or several match (`ambiguous_chapter`), run `list` again and check the times and title. `range_not_found` means there is no matching manual tag to delete or chapter choice to restore.

`--skip-sponsors` on `search`, `cues`, `pack` and `export`, and `skip_sponsors: true` on the `search_library`, `search_uoinks` and `search_clips` MCP tools, leave out any transcript line that overlaps a range. Times are not shifted. Filtered search answers add `excluded_cues`, `excluded_seconds`, `candidates_checked`, `skipped_items` and `candidates_truncated`, and omit pins. Treat the results as partial when `skipped_items` or `candidates_truncated` is above zero, even with no hits. `cues` refuses `--skip-sponsors` together with `--include-held`. Other reads, such as `get` and `get_transcript`, still return the original words.

## Read the connected library

The connected library shares saved text with another computer and a read-only phone over your own Tailscale network. Turn it on in Settings first. Each device needs Tailscale signed in to the same network. The computer that shares its library publishes its private `https://NAME.NETWORK.ts.net:8443` address with Tailscale Serve. Uoink never changes your Tailscale settings. Don't use Funnel, which makes the address public.

```sh
uoink search "tide tables" --connected --shelf Research --text
uoink get abcdefghijk --connected --text
uoink has https://youtu.be/abcdefghijk --connected
```

`--connected` on `search`, `get`, `has` and `check` reads the connected copy stored on this computer, so it works while the other computer is offline. A connected search needs every word to match, accepts up to 20 words and pages with `--offset`. `--shelf` and `--offset` work on `search` only with `--connected`. `has` and `check` mark connected matches with `connected: true`, and `local` says whether this computer has the same item. `get --connected` takes an item ID. Without setup, these commands return `disabled` and exit 1. `--skip-sponsors` stays local, so it can't be combined with `--connected`.

## Single-save results

`uoink_video`, `uoink_url`, `uoink_x`, `uoink_page` and `uoink_reddit_thread` accept an optional string `shelf`. The name follows the same rules as a manual shelf move. If every shelf hint slot belongs to a waiting save, a new named save returns `busy` and can be retried later. Naming another shelf adds it to the same saved item and makes it primary. An invalid `capture --shelf` is a CLI usage error (exit 2). The same name passed to `call` or MCP returns `invalid_shelf`. `uoink_note` and `uoink_image` also return the common result fields. Playlists, podcast feeds, list imports and research keep their job or batch replies.

For example, save a link on Research and then on Clocks. Both shelves contain the same item. The response has `"shelf": "Clocks"` and `"shelves": ["Clocks", "Research"]`. Adding a new shelf to a complete save reuses its files. Capture again on a shelf the item already holds, or omit the shelf, to refresh its content. A full request can upgrade a light video.

Library filters, `has`, audit and exports include every capture shelf. Shelf counts can overlap. The whole-library total counts each item and its files once. Queued requests for the same link keep each shelf through a restart. If the index saved a choice but a file update failed, `files_not_updated` lists the affected item IDs.

Use `uoink shelves move` to put an item on just one capture shelf. Undo restores its previous memberships. The Librarian's approved taxonomy has its own shelf IDs, pins and move history. A capture shelf name grants no approval to change that taxonomy.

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
| `completeness` | `complete` when the item has its expected content, `partial` when some usable content landed, `empty` when a row exists but nothing usable landed, `unknown` for an older save the index can't judge, or `none` when nothing is saved for the link. A queued or failed answer describes the link's existing save, if there is one. |
| `missing` | List of gaps in the saved content. A complete item has `[]`. |
| `retryable` | True when a save fails with a bot check, rate limit, network error or busy capture. A partial save uses the video failure's value. |

`missing` can include `transcript` for a video or podcast with zero spoken words, `thread` for a cut-off X post or incomplete chain, `video` for a post whose video failed, and `body` for a page or thread with no text. A light video save with its transcript can be complete without screenshots or comments.

On a partial save, `ok` stays true and `item_id` identifies the text. Read `partial_reason` for the outcome and `video.error` for the cause. `uoink_url` and `capture` use the single-video codes for `video.code`, including `bot_check` and `rate_limited`. Those refusals always include `retry_after_seconds`: the rest of the shared YouTube pacer's cooldown when one is active for this profile, otherwise the wait Uoink's own queue would use (1800 after a bot check, 300 after a 429, 3600 when YouTube says this session is rate-limited for up to an hour). On partial saves the wait appears in both the top-level and video results.

When YouTube asks for a bot check on a video, Uoink can queue the link (`ok: true`, `queued: true`, `reason: youtube_bot_check`, with `retry_after` and `retry_after_seconds` for the queued try) or refuse the save (`code: bot_check`, `retry_after_seconds`). Both exit 4. A private, removed, age-restricted or region-blocked video is never a bot check: it fails with `blocked` or `not_found` and exits 1. Wait, then run the save again, or let Uoink retry a queued link. To see when the running helper's pause ends, use `uoink status`.

A post with saved text and a queued video has a top-level item ID, exit 0 and `video.queued` set to true. Earlier tool-specific fields such as `video_id`, `slug`, `metadata` and `pending_id` remain available.

## X post saves

An X post saved with `uoink_x`, `uoink_url` or `uoink capture` says how complete it is. With a saved video these fields are under `x_text`.

| Field | Meaning |
|---|---|
| `posts_saved` | Number of posts in the saved item. |
| `text_cut_off` | Null unless X cut a post's text short (`long_post`) or the post only links to an X Article (`article`). Then `reason` and `open_url`, the post or Article to open on X. |
| `cut_off_reason` | Null when there is no known omission. `long_post` or `article` as in `text_cut_off`. `time_limit`: X took longer than 60 seconds, so some earlier posts were not saved. Save the link again later. `later_posts`: some of the author's later posts were left out, because they answered one post more than once or the thread has more than 100 later posts. |
| `later_posts_checked` | True when Uoink also read the author's later posts in the thread. |
| `notice` | A plain sentence on what is missing and how to get it. Null when nothing is missing. |

Since 2026-12-18 X answers HTTP 403 to every app that asks its public post lookup. Uoink still asks it first. After a refusal it reads X's own embed of the post from `publish.x.com`, and follows each `t.co` link in the text one hop to learn whether the post has a video or photo, which post it quotes and which Article it links to. The embed holds one post: its words, author, time and quoted post. It carries no counts or media files and never names an earlier post, so `posts_saved` is 1 and `notice` says that the rest of a thread was not saved. Saving a link again keeps each post as one whole record. The embed's copy never replaces a saved post that came from X's lookup, the extension or FxTwitter, because it holds less. If X shows different words now, `notice` says so and how to take them. Between two copies from the embed, the newer one stands, unless X cut it short, or the words are the same and a link or the quote did not load.

X's public copy cuts long posts short. When X's lookup answers, it lists only the posts before the saved one. In Settings, Capture, `fxtwitter_enrichment_enabled` lets Uoink fetch cut-off text and Articles by post ID. A separate switch, `fxtwitter_thread_lookup`, sends every saved X post ID to FxTwitter to fetch the author's whole thread. It requires the first switch. Both default off, and upgrading leaves whole-thread lookup off. To save from X directly, open the post on X and click Uoink this post in the extension. Saving the link to a thread's last post brings the earlier ones only when X's lookup answers. An X Article link answers `x_login_wall` from `uoink_x`, `uoink_url` and `uoink_page`. Open it on X and click Uoink this article.

A post with two or more videos saves each one as its own item. The answer is the first one that saved, and `x_videos` covers them all:

| Field | Meaning |
|---|---|
| `in_post` | Number of videos X lists with the post. |
| `saved` | Each saved video's `video_id`, `title`, `url` and `folder`. The first keeps the post's link. The others end in `/video/2` to `/video/4`, X's own numbering, which counts the post's photos too. |
| `queued` | Videos waiting in the retry queue, with `url` and `pending_id`. One queue row holds the post's link and saves every video still missing. |
| `failed` | Videos that did not save, with `url`, `error` and `code`. |
| `note` | Present when X lists a video that has no number in this post, such as a GIF or the video of a quoted post. Save the quoted post to keep that one. |

With a video in `failed` or `queued` the answer is `partial`, and `partial_reason` names the videos by X's number. Exit 4 means a video waits or can be retried, exit 5 that one failed for good. `has --complete` and the lookup tools then report every saved item of the link as `partial` with `missing: ["video"]`, also after an interrupted save, until all the videos are in the library. Removing one of them counts as missing it. Save the link again, or run `uoink queue add` on it, which fetches only what is missing.

Any link to the post saves the whole post, including its `/video/2` link. A session keeps the first video of a post and says so in `notice`.

Saving a link again updates the same item. If X cut the text short, Uoink keeps a fuller saved copy that starts with those words. When X's lookup answers, a short edit such as “Ok” replaces the old text. If X returns 404 for a parent, earlier saved posts stay. An explicit tombstone from X ends the chain. Later saved posts stay when Uoink could not check for them this time.

A timeout returns `network`. Temporary server errors and a second save of the same post return `busy`. A rate limit returns `rate_limited` with `retry_after_seconds` when X supplies a wait. All three codes allow a retry. `not_found` means X has no public post at the link: it was deleted, or its account is protected or suspended. A tombstone or a refusal X does not explain returns `fetch_failed`.

```json
{"ok": true, "item_id": "x_0123456789a", "posts_saved": 1, "text_cut_off": {"reason": "long_post", "open_url": "https://x.com/harborfixture/status/123"}, "cut_off_reason": "long_post", "later_posts_checked": false, "notice": "X sent a shortened copy of a post, so only the start of its text was saved. ..."}
```

## Pass arguments to uoink call

Choose one argument form per call. In `key=value` form the first equals sign separates the key. Each value is parsed as JSON if valid. Numbers, booleans, null, arrays, objects and quoted JSON strings retain their JSON types. Other values stay strings. Quote a whole pair containing spaces so the shell passes one argument.

**Bash** preserves the double quotes inside single-quoted inline JSON. This call saved a note.

```bash
uoink call uoink_note --args '{"text":"Keep the tide tables","title":"Harbor notes"}'
```

```json
{"ok": true, "video_id": "note_05db097b9cb", "slug": "harbor-notes-05db097b", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "url": null, "item_id": "note_05db097b9cb", "shelf": null, "requested_url": null, "code": null, "queued": false, "partial": false, "retryable": false, "error": null, "completeness": "complete", "missing": []}
```

**Windows PowerShell 5.1** can strip inner double quotes when invoking native commands. Use pairs for simple values and a file for nested JSON.

```powershell
uoink call uoink_note "text=Read the tide tables" "title=Harbor notes"
```

```json
{"ok": true, "video_id": "note_1a84d4cccac", "slug": "harbor-notes-1a84d4cc", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "url": null, "item_id": "note_1a84d4cccac", "shelf": null, "requested_url": null, "code": null, "queued": false, "partial": false, "retryable": false, "error": null, "completeness": "complete", "missing": []}
```

**cmd.exe** also accepts an arguments file. This invocation ran from the folder containing `uoink.cmd`. This example used a UTF-8 file named `arguments.json` containing `{"text":"Read the tide tables","title":"Harbor notes"}`.

```bat
.\uoink.cmd call uoink_note --args-file arguments.json
```

```json
{"ok": true, "video_id": "note_5d679223914", "slug": "harbor-notes-5d679223", "title": "Harbor notes", "author": "You", "source_type": "note", "platform": "note", "url": null, "item_id": "note_5d679223914", "shelf": null, "requested_url": null, "code": null, "queued": false, "partial": false, "retryable": false, "error": null, "completeness": "complete", "missing": []}
```

Use `--args-file -` to read one JSON object from standard input. This keeps
Windows PowerShell from removing quotes inside an array when it starts
`uoink.cmd`. In PowerShell you can also pipe a whole file to the same flag.

```powershell
Get-Content -Raw -Encoding utf8 arguments.json | .\uoink.cmd call uoink_note --args-file -
```

Inline JSON and files must contain an object. Files may include a UTF-8 BOM. Duplicate keys at any nesting level, repeated argument names, NaN, Infinity, -Infinity and numbers that overflow to infinity are usage errors. Malformed JSON supplied to `--args` is also a usage error.

This X call failed before extraction because Windows reserves the name CON.

```sh
uoink call uoink_x url=https://x.com/harborfixture/status/123 shelf=CON
```

```json
{"ok": false, "error": "shelf must be a folder name of 1 to 64 characters", "code": "invalid_shelf", "url": "https://x.com/harborfixture/status/123", "item_id": null, "title": null, "source_type": null, "shelf": null, "requested_url": "https://x.com/harborfixture/status/123", "queued": false, "partial": false, "retryable": false, "completeness": "none", "missing": []}
```

## Codes by save tool

When the extractor reports an HTTP status, 429 maps to `rate_limited`, 408 to `network`, 502–504 to `busy`, and 404 or 410 to `not_found`. Reddit's own refusal (403 or 429) stays `reddit_blocked`. Connection failures and download timeouts can return `network` when the extractor supplies the exception. An unclassified failure returns `failed`.

| Tool | Possible codes |
|---|---|
| `uoink_video` | `blocked`, `bot_check`, `busy`, `capture_policy_conflict`, `failed`, `invalid_arguments`, `invalid_capture_options`, `invalid_shelf`, `invalid_url`, `live_stream`, `media_requires_ffmpeg`, `media_requires_ytdlp`, `network`, `not_found`, `rate_limited`, `save_failed`, `unsupported_url` |
| `uoink_url` | `bad_url`, `blocked`, `bot_check`, `busy`, `capture_policy_conflict`, `disabled`, `failed`, `fetch_failed`, `invalid_arguments`, `invalid_capture_options`, `invalid_shelf`, `invalid_url`, `live_stream`, `media_requires_ffmpeg`, `media_requires_ytdlp`, `network`, `not_found`, `parse_failed`, `rate_limited`, `save_failed`, `unsupported_item`, `video_failed`, `x_login_wall` |
| `uoink_x` | `bad_url`, `busy`, `disabled`, `empty`, `failed`, `fetch_failed`, `invalid_arguments`, `invalid_shelf`, `invalid_url`, `network`, `not_found`, `parse_failed`, `rate_limited`, `save_failed`, `x_login_wall` |
| `uoink_page` | `article_body_not_found`, `blocked`, `busy`, `failed`, `feed_unreachable`, `fetch_failed`, `host_blocked`, `host_not_allowed`, `invalid_arguments`, `invalid_shelf`, `invalid_url`, `network`, `not_found`, `page_fetch_failed`, `page_fetch_too_large`, `page_redirect`, `parse_failed`, `port_not_allowed`, `rate_limited`, `save_failed`, `unsupported_item`, `unsupported_source`, `upstream_http_error`, `validation_error`, `x_login_wall` |
| `uoink_reddit_thread` | `bad_url`, `blocked`, `busy`, `failed`, `fetch_failed`, `invalid_arguments`, `invalid_shelf`, `invalid_url`, `network`, `not_found`, `parse_failed`, `rate_limited`, `reddit_blocked`, `save_failed` |
| `uoink_note` | `empty`, `failed`, `invalid_arguments`, `rate_limited`, `save_failed` |
| `uoink_image` | `empty`, `failed`, `invalid_arguments`, `rate_limited`, `save_failed`, `too_large`, `unsupported` |

## Save error codes

| Code | Meaning and next action |
|---|---|
| `article_body_not_found` | No readable article body was found. Check the page and try the extension. |
| `bad_url` | The extractor expected a different link format. Use the post, thread or item URL. |
| `blocked` | The source requires access it did not grant. Check the page in your own browser. |
| `bot_check` | YouTube asked for a bot check. Wait `retry_after_seconds`, then retry. |
| `busy` | Another capture or a storage lock prevented this save, or agents already have 4 page saves running. Try again later. |
| `capture_policy_conflict` | The same video is already waiting with other captions-only, original-language or highlights options. Let it finish or cancel it, then save again. |
| `disabled` | The owner switched off this capture type. Check the capture setting. |
| `empty` | The note, image or post contains nothing to save. Supply content. |
| `failed` | Read the message for the specific failure before submitting the call again. |
| `feed_unreachable` | DNS did not provide a usable address. Check the hostname and local connection. |
| `fetch_failed` | The source-specific extractor could not fetch the item. Read the source’s message. |
| `host_blocked` | The site is on the blocked sites list in settings. Nothing was fetched. Remove it from that list to save it. |
| `host_not_allowed` | Check the message. If saved site rules are unreadable, repair the settings file before retrying. Otherwise this capture requires a listed site. Agents keep to the list by default; the message names `agent_page_capture`, which the owner can set to `public` to let agents save any public page. In Settings > Capture > Sites Uoink works on, choose Any public site under Pages agents save. Choosing Listed sites only under Pages you save also limits agents. Or add the hostname in the dashboard under Settings > Capture > Sites Uoink works on. |
| `invalid_arguments` | Correct the tool arguments, including base64 image data. |
| `invalid_capture_options` | These video options can't be combined, or they need a single YouTube video. Highlights need a full save. |
| `invalid_shelf` | Use a folder-safe name of 1–64 characters. Reserved device names such as CON are invalid. |
| `invalid_url` | A link is missing or malformed. Supply the full URL. |
| `live_stream` | Captions-only, original-language and highlights saves need a finished YouTube video. Save it after the stream ends. |
| `media_requires_ffmpeg` | ffmpeg or ffprobe is missing or does not run. The error names the program and how to install it. |
| `media_requires_ytdlp` | yt-dlp is missing. Install it from the link in the error, then retry. |
| `network` | The connection failed or timed out (a page save stops after 45 seconds in all). Retry when the source is reachable. |
| `not_found` | The source returned 404 or 410, or X has no public post at the link. Check whether the link still opens. |
| `page_fetch_failed` | Check the page address and the fetch diagnostic. |
| `page_fetch_too_large` | The page exceeded the fetch limit. Choose a smaller source. |
| `page_redirect` | The redirect could not be followed. Check the reported destination or copy the link from your browser. |
| `parse_failed` | The extractor could not read the response. Check that the page still contains the item. |
| `port_not_allowed` | A site that is not on the list can be saved only on the usual web port (80 for http, 443 for https). Add the site to the list to use another port. |
| `rate_limited` | The source or tool reached its request limit. Space out calls and retry later. |
| `reddit_blocked` | Reddit refused the automatic read. If the thread is visible in your browser, use the extension. |
| `save_failed` | Uoink could not store the item. Check available space and the library folder. |
| `too_large` | The image exceeds the size limit. Submit a smaller image. |
| `unsupported` | Use a PNG, JPEG or WebP image. |
| `unsupported_item` | This Hacker News item has no supported story thread. Use a story or comment link. |
| `unsupported_source` | The requested source or destination is outside the supported public URL rules: an IP address, localhost, a home-network name, or a name that resolves to a private address or to this computer's own network. Nothing was fetched from it. Check the link. |
| `unsupported_url` | The tool cannot save this kind of link. Choose the matching capture tool. |
| `upstream_http_error` | The source returned an unsuccessful HTTP response. Check the reported status. |
| `validation_error` | The source address was rejected. Correct the URL before retrying. |
| `video_failed` | The post text is saved. Read `video.code` for the video failure. |
| `x_login_wall` | Open the X Article in a signed-in browser and use the extension. |
