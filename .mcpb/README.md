# Uoink — Claude Desktop MCP bundle

In Uoink setup, choose **Connect** beside Claude Desktop to add Uoink to its settings.
Use this bundle from **More options** if you want to install Uoink as a Claude extension instead.

It is **Claude Desktop only**. Claude Code CLI 2.1.261 does not recognize,
install, or unpack `.mcpb` files; `claude mcp add bundle.mcpb` fails
(Phase 4 protocol-limits note
§4.3). Configure Claude Code with project-scoped stdio JSON instead — see
[`docs/claude-code-mcp.md`](../docs/claude-code-mcp.md). A `.mcpb` package
does not prove Claude Code installation or any current CLI capability.

## Install (Claude Desktop)

1. Install Uoink first from **https://uoink.app/install** (Windows 10/11).
   That install places console `python.exe`, `uoink_mcp.py`, sibling modules,
   and runtime dependencies under `%LOCALAPPDATA%\Uoink` (or the directory you
   chose). You do **not** need the resident HTTP helper running for library
   reads.
2. Double-click `uoink-<version>.mcpb` (or drag it into **Claude Desktop →
   Settings → Extensions**).
3. When prompted for the **Uoink install directory**, accept the default
   (`%LOCALAPPDATA%\Uoink`) unless you installed Uoink somewhere else.
4. Restart Claude Desktop. The 42 core tools, five library resource
   templates, and eleven prompts below appear from the launched child.

## What this bundle is (and isn't)

Claude Desktop unpacks the ZIP, asks for the install folder and registers an
extension. When the extension starts, it runs the installed Uoink server.

```
<install>\python\python.exe  <install>\uoink_mcp.py
```

That command is the **installed console** `python.exe` (never `pythonw.exe`)
with `uoink_mcp.py` as its own argument-array element, so spaces in the
install path stay one token
(Phase 4 protocol-limits note
§4.3; Phase 4 contract).

The bundle itself only carries `manifest.json`, `README.md`, `icon.png`, and
reference copies of the two entry modules so `entry_point` resolves
structurally. It does **not** bundle a second Python runtime or heavy
dependencies (yt-dlp, the MCP SDK, keyring, Whisper). Runtime always uses the
installed copies.

### Thin-launcher prerequisites

| Requirement | Why |
|---|---|
| Installed Uoink tree | Thin launcher; no bundled interpreter. Default `${HOME}/AppData/Local/Uoink` is `%LOCALAPPDATA%\Uoink` on a standard Windows install (Phase 4 protocol-limits note §4.3). |
| Console `python.exe` | JSON-RPC stdio needs standard streams. `pythonw.exe` cannot carry the protocol (Phase 4 contract). |
| UTF-8 stdout | The child must emit UTF-8 JSON-RPC on stdout; diagnostics go to stderr. Windows console Python otherwise uses the legacy code page. Claude Code's project config sets `PYTHONIOENCODING=utf-8` and `PYTHONUTF8=1` ([docs/claude-code-mcp.md](../docs/claude-code-mcp.md)). |
| No resident HTTP helper for reads | Installing Uoink is enough to run stdio. `uoink_mcp.py` reads local storage directly and does not proxy through the helper. Do not put a helper URL in this configuration. |

If you'd rather configure the server by hand, or use Cursor / Cline / Continue,
see https://uoink.app/developers. For **Claude Code CLI**, do not use this
`.mcpb`; follow [`docs/claude-code-mcp.md`](../docs/claude-code-mcp.md).

## What stdio advertises

The bundle starts `uoink_mcp.py` with `UOINK_MCP_TOOLSET=core`. Claude gets
42 tools, five library resource templates and eleven prompts. The [manifest](manifest.json)
lists the 42 tools in the order returned by the server.

