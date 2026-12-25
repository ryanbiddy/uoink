"""Podcast feed, episode, audio, and corpus support.

Uoink watches registered RSS feeds for episode metadata. Feed registration
does not authorize audio processing: ``auto_ingest`` is a separate per-feed
opt-in, off by default, for downloading, transcribing, and publishing episodes
discovered while that flag is enabled.

Compute (locked policy: model-agnostic + local-first):
- RSS XML parsing uses Python's stdlib xml.etree.ElementTree -- no
  new vendored dependency. Sticks to RSS 2.0 + Atom 1.0 element names
  (the two formats that cover 99%+ of feeds in the wild).
- Polling is a plain HTTP GET with conditional ETag / If-Modified-Since
  headers when the feed previously returned them, so a daily news
  podcast doesn't re-download an unchanged feed body on every poll.

This module owns parsing, persistence, due-feed selection, audio download, and
the transcript-to-corpus bridge. The 30-second scheduler and HTTP/MCP
transports live in server.py and uoink_mcp_tools.py."""

from __future__ import annotations

import uoink_usage

from collections import Counter
from contextlib import ExitStack
import hashlib
import http.client
import math
import json
import transcript_review
import logging
import os
import sys
import re
import sqlite3
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import source_subscriptions
from moments import citation_link
from uoink_core.storage import (
    WINDOWS_MAX_PATH, LibraryPathError, PathTooLongError, StorageSubtree, atomic_output, checked_path,
    ensure_parent, open_regular, read_checked_bytes,
)

log = logging.getLogger("uoink.podcasts")

# Bounded enum for the episode status flow. The dashboard renders
# 'new' as an unread chip; 'queued' once the user opts in to download;
# 'downloaded' + 'transcribed' as the audio + transcript
# pipeline progresses; 'ignored' if the user dismisses.
EPISODE_STATUS_NEW = "new"
EPISODE_STATUS_QUEUED = "queued"
EPISODE_STATUS_DOWNLOADED = "downloaded"
EPISODE_STATUS_TRANSCRIBED = "transcribed"
EPISODE_STATUS_IGNORED = "ignored"
_EPISODE_STATUSES = (
    EPISODE_STATUS_NEW, EPISODE_STATUS_QUEUED, EPISODE_STATUS_DOWNLOADED,
    EPISODE_STATUS_TRANSCRIBED, EPISODE_STATUS_IGNORED,
)

# Cap how many episodes we materialise per poll so a freshly-added feed with
# 800 back-episodes cannot flood local storage. The feed's latest 50 entries
# are retained; this release has no back-catalog load-more path.
_EPISODES_PER_POLL_CAP = 50

# Per-source safety caps from the Living Library decision record. The first
# opt-in may enroll at most 25 already-known episodes, and no source may start
# more than 10 new ingests on one UTC day.
AUTO_INGEST_BACK_CATALOG_CAP = 25
AUTO_INGEST_DAILY_CAP = 10

# Polite HTTP timeout for feed GETs. Most podcasts host on Libsyn /
# Megaphone / direct hosting; 8 seconds is generous for an XML body.
_FEED_FETCH_TIMEOUT_SEC = 8.0

# User-Agent so podcast hosts can see who's polling. Important for
# politeness + rate-limit tracking.
_FEED_USER_AGENT = "Uoink/3.1 (+https://uoink.video)"


def _now_iso() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def _validate_feed_url(raw: str) -> str | None:
    """Conservative: http(s) only, valid host, non-empty path. We don't
    actually fetch here -- the caller calls poll_feed() which does the
    GET. The validator just blocks attacker-shaped inputs from reaching
    urlopen."""
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw:
        return None
    # Reject dangerous schemes BEFORE the no-scheme branch below
    # promotes anything to https://. Belt-and-suspenders: urlparse alone
    # would pass `javascript:alert(1)` once it gets prefixed to
    # `https://javascript:alert(1)` (hostname=javascript looks valid).
    lower = raw.lower()
    for bad in ("javascript:", "data:", "vbscript:", "file:", "ftp:",
                 "mailto:", "blob:"):
        if lower.startswith(bad):
            return None
    if "://" not in raw:
        raw = "https://" + raw
    try:
        u = urlparse(raw)
    except ValueError:
        return None
    if u.scheme not in ("http", "https"):
        return None
    if u.username is not None or u.password is not None:
        return None
    host = (u.hostname or "")
    if not host or len(host) > 253:
        return None
    try:
        port = u.port
    except ValueError:
        return None
    host = host.lower()
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc += f":{port}"
    return f"{u.scheme}://{netloc}" + (u.path or "/") + (
        f"?{u.query}" if u.query else "")


