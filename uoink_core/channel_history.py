"""Explicit local history and evidence from saved YouTube captures.

The index owns visibility and shelf membership. Each video's history is an
independent, atomically published file. No transcript or comment enters it.
"""
from __future__ import annotations

import bisect
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from statistics import median
import time
from urllib.parse import urlsplit

import library_lookup
import shelf_router
from uoink_core import storage

_VIDEO = re.compile(r"[a-zA-Z0-9_-]{11}")
_CHANNEL = re.compile(r"UC[a-zA-Z0-9_-]{22}")
_DEFAULTS = {"snapshot": 1000, "refresh": 10, "report": 20, "timeline": 100}
_MAX_VIDEOS = 1000
_MAX_HISTORY = 1000
_MAX_BYTES = 4 << 20
_MAX_COMMENTS = 50000
_BAD_FILE = (OSError, ValueError, RecursionError, OverflowError, RuntimeError)
_FIELDS = {"source", "observed_at", "title", "published_at", "views",
           "thumbnail_url", "thumbnail_sha256", "thumbnail_source"}
# Optional on every item, and only on saved evidence, so older history stays readable.
_OPTIONAL = {"published_time"}
_SAVED_OPTIONAL = {"capture_zone"}
# A capture from a machine whose clock runs ahead is kept. Days ahead is bad data.
_SKEW = timedelta(days=1)
# None follows this machine's local rules for unzoned capture times. Tests pin a zone.
_LOCAL_TZ = None
# Ages match within 10% either way.
_NEAR = 0.1
# A date-only age of this many days or fewer could be under three days old.
_ROUGH_DAYS = 3
# Peer lookups per report. Bounds the work for 1,000 videos and 50,000 observations.
_MATCH_STEPS = 2_000_000
# YouTube Shorts are at most three minutes long.
_SHORT_MAX_SECONDS = 180


class _Hidden(ValueError):
    """A private, held or redacted save. Skip it without reporting a read failure."""


def _error(code, message):
    return {"ok": False, "code": code, "error": message}


def _issue(result, key, code, error, **extra):
    if len(result["issues"]) < 50:
        result["issues"].append(dict(video_id=key, code=code, error=error, **extra))


def _text(value, limit=500):
    if not isinstance(value, str):
        return None
    return " ".join(value[:limit].encode("utf-8", "replace").decode().split()) or None


def _parse(value):
    """Return (UTC datetime, whether the text carried its own zone) or None."""
    if not isinstance(value, str) or len(value) > 40 or not re.match(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d", value):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        zoned = stamp.tzinfo is not None
        if not zoned:
            # Older yoinked_at values use the helper's local time, including at midnight.
            stamp = stamp.replace(tzinfo=_LOCAL_TZ) if _LOCAL_TZ else stamp.astimezone()
        stamp = stamp.astimezone(timezone.utc)
        if stamp.year >= 2005:
            return stamp, zoned
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _iso(stamp):
    return stamp.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _stamp(value, skew=_SKEW):
    """Normalize a time. Intake refuses more than a day ahead; stored history accepts any."""
    parsed = _parse(value)
    if parsed and (skew is None or parsed[0] <= datetime.now(timezone.utc) + skew):
        return _iso(parsed[0])
    return None


def _now():
    return _iso(datetime.now(timezone.utc))


def _published_time(value):
    """A publish moment only when the source gave a time with its zone."""
    parsed = _parse(value)
    return _iso(parsed[0]) if parsed and parsed[1] else None


def _day(value):
    if not isinstance(value, str):
        return None
    if len(value) > 10:
        stamp = _stamp(value)
        return stamp[:10] if stamp else None
    if re.fullmatch(r"[0-9]{8}", value):
        value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            if date.fromisoformat(value).year >= 2005:
                return value
        except ValueError:
            pass
    return None


def _views(value):
    return value if type(value) is int and 0 <= value < 2**64 else None


def _url(key):
    return "https://www.youtube.com/watch?v=" + key


def _thumbnail_url(key, url):
    # Discard expiring signatures, arbitrary hosts and mismatched video IDs.
    if isinstance(url, str) and len(url) < 2048:
        clean = url.split("?", 1)[0]
        if re.fullmatch(r"https://(?:i[0-9]?\.ytimg\.com|img\.youtube\.com)/vi(?:_webp)?/"
                        + key + r"/[a-zA-Z0-9_-]{1,80}\.(?:jpg|webp|png)", clean):
            return clean
    return None


def _channel_id(side):
    cid = side.get("channel_id")
    if isinstance(cid, str) and _CHANNEL.fullmatch(cid):
        return cid
    url = _text(side.get("channel_url"))
    match = re.fullmatch(r"https://(?:www\.|m\.)?youtube\.com/channel/(UC[a-zA-Z0-9_-]{22})/?", url or "")
    return match[1] if match else None


def _hidden(record):
    return (record.get("visibility") == "private"
            or any(record.get(k) for k in ("private", "is_private", "held", "held_line", "held_reason", "redacted")))


def _rows(root, shelf, key):
    db = storage.checked_path(root, root / "index.db")
    if not db.exists():
        return []
    query = f"""SELECT video_id, substr(title,1,500) AS title, substr(channel,1,200) AS channel,
        source_type, sidecar_path, yoinked_at, {library_lookup._SHELF_SELECT},
        {shelf_router.CAPTURE_MEMBERSHIP_METADATA}
        FROM yoinks WHERE deleted_at IS NULL AND platform='youtube'
        AND coalesce(nullif(source_type,''),'video') IN ('video','short_video')
        AND length(video_id)=11 AND (? IS NULL OR video_id=?)
        ORDER BY video_id LIMIT 50001"""
    records = library_lookup._lookup_rows(db, query, (shelf_router.FALLBACK, key, key))
    if len(records) > 50000:
        raise ValueError("Index exceeds the scan limit.")
    return [dict(row) for row in records if isinstance(row["video_id"], str) and _VIDEO.fullmatch(row["video_id"])
            and (not shelf or library_lookup.matches_shelf(row, shelf))]


def _sidecar(row, roots):
    raw = row["sidecar_path"]
    if not isinstance(raw, str) or len(raw) > 4096:
        raise ValueError
    path = Path(raw)
    if not path.is_absolute() or path.suffix.lower() != ".json":
        raise ValueError
    root = next((base for base in roots if path.is_relative_to(base)), None)
    if root is None:
        raise ValueError
    side = json.loads(storage.read_checked_bytes(root, path, limit=16 << 20).decode("utf-8"))
    if not isinstance(side, dict):
        raise ValueError
    if _hidden(side):
        raise _Hidden
    if (side.get("video_id") != row["video_id"]
            or side.get("youtube_id") not in (None, "", row["video_id"])
            or side.get("platform") not in (None, "youtube")
            or side.get("source_type") not in (None, "video", "short_video")):
        raise ValueError
    for url in library_lookup._stored_links(side):
        if len(url) > 4096 or shelf_router.lookup_key(url) != "yt:" + row["video_id"]:
            raise ValueError
    return side, root, path.parent


def _history_path(root, key):
    # YouTube IDs are case-sensitive even on a case-insensitive volume.
    return root / "channel-history" / (hashlib.sha256(key.encode()).hexdigest() + ".json")


@contextmanager
def _writer(root):
    """Hold only across read/merge/replace. Never during a network request."""
    path = root / "channel-history" / "writer.lock"
    with storage.pinned_parent(root, path, create=True) as (parent, directory):
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(parent / path.name if directory is None else path.name, flags, 0o600, dir_fd=directory)
        try:
            storage._check_opened(root, path, fd)
            _lock(fd, True)
            try:
                yield
            finally:
                # Windows leaves a region locked by a closed handle until the system
                # gets to it, so release it explicitly before closing.
                try:
                    _lock(fd, False)
                except OSError:
                    pass
        finally:
            os.close(fd)


def _lock(fd, take):
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_LOCK if take else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX if take else fcntl.LOCK_UN)


