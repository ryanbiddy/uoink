"""Terminal access to the same research and transcript checks as the dashboard."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys


COMMANDS = ("coverage", "verify-script", "channels", "sponsors")


def register(command):
    review = command("coverage", help="find unused evidence and preview selected repairs")
    script = command("verify-script", help="compare quotes in a script or saved note with timed passages")
    for sub in (review, script):
        sub.add_argument("--shelf", action="append", help="restrict to a shelf, repeat to combine shelves")
        sub.add_argument("--videos-only", action="store_true", help="only read saved videos")
    basis = review.add_mutually_exclusive_group()
    basis.add_argument("--run-id", help="check a saved research run, including citations in its report")
    basis.add_argument("--covered-by", action="append", type=Path, metavar="FILE",
                       help="compare against IDs, YouTube links, export indexes or JSONL")
    review.add_argument("--include", action="append", metavar="ITEM",
                        help="preview reading a passage from a missed save, repeat for more")
    review.add_argument("--retry", action="append", type=int, metavar="ROW",
                        help="preview retrying a failed queue row, repeat for more")
    review.add_argument("--confirm", metavar="PREVIEW_ID",
                        help="repeat the preview command with its ID to read passages or retry captures")
    source = script.add_mutually_exclusive_group(required=True)
    source.add_argument("file", nargs="?", type=Path, metavar="FILE", help="UTF-8 script or - for stdin")
    source.add_argument("--note", metavar="ITEM", help="check a saved Uoink note by ID")
    channel = command("channels", help="compare saved videos of similar ages and inspect dated observations")
    channel.add_argument("action", choices=("snapshot", "report", "timeline", "refresh"),
                         help="only refresh contacts YouTube")
    channel.add_argument("--shelf", help="restrict to this shelf")
    channel.add_argument("--video", dest="video_id", help="a YouTube ID for timeline or refresh")
    channel.add_argument("--limit", type=int, help="most rows to process or show")
    channel.add_argument("--offset", type=int, help="continue at next_offset")
    channel.add_argument("--thumbnails", action="store_true",
                         help="during refresh also request a thumbnail from YouTube to detect changes")
    sponsors = command("sponsors", help="review sponsor reads in a saved transcript without editing the words")
    sponsors.add_argument("action", choices=("list", "suggest", "add", "delete", "count", "dismiss", "restore"))
    sponsors.add_argument("item_id", help="saved video or episode ID")
    sponsors.add_argument("--start", type=float, help="start time in seconds for a manual tag or chapter")
    sponsors.add_argument("--end", type=float, help="end time in seconds for a manual tag or chapter")
    sponsors.add_argument("--label", help="description for a new tag, or exact chapter title for dismiss")
    sponsors.add_argument("--skip-sponsors", action="store_true", help="count only lines outside the tags")


def _fields(ns, *names):
    return {key: getattr(ns, key) for key in names if getattr(ns, key, None) is not None}


def _draft(ns, server, usage):
    if ns.note is not None:
        from notes import saved_text
        return saved_text(server._get_existing_index(), ns.note, storage_root=server.DESKTOP_ROOT)
    try:
        if str(ns.file) == "-":
            content = sys.stdin.read(100002)
        else:
            with ns.file.open(encoding="utf-8-sig") as stream:
                content = stream.read(100002)
    except (OSError, UnicodeError):
        raise usage("choose a readable UTF-8 script file or - for stdin") from None
    content = content.removeprefix("\ufeff")
    if not content.strip() or len(content) > 100000:
        raise usage("provide a script of 1 to 100,000 characters")
    return content


def _connected(ns, server, usage):
    from uoink_core import storage
    from uoink_core.connected_store import Catalog, LinkError
    import library_lookup
    if getattr(ns, "slug", False):
        raise usage("use a saved item ID with --connected")
    if getattr(ns, "skip_sponsors", False):
        raise usage("--skip-sponsors needs local tags. Search this computer without --connected")
    root = server.DATA_ROOT
    try:
        cfg = json.loads(storage.read_checked_bytes(root, root / "connected" / "device.json", limit=8192))
        idx = server._get_existing_index()
        if not cfg or idx is None:
            raise FileNotFoundError()
        view = Catalog(idx, root, tuple(library_lookup.sidecar_roots(root)), cfg["device"])
    except (FileNotFoundError, KeyError, ValueError, TypeError, RecursionError):
        return {"ok": False, "code": "disabled", "error": "Set up the connected library in Settings first."}
    try:
        if ns.command == "search":
            result = view.search(ns.query, limit=ns.limit, offset=ns.offset, shelf=ns.shelf)
        else:
            result = view.read(ns.id)
        return dict(result, ok=True, connected=True)
    except LinkError as exc:
        return {"ok": False, "code": exc.code, "error": str(exc)}


def execute(ns, server, *, coverage_ids, usage):
    if ns.command in ("get", "search"):
        return _connected(ns, server, usage)
    if ns.command == "channels":
        from uoink_core import channel_history
        if ns.thumbnails and ns.action != "refresh":
            raise usage("--thumbnails is only available with channels refresh")
        if ns.video_id is not None and ns.action not in ("refresh", "timeline"):
            raise usage("--video is for timeline or refresh")
        if ns.action == "timeline" and not ns.video_id:
            raise usage("channels timeline needs --video ID")
        params = _fields(ns, "video_id", "offset", "limit", "shelf")
        if ns.thumbnails:
            params["thumbnails"] = True
        return channel_history.dispatch(ns.action, params, backend=server)
    if ns.command == "sponsors":
        from uoink_core import sponsor_reads
        if ns.action in ("add", "delete", "dismiss", "restore"):
            if ns.start is None or ns.end is None:
                raise usage(f"sponsors {ns.action} needs --start and --end in seconds")
        elif ns.start is not None or ns.end is not None:
            raise usage("use --start and --end only with sponsors add, delete, dismiss or restore")
        if ns.label is not None and ns.action not in ("add", "dismiss"):
            raise usage("--label is only available with sponsors add or dismiss")
        if ns.skip_sponsors and ns.action != "count":
            raise usage("use --skip-sponsors with sponsors count")
        params = _fields(ns, "item_id", "start", "end", "label")
        if ns.skip_sponsors:
            params["skip_sponsors"] = True
        return sponsor_reads.dispatch(ns.action, params, idx=server._get_index())
    from uoink_core import research_review
    params = {"videos_only": ns.videos_only}
    if ns.shelf:
        params["shelves"] = ns.shelf
    if ns.command == "verify-script":
        draft = _draft(ns, server, usage)
        if draft is None:
            return {"ok": False, "code": "note_unavailable", "error": "Choose an available saved note."}
        return research_review.dispatch("check", dict(params, text=draft))
    if ns.covered_by:
        params["covered_ids"] = sorted(coverage_ids(ns.covered_by))
    if ns.run_id is not None:
        params["run_id"] = ns.run_id
    if not ns.include and not ns.retry:
        if ns.confirm is not None:
            raise usage("repeat the preview's --include or --retry choices with --confirm")
        return research_review.dispatch("coverage", params)
    if len(ns.include or []) + len(ns.retry or []) > 100:
        raise usage("choose at most 100 items and queue rows at a time")
    params.update(item_ids=ns.include or [], pending_ids=ns.retry or [])
    if ns.confirm is None:
        return research_review.dispatch("preview", params)
    return research_review.dispatch("repair", dict(params, preview_id=ns.confirm, confirm=True))


def check_needed(payload):
    if not payload.get("ok"):
        return False
    if payload.get("partial") or payload.get("comparison_limited"):
        return True
    if "checks" in payload:
        return any(c["status"] != "exact" or c["flags"] for c in payload["checks"])
    if "basis" in payload:
        counts = payload["counts"]
        return (not payload["total"] or any(counts.get(key) for key in
                ("omitted", "unchecked", "no_timed_text", "failed", "waiting", "queued")))
    if "processed" in payload:
        return bool(payload.get("skipped") or payload.get("issues") or payload.get("cancelled"))
    return bool(payload.get("skipped"))


def describe(payload, timestamp):
    """Yield single lines. The CLI escapes terminal control characters on output."""
    p = payload
    if p.get("connected"):
        if "items" in p:
            yield f"{p['total']} connected saves"
            for item in p["items"]:
                yield f"{item['item_id']}  {item['title']}  ({item['completeness']})"
                if "passage" in item:
                    hit = item["passage"]
                    yield f"  {timestamp(hit['start'])}  {hit['text']}"
            if p["has_more"]:
                yield f"Continue with --offset {p['offset'] + len(p['items'])}"
        else:
            yield p["title"]
            if p.get("url"):
                yield p["url"]
            yield from p["body"].splitlines()
            for cue in p["cues"]:
                yield f"{timestamp(cue['start'])}  {cue['text']}"
            for note in p["notes"]:
                yield "Note  " + note["text"]
        return
    if "counts" in p:
        yield " · ".join(f"{v} {k.replace('_', ' ')}" for k, v in p["counts"].items())
    if "basis" in p:
        if p.get("partial"):
            yield "Partial coverage. Some saves remain unchecked. Choose a smaller shelf."
        pacer = p.get("pacer") or {}
        if pacer.get("waiting"):
            reason = (pacer.get("reason") or "pace").replace("_", " ")
            try:
                end = datetime.fromtimestamp(float(pacer["next_allowed_at"]), timezone.utc)
                when = end.strftime(" until %Y-%m-%d %H:%M:%S UTC")
            except (OSError, KeyError, ValueError, TypeError, OverflowError):
                when = ""
            yield f"YouTube requests paused{when} ({reason})"
        for item in p["items"]:
            if item["status"] not in ("ready", "represented"):
                yield f"{item['item_id']}  {item['status'].replace('_', ' ')}  {item['title']}"
        for row in p["queue"]:
            yield f"Queue {row['pending_id']}  {row['status']}  {row.get('reason') or ''}"
        if p["outside"]:
            yield f"{p['outside']} IDs outside this selection"
    if "preview_id" in p:
        yield p["message"]
        if "evidence" in p:
            for item in p["evidence"]:
                label = item.get("transcript_source") or "transcript"
                yield f"{item['item_id']}  {timestamp(item['start'])}  {label}  {item['text']}"
                yield "  " + (item.get("deep_link") or item["context_url"])
            if p["retried"]:
                yield "Retried queue rows  " + ", ".join(str(i) for i in p["retried"])
        elif p["retry_count"] or p["evidence_count"]:
            yield "Repeat your choices with --confirm " + p["preview_id"]
        for skipped in p.get("skipped", []):
            yield f"Skipped {skipped.get('item_id') or skipped.get('pending_id')}  {skipped['reason']}"
    if "checks" in p:
        for check in p["checks"]:
            labels = dict.fromkeys([check["status"], *check["flags"]])
            flags = ", ".join(f.replace("_", " ") for f in labels)
            yield f"Line {check['line']}  {flags}  {check['text']}"
            if check["status"] != "redacted":
                for stamp in check.get("cited_times", []):
                    suffix = f" to {timestamp(stamp['end'])}" if stamp.get("end") is not None else ""
                    yield f"  {stamp['kind']} time  {timestamp(stamp['start'])}{suffix}"
            for hit in check["matches"]:
                label = hit.get("transcript_source") or "transcript"
                yield f"  {timestamp(hit['start'])}  {label}  {hit['title']}  {hit['text']}"
                yield "  " + (hit.get("deep_link") or hit["context_url"])
        yield p["message"]
    if "excluded_cues" in p:
        yield f"{p['cue_count']} timed lines · {p['word_count']} words · {p['excluded_cues']} lines excluded"
        for row in [*p.get("ranges", []), *p.get("suggestions", [])]:
            yield f"{row['start']} to {row['end']} seconds  {row['source']}  {row['label']}"
        for row in p.get("dismissed_chapters", []):
            name = "Kept chapter" if row["active"] else "Chapter no longer present"
            yield f"{row['start']} to {row['end']} seconds  {name}  {row['label']}"
    if p.get("action") in ("refresh", "snapshot"):
        yield f"{p['processed']} checked · {p['added']} new observations · {p['skipped']} skipped"
    if p.get("action") == "report":
        yield f"{p['analyzed']} of {p['total']} videos · {p['comparable']} comparable · {p['outlier_count']} outliers"
        for video in p["videos"]:
            ratio = video.get("ratio")
            label = "no comparison" if ratio is None else f"{ratio:.2f}x the median"
            if video.get("outlier_suppressed"):
                reasons = ", ".join(v.replace("_", " ") for v in video["suppression_reasons"])
                label += f" (estimate only, {reasons})"
            elif video.get("outlier"):
                label += " (outlier)"
            if video.get("estimate"):
                label += f" at about day {video['age_days']}"
            elif video.get("age_hours") is not None:
                label += f" at {video['age_hours']:g} hours"
            if video.get("comparison_is_historical"):
                label += f" on {video['observed_at']} (earlier comparison)"
            yield f"{video['video_id']}  {video.get('title') or 'Title unknown'}  {label}"
            if video.get("comparison_is_historical"):
                views = video.get("latest_views")
                count = "views unknown" if views is None else f"{views} views"
                yield f"  Latest  {video['latest_observed_at']}  {count}  {video['latest_title'] or 'Title unknown'}"
            if video.get("local_title"):
                yield f"  Renamed locally  {video['local_title']}"
        for group in p.get("repeat_channels", []):
            yield f"Repeat outliers  {group['channel']}  {group['count']} videos"
        for hook in p.get("hooks", []):
            yield f"Opening  {hook['title']}  {timestamp(hook['start_seconds'])}  {hook['text']}  {hook['url']}"
        for change in p.get("changes", []):
            names = ", ".join(field.replace("_", " ") for field in change["changes"])
            yield f"{change['observed_at']}  {change['video_id']}  {names}  {change['source']}"
        for row in p["questions"]:
            yield f"{row['video_count']} videos  {row['question']}"
        yield from p["caveats"]
    if p.get("action") == "timeline":
        yield p["title"]
        for row in p["observations"]:
            views = "unknown" if row["views"] is None else str(row["views"])
            names = ", ".join(field.replace("_", " ") for field in row["changes"])
            yield f"{row['observed_at']}  {row['source']}  {views} views  {row['title']}  {names}"
    for issue in p.get("issues", []):
        yield f"{issue['video_id']}  {issue['error']}"
    if p.get("next_offset") is not None:
        yield f"Continue with --offset {p['next_offset']}"
