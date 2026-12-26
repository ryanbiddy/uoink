"""Agent CLI: one registry envelope per call, with no HTTP proxy.

The root uoink launchers send agent subcommands here and everything else to
server.py. The installed cli launcher runs this module with bundled Python;
pin sys.path for Python's embedded ._pth mode.
"""
from __future__ import annotations

import argparse
import hashlib
from contextlib import redirect_stdout
import json
import math
import os
import re
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import threading
import time

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import uoink_install_isolation as isolation  # noqa: E402


# Mirrors uoink_mcp_tools.STDIO_TOOLSETS without importing the registry at parse time.
HELP_DESCRIPTION = (
    "Search your Uoink library, capture links and connect AI agents.\n"
    "Add --text to read command results in your terminal.\n"
    "Run 'uoink <command> --help' for one command."
)

EXIT_HELP = "Exit codes (docs/cli.md): 0 OK, 1 failed, 2 usage, 3 missing, 4 pending, 5 partly saved."

TOOLSETS = ("full", "core", "search", "research")
BACKFILL_ACTIONS = ("status", "start", "pause", "resume")
BACKFILL_ROUTE = "/library/transcript-backfill"
CHECK_DEFAULT_MAX = 50
CHECK_MAX_LIMIT = 500


class UsageError(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        if "invalid choice: " in message and message.startswith("argument <command>"):
            bad = message.split("invalid choice: ", 1)[1].split(" (", 1)[0]
            message = f"unknown command {bad}. Run 'uoink --help' to see the commands."
        raise UsageError(message)


def _video_flags(parser):
    detail = parser.add_mutually_exclusive_group()
    detail.add_argument("--light", action="store_true", help="transcript and up to 20 top comments, without screenshots")
    detail.add_argument("--full", action="store_true", help="include screenshots and other full video details")
    detail.add_argument("--captions-only", action="store_true",
                        help="YouTube captions only, with no media download or local transcription fallback")
    parser.add_argument("--original-language", action="store_true",
                        help="require the original YouTube language and refuse translations")
    parser.add_argument("--highlights", action="store_true",
                        help="make a JPEG of the opening, replay peaks and chapter starts during a full save")


def _video_args(ns):
    result = {}
    if getattr(ns, "captions_only", False):
        result["detail"] = "captions"
    elif getattr(ns, "light", False):
        result["detail"] = "light"
    elif getattr(ns, "full", False):
        result["detail"] = "full"
    if getattr(ns, "original_language", False):
        result["original_language"] = True
    if getattr(ns, "highlights", False):
        if result.get("detail", "full") != "full":
            raise UsageError("--highlights requires a full video save")
        result.update(detail="full", highlights=True)
    return result


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--text", dest="text_output", action="store_true", default=argparse.SUPPRESS,
                        help="print results as readable text")
    root = Parser(prog="uoink", parents=[common], description=HELP_DESCRIPTION, epilog=EXIT_HELP,
                  formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = root.add_subparsers(dest="command", metavar="<command>")
    def command(name, **kw):
        if name in ("call", "capture", "has", "check", "audit", "pack", "export"):
            kw["epilog"] = EXIT_HELP
        return sub.add_parser(name, parents=[common], **kw)
    from uoink_core import study_cli
    study_cli.register(command)
    command("doctor", help="check the launcher, helper, output folder and capture tools without saving anything")
    listing = command("tools", help="list available tools")
    listing.add_argument("--toolset", choices=TOOLSETS, default="full", help="which tools to list (default full)")
    listing.add_argument("--json", action="store_true", help="include client input schemas")
    call = command("call", help="run a tool by name")
    call.add_argument("tool", help="tool name; run 'uoink tools --text' to list them")
    source = call.add_mutually_exclusive_group()
    source.add_argument("--args", help="tool arguments as one JSON object")
    source.add_argument("--args-file", type=Path, help="read JSON arguments from a file or - for stdin")
    call.add_argument("pairs", nargs="*", metavar="key=value", help="one argument, repeatable")
    search = command("search", help="search saved items and show matching timestamps")
    search.add_argument("query", help="words to look for in your library")
    search.add_argument("--limit", type=int, default=5, help="most results to show (default 5)")
    capture = command("capture", help="save a video, playlist, post or page")
    capture.add_argument("url", help="video, playlist, post or page link")
    capture.add_argument("--shelf", help="put the save on this shelf instead of picking one")
    _video_flags(capture)
    has = command("has", help="check which links are already saved")
    has.add_argument("urls", nargs="*", metavar="URL")
    has.add_argument("--file", type=Path, help="read one link per line")
    has.add_argument("--shelf", help="only match items on this shelf")
    has.add_argument("--complete", action="store_true", help="count a link as missing until it has a complete save")
    has.add_argument("--strict", action="store_true",
                     help="like --complete, and also count older saves Uoink can't judge as missing")
    check = command("check", help="look up links before saving: is each one there, what is it, "
                    "and is it already saved. Saves nothing.",
                    description="Look up each link without saving it. YouTube lookups wait their turn "
                                "and stop while YouTube asks Uoink to slow down.")
    check.add_argument("urls", nargs="*", metavar="URL")
    check.add_argument("--file", type=Path, help="read one link per line")
    check.add_argument("--max", dest="max_lookups", type=int, default=CHECK_DEFAULT_MAX,
                       help=f"most YouTube lookups this run, 0-{CHECK_MAX_LIMIT} (default {CHECK_DEFAULT_MAX}); "
                            "the rest come back not_checked")
    check.add_argument("--fail-on-dead", action="store_true", help="exit 3 when any link is gone")
    audit = command("audit", help="count words, incomplete saves, file bytes and duplicate links")
    audit.add_argument("--shelf", help="only audit this shelf")
    audit.add_argument("--videos-only", action="store_true", help="only count videos and Shorts")
    audit.add_argument("--covered-by", action="append", type=Path, metavar="FILE",
                       help="compare with saved IDs, YouTube links, an export index or JSONL. "
                            "Repeat to combine files. Exit 3 for missing items or an empty scope.")
    for name in ("pack", "export"):
        pack = command(name, help="export a shelf as portable text with source citations")
        pack.add_argument("--shelf", required=True, help="shelf to export")
        pack.add_argument("--skip-sponsors", action="store_true", help="omit timed lines in tagged sponsor reads")
        pack.add_argument("--output", type=Path, required=True, help="new destination directory")
        pack.add_argument("--batches", action="store_true",
                          help="split a large shelf across numbered folders with one combined index")
        pack.add_argument("--comments", action="store_true",
                          help="include saved YouTube comments separately in comments.jsonl")
        pack.add_argument("--audience-sample", action="store_true",
                          help="export up to 40 most liked and 20 newest saved comments per video, "
                               "excluding known uploader comments")
        pack.add_argument("--cues", action="store_true",
                          help="include timed transcript lines and source links in cues.jsonl")
        if name == "pack":
            pack.add_argument("--token-budget", type=int, default=20000,
                              help="estimated tokens per Markdown part (UTF-8 bytes / 4)")
        else:
            pack.add_argument("--flat", action="store_true", required=True, help="one Markdown file per item")
    recent = command("recent", help="list the newest items in your library")
    recent.add_argument("--limit", type=int, default=20, help="most items to show (default 20)")
    queue = command("queue", help="list saves waiting to retry, with the next try and the reason")
    queue.add_argument("--limit", type=int, default=50, help="most rows to show (default 50)")
    queue.add_argument("--all", action="store_true", help="include finished, failed and cancelled rows")
    queue.add_argument("--failed", action="store_true", help="show failed rows")
    queue.add_argument("--shelf", help="show rows on this shelf")
    actions = queue.add_subparsers(dest="queue_action")
    queue_status = actions.add_parser("status", parents=[common],
                                      help="show the queue, estimates and active jobs on this computer")
    queue_status.add_argument("--limit", type=int, default=argparse.SUPPRESS)
    queue_status.add_argument("--all", action="store_true", default=argparse.SUPPRESS)
    queue_status.add_argument("--failed", action="store_true", default=argparse.SUPPRESS)
    queue_status.add_argument("--shelf", default=argparse.SUPPRESS, help="filter queue rows, keeping all active jobs")
    add = actions.add_parser("add", parents=[common], help="save links for the helper to capture")
    add.add_argument("urls", nargs="*", metavar="URL")
    add.add_argument("--file", type=Path, help="read one link per line")
    add.add_argument("--shelf", help="put the saves on this shelf")
    _video_flags(add)
    add.add_argument("--priority", choices=("high", "normal", "low"), default="normal")
    for action, flag in (("cancel", "--all"), ("retry", "--failed")):
        change = actions.add_parser(action, parents=[common])
        change.add_argument("targets", nargs="*", metavar="ID_OR_URL")
        change.add_argument(flag, action="store_true", dest="every")
        if action == "cancel":
            change.add_argument("--job", metavar="JOB_ID", help="cancel an active job listed by queue status")
    for action in ("pause", "resume", "run"):
        actions.add_parser(action, parents=[common])
    clear = actions.add_parser("clear", parents=[common])
    clear.add_argument("--done", action="store_true", required=True)
    jobs = command("jobs", help="show work in progress")
    cancel = jobs.add_subparsers(dest="jobs_action").add_parser("cancel", parents=[common])
    cancel.add_argument("id")
    get = command("get", help="look up a saved item by ID, or read it in full with --text")
    get.add_argument("id", help="item id from search or recent")
    get.add_argument("--slug", action="store_true", help="interpret id as a slug")
    repair = command("repair-captions", help="check one saved YouTube video for repeated caption words")
    repair.add_argument("id", help="item id from search or recent")
    mode = repair.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="count repeated words without saving (default)")
    mode.add_argument("--apply", action="store_true", help="save the cleaned transcript and keep the original")
    cues = command("cues", help="timed transcript cues for one item, or list items by show "
                   "and publish date")
    for tool in (has, check, search, get):
        tool.add_argument("--connected", action="store_true",
                          help="include the connected library's local text copy, even when its peer is offline")
    for tool in (search, cues):
        tool.add_argument("--skip-sponsors", action="store_true", help="omit lines in tagged sponsor reads")
    search.add_argument("--shelf", help="filter a connected search by shelf")
    search.add_argument("--offset", type=int, default=0, help="continue a connected search at this result")
    cues.add_argument("id", nargs="?", help="item id from search or recent; omit to list items")
    cues.add_argument("--start", type=float, help="only cues from this second")
    cues.add_argument("--end", type=float, help="only cues up to this second")
    cues.add_argument("--include-held", action="store_true", help="include lines held back for review")
    review = command("tidy-transcripts", help="review saved transcripts on this computer")
    action = review.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true", help="count lines that would be held")
    action.add_argument("--apply", action="store_true", help="hold those lines and update search")
    action.add_argument("--restore", nargs=2, metavar=("ITEM", "LINE"),
                        help="return one held line to the transcript and search")
    cues.add_argument("--channel", help="list: only this show or channel (exact name)")
    cues.add_argument("--from", dest="published_from", help="list: published on or after YYYY-MM-DD")
    cues.add_argument("--to", dest="published_to", help="list: published on or before YYYY-MM-DD")
    cues.add_argument("--words", dest="q", help="list: words to search for")
    cues.add_argument("--limit", type=int, help="most items (list: 1-200, default 50) or cues "
                      "(item: 1-5000, default 1000)")
    cues.add_argument("--offset", type=int,
                      help="start position; use the printed next_offset for the next page")
    imports = command("import-list", help="queue every video in a HackerTube list, HN thread, "
                      "Reddit thread or YouTube playlist (50 per batch)")
    imports.add_argument("url", help="list, thread or playlist link")
    imports.add_argument("--limit", type=int, default=50, help="videos per batch, 1-50 (default 50)")
    imports.add_argument("--offset", type=int, default=0,
                         help="start position; use the printed next offset for the next batch")
    imports.add_argument("--preview", action="store_true", help="count without queueing")
    saves = command("import", help="import Watch Later, Reddit saves or X bookmarks from a file")
    saves.add_argument("file", type=Path, help="a .csv or .txt saves file")
    saves.add_argument("--source", choices=("watch_later", "x_bookmarks", "reddit_saved"),
                       help="where the file came from (default: detect)")
    saves.add_argument("--limit", type=int, default=50, help="items per batch, 1-50 (default 50)")
    saves.add_argument("--offset", type=int, default=0, help="start position in the staged list")
    saves.add_argument("--preview", action="store_true", help="count without queueing")
    shelves = command("shelves", help="tidy Uncategorized: see proposed shelves, move saves, undo",
                      formatter_class=argparse.RawDescriptionHelpFormatter,
                      description="Nothing moves until you run apply or move, and undo puts the last move back.\n"
                                  "Moves change the shelf in the library, the search index and the saved\n"
                                  "notes. Folders on disk stay where they are.")
    shelves_sub = shelves.add_subparsers(dest="shelves_command", required=True, metavar="<action>")
    counts = shelves_sub.add_parser("counts", parents=[common], help="count saved items on each shelf")
    counts.add_argument("--size", action="store_true", help="also measure file bytes and completeness")
    tidy = shelves_sub.add_parser("tidy", parents=[common],
                                  help="propose a shelf and a reason for each save on Uncategorized")
    tidy.add_argument("--limit", type=int, default=2000, help="most saves to look at, 1-5000 (default 2000)")
    accept = shelves_sub.add_parser("apply", parents=[common], help="accept one proposed group from tidy")
    accept.add_argument("shelf", help="the group's shelf name, as tidy printed it")
    accept.add_argument("--only", nargs="+", metavar="ID", help="move only these items from the group")
    move = shelves_sub.add_parser("move", parents=[common], help="move items to a shelf (new or existing)")
    move.add_argument("shelf", help="shelf name, 1-64 characters")
    move.add_argument("ids", nargs="+", metavar="ID", help="item ids from search, recent or tidy")
    undo = shelves_sub.add_parser("undo", parents=[common], help="put the last move back")
    undo.add_argument("batch_id", nargs="?", help="a specific move to undo (default: the latest)")
    research = command("research", help="discover sources, capture evidence and publish a research report")
    research.add_argument("words", nargs="+", metavar="WORDS",
                          help="a question to research, or status, publish, open or list")
    research.add_argument("--sources", help="comma-separated source kinds (library,youtube,podcast,hn,hackertube)")
    research.add_argument("--max", dest="max_sources", type=int, help="maximum sources (default 12)")
    research.add_argument("--asr-minutes", type=int, help="ASR budget in minutes (default 120)")
    research.add_argument("--since", help="only sources published since YYYY-MM-DD")
    research.add_argument("--yes", action="store_true", help="capture the top candidates without prompting")
    research.add_argument("--no-wait", action="store_true", help="return after queueing captures")
    research.add_argument("--wait-minutes", type=float, help="maximum capture wait (default 30)")
    research.add_argument("--claims", type=Path, help="publish payload JSON, without run_id")
    research.add_argument("--json", action="store_true", help="one JSON result on stdout (the default)")
    research.add_argument("--explain", action="store_true", help="show the full candidate score breakdown")
    research.add_argument("--sort", choices=("score", "outlier"),
                          help="list and capture candidates by score (default) or by outlier score, "
                               "views per subscriber with a 1,000-subscriber floor, highest first")
    for target, action in ((check, "mark"), (research, "shortlist")):
        target.add_argument("--under-subscribers", type=int, metavar="N",
                            help=f"{action} YouTube videos from channels with fewer than N subscribers "
                                 "(1 to 10,000,000,000)")
        target.add_argument("--min-views-per-subscriber", type=float, metavar="RATIO",
                            help=f"{action} YouTube videos with at least this many views per reported "
                                 "subscriber (0.000001 to 1,000,000,000). Zero or hidden subscribers "
                                 "give an unknown ratio")
    note = command("note", help="save a note to your library")
    note.add_argument("text", help="the note text")
    note.add_argument("--title", help="a title for the note")
    models = command("models", help="list, download, delete or choose local transcription models",
                     description="Speech models for videos with no captions. Downloads come from "
                                 "Hugging Face, are checked file by file and resume after a stop. "
                                 "Ctrl+C stops a download here; run it again to resume.")
    models.add_argument("action", nargs="?", default="list", choices=("list", "download", "delete", "use"),
                        help="list (default), download, delete or use")
    models.add_argument("model", nargs="?", help="model id from 'uoink models', for example distil-small.en")
    status = command("status", help="show the version, data folder and whether the helper is running")
    status.add_argument("--check-output", action="store_true",
                        help="create the output folder if needed and check that this CLI can write to it")
    backfill = command("backfill", help="transcribe saves that have video but no words (runs in the helper)",
                       description="Find saves that have video but no transcript and transcribe them with "
                                   "the local model, one at a time, longest first. It runs inside the "
                                   "helper, so it keeps going after this command ends and pauses while "
                                   "you capture. Nothing leaves this computer except fetching media again "
                                   "from where it was saved.")
    backfill.add_argument("action", choices=BACKFILL_ACTIONS, help="status, start, pause or resume")
    backfill.add_argument("--order", choices=("longest", "newest"),
                          help="with start: longest first (default) or newest saved first")
    connect = command("connect", help="preview a connection recipe or apply it with --write")
    connect.add_argument("client", nargs="?", help="client name; use --list to see them")
    connect.add_argument("--list", action="store_true", help="list the supported clients")
    connect.add_argument("--write", action="store_true", help="add Uoink to a supported client after confirmation")
    connect.add_argument("--yes", action="store_true", help="confirm --write without a prompt")
    connect.add_argument("--manifest", type=Path, help="unpacked Uoink MCPB manifest for windows-odr")
    connect.add_argument("--deeplink", action="store_true", help="print a Cursor or VS Code install link")
    connect.add_argument("--toolset", choices=TOOLSETS, default=None,
                         help="tools to serve: full (100), core (42), search (9) or research (7); default full, core for Cursor")
    skill = command("skill", help="find or install the Uoink agent skill")
    skill_sub = skill.add_subparsers(dest="skill_command", required=True)
    skill_sub.add_parser("path", help="print where the skill files are")
    install = skill_sub.add_parser("install", help="copy the skill into an agent's skills folder")
    install.add_argument("--to", type=Path, required=True, help="parent skills directory; copies into <dir>/uoink")
    install.add_argument("--force", action="store_true", help="replace an existing copy")
    serve = command("serve", help="run a helper command in this terminal",
                    description="Run the Uoink helper in this terminal. Other words and flags go to "
                                "the helper, for example: uoink serve doctor")
    serve.add_argument("server_args", nargs=argparse.REMAINDER)
    # No --text: the session speaks only JSON-RPC. The toolset stays an env var,
    # as it is for uoink_mcp.py.
    sub.add_parser("mcp", help="run the stdio MCP server for an agent client",
                   formatter_class=argparse.RawDescriptionHelpFormatter,
                   description="Run the stdio MCP server in this process, the same server as uoink_mcp.py.\n"
                               "Stdout carries only JSON-RPC; logs and warnings go to stderr.\n"
                               "UOINK_MCP_TOOLSET=core, search or research serves a smaller toolset (default: full).",
                   epilog='Client config: "command": "uoink", "args": ["mcp"]\n'
                          'Windows clients that cannot start .cmd files: "command": "cmd", '
                          '"args": ["/c", "uoink", "mcp"]')
    return root