def _read(root, key):
    try:
        data = storage.read_checked_bytes(root, _history_path(root, key), limit=_MAX_BYTES)
    except FileNotFoundError:
        return []
    doc = json.loads(data.decode("utf-8"))
    if (not isinstance(doc, dict) or type(doc.get("version")) is not int
            or doc["version"] != 1 or doc.get("video_id") != key
            or not isinstance(doc.get("items"), list) or len(doc["items"]) > _MAX_HISTORY):
        raise ValueError
    for item in doc["items"]:
        if not isinstance(item, dict) or not _FIELDS.issubset(item):
            raise ValueError
        # Another machine's clock may have run ahead when this was written. Keep it.
        stamp = _stamp(item.get("observed_at"), None)
        digest = item.get("thumbnail_sha256")
        saved = item["source"] in ("saved", "local_edit")
        required = _FIELDS | {"capture_at"} if saved else _FIELDS
        optional = _OPTIONAL | _SAVED_OPTIONAL if saved else _OPTIONAL
        if (not stamp or item.get("source") not in ("saved", "local_edit", "youtube_data_api", "yt_dlp")
                or not required <= item.keys() <= required | optional
                or item.get("published_time") != _published_time(item.get("published_time"))
                or item.get("capture_zone") not in (None, "zoned", "local")
                or (saved and not _stamp(item["capture_at"], None))
                or (item["source"] == "saved" and item["capture_at"] != stamp)
                or (item["source"] == "local_edit" and item["views"] is not None)
                or (digest is None) != (item["thumbnail_source"] is None)
                or item.get("thumbnail_source") not in (None, "saved", "youtube")
                or (digest is not None and (not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)))
                or item.get("thumbnail_url") != _thumbnail_url(key, item.get("thumbnail_url"))
                or item.get("views") != _views(item.get("views"))
                or item.get("published_at") != _day(item.get("published_at"))
                or item.get("title") != _text(item.get("title"))
                or item.get("capture_at") != _stamp(item.get("capture_at"), None)):
            raise ValueError
        item["observed_at"] = stamp
    return sorted(doc["items"], key=lambda x: x["observed_at"])


def _append(root, key, item):
    with _writer(root):
        items = _read(root, key)
        if item["source"] == "saved":
            previous = next((x for x in reversed(items) if x.get("capture_at") == item["capture_at"]), None)
            if previous:
                # Edits without a new capture date can document a changed
                # title or file, but cannot establish another view count.
                for field in ("title", "thumbnail_sha256", "thumbnail_url", "thumbnail_source", "published_time"):
                    item[field] = item.get(field) or previous.get(field)
                if all(item[f] == previous.get(f) for f in ("title", "thumbnail_sha256", "thumbnail_url")):
                    return False
                # Never sort an edit before the capture it edits, even after a fast clock.
                item.update(source="local_edit", views=None, observed_at=max(_now(), items[-1]["observed_at"]))
        if len(items) >= _MAX_HISTORY:
            raise ValueError
        items.append(item)
        doc = {"version": 1, "video_id": key, "items": items}
        data = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
        if len(data) > _MAX_BYTES:
            raise ValueError
        with storage.atomic_output(_history_path(root, key), root=root, mode=0o600) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        return True