# ---- feed CRUD ----------------------------------------------------------
def add_feed(idx, feed_url: str, *, poll_interval_min: int = 60,
             auto_ingest: bool = False, title: str | None = None, enabled: bool = True) -> dict:
    """Insert + return a fresh feed row. UNIQUE constraint on feed_url
    prevents duplicate registration. Returns an existing row's dict
    when the URL is already in the table -- idempotent add."""
    canonical = _validate_feed_url(feed_url)
    if not canonical:
        raise ValueError("feed_url must be a valid http(s) URL")
    interval = max(15, min(int(poll_interval_min or 60), 1440))
    with idx.write_transaction() as conn:
        # Phase 3: once the source tables exist, the old boolean can no longer
        # opt a feed in. The feed is projected as an off standing source; consent
        # needs the confirmed set_source_consent operation and its receipt.
        managed = _subscriptions().tables_present(conn)
        stored_auto_ingest = 0 if managed else (1 if auto_ingest else 0)
        cur = conn.execute(
            "INSERT OR IGNORE INTO podcast_feeds "
            "(feed_url, poll_interval_min, auto_ingest, added_at, title, enabled) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (canonical, interval, stored_auto_ingest, _now_iso(), title, int(enabled)))
        if cur.rowcount == 0:
            # Already present; return that row.
            row = conn.execute(
                "SELECT * FROM podcast_feeds WHERE feed_url=?",
                (canonical,)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM podcast_feeds WHERE id=?",
                (cur.lastrowid,)).fetchone()
        result = dict(row) if row else {}
        if result and managed:
            result["source_id"] = _subscriptions().legacy_register(
                conn, kind="podcast_rss", url=result["feed_url"],
                feed_id=int(result["id"]), interval=interval, display_name=result.get("title"),
                detection_enabled=bool(result.get("enabled", 1)))
            if auto_ingest:
                result["consent_required"] = True
    return result


def get_feed(idx, feed_id: int) -> dict | None:
    with idx._lock:
        row = idx._conn.execute(
            "SELECT * FROM podcast_feeds WHERE id=?", (feed_id,)).fetchone()
    return dict(row) if row else None


def _episode_date_sql(idx, prefix="") -> str:
    # A read-only client may open the library before the upgraded helper
    # runs migration 0040. Keep that read local, without writing a backfill.
    if getattr(idx, "_existing_read_only", False) and idx.schema_version() < 40:
        return f"uoink_podcast_date_ms({prefix}published_at)"
    return f"{prefix}published_at_ms"


def list_feeds(idx, *, enabled_only: bool = False) -> list[dict]:
    # Dashboard suggestions run alongside Activity, which installs a Python
    # progress handler on this same SQLite connection. Serialize all reads.
    with idx._lock:
        return _list_feeds_locked(idx, enabled_only=enabled_only)


def _list_feeds_locked(idx, *, enabled_only: bool) -> list[dict]:
    managed = _subscriptions().tables_present(idx._conn)
    sql = (
        "SELECT f.*, e.title AS last_episode_title, e.published_at AS latest_episode_published_at, "
        "(SELECT COUNT(*) FROM podcast_episodes WHERE feed_id=f.id) AS episode_count "
        "FROM podcast_feeds f "
        "LEFT JOIN podcast_episodes e ON e.id=(SELECT id FROM podcast_episodes WHERE feed_id=f.id "
        f"ORDER BY {_episode_date_sql(idx)} DESC, id DESC LIMIT 1)"
    )
    filters = []
    if enabled_only:
        filters.append("f.enabled=1")
    if managed:
        filters.append("NOT EXISTS (SELECT 1 FROM source_subscriptions s "
                       "WHERE s.legacy_feed_id=f.id AND s.archived=1)")
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    sql += " ORDER BY f.added_at DESC, f.id DESC"
    rows = idx._conn.execute(sql).fetchall()
    feeds = [dict(r) for r in rows]
    for feed in feeds:
        if not _channel_title(feed.get("title")) or feed["title"] == feed["feed_url"]:
            feed["title"] = urlparse(feed["feed_url"]).hostname or feed["feed_url"]
    if feeds and managed:
        follow = "s.follow_feed" if idx.schema_version() >= 39 else "0"
        cursors = {fid: (success, scheduled) for fid, success, scheduled in idx._conn.execute(
            "SELECT s.legacy_feed_id, MAX(c.last_poll_success_ms), "
            f"MAX(s.detection_enabled AND (s.consent_epoch>0 OR {follow})) FROM source_subscriptions s "
            "JOIN source_detection_cursors c USING(source_id) WHERE s.legacy_feed_id IS NOT NULL "
            "GROUP BY s.legacy_feed_id")}
        for feed in feeds:
            ms, scheduled = cursors.get(feed["id"], (None, feed["enabled"]))
            feed["scheduled_checks"] = bool(scheduled)
            if ms is not None:
                success = datetime.fromtimestamp(ms / 1000, timezone.utc)
                legacy = _parse_poll_timestamp(feed.get("last_polled_at"))
                if legacy is None or success > legacy:
                    feed["last_polled_at"] = success.isoformat().replace("+00:00", "Z")
    return feeds


class ManagedBySubscription(ValueError):
    """The feed is a Phase 3 standing source; the old boolean route cannot
    change its consent (contract phase3-v1-2026-09-07, "Consent and
    enrollment": consent needs a user-confirmed operation and a receipt)."""

    def __init__(self, source_id: str):
        super().__init__(
            "standing capture consent for this feed is managed by source "
            "subscriptions; use set_source_consent")
        self.source_id = source_id


def _subscriptions():
    """Lazy import: podcasts.py stays importable on trees without Phase 3."""
    import source_subscriptions  # noqa: WPS433
    return source_subscriptions


def apple_link_ids(url: str) -> tuple[str, str | None] | None:
    canonical = _validate_feed_url(url)
    parsed = urlparse(canonical or "")
    if parsed.hostname != "podcasts.apple.com":
        return None
    show = re.search(r"/id([0-9]+)/*$", parsed.path)
    if not show:
        return None
    episode = parse_qs(parsed.query, keep_blank_values=True).get("i", [None])[0]
    return show[1], episode


def resolve_apple_podcast(show_id: str, episode_id: str | None) -> tuple[str, str | None, dict | None]:
    params = {"id": show_id}
    if episode_id is not None:
        if not re.fullmatch(r"[0-9]+", episode_id):
            raise ValueError("That Apple Podcasts link has an invalid episode ID.")
        params.update(entity="podcastEpisode", limit="200")
    url = "https://itunes.apple.com/lookup?" + urlencode(params)
    try:
        with source_subscriptions.public_http_open(
                url, headers={"User-Agent": _FEED_USER_AGENT, "Accept": "application/json"}, timeout=5) as resp:
            raw = resp.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("Response too large")
        results = json.loads(raw)["results"]
        if not isinstance(results, list):
            raise ValueError("Invalid results")
    except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError, source_subscriptions.ServiceError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
        raise ValueError("Couldn't look up that show on Apple Podcasts. Try again later.") from exc
    rows = [r for r in results if isinstance(r, dict)
            and (r.get("collectionId") is None or str(r["collectionId"]) == show_id)]
    show = next((r for r in rows if r.get("feedUrl") and r.get("kind") in (None, "podcast")
                 and r.get("wrapperType") != "podcastEpisode"), None)
    if show is None or not _validate_feed_url(show["feedUrl"]):
        raise ValueError("Apple Podcasts didn't return a feed for that show.")
    episode = None
    if episode_id is not None:
        episode = next((r for r in rows if r is not show and str(r.get("trackId")) == episode_id), None)
        if episode is None:
            raise ValueError("Apple Podcasts didn't return that episode among the show's latest 200.")
    return show["feedUrl"], show.get("collectionName"), episode


def read_pasted_feed(url: str, *, limit: int) -> dict:
    try:
        body, _ = fetch_feed({"feed_url": url}, limit=limit)
        return parse_feed_body(body or b"", limit=limit)
    except (ET.ParseError, OSError, http.client.HTTPException) as exc:
        raise ValueError("Couldn't read the podcast feed. Check its address and try again.") from exc
    except source_subscriptions.ServiceError as exc:
        raise ValueError(str(exc)) from exc


def match_apple_episode(episodes: list[dict], apple: dict) -> dict:
    guid = apple.get("episodeGuid")
    if guid:
        for ep in episodes:
            if ep["guid"] == guid:
                return ep
    keys = source_subscriptions.podcast_audio_keys(apple.get("episodeUrl"))
    for position, key in enumerate(keys):
        if key:
            matches = [ep for ep in episodes
                       if source_subscriptions.podcast_audio_keys(ep.get("audio_url"))[position] == key]
            if len(matches) == 1:
                return matches[0]
    title = str(apple.get("trackName") or "").strip().casefold()
    matches = [ep for ep in episodes if title and str(ep.get("title") or "").strip().casefold() == title]
    if len(matches) == 1:
        return matches[0]
    raise ValueError("Couldn't match that Apple Podcasts episode to the show's feed.")


_pending_titles = set()
_pending_titles_lock = threading.Lock()


def fetch_title_in_background(idx, feed: dict) -> None:
    """Request just the feed header and first entry. A scheduled poll can also fill the name."""
    feed_id, url = feed["id"], feed["feed_url"]
    key = (id(idx), feed_id)
    with _pending_titles_lock:
        if key in _pending_titles:
            return
        _pending_titles.add(key)

    def read_title():
        try:
            title = str(read_pasted_feed(url, limit=1)["feed"].get("title") or "").strip()[:200]
            if title:
                host = urlparse(url).hostname
                with idx.write_transaction() as conn:
                    conn.execute("UPDATE podcast_feeds SET title=? WHERE id=? AND feed_url=? AND enabled=1 "
                                 "AND (lower(trim(coalesce(title,''))) IN ('','untitled podcast') OR title=?)",
                                 (title, feed_id, url, host))
                    conn.execute("UPDATE source_subscriptions SET display_name=? WHERE legacy_feed_id=? "
                                 "AND archived=0 AND (lower(trim(coalesce(display_name,''))) IN ('','untitled podcast') "
                                 "OR display_name IN (?,canonical_url))", (title, feed_id, host))
        except (ValueError, sqlite3.Error):
            log.info("Could not read the title for podcast feed %s", feed_id)
        finally:
            with _pending_titles_lock:
                _pending_titles.discard(key)

    threading.Thread(target=read_title, name="podcast-feed-title", daemon=True).start()


def remove_feed(idx, feed_id: int) -> bool:
    """Delete a feed + its episodes (FK cascade).

    Phase 3: a feed linked to a source subscription is archived instead. The
    subscription, its consent receipts, items and ledger rows reference the
    feed and must survive (contract, "Migration 0028 schema": old delete
    routes archive the source and preserve referenced rows)."""
    with idx.write_transaction() as conn:
        linked = _subscriptions().legacy_source_id(conn, feed_id=int(feed_id))
        if linked is not None:
            archived = conn.execute("SELECT archived FROM source_subscriptions WHERE source_id=?",
                                    (linked,)).fetchone()[0]
            if not archived:
                _subscriptions().legacy_archive(conn, feed_id=int(feed_id))
            conn.execute("UPDATE podcast_feeds SET enabled=0, auto_ingest=0 WHERE id=?", (feed_id,))
            return not archived
        cur = conn.execute(
            "DELETE FROM podcast_feeds WHERE id=?", (feed_id,))
        return cur.rowcount > 0


def set_feed_enabled(idx, feed_id: int, enabled: bool) -> bool:
    with idx.write_transaction() as conn:
        cur = conn.execute(
            "UPDATE podcast_feeds SET enabled=? WHERE id=?",
            (1 if enabled else 0, feed_id))
        # The old flag is a compatibility projection of the authoritative
        # detection flag; keep the two in step.
        _subscriptions().legacy_set_detection(
            conn, feed_id=int(feed_id), enabled=bool(enabled))
        return cur.rowcount > 0


def set_feed_auto_ingest(idx, feed_id: int, auto_ingest: bool) -> bool:
    """Set the explicit audio/transcription opt-in for one feed.

    Phase 3: once a feed is linked to a source subscription this boolean can
    no longer grant or revoke capture. Consent requires the dashboard's
    confirmed operation, a capability token and a receipt
    (``set_source_consent``); raising here keeps the old route from becoming
    a bypass. Unlinked feeds (pre-import trees) keep the legacy behaviour.
    """
    with idx.write_transaction() as conn:
        source_id = _subscriptions().legacy_source_id(conn, feed_id=int(feed_id))
        if source_id is not None:
            raise ManagedBySubscription(source_id)
        cur = conn.execute(
            "UPDATE podcast_feeds SET auto_ingest=? WHERE id=?",
            (1 if auto_ingest else 0, feed_id))
        return cur.rowcount > 0


def _parse_poll_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def list_due_feeds(idx, *, now: datetime | None = None) -> list[dict]:
    """Return enabled feeds whose persisted poll interval has elapsed."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    due: list[tuple[datetime, dict]] = []
    for feed in list_feeds(idx, enabled_only=True):
        last = _parse_poll_timestamp(feed.get("last_polled_at"))
        interval = max(15, min(int(feed.get("poll_interval_min") or 60), 1440))
        due_at = (last + timedelta(minutes=interval)
                  if last else datetime.min.replace(tzinfo=timezone.utc))
        if due_at <= current:
            due.append((due_at, feed))
    due.sort(key=lambda item: (item[0], int(item[1].get("id") or 0)))
    return [feed for _, feed in due]


# ---- RSS / Atom parsing ------------------------------------------------
# Element names we look for. Namespaces vary between RSS 2.0 (no NS for
# core elements; iTunes NS for duration) and Atom 1.0 (full NS). Strip
# namespaces with .tag.split('}')[-1] when reading.
_ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
_ATOM_NS = "http://www.w3.org/2005/Atom"


def _localname(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _findtext(parent, *names) -> str | None:
    """Find the first matching child whose local-name is in `names`."""
    for child in parent:
        if _localname(child.tag) in names:
            text = (child.text or "").strip()
            return text or None
    return None


def _findattr(parent, name: str, *attrs) -> str | None:
    for child in parent:
        if _localname(child.tag) == name:
            for a in attrs:
                v = child.attrib.get(a)
                if v:
                    return v.strip()
    return None


def _parse_duration(s: str | None) -> int | None:
    """iTunes <itunes:duration> can be either seconds (e.g. '3600'),
    M:SS, or H:MM:SS. Returns int seconds, or None on parse failure."""
    if not s:
        return None
    s = s.strip()
    if not s:
        return None
    try:
        if ":" not in s:
            return int(float(s))
        parts = [int(p) for p in s.split(":")]
    except (TypeError, ValueError, OverflowError):
        return None
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return None


def _parsed_episode(entry):
    if _localname(entry.tag) == "item":
        page = _findtext(entry, "link")
        guid = _findtext(entry, "guid") or page
        audio = _findattr(entry, "enclosure", "url")
        duration = _parse_duration(_findtext(entry, "duration"))
        published = source_subscriptions.podcast_published_text(entry, "pubDate", "published")
        description = _findtext(entry, "description", "summary")
    else:
        guid = _findtext(entry, "id")
        page = audio = None
        for link in entry:
            if _localname(link.tag) != "link":
                continue
            rel = link.get("rel") or "alternate"
            if rel == "enclosure":
                audio = link.get("href")
            elif rel == "alternate" and not page:
                page = link.get("href")
        duration = None
        published = source_subscriptions.podcast_published_text(entry, "published", "updated")
        description = _findtext(entry, "summary", "content")
    if guid:
        return {"guid": guid, "title": _findtext(entry, "title"), "audio_url": audio,
                "episode_page_url": page, "duration_seconds": duration,
                "published_at": published, "description": description}


def _parsed_feed(root, limit):
    feed = {"title": None, "description": None, "homepage": None}
    name = _localname(root.tag)
    if name == "rss":
        container = next((c for c in root if _localname(c.tag) == "channel"), None)
        if container is None:
            return {"feed": feed, "episodes": []}
        entry_tag = "item"
        feed["description"] = _findtext(container, "description", "subtitle")
        feed["homepage"] = _findtext(container, "link")
    elif name == "feed":
        container, entry_tag = root, "entry"
        feed["description"] = _findtext(root, "subtitle", "summary")
        feed["homepage"] = next((link.get("href") for link in root if _localname(link.tag) == "link"
                                 and (link.get("rel") or "alternate") == "alternate" and link.get("href")), None)
    else:
        message = ("That link is a web page, not a podcast feed" if name.lower() == "html"
                   else "That link does not contain an RSS or Atom podcast feed.")
        raise source_subscriptions.PodcastFeedError(message)
    feed["title"] = _findtext(container, "title")
    episodes = []
    for entry in container:
        if _localname(entry.tag) == entry_tag:
            episode = _parsed_episode(entry)
            if episode:
                episodes.append(episode)
                if len(episodes) >= limit:
                    break
    return {"feed": feed, "episodes": episodes}


def parse_feed_body(body: bytes | str, *, limit: int | None = None) -> dict:
    """Parse a supplied RSS or Atom document without allowing a document type."""
    root = ET.fromstring(body, parser=ET.XMLParser(target=source_subscriptions.PodcastTreeBuilder()))
    return _parsed_feed(root, limit or _EPISODES_PER_POLL_CAP)


def fetch_show_feed(url: str, limit: int) -> dict:
    """Keep the listing fields and release each XML entry as it is read."""
    episodes = []

    def collect(entry):
        episode = _parsed_episode(entry)
        if episode:
            # Match the listing's persisted title and description limits.
            episode["description"] = (episode["description"] or "")[:2000] or None
            episode["title"] = (episode["title"] or "")[:300]
            episodes.append(episode)

    deadline = time.monotonic() + 30
    try:
        with source_subscriptions.public_http_open(
                url, headers={"User-Agent": _FEED_USER_AGENT}, timeout=_FEED_FETCH_TIMEOUT_SEC) as response:
            root, _ = source_subscriptions.read_podcast_window(
                response, limit, max_bytes=64 * 1024 * 1024, on_entry=collect, deadline=deadline)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise
    parsed = _parsed_feed(root, limit)
    parsed["episodes"] = episodes
    return parsed


# ---- HTTP fetch with conditional GET -----------------------------------
def fetch_feed(feed_row: dict, *, http_open=None, limit: int | None = None,
               max_bytes: int = source_subscriptions.FEED_MAX_BYTES) -> tuple[bytes | None, dict | None]:
    """Conditional HTTP GET for a feed. Returns:
      (body, response_headers) on 200
      (None,  response_headers) on 304 Not Modified
      Raises on network failure or a refused target -- the caller
      surfaces the error onto the feed row.

    We send ETag / If-Modified-Since headers when previously seen.
    With a limit, return a valid XML document for the first entries and
    close the response early. A zero limit only validates the feed shape.
    Reasonable headers + a tight timeout. http_open is a test injection;
    production always checks public DNS answers and every redirect."""
    url = feed_row.get("feed_url")
    if not url:
        return None, None
    headers = {"User-Agent": _FEED_USER_AGENT,
                "Accept": "application/rss+xml,application/atom+xml,"
                          "application/xml,text/xml;q=0.9,*/*;q=0.5"}
    etag = feed_row.get("last_etag")
    last_mod = feed_row.get("last_modified")
    if etag:
        headers["If-None-Match"] = etag
    if last_mod:
        headers["If-Modified-Since"] = last_mod
    deadline = time.monotonic() + _FEED_FETCH_TIMEOUT_SEC
    try:
        with (http_open or source_subscriptions.public_http_open)(
                url, headers=headers, timeout=_FEED_FETCH_TIMEOUT_SEC) as resp:
            if limit is not None:
                root, _ = source_subscriptions.read_podcast_window(resp, limit, max_bytes=max_bytes, deadline=deadline)
                return ET.tostring(root, encoding="utf-8"), dict(resp.headers.items())
            body = b"".join(source_subscriptions.bounded_http_chunks(resp, max_bytes=max_bytes, deadline=deadline))
            return body, dict(resp.headers.items())
    except urllib.error.HTTPError as e:
        if e.code == 304:
            with e:
                return None, dict(e.headers.items()) if e.headers else {}
        e.close()
        raise


# ---- end-to-end poll ----------------------------------------------------
def _upsert_episodes_with_ids(
        idx, feed_id: int, episodes: list[dict]) -> tuple[int, int, list[int]]:
    """Insert episodes and retain the ids created by this exact poll."""
    inserted = 0
    seen = 0
    inserted_ids: list[int] = []
    now = _now_iso()
    with idx.write_transaction() as conn:
        feed = conn.execute(
            "SELECT auto_ingest FROM podcast_feeds WHERE id=?", (feed_id,)
        ).fetchone()
        existing_episode_count = int(conn.execute(
            "SELECT COUNT(*) FROM podcast_episodes WHERE feed_id=?", (feed_id,)
        ).fetchone()[0])
        # The first feed response is a back catalog even when registration was
        # opted in. Leave it unmarked for the scheduler's 25-item repair. Once
        # a feed already has episodes, newly discovered rows are future items
        # and retain durable eligibility across helper restarts.
        auto_ingest_requested = (
            1 if feed and feed["auto_ingest"] and existing_episode_count else 0
        )
        # 3.17: episodes saved from a podcast suggestion before this feed
        # listed them. Empty for nearly every feed, so this costs one read.
        suggested = source_subscriptions.suggested_podcast_episodes(conn, feed_id)
        for ep in episodes:
            guid = (ep.get("guid") or "").strip()
            if not guid:
                continue
            if suggested and source_subscriptions.adopt_suggested_podcast_episode(
                    conn, feed_id, guid, audio_url=ep.get("audio_url"),
                    title=ep.get("title"), published=ep.get("published_at"),
                    page_url=ep.get("episode_page_url"), candidates=suggested) is not None:
                seen += 1
                continue
            raw_date = ep.get("published_at")
            date_ms = source_subscriptions.parse_published_ms(raw_date)
            cur = conn.execute(
                "INSERT OR IGNORE INTO podcast_episodes "
                "(feed_id, guid, title, audio_url, episode_page_url, "
                " duration_seconds, published_at, published_at_ms, description, status, "
                " discovered_at, auto_ingest_requested) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)",
                (feed_id, guid, ep.get("title"), ep.get("audio_url"),
                 ep.get("episode_page_url"), ep.get("duration_seconds"),
                 raw_date, date_ms,
                 ep.get("description"), now,
                 auto_ingest_requested))
            if cur.rowcount:
                inserted += 1
                inserted_ids.append(int(cur.lastrowid))
            else:
                seen += 1
                # Migration 0022 added this field after feeds could already
                # contain episodes. A later poll repairs those older rows
                # without changing their feed-scoped identity or status.
                if ep.get("episode_page_url") or date_ms is not None:
                    conn.execute(
                        "UPDATE podcast_episodes SET episode_page_url=COALESCE(episode_page_url, ?), "
                        "published_at=CASE WHEN ? IS NOT NULL THEN ? ELSE published_at END, "
                        "published_at_ms=COALESCE(?, published_at_ms) "
                        "WHERE feed_id=? AND guid=?",
                        (ep.get("episode_page_url"), date_ms, raw_date, date_ms, feed_id, guid))
    return inserted, seen, inserted_ids


def upsert_episodes(idx, feed_id: int, episodes: list[dict]) -> tuple[int, int]:
    """Insert new + return (inserted_count, already_seen_count)."""
    inserted, seen, _ = _upsert_episodes_with_ids(idx, feed_id, episodes)
    return inserted, seen


def record_feed_meta(idx, feed_id: int, *, title: str | None,
                      description: str | None, homepage: str | None,
                      etag: str | None, last_modified: str | None,
                      ok: bool, error: str | None = None) -> None:
    with idx.write_transaction() as conn:
        if ok:
            conn.execute(
                "UPDATE podcast_feeds SET "
                "  title = COALESCE(?, title), "
                "  description = COALESCE(?, description), "
                "  homepage = COALESCE(?, homepage), "
                "  last_polled_at = ?, "
                "  last_etag = COALESCE(?, last_etag), "
                "  last_modified = COALESCE(?, last_modified), "
                "  error_count = 0, last_error = NULL "
                "WHERE id = ?",
                (title, description, homepage, _now_iso(),
                 etag, last_modified, feed_id))
        else:
            conn.execute(
                "UPDATE podcast_feeds SET "
                "  error_count = error_count + 1, "
                "  last_error = ? "
                "WHERE id = ?",
                ((error or "")[:512], feed_id))


def poll_feed(idx, feed_id: int, *, refresh=None) -> dict:
    """Fetch + parse + upsert episodes for one feed. Returns a structured
    result dict the endpoint can surface verbatim.

    Phase 3: a feed linked to a source subscription is polled only through the
    subscription service's due-time/lease gate (contract, "Scheduler and
    adapter boundaries"). ``refresh`` is the injected ``callable(source_id)``
    that performs that gated refresh; without it the legacy path refuses
    rather than running a second detection authority."""
    feed = get_feed(idx, feed_id)
    if feed is None:
        return {"ok": False, "error": f"feed not found: {feed_id}"}
    with idx._lock:
        source_id = _subscriptions().legacy_source_id(idx._conn, feed_id=int(feed_id))
    if source_id is not None:
        if not callable(refresh):
            return {"ok": False, "feed_id": feed_id, "source_id": source_id,
                    "error": "managed_by_subscription"}
        result = refresh(source_id)
        shaped = {"ok": bool(result.get("ok")), "feed_id": feed_id,
                  "source_id": source_id, "managed_by_subscription": True,
                  "outcome": result.get("outcome"),
                  "next_poll_at_ms": result.get("next_poll_at_ms")}
        poll = result.get("poll") if isinstance(result.get("poll"), dict) else {}
        shaped["inserted"] = int(poll.get("inserted") or 0)
        shaped["seen"] = int(poll.get("updated") or 0)
        shaped["new_episode_ids"] = []
        if not result.get("ok"):
            detail = result.get("error") or {}
            shaped["error_code"] = detail.get("code", "refresh_failed")
            shaped["error"] = detail.get("message") or "Uoink could not check this feed."
        elif poll.get("ok") is False:
            shaped["ok"] = False
            shaped["error_code"] = poll.get("code") or "poll_failed"
            shaped["error"] = poll.get("message") or "Uoink could not check this feed."
        elif result.get("backoff"):
            shaped["last_error"] = feed.get("last_error")
        return shaped
    if not feed.get("enabled"):
        return {"ok": True, "feed_id": feed_id, "skipped": "disabled"}
    try:
        body, headers = fetch_feed(feed, limit=_EPISODES_PER_POLL_CAP)
    except Exception as e:
        if isinstance(e, (source_subscriptions.ServiceError, source_subscriptions.PodcastFeedError)):
            message = str(e)
        elif isinstance(e, urllib.error.HTTPError):
            message = f"The podcast host returned HTTP {e.code}."
            e.close()
        elif isinstance(e, ET.ParseError):
            message = "Uoink could not read the feed's XML."
        else:
            message = "Uoink could not reach the feed."
        log.warning("podcast feed %s check failed: %s", feed_id, message)
        record_feed_meta(idx, feed_id, title=None, description=None,
                          homepage=None, etag=None, last_modified=None,
                          ok=False, error=message)
        return {"ok": False, "feed_id": feed_id, "error": message}
    if body is None:
        # 304 Not Modified -- count as success but no new episodes.
        record_feed_meta(idx, feed_id, title=None, description=None,
                          homepage=None,
                          etag=(headers or {}).get("ETag"),
                          last_modified=(headers or {}).get("Last-Modified"),
                          ok=True)
        return {"ok": True, "feed_id": feed_id, "not_modified": True,
                "inserted": 0, "seen": 0, "new_episode_ids": []}
    try:
        parsed = parse_feed_body(body)
    except (ET.ParseError, ValueError) as e:
        message = str(e) if isinstance(e, source_subscriptions.PodcastFeedError) else "Uoink could not read the feed's XML."
        record_feed_meta(idx, feed_id, title=None, description=None,
                          homepage=None, etag=None, last_modified=None,
                          ok=False, error=message)
        return {"ok": False, "feed_id": feed_id, "error": message}
    inserted, seen, inserted_ids = _upsert_episodes_with_ids(
        idx, feed_id, parsed["episodes"])
    record_feed_meta(idx, feed_id,
                      title=parsed["feed"]["title"],
                      description=parsed["feed"]["description"],
                      homepage=parsed["feed"]["homepage"],
                      etag=(headers or {}).get("ETag"),
                      last_modified=(headers or {}).get("Last-Modified"),
                      ok=True)
    return {"ok": True, "feed_id": feed_id,
            "inserted": inserted, "seen": seen,
            "new_episode_ids": inserted_ids,
            "title": parsed["feed"]["title"]}


# ---- episode read paths ------------------------------------------------
def list_episodes(idx, *, feed_id: int | None = None,
                   status: str | None = None,
                   limit: int = 100) -> list[dict]:
    wheres: list[str] = []
    params: list = []
    if feed_id is not None:
        wheres.append("feed_id=?")
        params.append(feed_id)
    if status is not None:
        if status not in _EPISODE_STATUSES:
            raise ValueError(
                f"status must be one of {list(_EPISODE_STATUSES)}")
        wheres.append("status=?")
        params.append(status)
    where_sql = (" WHERE " + " AND ".join(wheres)) if wheres else ""
    params.append(max(1, min(int(limit), 1000)))
    with idx._lock:
        rows = idx._conn.execute(
            "SELECT * FROM podcast_episodes" + where_sql +
            f" ORDER BY {_episode_date_sql(idx)} DESC, id DESC LIMIT ?",
            params).fetchall()
    return [dict(r) for r in rows]


def list_auto_ingest_candidates(
        idx, *, feed_id: int | None = None, limit: int = 1,
        now: datetime | None = None) -> list[dict]:
    """Return eligible episodes from feeds that are opted in right now.

    Already-started episodes may finish regardless of the daily cap. New work
    is bounded to 10 starts per UTC day per source. The default of one episode
    per feed poll still prevents a source from monopolizing the scheduler.

    Phase 3: when the source tables exist, the episode marker no longer
    authorizes anything. Only episodes whose source item currently holds a
    ``started`` row in the capture ledger are returned, so every old caller is
    routed through the atomic start reservation (contract, "Atomic starts").
    """
    with idx._lock:
        managed = _subscriptions().tables_present(idx._conn)
        if managed:
            params = []
            feed_filter = ""
            if feed_id is not None:
                feed_filter = " AND f.id=?"
                params.append(int(feed_id))
            params.append(max(1, min(int(limit), 50)))
            rows = idx._conn.execute(
                "SELECT e.*, f.feed_url, f.title AS podcast_title, f.homepage AS podcast_homepage "
                "FROM source_capture_starts st JOIN source_items i USING(item_id, source_id) "
                "JOIN source_subscriptions s USING(source_id) "
                "JOIN podcast_episodes e ON e.id=i.legacy_episode_id "
                "JOIN podcast_feeds f ON f.id=e.feed_id AND f.id=s.legacy_feed_id "
                "WHERE st.state='started'" + feed_filter +
                f" ORDER BY {_episode_date_sql(idx, 'e.')} DESC, e.id DESC LIMIT ?", params)
            return [dict(row) for row in rows]
    wheres = [
        "e.auto_ingest_requested = 1",
        "e.yoink_video_id IS NULL",
        "e.status != ?",
        "f.enabled = 1",
        "f.auto_ingest = 1",
    ]
    params: list[Any] = [EPISODE_STATUS_IGNORED]
    if feed_id is not None:
        wheres.append("e.feed_id = ?")
        params.append(int(feed_id))
    requested_limit = max(1, min(int(limit), 50))
    with idx._lock:
        rows = idx._conn.execute(
            "SELECT e.*, f.title AS podcast_title, f.feed_url "
            "FROM podcast_episodes e "
            "JOIN podcast_feeds f ON f.id=e.feed_id "
            "WHERE " + " AND ".join(wheres) + " "
            "ORDER BY CASE WHEN e.status='new' THEN 1 ELSE 0 END, "
            f"{_episode_date_sql(idx, 'e.')} DESC, e.id DESC",
            params,
        ).fetchall()
    shaped = [dict(row) for row in rows]
    selected: list[dict] = []
    starts_by_feed: dict[int, int] = {}
    for row in shaped:
        if len(selected) >= requested_limit:
            break
        if row.get("status") != EPISODE_STATUS_NEW:
            selected.append(row)
            continue
        source_id = int(row["feed_id"])
        if source_id not in starts_by_feed:
            starts_by_feed[source_id] = count_daily_ingest_starts(
                idx, source_id, now=now)
        if starts_by_feed[source_id] >= AUTO_INGEST_DAILY_CAP:
            continue
        selected.append(row)
        starts_by_feed[source_id] += 1
    return selected


def count_daily_ingest_starts(
        idx, feed_id: int, *, now: datetime | None = None) -> int:
    """Count durable evidence that this source started ingest today."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    day = current.astimezone(timezone.utc).date().isoformat()
    with idx._lock:
        row = idx._conn.execute(
            "SELECT COUNT(DISTINCT e.id) "
            "FROM podcast_episodes e "
            "WHERE e.feed_id=? AND ("
            "  substr(coalesce(e.audio_downloaded_at, ''), 1, 10)=? "
            "  OR substr(coalesce(e.transcript_finished_at, ''), 1, 10)=? "
            "  OR EXISTS ("
            "    SELECT 1 FROM jobs j "
            "    WHERE j.kind='podcast_transcribe' "
            "      AND substr(j.updated_at, 1, 10)=? "
            "      AND json_valid(j.metadata_json) "
            "      AND CAST(json_extract(j.metadata_json, '$.episode_id') AS INTEGER)=e.id"
            "  )"
            ")",
            (int(feed_id), day, day, day),
        ).fetchone()
    return int(row[0]) if row else 0


def repair_stranded_auto_ingest(
        idx, *, feed_id: int | None = None, dry_run: bool = False,
        now: datetime | None = None) -> dict:
    """Enroll a bounded backlog for currently opted-in feeds, once.

    ``auto_ingest_requested`` remains the durable cohort marker, but the
    scheduler computes that cohort from the feed's current consent flag. Once
    25 rows have ever been marked for a source, later repair passes do not pull
    progressively older episodes into the queue.

    Phase 3: with the source tables present this pass is report-only. The
    initial cohort is chosen once by the subscription service from its own
    observations (contract, "Consent and enrollment"); the old marker must not
    enlarge or replace it, so ``dry_run`` is forced on.
    """
    with idx._lock:
        return _repair_stranded_locked(idx, feed_id=feed_id, dry_run=dry_run, now=now)


def _repair_stranded_locked(idx, *, feed_id, dry_run, now):
    managed = _subscriptions().tables_present(idx._conn)
    if managed:
        dry_run = True
    params: list[Any] = []
    feed_filter = ""
    if feed_id is not None:
        feed_filter = " AND f.id=?"
        params.append(int(feed_id))
    feeds = idx._conn.execute(
        "SELECT f.id, f.title FROM podcast_feeds f "
        "WHERE f.enabled=1 AND f.auto_ingest=1" + feed_filter,
        params,
    ).fetchall()
    stranded_before = int(idx._conn.execute(
        "SELECT COUNT(*) FROM podcast_episodes "
        "WHERE status='new' AND auto_ingest_requested=0"
    ).fetchone()[0])

    selected_by_feed: dict[int, list[int]] = {}
    detail: dict[str, int] = {}
    for feed_raw in feeds:
        source_id = int(feed_raw["id"])
        requested = int(idx._conn.execute(
            "SELECT COUNT(*) FROM podcast_episodes "
            "WHERE feed_id=? AND auto_ingest_requested=1",
            (source_id,),
        ).fetchone()[0])
        remaining = max(0, AUTO_INGEST_BACK_CATALOG_CAP - requested)
        candidates = idx._conn.execute(
            "SELECT id FROM podcast_episodes "
            "WHERE feed_id=? AND status='new' "
            "AND auto_ingest_requested=0 AND yoink_video_id IS NULL "
            "ORDER BY published_at_ms DESC, id DESC LIMIT ?",
            (source_id, remaining),
        ).fetchall()
        selected = [int(row["id"]) for row in candidates]
        selected_by_feed[source_id] = selected
        detail[str(source_id)] = len(selected)

    marked = sum(len(ids) for ids in selected_by_feed.values())
    if marked and not dry_run:
        with idx.write_transaction() as conn:
            for source_id, ids in selected_by_feed.items():
                conn.executemany(
                    "UPDATE podcast_episodes SET auto_ingest_requested=1 "
                    "WHERE id=? AND feed_id=? AND status='new' "
                    "AND auto_ingest_requested=0",
                    [(episode_id, source_id) for episode_id in ids],
                )

    eligible_after = int(idx._conn.execute(
        "SELECT COUNT(*) FROM podcast_episodes e "
        "JOIN podcast_feeds f ON f.id=e.feed_id "
        "WHERE f.enabled=1 AND f.auto_ingest=1 "
        "AND e.status!='ignored' AND e.yoink_video_id IS NULL "
        "AND e.auto_ingest_requested=1"
    ).fetchone()[0])
    if dry_run:
        eligible_after += marked
    schedulable_today = 0
    for feed_raw in feeds:
        source_id = int(feed_raw["id"])
        existing = int(idx._conn.execute(
            "SELECT COUNT(*) FROM podcast_episodes "
            "WHERE feed_id=? AND status='new' AND yoink_video_id IS NULL "
            "AND auto_ingest_requested=1",
            (source_id,),
        ).fetchone()[0])
        if dry_run:
            existing += len(selected_by_feed[source_id])
        remaining_today = max(
            0,
            AUTO_INGEST_DAILY_CAP - count_daily_ingest_starts(
                idx, source_id, now=now),
        )
        schedulable_today += min(existing, remaining_today)

    return {
        "stranded_before": stranded_before,
        "feeds_considered": len(feeds),
        "marked_eligible": 0 if dry_run else marked,
        "would_mark_eligible": marked,
        "eligible_after": eligible_after,
        "schedulable_today": schedulable_today,
        "back_catalog_cap": AUTO_INGEST_BACK_CATALOG_CAP,
        "daily_cap": AUTO_INGEST_DAILY_CAP,
        "by_feed": detail,
        "dry_run": dry_run,
        "delegated_to": "source_subscriptions" if managed else None,
    }


def get_episode(idx, episode_id: int) -> dict | None:
    with idx._lock:
        row = idx._conn.execute(
            "SELECT * FROM podcast_episodes WHERE id=?",
            (episode_id,)).fetchone()
    return dict(row) if row else None


def saved_transcription_job(idx, job_id):
    row = idx.get_job(job_id)
    if row and row["kind"] == "podcast_transcribe":
        try:
            job = json.loads(row["metadata_json"])
        except (TypeError, ValueError):
            return None
        if isinstance(job, dict):
            return job
    return None


def active_transcription_jobs(idx, *, episode_id=None, waiting_only=False):
    sql = ("SELECT metadata_json FROM jobs WHERE kind='podcast_transcribe' "
           "AND status IN ('queued','running') AND json_valid(metadata_json) AND json_type(metadata_json)='object'")
    params = ()
    if episode_id is not None:
        sql += " AND json_extract(metadata_json,'$.episode_id')=?"
        params = (episode_id,)
    if waiting_only:
        sql += " AND json_extract(metadata_json,'$.current_video_phase')='awaiting_helper'"
    with idx._lock:
        return [json.loads(row[0]) for row in idx._conn.execute(sql + " ORDER BY rowid", params)]


def store_waiting_transcription(idx, job, *, cancelled=False):
    """Keep the one-shot client's durable job and episode badge in one commit."""
    with idx.write_transaction() as conn:
        if cancelled:
            conn.execute("UPDATE jobs SET status=?, updated_at=?, metadata_json=? WHERE job_id=?",
                         (job["state"], job["updated_at"], json.dumps(job), job["id"]))
        else:
            conn.execute("INSERT INTO jobs(job_id,kind,status,title,updated_at,metadata_json) "
                         "VALUES (?,?,?,?,?,?)",
                         (job["id"], job["kind"], job["state"], job["title"], job["updated_at"],
                          json.dumps(job)))
        conn.execute("UPDATE podcast_episodes SET transcript_status=?, transcript_model_used=?, "
                     "transcript_error=NULL, transcript_finished_at=NULL WHERE id=?",
                     ("none" if cancelled else "queued", job["model"], job["episode_id"]))


PODCAST_WORKER_LOCK = "podcast-transcription-worker"


def cancel_saved_transcription(idx, job_id, data_root):
    """Cancel a waiting submission or a job left behind by a stopped helper."""
    saved = saved_transcription_job(idx, job_id)
    if not saved or saved.get("state") not in ("running", "queued"):
        return None
    lock = source_subscriptions.CaptureLock.acquire(
        data_root, f"podcast-queue:{saved['episode_id']}", timeout=5)
    if lock is None:
        return None, "This job is starting. Try cancelling it again.", 409
    with lock:
        saved = saved_transcription_job(idx, job_id)
        if not saved or saved.get("state") not in ("running", "queued"):
            return None
        owner = None
        if saved.get("current_video_phase") != "awaiting_helper":
            # A helper holds this from before it restores jobs until exit.
            # A PID check alone would race startup or a concurrent claim.
            owner = source_subscriptions.CaptureLock.try_acquire(data_root, PODCAST_WORKER_LOCK)
            if owner is None:
                return None, "The helper is starting. Try cancelling this job again.", 409
        try:
            if owner is not None:
                saved = saved_transcription_job(idx, job_id)
                if not saved or saved.get("state") not in ("running", "queued"):
                    return None
            now = _now_iso()
            saved.update(state="cancelled", current_video=None, current_video_phase=None,
                         completed_at=now, updated_at=now, message="Transcription cancelled.")
            store_waiting_transcription(idx, saved, cancelled=True)
        finally:
            if owner is not None:
                owner.release()
        return saved, None, 200


def find_feed_episode(idx, feed_id: int, *, audio_url=None, title=None,
                      published=None) -> dict | None:
    """The episode of this feed that is the same as an outside copy of it
    (same audio, or same title within a day), or None. A podcast suggestion
    save uses it so a show that is already followed keeps one row per
    episode, under the feed's real GUID."""
    with idx._lock:
        rows = [dict(r) for r in idx._conn.execute(
            "SELECT * FROM podcast_episodes WHERE feed_id=? ORDER BY id",
            (int(feed_id),)).fetchall()]
    return source_subscriptions.match_podcast_episode(
        rows, audio_url=audio_url, title=title, published=published)


def get_episode_with_feed(idx, episode_id: int) -> dict | None:
    """Return one episode together with the feed fields needed to publish it."""
    with idx._lock:
        row = idx._conn.execute(
            "SELECT e.*, f.feed_url, f.title AS podcast_title, "
            "f.homepage AS podcast_homepage "
            "FROM podcast_episodes e JOIN podcast_feeds f ON f.id=e.feed_id "
            "WHERE e.id=?", (episode_id,)).fetchone()
    return dict(row) if row else None


def _channel_title(value) -> str:
    title = value.strip() if isinstance(value, str) else ""
    return "" if title.casefold() == "untitled podcast" else title


def _title_metadata(value) -> dict:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _fill_channel_title(record: dict, title: str) -> bool:
    changed = False
    for key in ("channel", "author", "podcast_title"):
        if not _channel_title(record.get(key)):
            record[key] = title
            changed = True
    return changed


def _local_feed_titles(idx, rows: list[dict], *, data_root: Path | None = None) -> tuple[dict, dict]:
    ids = list(dict.fromkeys(row["video_id"] for row in rows if row.get("video_id")))
    with idx._lock:
        titles = {r["feed_url"]: _channel_title(r["title"])
                  for r in idx._conn.execute("SELECT feed_url, title FROM podcast_feeds")}
        links = dict(idx._conn.execute(
            "SELECT e.yoink_video_id, f.feed_url FROM podcast_episodes e "
            "JOIN podcast_feeds f ON f.id=e.feed_id "
            f"WHERE e.yoink_video_id IN ({','.join('?' for _ in ids)})", ids).fetchall()) if ids else {}
        observations = (idx._conn.execute(
            "SELECT s.source_key, s.canonical_url, s.display_name, i.video_id, i.metadata_json "
            "FROM source_subscriptions s LEFT JOIN source_items i ON i.source_id=s.source_id "
            "WHERE s.kind='podcast_rss'").fetchall() if _subscriptions().tables_present(idx._conn) else [])
    for obs in observations:
        url = obs["source_key"]
        if obs["video_id"]:
            links.setdefault(obs["video_id"], url)
        if not titles.get(url):
            titles[url] = _channel_title(_title_metadata(obs["metadata_json"]).get("feed_title"))
    for obs in observations:
        if not titles.get(obs["source_key"]) and obs["display_name"] not in (obs["canonical_url"], obs["source_key"]):
            titles[obs["source_key"]] = _channel_title(obs["display_name"])
    root = Path(data_root if data_root is not None else Path(idx._path).parent).resolve()
    for row in rows:
        metadata = _title_metadata(row.get("metadata_json"))
        url = links.get(row.get("video_id")) or metadata.get("feed_url") or row.get("feed_url")
        if url:
            links[row["video_id"]] = url
        if titles.get(url):
            continue
        title = _channel_title(row.get("podcast_title")) or _channel_title(metadata.get("podcast_title"))
        if not title and row.get("sidecar_path"):
            try:
                path = Path(row["sidecar_path"]).resolve()
                if path.is_relative_to(root) and path.is_file():
                    sidecar = _title_metadata(path.read_text(encoding="utf-8"))
                    if sidecar.get("video_id", row.get("video_id")) == row.get("video_id"):
                        title = _channel_title(sidecar.get("podcast_title"))
            except (OSError, UnicodeError, ValueError):
                pass
        if title:
            # A row without a feed link can still display its saved show name.
            titles[url or row["video_id"]] = title
    return links, titles


def repair_corpus_titles(idx, rows: list[dict], *, data_root: Path | None = None) -> list[dict]:
    """Fill placeholder show names in response copies using local metadata only.

    Saved rows and media snapshots remain untouched, including on read-only indexes.
    """
    rows = [dict(row) for row in rows]
    candidates = [row for row in rows if row.get("video_id")
                  and (row.get("platform") == "podcast" or row.get("source_type") == "episode"
                       or (not row.get("platform") and not row.get("source_type")
                           and not _channel_title(row.get("channel"))))]
    if not candidates:
        return rows
    links, titles = _local_feed_titles(idx, candidates, data_root=data_root)
    for row in candidates:
        title = titles.get(links.get(row["video_id"]) or row["video_id"])
        if title:
            _fill_channel_title(row, title)
            if "metadata_json" in row:
                metadata = _title_metadata(row["metadata_json"])
                _fill_channel_title(metadata, title)
                row["metadata_json"] = json.dumps(metadata, ensure_ascii=False)
    return rows


def repair_feed_titles(idx, *, data_root: Path | None = None) -> None:
    """Recover placeholder feed labels from local records, never saved media."""
    with idx._lock:
        rows = [dict(r) for r in idx._conn.execute(
            "SELECT * FROM yoinks WHERE deleted_at IS NULL "
            "AND (platform='podcast' OR source_type='episode')")]
        managed = _subscriptions().tables_present(idx._conn)
    _, titles = _local_feed_titles(idx, rows, data_root=data_root)
    with idx.write_transaction() as conn:
        for url, title in titles.items():
            if not title:
                continue
            conn.execute("UPDATE podcast_feeds SET title=? WHERE feed_url=? "
                         "AND lower(trim(coalesce(title,''))) IN ('','untitled podcast')", (title, url))
            if managed:
                conn.execute("UPDATE source_subscriptions SET display_name=? WHERE kind='podcast_rss' "
                             "AND source_key=? AND (display_name IS NULL "
                             "OR lower(trim(display_name)) IN ('','untitled podcast') OR display_name=canonical_url)",
                             (title, url))
                conn.execute("UPDATE source_items SET metadata_json=json_set(metadata_json,'$.feed_title',?) "
                             "WHERE source_id IN (SELECT source_id FROM source_subscriptions "
                             "WHERE kind='podcast_rss' AND source_key=?) AND json_valid(metadata_json) "
                             "AND lower(trim(coalesce(json_extract(metadata_json,'$.feed_title'),''))) "
                             "IN ('','untitled podcast')", (title, url))


def episode_artwork_url(idx, episode_id: int) -> str | None:
    """Reuse artwork from the feed snapshot; no extra feed fetch per episode."""
    with idx._lock:
        if not _subscriptions().tables_present(idx._conn):
            return None
        row = idx._conn.execute(
            "SELECT metadata_json FROM source_items WHERE legacy_episode_id=? LIMIT 1",
            (episode_id,)).fetchone()
    try:
        metadata = json.loads(row[0] or "{}") if row else {}
        return _subscriptions()._http_link(metadata.get("artwork_url"))
    except (TypeError, ValueError, AttributeError):
        return None


def set_episode_status(idx, episode_id: int, status: str) -> bool:
    if status not in _EPISODE_STATUSES:
        raise ValueError(
            f"status must be one of {list(_EPISODE_STATUSES)}")
    with idx.write_transaction() as conn:
        cur = conn.execute(
            "UPDATE podcast_episodes SET status=? WHERE id=?",
            (status, episode_id))
        return cur.rowcount > 0


# ---- audio download pipeline ------------------------------------------
# v3.1 track B step 2. yt-dlp's audio extractor handles the
# enclosure URL + ffmpeg post-process. Output lands at
#   <data_root>/Podcasts/<feed-slug>/<episode-slug>.mp3
# so the user has a clear filesystem layout + Whisper has a single
# path to feed.

_SLUG_RE = re.compile(r"[^a-z0-9]+")
# Hard cap on the audio file size to guard against feeds advertising a
# 50 GB enclosure (rare, but happens with mis-set length tags). 2 GB
# is generous for any reasonable podcast episode.
_AUDIO_MAX_BYTES = 2 * 1024 * 1024 * 1024


def _slugify(text: str | None, *, fallback: str = "untitled") -> str:
    if not text:
        return fallback
    slug = _SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return slug[:80] or fallback


# Feed artwork is cached once per feed beside its episodes, so the dashboard
# only ever shows a local file (never a remote image). Names and suffixes
# match server._local_podcast_artwork.
_ARTWORK_MAX_BYTES = 5 * 1024 * 1024
_ARTWORK_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
_ARTWORK_MAGIC = {".jpg": (b"\xff\xd8\xff",), ".png": (b"\x89PNG\r\n\x1a\n",),
                  ".webp": (b"RIFF",)}


def cache_feed_artwork(data_root: Path, feed: dict, artwork_url: str | None,
                       *, opener=None) -> Path | None:
    """Save the feed's artwork as artwork.<ext> in its folder, once.

    Returns the cached path, or None when there is nothing to cache or the
    image is refused (not jpeg/png/webp, or over 5 MB). ``opener`` is the
    public-network fetch, injectable for tests."""
    title = (feed.get("title") or "").strip()
    link = _subscriptions()._http_link(artwork_url)
    if not link or not title or title.casefold() == "untitled podcast":
        return None
    root = podcast_storage(data_root)
    folder = _show_folder(root, title, f"feed-{feed.get('id') or 0}")
    for suffix in _ARTWORK_TYPES.values():
        cached = checked_path(root, folder / f"artwork{suffix}")
        if cached.is_file():
            return cached
    # A refused URL is remembered so the next poll does not download it again;
    # a changed URL is tried afresh.
    refused = folder / "artwork.refused"
    try:
        if read_checked_bytes(root, refused).decode("utf-8").strip() == link:
            return None
    except FileNotFoundError:
        pass

    def refuse() -> None:
        with atomic_output(refused, root=root, encoding="utf-8") as stream:
            stream.write(link)

    opener = opener or _subscriptions().public_http_open
    with opener(link, headers={"User-Agent": _subscriptions().FEED_USER_AGENT,
                               "Accept": "image/jpeg,image/png,image/webp"}) as resp:
        kind = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        suffix = _ARTWORK_TYPES.get(kind)
        if suffix is None:
            log.info("feed artwork skipped: content type %r", kind)
            refuse()
            return None
        declared = resp.headers.get("Content-Length")
        if declared and declared.isdigit() and int(declared) > _ARTWORK_MAX_BYTES:
            refuse()
            return None
        body = resp.read(_ARTWORK_MAX_BYTES + 1)
    if len(body) > _ARTWORK_MAX_BYTES or not body.startswith(_ARTWORK_MAGIC[suffix]):
        refuse()
        return None
    target = folder / f"artwork{suffix}"
    with atomic_output(target, root=root) as stream:
        stream.write(body)
    return target


def podcast_storage(data_root):
    return StorageSubtree(Path(data_root), "Podcasts")


def _podcast_root(data_root: Path) -> Path:
    root = Path(data_root) / "Podcasts"
    return checked_path(data_root, root)


# ---- transcript -> corpus bridge --------------------------------------
def _http_source_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    return value if parsed.scheme in ("http", "https") and parsed.netloc else None


def _episode_source_url(row: dict) -> str:
    """Prefer the episode page; never use an opaque GUID as a fake URL."""
    for value in (
        row.get("episode_page_url"), row.get("guid"),
        row.get("podcast_homepage"), row.get("feed_url"),
    ):
        url = _http_source_url(value)
        if url:
            return url
    raise ValueError("episode and feed have no valid http(s) source URL")


def _episode_corpus_id(row: dict) -> tuple[str, str]:
    identity = f"{row.get('feed_url') or ''}\n{row.get('guid') or ''}"
    suffix = hashlib.sha1(identity.encode("utf-8")).hexdigest()[:11]
    return f"episode_{suffix}", suffix


class CorpusIdentityConflict(ValueError):
    """The corpus row at this episode's deterministic, shortened id carries a
    different full identity (feed URL plus GUID). AS-06: the publisher never
    links, resumes or overwrites such a row; the conflict stays visible."""


def _episode_full_identity(row: dict) -> tuple[str, str, str]:
    """``(normalized feed URL, guid, capture_key)``: the collision-resistant
    identity persisted with every publication (AS-06)."""
    feed_url = str(row.get("feed_url") or "").strip()
    guid = str(row.get("guid") or "")
    try:
        feed_key = _subscriptions().normalize_podcast_feed_url(feed_url)
    except Exception:
        feed_key = feed_url
    return feed_key, guid, _subscriptions().capture_key_for("podcast_rss", feed_key, guid)


def _check_corpus_identity(idx, existing: dict | None, row: dict, video_id: str) -> None:
    """AS-06: before writing at a shortened corpus id, run the one full-identity
    check shared with the standing-capture service
    (``source_subscriptions.podcast_identity_conflict``): the row's persisted
    feed URL/GUID, its capture key, its ``episode_id`` provenance and every
    episode already linked to it by ``yoink_video_id`` (the reverse legacy
    link) must all agree with this episode. Any disagreement, or a row whose
    identity cannot be established at all, raises before anything is
    overwritten; existing content and tombstones are left untouched."""
    if not existing:
        return
    feed_key, guid, capture_key = _episode_full_identity(row)
    episode_id = row.get("id")
    with idx._lock:
        reason = _subscriptions().podcast_identity_conflict(
            idx._conn, dict(existing), feed_key, guid, capture_key,
            episode_id=int(episode_id) if isinstance(episode_id, int) else None)
    if reason:
        raise CorpusIdentityConflict(
            f"corpus id {video_id}: {reason}; refusing to overwrite or link")


# A show folder holds the feed's artwork, each episode's recording and
# transcript ("<episode>--<32 hex>.transcript.json") and each published
# episode's corpus folder ("<title>-<11 hex>/"). Titles in these names shorten
# so no file passes the Windows path limit. The episode part shortens first.
# The show shortens only as far as an 8-character episode part needs, so it
# depends on the folder depth alone and every episode of a show shares one
# folder. Ordinary depths keep the full names.
_SHORTEST_SLUG = 8
# The transcript, plus room for a temporary copy that repeats its name
# (".<name>.<8>.tmp"; whisper_runner's own copy is the shorter ".<32 hex>.tmp").
_TRANSCRIPT_TAIL = len("--") + 32 + len(".transcript.json") + len("..12345678.tmp")
# A corpus folder holds "<folder name>.md" and ".json", their temporary copies
# (".<32 hex>.tmp") and, deepest, the media input record (".media-inputs/" +
# 64 hex + ".json"). Retranscription and caption repair, which write the longer
# names counted in CAPTURE_DEEPEST_NAME, work only in the Desktop library.
_CORPUS_DEEPEST_NAME = 83


def _corpus_room(title: int) -> int:
    """Longest path under a show folder for a corpus folder whose title part
    is ``title`` characters: its sidecar or its deepest file."""
    folder = title + len("-") + 11
    return 1 + folder + 1 + max(folder + len(".json"), _CORPUS_DEEPEST_NAME)


def _limit_applies() -> bool:
    """True where a longer path would fail: Windows without long paths for
    this process. Elsewhere the shortest names are used and the OS decides."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        enabled = ctypes.windll.ntdll.RtlAreLongPathsEnabled
        enabled.restype = ctypes.c_ubyte
        return not enabled()
    except (AttributeError, OSError):
        return True


def _show_folder(root, title, fallback) -> Path:
    """root/<show>, shortened only when a shortest episode name would not fit."""
    show = _slugify(title, fallback=fallback)
    free = WINDOWS_MAX_PATH - len(str(Path(root))) - 1 - max(
        1 + _SHORTEST_SLUG + _TRANSCRIPT_TAIL, _corpus_room(_SHORTEST_SLUG))
    if free < min(len(show), _SHORTEST_SLUG) and _limit_applies():
        raise PathTooLongError(WINDOWS_MAX_PATH - free + min(len(show), _SHORTEST_SLUG))
    return Path(root) / (show if len(show) <= free else show[:max(free, _SHORTEST_SLUG)].rstrip("-"))


def _corpus_slugs(row) -> tuple[str, str]:
    return (_slugify(row.get("podcast_title") or "Untitled podcast", fallback=f"feed-{row['feed_id']}"),
            _slugify(row.get("title") or "Untitled episode", fallback=f"ep-{row['id']}"))


def episode_corpus_folder(root, row):
    """root/<show>/<title>-<id>/ for an episode that has no corpus folder yet."""
    _, suffix = _episode_corpus_id(row)
    _, title = _corpus_slugs(row)
    show = _show_folder(root, row.get("podcast_title") or "Untitled podcast", f"feed-{row['feed_id']}")
    free = WINDOWS_MAX_PATH - len(str(show))
    while len(title) > _SHORTEST_SLUG and _corpus_room(len(title)) > free:
        title = title[:-1]
    return checked_path(root, show / f"{title.rstrip('-')}-{suffix}")


def _shortened_from(part: str, full: str) -> bool:
    return part == full or any(full[:n].rstrip("-") == part for n in range(_SHORTEST_SLUG, len(full)))


def _named_for_episode(root, row, corpus_path) -> Path | None:
    """The corpus folder holding ``corpus_path`` when its name was made for this
    episode at some library depth (root/<show>/<title>-<id>/<same name>.md,
    show and title full or shortened from the episode's own), else None."""
    _, suffix = _episode_corpus_id(row)
    show, title = _corpus_slugs(row)
    path = checked_path(root, Path(corpus_path))
    parts = path.relative_to(Path(root).absolute()).parts
    if len(parts) != 3 or parts[2] != parts[1] + ".md":
        return None
    name, sep, tail = parts[1].rpartition("-")
    if sep != "-" or tail != suffix or not _shortened_from(parts[0], show) or not _shortened_from(name, title):
        return None
    return path.parent


def _existing_corpus_folder(root, row, existing) -> Path | None:
    """This episode's corpus folder if it already exists: the one its index row
    records, at any library depth, or one with the full name whose sidecar
    names this episode. A republish keeps its folder; nothing is renamed."""
    video_id, suffix = _episode_corpus_id(row)
    try:
        folder = _named_for_episode(root, row, existing["corpus_path"]) if existing else None
        if folder is not None and folder.is_dir():
            return folder
    except (OSError, ValueError, TypeError):
        pass
    show, title = _corpus_slugs(row)
    try:
        folder = checked_path(root, Path(root) / show / f"{title}-{suffix}")
        sidecar = json.loads(read_checked_bytes(root, folder / f"{folder.name}.json", limit=64 * 1024 * 1024))
        if (sidecar.get("video_id"), sidecar.get("feed_url"), sidecar.get("guid")) == (
                video_id, *_episode_full_identity(row)[:2]):
            return folder
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def corpus_storage(idx, item, data_root):
    """Confirm both indexed files against the episode that owns this corpus."""
    root = podcast_storage(data_root)
    try:
        meta = json.loads(item.get("metadata_json") or "{}")
        with idx._lock:
            episode = get_episode_with_feed(idx, meta["episode_id"])
            if not episode or _episode_corpus_id(episode)[0] != item["video_id"]:
                raise ValueError
            _check_corpus_identity(idx, item, episode, item["video_id"])
        # Titles may have changed on the feed since this snapshot was published.
        saved = dict(episode, podcast_title=meta.get("podcast_title") or episode["podcast_title"],
                     title=item.get("title") or episode["title"])
        # A long title may have been shortened to fit the library's depth
        # when it was saved, and the library may have moved since.
        folder = _named_for_episode(root, saved, item["corpus_path"])
        if folder is None or checked_path(root, Path(item["sidecar_path"])) != folder / (folder.name + ".json"):
            raise ValueError
        return root
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise LibraryPathError("The saved files do not belong to this podcast episode.") from exc


def episode_media_path(idx, episode_id, data_root, *, transcript=False):
    """Match a recorded producer file to its episode, including 3.18.0 title-only names."""
    with idx._lock:
        row = get_episode_with_feed(idx, episode_id)
        if not row:
            raise ValueError("Podcast episode not found.")
        field = "transcript_local_path" if transcript else "audio_local_path"
        path = checked_path(podcast_storage(data_root), Path(row.get(field) or ""))
        rel = path.relative_to(Path(data_root) / "Podcasts")
        suffix = ".transcript.json" if transcript else path.suffix
        if (len(rel.parts) != 2 or not path.name.endswith(suffix)
                or not transcript and suffix.lower() not in (".mp3", ".wav")):
            raise ValueError("The recording is outside its episode folder.")
        name = path.name[:-len(suffix)]
        if "--" in name:
            identity = _episode_full_identity(row)[2].removeprefix("podcast:")[:32]
            matches = name.endswith("--" + identity)
        else:
            # 3.18.0 stored the feed folder only in the episode's path. A poll
            # may change the display title while this indexed file stays put.
            matches = (path.is_file() and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", rel.parts[0])
                       and name == _slugify(row["title"], fallback=f"ep-{episode_id}"))
        if not matches:
            raise ValueError("Download this episode again so Uoink can identify its recording.")
        if transcript and "--" not in name:
            claims = idx._conn.execute(
                "SELECT id, transcript_local_path FROM podcast_episodes WHERE transcript_local_path IS NOT NULL")
            if any(claim["id"] != episode_id and Path(claim["transcript_local_path"]).resolve() == path.resolve()
                   for claim in claims):
                raise ValueError("Another episode also claims this transcript.")
        if transcript and row.get("audio_local_path"):
            audio = checked_path(podcast_storage(data_root), Path(row["audio_local_path"]))
            if path != audio.with_suffix(".transcript.json"):
                raise ValueError("The transcript does not belong to this recording.")
        if not transcript and audio_path_owners(idx._conn, path) != [episode_id]:
            raise ValueError("Another episode also claims this recording.")
    return path


def _timestamp_label(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _source_deep_link(source_url: str, seconds: float | int | None) -> str:
    return citation_link(source_url, seconds)


def _valid_words(raw) -> list[dict] | None:
    """Word timings as stored ({word, start, end}); anything malformed is
    dropped, never an error, so old and new transcripts both read."""
    if not isinstance(raw, list):
        return None
    words = []
    for word in raw:
        if not isinstance(word, dict) or not isinstance(word.get("word"), str):
            continue
        start, end = word.get("start"), word.get("end")
        if (isinstance(start, bool) or isinstance(end, bool)
                or not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                or not math.isfinite(start) or not math.isfinite(end) or min(start, end) < 0):
            continue
        if word["word"].strip():
            words.append({"word": word["word"].strip(), "start": start, "end": max(start, end)})
    return words or None


def _transcript_from_bytes(data: bytes) -> tuple[dict, list[dict]]:
    try:
        raw = json.loads(data.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"transcript is not readable JSON: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("segments"), list):
        raise ValueError("transcript must be an object with a segments array")
    shaped: list[dict] = []
    for seq, segment in enumerate(raw["segments"]):
        if not isinstance(segment, dict):
            raise ValueError(f"transcript segment {seq} must be an object")
        try:
            start = float(segment["start"])
            end = float(segment["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"transcript segment {seq} requires numeric start and end"
            ) from exc
        text = segment.get("text")
        if start < 0 or end < start or not isinstance(text, str) or not text.strip():
            raise ValueError(
                f"transcript segment {seq} has invalid timing or text")
        item: dict[str, Any] = {
            "start": start, "end": end, "text": text.strip(),
            **transcript_review.scores(segment),
        }
        speaker = segment.get("speaker")
        if speaker is not None:
            if not isinstance(speaker, str):
                raise ValueError(f"transcript segment {seq} speaker must be text")
            if speaker.strip():
                item["speaker"] = speaker.strip()
        words = _valid_words(segment.get("words"))
        if words:
            item["words"] = words
        shaped.append(item)
    if not shaped and not raw.get("held_transcript_lines"):
        raise ValueError("transcript segments array is empty")
    return raw, shaped


def _load_transcript(path: Path, *, root) -> tuple[dict, list[dict]]:
    try:
        data = read_checked_bytes(root, path)
    except FileNotFoundError:
        raise FileNotFoundError(f"transcript file missing: {path}") from None
    except OSError as exc:
        raise ValueError(f"transcript is not readable JSON: {exc}") from exc
    return _transcript_from_bytes(data)


def load_completed_episode_transcript(idx, episode_id: int, *, data_root) -> dict | None:
    """Load a reusable DONE transcript, or return None when none is recorded.

    A recorded path that no longer loads is an integrity failure, not a cache
    miss. Callers may catch that failure and deliberately transcribe again.
    """
    episode = get_episode(idx, episode_id)
    if episode is None:
        raise LookupError(f"episode not found: {episode_id}")
    path_raw = episode.get("transcript_local_path")
    if episode.get("transcript_status") != "done" or not path_raw:
        return None
    path = episode_media_path(idx, episode_id, data_root, transcript=True)
    transcript, segments = _load_transcript(path, root=podcast_storage(data_root))
    normalized = dict(transcript)
    normalized["segments"] = segments
    return {"path": path, "transcript": normalized}


def _owned_file(data_root, value):
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or Path(path.parent.parent.name) != Path("Podcasts"):
        return None
    root = Path(data_root).resolve()
    if path.parent.parent.parent.resolve() != root:
        return None
    canonical = root / "Podcasts" / path.parent.name / path.name
    return canonical if path.resolve(strict=True) == canonical and canonical.is_file() else None


def _audio_rows(db):
    return db.execute(
        "SELECT e.id, e.audio_local_path, e.transcript_local_path, e.transcript_status, e.status, e.guid, f.feed_url "
        "FROM podcast_episodes e JOIN podcast_feeds f ON f.id=e.feed_id WHERE e.audio_local_path IS NOT NULL").fetchall()


def _audio_refs(rows):
    try:
        return Counter(Path(row["audio_local_path"]).resolve() for row in rows if row["audio_local_path"])
    except (OSError, RuntimeError, ValueError):
        # An unreadable alias cannot establish exclusive ownership.
        return Counter()


def _removable_audio(data_root, row, references):
    if row["status"] == EPISODE_STATUS_QUEUED or row["transcript_status"] != "done":
        return None
    try:
        path = _owned_file(data_root, row["audio_local_path"])
        if not path or path.suffix.lower() not in (".mp3", ".wav") or references[path] != 1:
            return None
        transcript = _owned_file(data_root, row["transcript_local_path"])
        if transcript != path.with_suffix(".transcript.json"):
            return None
        _load_transcript(transcript, root=podcast_storage(data_root))
        return path
    except (OSError, ValueError, RuntimeError):
        return None


def audio_storage(idx, data_root, protected=(), *, available=None):
    """Measure regular downloads under the library and validate removable pairs."""
    root = Path(data_root).resolve() / "Podcasts"
    files = {}
    if root.is_dir() and root.resolve() == root:
        for folder in root.iterdir():
            try:
                if not folder.is_dir() or folder.resolve() != folder:
                    continue
                for path in folder.iterdir():
                    try:
                        if path.suffix.lower() in (".mp3", ".wav") and _owned_file(data_root, path):
                            files[path] = path.stat().st_size
                    except (OSError, RuntimeError):
                        continue
            except (OSError, RuntimeError):
                continue
    with idx.read_snapshot() as db:
        rows = _audio_rows(db)
    references = _audio_refs(rows)
    removable = {}
    for row in rows:
        if row["id"] not in protected:
            path = _removable_audio(data_root, row, references)
            if path in files and (available is None or available(dict(row), path)):
                removable[row["id"]] = files[path]
    return {"bytes": sum(files.values()), "episodes": list(removable),
            "deletable_bytes": sum(removable.values())}


def _audio_lock_key(path):
    return "podcast-audio:" + os.path.normcase(str(path.resolve()))


def _unlink_download(root, path):
    """Pin the library directories while removing a single file."""
    with ExitStack() as held:
        if os.name == "nt":
            import _winapi
            # Directory handles without FILE_SHARE_DELETE prevent a rename or a
            # junction substitution between verification and the actual unlink.
            share_read_write = 0x1 | 0x2
            open_existing = 3
            directory_no_follow = 0x02000000 | 0x00200000  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
            file_list_directory = 0x0001
            for folder in (root, path.parent.parent, path.parent):
                handle = _winapi.CreateFile(str(folder), file_list_directory, share_read_write, 0, open_existing,
                                            directory_no_follow, 0)
                held.callback(_winapi.CloseHandle, handle)
                if folder.resolve(strict=True) != folder:
                    return False
            if path.resolve(strict=True) != path:
                return False
            path.unlink()
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(root, flags)
            held.callback(os.close, fd)
            for name in ("Podcasts", path.parent.name):
                fd = os.open(name, flags, dir_fd=fd)
                held.callback(os.close, fd)
            os.unlink(path.name, dir_fd=fd)
    return True


def delete_transcribed_audio(idx, data_root, episode_id):
    """Check both database references and download ownership at the unlink."""
    with idx.write_transaction() as db:
        rows = _audio_rows(db)
        row = next((item for item in rows if item["id"] == episode_id), None)
        path = _removable_audio(data_root, row, _audio_refs(rows)) if row else None
        if not path:
            return False
        try:
            lock = source_subscriptions.CaptureLock.try_acquire(data_root, _audio_lock_key(path))
            if not lock:
                return False
            with lock:
                if not _unlink_download(Path(data_root).resolve(), path):
                    return False
                db.execute("UPDATE podcast_episodes SET audio_local_path=NULL, audio_size_bytes=NULL, "
                           "audio_downloaded_at=NULL WHERE id=?", (episode_id,))
        except (OSError, ValueError):
            return False
        return True


def _link_episode_to_yoink(idx, episode_id: int, video_id: str) -> None:
    with idx.write_transaction() as conn:
        cur = conn.execute(
            "UPDATE podcast_episodes SET yoink_video_id=?, status=? WHERE id=?",
            (video_id, EPISODE_STATUS_TRANSCRIBED, episode_id))
        if cur.rowcount != 1:
            raise LookupError(f"episode not found: {episode_id}")


@uoink_usage.capture("podcast")
def episode_to_corpus(idx, episode_id: int, *, data_root: Path, topic_classifier=None) -> dict:
    """Publish a completed episode transcript into the shared corpus.

    Identity and file paths are deterministic, so retrying repairs a partial
    write without duplicating the yoink, FTS row, citations, or episode link.
    The MP3 remains flat in the feed directory; Markdown and its sidecar live
    together in a per-episode folder.
    """
    row = get_episode_with_feed(idx, episode_id)
    if row is None:
        raise LookupError(f"episode not found: {episode_id}")
    transcript_path_raw = row.get("transcript_local_path")
    if not transcript_path_raw:
        raise FileNotFoundError("episode has no transcript_local_path")
    root = podcast_storage(data_root)
    transcript_path = episode_media_path(idx, episode_id, data_root, transcript=True)
    # Consume the mutable transcript once, then mint. A newer owner that
    # completes before this ticket is obtained cannot be replaced by these
    # already-read bytes (BC-3d / BD2-02).
    try:
        transcript_bytes = read_checked_bytes(root, transcript_path)
    except FileNotFoundError:
        raise FileNotFoundError(f"transcript file missing: {transcript_path}") from None
    except OSError as exc:
        raise ValueError(f"transcript is not readable JSON: {exc}") from exc
    transcript_raw, segments = _transcript_from_bytes(transcript_bytes)
    source_url = _episode_source_url(row)
    video_id, _ = _episode_corpus_id(row)
    podcast_title = row.get("podcast_title") or "Untitled podcast"
    episode_title = row.get("title") or "Untitled episode"
    existing = idx.get_yoink(video_id)
    # AS-06: the shortened corpus id is not the identity. Refuse to write over
    # a row that carries another feed/GUID, and persist the full identity
    # (normalized feed URL, GUID, capture key) with this publication.
    _check_corpus_identity(idx, existing, row, video_id)
    folder = _existing_corpus_folder(root, row, existing) or episode_corpus_folder(root, row)
    corpus_path = folder / f"{folder.name}.md"
    sidecar_path = folder / f"{folder.name}.json"
    # BC-2/BC-3d/BC-3f: mint after consuming the transcript file, carry
    # those exact bytes on the ticket, and recheck them under the fence
    # before building or replacing files and again inside publication.
    import library_media as _media_fence  # noqa: WPS433 -- lazy: keeps module import graph unchanged
    with idx._lock:
        media_ready = _media_fence.schema_ready(idx._conn)
    ticket = (idx.begin_media_publication(
                  video_id, folder=folder, root=root,
                  input_files={transcript_path: transcript_bytes})
              if media_ready else None)
    if ticket is not None:
        with _media_fence.publication_storage(root):
            _media_fence.require_unchanged_input_bytes(transcript_path, transcript_bytes)

    speakers = list(dict.fromkeys(
        segment["speaker"] for segment in segments if segment.get("speaker")
    ))
    transcript_citations: list[dict] = []
    header_lines = [
        f"# {episode_title}", "", f"**Podcast:** {podcast_title}",
        f"**Source:** {source_url}",
    ]
    if row.get("published_at"):
        header_lines.append(f"**Published:** {row['published_at']}")
    header_lines.append("")
    for seq, segment in enumerate(segments):
        deep_link = _source_deep_link(source_url, segment["start"])
        transcript_citations.append({
            "kind": "transcript_chunk", "seq": seq,
            "timestamp_start": segment["start"],
            "timestamp_end": segment["end"], "text": segment["text"],
            "file_path": None, "youtube_deep_link": None,
            "source_url": source_url, "source_deep_link": deep_link,
            "speaker": segment.get("speaker"),
        })
    feed_key, guid, capture_key = _episode_full_identity(row)
    captured_at = (existing or {}).get("yoinked_at") or _now_iso()
    artwork_url = episode_artwork_url(idx, episode_id)
    # A republish keeps the shelf the user (or an earlier pass) chose. A new
    # episode is shelved from its transcript when the caller passes a router.
    topic = (existing or {}).get("topic")
    if not topic or str(topic).strip().lower() == "uncategorized":
        topic = "Uncategorized"
        if topic_classifier is not None:
            try:
                topic = topic_classifier({
                    "title": episode_title, "channel": podcast_title, "description": "",
                    "source_type": "podcast", "url": source_url,
                    "transcript": " ".join(s["text"] for s in segments[:400]),
                }) or "Uncategorized"
            except Exception as exc:  # a shelf never blocks publication
                log.warning("podcast shelf routing failed: %s", exc)
    record = {
        "video_id": video_id, "slug": folder.name,
        "channel": podcast_title, "author": podcast_title,
        "title": episode_title, "topic": topic,
        "hook_type": None, "yoinked_at": captured_at,
        "corpus_path": str(corpus_path), "sidecar_path": str(sidecar_path),
        "health_score_json": None,
        "metadata_json": json.dumps({
            "url": source_url, "platform": "podcast",
            "content_type": "episode",
            "has_transcript_words": bool(segments),
            "duration_seconds": row.get("duration_seconds"),
            "upload_date": row.get("published_at"),
            "podcast_title": podcast_title,
            "artwork_url": artwork_url,
            "episode_id": episode_id,
            # AS-06: full identity provenance behind the shortened corpus id.
            "feed_url": feed_key,
            "guid": guid,
            "capture_key": capture_key,
        }, ensure_ascii=False),
        "schema_version": 2, "source_type": "episode",
        "platform": "podcast",
    }

    # Phase 6 (phase6-v1, BC-2): build the media snapshot from the already-
    # loaded transcript only (no fetch, no model) and render the transcript
    # section with the shared media renderer. The block's annotations do not
    # depend on the corpus bytes, so a provisional block renders the Markdown,
    # and the sealed block then binds the final corpus/source revisions. The
    # podcast adapter supplies no chapters, and no media-fragment player path
    # is verified, so playback records kind "none" with a null seek URL.
    import clips as _clips_mod  # noqa: WPS433 -- lazy: keeps module import graph unchanged
    import library_cards as _cards_mod  # noqa: WPS433
    import library_media as _media_mod  # noqa: WPS433
    import library_resources as _resources_mod  # noqa: WPS433
    media_item = dict(record, url=source_url)
    playback = {"source_url": _resources_mod.safe_url(source_url),
                "seek_url": None, "seek_kind": "none"}
    provisional, _ = _media_mod.transcript_snapshot(
        video_id=video_id, source_revision="0" * 64, cues=transcript_citations,
        transcript=transcript_raw, transcript_bytes=transcript_bytes,
        corpus_revision="0" * 64, playback=playback)
    markdown = "\n".join(header_lines) + "\n" + _media_mod.render_markdown(
        media_item, transcript_citations, chapters=[], annotations=provisional)
    if transcript_raw.get("held_transcript_lines"):
        markdown += "\n" + transcript_review.notice(transcript_raw["held_transcript_lines"]) + "\n"
    corpus_bytes = markdown.encode("utf-8")
    corpus_head = corpus_bytes[:_cards_mod.CORPUS_READ_BYTES].decode("utf-8", "replace")
    source_revision = _cards_mod.build_card(
        media_item, _clips_mod.merge_cues(transcript_citations, media_item),
        corpus_text=corpus_head)["source_revision"]
    media_block, media_artifact = _media_mod.transcript_snapshot(
        video_id=video_id, source_revision=source_revision, cues=transcript_citations,
        transcript=transcript_raw, transcript_bytes=transcript_bytes,
        corpus_revision=hashlib.sha256(corpus_bytes).hexdigest(), playback=playback)
    sidecar_transcript = []
    for seq, (citation, annotation) in enumerate(zip(transcript_citations, media_block["cues"])):
        citation["speaker"] = annotation["speaker"]
        citation["speaker_provenance_json"] = (
            _media_mod.canonical_json(annotation["speaker_provenance"])
            if annotation["speaker_provenance"] is not None else None)
        sidecar_transcript.append({
            "start": citation["timestamp_start"], "end": citation["timestamp_end"],
            "text": citation["text"], "speaker": annotation["speaker"],
            "speaker_provenance": annotation["speaker_provenance"],
            "source_url": citation["source_url"],
            "source_deep_link": citation["source_deep_link"],
            "youtube_deep_link": None,
            # 3.18: word timings from local Whisper, when the transcript has them.
            **({"words": segments[seq]["words"]} if segments[seq].get("words") else {}),
            **transcript_review.scores(segments[seq]),
        })
    sidecar = {
        "schema_version": 2,
        "video_id": video_id,
        "slug": folder.name,
        "source_type": "episode",
        "platform": "podcast",
        "url": source_url,
        "source_url": source_url,
        "feed_url": feed_key,
        "guid": guid,
        "capture_key": capture_key,
        "podcast_title": podcast_title,
        "artwork_url": artwork_url,
        "episode_title": episode_title,
        "title": episode_title,
        "channel": podcast_title,
        "author": podcast_title,
        # RSS core metadata identifies the show, not necessarily its host.
        # Keep the dashboard field explicit and null instead of presenting
        # the show title as a person.
        "host": None,
        "duration_seconds": row.get("duration_seconds"),
        "published_at": row.get("published_at"),
        "upload_date": row.get("published_at"),
        "yoinked_at": captured_at,
        "transcript_model": (
            row.get("transcript_model_used") or transcript_raw.get("model")),
        "language": transcript_raw.get("language"),
        # Phase 6: this OR remains a compatibility projection only; readers
        # inspect media_depth.diarization_state and the run records instead.
        "diarization_ran": bool(
            row.get("diarization_ran") or transcript_raw.get("diarization_ran")),
        "speakers": speakers,
        "transcript": sidecar_transcript,
        **({"held_transcript_lines": transcript_raw["held_transcript_lines"]}
           if transcript_raw.get("held_transcript_lines") else {}),
        "media_depth": media_block,
    }
    sidecar_bytes = (json.dumps(sidecar, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if media_ready:
        # BC-2/BD-04/BC-3d: one complete publication operation. The
        # ownership ticket was minted after the transcript bytes were
        # consumed; those exact bytes are rechecked here so a newer owner
        # that completed at mint cannot be replaced. The item row is
        # upserted first (the publisher binds against it). Phase 3 S16
        # injects a crash at insert_citations after that row exists; first
        # publication still hits the seam with an empty batch so a crash
        # leaves the yoink without citations. Replacement must not commit
        # the new cues before the fenced snapshot (BD-04): a projector
        # failure then preserves the prior complete rows. The fenced
        # publisher writes the owned artifact, corpus and sidecar
        # (sidecar last), commits the citation/media/clip rows together,
        # prunes obsolete owned inputs and invalidates Phase 2 work.
        # Retry replays the same inputs.
        with _media_mod.publication_storage(root):
            _media_mod.require_unchanged_input_bytes(transcript_path, transcript_bytes)
        idx.upsert_yoink(record, content=markdown)
        materialized = None
        try:
            with idx._lock:
                materialized = idx._conn.execute(
                    "SELECT 1 FROM media_depth WHERE video_id=?", (video_id,)
                ).fetchone()
        except sqlite3.Error:
            materialized = None
        if materialized is None:
            idx.insert_citations(video_id, [])
        idx.publish_media_snapshot(
            video_id, cues=transcript_citations, media_block=media_block,
            artifacts={
                str(folder / _media_mod.MEDIA_INPUTS_DIR
                    / (hashlib.sha256(media_artifact).hexdigest() + ".json")): media_artifact,
                str(corpus_path): corpus_bytes,
                str(sidecar_path): sidecar_bytes,
            },
            ticket=ticket)
    else:
        # Legacy schema (migration 0030 absent): the pre-Phase 6 file-then-
        # rows sequence; no media snapshot can be materialized.
        with _media_mod.publication_storage(root):
            _media_mod.archive_artifact(folder, media_artifact)
            _media_mod._atomic_replace(corpus_path, corpus_bytes)
            _media_mod._atomic_replace(sidecar_path, sidecar_bytes)
        idx.upsert_yoink(record, content=markdown)
        idx.insert_citations(video_id, transcript_citations)
    _link_episode_to_yoink(idx, episode_id, video_id)
    return {
        "ok": True, "episode_id": episode_id, "video_id": video_id,
        "slug": folder.name, "corpus_path": str(corpus_path),
        "sidecar_path": str(sidecar_path), "source_url": source_url,
        "citations": len(transcript_citations), "segments": len(segments),
        "speakers": speakers,
        "source_revision": source_revision,
        "media_revision": media_block["media_revision"],
    }


def reconcile_episode_corpus_links(
        idx, *, data_root: Path, repair: bool = False) -> dict:
    """Find podcast corpus rows whose source episode lacks its completion link.

    The deterministic episode video ID lets this detect the narrow crash window
    after corpus upsert but before ``yoink_video_id`` is stored. With ``repair``
    enabled, the normal idempotent bridge is run again for every loadable item.
    """
    with idx._lock:
        corpus_ids = {
            str(row["video_id"])
            for row in idx._conn.execute(
                "SELECT video_id FROM yoinks "
                "WHERE platform='podcast' AND source_type='episode'"
            ).fetchall()
        }
        episode_rows = idx._conn.execute(
            "SELECT e.*, f.feed_url, f.title AS podcast_title, "
            "f.homepage AS podcast_homepage "
            "FROM podcast_episodes e JOIN podcast_feeds f ON f.id=e.feed_id "
            "WHERE e.yoink_video_id IS NULL ORDER BY e.id"
        ).fetchall()
    items: list[dict] = []
    repaired = 0
    for raw in episode_rows:
        episode = dict(raw)
        video_id, _suffix = _episode_corpus_id(episode)
        if video_id not in corpus_ids:
            continue
        transcript_path = episode.get("transcript_local_path")
        repairable = False
        reason = None
        if not transcript_path:
            reason = "episode has no transcript_local_path"
        else:
            try:
                path = episode_media_path(idx, episode["id"], data_root, transcript=True)
                _load_transcript(path, root=podcast_storage(data_root))
                repairable = True
            except (OSError, ValueError) as exc:
                reason = str(exc)
        item = {
            "episode_id": int(episode["id"]),
            "video_id": video_id,
            "title": episode.get("title") or "Untitled episode",
            "transcript_status": episode.get("transcript_status"),
            "repairable": repairable,
            "repaired": False,
            "error": reason,
        }
        if repair and repairable:
            try:
                result = episode_to_corpus(
                    idx, int(episode["id"]), data_root=Path(data_root))
                item["repaired"] = True
                item["result"] = result
                repaired += 1
            except Exception as exc:  # report every repair failure to doctor
                item["error"] = f"{type(exc).__name__}: {exc}"
        items.append(item)
    remaining = len(items) - repaired
    return {
        "ok": remaining == 0,
        "checked": len(corpus_ids),
        "orphaned": len(items),
        "repairable": sum(1 for item in items if item["repairable"]),
        "repaired": repaired,
        "remaining": remaining,
        "repair_command": "python server.py --reconcile-podcast-corpus",
        "items": items,
    }


def _episode_audio_path(data_root: Path, feed_row: dict,
                         episode_row: dict) -> Path:
    ep_slug = _slugify(episode_row.get("title"),
                        fallback=f"ep-{episode_row.get('id') or 0}")
    audio_format = "mp3"
    if sys.platform == "darwin":
        import _platform
        audio_format = _platform.podcast_audio_format()
    identity = _episode_full_identity({"feed_url": feed_row.get("feed_url"), "guid": episode_row.get("guid")})[2]
    tail = f"--{identity.removeprefix('podcast:')[:32]}"
    # A recording already saved for this episode keeps its name and folder,
    # wherever the library's depth would put a new one.
    try:
        recorded = checked_path(podcast_storage(data_root), Path(episode_row.get("audio_local_path") or ""))
        if (len(recorded.relative_to(_podcast_root(data_root)).parts) == 2 and recorded.is_file()
                and recorded.name.endswith(f"{tail}.{audio_format}")):
            return recorded
    except (OSError, ValueError):
        pass
    folder = checked_path(podcast_storage(data_root), _show_folder(
        _podcast_root(data_root), feed_row.get("title") or feed_row.get("feed_url"),
        f"feed-{feed_row.get('id') or 0}"))
    # The deepest file is folder/<episode>--<32 hex>.transcript.json (with room for a copy).
    free = WINDOWS_MAX_PATH - len(str(folder)) - 1 - _TRANSCRIPT_TAIL
    if len(ep_slug) > free:
        ep_slug = ep_slug[:max(free, _SHORTEST_SLUG)].rstrip("-")
    path = folder / f"{ep_slug}{tail}.{audio_format}"
    ensure_parent(podcast_storage(data_root), path)
    return path


def _record_audio_result(idx, episode_id: int, *,
                          local_path: str | None,
                          size_bytes: int | None,
                          error: str | None,
                          status: str) -> None:
    with idx.write_transaction() as conn:
        conn.execute(
            "UPDATE podcast_episodes SET "
            "  audio_local_path = COALESCE(?, audio_local_path), "
            "  audio_downloaded_at = ?, "
            "  audio_size_bytes = COALESCE(?, audio_size_bytes), "
            "  audio_download_error = ?, "
            "  status = ? "
            "WHERE id = ?",
            (local_path, _now_iso() if local_path else None,
             size_bytes, error, status, episode_id))


def _is_http_url(value) -> bool:
    """True only for absolute http:// or https:// URLs with a host."""
    try:
        parts = urlparse(str(value or ""))
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def audio_path_owners(conn, path):
    path = path.resolve()
    return [row["id"] for row in conn.execute(
        "SELECT id,audio_local_path FROM podcast_episodes WHERE audio_local_path IS NOT NULL")
        if Path(row["audio_local_path"]).resolve() == path]


def _reuse_recorded_audio(idx, episode_id, recorded, data_root, target):
    if not recorded or not Path(recorded).is_file():
        return None
    try:
        saved = _owned_file(data_root, recorded)
    except FileNotFoundError:
        return None
    if saved is None or saved.suffix.lower() not in (".mp3", ".wav"):
        return None
    # Old title-only names have no double hyphen. A new filename also has
    # to match the episode's identity, even if its display title changed.
    _, separator, identity = saved.stem.rpartition("--")
    if separator and not target.stem.endswith("--" + identity):
        return None
    with ExitStack() as held:
        if saved != target:
            lock = source_subscriptions.CaptureLock.acquire(data_root, _audio_lock_key(saved), timeout=5)
            if lock is None:
                return {"ok": False, "error": "Episode audio is busy. Try again."}
            held.enter_context(lock)
        with idx.write_transaction() as conn:
            owners = audio_path_owners(conn, saved)
            if len(owners) > 1:
                # No row can identify this legacy recording. Preserve the file and transcripts.
                conn.executemany("UPDATE podcast_episodes SET audio_local_path=NULL, audio_size_bytes=NULL, "
                                 "audio_downloaded_at=NULL WHERE id=?", [(owner,) for owner in owners])
        if owners != [episode_id] or not saved.is_file():
            return None
        try:
            if episode_media_path(idx, episode_id, data_root) != checked_path(podcast_storage(data_root), saved):
                return None
            with open_regular(podcast_storage(data_root), saved, binary=True) as audio:
                size = os.fstat(audio.fileno()).st_size
        except (OSError, ValueError):
            return None
        if not size:
            return None
        _record_audio_result(idx, episode_id, local_path=str(saved), size_bytes=size,
                             error=None, status=EPISODE_STATUS_DOWNLOADED)
        return {"ok": True, "episode_id": episode_id, "local_path": str(saved),
                "size_bytes": size, "skipped_existing": True}


def download_episode_audio(idx, episode_id: int, *,
                            data_root: Path,
                            ytdlp_cmd: list[str] | None = None,
                            timeout_sec: int = 600,
                            resolve_url=None) -> dict:
    """Download an episode's MP3 via yt-dlp + ffmpeg into the per-feed
    folder. Reuse a complete download only when its row owns the file.
    resolve_url is an explicit test injection for URL admission."""
    episode = get_episode(idx, episode_id)
    if episode is None:
        return {"ok": False, "error": f"episode not found: {episode_id}"}
    feed = get_feed(idx, episode["feed_id"])
    if feed is None:
        return {"ok": False,
                "error": f"feed {episode['feed_id']} not found"}
    if not episode.get("audio_url"):
        return {"ok": False, "error": "episode has no audio_url"}
    # SEC-01 (security review 2026-09-04): the enclosure URL is attacker-
    # controlled feed content. Only http(s) may reach yt-dlp, and it always
    # follows a "--" so it can never be parsed as an option (e.g. --exec).
    if not _is_http_url(episode["audio_url"]):
        _record_audio_result(idx, episode_id, local_path=None, size_bytes=0,
                             error="audio_url is not an http(s) URL",
                             status="error")
        return {"ok": False, "error": "audio_url is not an http(s) URL"}

    try:
        out_path = _episode_audio_path(Path(data_root), feed, episode)
    except PathTooLongError as exc:
        return {"ok": False, "episode_id": episode_id, "error": str(exc)}
    except OSError:
        return {"ok": False, "episode_id": episode_id, "error": "The podcast download folder is unavailable."}
    lock = source_subscriptions.CaptureLock.acquire(data_root, _audio_lock_key(out_path), timeout=5)
    if lock is None:
        return {"ok": False, "error": "Episode audio is busy. Try again."}
    with lock:
        # Another downloader may have finished while we waited for the lock.
        episode = get_episode(idx, episode_id)
        if not episode:
            return {"ok": False, "error": "Episode was removed."}
        cached = _reuse_recorded_audio(idx, episode_id, episode.get("audio_local_path"), data_root, out_path)
        if cached is not None:
            return cached
        if out_path.exists():
            with idx._lock:
                if any(owner != episode_id for owner in audio_path_owners(idx._conn, out_path)):
                    return {"ok": False, "error": "Another episode owns this audio file."}
        # The downloader sees only a private scratch directory. Copy the completed
        # recording to a checked, same-filesystem temporary file for publication.
        with tempfile.TemporaryDirectory(prefix="uoink-podcast-download-") as tmp:
            return _download_audio_file(idx, episode_id, episode, out_path, Path(tmp),
                                        ytdlp_cmd, timeout_sec, resolve_url, podcast_storage(data_root))


def _as_library_audio(staging: Path, suffix: str, run) -> Path | None:
    """Convert a finished download to the library's audio format, or return None if there is none.

    Uoink does this instead of yt-dlp's --extract-audio, which lets ffprobe open
    whatever a feed served under an audio name. See _platform.MEDIA_FILES_ONLY."""
    import _platform

    downloads = [path for path in staging.glob("audio.*") if path.is_file() and path.stat().st_size
                 and path.suffix != ".ytdl" and ".part" not in path.name]
    if len(downloads) != 1:
        return None
    download, = downloads
    probe = run([_platform.media_binary("ffprobe"), "-v", "error", *_platform.MEDIA_FILES_ONLY,
                 "-select_streams", "a", "-show_entries", "stream=codec_name:format=format_name",
                 "-of", "json", str(download)])
    try:
        found = json.loads(probe.stdout) if probe.returncode == 0 else {}
    except ValueError:
        found = {}
    codecs = [stream.get("codec_name") for stream in found.get("streams") or []]
    if not codecs:
        raise ValueError("The download isn't an audio file Uoink can read.")
    codec, encode = {".mp3": ("mp3", ["libmp3lame", "-q:a", "0"]), ".wav": ("pcm_s16le", ["pcm_s16le"])}[suffix]
    if codecs == [codec]:
        if download.suffix == suffix and found.get("format", {}).get("format_name") == suffix[1:]:
            return download
        encode = ["copy"]
    converted = staging / f"converted{suffix}"
    done = run([_platform.media_binary("ffmpeg"), "-nostdin", "-v", "error", "-y", *_platform.MEDIA_FILES_ONLY,
                "-i", str(download), "-vn", "-c:a", *encode, str(converted)])
    if done.returncode:
        raise ValueError("Couldn't convert the recording: " + (done.stderr or "ffmpeg failed").strip()[-400:])
    return converted


def _download_audio_file(idx, episode_id, episode, out_path, staging, ytdlp_cmd, timeout_sec, resolve_url, root):
    import _platform

    try:
        audio_url = (resolve_url or source_subscriptions.resolve_public_http_url)(
            episode["audio_url"], user_agent=_FEED_USER_AGENT)
    except Exception as exc:
        error = f"audio URL refused or unreachable: {exc}"
        refused = (isinstance(exc, source_subscriptions.ServiceError)
                   and exc.code in ("unsupported_source", "validation_error"))
        _record_audio_result(idx, episode_id, local_path=None, size_bytes=0,
                             error=error, status="error" if refused else EPISODE_STATUS_NEW)
        return {"ok": False, "episode_id": episode_id, "error": error}

    refusal = _platform.capability_refusal(_platform.media_capability())
    if refusal is not None:
        return refusal

    # Move to status='queued' if not already there. This makes the row
    # show up in the in-flight section of the dashboard during the
    # download (which can take several minutes for an hour-long pod).
    if episode["status"] != EPISODE_STATUS_QUEUED:
        set_episode_status(idx, episode_id, EPISODE_STATUS_QUEUED)

    # Drop the extension; yt-dlp adds the one that fits the download.
    out_stem = staging / "audio"
    cmd = list(ytdlp_cmd or [])
    if not cmd:
        # Lazy import to avoid a hard server.py dependency from here.
        try:
            import server as _server  # noqa: WPS433
            cmd = list(getattr(_server, "YTDLP_CMD", []))
        except Exception:
            cmd = []
    if not cmd:
        return {"ok": False, "error": "yt-dlp command not configured"}

    if sys.platform == "darwin":
        media_args = _platform.ytdlp_media_args()
        if media_args:
            # YTDLP_CMD already contains these in a bundle. Replace any supplied
            # location too, so custom commands cannot escape the bundle policy.
            cleaned = []
            skip = False
            for arg in cmd:
                if skip:
                    skip = False
                elif arg == "--ffmpeg-location":
                    skip = True
                elif arg != "--ignore-config" and not arg.startswith("--ffmpeg-location="):
                    cleaned.append(arg)
            cmd = cleaned + media_args
    args = cmd + [
        "--no-progress",
        "-f", "bestaudio/best",
        "--fixup", "never",  # yt-dlp's repair step reads the file with ffprobe too
        "--max-filesize", str(_AUDIO_MAX_BYTES),
        "-o", str(out_stem) + ".%(ext)s",
        "--",
        audio_url,
    ]
    log.info("podcast download: episode_id=%d url=%s -> %s",
              episode_id, episode["audio_url"], out_path)
    start = subprocess.run
    if os.name != "nt":
        from uoink_processes import run_owned as start
    deadline = time.monotonic() + timeout_sec

    def run(command):
        # The download and the conversion share one time limit.
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(command, timeout_sec)
        return start(command, capture_output=True, text=True, check=False, timeout=left,
                     **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))

    try:
        cp = run(args)
        completed = _as_library_audio(staging, out_path.suffix, run) if cp.returncode == 0 else None
    except subprocess.TimeoutExpired:
        _record_audio_result(idx, episode_id, local_path=None,
                              size_bytes=None,
                              error=f"download timed out after {timeout_sec}s",
                              status=EPISODE_STATUS_NEW)
        return {"ok": False, "episode_id": episode_id,
                "error": "timeout"}
    except (OSError, ValueError) as exc:
        error = str(exc) if isinstance(exc, ValueError) else "Couldn't convert the recording."
        _record_audio_result(idx, episode_id, local_path=None, size_bytes=None, error=error,
                             status=EPISODE_STATUS_NEW)
        return {"ok": False, "episode_id": episode_id, "error": error}
    if cp.returncode != 0:
        err = (cp.stderr or cp.stdout or "yt-dlp failed").strip()[-512:]
        _record_audio_result(idx, episode_id, local_path=None,
                              size_bytes=None, error=err,
                              status=EPISODE_STATUS_NEW)
        return {"ok": False, "episode_id": episode_id, "error": err}
    if completed is None or not completed.is_file() or completed.stat().st_size == 0:
        _record_audio_result(idx, episode_id, local_path=None,
                              size_bytes=None,
                              error="output file missing post-download",
                              status=EPISODE_STATUS_NEW)
        return {"ok": False, "episode_id": episode_id,
                "error": "output file missing"}
    try:
        with open_regular(staging, completed, binary=True) as audio, atomic_output(out_path, root=root) as output:
            shutil.copyfileobj(audio, output)
            size = output.tell()
    except OSError:
        error = "Could not save the recording in the podcast folder."
        _record_audio_result(idx, episode_id, local_path=None, size_bytes=None,
                             error=error, status=EPISODE_STATUS_NEW)
        return {"ok": False, "episode_id": episode_id, "error": error}
    _record_audio_result(idx, episode_id, local_path=str(out_path),
                          size_bytes=size, error=None,
                          status=EPISODE_STATUS_DOWNLOADED)
    return {"ok": True, "episode_id": episode_id,
            "local_path": str(out_path), "size_bytes": size,
            "feed_id": episode["feed_id"]}