def strict_json(text):
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise UsageError(f"duplicate JSON key: {key}")
            out[key] = value
        return out
    def constant(value):
        raise UsageError(f"non-finite JSON number: {value}")
    def number(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise UsageError(f"non-finite JSON number: {value}")
        return parsed
    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant, parse_float=number)


def arguments(ns):
    if ns.pairs and (ns.args is not None or ns.args_file is not None):
        raise UsageError("use one of --args, --args-file, or key=value arguments")
    if ns.args is not None or ns.args_file is not None:
        try:
            if ns.args_file == Path("-"):
                raw = sys.stdin.read().removeprefix("\ufeff")
            else:
                raw = ns.args if ns.args is not None else ns.args_file.read_text(encoding="utf-8-sig")
            result = strict_json(raw)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise UsageError(f"cannot read JSON arguments: {exc}") from exc
        if not isinstance(result, dict):
            raise UsageError("arguments must be a JSON object")
        return result
    result = {}
    for pair in ns.pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise UsageError(f"expected key=value: {pair}")
        if key in result:
            raise UsageError(f"duplicate argument: {key}")
        try:
            result[key] = strict_json(value)
        except json.JSONDecodeError:
            result[key] = value
    return result


def backend():
    # server configures its logger at import. Both imports and handler prints
    # belong on stderr so stdout stays one JSON value even during captures.
    import server
    import uoink_mcp_tools
    uoink_mcp_tools.bind_backend(server)
    return server


# Registry tool and argument for each server._classify_capture_url source.
# The helper's Uoink Relay poller routes through this same map.
CAPTURE_TOOLS = {
    "youtube_video": ("uoink_video", "url"),
    "youtube_playlist": ("uoink_playlist", "url"),
    "short_video": ("uoink_url", "url"),
    "x_video": ("uoink_url", "url"),
    "x_article": ("uoink_page", "url"),
    "reddit_thread": ("uoink_reddit_thread", "url"),
    "hn_thread": ("uoink_page", "url"),
    "podcast_feed": ("add_podcast_feed", "feed_url"),
    "podcast_episode": ("add_podcast_feed", "feed_url"),
    "web_page": ("uoink_page", "url"),
}


def friendly_call(ns, server):
    if ns.command == "call":
        return ns.tool, arguments(ns)
    if ns.command == "search":
        if getattr(ns, "offset", 0) or getattr(ns, "shelf", None) is not None:
            raise UsageError("--shelf and --offset require search --connected")
        return "search_library", {"query": ns.query, "limit": ns.limit,
                                  **({"skip_sponsors": True} if getattr(ns, "skip_sponsors", False) else {})}
    if ns.command == "recent":
        return "list_recent_uoinks", {"limit": ns.limit}
    if ns.command == "get":
        return "get_library_item", {"slug" if ns.slug else "video_id": ns.id}
    if ns.command in ("import-list", "import"):
        if not 1 <= ns.limit <= 50:
            raise UsageError("--limit must be from 1 to 50")
        if ns.offset < 0:
            raise UsageError("--offset must be 0 or more")
        source = ({"file": str(ns.file.resolve()), **({"source": ns.source} if ns.source else {})}
                  if ns.command == "import" else {"url": ns.url})
        return "import_list", {**source, "limit": ns.limit, "offset": ns.offset,
                               **({"preview_only": True} if ns.preview else {})}
    if ns.command == "note":
        return "uoink_note", {"text": ns.text, **({"title": ns.title} if ns.title is not None else {})}
    route = server._classify_capture_url(ns.url)
    if not route.get("ok") or route["source"] not in CAPTURE_TOOLS:
        raise UsageError(route.get("note") or "unsupported capture URL")
    name, key = CAPTURE_TOOLS[route["source"]]
    single_save = name not in ("uoink_playlist", "add_podcast_feed")
    from uoink_core.capture_options import capture_url
    args = {key: capture_url(route["source"], route["canonical"])}
    options = _video_args(ns)
    if options:
        if name not in ("uoink_video", "uoink_url"):
            raise UsageError("Choose a single video for these save options.")
        if options.get("detail") == "captions" or options.get("highlights") or options.get("original_language"):
            if not server._normalize_youtube_url(route["canonical"]):
                raise UsageError("Captions only, original language and highlights require a YouTube video.")
        args.update(options)
    if getattr(ns, "shelf", None):
        if not single_save:
            raise UsageError("--shelf works for one save at a time, not a playlist or podcast feed")
        args["shelf"] = ns.shelf
    return name, args


def backfill_command(ns, server, *, running=None):
    """Ask the running helper; the backfill lives there, not in this process."""
    import urllib.error
    import urllib.request
    if ns.order and ns.action != "start":
        raise UsageError("--order goes with start")
    if running is None:
        import uoink_agent_runtime as runtime
        running = runtime.helper_running(server)
    if not running:
        return {"ok": False, "error": "The Uoink helper is not running. Open Uoink, then try again."}
    path = BACKFILL_ROUTE if ns.action == "status" else f"{BACKFILL_ROUTE}/{ns.action}"
    body = {"order": ns.order} if ns.order else {}
    request = urllib.request.Request(
        f"http://{server.HOST}:{server.PORT}{path}",
        data=None if ns.action == "status" else json.dumps(body).encode("utf-8"),
        headers={"X-Uoink-Token": server._current_token(),
                 **({} if ns.action == "status" else {"Content-Type": "application/json"})},
        method="GET" if ns.action == "status" else "POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            return payload
        return {"ok": False, "error": f"The helper answered HTTP {exc.code}."}
    except (OSError, urllib.error.URLError):
        return {"ok": False, "error": "Could not reach the Uoink helper. Open Uoink, then try again."}
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return {"ok": False, "error": "The helper sent an answer this command could not read."}
    return payload if isinstance(payload, dict) else {"ok": False, "error": "unexpected helper answer"}


def text_duration(seconds):
    seconds = int(seconds or 0)
    if seconds < 90:
        return "about a minute"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"about {minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"about {hours} h {minutes} min" if minutes else f"about {hours} h"


def backfill_text(payload):
    def plural(n, one, many=None):
        return f"{n} {one if n == 1 else (many or one + 's')}"
    count, progress = int(payload.get("count") or 0), payload.get("progress") or {}
    state = payload.get("state")
    lines = []
    if count:
        lines.append(f"{plural(count, 'save has', 'saves have')} video but no transcript "
                     f"({payload.get('on_disk', 0)} on this computer, "
                     f"{payload.get('download', 0)} to fetch again).")
    else:
        lines.append("Every save with video has its words.")
    if state == "running":
        lines.append(f"Running: {progress.get('done', 0)} done, {progress.get('left', 0)} left, "
                     f"{text_duration(progress.get('eta_seconds'))} to go.")
    elif state == "paused":
        lines.append(("Pausing at the next safe point. The save in hand starts over on resume."
                      if payload.get("pausing") else "Paused.")
                     + f" {progress.get('done', 0)} done, {progress.get('left', 0)} left. "
                     "Run 'uoink backfill resume' to carry on.")
    elif state == "done" and progress.get("done"):
        lines.append(f"Last run: {progress.get('transcribed', 0)} transcribed, "
                     f"{progress.get('no_words', 0)} had no speech, {progress.get('gone', 0)} gone, "
                     f"{progress.get('failed', 0)} did not work.")
    current = payload.get("current")
    if isinstance(current, dict) and current.get("title"):
        share = current.get("fraction")
        lines.append(f"Now: {terminal_label(current['title'])[:120]}"
                     + (f" ({int(share * 100)}%)" if isinstance(share, (int, float)) else ""))
        if current.get("waiting_for_capture"):
            lines.append("Waiting while your capture finishes.")
    for host, wait in (payload.get("backoff") or {}).items():
        site = {"youtube": "YouTube", "x": "X"}.get(host, "One site")
        lines.append(f"{site} asked Uoink to slow down. Trying again in "
                     f"{text_duration(wait.get('seconds_left')).replace('about ', '')}.")
    if payload.get("message"):
        lines.append(terminal_label(payload["message"]))
    if payload.get("gone"):
        lines.append(f"{plural(int(payload['gone']), 'save')} can't be transcribed because "
                     "the video is gone and no copy is on this computer.")
    if payload.get("half_capture_count"):
        lines.append(f"{plural(int(payload['half_capture_count']), 'capture')} did not finish. "
                     "Finish them in Uoink under Settings, Library health.")
    if (payload.get("model_ready") is False and payload.get("model_message")
            and (count or payload.get("half_capture_count"))):
        lines.append(terminal_label(payload["model_message"]))
    if state in ("idle", "done") and count:
        lines.append("Run 'uoink backfill start' to transcribe them. It uses this computer's CPU "
                     "and may fetch videos again.")
    return "\n".join(lines)


def cues_command(ns, server):
    """`uoink cues`: the timed cues read contract (timed_cues.py) in-process,
    the same envelopes GET /api/cues/v1/items returns. Local reads only."""
    import timed_cues
    item_flags = {"start": ns.start, "end": ns.end,
                  "skip_sponsors": 1 if getattr(ns, "skip_sponsors", False) else None,
                  "include_held": 1 if getattr(ns, "include_held", False) else None}
    list_flags = {"channel": ns.channel, "published_from": ns.published_from,
                  "published_to": ns.published_to, "q": ns.q}
    page_flags = {"limit": ns.limit, "offset": ns.offset}
    if ns.id:
        if any(value is not None for value in list_flags.values()):
            raise UsageError("--channel, --from, --to and --words list items; drop the id")
        flags, operation = {**item_flags, **page_flags}, "get"
    else:
        if any(value is not None for value in item_flags.values()):
            raise UsageError("--start and --end need an item id")
        flags, operation = {**list_flags, **page_flags}, "search"
    query = {k: [str(v)] for k, v in flags.items() if v is not None}
    try:
        idx = server._get_index()
        data = (timed_cues.get_item(idx, ns.id, query) if operation == "get"
                else timed_cues.search(idx, query))
    except timed_cues.CuesError as error:
        return timed_cues.error_envelope(operation, error)
    return timed_cues.envelope(operation, data)


def cues_text(payload):
    data = payload["data"]
    if payload.get("operation") == "search":
        items = data.get("items") or []
        if not items:
            return "No saved items match. Try a wider date range or another show name."
        lines = [f"{data['page']['total']} {'item' if data['page']['total'] == 1 else 'items'}"]
        for item in items:
            date = terminal_label(str(item.get("published_at") or "")[:10]) or "date unknown"
            lines.append(f"{date} | {terminal_label(item.get('title') or '')} | "
                         f"{terminal_label(item.get('channel') or 'source unknown')} "
                         f"[{terminal_label(item.get('id') or '')}]")
            if coverage_note(item):
                lines.append("  Note: " + coverage_note(item))
        if data["page"].get("next_offset") is not None:
            lines.append(f"More items: add --offset {data['page']['next_offset']}.")
        return "\n".join(lines)
    item, timing, cues = data["item"], data["timing"], data["cues"]
    source = {"captions": "uploaded captions", "auto_captions": "automatic captions",
              "local_asr": "local transcription"}.get(timing.get("source"), "no transcript")
    head = [terminal_label(item.get("title") or item.get("id") or "Item"),
            f"Published: {terminal_label(item.get('published_at') or 'unknown')} | "
            f"Timing: {source} | {len(cues)} cues"]
    if data.get("review_note"):
        head.append(data["review_note"] + " Use --include-held to see them.")
    if coverage_note(data):
        head.append("Note: " + coverage_note(data))
    rows = [(f"[held line {c['held_line']}] " if "held_line" in c else "")
            + f"{text_timestamp(c['start'])}–{text_timestamp(c['end'])}  {text_excerpt(c['text'])}"
            for c in cues[:40]]
    if len(cues) > 40:
        rows.append("More cues in JSON output.")
    next_offset = (data.get("page") or {}).get("next_offset")
    if next_offset is not None:
        rows.append(f"More cues after these: add --offset {next_offset}.")
    return "\n".join(head + rows)


def _lookup_sidecar_roots(data_root):
    from library_lookup import sidecar_roots
    return sidecar_roots(data_root)


def link_inputs(ns):
    """Links from the command line, then from --file: one per line, skipping
    blank lines and lines that start with # (used by has and check)."""
    urls = list(ns.urls)
    if ns.file:
        try:
            lines = ns.file.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError) as exc:
            raise UsageError(f"cannot read link file: {exc}") from exc
        urls.extend(line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#"))
    if not urls:
        raise UsageError("provide at least one URL or a file containing links")
    return urls


def _coverage_ids(paths):
    """Read only source identities. Never follow links or paths in a supplied export."""
    import shelf_router

    ids = set()
    remaining = 128 * 1024 * 1024
    if len(paths) > 64:
        raise UsageError("--covered-by accepts up to 64 files")

    def identity(value):
        if not isinstance(value, str) or not re.fullmatch(r"[\w.:-]{1,200}", value):
            raise ValueError("invalid item id")
        return value

    def record(row):
        if not isinstance(row, dict):
            raise ValueError("expected one record")
        key = identity(row.get("item_id", row.get("video_id")))
        if row.get("video_id", key) != key:
            raise ValueError("conflicting IDs")
        return key

    def read_json(text):
        try:
            return strict_json(text)
        except UsageError:
            # Detail from an external file can contain private field names.
            raise ValueError("ambiguous coverage record") from None

    def read_rows(f, ext, size):
        if ext == ".json":
            if size > 8 * 1024 * 1024:
                raise UsageError("--covered-by accepts export indexes up to 8 MiB each")
            raw = f.read(size + 1)
            if len(raw) != size:
                raise ValueError("file size changed")
            data = read_json(raw.decode("utf-8-sig"))
            if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
                    or data.get("format") not in ("pack", "flat") or data.get("complete") is not True
                    or not isinstance(data.get("items"), list)):
                raise ValueError("expected a complete export index")
            for row in data["items"]:
                key = record(row)
                if row.get("status") == "exported":
                    yield key
                elif row.get("status") != "skipped":
                    raise ValueError("unknown export status")
            return
        # A live extractor can still be appending. Never chase the writer.
        while raw := f.readline(min(size, 1024 * 1024) + 1):
            size -= len(raw)
            if size < 0:
                raise ValueError("file size changed")
            if len(raw) > 1024 * 1024:
                raise UsageError("--covered-by accepts lines up to 1 MiB each")
            text = raw.decode("utf-8-sig").strip()
            if not text:
                continue
            if ext == ".jsonl":
                yield record(read_json(text))
            elif "/" in text:
                key = shelf_router.url_key(text)
                if not key or not key.startswith("yt:"):
                    raise ValueError("expected a YouTube link")
                yield identity(key[3:])
            else:
                yield identity(text)

    for path in paths:
        try:
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("expected a regular file")
            remaining -= info.st_size
            if remaining < 0:
                raise UsageError("--covered-by accepts up to 128 MiB in total")
            with path.open("rb") as f:
                for key in read_rows(f, path.suffix.lower(), info.st_size):
                    ids.add(key)
                    if len(ids) > 100000:
                        raise UsageError("--covered-by accepts up to 100000 distinct IDs")
                if f.tell() != info.st_size:
                    raise ValueError("file size changed")
        except UsageError:
            raise
        except (OSError, ValueError, RecursionError):
            raise UsageError("--covered-by needs readable UTF-8 IDs or YouTube links, "
                             "an export index.json, or JSONL with an item_id or video_id per row") from None
    return ids