def _saved(row, roots):
    """Return (item, whether a present thumbnail file had to be ignored)."""
    side, base, folder = _sidecar(row, roots)
    # A legacy sidecar can lack the capture date stored in its index row.
    # An explicit but invalid date stays unknown.
    raw = side.get("yoinked_at", row.get("yoinked_at"))
    stamp, parsed = _stamp(raw), _parse(raw)
    if not stamp:
        raise ValueError
    digest, ignored = None, False
    try:
        image = storage.read_checked_bytes(base, folder / "thumbnail.jpg", limit=2 << 20)
        if image:
            digest = hashlib.sha256(image).hexdigest()
    except FileNotFoundError:
        pass
    except _BAD_FILE:
        # An oversized, linked or unreadable image must not cost the dated counts.
        ignored = True
    return dict(source="saved", observed_at=stamp, capture_at=stamp, title=_text(side.get("title")),
                published_at=_day(side.get("published_at")) or _day(side.get("upload_date")),
                published_time=_published_time(side.get("published_at")),
                capture_zone="zoned" if parsed[1] else "local",
                views=_views(side.get("view_count")), thumbnail_sha256=digest,
                thumbnail_source="saved" if digest else None,
                thumbnail_url=_thumbnail_url(row["video_id"], side.get("thumbnail_url") or side.get("thumbnail"))
                ), ignored


def _identity(row):
    return dict(video_id=row["video_id"], title=_text(row["title"]), channel=_text(row["channel"], 200),
                url=_url(row["video_id"]))


def _timeline(items, row):
    """Compare like evidence across gaps.

    Creator titles come from captures and YouTube checks. A local edit of the same
    capture is compared only to the title it replaced. Image hashes compare only
    with the same source and the same canonical image URL: a URL change alone or a
    re-encoded local file against a CDN image is never a thumbnail change. Two saved
    files can still differ by encoding, so that is a possible change ("thumbnail_file").
    Only two checked YouTube images of one URL give "thumbnail".
    """
    # The publish moment belongs to the video, so a later check can use a capture's.
    precise = next((i["published_time"] for i in reversed(items) if i.get("published_time")), None)
    published_dt = _parse(precise)[0] if precise else None
    creator = (None, None)
    last = (None, None)
    hashes = {}
    observations, changes = [], []
    for item in items:
        stamp, source = item["observed_at"], item["source"]
        published = item.get("published_at")
        age = (date.fromisoformat(stamp[:10]) - date.fromisoformat(published)).days if published else None
        hours = None
        zoned = source not in ("saved", "local_edit") or item.get("capture_zone") == "zoned"
        if published_dt and zoned and source != "local_edit":
            delta = (_parse(stamp)[0] - published_dt).total_seconds() / 3600
            hours = round(delta, 2) if delta >= 0 else None
        fields = []
        title = item.get("title")
        prior = last if source == "local_edit" else creator
        if title and prior[0] and title != prior[0]:
            fields.append("local_title" if source == "local_edit" else "title")
        url, digest = item.get("thumbnail_url"), item.get("thumbnail_sha256")
        thumb_source = item.get("thumbnail_source")
        before = after = None
        if digest and url:
            slot = (thumb_source, url)
            if slot in hashes and hashes[slot] != digest:
                before, after = hashes[slot], digest
                fields.append("thumbnail" if thumb_source == "youtube" else "thumbnail_file")
            hashes[slot] = digest
        if fields:
            changes.append(dict(_identity(row), observed_at=stamp, changes=fields, source=source,
                                before_title=prior[0], before_title_source=prior[1], after_title=title,
                                before_thumbnail=before, after_thumbnail=after,
                                thumbnail_source=thumb_source if after else None))
        if title:
            last = (title, source)
            if source != "local_edit":
                creator = (title, source)
        observations.append(dict(observed_at=stamp, source=source, published_at=published,
                                 published_time=precise, capture_zone=item.get("capture_zone"),
                                 age_days=age if age is not None and age >= 0 else None, age_hours=hours,
                                 views=item.get("views"), title=title, thumbnail_url=url,
                                 thumbnail_sha256=digest, thumbnail_source=thumb_source, changes=fields))
    return observations, changes


def _fetch_image(key, item, result):
    import source_subscriptions as sources
    import http.client

    url = f"https://i.ytimg.com/vi/{key}/hqdefault.jpg"
    result["thumbnail_requests"] += 1
    try:
        with sources.public_http_open(url, timeout=8, deadline=time.monotonic() + 8,
                                      follow_redirects=False) as response:
            data = response.read((2 << 20) + 1)
        if not data.startswith(b"\xff\xd8\xff") or len(data) > 2 << 20:
            raise ValueError
        item.update(thumbnail_url=url, thumbnail_source="youtube",
                    thumbnail_sha256=hashlib.sha256(data).hexdigest())
    except (OSError, ValueError, sources.ServiceError, http.client.HTTPException):
        _issue(result, key, "thumbnail_unavailable", "Could not check the thumbnail.")


