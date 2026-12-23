"""Read-only coverage and draft checks, with explicit, selection-bound queue retries."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import NamedTuple
from urllib.parse import quote, unquote

import capture_queue
import library_lookup as lookup
import library_pack
import research
import shelf_router
from uoink_core import script_check, sponsor_reads
from uoink_core.storage import read_checked_bytes, read_checked_json

_MAX_ITEMS = 10000
# Bytes of sidecars one scan may read. Past it, saves are reported unchecked
# rather than guessed from index flags, and the call still returns.
_SCAN_BYTES = 1024**3
_TRANSCRIPT_SOURCE = re.compile(r"[a-z][a-z0-9_]{0,31}")
# Pacer states shown on waiting YouTube rows. "pace" is the ordinary gap.
_PACER = {"bot_check": "bot_check", "rate_limited": "rate_limited", "after_bot_check": "after_bot_check"}
_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.:-]{0,191}")
_SCOPE = {"shelf", "shelves", "videos_only"}
_COMPARE = _SCOPE | {"run_id", "covered_ids"}
_SELECT = _COMPARE | {"item_ids", "pending_ids"}
_FIELDS = {"coverage": _COMPARE, "preview": _SELECT, "repair": _SELECT | {"preview_id", "confirm"},
           "check": _SCOPE | {"text"}}
_REASONS = set(capture_queue.RETRIES) | {
    "gave_up", "missing_transcript", "blocked", "not_found", "unsupported", "invalid",
    "save_failed", "light_only", "private", "no_captions", "live_stream", "after_bot_check",
}


def _backend():
    # server.py can be running as __main__. Don't open a second helper index.
    main = sys.modules["__main__"]
    if hasattr(main, "_get_existing_index") and hasattr(main, "_get_youtube_pacer"):
        return main
    import server
    return server


def _require(condition, message="Check the review fields and try again.", code="invalid_arguments"):
    if not condition:
        raise research.ResearchError(message, code)


def _item_id(value):
    # A YouTube ID can start with a prefix used by API keys. It is still a save.
    return isinstance(value, str) and _ID.fullmatch(value) and (
        len(value) == 11 or not script_check.sensitive(value))


def _shelves(payload):
    _require(type(payload.get("videos_only", False)) is bool)
    _require(not ("shelf" in payload and "shelves" in payload))
    if "shelves" not in payload and ("shelf" not in payload or payload["shelf"] == "all"):
        return set()
    raw = payload.get("shelves", [payload.get("shelf")])
    _require(isinstance(raw, list) and 1 <= len(raw) <= 100)
    _require(all(isinstance(s, str) and len(s) <= 256 and shelf_router.clean_shelf_name(s) for s in raw),
             "Choose a valid shelf.")
    return {lookup._shelf_match_key(s) for s in raw}


class _Basis(NamedTuple):
    mode: str
    represented: set
    chosen: set
    excerpts: set
    question: str = ""


def _basis(root, payload):
    if "run_id" in payload:
        _require("covered_ids" not in payload)
        key = research.validate_run_id(payload["run_id"])
        with research.run_lock(key):
            run = research.load_run(root, key)
            # A discovery shortlist alone is not a decision to use its first N saves.
            chosen = set(research._run_items(run)) if run.get("captures") or run.get("evidence_calls") else set()
            question = run["scope"]["question"]
            excerpts = {entry["item_id"] for entry in run.get("excerpts", {}).values()}
            path = research._report_path(root, key, "verification.json")
            try:
                ledger = read_checked_json(root, path)
            except FileNotFoundError:
                return _Basis("excerpts", excerpts, chosen, excerpts, question)
            ids = {receipt["item_id"] for claim in ledger["display"]["claims"]
                   for receipt in claim["receipts"]}
            return _Basis("report", ids, chosen, excerpts, question)
    if "covered_ids" not in payload:
        return _Basis("library", set(), set(), set())
    raw = payload["covered_ids"]
    if isinstance(raw, str):
        _require(len(raw) <= 512000)
        raw = re.split(r"[,\s]+", raw.lstrip("\ufeff").strip(" ,\t\r\n")) if raw.strip(" ,\t\r\n") else []
    _require(isinstance(raw, list) and len(raw) <= _MAX_ITEMS and all(_item_id(i) for i in raw),
             "Paste up to 10,000 saved IDs separated by spaces, commas or new lines.")
    return _Basis("digest", set(raw), set(), set())


def _selection(payload):
    items, pending = payload.get("item_ids", []), payload.get("pending_ids", [])
    _require(isinstance(items, list) and isinstance(pending, list) and 1 <= len(items) + len(pending) <= 100,
             "Choose 1 to 100 items to preview.")
    _require(all(_item_id(i) for i in items) and all(type(i) is int and 0 < i < 2**63 for i in pending))
    return sorted(set(items)), sorted(set(pending))


def _labels(names):
    return ["[private]" if script_check.sensitive(s) else s[:128] for s in names]


def _transcript_source(value):
    return value if isinstance(value, str) and _TRANSCRIPT_SOURCE.fullmatch(value) else None


def _snapshot(db, shelves, videos, selected=None):
    """Gather metadata in one snapshot. Release the lock before reading sidecars."""
    rows, saved, known = [], {}, set()
    for record in db.execute(lookup._ITEMS_QUERY, (shelf_router.FALLBACK,)):
        row = dict(record)
        item = row["item_id"]
        meta = lookup._object(row["metadata_json"])
        if not _item_id(item):
            continue
        known.add(item)
        if row["source_type"] in ("video", "short_video") and row["platform"] in ("youtube", None, ""):
            saved["yt:" + item] = item
        for url in lookup._stored_links(meta):
            if key := shelf_router.lookup_key(url):
                saved[key] = item
        if selected is not None and item not in selected:
            continue
        if videos and row["source_type"] not in ("video", "short_video"):
            continue
        names = lookup.row_shelves(row)
        if shelves and not shelves.intersection(map(shelf_router.shelf_key, names)):
            continue
        row["shelves"] = _labels(names)
        row["private"] = script_check.hidden(meta)
        row["indexed_words"] = row["indexed_words"] or meta.get("has_transcript_words") is True
        row["transcript_source"] = _transcript_source(meta.get("transcript_source"))
        row.pop("metadata_json")
        rows.append(row)
        _require(len(rows) <= _MAX_ITEMS, "Choose fewer shelves to review at once.", "scope_limit")
    return rows, saved, known


def _pacer_reason(pacer):
    """Bot-check pauses are shown as such, not as an ordinary pace."""
    try:
        waiting = float(pacer.get("next_allowed_at") or 0) > time.time()
    except (TypeError, ValueError, OverflowError):
        waiting = False
    return waiting, _PACER.get(pacer.get("reason"), "pace") if waiting else None


def _queue(db, saved, shelves, videos, pacer, now, owned, basis):
    paused = db.execute("SELECT paused FROM capture_queue_control WHERE id=1").fetchone()[0]
    pacing, pace = _pacer_reason(pacer)
    extras = defaultdict(list)
    for number, name in db.execute("SELECT pending_id,shelf FROM pending_capture_shelves ORDER BY rowid"):
        extras[number].append(name)
    # An active capture takes precedence over an earlier failure. A later
    # cancellation/success supersedes older failures for the same identity.
    seen, queue, versions = set(), [], {}
    query = ("SELECT * FROM capture_queue_rows ORDER BY "
             "CASE WHEN status IN ('pending','running','publishing') THEN 0 ELSE 1 END, pending_id DESC")
    for record in db.execute(query):
        row = dict(record)
        number = row["pending_id"]
        key = shelf_router.lookup_key(row["url"])
        identity = key or number
        if identity in seen:
            continue
        seen.add(identity)
        if row["status"] in ("cancelled", "succeeded"):
            continue
        names = shelf_router.shelf_names(row["shelf"], extras[number])
        if shelves and not shelves.intersection(map(shelf_router.shelf_key, names)):
            continue
        youtube = bool(key and key.startswith("yt:"))
        if videos and not youtube and row["source"] not in ("youtube_video", "short_video", "x_video"):
            continue
        item = saved.get(key)
        code = row["last_error_code"]
        # Caption refusals keep their underlying cause (bot_check, rate_limited).
        shown = capture_queue.CAPTION_RETRIES.get(code, code)
        action = None
        if row["status"] == "failed":
            status = "failed"
            reason = shown if shown in _REASONS else "failed"
            # Legacy and research/session queues have other owners. Never
            # infer retryability from a message, or replay a continuation.
            try:
                previous = json.loads(row["result_json"] or "{}")
            except (ValueError, RecursionError):
                previous = None
            if item:
                reason = "already_saved"
            elif number in owned or row["session_id"] is not None or not row["source"] or (
                    not isinstance(previous, dict) or previous.get("require_transcript")):
                reason = "managed_elsewhere"
            elif basis.mode in ("report", "excerpts") and (not youtube or key[3:] not in basis.chosen):
                reason = "unchosen"
            elif (code in capture_queue.RETRIES or code == "gave_up") and (
                    key and key == row["lookup_key"] and library_pack._public_link(row["url"])
                    and row["source"] in {"youtube_video", "short_video", "x_video", "x_article",
                                          "reddit_thread", "hn_thread", "web_page"}
                    and previous.get("code") in (*capture_queue.RETRIES, None, "gave_up", "youtube_bot_check",
                                                 "capture_busy", "youtube_rate_limit")
                    and previous.get("retryable") is not False
                    and not script_check.credential(unquote(row["url"]))
                    and not previous.get("remaining_video_url") and not previous.get("text_item_id")):
                action = "retry"
        elif row["status"] in ("running", "publishing"):
            status, reason = "queued", row["status"]
        elif paused:
            status, reason = "waiting", "paused"
        elif youtube and pacing:
            status, reason = "waiting", pace
        elif row["retry_after"] > now:
            status, reason = "waiting", shown if shown in _REASONS else "scheduled"
        else:
            status, reason = "queued", "queued"
        versions[number] = _digest([row, names, action, item, reason])
        queue.append({"pending_id": number, "item_id": item or (key[3:] if youtube else None),
                      "shelves": _labels(names), "status": status, "reason": reason, "action": action})
        _require(len(queue) <= _MAX_ITEMS, "Choose a smaller queue.", "scope_limit")
    return queue, versions


def _stored(row, roots, idx, budget, *, first_only):
    if row["private"]:
        return [], "private"
    path = row["sidecar_path"]
    side = {}
    if path:
        target = Path(path)
        root = next((r for r in roots if target.is_relative_to(r)), None)
        if not root or target.suffix.lower() != ".json":
            return [], "unsafe_file"
        try:
            size = target.stat().st_size
        except OSError:
            return [], "unreadable_file"
        if budget[1] or budget[0] + size > _SCAN_BYTES:
            # Stop at the first file that does not fit so the unchecked set is
            # a predictable tail of the scope, not scattered large saves.
            budget[1] = True
            return [], "scan_limit"
        try:
            raw = read_checked_bytes(root, target, limit=16 * 1024**2)
            budget[0] += len(raw)
            side = json.loads(raw.decode("utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            return [], "unreadable_file"
        if not isinstance(side, dict) or side.get("video_id", row["item_id"]) != row["item_id"]:
            return [], "invalid_sidecar"
        if script_check.hidden(side):
            return [], "private"
        if "transcript_source" in side:
            row["transcript_source"] = _transcript_source(side["transcript_source"])
        # Keep only chapter titles and times, to recognize tagged sponsor reads in samples.
        row["_chapters"] = {k: side[k] for k in ("source_chapters", "chapters") if k in side}
    transcript = side.get("transcript")
    if "transcript" not in side and not side.get("held_transcript_lines") and row["indexed_words"]:
        # Older saves can have timed citations only. An explicit transcript,
        # even an empty one, always wins over potentially stale index rows.
        with idx.read_snapshot() as db:
            transcript = [dict(record) for record in db.execute(
                "SELECT timestamp_start AS start,timestamp_end AS end,text FROM citations "
                "WHERE video_id=? AND kind='transcript_chunk' ORDER BY seq LIMIT 100001", (row["item_id"],))]
    if not isinstance(transcript, list) or not transcript:
        return [], "held" if side.get("held_transcript_lines") else "no_timed_text"
    _require(len(transcript) <= 100000, "A transcript exceeds 100,000 lines.", "scope_limit")
    cues = script_check.safe_cues(transcript, side.get("held_transcript_lines"), first_only=first_only)
    return cues, None if cues else "no_usable_cues"


def _sponsor_tags(db, item):
    try:
        return sponsor_reads.read_tags(db, item)
    except ValueError:
        return None  # Too many tags to trust. Fall back to disclosure wording only.


def _sponsor_ranges(chapters, tags):
    if tags is None:
        return []
    try:
        return sponsor_reads._ranges(chapters, *tags)
    except ValueError:
        return []


def _status(item, timed, basis):
    if timed is None:
        return "unchecked"
    if not timed:
        return "no_timed_text"
    if basis.mode == "library":
        return "ready"
    if item in basis.represented:
        return "represented"
    if item in basis.excerpts:
        return "unused"
    if basis.mode != "digest" and item not in basis.chosen:
        return "unchosen"
    return "omitted"


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _plan(payload, selection, items, queue, versions, evidence):
    by_item = {r["item_id"]: r for r in items}
    by_number = {r["pending_id"]: r for r in queue}
    skipped, retry = [], []
    for item in selection[0]:
        row = by_item.get(item)
        if not row or not row["action"]:
            skipped.append({"item_id": item, "reason": row["reason"] if row else "outside_scope"})
    for number in selection[1]:
        row = by_number.get(number)
        if row and row["action"]:
            retry.append(number)
        else:
            skipped.append({"pending_id": number, "reason": row["reason"] if row else "outside_scope"})
    request = {k: v for k, v in payload.items() if k in _COMPARE}
    signature = _digest([request, selection, items, evidence, [versions.get(n) for n in selection[1]]])
    count = len(evidence)
    message = f"Read {count} saved {'passage' if count == 1 else 'passages'} locally. The report stays unchanged."
    if retry:
        message += f" Retry {len(retry)} failed {'save' if len(retry) == 1 else 'saves'} on the normal queue."
        message += " This can download media."
    return {"ok": True, "preview_id": signature, "evidence_count": len(evidence),
            "retry_count": len(retry), "skipped": skipped, "message": message}, retry


def _review(server, action, payload):
    shelves, videos = _shelves(payload), payload.get("videos_only", False)
    selection = _selection(payload) if action in ("preview", "repair") else None
    if action == "repair":
        _require(payload.get("confirm") is True and isinstance(payload.get("preview_id"), str),
                 "Preview these items and confirm the repair.", "confirmation_required")
    root = server.DATA_ROOT
    basis = _basis(root, payload)
    checker = script_check.Checker(payload.get("text"), server._sanitize_error) if action == "check" else None
    idx = server._get_existing_index()
    roots = list(dict.fromkeys(form for r in lookup.sidecar_roots(root) for form in (r.absolute(), r.resolve())))
    budget, items, evidence = [0, False], [], []
    owned = research.active_research_pending_ids(root, include_older=True) if not checker else {}
    pacer = server._get_youtube_pacer().status() if not checker else {}
    with idx.read_snapshot() as db:
        rows, saved, known = _snapshot(db, shelves, videos, set(selection[0]) if selection else None)
        if not checker:
            queue, versions = _queue(db, saved, shelves, videos, pacer, server._now_iso(), owned, basis)
        tags = {r["item_id"]: _sponsor_tags(db, r["item_id"]) for r in rows} if selection else {}
    if checker:
        checker.bind(known, saved)
    for row in rows:
        item = row["item_id"]
        cues, reason = _stored(row, roots, idx, budget, first_only=action == "coverage")
        title = row["title"] or "Untitled"
        title = "Private item" if reason == "private" or script_check.credential(title) else server._sanitize_error(title)
        source = {"item_id": item, "title": title, "platform": row["platform"], "source_type": row["source_type"],
                  "transcript_source": row["transcript_source"]}
        if checker:
            checker.add(source, cues, reason)
            continue
        timed = None if reason == "scan_limit" else bool(cues)
        status = _status(item, timed, basis)
        eligible = status in ("omitted", "unused")
        items.append({"item_id": item, "title": title, "shelves": row["shelves"],
                      "status": status, "reason": reason or status, "timed": timed,
                      "represented": item in basis.represented if basis.mode != "library" else None,
                      "action": "evidence" if eligible else None, "context_url": "#item/" + quote(item, safe="")})
        if selection and eligible:
            ranges = _sponsor_ranges(row.get("_chapters") or {}, tags.get(item))
            evidence.append(script_check.evidence(source, cues, basis.question, ranges))
    if checker:
        return checker.result()
    if selection:
        plan, retry = _plan(payload, selection, items, queue, versions, evidence)
        if action == "preview":
            return plan
        stale = ("The selection changed. Preview it again.", "stale_preview")
        _require(plan["preview_id"] == payload["preview_id"], *stale)
        if retry:
            # retry_pending_now also advances waiting jobs and commits each
            # row. Here the selected failed rows must change together or none do.
            owned = research.active_research_pending_ids(root, include_older=True)
            with server._get_index().write_transaction() as db:
                _, saved, _ = _snapshot(db, shelves, videos, set())
                _, latest = _queue(db, saved, shelves, videos, pacer, server._now_iso(), owned, basis)
                _require(all(latest.get(n) == versions.get(n) for n in selection[1]), *stale)
                for number in retry:
                    changed = db.execute(
                        "UPDATE pending_yoinks SET status='pending',attempt_count=0,last_error=NULL,"
                        "last_error_code=NULL,retry_after=max(retry_after,?) "
                        "WHERE pending_id=? AND queue_status='failed' AND session_id IS NULL AND source IS NOT NULL",
                        (server._now_iso(), number)).rowcount
                    _require(changed == 1, *stale)
        return {**plan, "retried": retry, "evidence": evidence,
                "message": f"Returned {len(evidence)} saved {'passage' if len(evidence) == 1 else 'passages'} "
                        f"and queued {len(retry)} {'retry' if len(retry) == 1 else 'retries'}. The report is unchanged."}
    counts = dict.fromkeys(("no_timed_text", "omitted", "unused", "unchosen", "ready", "unchecked",
                            "queued", "waiting", "failed"), 0)
    counts.update(Counter(r["status"] for r in items + queue))
    counts.update(saved=len(items), timed=sum(r["timed"] is True for r in items),
                  represented=sum(r["represented"] is True for r in items),
                  retryable=sum(r["action"] == "retry" for r in queue))
    waiting, reason = _pacer_reason(pacer)
    return {"ok": True, "basis": basis.mode, "total": len(items), "counts": counts,
            "reasons": dict(Counter(r["reason"] for r in items + queue)), "partial": counts["unchecked"] > 0,
            "pacer": {"waiting": waiting, "reason": reason,
                      "next_allowed_at": pacer.get("next_allowed_at") if waiting else None},
            "outside": len(basis.represented) - counts["represented"], "items": items, "queue": queue}


def dispatch(action: str, payload: dict) -> dict:
    """Local service for the dashboard and CLI. Never accept file paths or URLs to fetch."""
    try:
        _require(isinstance(action, str) and action in _FIELDS and isinstance(payload, dict)
                 and payload.keys() <= _FIELDS[action])
        return _review(_backend(), action, payload)
    except research.ResearchError as exc:
        return {"ok": False, "error": str(exc), "code": exc.code}
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return {"ok": False, "code": "library_unreadable", "error": "Could not read the saved library or report."}