def lookup_command(ns):
    from library_lookup import lookup_library
    import shelf_router

    if ns.command == "shelves":
        return lookup_library()
    urls = link_inputs(ns)
    if ns.shelf is not None and not shelf_router.clean_shelf_name(ns.shelf):
        raise UsageError(f"--shelf must be {shelf_router.SHELF_NAME_RULE}")
    return lookup_library(urls, shelf=ns.shelf, complete_only=ns.complete, strict=ns.strict,
                          resolve_sidecar_roots=_lookup_sidecar_roots,
                          **({"connected": True} if getattr(ns, "connected", False) else {}))


# ---- uoink check: look before you save -------------------------------------
# One request per YouTube video: the web_safari watch page already holds the
# player response and the page data (views, channel, subscribers), so the
# lookup skips the other player clients, the player script and the stream
# lists. With no streams asked for, yt-dlp reports an unplayable video as a
# warning instead of an error, so the warnings are read as well. No extractor
# retries: a failed page is one request, and the runner decides when to retry.
CHECK_VIDEO_ARGS = ("--dump-single-json", "--skip-download", "--no-playlist", "--ignore-no-formats-error",
                    "--extractor-retries", "0", "--extractor-args",
                    "youtube:player_client=web_safari;player_skip=configs,js;skip=hls,dash,translated_subs")
# Playlists and channels: their first page only, with no video entries opened.
CHECK_LIST_ARGS = ("--dump-single-json", "--flat-playlist", "--playlist-end", "1", "--extractor-retries", "0")
CHECK_YOUTUBE_TIMEOUT_SEC = 60
CHECK_SPACING_SEC = 1.0  # between X posts and between Reddit threads
# Only these say "the same check may work later". Everything else is a
# finished answer, so a runner that loops on exit 4 always comes to a stop.
CHECK_RETRYABLE = frozenset({"bot_check", "rate_limited", "network"})
_CHECK_YOUTUBE_HOSTS = frozenset({"youtube.com", "m.youtube.com", "music.youtube.com",
                                  "youtube-nocookie.com", "youtu.be"})
# Which YouTube watch-page states mean the video will not be shown to Uoink.
_CHECK_HIDDEN = frozenset({"private", "needs_auth", "premium_only", "subscriber_only"})
_CHECK_PLACEHOLDERS = {"[private video]": "blocked", "[deleted video]": "not_found"}
# Refusals the save classifier does not list yet; checked here only.
_CHECK_BLOCKED_PHRASES = ("requires payment", "channel's members", "members on level", "sign in to view")
_CHECK_GONE_PHRASES = ("has been terminated", "account associated with this video has been")
# Transport trouble with no HTTP status. yt-dlp does not retry it here, so it is retryable.
_CHECK_TRANSPORT = re.compile(
    r"timed out|connection (?:reset|refused|aborted)|actively refused|remote end closed connection"
    r"|remotedisconnected|getaddrinfo|name or service not known|nodename nor servname"
    r"|temporary failure in name resolution|incompleteread|eof occurred in violation|unexpected_eof"
    r"|handshake", re.IGNORECASE)


def _side_request_gone(line):
    """A WARNING that names a 404 or 410: a side request, never the verdict."""
    return (line.lstrip().startswith("WARNING:")
            and bool(re.search(r"\bHTTP Error (?:404|410)\b", line, re.IGNORECASE)))
_CHECK_CHANNEL_PATH = re.compile(
    r"/(@[\w.-]{1,100}|channel/UC[\w-]{22}|c/[\w.%-]{1,100}|user/[\w.%-]{1,100})"
    r"(?:/(?:videos|shorts|streams|featured|about))?/?", re.IGNORECASE)
_CHECK_PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{10,64}")
_CHECK_NOT_LOOKED_UP = "Uoink does not look up this kind of link before saving."


def _check_row(url, key, kind):
    return {"url": url, "key": key, "kind": kind, "alive": None, "title": None, "author": None,
            "channel": None, "published": None, "duration_seconds": None, "views": None,
            "subscribers": None, "outlier_score": None, "saved": None, "items": [],
            "code": None, "error": None, "retryable": False}


def _check_target(url, key):
    """(kind, family, target) for one link. The key is the one `has` uses;
    family names who looks it up, or None when nothing does."""
    from urllib.parse import parse_qs, urlsplit
    if key is None:
        return "unknown", None, None
    raw = url.strip()
    try:
        parsed = urlsplit(raw if "://" in raw else "https://" + raw)
        host = (parsed.hostname or "").rstrip(".").removeprefix("www.")
    except ValueError:
        parsed, host = None, ""
    if key.startswith("yt:"):
        short = parsed is not None and parsed.path.lower().startswith("/shorts/")
        return ("short" if short else "video"), "youtube", "https://www.youtube.com/watch?v=" + key[3:]
    if key.startswith("x:"):
        import x_extractor
        return "post", ("x" if x_extractor.is_post_id(key[2:]) else "unsupported"), key[2:]
    if key.startswith("hn:"):
        return "thread", "hn", key[3:]
    if key.startswith("reddit:"):
        import reddit_extractor
        return "thread", ("reddit" if reddit_extractor.is_reddit_thread_url(raw) else None), raw
    def on(*domains):
        return any(host == domain or host.endswith("." + domain) for domain in domains)
    if on("youtube.com", "youtu.be", "youtube-nocookie.com"):
        list_id = (parse_qs(parsed.query).get("list") or [""])[0]
        if (host in _CHECK_YOUTUBE_HOSTS and host != "youtu.be" and list_id
                and _CHECK_PLAYLIST_ID.fullmatch(list_id)
                and parsed.path.rstrip("/") in ("", "/playlist", "/watch")):
            return "playlist", "youtube", "https://www.youtube.com/playlist?list=" + list_id
        channel = _CHECK_CHANNEL_PATH.fullmatch(parsed.path)
        if channel and host in ("youtube.com", "m.youtube.com"):
            return "channel", "youtube", f"https://www.youtube.com/{channel[1]}/videos"
        return "unknown", None, None  # never a plain web request to any YouTube host
    import x_extractor
    if on(*x_extractor.X_PAGE_HOSTS):
        return "page", None, raw  # profiles and Articles: only status links are looked up
    if on("tiktok.com", "instagram.com"):
        return "short", None, raw
    import page_extractor
    target = page_extractor.normalize_page_url(raw)
    return "page", ("page" if target else None), target


def _check_count(value):
    import research
    number = research._number(value)
    return int(number) if number is not None and number.is_integer() else number


def _youtube_pause(server):
    """A shared cooldown, with legacy helper bot-check state as a fallback."""
    get_pacer = getattr(server, "_get_youtube_pacer", None)
    if callable(get_pacer):
        pacer = get_pacer()
        shared = pacer.status()
        reason = shared.get("reason")
        until = shared.get("until")
        if reason in ("bot_check", "rate_limited") and until is not None and until > pacer.clock():
            return {"seconds_left": math.ceil(until - pacer.clock()), "until": until, "code": reason}
    status = server._youtube_bot_check_status()
    if status.get("active"):
        return {"seconds_left": int(status.get("seconds_left") or 0), "until": status.get("until")}
    return _helper_youtube_pause(server)


def _helper_youtube_pause(server):
    """The running helper keeps its own cooldown; `uoink status` reads it the same way."""
    import uoink_agent_runtime as runtime
    if not runtime.helper_running(server):
        return None
    pause = server._resident_youtube_pause()
    if not pause.get("active"):
        return None
    return {"seconds_left": int(pause.get("seconds_left") or 0), "until": pause.get("until")}


def _youtube_refusal(server, error, *, warnings=False):
    """Facts for a YouTube refusal, read the way a save reads it, or None.
    Warnings from a call that worked only count when they say why the video
    cannot play; a stray 404 on a side request does not make it gone."""
    facts = server._video_refusal_facts(error)
    code = facts.get("code")
    text = server._error_lines_or_text(server._refusal_diagnostic(error))
    lower = text.lower()
    if code is None:
        if any(phrase in lower for phrase in _CHECK_BLOCKED_PHRASES):
            code = "blocked"
        elif any(phrase in lower for phrase in _CHECK_GONE_PHRASES):
            code = "not_found"
        elif "try again later" in lower:
            code = "rate_limited"
        elif warnings:
            pass  # any other warning on a call that worked is a side note
        elif "does not exist" in lower or re.search(r"\bhttp error (?:404|410)\b", lower):
            code = "not_found"
        elif "http error 403" in lower:
            code = "blocked"
        elif re.search(r"\bhttp error 5\d\d\b", lower) or _CHECK_TRANSPORT.search(lower):
            # yt-dlp does not retry here (--extractor-retries 0), so the runner should.
            code = "network"
    if code is None:
        return None
    # A program yt-dlp also mentions is not why it stopped (missing_program_facts).
    lines = [line for line in server._error_lines(text) if not server._FFMPEG_MISSING_RE.search(line)] or [line for line in text.splitlines() if line.strip()]
    # yt-dlp often ends on a generic line ("Requested format is not available");
    # quote the line that says why.
    phrases = "|".join(re.escape(p) for p in (*_CHECK_BLOCKED_PHRASES, *_CHECK_GONE_PHRASES))
    reason = next((line for line in reversed(lines) if server._bot_check_message(line)
                   or server._permanent_video_refusal(line) or _CHECK_TRANSPORT.search(line)
                   or re.search(r"\b429\b|try again later|does not exist|http error 5\d\d|" + phrases,
                                line, re.IGNORECASE)),
                  lines[-1] if lines else code)
    result = {"code": code, "alive": False if code in ("not_found", "blocked") else None,
              "retryable": code in CHECK_RETRYABLE, "error": server._sanitize_error(reason)}
    if "retry_after_seconds" in facts:
        result["retry_after_seconds"] = facts["retry_after_seconds"]
    return result


def _youtube_lookup(server, kind, target):
    """One light yt-dlp call through the helper's YouTube slot and bot-check counter."""
    import subprocess
    import capture_queue
    listing = kind in ("playlist", "channel")
    cmd = [*server.YTDLP_CMD, *(CHECK_LIST_ARGS if listing else CHECK_VIDEO_ARGS), "--", target]
    try:
        server.source_subscriptions.check_public_http_url(target)
        # _run_subprocess holds the shared YouTube slot (one child at a time,
        # a pause after each) and counts a refused call toward the cooldown.
        with capture_queue.capture_scope() as scope:
            scope["stop_on_cooldown"] = True
            done = server._run_subprocess(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                          encoding="utf-8", errors="replace", timeout=CHECK_YOUTUBE_TIMEOUT_SEC)
    except capture_queue.PacerWait as exc:
        return {"code": exc.reason, "retryable": True, "retry_after_seconds": exc.seconds, "error": str(exc)}
    except subprocess.CalledProcessError as exc:
        missing = server.missing_program_facts(exc)
        if missing:
            return {**missing, "fatal": True}
        # The ERROR line decides a failed run: a 404 or 410 that only a WARNING
        # mentions came from a side request and must not hide a 5xx or a timeout.
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        failed = subprocess.CalledProcessError(exc.returncode, exc.cmd, output=exc.output, stderr="\n".join(
            line for line in stderr.splitlines() if not _side_request_gone(line)))
        # An error nobody recognises is a finished unknown, not a reason to loop.
        return _youtube_refusal(server, failed) or {
            "code": "fetch_failed",
            "error": server._sanitize_error(server._error_lines_or_text(server._refusal_diagnostic(failed))
                                            or "yt-dlp could not read this link.")}
    except subprocess.TimeoutExpired:
        return {"code": "network", "retryable": True, "error": "YouTube took too long to answer."}
    except server.source_subscriptions.ServiceError as exc:
        return {"code": "network", "retryable": True, "error": str(exc)}
    except OSError as exc:
        missing = server.missing_program_facts(exc)
        if missing:
            return {**missing, "fatal": True}
        return {"code": "failed", "error": f"Could not run yt-dlp: {exc}", "fatal": True}
    # A watch page can answer with a refusal that yt-dlp prints as a warning.
    # A 404 or 410 on a side request inside a warning is not about the video.
    notes = "\n".join(line for line in (done.stderr or "").splitlines()
                      if line.lstrip().startswith(("WARNING:", "ERROR:"))
                      and not re.search(r"\bHTTP Error (?:404|410)\b", line, re.IGNORECASE))
    if notes:
        warned = subprocess.CalledProcessError(1, cmd, output="", stderr=notes)
        if server._is_youtube_bot_check(warned):
            # Count it first, so the third one reports the cooldown it starts.
            server._note_youtube_bot_check()
        refused = _youtube_refusal(server, warned, warnings=True)
        if refused:
            return refused
    try:
        data = json.loads(done.stdout)
    except (TypeError, ValueError):
        data = None
    if not isinstance(data, dict):
        return {"code": "fetch_failed", "error": "YouTube sent an answer Uoink could not read."}
    return _youtube_facts(kind, data, notes)