class _CheckBackend:
    """Forward the CLI check's subprocess into the helper with cooperative cancellation."""
    def __init__(self, backend, cancelled):
        self.backend = backend
        self.is_set = cancelled

    def __getattr__(self, name):
        return getattr(self.backend, name)

    def _run_subprocess(self, command, **kwargs):
        return self.backend._run_subprocess(command, cancel_event=self, **kwargs)


def _checks(rows, blocked, result, backend, cancelled):
    """Yield rows in order. A blocked row never reaches YouTube or the pacer."""
    import uoink_cli
    import youtube_metadata

    if not rows or cancelled():
        return
    if all(r["video_id"] in blocked for r in rows):
        for row in rows:
            if cancelled():
                return
            yield row, {"blocked": blocked[row["video_id"]]}, None
        return
    api = youtube_metadata.configured_client()
    if api is not None:
        # Share one client (including its failure state) across Data API batches.
        for start in range(0, len(rows), youtube_metadata.BATCH_SIZE):
            if cancelled() or api.failure:
                return
            chunk = rows[start:start + youtube_metadata.BATCH_SIZE]
            ids = [r["video_id"] for r in chunk if r["video_id"] not in blocked]
            facts = api.lookup(ids, cancelled=cancelled) if ids else {}
            result.update(lookups=api.video_lookups, api_requests=api.requests)
            stamp = _now()
            for row in chunk:
                if row["video_id"] in blocked:
                    yield row, {"blocked": blocked[row["video_id"]]}, None
                    continue
                if row["video_id"] not in facts:
                    return
                yield row, facts[row["video_id"]], stamp
        return
    backend = backend or uoink_cli.backend()
    for row in rows:
        if cancelled():
            return
        if row["video_id"] in blocked:
            yield row, {"blocked": blocked[row["video_id"]]}, None
            continue
        pause = uoink_cli._youtube_pause(backend)
        if pause:
            yield row, dict(code=pause.get("code") or "bot_check",
                            retry_after_seconds=pause.get("seconds_left")), None
            return
        kind = "short" if row["source_type"] == "short_video" else "video"
        result["lookups"] += 1
        try:
            facts = uoink_cli._youtube_lookup(_CheckBackend(backend, cancelled), kind, _url(row["video_id"]))
        except Exception:
            if cancelled():
                return
            raise
        yield row, facts, _now()


_STOPS = {"bot_check", "rate_limited", "busy", "pace", "api_quota", "invalid_api_key",
          "api_error", "network", "invalid_response", "failed"}


def _record(action, root, roots, backend, result, rows, offset, thumbnails, cancelled):
    result.update(processed=0, added=0, unchanged=0, skipped=0, hidden=0, issues=[], cancelled=False,
                  lookups=0, api_requests=0, thumbnail_requests=0)
    fresh = action == "refresh"
    blocked = {}
    if fresh:
        # Only a save that is confirmed visible may send its ID to YouTube.
        for row in rows:
            try:
                _sidecar(row, roots)
            except _Hidden:
                blocked[row["video_id"]] = "hidden"
            except _BAD_FILE:
                blocked[row["video_id"]] = "capture_unavailable"
    stream = (_checks(rows, blocked, result, backend, cancelled) if fresh else
              ((row, None, None) for row in rows))
    for row, facts, stamp in stream:
        if cancelled():
            break
        key = row["video_id"]
        if fresh and facts.get("blocked"):
            if facts["blocked"] == "hidden":
                result["hidden"] += 1
            else:
                _issue(result, key, "capture_unavailable", "Could not confirm this save is visible.")
            result["skipped"] += 1
            result["processed"] += 1
            continue
        if fresh:
            code = facts.get("code")
            if code or facts.get("alive") is not True:
                wait = _views(facts.get("retry_after_seconds"))
                _issue(result, key, code or "unconfirmed", "YouTube could not confirm all details.",
                       **({"retry_after_seconds": wait} if wait is not None else {}))
                if facts.get("alive") is not True:
                    if code in _STOPS:
                        break
                    result["skipped"] += 1
                    result["processed"] += 1
                    continue
            source = "youtube_data_api" if facts.get("metadata_source") == "youtube_data_api" else "yt_dlp"
            item = dict(source=source, observed_at=stamp,
                        published_at=_day(facts.get("published")), views=_views(facts.get("views")),
                        title=_text(facts.get("title")), thumbnail_url=None,
                        thumbnail_source=None, thumbnail_sha256=None)
            if thumbnails and not cancelled():
                _fetch_image(key, item, result)
        else:
            try:
                item, ignored = _saved(row, roots)
                if ignored:
                    _issue(result, key, "thumbnail_unavailable",
                           "Could not read the saved thumbnail. The counts were kept.")
            except _Hidden:
                result["hidden"] += 1
                result["skipped"] += 1
                result["processed"] += 1
                continue
            except _BAD_FILE:
                _issue(result, key, "capture_unavailable", "Could not read a dated capture.")
                result["skipped"] += 1
                result["processed"] += 1
                continue
        try:
            added = _append(root, key, item)
            result["added" if added else "unchanged"] += 1
        except _BAD_FILE:
            _issue(result, key, "history_unavailable", "Could not update this video's history.")
            result["skipped"] += 1
        result["processed"] += 1
    end = offset + result["processed"]
    result.update(next_offset=end if end < result["total"] else None, cancelled=bool(cancelled()))
    return result