Search, recent and mention results report each save's `completeness` and
`missing` content. A whole-item read over 48 KiB returns `full_required`
unless the call passes `full: true`, and stdio still trims replies at 60 KiB.
See [Large whole-item reads](../docs/v2-mcp.md#large-whole-item-reads).

Resources and prompts are advertised on **stdio** (templates under
`uoink://library/v1/`). Claude Desktop can attach listed resources through
its `@` picker. Claude Code CLI 2.1.261 has no native resource reader; that
client uses `read_library_resource(uri)` instead
([docs/claude-code-mcp.md](../docs/claude-code-mcp.md)).

### 42 core tools

**Legacy (25)**

| Tool | Role |
|---|---|
| `uoink_video` | Save a single YouTube video. A new install saves light by default. `detail=captions` downloads no audio or video. |
| `uoink_playlist` | Start asynchronous extraction for a YouTube playlist. |
| `get_job_status` | Return the status object for an async Uoink job. Playlist text over 48 KiB needs `full: true`. |
| `cancel_job` | Cancel an async Uoink job and leave partial outputs on disk. |
| `list_recent_uoinks` | List recent saved Uoink corpora. |
| `search_uoinks` | Keyword search across saved Uoink markdown corpora. `skip_sponsors` leaves out tagged sponsor reads. |
| `search_clips` | Full-text search over transcript windows, each hit with a deep link. |
| `get_evidence_card` | Evidence card: metadata, source URL, summary hint, quotable clips. |
| `get_uoink_corpus` | Markdown corpus for a saved uoink by slug (legacy; not a library overflow fallback). Over 48 KiB needs `full: true`. |
| `analyze_comments` | Comment Intelligence on an existing uoink (uses your Anthropic key). |
| `classify_hook` | Classify the hook type for an existing uoink. |
| `get_taxonomy` | Return captured Hook Type taxonomy rows, optionally filtered. |
| `get_citation_map` | Transcript + screenshot citation map for a saved uoink. Over 48 KiB needs `full: true`. |
| `get_uoink_health` | Per-section extraction health score for a saved uoink. |
| `find_mentions` | Mentions of an entity across saved uoinks, with timestamped links. |
| `get_transcript_reliability` | Stored transcript reliability spans for a saved uoink. |
| `add_podcast_feed` | Register a podcast RSS or Atom feed, optional Auto-ingest. |
| `list_podcast_feeds` | List registered podcast feeds. |
| `remove_podcast_feed` | Remove a podcast feed and its tracked episode rows. |
| `poll_podcast_feed` | Fetch one podcast feed now and retain newly discovered episodes. |
| `list_podcast_episodes` | List tracked podcast episodes with optional filters. |
| `download_podcast_episode` | Download one episode's MP3 locally with yt-dlp and ffmpeg. |
| `get_whisperx_status` | Report local WhisperX availability and supported models. |
| `transcribe_podcast_episode` | Queue one local podcast transcription; return a durable job id. |
| `episode_to_corpus` | Publish a completed podcast transcript into the local corpus. |

**Phase 4 bounded library reads (3)** — contract `phase4-v1-2026-09-08`

| Tool | Role |
|---|---|
| `search_library` | Bounded clip-first search (default 5, at most 20 hits) with revision-bound follow-up URIs. |
| `get_library_item` | Resolve one saved item (`video_id` or `slug`) and return its Librarian card plus canonical resource URIs. |
| `read_library_resource` | Read one `uoink://library/v1/` URI with the same contents and refusals as `resources/read`. |

**Client-run briefs and cited export (3)**

| Tool | Role |
|---|---|
| `get_library_brief_input` | Prepare bounded input for a client-run brief without changing the library. |
| `publish_library_brief` | Persist an immutable local brief; deduplicate retries by submission key. |
| `export_cited_range` | Read stored transcript cues with citations, speakers and revision pins. |

**Phase 5 (1)** — contract `phase5-v1`

| Tool | Role |
|---|---|
| `get_library_activity` | Report deterministic library activity, shelf churn, and source observations. |

**Research playbooks and discovery (3)**

| Tool | Role |
|---|---|
| `get_playbook_input` | Prepare a cited local packet for one of six research playbooks. |
| `discover_candidates` | Plan or run opt-in ScrapeCreators discovery with explicit credit confirmation. |
| `queue_discovered` | Send up to ten selected discovery results through the normal capture queue. |

**Transcript**

| Tool | Role |
|---|---|
| `get_transcript` | Read the transcript for a video. |

**Saves and playlists (6)**

| Tool | Role |
|---|---|
| `uoink_x` | Save an X post and its author's earlier posts in the thread. |
| `uoink_page` | Save an allowed article or Hacker News discussion. |
| `uoink_note` | Save pasted text as a note. |
| `uoink_reddit_thread` | Save a Reddit post and its comments. |
| `uoink_has` | Check which links are already in the library. |
| `add_monitored_playlist` | Watch a playlist for new videos. |

### Five resource templates (`uoink://library/v1/`)

All return `text/markdown`. Canonical URIs come from discovery; do not invent
hashes.

| Template after `uoink://library/v1/` | Meaning |
|---|---|
| `items/{item_key}/cards/{source_revision}/{selection}/{card_hash}` | Default Librarian card, all three bindings checked. |
| `items/{item_key}/excerpts/{source_revision}/{excerpt_id}` | One original excerpt (at most 2,000 code points). |
| `items/{item_key}/corpus/{corpus_revision}/{offset}/{length}` | Bounded original-corpus chunk. |
| `shelves/{shelf_key}/{taxonomy_revision}/{projection_revision}/{shelf_revision}/{offset}` | Shelf definition and a page of current members. |
| `briefs/{date}/{brief_hash}` | One persisted client-produced brief. |

### Eleven prompts

| Prompt | Arguments |
|---|---|
| `deep-research` | Required `question` (1?500 characters). Guides the agent through capture, bounded evidence, a fresh-context judge and local publishing. |
| `consult-library` | Required `topic`. |
| `evidence-brief` | Required `topic`; optional `since` as UTC `YYYY-MM-DD`. |
| `whats-new` | Optional `days`, canonical decimal 1–30, default `7`. |
| `reshelve-review` | Required `preview_id` (Phase 2 ID grammar). Read-only; does not apply or approve. |
| `outlier-posts` | Required `author`; optional `platform`, `since`. |
| `transcript-intel` | Exactly one of `video_ids` (up to 8), `topic`, or `author`; optional `since`. |
| `comment-mining` | Exactly one of `video_ids` (up to 10) or `author`; optional `lens` (`voc` or `demand`). |
| `creator-teardown` | Required `author`; optional `platform`. Needs at least three saved captures. |
| `repurpose-pack` | Required `video_ids` (1–5); optional `kinds` (defaults to `tweet,thread`). |
| `thesis-check` | Required `thesis` (1–500 characters) and exactly one of `video_ids` (up to 10), `topic` or `author`; optional `since`. |

## Bundle format (`manifest_version` 0.4)

Format claims below are from
the internal Phase 4 protocol-limits note
section 4. They are not a Claude Code CLI acceptance claim.

- A `.mcpb` file is a plain **ZIP** archive with `manifest.json` at its
  archive root (Phase 4 protocol-limits note
  §4.1).
- Required root identity fields: `manifest_version` `"0.4"`, `name`,
  `display_name`, SemVer `version`, `description`, `long_description`,
  `author`, `license` (Phase 4 protocol-limits note
  §4.2).
- `server`: `type` `"python"`, `entry_point` `"uoink_mcp.py"`, and
  `mcp_config` `{command, args, env}` interpolating
  `${user_config.uoink_dir}`
  (Phase 4 protocol-limits note
  §4.2, §4.3).
- `user_config.uoink_dir` is a `directory` field (supported types: `string`,
  `boolean`, `directory`, `file`). Its default interpolates `${HOME}`
  (Phase 4 protocol-limits note
  §4.2).
- `compatibility` names `claude_desktop` `>=0.10.0`, `platforms` `["win32"]`,
  and `runtimes.python` `>=3.10,<4`
  (Phase 4 protocol-limits note
  §4.2). That Desktop range is not Claude Code CLI acceptance.

## Privacy

Corpora, screenshots, podcast audio, transcripts, the library index and logs
stay on your computer. Capture fetches the source you request; enabled podcast
watches poll feeds and Auto-ingest can download episodes. Long X posts that X
cuts short use FxTwitter only if you turn that switch on (off by default).
Transcription can download models with
consent; **Check now** contacts GitHub.

Optional Anthropic features require your own key and send relevant source text.
Comment Intelligence, Hook Type classification and entity extraction are off by
default. Agent-requested analysis also requires your key. Content returned to
Claude is handled under Claude's policy.

Usage sharing is off by default. If you turn on "Share anonymous usage counts"
in the dashboard, Uoink sends daily tool, known-client, transport, capture and
search counts to usage.uoink.app, with a random install ID and app and system
versions. It also says once when you have saved something, and once when you
have saved again on another day. Reports never contain content, URLs, titles, paths, search text or
account details. Settings shows the next payload and the last ten sent payloads.

Read the [Uoink privacy policy](https://uoink.app/privacy).

## Rebuilding

See [`docs/mcpb-bundle.md`](../docs/mcpb-bundle.md) for the Windows/POSIX
build commands, release notes, and the Desktop-versus-CLI boundary. Output
lands in `dist/uoink-<version>.mcpb`.
