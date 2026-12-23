"""Optional sponsor tags over the saved timeline. Never rewrite source files or FTS."""
from __future__ import annotations

from bisect import bisect_right
from contextvars import ContextVar
import json
from pathlib import Path
import re
import sqlite3

import library_lookup
from timed_cues import cues_of
from uoink_core.storage import read_checked_bytes

MAX_BYTES = 16 * 1024 * 1024
MAX_SECONDS = 31536000
MAX_RANGES = 256
MAX_CUES = 100000
SEARCH_CANDIDATES = 200
MEDIA = {"video", "short_video", "episode"}
_FIELDS = {"list": set(), "suggest": set(), "count": {"skip_sponsors"},
           "add": {"start", "end", "label"}, "delete": {"start", "end"},
           "dismiss": {"start", "end", "label"}, "restore": {"start", "end"}}
_EDITS = ("add", "delete", "dismiss", "restore")

# Match explicit section labels only. A discussion of sponsorship isn't an ad.
_CHAPTER = re.compile(
    r"(?:sponsors?|sponsor (?:read|break|message|segment)|ad(?:s| break| read)?|"
    r"advertisement|commercial break|paid promotion|sponsored segment)"
    r"(?:(?:\s*[:|]\s*|\s+[-–—]\s+)\S.{0,99})?|sponsored by\s+\S.{0,99}", re.I)
_DISCLOSURE = re.compile(
    r"\b(?:(?:this|today['’]s) (?:episode|show|video|podcast) (?:is |was )?"
    r"(?:sponsored by|brought to you by)|(?:thanks|thank you) to (?:our|today['’]s) sponsor"
    r"|(?:a |one )?word from (?:our|today['’]s) sponsor)\b", re.I)


def is_disclosure(text: str) -> bool:
    """Recognize an explicit sponsorship introduction, without tagging it."""
    return bool(_DISCLOSURE.search(text[:1000]))