def _opening(side):
    entries = side.get("transcript")
    if not isinstance(entries, list):
        return None
    cues = []
    for entry in entries[:100]:
        if not isinstance(entry, dict) or _hidden(entry):
            continue
        start, end = entry.get("start"), entry.get("end")
        text = _text(entry.get("text"), 360)
        if (type(start) in (int, float) and 0 <= start < 30 and text
                and (end is None or (type(end) in (int, float) and start < end <= 60))
                and not re.fullmatch(r"[\[(].{1,50}[\])]", text)):
            cues.append((start, text))
    cues.sort(key=lambda cue: cue[0])
    if not cues or cues[0][0] > 15:
        return None
    text = " ".join(t for _, t in cues)[:360]
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    if "?" in first or re.match(r"^(why|how|what|where|when|who|can|could|would|do|did|have)\b", first, re.I):
        pattern = "Question"
    elif re.search(r"\b(?:I|we) (?:tried|tested|spent|built|made|challenged)\b", first, re.I):
        pattern = "First-person test or story"
    elif re.search(r"\b(?:you'll learn|show you|how to|by the end)\b", first, re.I):
        pattern = "Promise"
    elif re.search(r"\d", first):
        pattern = "Number"
    else:
        pattern = "Statement"
    return dict(start_seconds=cues[0][0], text=text, pattern=pattern)


def _question(text):
    # Keep the word order and negation. Merge small wording changes, not broad topics.
    match = re.search(r"[^.!?？\n]{3,240}[?？]", text)
    if not match:
        return None
    question = match[0].strip()
    words = re.findall(r"[\w']+", question.casefold())
    replacements = {"which": "what", "using": "use", "used": "use"}
    tokens = tuple(replacements.get(w, w) for w in words if w not in
                   {"a", "the", "are", "do", "does", "you", "please", "your"})
    if not tokens or len("".join(tokens)) < 4:
        return None
    return tokens, question


def _questions(groups, result, row, side):
    comments = side.get("comments")
    if not isinstance(comments, list) or not comments:
        return
    result["videos_with_comments"] += 1
    key, channel = row["video_id"], _channel_id(side)
    seen = set()
    for entry in comments[:500]:
        if result["comments_scanned"] >= _MAX_COMMENTS:
            break
        result["comments_scanned"] += 1
        if (not isinstance(entry, dict) or _hidden(entry)
                or entry.get("author_is_uploader") is True or entry.get("is_uploader") is True):
            continue
        if channel and channel in (entry.get("author_id"), entry.get("author_channel_id")):
            continue
        cid = entry.get("id")
        if (not isinstance(cid, str) or len(cid) > 160 or cid in seen
                or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)?", cid)):
            continue
        seen.add(cid)
        found = _question(_text(entry.get("text"), 1000) or "")
        if not found:
            continue
        tokens, text = found
        groups[tokens][key].append(dict(video_id=key, comment_id=cid, text=text,
                                        url=_url(key) + "&lc=" + cid))


def _recurring(groups, limit):
    recurring = []
    for videos in groups.values():
        if len(videos) < 2:
            continue
        examples = [comments[0] for comments in videos.values()][:10]
        for comments in videos.values():
            if len(examples) >= 10:
                break
            examples.extend(comments[1:11-len(examples)])
        recurring.append(dict(question=examples[0]["text"], video_count=len(videos),
                              comment_count=sum(map(len, videos.values())), examples=examples))
    recurring.sort(key=lambda q: (-q["video_count"], -q["comment_count"], q["question"]))
    return recurring[:limit]


def _format(row, side):
    """Name a format only from evidence. A length over three minutes rules out a Short."""
    if row["source_type"] == "short_video" or side.get("source_type") == "short_video":
        return "short", "short_tag"
    for link in library_lookup._stored_links(side):
        try:
            if urlsplit(link).path.startswith("/shorts/"):
                return "short", "shorts_link"
        except ValueError:
            continue
    length = side.get("duration_seconds")
    if length is None:
        length = side.get("duration")
    if type(length) in (int, float) and math.isfinite(length) and length > _SHORT_MAX_SECONDS:
        return "video", "length"
    return "unconfirmed", None


def _fits(other, hours):
    """Whether a peer measurement can be the same age as a target known to the hour.

    A peer known to the hour must be within 10%, exactly as the hour comparison
    requires, so an age that comparison rejected never returns by calendar day.
    A date-only peer on calendar day d is somewhere from (d-1)*24 to (d+1)*24 hours.
    """
    if hours is None:
        return True
    low, high = hours * (1 - _NEAR), hours * (1 + _NEAR)
    if other.get("age_hours") is not None:
        return low <= other["age_hours"] <= high
    day = other["age_days"]
    return (day - 1) * 24 <= high and low <= (day + 1) * 24


def _by_day(target, age, peers, days, budget, hours=None):
    """Compare the same calendar day early on. At day ten and up allow 10% either way.

    `days` is the sorted list of days with measurements, so only days that exist
    are visited. With `hours` the target's exact age filters every peer.
    """
    tolerance = age // 10
    window = days[bisect.bisect_left(days, age - tolerance):bisect.bisect_right(days, age + tolerance)]
    nearest = {}
    for day in sorted(window, key=lambda d: (abs(d - age), d)):
        for key, other in peers[day].items():
            if budget[0] <= 0:
                return nearest
            budget[0] -= 1
            if key == target or key in nearest or not _fits(other, hours):
                continue
            nearest[key] = other
            if len(nearest) == 20:
                return nearest
    return nearest