def _youtube_facts(kind, data, notes=""):
    import research
    channel = research._text(data.get("channel") or data.get("uploader"), 200) or None
    title = research._text(data.get("title"), 500) or None
    if kind == "channel":
        # A channel's tab is titled "Name - Videos"; the channel name reads better.
        title = channel = channel or title
    if not (title or channel):
        return {"code": "fetch_failed", "error": "YouTube's answer had no details for this link."}
    if kind in ("video", "short"):
        # yt-dlp fills in a stand-in record for a video it could not open.
        placeholder = _CHECK_PLACEHOLDERS.get((title or "").casefold())
        if placeholder:
            return {"alive": False, "code": placeholder, "error": f"YouTube lists this video as {title}."}
        availability = data.get("availability")
        if availability in _CHECK_HIDDEN:
            return {"alive": False, "code": "blocked",
                    "error": f"YouTube will not show this video to Uoink ({availability.replace('_', ' ')})."}
        if (not channel and title == f"youtube video #{data.get('id')}"
                and all(data.get(k) is None for k in ("duration", "view_count", "upload_date", "timestamp"))):
            if re.search(r"\bHTTP Error 5\d\d\b", notes, re.IGNORECASE) or _CHECK_TRANSPORT.search(notes):
                # The page itself failed on the way: a later try can see the video.
                return {"code": "network", "retryable": True,
                        "error": "YouTube's page failed to load, so Uoink got no details. Try again later."}
            return {"code": "fetch_failed",
                    "error": "YouTube sent a stand-in record with no details, so Uoink cannot tell."}
    facts = {"alive": True, "title": title, "channel": channel, "author": channel,
             "subscribers": _check_count(data.get("channel_follower_count"))}
    if kind in ("video", "short"):
        facts.update(published=research._published(data.get("upload_date") or data.get("release_timestamp")
                                                     or data.get("timestamp")),
                     duration_seconds=_check_count(data.get("duration")),
                     views=_check_count(data.get("view_count")))
        from youtube_metadata import replay_fields
        facts.update(replay_fields(data))
        if data.get("media_type") == "short":
            facts["kind"] = "short"
    elif kind == "playlist":
        facts["views"] = _check_count(data.get("view_count"))
    return facts


def _check_x(post_id):
    import research
    import x_extractor
    try:
        data = x_extractor.fetch_post_json(post_id, timeout=15, links=False)
    except x_extractor.XFetchError as exc:
        message = str(exc)
        if exc.kind == "gone" and "tombstone" not in message.lower():
            # X answers 404 for deleted, protected and refused posts alike.
            return {"code": "unconfirmed",
                    "error": "X would not show this post. It may be deleted or protected, or X may be "
                             "refusing the public lookup. Open it in a browser to tell."}
        code = {"gone": "not_found", "not_found": "not_found", "rate_limited": "rate_limited",
                "network": "network"}.get(exc.kind, "fetch_failed")
        status = re.search(r"HTTP (\d{3})", message)
        facts = {"code": code, "error": message, "alive": False if code == "not_found" else None,
                 # Only a server error or X's empty answer ("it blocks this endpoint
                 # sometimes") can change; an oversize or odd answer, or a 4xx, will not.
                 "retryable": code in CHECK_RETRYABLE or (code == "fetch_failed" and (
                     int(status[1]) >= 500 if status else "empty body" in message.lower()))}
        if exc.retry_after:
            facts["retry_after_seconds"] = int(math.ceil(exc.retry_after))
        return facts
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    video = data.get("video") if isinstance(data.get("video"), dict) else {}
    handle = research._text(user.get("screen_name"), 100)
    text = research._text(data.get("text"))
    return {"alive": True, "title": text_excerpt(text, 120) if text else None,
            "author": "@" + handle if handle else (research._text(user.get("name"), 200) or None),
            "published": research._published(data.get("created_at")),
            "views": _check_count(video.get("viewCount")),
            "subscribers": _check_count(user.get("followers_count"))}


def _check_hn(item_id):
    import hn_extractor
    import research
    import source_subscriptions
    try:
        data = hn_extractor._fetch_item(item_id)
    except source_subscriptions.ServiceError as exc:
        status = exc.details.get("http_status")
        code = ("not_found" if status in (404, 410) else "rate_limited" if status == 429
                else "upstream_http_error")
        return {"code": code, "error": exc.message, "alive": False if code == "not_found" else None,
                "retryable": code == "rate_limited" or not isinstance(status, int) or status >= 500}
    except ValueError as exc:
        # Network trouble can clear; an oversize or unreadable thread will not.
        message = str(exc)
        network = "reach" in message or "too long" in message
        return {"code": "network" if network else "fetch_failed", "error": message, "retryable": network}
    if not isinstance(data, dict):
        return {"code": "fetch_failed", "error": "Algolia sent an answer Uoink could not read."}
    if data.get("dead") or data.get("deleted"):
        return {"alive": False, "code": "not_found", "error": "This Hacker News item was deleted or flagged dead."}
    return {"alive": True, "title": research._text(data.get("title"), 500) or None,
            "author": research._text(data.get("author"), 100) or None,
            "published": research._published(data.get("created_at") or data.get("created_at_i"))}


def _check_reddit(url):
    import reddit_extractor
    import research
    try:
        data = reddit_extractor.fetch_thread_json(url, timeout=15)
        post = data[0]["data"]["children"][0]["data"]
        if not isinstance(post, dict):
            raise TypeError
    except reddit_extractor._RedditBlocked as exc:
        cause = exc.__cause__
        if getattr(cause, "code", None) == 429:
            import x_fulltext
            facts = {"code": "rate_limited", "retryable": True,
                     "error": "Reddit asked Uoink to slow down (HTTP 429)."}
            wait = x_fulltext._retry_after(getattr(cause, "headers", None))
            if wait:
                facts["retry_after_seconds"] = int(math.ceil(wait))
            return facts
        # A 403 is Reddit's answer for this thread on this network: finished.
        return {"code": "reddit_blocked", "error": str(exc)}
    except ValueError as exc:
        message = str(exc)
        if "404" in message:
            return {"alive": False, "code": "not_found", "error": message}
        status = re.search(r"HTTP (\d{3})", message)
        return {"code": "network" if "reach" in message else "fetch_failed", "error": message,
                "retryable": "reach" in message or bool(status and int(status[1]) >= 500)}
    except (LookupError, TypeError):
        return {"code": "fetch_failed", "error": "Reddit sent an answer Uoink could not read."}
    author = research._text(post.get("author"), 100)
    return {"alive": True, "title": research._text(post.get("title"), 500) or None,
            "author": "u/" + author if author and author != "[deleted]" else None,
            "channel": ("r/" + research._text(post.get("subreddit"), 100)) if post.get("subreddit") else None,
            "published": research._published(post.get("created_utc")),
            "subscribers": _check_count(post.get("subreddit_subscribers"))}


def _allowed_site_patterns():
    """Sites the page saver may read, from a read-only snapshot of the library."""
    import _platform
    from library_lookup import _lookup_rows
    root = isolation.data_root(_platform.user_data_dir())
    try:
        rows = _lookup_rows(root / "index.db", "SELECT url_pattern FROM allowed_sites WHERE active = 1", ())
    except (sqlite3.Error, OSError):
        return []
    return [row["url_pattern"] for row in rows if isinstance(row["url_pattern"], str)]


def _check_page(url, patterns):
    """One HEAD request, only where the page saver's own checks allow it."""
    import http.client
    import urllib.error
    from urllib.parse import urlsplit
    import page_extractor
    import source_subscriptions
    host = (urlsplit(url).hostname or "").lower()
    if not any(page_extractor._host_matches(host, pattern) for pattern in patterns):
        return {"code": "not_checked",
                "error": "This site is not on your list of sites Uoink may read. Add it in Settings, "
                         "Sites Uoink works on, to check its pages."}
    try:
        with source_subscriptions.public_http_open(
                url, method="HEAD", headers={"User-Agent": page_extractor._USER_AGENT},
                timeout=10, follow_redirects=False) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code
        exc.close()
    except source_subscriptions.ServiceError as exc:
        if exc.code == "feed_unreachable":
            return {"code": "network", "retryable": True, "error": exc.message}
        return {"code": "not_checked", "error": "Uoink's network rules do not allow this address."}
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        return {"code": "network", "retryable": True, "error": f"Could not reach the page: {exc}"}
    if 200 <= status < 300:
        return {"alive": True}
    if 300 <= status < 400:
        # Redirects are not followed, so whatever is at the new address is unknown.
        return {"code": "page_redirect", "http_status": status,
                "error": f"The page sends visitors to another address (HTTP {status}). Check that address instead."}
    if status in (404, 410):
        return {"alive": False, "code": "not_found", "error": f"The page answered HTTP {status}."}
    if status == 429:
        return {"code": "rate_limited", "retryable": True, "error": "The site asked Uoink to slow down (HTTP 429)."}
    if status in (401, 403):
        # The site answered, but not with the page: unknown, and finished.
        return {"code": "blocked", "http_status": status, "error": f"The site refused the request (HTTP {status})."}
    return {"code": "upstream_http_error", "retryable": status >= 500, "http_status": status,
            "error": f"The page answered HTTP {status}."}


def _check_site_settings():
    import _platform
    import page_extractor
    path = isolation.data_root(_platform.user_data_dir()) / "settings.json"
    return page_extractor.read_site_settings_file(path)


def _check_others(family, rows, sleep):
    """X, Hacker News, Reddit and web pages. After a site says slow down, the
    rest of its links in this run are not sent to it (per host for pages)."""
    from urllib.parse import urlsplit
    look = {"x": _check_x, "hn": _check_hn, "reddit": _check_reddit}.get(family)
    patterns = _allowed_site_patterns() if family == "page" else None
    stops, sent = {}, 0
    for row, target in rows:
        site = (urlsplit(target).hostname or "").lower() if family == "page" else family
        if site in stops:
            row.update(stops[site])
            continue
        if family in ("x", "reddit") and sent:
            sleep(CHECK_SPACING_SEC)
        if family in ("page", "hn"):
            import page_extractor
            refusal = page_extractor.dispatch_refusal(row["url"], reader=_check_site_settings, hn_item=family == "hn")
            if refusal:
                row.update(code=refusal["code"], error=refusal["error"])
                continue
        facts = _check_page(target, patterns) if family == "page" else look(target)
        sent += facts.get("code") != "not_checked"
        row.update(facts)
        if facts.get("code") == "rate_limited":
            stops[site] = {key: value for key, value in facts.items() if key in (
                "code", "error", "retryable", "retry_after_seconds")}
    return sent


def _check_youtube(rows, max_lookups, load_backend):
    """Keep API reads outside scraper admission and cooldown accounting."""
    from itertools import groupby
    from youtube_metadata import configured_client
    api = configured_client() if rows and max_lookups else None
    lookups, stop, server, fatal = 0, None, None, None

    def over_limit(row):
        row.update(code="not_checked", retryable=max_lookups > 0,
                   error=(f"Over this run's limit of {max_lookups} YouTube lookups. Check it in a later run."
                          if max_lookups else "YouTube lookups were turned off with --max 0."))

    def api_video(entry):
        return api is not None and entry[0]["kind"] in ("short", "video")

    for use_api, group in groupby(rows, key=api_video):
        if use_api:
            group = list(group)
            limit = max_lookups - lookups
            ids = [row["key"][3:] for row, _ in group[:limit]]
            before = api.video_lookups
            facts = api.lookup(ids)
            lookups += api.video_lookups - before
            for row, _ in group[:limit]:
                row.update(facts[row["key"][3:]])
            for row, _ in group[limit:]:
                if api.failure and lookups < max_lookups:
                    row.update(api.failure.facts())
                else:
                    over_limit(row)
            continue
        for row, target in group:
            if stop is None and lookups >= max_lookups:
                over_limit(row)
                continue
            if server is None:
                server = load_backend()
            if stop is None:
                pause = _youtube_pause(server)
                if pause:
                    code = pause.get("code", "bot_check")
                    stop = {"code": code, "retryable": True, "retry_after_seconds": pause["seconds_left"],
                            "error": ("YouTube asked for a bot check, so Uoink is pausing YouTube lookups."
                                      if code == "bot_check" else
                                      "YouTube asked Uoink to slow down, so lookups are paused.")}
            if stop is not None:
                row.update(stop)
                continue
            lookups += 1
            facts = _youtube_lookup(server, row["kind"], target)
            if facts.pop("fatal", False):
                fatal = {"code": facts["code"], "error": facts["error"]}
            row.update(facts)
            if fatal or facts.get("code") in ("bot_check", "rate_limited"):
                stop = {key: value for key, value in facts.items() if key in ("code", "error", "retryable",
                                                                             "retry_after_seconds")}
    return lookups, fatal, api.requests if api is not None else None


def check_links(urls, *, max_lookups=CHECK_DEFAULT_MAX, load_backend=None, sleep=None, connected=False):
    """Metadata for each link, without saving anything. Each distinct link is
    looked up once, with the same key `has` matches on."""
    from library_lookup import lookup_library
    import research
    import shelf_router
    load_backend = load_backend or backend
    sleep = sleep or time.sleep
    rows, first, families = [], {}, {}
    for url in urls:
        key = shelf_router.lookup_key(url)
        kind, family, target = _check_target(url, key)
        row = _check_row(url, key, kind)
        rows.append(row)
        if key is None or family == "unsupported":
            row.update(code="unsupported_url", error="Uoink can't read this link.")
        elif key in first:
            continue
        elif family is None:
            row.update(code="not_checked", error=_CHECK_NOT_LOOKED_UP)
        else:
            families.setdefault(family, []).append((row, target))
        if key is not None:
            first[key] = row
    if connected:
        library = lookup_library(urls, resolve_sidecar_roots=_lookup_sidecar_roots, connected=True)
        if not library.get("ok"):
            return library
    lookups, fatal, api_requests = _check_youtube(families.get("youtube", []), max_lookups, load_backend)
    for family in ("x", "hn", "reddit", "page"):
        _check_others(family, families.get(family, []), sleep)
    shared = ("url", "saved", "items")
    for row in rows:
        source = first.get(row["key"])
        if source is not None and source is not row:
            row.update({k: v for k, v in source.items() if k not in shared})
        row["outlier_score"] = research.outlier_score(row["views"], row["subscribers"])
    if not connected:
        library = lookup_library(urls, resolve_sidecar_roots=_lookup_sidecar_roots)
    payload = {"ok": True, "results": rows}
    if connected:
        payload["connected"] = True
    if library.get("ok"):
        for row, match in zip(rows, library["results"]):
            row["saved"], row["items"] = match["saved"], match["items"]
    else:
        payload["library_error"] = {"code": library.get("code"), "error": library.get("error")}
    payload["summary"] = {
        "checked": len(rows), "alive": sum(r["alive"] is True for r in rows),
        "dead": sum(r["alive"] is False for r in rows), "unknown": sum(r["alive"] is None for r in rows),
        "saved": sum(r["saved"] is True for r in rows), "youtube_lookups": lookups,
        "max_youtube_lookups": max_lookups}
    if api_requests is not None:
        payload["summary"]["youtube_api_requests"] = api_requests
    if fatal:
        # yt-dlp would not start: the command itself failed (exit 1).
        payload.update(ok=False, **fatal)
    return payload