class _Error(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _time(value):
    return type(value) in (int, float) and 0 <= value <= MAX_SECONDS


def _bounds(start, end):
    if not (_time(start) and _time(end) and round(start, 3) < round(end, 3)):
        raise _Error("invalid_range", "Choose a start and a later end in seconds.")
    return round(start, 3), round(end, 3)


def _tag(start, end, source, label):
    return {"start": start, "end": end, "source": source, "label": label}


def _chapters(sidecar):
    chapters = sidecar.get("source_chapters", sidecar.get("chapters"))
    if not isinstance(chapters, list):
        return []
    if len(chapters) > 10000:
        raise _Error("input_limit", "There are too many chapters to check.")
    tags = []
    for row in chapters:
        if not isinstance(row, dict):
            continue
        title = row.get("title")
        if not isinstance(title, str) or len(title) > 120 or not _CHAPTER.fullmatch(title.strip()):
            continue
        try:
            bounds = _bounds(row.get("start_time", row.get("start")), row.get("end_time", row.get("end")))
        except _Error:
            continue
        tags.append(_tag(*bounds, "chapter", title.strip()))
    return tags


def _manual(rows):
    return [_tag(r["start_ms"] / 1000, r["end_ms"] / 1000, "manual", r["label"]) for r in rows]


def _key(tag):
    """Identify one automatic chapter exactly, so a changed chapter is tagged again."""
    return round(tag["start"] * 1000), round(tag["end"] * 1000), tag["label"]


def stored_tags(rows):
    """Split stored rows into manual tags and dismissed chapter keys. Rows predating kind are manual."""
    manual, dismissed = [], set()
    for r in rows:
        if (r["kind"] if "kind" in r.keys() else "manual") == "dismissed":
            dismissed.add((r["start_ms"], r["end_ms"], r["label"]))
        else:
            manual.append(r)
    return _manual(manual), frozenset(dismissed)


def _ranges(sidecar, manual, dismissed=frozenset()):
    tags = [c for c in _chapters(sidecar) if _key(c) not in dismissed] + manual
    return sorted(tags, key=lambda r: (r["start"], r["end"], r["source"]))


def _dismissed_view(sidecar, dismissed):
    current = {_key(c) for c in _chapters(sidecar)}
    return [dict(_tag(a / 1000, b / 1000, "chapter", label), active=(a, b, label) in current)
            for a, b, label in sorted(dismissed)]


class _Intervals:
    """Merge half-open intervals once. A point cue belongs to the range containing its start."""

    def __init__(self, ranges):
        self.starts, self.ends = [], []
        for start, end in sorted(_bounds(r["start"], r["end"]) for r in ranges):
            if self.ends and start <= self.ends[-1]:
                self.ends[-1] = max(end, self.ends[-1])
            else:
                self.starts.append(start)
                self.ends.append(end)
        self.seconds = round(sum(b - a for a, b in zip(self.starts, self.ends)), 3)

    def overlaps(self, start, end):
        pos = bisect_right(self.ends, start)
        return pos < len(self.starts) and (self.starts[pos] <= start or self.starts[pos] < end)


def filter_cues(cues, ranges):
    """Keep original cue objects and timestamps. Never include held lines in either count."""
    intervals = _Intervals(ranges)
    kept, positions, excluded = [], [], 0
    for position, cue in enumerate(cues):
        if "held_line" in cue:
            continue
        start, end = cue.get("start"), cue.get("end")
        if not _time(start) or not _time(end) or end < start:
            raise _Error("invalid_transcript", "A saved cue has invalid timing.")
        if intervals.overlaps(start, end):
            excluded += 1
        else:
            kept.append(cue)
            positions.append(position)
    return {"cues": kept, "cue_positions": positions, "word_count": sum(len(c["text"].split()) for c in kept),
            "cue_count": len(kept), "excluded_cues": excluded, "excluded_seconds": intervals.seconds}


def transcript_cues(sidecar, item_id, *, include_words=True):
    if not isinstance(sidecar, dict) or sidecar.get("video_id", item_id) != item_id:
        raise _Error("invalid_transcript", "The saved transcript doesn't match this item.")
    rows = sidecar.get("transcript")
    if not isinstance(rows, list):
        raise _Error("no_transcript", "This item has no timed transcript.")
    if len(rows) > MAX_CUES:
        raise _Error("input_limit", "There are too many transcript lines to check.")
    # Ignore damaged optional word timings just as the pack reader does.
    normalized = [{**r, "words": []} if isinstance(r, dict) and (not include_words or not isinstance(r.get("words"), list))
                  else r for r in rows]
    return cues_of({"transcript": normalized})


def _identity(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 200 or not value.strip()
            or re.search(r"[/\\\x00-\x1f]", value)):
        raise _Error("invalid_item", "Choose a saved item.")
    return value


def _load(idx, item_id, *, budget=None):
    if budget is None:
        row = idx.get_yoink(_identity(item_id))
    else:
        # Follow the bounded ranking reader, including its deadline and snapshot.
        with idx.search_read() as db:
            row = db.execute("SELECT * FROM yoinks WHERE video_id=?", (_identity(item_id),)).fetchone()
            row = dict(row) if row else None
    if not row or row.get("deleted_at") is not None:
        raise _Error("not_found", "This item isn't in the library.")
    if (row.get("source_type") or "video") not in MEDIA:
        raise _Error("unsupported_item", "Choose a saved video or podcast episode.")
    path = Path(row.get("sidecar_path") or "")
    data_root = Path(idx._path).parent
    if row.get("source_type") == "episode":
        import podcasts
        root = podcasts.corpus_storage(idx, row, data_root)
    else:
        roots = [Path(idx.corpus_root)] if getattr(idx, "corpus_root", None) else library_lookup.sidecar_roots(data_root)
        root = next((r for r in roots if path.is_relative_to(r.absolute()) or path.is_relative_to(r.resolve())), None)
        if root is None:
            raise _Error("unsafe_file", "The saved file is outside the library.")
    limit = min(MAX_BYTES, budget[0]) if budget is not None else MAX_BYTES
    if not limit:
        raise _Error("input_limit", "The search read limit was reached.")
    try:
        raw = read_checked_bytes(root, path, limit=limit)
    except ValueError:
        # A rejected oversized read still consumed up to the entire allowance.
        if budget is not None:
            budget[0] -= limit
        raise
    if budget is not None:
        budget[0] -= len(raw)
    return row, json.loads(raw.decode("utf-8-sig"))


def _edit(db, row, sidecar, cues, action, payload):
    item_id = row["video_id"]
    start, end = _bounds(payload.get("start"), payload.get("end"))
    key = (item_id, round(start * 1000), round(end * 1000))
    if not db.execute("SELECT 1 FROM yoinks WHERE video_id=? AND sidecar_path=? AND deleted_at IS NULL",
                      (item_id, row["sidecar_path"])).fetchone():
        raise _Error("not_found", "This item changed. Open it again.")
    if action == "delete":
        if not db.execute("DELETE FROM sponsor_reads WHERE video_id=? AND start_ms=? AND end_ms=? "
                          "AND kind='manual'", key).rowcount:
            raise _Error("range_not_found", "No manual tag matches that range.")
        return
    if action == "restore":
        if not db.execute("DELETE FROM sponsor_reads WHERE video_id=? AND start_ms=? AND end_ms=? "
                          "AND kind='dismissed'", key).rowcount:
            raise _Error("range_not_found", "No dismissed chapter matches that range.")
        return
    if action == "dismiss":
        wanted = payload.get("label")
        if wanted is not None and not isinstance(wanted, str):
            raise _Error("invalid_label", "Choose the chapter title to dismiss.")
        titles = {c["label"] for c in _chapters(sidecar) if _key(c)[:2] == key[1:]
                  and (wanted is None or c["label"] == wanted.strip())}
        if not titles:
            raise _Error("chapter_not_found", "No automatic sponsor chapter matches that range.")
        if len(titles) > 1:
            raise _Error("ambiguous_chapter", "Several chapters share that range. Choose one by label.")
        db.execute("INSERT INTO sponsor_reads(video_id,start_ms,end_ms,label,kind) VALUES(?,?,?,?,'dismissed') "
                   "ON CONFLICT(video_id,start_ms,end_ms,kind) DO UPDATE SET label=excluded.label",
                   (*key, titles.pop()))
        return
    label = payload.get("label", "Sponsor")
    if (not isinstance(label, str) or not label.strip() or len(label) > 120
            or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", label)):
        raise _Error("invalid_label", "Choose a label of 1 to 120 characters.")
    duration = sidecar.get("duration_seconds", sidecar.get("duration"))
    # A feed can state a shorter length than the downloaded audio. A timed line
    # proves the recording runs at least that long.
    spoken = max((cue["end"] for cue in cues if "held_line" not in cue), default=0)
    if end > (max(duration, spoken) if _time(duration) else spoken):
        raise _Error("invalid_range", "The range ends after the recording.")
    db.execute("INSERT INTO sponsor_reads(video_id,start_ms,end_ms,label,kind) VALUES(?,?,?,?,'manual') "
               "ON CONFLICT(video_id,start_ms,end_ms,kind) DO NOTHING", (*key, label.strip()))


def read_tags(db, item_id):
    """Return (manual tags, dismissed chapter keys) from one read. Bounded per kind."""
    # An existing-only reader can inspect a library before the first helper upgrade.
    if db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] < 45:
        return [], frozenset()
    rows = db.execute("SELECT start_ms,end_ms,label,kind FROM sponsor_reads WHERE video_id=? "
                      "ORDER BY kind,start_ms,end_ms LIMIT ?", (item_id, 2 * MAX_RANGES + 1)).fetchall()
    manual, dismissed = stored_tags(rows)
    if len(manual) > MAX_RANGES or len(dismissed) > MAX_RANGES:
        raise _Error("range_limit", "Remove a manual range or restore a chapter before adding another.")
    return manual, dismissed


def _read_ranges(db, item_id, sidecar):
    manual, dismissed = read_tags(db, item_id)
    return _ranges(sidecar, manual, dismissed), _dismissed_view(sidecar, dismissed)


def _held_intervals(sidecar, cues):
    held = sidecar.get("held_transcript_lines") or []
    unknown = [{"start": 0, "end": MAX_SECONDS}]
    if not isinstance(held, list) or len(held) > MAX_CUES:
        return _Intervals(unknown)
    spans = [cue for cue in cues if "held_line" in cue]
    for entry in held:
        seg = entry.get("segment") if isinstance(entry, dict) else None
        if not isinstance(seg, dict) or "start" not in seg or "end" not in seg:
            return _Intervals(unknown)
        spans.append(seg)
    try:
        return _Intervals(spans) if spans else None
    except _Error:
        return _Intervals(unknown)


def _view(idx, item_id, *, action="count", payload=None, skip=True, budget=None):
    row, sidecar = _load(idx, item_id, budget=budget)
    cues = transcript_cues(sidecar, item_id, include_words=action == "transcript")
    editing = action in _EDITS
    reader = idx.search_read if budget is not None else idx.read_snapshot
    with (idx.write_transaction() if editing else reader()) as db:
        if editing:
            _edit(db, row, sidecar, cues, action, payload)
        ranges, dismissed = _read_ranges(db, item_id, sidecar)
        result = filter_cues(cues, ranges if skip else [])
    result.update(ok=True, item_id=item_id, ranges=ranges, dismissed_chapters=dismissed)
    if budget is not None:
        # The dashboard needs source identity without opening the sidecar again.
        from library_resources import safe_url
        try:
            metadata = json.loads(row.get("metadata_json") or "{}")
        except (TypeError, ValueError, RecursionError):
            metadata = {}
        url = sidecar.get("url") or (metadata.get("url") if isinstance(metadata, dict) else None)
        display = {"has_transcript": bool(cues), "source_url": safe_url(url)}
        if _time(sidecar.get("duration_seconds")):
            display["duration_seconds"] = sidecar["duration_seconds"]
        if isinstance(sidecar.get("transcript_source"), str):
            display["transcript_source"] = sidecar["transcript_source"][:80]
        result["display"] = display
    if action == "suggest":
        suggestions = []
        for cue in result["cues"]:
            if cue["end"] > cue["start"] and is_disclosure(cue["text"]):
                suggestions.append(_tag(cue["start"], cue["end"], "disclosure", "Possible sponsor read"))
                if len(suggestions) >= 50:
                    break
        result["suggestions"] = suggestions
    return result, _held_intervals(sidecar, cues) if budget is not None else None


def _request(idx, action, payload, *, include_text=False):
    try:
        if not isinstance(payload, dict) or not isinstance(action, str) or action not in _FIELDS:
            raise _Error("invalid_request", "Choose list, suggest, count, add, delete, dismiss or restore.")
        if payload.keys() - {"item_id", "video_id"} - _FIELDS[action]:
            raise _Error("invalid_request", "Unexpected sponsor tag field.")
        item_id = _identity(payload.get("item_id", payload.get("video_id")))
        if item_id != payload.get("video_id", item_id):
            raise _Error("invalid_item", "Choose one saved item.")
        skip = payload.get("skip_sponsors", False) if action == "count" else True
        if not isinstance(skip, bool):
            raise _Error("invalid_request", "skip_sponsors must be true or false.")
        if idx is None:
            import server
            idx = server._get_index()
        result, _ = _view(idx, item_id, action="transcript" if include_text else action, payload=payload, skip=skip)
        if not include_text:
            result.pop("cues")
            result.pop("cue_positions")
        return result
    except _Error as exc:
        return {"ok": False, "code": exc.code, "error": str(exc)}
    except (ValueError, OSError, RecursionError, OverflowError, sqlite3.Error):
        return {"ok": False, "code": "unreadable_source", "error": "Could not read the saved transcript or tags."}


def dispatch(action, payload, *, idx=None):
    """The caller owns authentication. Responses never contain transcript text or paths."""
    return _request(idx, action, payload)


def filtered_transcript(idx, item_id, *, skip_sponsors=False):
    return _request(idx, "count", {"item_id": item_id, "skip_sponsors": skip_sponsors}, include_text=True)


class SearchViews:
    """One bounded read per candidate item. Never fall back to stale FTS on a failed read."""

    def __init__(self, idx):
        self.idx = idx
        self.budget = [64 * 1024 * 1024]
        self.views = {}
        self.display = {}
        self.skipped = 0
        self.empty = set()  # Items whose current transcript has no visible cues.
        self.excluded_cues = 0
        self.excluded_seconds = 0
        self.truncated = False

    def get(self, item_id):
        if item_id not in self.views:
            if len(self.views) >= SEARCH_CANDIDATES:
                self.truncated = True
                return False
            try:
                view, held = _view(self.idx, item_id, budget=self.budget)
                self.display[item_id] = view.pop("display")
                self.excluded_cues += view["excluded_cues"]
                self.excluded_seconds += view["excluded_seconds"]
                view["held"] = held
                self.views[item_id] = view if view["ranges"] or held or not view["cues"] else None
            except (ValueError, OSError, RecursionError, OverflowError, sqlite3.Error) as exc:
                if isinstance(exc, _Error) and exc.code == "unsupported_item":
                    self.views[item_id] = None  # Untimed pages and posts are unaffected.
                else:
                    self.skipped += 1
                    self.views[item_id] = False
        return self.views[item_id]

    def allows(self, item_id, span, text=None):
        view = self.get(item_id)
        if view is None:
            return True
        if not view:
            return False
        if not view["cues"]:
            self.empty.add(item_id)
            return False
        start, end = span.get("start"), span.get("end")
        if not _time(start) or not _time(end) or end < start:
            return False
        if "intervals" not in view:
            view["intervals"] = _Intervals(view["ranges"])
            view["starts"] = {c["start"] for c in view["cues"]}
            view["ends"] = {c["end"] for c in view["cues"]}
        if view["intervals"].overlaps(start, end):
            return False
        # If a review held lines back, timestamps alone cannot prove a cached
        # passage is current. Require the exact words of a visible source cue.
        if view["held"] and view["held"].overlaps(start, end):
            if "verified" not in view:
                view["verified"] = {(c["start"], c["end"], c["text"]) for c in view["cues"]}
            return (round(start, 3), round(end, 3), text) in view["verified"]
        return round(start, 3) in view["starts"] and round(end, 3) in view["ends"]

    def embedding_search(self, engine, *args, **kwargs):
        # Reuse the same sidecar reads and budget during vector selection and
        # final citation verification, including candidates rejected upstream.
        token = _active_views.set(self)
        try:
            return engine.embedding_search(*args, **kwargs, skip_sponsors=True)
        finally:
            _active_views.reset(token)


_active_views = ContextVar("sponsor_search_views", default=None)


def semantic_filter(idx, sources=()):
    views = _active_views.get() or SearchViews(idx)
    documents = {doc.source_id: doc for doc in sources}

    def allow(item_id, span, passage_id=None):
        view = views.get(item_id)
        text = None
        if view and view["held"] and item_id in documents:
            if "indexed" not in view:
                view["indexed"] = {p.passage_id: p.text for p in documents[item_id].passages}
            text = view["indexed"].get(passage_id)
        return views.allows(item_id, span, text)

    return allow


# Copy only identity and display metadata. FTS previews, earlier snippets, adjacent
# lines and cached citation objects all came from the unfiltered source.
_RESULT_KEYS = frozenset((
    "video_id", "item_id", "slug", "title", "channel", "platform", "source_type", "author",
    "topic", "shelves", "hook_type", "yoinked_at", "corpus_path", "sidecar_path",
    "published_day", "source_url", "source_status", "source_last_checked", "score", "_score", "_search_order",
))


def _matched_row(row, view, pattern, required, semantic):
    item_id = view["item_id"]
    clip = row.get("clip_id") is not None
    passage = row.get("passage") or {}
    start, end = (row.get("start"), row.get("end")) if clip else (passage.get("start"), passage.get("end"))
    timed = _time(start) and _time(end) and start <= end
    if clip and not timed:
        return None
    best, best_score, best_position = None, 0, None
    for pos, cue in zip(view["cue_positions"], view["cues"]):
        inside = timed and start <= cue["start"] and cue["end"] <= end
        if clip and not inside:
            continue
        score = len({hit.lastgroup for hit in pattern.finditer(cue["text"])}) if pattern else 0
        if semantic and inside and cue["text"] in (passage.get("text") or ""):
            score = max(score, required)
        if score >= required and score > best_score:
            best, best_score, best_position = cue, score, pos
    result = {k: v for k, v in row.items() if k in _RESULT_KEYS}
    if best is None:
        title = row.get("title") or ""
        if clip or not pattern or len({hit.lastgroup for hit in pattern.finditer(title)}) < required:
            return None
        result.update(_snippet=title, passage_verified=False, source_id=item_id,
                      citation_reason="The title matched. No retained cue matched the query.")
        return result
    start, end = best["start"], best["end"]
    span = {"kind": "cue", "seq": best_position, "start": start, "end": end}
    coords = {"source_id": item_id, "timestamp_seconds": start, "span": span,
              "passage_id": f"cue:{item_id}:{best_position}"}
    from library_resources import safe_url
    from moments import cited_url
    source = (best.get("deep_link") or row.get("source_deep_link")
              or (row.get("_matched_clip") or {}).get("source_deep_link"))
    link = safe_url(cited_url(source, start, lead=0))
    passage = dict(coords, video_id=item_id, text=best["text"], start=start, end=end, timing="source_cues")
    if link:
        passage["deep_link"] = link
    result.update(coords, passage=passage, passage_verified=True, _snippet=best["text"][:512])
    if "snippet" in row:
        result["snippet"] = result["_snippet"]
    if clip:
        result.update(clip_id=row["clip_id"], start=start, end=end, text=best["text"], timing="source_cues",
                      source_deep_link=link)
    return result


def filter_search_results(idx, result, query, *, match="forgiving", views=None):
    """Rebuild timed evidence before paging. Counts cover the supplied candidate set."""
    from index import _passage_pattern
    pattern, count = _passage_pattern(query or "", match, "")
    required = count if match == "strict" else 1
    views = views or SearchViews(idx)
    rows = []
    for row in result["results"]:
        item_id = row.get("video_id") or row.get("item_id") or row.get("source_id")
        view = views.get(item_id)
        if view is None:
            clean = row
        elif view:
            semantic = (result.get("search_mode") in ("semantic", "hybrid") and row.get("passage_verified")
                        and views.allows(item_id, row.get("span") or {}, (row.get("passage") or {}).get("text")))
            clean = _matched_row(row, view, pattern, required, semantic)
            if not clean and not view["cues"]:
                views.empty.add(item_id)
        else:
            continue
        if clean:
            if item_id in views.display:
                clean = {**clean, "_search_display": views.display[item_id]}
            rows.append(clean)
    # A stale index hit for a transcript that is now empty is dropped, never silently.
    kept = {r.get("video_id") or r.get("item_id") or r.get("source_id") for r in rows}
    return {**result, "results": rows, "total": len(rows), "skip_sponsors": True,
            "excluded_cues": views.excluded_cues, "excluded_seconds": round(views.excluded_seconds, 3),
            "skipped_items": views.skipped + len(views.empty - kept), "candidates_checked": max(len(result["results"]), len(views.views)),
            "candidates_truncated": bool(views.truncated or result.get("candidates_truncated")
                                         or result.get("total", 0) > len(result["results"]))}