def _by_hours(target, hours, peers, budget):
    """Within 10% of the exact age, the nearest measurement of each peer, nearest peers first.

    Walk outward from the target's age and stop at 20 peers, so the work does not
    grow with every measurement inside the window.
    """
    low, high = hours * (1 - _NEAR), hours * (1 + _NEAR)
    right = bisect.bisect_left(peers, (hours,))
    left = right - 1
    best = {}
    while len(best) < 20 and budget[0] > 0:
        before = left >= 0 and peers[left][0] >= low
        after = right < len(peers) and peers[right][0] <= high
        if not (before or after):
            break
        if before and (not after or hours - peers[left][0] <= peers[right][0] - hours):
            age, key, sample = peers[left]
            left -= 1
        else:
            age, key, sample = peers[right]
            right += 1
        budget[0] -= 1
        if key != target and key not in best:
            best[key] = (abs(age - hours), sample)
    chosen = sorted(best.items(), key=lambda kv: (kv[1][0], kv[0]))
    return {key: sample for key, (_, sample) in chosen}


def _ratio(views, midpoint):
    """Views over the median, rounded down to two decimals.

    Rounding down keeps 1.996 and 1.99999 below 2 wherever the ratio is shown
    with two decimals, and never lifts a video over the outlier line.
    """
    return math.floor(Fraction(views) * 100 / Fraction(midpoint)) / 100


def _latest(video, samples):
    """Describe the latest creator evidence, with no comparison yet."""
    creator = [s for s in samples if s["source"] != "local_edit"]
    latest = creator[-1] if creator else {}
    # The creator's title as of each measurement. A local edit is never creator evidence.
    titles, current = {}, None
    for sample in creator:
        current = sample["title"] or current
        titles[id(sample)] = current
    # A rename of the saved copy since its last capture.
    local = None
    for sample in reversed(samples):
        if sample["source"] == "saved":
            break
        if sample["source"] == "local_edit" and sample["title"]:
            local = sample["title"]
            break
    video.update(observations=len(samples), observed_at=latest.get("observed_at"),
                 age_days=latest.get("age_days"), age_hours=latest.get("age_hours"),
                 views=latest.get("views"), title=current or video["title"], local_title=local,
                 comparison=None, estimate=False, uncertain=False, comparison_is_historical=False,
                 latest_title=None, latest_observed_at=None, latest_views=None,
                 baseline=[], baseline_count=0, baseline_views=None, ratio=None, outlier=False,
                 outlier_suppressed=False, suppression_reason=None, suppression_reasons=[])
    return creator, latest, titles, current


def _compare(video, samples, cohort, reasons, budget):
    """Most recent comparable age, one measurement per peer, never the target.

    Use exact hours when the publish time and capture zone are known, at any age.
    Otherwise compare UTC calendar days. Those are estimates: day d is anywhere from
    (d-1)*24 to (d+1)*24 hours, so day 3 or earlier never marks an outlier. A target
    known to the hour only adds date-only peers whose possible ages fit; peers known
    to the hour must always be within 10%. Format and channel that are not confirmed
    still give a ratio against possible peers, but never a definitive outlier.
    """
    creator, latest, titles, current = _latest(video, samples)
    target = video["video_id"]
    tried = set()

    def settle(sample, basis, nearest):
        """Record a comparison. True once it has a usable baseline."""
        age, exact = sample["age_days"], sample.get("age_hours")
        baseline = [dict(video_id=k, age_days=p["age_days"], age_hours=p.get("age_hours"),
                         views=p["views"], observed_at=p["observed_at"]) for k, p in nearest.items()]
        rough = basis == "days"
        historical = sample is not latest
        found = dict(observed_at=sample["observed_at"], views=sample["views"], age_days=age,
                     age_hours=exact, comparison=basis, estimate=rough, uncertain=rough and age < 7,
                     title=titles[id(sample)], comparison_is_historical=historical,
                     latest_title=current if historical else None,
                     latest_observed_at=latest["observed_at"] if historical else None,
                     latest_views=latest["views"] if historical else None,
                     baseline=baseline, baseline_count=len(baseline))
        if not video["baseline_count"]:
            video.update(found)
        if len(baseline) < 3:
            return False
        midpoint = median(p["views"] for p in baseline)
        if midpoint == 0:
            return False
        high = sample["views"] >= 2*midpoint
        why = list(reasons) + (["rough_age"] if rough and age <= _ROUGH_DAYS else [])
        video.update(found, baseline_views=midpoint, ratio=_ratio(sample["views"], midpoint),
                     outlier=high and not why, outlier_suppressed=high and bool(why),
                     suppression_reason=why[0] if high and why else None,
                     suppression_reasons=why if high else [])
        return True

    for sample in reversed(creator):
        if sample["views"] is None:
            continue
        age, exact = sample["age_days"], sample.get("age_hours")
        if exact is not None and exact >= 1:
            if ("hours", exact) in tried:
                continue
            tried.add(("hours", exact))
            nearest = _by_hours(target, exact, cohort["hours"], budget)
            if budget[0] <= 0 or settle(sample, "hours", nearest):
                return
            if age and len(nearest) < 20:
                # Only date-only peers can add to it. Hour peers outside 10% never can.
                extra = _by_day(target, age, cohort["loose"], cohort["loose_days"], budget, exact)
                if budget[0] <= 0:
                    return
                if extra:
                    for key, other in extra.items():
                        if len(nearest) < 20:
                            nearest.setdefault(key, other)
                    if settle(sample, "days", nearest):
                        return
        elif age and ("days", age) not in tried:
            tried.add(("days", age))
            # An age under an hour is too early for hours, but still rules out hour peers beyond 10%.
            nearest = _by_day(target, age, cohort["days"], cohort["day_list"], budget, exact)
            if budget[0] <= 0 or settle(sample, "days", nearest):
                return