def _youtube_filters(ns):
    import research
    try:
        return research.youtube_filters({k: v for k, v in vars(ns).items() if v is not None})
    except research.ResearchError as exc:
        raise UsageError(str(exc)) from exc


def check_command(ns):
    import list_imports
    import research
    filters = _youtube_filters(ns)
    if not 0 <= ns.max_lookups <= CHECK_MAX_LIMIT:
        raise UsageError(f"--max must be from 0 to {CHECK_MAX_LIMIT}")
    urls = link_inputs(ns)

    def load_backend():
        # Only YouTube lookups need the helper's code (its slot and cooldown).
        with redirect_stdout(sys.stderr):
            return backend()
    payload = check_links(urls, max_lookups=ns.max_lookups, load_backend=load_backend,
                          **({"connected": True} if getattr(ns, "connected", False) else {}))
    if filters and "results" in payload:
        matches = {}
        for row in payload["results"]:
            key = row["key"]
            status, reason = research.youtube_filter_result(
                key, row["views"], row["subscribers"], filters, alive=row["alive"])
            row.update(filter_status=status, filter_reason=reason)
            if status == "match":
                matches[key] = list_imports.watch_url(key[3:])
        payload["matching_urls"] = list(matches.values())
    return payload


def check_exit(payload, fail_on_dead=False):
    """4 when some link can still be retried, then 3 for --fail-on-dead and a
    gone link, else 0. Finished unknowns never exit 4, so a loop ends."""
    results = payload.get("results") or []
    if any(row["retryable"] is True for row in results):
        return EXIT_PENDING
    if fail_on_dead and any(row["alive"] is False for row in results):
        return EXIT_MISSING
    return EXIT_SUCCESS


def check_text(payload):
    lines = [] if payload.get("ok") is True else [terminal_label(error_text(payload))]
    for row in payload["results"]:
        state = {True: "alive", False: "gone", None: "unknown"}[row["alive"]]
        saved = {True: "saved", False: "not saved", None: "library unknown"}[row["saved"]]
        parts = [state, row["kind"], saved]
        if row["alive"]:
            parts += [terminal_label(row["title"] or row["url"])[:160],
                      terminal_label(row["channel"] or row["author"] or "source unknown")[:80]]
            numbers = [f"{int(row[k]):,} {label}" for k, label in (("views", "views"), ("subscribers", "subscribers"))
                       if row[k] is not None]
            if row["outlier_score"] is not None:
                numbers.append(f"outlier {row['outlier_score']:,.2f}")
            if numbers:
                parts.append(", ".join(numbers))
            if row.get("replay_peaks"):
                ranges = [f"{p['start_seconds']:g}-{p['end_seconds']:g}s" for p in row["replay_peaks"]]
                parts.append("replay peaks " + ", ".join(ranges))
            if row.get("code"):
                parts.append(row["code"])
        else:
            reason = row["code"] or "unknown"
            if row.get("retry_after_seconds"):
                reason += f", try again in {text_duration(row['retry_after_seconds']).replace('about ', '')}"
            parts += [reason, terminal_label(row["url"])[:240]]
        if "filter_status" in row:
            parts.append(row["filter_status"].replace("_", " ") + " | " + row["filter_reason"])
        lines.append(" | ".join(parts))
    summary = payload["summary"]
    lines.append(f"{summary['alive']} alive, {summary['dead']} gone, {summary['unknown']} unknown. "
                 f"{summary['youtube_lookups']} YouTube lookups.")
    return "\n".join(lines)


def shelves_check(ns):
    """Usage errors for shelf options, before the backend or storage loads."""
    import shelf_router
    if ns.command == "capture" and ns.shelf is not None and not shelf_router.clean_shelf_name(ns.shelf):
        raise UsageError(f"--shelf must be {shelf_router.SHELF_NAME_RULE}")
    if ns.command != "shelves":
        return
    if ns.shelves_command == "tidy" and not 1 <= ns.limit <= 5000:
        raise UsageError("--limit must be from 1 to 5000")
    if ns.shelves_command == "move":
        if not shelf_router.clean_shelf_name(ns.shelf):
            raise UsageError(f"the shelf name must be {shelf_router.SHELF_NAME_RULE}")
        if len(ns.ids) > shelf_router.MAX_MOVES:
            raise UsageError(f"move at most {shelf_router.MAX_MOVES} items at a time")


SHELF_BODY_BYTES = 56 * 1024  # the helper refuses a body over 64 KB