def _report(root, roots, result, rows, offset, limit, cancelled):
    result.update(issues=[], hidden=0, observations=0, comments_scanned=0, videos_with_comments=0)
    caveats = [
        "Each video uses its latest comparable age since upload. Day zero is too early to compare by date.",
        "An outlier has at least twice the median views of 3 to 20 other saved videos from the same confirmed "
        "channel and format. Ages must match within 10%. Each peer contributes its nearest measurement once.",
        "Ages use hours when the publish time and capture time zone are known. Otherwise ages are UTC calendar "
        "days, which are estimates: day 3 can be anywhere from 48 to 96 hours. A date-only age of 3 days or "
        "less never marks an outlier.",
        "The opening labels describe timed words in the first 30 seconds. They cannot explain why a video did well.",
        "Saved comments are a sample. We scan up to 500 per video and 50,000 total, skip known uploaders and "
        "match similar wording across videos. Some uploader flags are missing. Each group shows up to 10 examples.",
        "A thumbnail change compares two checked YouTube images from the same address. Saved files from the same "
        "address that differ are a possible change, because saving can re-encode the image. A new address alone "
        "is not a change.",
        "Title changes on a saved copy without a new capture are local edits, not changes by the creator.",
    ]
    if len(rows) > _MAX_VIDEOS:
        caveats.append("This report covers the first 1,000 videos by ID. Choose a smaller shelf for the rest.")
    videos, changes, hooks = [], [], []
    groups = defaultdict(lambda: defaultdict(list))
    peers = defaultdict(lambda: defaultdict(dict))
    loose = defaultdict(lambda: defaultdict(dict))
    exact = defaultdict(list)
    channels = defaultdict(list)
    members = defaultdict(set)
    fallback = unconfirmed = limited = False
    for row in rows[:_MAX_VIDEOS]:
        if cancelled():
            return _error("cancelled", "Report cancelled.")
        if result["observations"] >= 50000:
            caveats.append("This report stopped after 50,000 observations. Choose a smaller shelf.")
            break
        key = row["video_id"]
        try:
            side, _, _ = _sidecar(row, roots)
        except _Hidden:
            # A save hidden after its snapshot keeps its file, but never its report.
            result["hidden"] += 1
            continue
        except _BAD_FILE:
            side = {}
            _issue(result, key, "capture_unavailable", "Could not read the saved capture.")
        try:
            items = _read(root, key)
        except _BAD_FILE:
            items = []
            _issue(result, key, "history_unavailable", "Could not read this video's history.")
        observations, edits = _timeline(items, row)
        changes.extend(edits)
        result["observations"] += len(observations)
        _questions(groups, result, row, side)
        video = _identity(row)
        kind, evidence = _format(row, side)
        cid = _channel_id(side)
        video.update(format=kind, format_evidence=evidence, channel_confirmed=cid is not None)
        unconfirmed = unconfirmed or kind == "unconfirmed"
        # Unconfirmed evidence still finds possible peers, but never proves an outlier.
        reasons = ["unconfirmed_format"] if kind == "unconfirmed" else []
        name = video["channel"]
        if not cid and name and name.casefold() not in ("unknown", "unknown channel", "n/a"):
            cid = "name:" + name.casefold()
            fallback = True
            reasons.append("channel_unconfirmed")
        cohort = (cid, kind)
        if cid:
            for sample in observations:
                if sample["views"] is None:
                    continue
                members[cohort].add(key)
                if sample["age_hours"] is not None:
                    exact[cohort].append((sample["age_hours"], key, sample))
                if sample["age_days"]:
                    peers[cohort][sample["age_days"]][key] = sample
                    if sample["age_hours"] is None:
                        loose[cohort][sample["age_days"]][key] = sample
        videos.append((video, cohort, observations, _opening(side), reasons))
    for samples in exact.values():
        samples.sort(key=lambda entry: entry[:2])
    indexes = {cohort: dict(days=peers[cohort], day_list=sorted(peers[cohort]), loose=loose[cohort],
                            loose_days=sorted(loose[cohort]), hours=exact[cohort]) for cohort in members}
    if fallback:
        caveats.append("Some captures lack a channel ID. Matching those by name can combine different channels, "
                       "so they are never called outliers.")
    if unconfirmed:
        caveats.append("Some videos have no Shorts tag or link and no length over 3 minutes. They are compared "
                       "only with each other, may include Shorts and are never called outliers.")
    if result["issues"]:
        caveats.append("Some files could not be read. The report uses the remaining evidence.")
    outliers, comparable, suppressed = [], 0, 0
    budget = [_MATCH_STEPS]
    for video, cohort, observations, opening, reasons in videos:
        if cancelled():
            return _error("cancelled", "Report cancelled.")
        others = len(members[cohort]) - (video["video_id"] in members[cohort])
        if not others or budget[0] <= 0:
            _latest(video, observations)
        else:
            _compare(video, observations, indexes[cohort], reasons, budget)
        if budget[0] <= 0:
            # A comparison cut short could use other than the nearest peers. Show none.
            limited = True
            _latest(video, observations)
        comparable += video["ratio"] is not None
        suppressed += video["outlier_suppressed"]
        if video["outlier"]:
            outliers.append(video)
            channels[cohort[0]].append(video)
            if opening:
                hooks.append(dict(_identity(video), **opening, ratio=video["ratio"]))
                hooks[-1]["url"] += f'&t={int(opening["start_seconds"])}s'
    if limited:
        caveats.append("Comparisons stopped at the work limit. Some videos show no comparison. "
                       "Choose a smaller shelf.")
    if not comparable:
        caveats.append("No usable baseline yet. Save dated counts from at least four videos at similar ages.")
    repeated = [dict(channel=group[0]["channel"], count=len(group), video_ids=[v["video_id"] for v in group])
                for group in channels.values() if len(group) > 1]
    repeated.sort(key=lambda group: -group["count"])
    outliers.sort(key=lambda video: -video["ratio"])
    hooks.sort(key=lambda hook: -hook["ratio"])
    changes.sort(key=lambda change: change["observed_at"], reverse=True)
    result.update(analyzed=len(videos), comparable=comparable, outlier_count=len(outliers),
                  suppressed_count=suppressed, comparison_limited=limited,
                  changed_count=len({c["video_id"] for c in changes}),
                  creator_changed_count=len({c["video_id"] for c in changes
                                             if {"title", "thumbnail"} & set(c["changes"])}),
                  videos=[v[0] for v in videos[offset:offset+limit]], outliers=outliers[:limit],
                  repeat_channels=repeated[:limit], changes=changes[:limit], hooks=hooks[:limit],
                  questions=_recurring(groups, limit), caveats=caveats,
                  next_offset=offset+limit if offset+limit < len(videos) else None)
    return result