def _helper_post(server, path, body, *, timeout=60):
    """Post to the authenticated resident helper after checking its identity."""
    import urllib.error
    import urllib.request
    request = urllib.request.Request(
        f"http://{server.HOST}:{server.PORT}{path}", data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Content-Type": "application/json", "X-Uoink-Token": server._current_token()},
        method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except ValueError:
            payload = None
        return payload if isinstance(payload, dict) else {"ok": False, "error": f"helper returned HTTP {exc.code}"}


_helper_shelves = _helper_post


def queue_command(ns, server):
    import capture_queue
    import shelf_router
    if not 1 <= ns.limit <= 1000:
        raise UsageError("--limit must be from 1 to 1000")
    action = getattr(ns, "queue_action", None)
    if action == "add":
        shelf = shelf_router.clean_shelf_name(ns.shelf) if ns.shelf is not None else None
        if ns.shelf is not None and not shelf:
            raise UsageError(f"--shelf must be {shelf_router.SHELF_NAME_RULE}")
        try:
            options = _video_args(ns)
            return capture_queue.add(server, link_inputs(ns), shelf, options.pop("detail", None), ns.priority,
                                     **options)
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                return {"ok": False, "code": "busy", "error": "The library is busy. Try adding these links again."}
            raise
    if action == "status":
        snapshot = capture_queue.status(server, ns)
        active = capture_queue.jobs(server)
        snapshot["jobs"] = [dict(job, can_cancel=(job.get("can_cancel", True) is True and
                             job.get("phase") != "publishing" and job.get("state") != "publishing"))
                            for job in active.get("jobs", ())]
        return snapshot
    if action in ("cancel", "retry"):
        if getattr(ns, "job", None) is not None:
            if ns.targets or ns.every or not ns.job.strip():
                raise UsageError("choose one --job ID without queue rows or --all")
            return capture_queue.jobs(server, ns.job)
        if bool(ns.targets) == ns.every:
            raise UsageError("choose specific rows or the bulk option")
        return capture_queue.control(server._get_index(), action, ns.targets, every=ns.every)
    if action in ("clear", "pause", "resume"):
        return capture_queue.control(server._get_index(), action)
    if action == "run":
        return capture_queue.foreground(server)
    return capture_queue.status(server, ns)


def jobs_command(ns, server):
    import capture_queue
    return capture_queue.jobs(server, getattr(ns, "id", None))


def repair_caption_command(ns, server):
    import uoink_agent_runtime as runtime
    result = server.repair_rolling_captions(ns.id, dry_run=not ns.apply)
    # A previous invocation may have committed the repair and stopped before
    # notifying the resident helper. Repeating that notification is safe.
    if ns.apply and runtime.helper_running(server):
        try:
            queued = _helper_post(server, "/search/refresh-item", {"video_id": ns.id}, timeout=5)
        except (OSError, ValueError):
            queued = None
        if not isinstance(queued, dict) or not queued.get("ok"):
            result["note"] = "Restart Uoink to refresh semantic search for this item."
    return result


def _move_parts(moves):
    """Moves in parts that each fit under the helper's body cap."""
    part, size = [], 0
    for move in moves:
        n = len(json.dumps(move, ensure_ascii=False).encode("utf-8")) + 1
        if part and size + n > SHELF_BODY_BYTES:
            yield part
            part, size = [], 0
        part.append(move)
        size += n
    if part:
        yield part


def _helper_apply(server, moves, label, *, source=None):
    """One undoable move on the running helper, sent in parts."""
    total = {"ok": True, "moved": 0, "skipped": [], "moves": [], "batch_id": None}
    for part in _move_parts(moves):
        body = {"moves": part, "label": label, **({"source": source} if source else {}),
                **({"append_to": total["batch_id"]} if total["batch_id"] else {})}
        result = _helper_shelves(server, "/library/shelves/apply", body)
        if not result.get("ok"):
            # What moved stays moved and can be undone; say what did not.
            return {**total, **result, "moved": total["moved"], "batch_id": total["batch_id"],
                    "not_moved": len(moves) - total["moved"] - len(total["skipped"])}
        total["batch_id"] = result.get("batch_id") or total["batch_id"]
        total["moved"] += int(result.get("moved") or 0)
        total["skipped"] += result.get("skipped") or []
        total["moves"] += result.get("moves") or []
        if result.get("files_not_updated"):
            total.setdefault("files_not_updated", []).extend(result["files_not_updated"])
    return total


def shelves_command(ns, server):
    """Tidy Uncategorized through the same helpers as the dashboard. When
    Uoink is running, moves and undo go to it, so its library stays current
    and one process writes the move log; otherwise they run here, under the
    same cross-process lock."""
    import shelf_router
    import uoink_agent_runtime as runtime
    remote = ns.shelves_command != "tidy" and runtime.helper_running(server)
    try:
        return _shelves_run(ns, server, shelf_router, remote)
    except OSError:
        if not remote:
            raise
        # The helper stopped answering: do it here instead.
        return _shelves_run(ns, server, shelf_router, False)


def _shelves_run(ns, server, shelf_router, remote):
    if ns.shelves_command == "tidy":
        return server._shelf_proposals(limit=ns.limit)
    if ns.shelves_command == "undo":
        if remote:
            return _helper_shelves(server, "/library/shelves/undo",
                                   {"batch_id": ns.batch_id} if ns.batch_id else {})
        return server._shelf_undo(ns.batch_id)
    if ns.shelves_command == "move":
        shelf = shelf_router.clean_shelf_name(ns.shelf)
        ids = list(dict.fromkeys(ns.ids))
        if remote:
            return _helper_apply(server, [{"video_id": item, "shelf": shelf} for item in ids], "Move")
        return server._reshelve([(item, shelf) for item in ids], label="Move")
    proposals = server._shelf_proposals(limit=shelf_router.MAX_MOVES)
    wanted = shelf_router.shelf_key(" ".join(ns.shelf.split()))
    group = next((g for g in proposals.get("groups") or [] if shelf_router.shelf_key(g["shelf"]) == wanted), None)
    if group is None:
        return {"ok": False, "error": f"No proposed group is called {ns.shelf}. "
                                      "Run 'uoink shelves tidy --text' to see the groups."}
    ids = [item["video_id"] for item in group["items"]]
    if ns.only:
        missing = [item for item in ns.only if item not in ids]
        if missing:
            return {"ok": False, "error": "Not in that group: " + ", ".join(missing)}
        ids = [item for item in ids if item in set(ns.only)]
    fallback = proposals.get("fallback") or "Uncategorized"
    if remote:
        return _helper_apply(server, [{"video_id": item, "shelf": group["shelf"], "from": fallback} for item in ids],
                             "Tidy", source="tidy")
    return server._reshelve([(item, group["shelf"]) for item in ids], label="Tidy",
                            expect={item: fallback for item in ids}, skip_by_hand=True)


def shelves_text(payload):
    def label(value):
        return terminal_label(value)[:240]
    if "groups" in payload:
        moving = sum(group["count"] for group in payload["groups"])
        lines = [f"Uncategorized: {payload['total']} saves. {moving} have a proposed shelf, "
                 f"{payload['stays']} stay where they are."]
        if payload.get("more"):
            lines.append("There are more saves on Uncategorized; run tidy again after moving these.")
        for group in payload["groups"]:
            lines.append(f"\n{label(group['shelf'])} ({'new shelf, ' if group['new'] else ''}{group['count']})")
            for item in group["items"][:5]:
                lines.append(f"  {label(item.get('title') or item['video_id'])} [{label(item['video_id'])}]"
                             f"\n    {label(item.get('reason') or '')}")
            if group["count"] > 5:
                lines.append(f"  and {group['count'] - 5} more")
        if payload["groups"]:
            lines.append(f'\nMove a group: uoink shelves apply "{label(payload["groups"][0]["shelf"])}"')
        return "\n".join(lines)
    if "moved" in payload:
        text = f"Moved {payload['moved']} {'save' if payload['moved'] == 1 else 'saves'}."
        if payload.get("skipped"):
            text += f" Left {len(payload['skipped'])} as they were."
        if payload.get("batch_id"):
            text += f"\nUndo: uoink shelves undo {label(payload['batch_id'])}"
        return text
    text = f"Put back {payload['restored']} {'save' if payload['restored'] == 1 else 'saves'}."
    if payload.get("skipped"):
        text += f" {len(payload['skipped'])} moved again since, or are gone, so they stay."
    return text


def error_text(payload):
    # A site chooses its own HTTP status text, and that ends up in some errors.
    return "\n".join(map(terminal_label, _error_text(payload).split("\n")))


def _error_text(payload):
    error = payload.get("error", "operation failed")
    if isinstance(error, dict):
        details = error.get("details")
        reason = details.get("reason") if isinstance(details, dict) else None
        extra = f" ({str(reason).replace('_', ' ')})" if reason else ""
        message = error.get("message")
        return f"{error.get('code', 'error')}: {message if isinstance(message, str) else 'operation failed'}{extra}"
    if payload.get("code") == "unknown_tool":
        return "No tool has that name. Run 'uoink tools --text' to see the names."
    return str(error)


def research_action(ns):
    """Reserve command tokens; a quoted multiword question remains a question."""
    import re
    import research
    words = ns.words
    filters = _youtube_filters(ns)
    action, value = "question", " ".join(words)
    if words[0] == "list":
        if len(words) != 1:
            raise UsageError("research list takes no run_id or question; quote a multiword question")
        action, value = "list", None
    elif words[0] in {"status", "publish", "open"}:
        if len(words) != 2 or not re.fullmatch(research.RUN_ID_PATTERN, words[1]):
            raise UsageError(f"research {words[0]}: invalid or missing run_id; quote a multiword question")
        action, value = words
    if action != "question":
        if filters:
            raise UsageError("YouTube filters require a research question")
        for flag, attr in (("--sources", "sources"), ("--max", "max_sources"),
                           ("--asr-minutes", "asr_minutes"), ("--since", "since"),
                           ("--yes", "yes"), ("--no-wait", "no_wait"), ("--wait-minutes", "wait_minutes"),
                           ("--sort", "sort")):
            if getattr(ns, attr) is not None and getattr(ns, attr) is not False:
                raise UsageError(f"{flag} requires a research question")
    if ns.claims is not None and action != "publish":
        raise UsageError("--claims requires research publish and a valid run_id")
    if action == "publish" and ns.claims is None:
        raise UsageError("research publish requires --claims claims.json")
    return action, value


def terminal_label(value):
    # Escape controls, not ordinary quotes or backslashes in saved text.
    return "".join(char if char.isprintable() else json.dumps(char, ensure_ascii=True)[1:-1]
                   for char in str(value))


def terminal_json(payload):
    # json.dumps escapes ESC but not DEL, the C1 controls or the marks that reorder text.
    return re.sub("[\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]", lambda match: f"\\u{ord(match[0]):04x}",
                  json.dumps(payload, ensure_ascii=False, allow_nan=False))


def text_timestamp(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return ""
    minutes, seconds = divmod(int(value), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def text_excerpt(value, limit=140, *, truncated=False):
    text = terminal_label(" ".join(str(value).split()))
    if len(text) > limit:
        text = text[:limit - 1].rsplit(" ", 1)[0].rstrip()
        truncated = True
    return text.rstrip("\u2026") + "\u2026" if truncated else text


def text_library_row(row, index):
    # The frozen recent envelope omits kind, channel and video_id. Enrich a
    # display-only copy from the local index; never change the tool result.
    if index is None:
        return row
    try:
        identity = row.get("item_id") or row.get("video_id")
        item = (index.get_yoink(identity) if identity else
                index.get_by_slug(row["slug"]) if row.get("slug") else None)
    except (OSError, sqlite3.Error):
        return row
    if item and not item.get("deleted_at"):
        import podcasts
        return podcasts.repair_corpus_titles(index, [{**item, **row}])[0]
    return row


def text_kind(row):
    kind = row.get("source_type") or row.get("kind") or row.get("platform")
    if not kind:
        identity = row.get("item_id") or row.get("video_id") or ""
        kind = next((kind for prefix, kind in (("note_", "note"), ("page_", "article"),
                    ("ep_", "podcast"), ("episode_", "podcast")) if identity.startswith(prefix)), "item")
    return {"page": "article", "x_article": "article", "youtube": "video",
            "youtube_video": "video", "short_video": "video", "x_video": "video",
            "x_thread": "thread", "reddit_thread": "thread", "hn_thread": "thread"}.get(kind, kind)


def text_source(row):
    source = row.get("channel") or row.get("author")
    if not source:
        from urllib.parse import urlsplit
        try:
            source = urlsplit(row.get("source_link") or row.get("source_url") or row.get("url") or "").hostname
        except ValueError:
            pass
    return source or ("local" if text_kind(row) == "note" else "source unknown")


def text_quote(row):
    passage, preview = row.get("passage"), row.get("preview")
    quote, truncated = "", False
    if row.get("passage_verified") is True:
        quote = passage.get("text", "") if isinstance(passage, dict) else passage or ""
        if not quote and isinstance(preview, dict):
            quote, truncated = preview.get("text", ""), preview.get("truncated", False)
    if not quote and row.get("quote_verified") is True:
        quote = row.get("quote", "")
    return text_excerpt(quote, truncated=truncated) if isinstance(quote, str) and quote.strip() else ""


def research_candidate_text(rank, candidate, *, explain=False):
    duration = text_timestamp(candidate.get("duration_s")) or "duration unknown"
    estimate = candidate.get("est_capture") or "unknown"
    if candidate.get("in_library"):
        status = "saved in library"
    elif candidate.get("has_captions") is True or estimate == "captions":
        status = "captions available"
    else:
        status = "no captions" if candidate.get("has_captions") is False else "captions unknown"
        if estimate != "unknown":
            status += "; " + estimate
    score = candidate.get("outlier_score")
    if isinstance(score, (int, float)) and not isinstance(score, bool) and math.isfinite(score):
        status += f"; outlier {score:,.2f}"
    line = (f"{rank}. {terminal_label(candidate.get('title') or 'Untitled')} | "
            f"{terminal_label(candidate.get('channel') or 'source unknown')} | {duration} | "
            f"{terminal_label(status)}")
    reasons = candidate.get("why_ranked", [])
    if explain:
        why = "; ".join(reasons)
    else:
        parts = []
        for reason in reasons:
            name, sep, value = reason.rpartition(":")
            try:
                score = round(float(value), 2)
            except ValueError:
                continue
            if sep and math.isfinite(score) and score:
                parts.append(f"{name.strip()}: {score:+.2f}")
        why = "; ".join(parts)
    return line + (f"\n   Why: {terminal_label(why)}" if why else "")


def research_progress(status):
    counts = status.get("counts", {})
    partial = status.get("partial_count") or 0
    return (f"{status.get('ready_count', 0)} ready; "
            + (f"{partial} partial (captions stop early); " if partial else "")
            + f"{counts.get('queued', 0)} queued; "
            f"{counts.get('capturing', 0) + counts.get('asr_running', 0)} capturing; "
            f"{counts.get('failed', 0)} failed. "
            f"ASR budget left: {status.get('asr_minutes_left', 0)} min.")


def _research_picks(run_id, rows, scope):
    """Give a resumed run exactly the same download permissions as --yes."""
    saved = [row["key"] for row in rows if row.get("in_library")]
    picks = {"run_id": run_id}
    if saved or scope.get("sort") == "outlier":
        # Per-item permissions and locally sorted previews require fixed keys.
        picks["keys"] = [row["key"] for row in rows]
    else:
        picks["top"] = len(rows)
    if scope["source_kinds"] == ["library"] or len(saved) == len(rows):
        picks["saved_only"] = True
    elif saved:
        picks["saved_keys"] = saved
    return picks


def _research_resume_command(picks, *, windows):
    # Windows PowerShell strips quotes in JSON passed through a .cmd file.
    # Pipe ASCII to the CLI instead. No candidate text reaches cmd.exe.
    call = "uoink call research_capture"
    if windows and "keys" in picks:
        body = json.dumps(picks, separators=(",", ":")).replace("'", r"\u0027")
        return f"echo '{body}' | {call} --args-file -"
    # Keep each JSON array inside a single-quoted argument in POSIX shells.
    args = []
    for key, value in picks.items():
        if isinstance(value, list):
            array = json.dumps(value, separators=(",", ":")).replace("'", r"\u0027")
            args.append(f"'{key}={array}'")
        elif key == "run_id":
            args.append(f"run_id={value}")
        else:
            args.append(f"{key}={json.dumps(value)}")
    return " ".join([call, *args])


def research_command(ns, server, *, call_tool=None, sleep=None, clock=None,
                     stdin=None, progress=None, opener=None):
    """Orchestrate existing tools; injectable I/O keeps the workflow offline-testable."""
    import research
    import uoink_agent_runtime as runtime
    if call_tool is None:
        import capture_queue
        def call_tool(name, args):
            active = getattr(capture_queue.local, "capture", None)
            if active and active.get("cancel_event") and active["cancel_event"].is_set():
                return {"ok": False, "error": "Research stopped.", "code": "cancelled"}
            return runtime.call_tool(name, args, server)
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    stdin = sys.stdin if stdin is None else stdin
    progress = progress or (lambda text: print(text, file=sys.stderr, flush=True))
    action, value = research_action(ns)
    if action == "list":
        return research.recent_runs(server.DATA_ROOT)
    if action == "status":
        return call_tool("research_status", {"run_id": value})
    if action == "publish":
        try:
            draft = strict_json(ns.claims.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise UsageError(f"cannot read claims JSON: {exc}") from exc
        if not isinstance(draft, dict) or "run_id" in draft:
            raise UsageError("claims file must be a publish payload object without run_id")
        payload = {**draft, "run_id": value}
        research.normalize_publish(payload)
        return call_tool("research_publish", payload)
    if action == "open":
        path = research.report_file(server.DATA_ROOT, value)
        if opener is None:
            import webbrowser
            opener = webbrowser.open
        opened = opener(path.as_uri())
        if opened is False:
            return {"ok": False, "error": "Could not open the report in the default browser.", "path": str(path)}
        return {"ok": True, "run_id": value, "path": str(path)}

    wait_minutes = 30 if ns.wait_minutes is None else ns.wait_minutes
    if not math.isfinite(wait_minutes) or wait_minutes < 0:
        raise UsageError("--wait-minutes must be a finite number of 0 or more")
    scope = {"question": value, "max_sources": 12 if ns.max_sources is None else ns.max_sources,
             "max_asr_minutes": 120 if ns.asr_minutes is None else ns.asr_minutes}
    if ns.sources is not None:
        scope["source_kinds"] = [kind.strip() for kind in ns.sources.split(",")]
    if ns.since is not None:
        scope["since"] = ns.since
    if getattr(ns, "sort", None) == "outlier":
        scope["sort"] = "outlier"
    scope.update(_youtube_filters(ns))
    scope = research.normalize_scope(scope)
    start = call_tool("research_start", scope)
    if start.get("ok") is not True:
        return start
    run_id = research.validate_run_id(start["run_id"])
    needs_consent = start.get("needs_consent", [])
    consent_help = ""
    if needs_consent:
        consent_help = ("Network sources need consent: " + ", ".join(needs_consent) + ". "
                        'Enable them in Settings or POST /settings {"research_network_sources": '
                        + json.dumps(needs_consent) + "} (include any sources you already enabled).")
        progress(consent_help)
    discovery = call_tool("research_discover", {"run_id": run_id,
                          "queries": research.heuristic_queries(scope["question"])})
    if discovery.get("ok") is not True:
        return {**discovery, "run_id": run_id}
    candidates = discovery.get("candidates", [])
    by_outlier = getattr(ns, "sort", None) == "outlier"
    if by_outlier:
        # Older backends and injected adapters may return unsorted results.
        # Keep relevance ties stable and unknown scores last.
        candidates = sorted(candidates, key=lambda c: (c.get("outlier_score") is None,
                                                       -(c.get("outlier_score") or 0)))
        discovery = {**discovery, "candidates": candidates}
    counts = discovery.get("filter_counts")
    if counts:
        progress(f"Before limits, {counts['match']} matched the YouTube filters, {counts['no_match']} did not "
                 f"and {counts['unknown']} unknown results lacked counts or had an undefined ratio.")
    for rank, candidate in enumerate(candidates, 1):
        progress(research_candidate_text(rank, candidate, explain=ns.explain))
    for skipped in discovery.get("skipped", []):
        progress(terminal_label(f"Skipped {skipped.get('kind', '')}: {skipped.get('reason', '')}"))
    for error in discovery.get("errors", []):
        progress(terminal_label(f"Discovery {error.get('kind', '')}: {error.get('code', 'failed')}"))
    top = min(scope["max_sources"], len(candidates))
    result = {"ok": True, "run_id": run_id, "scope": scope, "discovery": discovery,
              "needs_consent": needs_consent, "consent_help": consent_help,
              "captured": False, "timed_out": False,
              "prompt": research.continuation_prompt(run_id, scope["question"])}
    if not top:
        result["next_step"] = "No candidates found. Enable sources in Settings or try more focused queries."
        if counts and not counts["match"]:
            result["next_step"] = "No confirmed YouTube matches. Try another query or adjust the filters."
        progress(result["next_step"])
        return result
    picks = _research_picks(run_id, candidates[:top], scope)
    confirmed = ns.yes
    if not confirmed and stdin.isatty():
        if picks.get("saved_only"):
            progress(f"Use saved transcripts for the top {top}? [y/N]")
        else:
            progress(f"Capture the top {top}? [y/N]")
        confirmed = stdin.readline().strip().casefold() in {"y", "yes"}
    if not confirmed:
        result["capture_args"] = picks
        command = _research_resume_command(picks, windows=sys.platform == "win32")
        result["next_step"] = (f"No capture started. Continue this run with: {command}. "
                               "Use --yes to capture without a TTY on a new run.")
        progress(result["next_step"])
        return result
    capture = call_tool("research_capture", picks)
    result["capture"] = capture
    if capture.get("ok") is not True:
        return {**result, "ok": False, "error": _error_text(capture)}
    result["captured"] = True
    saved_count = len(capture.get("already", []))
    if saved_count:
        progress(f"Using {saved_count} saved transcript{'s' if saved_count != 1 else ''}.")
    if capture.get("queued"):
        eta = capture.get("eta", {})
        progress(f"Capture queued. Estimated {eta.get('min_minutes', '?')}-{eta.get('max_minutes', '?')} min.")
    elif not saved_count:
        progress("No transcripts selected. Nothing queued.")
    if capture.get("message"):
        progress(terminal_label(capture["message"]))
    for skipped in capture.get("skipped", []):
        progress(terminal_label(f"Skipped {skipped.get('key', '')}: {skipped.get('reason', '')}"))
    if ns.no_wait:
        return result
    deadline = clock() + wait_minutes * 60
    while True:
        status = call_tool("research_status", {"run_id": run_id})
        result["status"] = status
        if status.get("ok") is not True:
            return {**result, "ok": False, "error": _error_text(status)}
        progress(research_progress(status))
        if status.get("done") is True:
            return result
        remaining = deadline - clock()
        if remaining <= 0:
            result.update(ok=False, timed_out=True, code="wait_timeout",
                          error=f"Capture wait timed out. Check progress with: uoink research status {run_id}")
            return result
        sleep(min(10, remaining))


def coverage_note(value):
    """The caption coverage note of a reply or row, for text output, or ''."""
    shown = value.get("caption_coverage") if isinstance(value, dict) else None
    return terminal_label(shown.get("note") or "") if isinstance(shown, dict) else ""


def text_item(payload, index):
    card = payload["card"]
    identity = payload["item_id"]
    lines = [terminal_label(card.get("title") or identity), "ID: " + terminal_label(identity)]
    if coverage_note(payload):
        lines.append("Note: " + coverage_note(payload))
    for name, value in (("Source", card.get("channel")), ("URL", card.get("url")),
                        ("Saved", card.get("yoinked_at")), ("Topic", card.get("topic"))):
        if value:
            lines.append(f"{name}: {terminal_label(value)}")
    for pin in payload.get("pins", []):
        lines.append(f"Pinned {text_timestamp(pin['seconds'])}  {terminal_label(pin['deep_link'])}")
        lines.extend(terminal_label(line["text"]) for line in pin["lines"])
    row = index.get_yoink(identity) if index is not None else None
    if row and not row.get("deleted_at"):
        with index.detached_snapshot() as db:
            shelves = db.execute(
                "SELECT n.name FROM item_shelves s JOIN shelf_nodes n USING(version_id,shelf_id) "
                "WHERE s.video_id=? AND n.retired=0 ORDER BY s.is_primary DESC, n.name", (identity,))
            lines.append("Shelf: " + (", ".join(terminal_label(r[0]) for r in shelves) or "Unshelved"))
        # 3.18.1: the original publish day and where the files are on disk.
        if row.get("published_day"):
            lines.append("Published: " + terminal_label(row["published_day"]))
        saved_file = row.get("corpus_path") or row.get("sidecar_path")
        if saved_file:
            lines.append("Folder: " + terminal_label(str(Path(saved_file).parent)))
        admission = payload.get("corpus_admission") or {}
        if admission.get("ok") and row.get("corpus_path"):
            import library_resources
            size = admission["total_bytes"]
            try:
                with Path(row["corpus_path"]).open("rb") as handle:
                    raw = handle.read(size + 1)
                if len(raw) == size and hashlib.sha256(raw).hexdigest() == admission["corpus_revision"]:
                    reader = library_resources.LibraryReader(index, data_root=index._path.parent)
                    body, _ = reader._redact(raw.decode("utf-8-sig"), row)
                    lines.extend(["", *(terminal_label(line) for line in body.splitlines())])
                    return "\n".join(lines)
            except (OSError, UnicodeError):
                pass
    lines.append("Full saved text unavailable.")
    for excerpt in card.get("excerpts") or []:
        timecode = text_timestamp(excerpt.get("start"))
        lines.append((timecode + " " if timecode else "") + terminal_label(excerpt.get("text") or ""))
    return "\n".join(lines)


def human(payload, *, index=None):
    if payload.get("export"):
        if payload.get("layout") == "batches":
            count = payload["batch_count"]
            extra = []
            if "cue_count" in payload:
                extra.append(f"{payload['cue_count']} transcript lines.")
            if "comment_count" in payload:
                extra.append(f"{payload['comment_count']} saved comments ({payload['comments_skipped']} skipped).")
            return "\n".join([f"Exported {payload['exported_count']} items to {terminal_label(payload['output'])}",
                              f"{count} {'batch' if count == 1 else 'batches'}, {payload['text_file_count']} text files, "
                              f"{payload['skipped_count']} items skipped.", *extra,
                              "Read INDEX.md for the folders and index.json for coverage."])
        cues = (f"{payload['cue_count']} transcript lines in cues.jsonl. " if "cues_file" in payload else "")
        comments = (f"{payload['comment_count']} saved comments in comments.jsonl "
                    f"({payload['comments_skipped']} skipped). " if "comments_file" in payload else "")
        return (f"Exported {payload['exported_count']} items to {terminal_label(payload['output'])}\n"
                f"{len(payload['files'])} text files; {payload['skipped_count']} skipped. "
                f"{cues}{comments}Read INDEX.md for sources and limitations.")
    if payload.get("audit"):
        lines = []
        coverage = payload.get("coverage")
        if coverage is not None:
            lines.append(f"IDs listed for {coverage['matched']} of {payload['total']} saved items | "
                         f"{coverage['missing']} missing | {coverage['outside']} outside this selection")
            if not payload["total"]:
                lines.append("No saved items match this selection.")
        for shelf in payload["shelves"]:
            states = shelf["completeness"]
            size = str(shelf["size_bytes"]) + " bytes"
            if not shelf["size_complete"]:
                size = "at least " + size + " (some files could not be measured)"
            lines.append(f"{terminal_label(shelf['shelf'])} | {shelf['total']} items | "
                         f"{shelf['with_words']} with words | {size} | "
                         f"{states['partial']} partial, {states['empty']} empty, {states['unknown']} unknown")
            if coverage is not None:
                lines[-1] += f" | {shelf['matched']} listed, {shelf['missing']} missing"
        if coverage and coverage["missing"]:
            lines.append("Missing IDs")
            lines.extend(terminal_label(key) for key in coverage["missing_ids"][:20])
            if coverage["missing"] > 20:
                lines.append("See coverage.missing_ids in JSON for the full list.")
        if "duplicate_items" in payload:
            lines.append(f"Duplicate links: {payload['duplicate_items']} extra items")
        return "\n".join(lines) or "No saved items."
    if "state_counts" in payload:
        lines = [" | ".join(f"{n} {key}" for key, n in payload["state_counts"].items())]
        if payload["paused_reason"]:
            lines.append("Paused: " + payload["paused_reason"].replace("_", " "))
        if payload["running"]:
            r = payload["running"]
            lines.append(f"Running for {r['elapsed_seconds']}s: {terminal_label(r['url'])}")
        if payload["next"]:
            r = payload["next"]
            lines.append(f"Next at {r['starts_at']}: {terminal_label(r['url'])}")
        if "jobs" in payload:
            lines.append(f"Estimated time to the last start at the current pace  {payload['eta_seconds']}s")
            lines.append(f"Active jobs on this computer  {len(payload['jobs'])}")
            for job in payload["jobs"]:
                state = "saving" if job.get("phase") == "publishing" else job.get("phase") or "working"
                label = job.get("source_url") or job.get("title") or job["kind"]
                suffix = "  (cannot cancel)" if not job["can_cancel"] else ""
                lines.append(f"{terminal_label(job['id'])}  {terminal_label(state)}  {terminal_label(label)}{suffix}")
        else:
            lines.append(f"Estimated time at the current pace: {payload['eta_seconds']}s")
        lines.extend(f"#{r['pending_id']} {r.get('queue_state', r['status'])} {terminal_label(r['url'])} "
                     f"{terminal_label(r.get('last_error') or '')}".rstrip() for r in payload["queue"])
        return "\n".join(lines)
    if "results" in payload and "helper_running" in payload:
        lines = [f"{r['status']} {terminal_label(r['url'])}" + (f" ({r['code']})" if r.get("code") else "")
                 for r in payload["results"]]
        lines.append(", ".join(f"{n} {k}" for k, n in payload["summary"].items()))
        if payload.get("message"):
            lines.append(payload["message"])
        return "\n".join(lines)
    if "jobs" in payload and isinstance(payload["jobs"], list) and all("elapsed_seconds" in r for r in payload["jobs"]):
        return "\n".join(f"{r['id']} {r['kind']} {str(r['elapsed_seconds']) + 's' if r['elapsed_seconds'] is not None else 'queued'} {terminal_label(r.get('phase') or '')} "
                         f"{terminal_label(r.get('source_url') or r.get('title') or '')}"
                         for r in payload["jobs"]) or "No jobs are running."
    if payload.get("action") in ("pause", "resume", "clear", "retry", "cancel"):
        return {"pause": "Queue paused.", "resume": "Queue resumed."}.get(payload["action"],
                f"{payload['action'].capitalize()}: {payload['changed']} rows.")
    if "results" in payload and "by_shelf" in (payload.get("summary") or {}):
        lines = []
        for result in payload["results"]:
            if result["saved"]:
                item = result["items"][0]
                lines.append("saved | {} | {} [{}]".format(*(terminal_label(item[k] or "") for k in
                                                             ("shelf", "title", "item_id")))
                             + (" | " + terminal_label(item["caption_coverage"]["note"])
                                if item.get("caption_coverage") else ""))
            else:
                lines.append("not saved | " + terminal_label(result["url"]))
        return "\n".join(lines)
    if "results" in payload and "youtube_lookups" in (payload.get("summary") or {}):
        return check_text(payload)
    if set(payload) == {"ok", "total", "shelves"}:
        return "\n".join(f"{row['count']} | {terminal_label(row['shelf'])}" for row in payload["shelves"])
    if "removed_words" in payload and payload.get("ok"):
        action = "Found" if payload["dry_run"] else "Removed"
        message = f"{action} {payload['removed_words']} repeated caption words."
        if not payload["dry_run"]:
            message += "\nOriginal transcript saved in " + terminal_label(payload["original_sidecar"])
        if payload.get("note"):
            message += "\n" + terminal_label(payload["note"])
        return message
    if "prompt" in payload and "run_id" in payload:
        lines = [f"Research run: {payload['run_id']}"]
        if payload.get("status"):
            lines.append(research_progress(payload["status"]))
        for key in ("error", "next_step"):
            if payload.get(key):
                lines.append(terminal_label(payload[key]))
        if payload.get("ok") is True or payload.get("captured"):
            lines.extend(["Paste this prompt into your agent:", payload["prompt"]])
        return "\n\n".join(lines)
    if payload.get("ok") is not True:
        return error_text(payload)
    if "half_capture_count" in payload and "progress" in payload:
        return backfill_text(payload)
    if "review_summary" in payload:
        return payload["review_summary"]
    if payload.get("contract") == "uoink.cues.read":
        return cues_text(payload)
    if ("groups" in payload and "stays" in payload) or "restored" in payload or (
            "moved" in payload and "undo" in payload):
        return shelves_text(payload)
    if "tools" in payload:
        return "\n".join(f"{tool['name']}: {tool['description']}" for tool in payload["tools"])
    if "data_dir" in payload:
        pause = payload.get("youtube_bot_check")
        retry = (f"\nYouTube asked for a bot check. Uoink will try again at {terminal_label(pause['until'])}."
                 if pause else "")
        pacer = payload.get("youtube_pacer")
        if pacer:
            retry += f"\nYouTube gap: {pacer['gap_seconds']:g}s ({pacer['reason']})."
            if pacer["next_allowed_at"] > time.time():
                retry += " Next allowed at " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(pacer["next_allowed_at"])) + "."
        if payload.get("output_writable"):
            retry += f"\nOutput folder is writable: {terminal_label(payload['output_dir'])}"
        return (f"Uoink {payload['version']}\nData: {payload['data_dir']}\n"
                f"Helper: {'running' if payload['helper_running'] else 'not running (open Uoink to start it)'}\n"
                f"Tools: {payload['tool_counts']['full']} full, {payload['tool_counts']['core']} core{retry}")
    def label(value):
        return terminal_label(value)[:240]
    if payload.get("partial") is True and payload.get("code") == "video_failed":
        video = payload["video"]
        cause = error_text(video) if video.get("error") else video["code"]
        return f"{terminal_label(payload['partial_reason'])} {label(cause)}"
    def capture_limits(value):
        evidence = value.get("x_capture") if isinstance(value, dict) else None
        if not isinstance(evidence, dict):
            return ""
        from uoink_core.x_evidence import summary_lines
        return "\n" + "\n".join(label(line) for line in summary_lines(evidence))
    if "clients" in payload:
        return "\n".join(payload["clients"])
    if "runs" in payload:
        return "\n".join(f"{r['run_id']}  {label(r['question'])}" for r in payload["runs"]) or "No research runs yet."
    if "verification" in payload and "report_html_path" in payload:
        stats = payload["verification"]["stats"]
        return (f"{stats['accepted']} accepted, {stats['flagged']} flagged, {stats['dropped']} dropped.\n"
                + "\n".join(label(payload[key]) for key in ("report_md_path", "report_html_path", "verification_path")))
    if "ready_count" in payload and "run_id" in payload:
        return research_progress(payload)
    if isinstance(payload.get("source"), dict) and "found" in payload:
        source = payload["source"]
        heading = label(source.get("label") or source.get("title") or "")
        title = label(source.get("title") or "")
        if title and title != heading:
            heading += f": {title}"
        lines = [heading, label(payload.get("message") or "")]
        if source.get("url"):
            lines.append(f"List: {label(source['url'])}")
        if payload.get("truncated"):
            lines.append("Staged the first 5000 items.")
        if source.get("credit"):
            lines.append(label(source["credit"]))
        if payload.get("next_offset") is not None:
            lines.append(f"Next batch: uoink import-list {label(source.get('url') or '')} "
                         f"--offset {payload['next_offset']}")
        return "\n".join(line for line in lines if line)
    if "hits" in payload or "yoinks" in payload:
        rows = payload.get("hits", payload.get("yoinks", []))
        if not rows:
            return ("No results. Try other words, or run 'uoink recent --text' to see what is saved."
                    if "hits" in payload else
                    "Nothing saved yet. Save a link with: uoink capture <url>")
        lines = [f"{len(rows)} {'result' if len(rows) == 1 else 'results'}"]
        for row in rows[:10]:
            row = text_library_row(row, index)
            identity = row.get("item_id") or row.get("video_id") or row.get("slug") or ""
            title, source = label(row.get("title") or identity), label(text_source(row))
            kind = label(text_kind(row))
            if "hits" in payload:
                start, end = text_timestamp(row.get("start")), text_timestamp(row.get("end"))
                timing = start + (f"\u2013{end}" if end and row["end"] >= row["start"] else "") if start else kind
                line = f"{title} | {source} | {timing}"
            else:
                date = label(str(row.get("yoinked_at") or "")[:10]) or "date unknown"
                line = f"{date} | {kind} | {title} | {source}"
            lines.append(line + (f" [{terminal_label(identity)}]" if identity else ""))
            if coverage_note(row):
                lines.append("  Note: " + coverage_note(row))
            if "hits" in payload:
                quote = text_quote(row)
                if quote:
                    lines.append(f'  "{quote}"')
                elif row.get("evidence_kind") == "discovery_hint":
                    preview = row.get("preview") or {}
                    if preview.get("text") and preview["text"] != row.get("title"):
                        lines.append("  " + text_excerpt(preview["text"], truncated=preview.get("truncated")))
        if len(rows) > 10:
            lines.append("More results in JSON output.")
        return "\n".join(lines)
    if isinstance(payload.get("card"), dict) and payload.get("item_id"):
        return text_item(payload, index) + capture_limits(payload["card"])
    if "corpus_md" in payload:
        return "\n".join([*(["Note: " + coverage_note(payload), ""] if coverage_note(payload) else []),
                          *(terminal_label(line) for line in payload["corpus_md"].splitlines())])
    def capture_video(value):
        # An X post saved from a link: its text is saved; this is its video.
        if not isinstance(value, dict):
            return ""
        if value.get("queued"):
            return f"\nVideo: queued in the retry queue (uoink queue shows #{label(value.get('pending_id'))})"
        if value.get("ok") is True:
            return "\nVideo: saved" + (f" in {label(value['folder'])}" if value.get("folder") else "")
        return "\nVideo: " + label(value.get("error") or "not saved")
    def other_videos(value):
        # An X post with two or more videos: each one after the first.
        if not isinstance(value, dict):
            return ""
        lines = [f"\nAlso saved: {label(row.get('title') or row.get('url'))} [{label(row.get('video_id') or '')}]"
                 for row in (value.get("saved") or [])[1:]]
        lines += [f"\nVideo: queued in the retry queue (uoink queue shows #{label(row.get('pending_id'))})"
                  for row in value.get("queued") or []]
        lines += [f"\nNot saved: {label(row.get('url'))}: {label(row.get('error') or 'no reason given')}"
                  for row in value.get("failed") or []]
        return "".join(lines) + (f"\nNote: {label(value['note'])}" if value.get("note") else "")
    if isinstance(payload.get("x_text"), dict) and payload.get("folder"):
        # An X post with a video: the video save answers, x_text is its text.
        text = payload["x_text"]
        return (f"Saved the video: {label(payload.get('title') or '')} in {label(payload['folder'])}"
                f"\nPost text: saved [{label(text.get('video_id') or '')}]"
                + other_videos(payload.get("x_videos")))
    if "video_id" in payload and "title" in payload:
        return (f"Saved: {label(payload['title'])} [{label(payload['video_id'])}]"
                + ("\nNote: " + coverage_note(payload) if coverage_note(payload) else "")
                + capture_video(payload.get("video"))
                + capture_limits(payload.get("metadata") or payload))
    if "path" in payload:
        return label(payload["path"])
    if "job_id" in payload:
        return f"Job: {label(payload['job_id'])}. Use get_job_status to check completion."
    return "\n".join(f"{terminal_label(k.replace('_', ' ').capitalize())}: "
                     + (terminal_label(v) if isinstance(v, str) else json.dumps(v, ensure_ascii=True))
                     for k, v in payload.items() if k != "ok") or "OK"


EXIT_SUCCESS, EXIT_FAILURE, EXIT_USAGE, EXIT_MISSING, EXIT_PENDING, EXIT_PARTIAL = range(6)
EXIT_CODES = {
    EXIT_SUCCESS: "Success", EXIT_FAILURE: "Failure", EXIT_USAGE: "Usage error",
    EXIT_MISSING: "Missing link", EXIT_PENDING: "Queued or retryable", EXIT_PARTIAL: "Partly saved",
}


def emit(payload, text=False, *, index=None):
    pending = ("item_id" in payload and not payload["item_id"] and
               (payload.get("queued") is True or payload.get("retryable") is True))
    if text and hasattr(sys.stdout, "reconfigure"):
        # A cp1252 console cannot print a title's music note; show ? instead of crashing.
        sys.stdout.reconfigure(errors="replace")
    print(human(payload, index=index) if text else terminal_json(payload))
    if payload.get("ok") is not True:
        if not text:
            print(error_text(payload), file=sys.stderr)
        return EXIT_PENDING if pending else EXIT_FAILURE
    if payload.get("partial") is True and (payload.get("x_videos") or {}).get("queued"):
        return EXIT_PENDING  # one video of an X post waits in the retry queue
    if payload.get("partial") is True and "item_id" in payload and payload.get("code") == "video_failed":
        return EXIT_PENDING if payload.get("retryable") else EXIT_PARTIAL
    return EXIT_PENDING if pending else EXIT_SUCCESS


def refuse_linked_path(path: Path):
    """Inspect without resolving links, including Windows junctions/reparse points."""
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            raise UsageError(f"skill destination contains a link or reparse point: {part}")


def install_skill(parent: Path, force=False):
    source = APP_DIR / "skills" / "uoink"
    destination = Path(os.path.abspath(parent.expanduser())) / "uoink"
    refuse_linked_path(destination)
    if destination == source.resolve() or destination in source.resolve().parents or source.resolve() in destination.parents:
        raise UsageError("skill destination must be separate from the source folder")
    if destination.exists() and not force:
        raise UsageError(f"{destination} already exists; pass --force to overwrite skill files")
    # Preflight the entire existing tree before writing anything. os.walk does
    # not follow symlinks; reject junctions before descending into them too.
    for directory, dirs, files in os.walk(destination, followlinks=False):
        for name in dirs + files:
            refuse_linked_path(Path(directory) / name)
    shutil.copytree(source, destination, dirs_exist_ok=force)
    return {"ok": True, "path": str(destination)}


# These finite backend workers may outlive a registry call in a persistent MCP
# session. A one-shot CLI must let them finish before its daemon threads exit.
CAPTURE_WORKERS = ("playlist-", "source-capture-", "comments-", "hook-type-",
                   "comment-intelligence-", "entity-extraction-")


def serve_mcp():
    """Run uoink_mcp.py's stdio server in this process, through its own main()."""
    # Importing uoink_mcp binds server.py logging to stderr. Never redirect
    # stdout here: the transport claims the real descriptor for JSON-RPC and
    # diverts stray prints to stderr for the rest of the session.
    import uoink_mcp
    uoink_mcp.main()
    return 0


def models_command(ns, server):
    """`uoink models`: the same catalog, checks and files as Settings and
    the helper's /asr/models routes. A download here runs in this terminal."""
    if ns.action == "list":
        payload = server.asr_models_payload()
        # This command reads local files and cannot see the helper's live worker.
        payload["engine"] = "The Uoink helper transcribes in a separate process that closes when idle."
        return payload
    if not ns.model:
        raise UsageError(f"name a model: uoink models {ns.action} <model>")
    if ns.action == "delete":
        return server.delete_asr_model(ns.model)[0]
    if ns.action == "use":
        return server.use_asr_model(ns.model)[0]
    import http.client
    asr_models = server.asr_models
    try:
        entry = asr_models.get(ns.model)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    shown = [0]

    def progress(done, total):
        step = max(1, total // 50)
        if done - shown[0] >= step or done == total:
            shown[0] = done
            print(f"Downloaded {done // 1_000_000} MB of {total // 1_000_000} MB", file=sys.stderr)

    print(f"Downloading {entry['id']} from huggingface.co ({asr_models.total_bytes(entry['id']) // 1_000_000} MB). "
          "Ctrl+C stops it; run the same command to resume.", file=sys.stderr)
    cancel = threading.Event()
    try:
        return asr_models.download(entry["id"], server.RELIABILITY_MODEL_ROOT, cancel_event=cancel,
                                   progress=progress)
    except KeyboardInterrupt:
        cancel.set()
        return {"ok": False, "model": entry["id"],
                "error": "Download stopped. Run the same command to resume it."}
    except (asr_models.DownloadBusy, asr_models.DownloadCancelled, http.client.HTTPException, OSError, ValueError) as exc:
        return {"ok": False, "model": entry["id"], "error": str(exc)}


def finish_call_work(existing_threads):
    while True:
        workers = [thread for thread in threading.enumerate()
                   if thread not in existing_threads
                   and thread.name.startswith(CAPTURE_WORKERS)]
        if not workers:
            return
        # A comments worker can create a hook or analysis worker before it
        # exits. Rescan after joining, so those descendants finish too.
        for thread in workers:
            thread.join()


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    mcp_session = False
    text_mode = False
    try:
        isolation.apply_from_process(raw)
        clean = isolation.strip_cli(raw)
        # Let serve forward all legacy flags without argparse interpreting them.
        if clean[:1] == ["serve"] and any(a in ("-h", "--help") for a in clean[1:]):
            parser().parse_args(["serve", "--help"])
        if not clean or clean[0] == "serve":
            forwarded = list(raw)
            if clean:
                del forwarded[forwarded.index("serve")]
            with redirect_stdout(sys.stderr):
                return backend().run_cli(forwarded)
        ns = parser().parse_args(clean)
        if ns.command is None:
            raise UsageError("choose a command. Run 'uoink --help' to see them")
        if ns.command == "mcp":
            mcp_session = True
            return serve_mcp()
        text_mode = getattr(ns, "text_output", False) and not (ns.command == "research" and ns.json)
        from uoink_core import study_cli
        if (ns.command in study_cli.COMMANDS or
                (ns.command in ("get", "search") and getattr(ns, "connected", False))):
            with redirect_stdout(sys.stderr):
                payload = study_cli.execute(ns, backend(), coverage_ids=_coverage_ids, usage=UsageError)
            if text_mode and payload.get("ok"):
                if hasattr(sys.stdout, "reconfigure"):
                    sys.stdout.reconfigure(errors="replace")
                for line in study_cli.describe(payload, text_timestamp):
                    print(terminal_label(line))
                status = EXIT_SUCCESS
            else:
                status = emit(payload, text_mode)
            return EXIT_MISSING if study_cli.check_needed(payload) else status
        if ns.command == "doctor":
            from uoink_core import doctor
            with redirect_stdout(sys.stderr):
                payload = doctor.run()
            if text_mode:
                print(doctor.format_text(payload))
                return doctor.exit_code(payload)
            return emit(payload)
        if ns.command == "serve":
            with redirect_stdout(sys.stderr):
                return backend().run_cli([*isolation.child_argv(), *ns.server_args])
        if ns.command == "connect":
            from uoink_connect import CLIENTS, client_spec, connect_recipe, deeplink, python_command
            if ns.manifest is not None and ns.client != "windows-odr":
                raise UsageError("--manifest requires windows-odr")
            if ns.yes and not ns.write:
                raise UsageError("--yes requires --write")
            if ns.write and (ns.list or ns.deeplink):
                raise UsageError("--write requires a client and cannot be combined with --list or --deeplink")
            if ns.list and ns.client:
                raise UsageError("choose a client or --list, not both")
            if ns.deeplink and (ns.list or ns.client not in ("cursor", "vscode")):
                raise UsageError("--deeplink requires cursor or vscode")
            if ns.list:
                return emit({"ok": True, "clients": list(CLIENTS)}, text_mode)
            if ns.client not in CLIENTS:
                raise UsageError("unknown or missing client; use uoink connect --list")
            spec = client_spec(ns.client)
            from uoink_connect import require_platform
            try:
                require_platform(ns.client)
            except ValueError as exc:
                raise UsageError(str(exc)) from exc
            python = python_command(APP_DIR)
            output_format = "install deeplink" if ns.deeplink else spec.format
            location = spec.location
            if ns.client == "claude-desktop" and sys.platform == "win32":
                from agent_config_writer import claude_desktop_paths, roaming_dir
                paths = claude_desktop_paths()
                if paths != [roaming_dir() / "Claude/claude_desktop_config.json"]:
                    location = "\nFile: ".join(str(path) for path in paths)
                    location += f"\nDefault location: {spec.location}"
            if ns.deeplink:
                evidence = "This link follows the editor's documented format. We haven't verified the install prompt."
            elif sys.platform == "win32" and ns.client in {"claude-desktop", "cursor"}:
                evidence = "We tested the stdio connection on Windows with this client."
            elif sys.platform == "win32" and ns.client in {"claude-code", "codex"}:
                evidence = "This client saved and listed a note over MCP on a clean Windows install."
            elif sys.platform == "darwin" and ns.client == "claude-code":
                evidence = "Claude Code passed Mac acceptance."
            else:
                evidence = "We haven't run this recipe end to end on this platform."
            print(f"File: {location}\nFormat: {output_format}. {evidence}", file=sys.stderr)
            verification = "yes" if spec.verified else "no: " + spec.reason
            print(f"Official docs verified: {verification}. Checked: {spec.checked}.", file=sys.stderr)
            print("Sources: " + ", ".join(spec.sources), file=sys.stderr)
            if spec.note:
                print(spec.note, file=sys.stderr)
            if spec.format == "yaml":
                print("JSON-form YAML 1.2; the entire output is a valid YAML document.", file=sys.stderr)
            if spec.format == "shell" and sys.platform == "win32":
                print("Run this command in PowerShell.", file=sys.stderr)
            if ns.deeplink:
                print(deeplink(ns.client, APP_DIR, python, isolation.child_argv(), ns.toolset))
                return 0
            try:
                return connect_recipe(ns.client, APP_DIR, python, isolation.child_argv(), ns.toolset,
                                      write=ns.write, yes=ns.yes, manifest=ns.manifest)
            except (ValueError, OSError) as exc:
                print(f"uoink: {exc}", file=sys.stderr)
                return 1
        if ns.command == "skill":
            if ns.skill_command == "path":
                print(APP_DIR / "skills" / "uoink")
                return 0
            return emit(install_skill(ns.to, ns.force), text_mode)
        if ns.command in ("pack", "export"):
            if not ns.shelf.strip():
                import shelf_router
                raise UsageError(f"--shelf must name a shelf: {shelf_router.SHELF_NAME_RULE}")
            import library_pack
            return emit(library_pack.pack_library(shelf=ns.shelf, output=ns.output,
                        token_budget=getattr(ns, "token_budget", 20000), flat=ns.command == "export",
                        comments=ns.comments, cues=ns.cues, audience_sample=ns.audience_sample,
                        batches=ns.batches, **({"skip_sponsors": True} if ns.skip_sponsors else {})), text_mode)
        if ns.command == "audit" or (ns.command == "shelves" and ns.shelves_command == "counts" and ns.size):
            import library_lookup
            shelf = getattr(ns, "shelf", None)
            if shelf is not None and not shelf.strip():
                import shelf_router
                raise UsageError(f"--shelf must name a shelf: {shelf_router.SHELF_NAME_RULE}")
            files = getattr(ns, "covered_by", None)
            payload = library_lookup.audit_library(shelf=shelf, videos_only=getattr(ns, "videos_only", False),
                                                   covered_by=_coverage_ids(files) if files else None)
            if files and payload.get("ok"):
                status = emit(payload, text_mode)
                return EXIT_MISSING if not payload["total"] or payload["coverage"]["missing"] else status
            if ns.command == "shelves" and payload.get("ok"):
                payload = {key: value for key, value in payload.items()
                           if key not in ("items", "duplicates", "duplicate_items", "shelf")}
            return emit(payload, text_mode)
        if ns.command == "has" or (ns.command == "shelves" and ns.shelves_command == "counts"):
            payload = lookup_command(ns)
            status = emit(payload, text_mode)
            return EXIT_MISSING if payload.get("summary", {}).get("missing") else status
        if ns.command == "check":
            payload = check_command(ns)
            status = emit(payload, text_mode)
            return check_exit(payload, ns.fail_on_dead) if status == EXIT_SUCCESS else status
        import uoink_mcp_tools as registry
        if ns.command == "tools":
            items = []
            for name in registry.stdio_tool_names(ns.toolset):
                spec = registry.TOOL_REGISTRY[name]
                item = {"name": name, "description": " ".join(spec.description.split())}
                if ns.json:
                    item["inputSchema"] = registry.client_input_schema(spec.input_schema, name)
                items.append(item)
            return emit({"ok": True, "tools": items}, text_mode)
        # Parse generic inputs before importing the backend or touching storage.
        call_args = arguments(ns) if ns.command == "call" else None
        if ns.command == "call" and ns.tool == "uoink_has":
            # Importing the backend opens server.log next to the index.
            with redirect_stdout(sys.stderr):
                payload = registry.call_tool(ns.tool, call_args)
            return emit(payload, text_mode)
        if ns.command == "research":
            research_action(ns)
        shelves_check(ns)
        with redirect_stdout(sys.stderr):
            server = backend()
            import uoink_agent_runtime as runtime
            if ns.command == "repair-captions":
                payload = repair_caption_command(ns, server)
            elif ns.command == "research":
                action, question = research_action(ns)
                if action == "question" and hasattr(server, "_get_youtube_pacer"):
                    import capture_queue
                    with capture_queue.tracked_job(server, question, "research", cli=True):
                        payload = research_command(ns, server)
                else:
                    payload = research_command(ns, server)
            elif ns.command == "cues":
                payload = cues_command(ns, server)
            elif ns.command == "tidy-transcripts":
                import transcript_review
                payload = transcript_review.tidy(server, apply=ns.apply, restore=ns.restore)
            elif ns.command == "shelves":
                payload = shelves_command(ns, server)
            elif ns.command == "models":
                payload = models_command(ns, server)
            elif ns.command == "status":
                payload = {"ok": True, "version": server.VERSION,
                           "data_dir": str(server.DATA_ROOT.resolve()),
                           "helper_running": runtime.helper_running(server),
                           "tool_counts": {mode: len(registry.stdio_tool_names(mode)) for mode in ("full", "core")}}
                if hasattr(server, "_get_youtube_pacer"):
                    payload["youtube_pacer"] = server._get_youtube_pacer().status()
                read_pause = getattr(server, "_resident_youtube_pause", None)
                if payload["helper_running"] and read_pause:
                    pause = read_pause()
                    if pause.get("until"):
                        payload["youtube_bot_check"] = pause
                if ns.check_output:
                    import capture_queue
                    payload.update(capture_queue.check_output(server))
                if sys.platform == "darwin" or sys.platform.startswith("linux"):
                    payload["capabilities"] = server._platform.platform_capabilities()
                if sys.platform.startswith("linux"):
                    payload["reliability_model"] = server._reliability_model_status()
            elif ns.command == "backfill":
                payload = backfill_command(ns, server)
            elif ns.command == "jobs":
                payload = jobs_command(ns, server)
            elif ns.command == "queue":
                payload = queue_command(ns, server)
            else:
                name, args = (ns.tool, call_args) if ns.command == "call" else friendly_call(ns, server)
                existing_threads = set(threading.enumerate())
                if (ns.command == "capture" or name in registry.SHELF_SAVE_TOOLS) and hasattr(server, "_get_youtube_pacer"):
                    import capture_queue
                    with capture_queue.tracked_job(server, args.get("url") or args.get("feed_url"), cli=True) as timing:
                        payload = capture_queue.call_cli_save(server, runtime.call_tool, name, args, timing)
                        if ns.command == "capture" and (timing["admitted"] or timing["waited"]):
                            payload["waited_seconds"] = round(timing["waited"], 3)
                        if timing["admitted"] and not timing["refused"] and payload.get("ok") and not payload.get("queued"):
                            server._get_youtube_pacer().clean_save()
                else:
                    payload = runtime.call_tool(name, args, server)
                if ns.command == "capture" and isinstance(payload, dict) and "requested_url" in payload:
                    payload["requested_url"] = ns.url  # the link as typed; the tool got its canonical form
                if name == "uoink_playlist" and payload.get("job_id") and hasattr(server, "_job_cancel_event"):
                    import capture_queue
                    jid = payload["job_id"]
                    capture_queue.watch_playlist_cancel(server, jid, server._job_cancel_event(jid))
                finish_call_work(existing_threads)
        display_index = None
        if text_mode and ("hits" in payload or "yoinks" in payload or "card" in payload):
            # Adding titles for display must not upgrade an older helper's library.
            try:
                display_index = getattr(server, "_get_existing_index", server._get_index)()
            except (OSError, sqlite3.Error):
                pass
        return emit(payload, text_mode, index=display_index)
    except UsageError as exc:
        print(f"uoink: {error_text({'error': exc})}", file=sys.stderr)
        return EXIT_USAGE
    except (OSError, ValueError, RuntimeError) as exc:
        if mcp_session:
            # Stdout is the JSON-RPC transport. Fail on stderr, as uoink_mcp.py does.
            raise
        return emit({"ok": False, "error": str(exc)}, text_mode)


if __name__ == "__main__":
    raise SystemExit(main())