def dispatch(action: str, payload: dict, *, cancelled=None, backend=None) -> dict:
    """Run a bounded action. Only an explicit refresh may contact YouTube."""
    if not isinstance(action, str) or action not in _DEFAULTS or not isinstance(payload, dict):
        return _error("bad_request", "Choose snapshot, report, refresh or timeline.")
    allowed = {"limit", "shelf", "offset"}
    if action in ("refresh", "timeline"):
        allowed.add("video_id")
    if action == "refresh":
        allowed.add("thumbnails")
    shelf = payload.get("shelf", "")
    limit, offset = payload.get("limit", _DEFAULTS[action]), payload.get("offset", 0)
    key, thumbnails = payload.get("video_id"), payload.get("thumbnails", False)
    if (payload.keys() - allowed or not isinstance(shelf, str) or len(shelf) > 200
            or type(limit) is not int or not 1 <= limit <= (1000 if action == "snapshot" else 100)
            or type(offset) is not int or not 0 <= offset <= 50000 or type(thumbnails) is not bool):
        return _error("bad_request", "Check the shelf, limit, offset and action options.")
    if ("video_id" in payload or action == "timeline") and (not isinstance(key, str) or not _VIDEO.fullmatch(key)):
        return _error("bad_request", "Choose a saved YouTube video.")
    cancelled = cancelled or (lambda: False)
    shelf = " ".join(shelf.split())
    try:
        import provenance
        if backend is None:
            import _platform
            import uoink_install_isolation as isolation
            binding = isolation.current_binding() or isolation.resolve_from_process(argv=[])
            if binding:
                root = binding.profile
                first = storage.StorageSubtree(root, "output")
            else:
                root = _platform.user_data_dir()
                first = None
        else:
            root = Path(backend.DATA_ROOT)
            output = Path(backend.DESKTOP_ROOT)
            first = storage.StorageSubtree(root, "output") if output == root / "output" else output
        # The output folder first, then every root the active profile trusts
        # (Podcasts, the Desktop folders and a configured output folder).
        roots = [first] if first is not None else []
        for extra in provenance.index_sidecar_roots(root / "index.db"):
            if all(os.fspath(extra) != os.fspath(seen) for seen in roots):
                roots.append(extra)
        roots = tuple(roots)
        rows = _rows(root, shelf, key)
    except (*_BAD_FILE, sqlite3.Error):
        return _error("library_unreadable", "Could not read the library index.")
    if key and not rows:
        return _error("not_found", "This YouTube video is not saved on the selected shelf.")
    result = dict(ok=True, action=action, shelf=shelf, total=len(rows))
    if action == "report":
        return _report(root, roots, result, rows, offset, limit, cancelled)
    if action == "timeline":
        try:
            _sidecar(rows[0], roots)
        except _Hidden:
            return _error("not_found", "This YouTube video is not saved on the selected shelf.")
        except _BAD_FILE:
            pass  # The report shows history beside an unreadable capture too.
        try:
            observations, _ = _timeline(_read(root, key), rows[0])
        except _BAD_FILE:
            return _error("history_unavailable", "Could not read this video's history.")
        result.update(_identity(rows[0]), total=len(observations),
                      observations=observations[::-1][offset:offset+limit],
                      next_offset=offset+limit if offset+limit < len(observations) else None)
        return result
    return _record(action, root, roots, backend, result, rows[offset:offset+limit], offset, thumbnails, cancelled)
