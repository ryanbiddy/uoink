"""v3.2 Universal Site Uoinking — page extraction + allowlist.

Page capture uses a bounded, pinned static fetch. The article extractor and
legacy text fallback use those same bytes. Save a JavaScript page from its
open tab in the extension. The optional renderer cannot enforce the socket
policy and is disabled for network captures.

Allowlist behaviour:
- Patterns are bare hostnames or hostname-with-wildcard
  ('*.docs.example.com'). NOT URL prefixes -- the extension scopes
  by host_permissions, so matching by host is the right granularity.
- _host_matches normalizes case + strips port + supports leading
  wildcards. No regex escaping risk since patterns aren't regex.

Page site rules (3.20, PageSitePolicy):
- page_capture_sites 'public' (default) admits any public http(s) page;
  'listed' keeps the pre-3.20 rule (only listed sites). agent_page_capture
  'listed' keeps agent captures on the list while the user's own pastes
  stay open. page_blocked_sites is refused in both modes.
- A listed site keeps exactly its pre-3.20 rules. A site admitted only
  because public pages are open gets stricter ones: the usual web port,
  no home-network names, no address on this computer's own network, and
  no Crawl4AI renderer. All of source_subscriptions' public-network checks
  (pinned DNS, every redirect re-checked) apply to both.

Module surface:
- _CRAWL4AI_AVAILABLE        runtime probe result
- DEFAULT_ALLOW_SEEDS        the 4 default hostnames from migration 0015
- list_allowed (idx)
- add_allowed (idx, pattern)
- remove_allowed (idx, pattern)
- host_is_allowed (idx, url)
- extract_page (idx, url, render_mode, include_screenshot,
                 follow_links_depth) -> structured dict
- persist_page_yoink (idx, extract_result, *, data_root) -> yoink row id

Transport (HTTP + MCP) is owned by server.py + uoink_mcp_tools.py."""

from __future__ import annotations

import json
import contextlib
import contextvars
import hashlib
import ipaddress
import logging
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from functools import partial, wraps
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import source_subscriptions
import article_extractor
from uoink_core.storage import _atomic_write_text

log = logging.getLogger("uoink.page_extractor")


# ---- Crawl4AI lazy probe (CC's v3.1.3 FLAG-1 hygiene applied) ----------
def _probe_crawl4ai() -> bool:
    try:
        import crawl4ai  # noqa: F401
        return True
    except BaseException as e:  # noqa: BLE001 -- same posture as whisperx
        log.info("crawl4ai unavailable: %s: %s", type(e).__name__, e)
        return False


_CRAWL4AI_AVAILABLE = _probe_crawl4ai()


def is_crawl4ai_available() -> bool:
    """O(1) cached probe result. Used by /diagnose + the dashboard's
    'engine' surface."""
    return _CRAWL4AI_AVAILABLE


# ---- enums + constants -------------------------------------------------
ENGINE_CRAWL4AI = "crawl4ai"
ENGINE_STDLIB = "stdlib"
ENGINE_READABILITY = article_extractor.ENGINE

RENDER_MODE_JS = "js"
RENDER_MODE_STATIC = "static"
_RENDER_MODES = (RENDER_MODE_JS, RENDER_MODE_STATIC)

DEFAULT_ALLOW_SEEDS = ("youtube.com", "youtu.be", "x.com", "twitter.com")

# Source-type tag persisted on the yoink row.
SOURCE_TYPE_PAGE = "page"
DOM_CAPTURE_SOURCE = "browser_dom"

# ---- Phase 2 source-agnostic taxonomy -------------------------------------
# The `platform` column stores one clean tag per source network. These are
# the values the Library's Platform facet filters on, so they stay short and
# stable (x, not "twitter"; web, not "generic").
PLATFORM_YOUTUBE = "youtube"
PLATFORM_X = "x"
PLATFORM_REDDIT = "reddit"
PLATFORM_PODCAST = "podcast"
PLATFORM_WEB = "web"
# Short-form video networks (context-layer item 2). TikToks and Instagram
# Reels are their own platform facet; a YouTube Short stays platform=youtube
# (it IS YouTube) but is tagged source_type='short_video' so it filters
# alongside the others. See server._normalize_short_video_url.
PLATFORM_TIKTOK = "tiktok"
PLATFORM_INSTAGRAM = "instagram"
# A note the user wrote to themselves. Not a source network, but it slots into
# the same platform facet so a note filters like any other uoink. Kept 1:1 with
# source_type='note', the way every other source maps (x_thread->x, page->web).
PLATFORM_NOTE = "note"
# An image / meme the user saved (context-layer item 3). Like a note, it isn't a
# source network, but it slots into the same platform facet so an image filters
# like any other uoink. Kept 1:1 with source_type='image'.
PLATFORM_IMAGE = "image"
KNOWN_PLATFORMS = (PLATFORM_YOUTUBE, PLATFORM_X, PLATFORM_REDDIT, "hn",
                   PLATFORM_PODCAST, PLATFORM_WEB, PLATFORM_TIKTOK,
                   PLATFORM_INSTAGRAM, PLATFORM_NOTE, PLATFORM_IMAGE)

# source_type (already stored per capture route) -> platform.
#
# NOTE: 'short_video' is deliberately NOT in this table. A short is
# multi-platform (a TikTok, a Reel, OR a YouTube Short), so its platform must
# come from the URL host, not the source_type. platform_for() falls through to
# host detection for it.
_SOURCE_TYPE_PLATFORM = {
    "video": PLATFORM_YOUTUBE,
    "x_thread": PLATFORM_X,
    "x_article": PLATFORM_X,
    "reddit_thread": PLATFORM_REDDIT,
    "hn_thread": "hn",
    "page": PLATFORM_WEB,
    "episode": PLATFORM_PODCAST,
    "note": PLATFORM_NOTE,
    "image": PLATFORM_IMAGE,
}

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
_X_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com",
            "mobile.twitter.com"}
_REDDIT_HOSTS = {"reddit.com", "www.reddit.com", "old.reddit.com",
                 "new.reddit.com"}
_TIKTOK_HOSTS = {"tiktok.com", "www.tiktok.com", "m.tiktok.com",
                 "vm.tiktok.com", "vt.tiktok.com"}
_INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com"}


def platform_for(source_type: str | None, url: str = "") -> str:
    """Map a capture to its platform tag. source_type is authoritative
    (it's set per route); the URL host is the fallback for rows that have no
    source_type. A legacy row with neither is treated as a YouTube video,
    which is what every pre-v3.2 row is."""
    st = (source_type or "").strip().lower()
    if st in _SOURCE_TYPE_PLATFORM:
        return _SOURCE_TYPE_PLATFORM[st]
    host = ""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if host in _YOUTUBE_HOSTS:
        return PLATFORM_YOUTUBE
    if host in _X_HOSTS:
        return PLATFORM_X
    if host in _REDDIT_HOSTS:
        return PLATFORM_REDDIT
    if host in _TIKTOK_HOSTS:
        return PLATFORM_TIKTOK
    if host in _INSTAGRAM_HOSTS:
        return PLATFORM_INSTAGRAM
    if not st and not host:
        return PLATFORM_YOUTUBE
    return PLATFORM_WEB


def author_for(source_type: str | None, metadata: dict | None,
               url: str = "") -> str | None:
    """Derive the real "who" from a capture's extractor metadata.

    - X (post/article): "Name (@handle)", or "@handle", or the name alone.
    - Reddit: "r/<subreddit>" (the community is the durable "who"; the OP
      username is often deleted).
    - web page: the site host (best signal a generic page has).

    Returns None when nothing usable is present, so the caller can fall back
    to the hostname."""
    md = metadata or {}
    platform = platform_for(source_type, url)
    if platform in (PLATFORM_YOUTUBE, PLATFORM_PODCAST, PLATFORM_TIKTOK,
                    PLATFORM_INSTAGRAM):
        # The caller already has the real "who" (the channel / uploader /
        # creator, from the extractor metadata); the host would be the wrong
        # answer here. The video/short pipeline falls back to sidecar.channel,
        # which it fills from yt-dlp's uploader/channel/creator.
        return None
    if platform == PLATFORM_NOTE:
        # A note's author is the user, supplied by notes.persist_note ("You" by
        # default). Return whatever the sidecar carried; never the host.
        return (md.get("author") or "").strip() or None
    if platform == PLATFORM_IMAGE:
        # An image's author is whoever images.persist_image recorded: the source
        # author when it was saved from a page/tweet, else "You". Return the
        # sidecar value; never the host.
        return (md.get("author") or "").strip() or None
    if platform == PLATFORM_X:
        name = (md.get("author_name") or md.get("author") or "").strip()
        handle = (md.get("author_handle") or "").strip().lstrip("@")
        if name and handle:
            return f"{name} (@{handle})"
        if handle:
            return f"@{handle}"
        if name:
            return name
        return None
    if platform == PLATFORM_REDDIT:
        sub = (md.get("subreddit") or "").strip()
        if sub:
            return f"r/{sub}"
        author = (md.get("author") or "").strip()
        if author and author not in ("[unknown]", "[deleted]", ""):
            return f"u/{author}"
        return None
    # Article metadata is a better attribution than the site's hostname.
    if isinstance(md.get("author"), str) and md["author"].strip():
        return md["author"].strip()
    host = ""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    return host or None


_SLUG_STRIP_RE = re.compile(r"[^a-z0-9]+")


def _slugify(value: str, *, max_len: int = 40) -> str:
    """Lowercase, ASCII-ish, hyphen-joined slug for a readable folder name.
    Empty / all-punctuation input returns ''."""
    text = _SLUG_STRIP_RE.sub("-", str(value or "").lower()).strip("-")
    return text[:max_len].strip("-")


def readable_slug(source_type: str | None, metadata: dict | None,
                  url: str, digest: str) -> str:
    """A human-legible folder slug for a non-YouTube capture, mirroring the
    on-disk legibility YouTube captures already have. Deterministic from the
    handle/subreddit/host + a short stable hash, so re-capturing the same URL
    lands in the same folder. e.g. 'boardyai-805baf72', 'r-python-1a2b3c4d'."""
    md = metadata or {}
    short = (digest or "")[:8] or "00000000"
    platform = platform_for(source_type, url)
    base = ""
    if platform == PLATFORM_X:
        base = _slugify(md.get("author_handle") or md.get("author_name") or "x")
    elif platform == PLATFORM_REDDIT:
        sub = _slugify(md.get("subreddit") or "")
        base = f"r-{sub}" if sub else "reddit"
    else:
        host = ""
        try:
            host = (urlparse(url).hostname or "").lower()
        except Exception:
            host = ""
        if host.startswith("www."):
            host = host[4:]
        base = _slugify(host) or "page"
    return f"{base}-{short}" if base else short

# yt-dlp + extension already enforce safety on those URLs; for universal
# site we add our own scheme + hostname gate so attacker-shaped inputs
# can't reach urlopen.
_GENERIC_HOST_RE = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,253}[A-Za-z0-9])?$")
_USER_AGENT = ("Uoink/3.2 (Universal Site uoinking; "
                "+https://uoink.video) Mozilla/5.0")
_PAGE_FETCH_TIMEOUT_SEC = 15.0
_PAGE_MAX_BYTES = 8 * 1024 * 1024  # 8 MB hard cap on body read

# Limit follow_links_depth -- the prompt allows it but a depth-2 crawl
# on a high-degree site fans out fast. We cap at 1 to keep the surface
# bounded.
_MAX_FOLLOW_LINKS_DEPTH = 1


# Hosts that serve a "JavaScript is not available" login/nojs wall to a
# plain (non-browser) fetch. Reading real content on these needs a
# logged-in browser, so a stdlib/static fetch gets the wall, not the page.
_X_WALL_HOSTS = {
    "x.com", "www.x.com", "mobile.x.com",
    "twitter.com", "www.twitter.com", "mobile.twitter.com",
}
_X_WALL_SIGNAL = "javascript is not available"


def _is_x_login_wall(url: str, result: dict) -> bool:
    """True when `result` is X's login/nojs wall page rather than real
    content. Guards against saving that wall as a junk uoink (title=None,
    body = 'enable JavaScript...'). Keyed on host + the wall's headline so a
    genuine article that happens to mention JavaScript isn't caught."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    if host not in _X_WALL_HOSTS:
        return False
    md = (result.get("markdown") or "").lower()
    title = (result.get("title") or "").strip()
    # The wall has no real <title> and leads with the headline.
    return _X_WALL_SIGNAL in md and not title


def _now_iso() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


# ---- URL validation ----------------------------------------------------
def normalize_page_url(raw: str) -> str | None:
    """Conservative URL validator + canonicalizer. Returns the canonical
    https://host[:port]/path?query form, or None if the input is bad.

    Rejects javascript: data: file: ftp: vbscript: mailto: blob: per
    same posture as v3.1 universal extractor. Embedded credentials and
    bracketed IPv6 are rejected. This shape-only validator permits IPv4
    literals; both extraction engines reject them at URL admission."""
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw:
        return None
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
    if not _GENERIC_HOST_RE.match(host):
        return None
    try:
        port = u.port
    except ValueError:
        return None
    netloc = host.lower()
    if port is not None:
        netloc = f"{netloc}:{port}"
    query = f"?{u.query}" if u.query else ""
    return f"{u.scheme}://{netloc}{u.path}{query}"


# ---- allowlist ---------------------------------------------------------
# Common multi-label registries and shared hosting suffixes. The helper
# ships without a public suffix database and must work offline.
_PUBLIC_SUFFIXES = frozenset("""
    ac.uk co.uk gov.uk ltd.uk me.uk net.uk nhs.uk org.uk plc.uk sch.uk
    asn.au com.au edu.au gov.au id.au net.au org.au
    ac.nz co.nz govt.nz net.nz org.nz school.nz
    ac.jp co.jp go.jp ne.jp or.jp ac.kr co.kr ne.kr or.kr
    ac.in co.in edu.in firm.in gen.in gov.in ind.in net.in org.in
    com.ar com.br com.cn com.co com.hk com.mx com.my com.ph com.pk com.pl
    com.sg com.tr com.tw com.ua com.vn co.id co.il co.th co.za org.za
    net.br org.br gov.br edu.cn gov.cn net.cn org.cn
    appspot.com azurewebsites.net blogspot.com cloudfront.net firebaseapp.com
    github.io gitlab.io herokuapp.com netlify.app onrender.com pages.dev
    vercel.app web.app wordpress.com workers.dev
""".split())
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _site_pattern_host(pattern: str) -> str:
    """Return the allowed domain of a normalized rule, or an empty string."""
    host = pattern.removeprefix("*.")
    if (len(pattern) > 253 or "." not in host or host in _PUBLIC_SUFFIXES
            or not all(_HOST_LABEL.fullmatch(label) for label in host.split("."))):
        return ""
    return host


def normalize_site_pattern(value: str) -> str:
    pattern = value.strip().lower() if isinstance(value, str) else ""
    if not _site_pattern_host(pattern):
        raise ValueError("Enter a site such as example.com or *.docs.example.com.")
    return pattern


def page_consent_required(pattern: str) -> dict:
    return {"ok": False, "code": "consent_required",
            "error": (f"Allow {pattern} in the Uoink dashboard under Settings > Capture > "
                      "Sites Uoink works on, then retry the capture.")}


def list_allowed(idx, *, active_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM allowed_sites"
    if active_only:
        sql += " WHERE active = 1"
    sql += " ORDER BY added_at ASC"
    sites = []
    with idx._lock:
        rows = idx._conn.execute(sql).fetchall()
    for record in rows:
        row = dict(record)
        if row["active"] and not _site_pattern_host(row["url_pattern"].lower()):
            # Keep legacy rules visible for removal without granting access.
            row["active"] = 0
        if row["active"] or not active_only:
            sites.append(row)
    return sites


def add_allowed(idx, url_pattern: str) -> dict:
    """Insert (idempotent on UNIQUE url_pattern). Returns the row."""
    pattern = normalize_site_pattern(url_pattern)
    with idx.write_transaction() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO allowed_sites "
            "(url_pattern, added_at) VALUES (?, ?)",
            (pattern, _now_iso()))
        if cur.rowcount == 0:
            row = conn.execute(
                "SELECT * FROM allowed_sites WHERE url_pattern=?",
                (pattern,)).fetchone()
            return dict(row) if row else {}
        allowed_id = cur.lastrowid or 0
    return _get_allowed(idx, allowed_id) or {}


def remove_allowed(idx, url_pattern: str) -> bool:
    pattern = (url_pattern or "").strip().lower()
    if not pattern:
        return False
    with idx.write_transaction() as conn:
        cur = conn.execute(
            "DELETE FROM allowed_sites WHERE url_pattern=?", (pattern,))
        return cur.rowcount > 0


def _get_allowed(idx, allowed_id: int) -> dict | None:
    with idx._lock:
        row = idx._conn.execute(
            "SELECT * FROM allowed_sites WHERE id=?",
            (allowed_id,)).fetchone()
    return dict(row) if row else None


def _host_matches(host: str, pattern: str) -> bool:
    """True iff host matches pattern. Both are lowercase. Pattern may
    have a leading wildcard ('*.docs.example.com'). Plain pattern
    matches exact host AND any subdomain of pattern (so 'example.com'
    matches 'www.example.com')."""
    host = (host or "").lower()
    suffix = _site_pattern_host((pattern or "").lower())
    return bool(suffix) and (host == suffix or host.endswith("." + suffix))


def host_is_allowed(idx, url: str) -> bool:
    """True iff the URL's host matches any active allowlist entry."""
    canonical = normalize_page_url(url)
    if not canonical:
        return False
    parsed = urlparse(canonical)
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    with idx._lock:
        rules = idx._conn.execute(
            "SELECT url_pattern FROM allowed_sites WHERE active = 1").fetchall()
    return any(_host_matches(host, rule["url_pattern"]) for rule in rules)


# ---- page site rules (3.20) ---------------------------------------------
SITES_PUBLIC = "public"
SITES_LISTED = "listed"
AGENT_PUBLIC = "public"
AGENT_LISTED = "listed"
# The pre-release spelling of AGENT_PUBLIC. Accepted when read from a saved
# settings file, never written and never accepted by POST /settings.
AGENT_SAME = "same"
# Defaults, one place each so the owner can change them later. Pages a person
# saves from the dashboard or the extension may come from any public site;
# agents keep to the list until the user turns them on.
PAGE_CAPTURE_SITES_DEFAULT = SITES_PUBLIC
AGENT_PAGE_CAPTURE_DEFAULT = AGENT_LISTED
ACTOR_USER = "user"
ACTOR_AGENT = "agent"
BLOCKED_SITES_MAX = 500
_DEFAULT_PORTS = {"http": 80, "https": 443}
# Names that only exist inside a home or office network. _check_host_name
# already refuses localhost, .local, .internal, .home.arpa and one-label names.
_HOME_NETWORK_SUFFIXES = (".lan", ".home", ".corp", ".intranet", ".localdomain", ".private")
_CANNOT_OPEN_REDIRECT = "This page redirects to an address Uoink cannot open."
_AGENT_SWITCH = ("Agents save pages only from sites on your list. To let agents save any public page, "
                 "set agent_page_capture to \"public\" in Uoink's settings.")

# Total limits. Each covers every hop, the connection, the headers and the
# body; a timer shuts the connection down when the time is up.
_PAGE_TOTAL_SEC = 45
_IMAGE_TOTAL_SEC = 20
# Page fetches agents may run at once; the next one is told to retry.
_AGENT_PAGE_FETCHES_MAX = 4
_AGENT_PAGE_FETCHES = threading.BoundedSemaphore(_AGENT_PAGE_FETCHES_MAX)

# Retry an unavailable interface inventory after a short pause.
_LOCAL_UNKNOWN_RETRY_SEC = 5.0
_LOCAL_PROBE_TIMEOUT_SEC = 2.0

# Set by server.py at import to a reader of the stored settings file. It
# raises when that file exists but cannot be read as a JSON object. Unset (a
# bare import in a test) means the documented defaults.
_settings_reader = None

# Suite capture (uoink.capture/1) keeps a capture to the list on every hop.
_MINIMUM_LISTED = contextvars.ContextVar("uoink_page_minimum_listed", default=False)


def configure_settings(reader) -> None:
    global _settings_reader
    _settings_reader = reader


@contextlib.contextmanager
def minimum_listed():
    """Inside this block every page capture and its lead image keep to the list."""
    token = _MINIMUM_LISTED.set(True)
    try:
        yield
    finally:
        _MINIMUM_LISTED.reset(token)


def minimum_listed_active() -> bool:
    return _MINIMUM_LISTED.get()


def validate_blocked_sites(value) -> list[str]:
    """A block list sent to /settings or read from settings. Raises ValueError."""
    if not isinstance(value, list):
        raise ValueError("page_blocked_sites must be a list of sites.")
    if len(value) > BLOCKED_SITES_MAX:
        raise ValueError(f"page_blocked_sites can hold at most {BLOCKED_SITES_MAX} sites.")
    out: list[str] = []
    for item in value:
        pattern = normalize_site_pattern(item)
        if pattern not in out:
            out.append(pattern)
    return out


def normalize_blocked_sites(value) -> list[str]:
    """Kept for callers that want only the rules that parse."""
    out: list[str] = []
    if isinstance(value, list):
        for item in value[:BLOCKED_SITES_MAX]:
            try:
                pattern = normalize_site_pattern(item)
            except ValueError:
                continue
            if pattern not in out:
                out.append(pattern)
    return out


def _strict_choice(raw: dict, key: str, default: str, choices: tuple, aliases=None) -> str:
    if key not in raw:
        return default
    value = raw[key]
    if not isinstance(value, str):
        raise ValueError(f"{key} is not text")
    text = value.strip().lower()
    text = (aliases or {}).get(text, text)
    if text not in choices:
        raise ValueError(f"{key} has an unknown value")
    return text


def read_page_site_settings(raw) -> dict:
    """Validate all three policy fields before admitting any outbound traffic."""
    if not isinstance(raw, dict):
        raise ValueError("settings are not an object")
    return {
        "page_capture_sites": _strict_choice(raw, "page_capture_sites", PAGE_CAPTURE_SITES_DEFAULT,
                                             (SITES_PUBLIC, SITES_LISTED)),
        "agent_page_capture": _strict_choice(raw, "agent_page_capture", AGENT_PAGE_CAPTURE_DEFAULT,
                                             (AGENT_PUBLIC, AGENT_LISTED), {AGENT_SAME: AGENT_PUBLIC}),
        "page_blocked_sites": (validate_blocked_sites(raw["page_blocked_sites"])
                               if "page_blocked_sites" in raw else []),
        "settings_unreadable": False,
    }


def _unreadable_policy_result() -> dict:
    return {"ok": False, "code": "host_not_allowed", "settings_unreadable": True,
            "error": "Uoink cannot read the saved site rules. Fix the settings file to resume page capture."}


def _closed_settings() -> dict:
    # The block list may be unreadable. Suspend all captures until it is available.
    return {"page_capture_sites": SITES_LISTED, "agent_page_capture": AGENT_LISTED,
            "page_blocked_sites": [], "settings_unreadable": True}


def normalize_page_site_settings(raw) -> dict:
    """Mark the policy unreadable if any field is invalid."""
    try:
        return read_page_site_settings(raw)
    except ValueError:
        return _closed_settings()


def read_site_settings_file(path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("settings.json is not a JSON object")
    return raw


def page_site_settings(reader=None) -> dict:
    """Read one policy snapshot, suspending capture on read or validation failure."""
    reader = reader or _settings_reader
    if reader is None:
        return normalize_page_site_settings({})
    try:
        raw = reader()
    except Exception as exc:  # noqa: BLE001 -- fail closed, never open
        log.warning("page capture paused: unreadable site settings (%s)",
                    type(exc).__name__)
        return _closed_settings()
    settings = normalize_page_site_settings(raw)
    if settings["settings_unreadable"]:
        log.warning("page capture paused: invalid site settings")
    return settings


def _url_site_host(url: str) -> str:
    """The host a rule is matched against: IDNA, lower case, no trailing dot."""
    try:
        host = urlparse(url).hostname or ""
        host = host.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        return ""
    return host.rstrip(".").lower()


def host_is_blocked(url: str, patterns) -> bool:
    host = _url_site_host(url)
    return bool(host) and any(_host_matches(host, pattern) for pattern in patterns)


def host_blocked_result(url: str) -> dict:
    host = _url_site_host(url) or "this site"
    return {"ok": False, "code": "host_blocked",
            "error": (f"'{host}' is on your blocked sites list, so Uoink did not open it. "
                      "Remove it from the list in Settings to save pages from it.")}


def port_not_allowed_result(url: str) -> dict:
    host = _url_site_host(url) or "the site"
    return {"ok": False, "code": "port_not_allowed",
            "error": ("Uoink opens pages from sites that are not on your list only on the usual "
                      f"web port (80 for http, 443 for https). Add {host} in the dashboard under "
                      "Settings, Sites Uoink works on, to save this link.")}


def busy_result(url: str) -> dict:
    return {"ok": False, "code": "busy", "url": url, "retryable": True,
            "error": (f"Uoink is already fetching {_AGENT_PAGE_FETCHES_MAX} pages for agents. "
                      "Try again in a moment.")}


def dispatch_refusal(url: str, *, reader=None, hn_item=False) -> dict | None:
    """Before a link goes to a special extractor (Hacker News): the block list
    for the link's own host and for the provider Uoink would contact."""
    settings = page_site_settings(reader)
    if settings["settings_unreadable"]:
        return _unreadable_policy_result()
    blocked = settings["page_blocked_sites"]
    if not blocked or not isinstance(url, str):
        return None
    link = normalize_page_url(url) or url.strip()
    if host_is_blocked(link, blocked):
        return host_blocked_result(link)
    import hn_extractor  # lazy: keeps this module's import graph flat
    if hn_item or hn_extractor.item_id(url):
        provider = f"https://{hn_extractor.API_HOST}/"
        if host_is_blocked(provider, blocked):
            return host_blocked_result(provider)
    return None


# ---- this computer's own addresses ---------------------------------------
_BSD_SOCKADDR = sys.platform == "darwin" or sys.platform.startswith(("freebsd", "openbsd", "netbsd"))


def _sockaddr_text(pointer, length=None):
    """The address in a C sockaddr, or None for other families."""
    import ctypes
    if not pointer:
        return None
    head = ctypes.string_at(pointer, 2)
    family = head[1] if _BSD_SOCKADDR else int.from_bytes(head, sys.byteorder)
    if family == socket.AF_INET:
        if length is not None and length < 8:
            return None
        return str(ipaddress.IPv4Address(ctypes.string_at(pointer, 8)[4:8]))
    if family == socket.AF_INET6:
        if length is not None and length < 24:
            return None
        return str(ipaddress.IPv6Address(ctypes.string_at(pointer, 24)[8:24]))
    return None


def _windows_interface_addresses() -> list[str]:
    """Every unicast address on every adapter (GetAdaptersAddresses)."""
    import ctypes

    class SocketAddress(ctypes.Structure):
        _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]

    class Unicast(ctypes.Structure):
        pass

    Unicast._fields_ = [("Length", ctypes.c_ulong), ("Flags", ctypes.c_ulong),
                        ("Next", ctypes.POINTER(Unicast)), ("Address", SocketAddress)]

    class Adapter(ctypes.Structure):
        pass

    Adapter._fields_ = [("Length", ctypes.c_ulong), ("IfIndex", ctypes.c_ulong),
                        ("Next", ctypes.POINTER(Adapter)), ("AdapterName", ctypes.c_char_p),
                        ("FirstUnicastAddress", ctypes.POINTER(Unicast))]
    get = ctypes.windll.iphlpapi.GetAdaptersAddresses
    get.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_ulong)]
    get.restype = ctypes.c_ulong
    skip_anycast_multicast_dns = 0x2 | 0x4 | 0x8
    size = ctypes.c_ulong(32 * 1024)
    for _attempt in range(4):
        buffer = ctypes.create_string_buffer(size.value)
        status = get(0, skip_anycast_multicast_dns, None, buffer, ctypes.byref(size))
        if status == 111:  # ERROR_BUFFER_OVERFLOW: size now holds what is needed
            continue
        if status != 0:
            raise OSError(status, "GetAdaptersAddresses failed")
        break
    else:
        raise OSError("GetAdaptersAddresses kept asking for more room")
    found = []
    adapter = ctypes.cast(buffer, ctypes.POINTER(Adapter))
    while adapter:
        unicast = adapter.contents.FirstUnicastAddress
        while unicast:
            address = unicast.contents.Address
            text = _sockaddr_text(address.lpSockaddr, address.iSockaddrLength)
            if text:
                found.append(text)
            unicast = unicast.contents.Next
        adapter = adapter.contents.Next
    return found


def _posix_interface_addresses() -> list[str]:
    """Every address on every interface (getifaddrs)."""
    import ctypes
    import ctypes.util

    class IfAddrs(ctypes.Structure):
        pass

    IfAddrs._fields_ = [("ifa_next", ctypes.POINTER(IfAddrs)), ("ifa_name", ctypes.c_char_p),
                        ("ifa_flags", ctypes.c_uint), ("ifa_addr", ctypes.c_void_p),
                        ("ifa_netmask", ctypes.c_void_p)]
    libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    libc.getifaddrs.argtypes = [ctypes.POINTER(ctypes.POINTER(IfAddrs))]
    libc.getifaddrs.restype = ctypes.c_int
    libc.freeifaddrs.argtypes = [ctypes.POINTER(IfAddrs)]
    libc.freeifaddrs.restype = None
    head = ctypes.POINTER(IfAddrs)()
    if libc.getifaddrs(ctypes.byref(head)) != 0:
        raise OSError(ctypes.get_errno(), "getifaddrs failed")
    found = []
    try:
        node = head
        while node:
            text = _sockaddr_text(node.contents.ifa_addr)
            if text:
                found.append(text)
            node = node.contents.ifa_next
    finally:
        libc.freeifaddrs(head)
    return found


def _probe_local_addresses() -> list[str] | None:
    """Every unicast address reported by the operating system.
    None when the operating system's interface list cannot be read."""
    try:
        if sys.platform == "win32":
            found = _windows_interface_addresses()
        else:
            found = _posix_interface_addresses()
    except Exception as exc:  # noqa: BLE001
        log.warning("interface addresses unreadable (%s)", type(exc).__name__)
        return None
    if not found:
        return None
    return found


_local_address_probe = _probe_local_addresses
# Cache only failed reads briefly. A successful snapshot can be stale after a network change.
_LOCAL_PROBE_SLOT = threading.BoundedSemaphore(1)
_local_cache = [float("-inf"), None]


class _InterfaceDeadline(TimeoutError):
    """The page's remaining time ran out while waiting for the interface list."""


def _local_network_addresses(deadline=None):
    """Read every interface for this hop. Cache a failed probe for five seconds."""
    now = time.monotonic()
    if now < _local_cache[0]:
        return None
    # A timed wait can expire just before the clock reaches the deadline.
    # Remember which limit set the wait so a page timeout never gets cached
    # as a failed interface read for subsequent captures.
    remaining = source_subscriptions._remaining(deadline) if deadline is not None else float("inf")
    page_limited = remaining <= _LOCAL_PROBE_TIMEOUT_SEC
    budget = min(_LOCAL_PROBE_TIMEOUT_SEC, remaining)
    if not _LOCAL_PROBE_SLOT.acquire(timeout=budget):
        if page_limited:
            raise _InterfaceDeadline
        return None
    result = []

    def probe():
        try:
            texts = _local_address_probe()
            if texts:
                result.append(frozenset(ipaddress.ip_address(str(value).split("%", 1)[0]) for value in texts))
        except Exception:
            pass
        finally:
            _LOCAL_PROBE_SLOT.release()

    thread = threading.Thread(target=probe, name="uoink-local-addresses", daemon=True)
    try:
        thread.start()
    except RuntimeError:
        _LOCAL_PROBE_SLOT.release()
        return None
    thread.join(max(0, now + budget - time.monotonic()))
    if page_limited and thread.is_alive():
        raise _InterfaceDeadline
    if deadline is not None:
        source_subscriptions._remaining(deadline)
    found = result[0] if result else None
    _local_cache[:] = [float("-inf") if found else now + _LOCAL_UNKNOWN_RETRY_SEC, found]
    return found


def _on_local_network(address: str, local) -> bool:
    """Equal to one of this computer's addresses, or inside the /64 of one of
    its global IPv6 addresses (devices on the same home network)."""
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return True  # not an address at all: refuse
    candidates = [ip]
    if ip.version == 6:
        # An IPv6 answer can carry an IPv4 destination (mapped, 6to4, NAT64).
        candidates += [v4 for v4 in (ip.ipv4_mapped, ip.sixtofour) if v4 is not None]
        if ip in source_subscriptions._NAT64_WELL_KNOWN:
            candidates.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    for own in local:
        for candidate in candidates:
            if own.version != candidate.version:
                continue
            if candidate == own:
                return True
            if (candidate.version == 6 and own.is_global
                    and candidate in ipaddress.ip_network(f"{own}/64", strict=False)):
                return True
    return False


# ---- same site ------------------------------------------------------------
class PageSitePolicy:
    """Which page addresses a capture may open.

    A listed site, or a page the caller explicitly granted (the dashboard's
    Writing Studio anchor, enforce_allowlist=False), keeps its pre-3.20
    rules. A site admitted only because public pages are open also needs the
    usual web port, a name that is not a home-network name, and addresses
    outside this computer's own network. The block list applies to the page,
    every redirect hop and the lead image."""

    def __init__(self, idx, *, mode: str, blocked=(), granted_by_caller: bool = False, listed=None,
                 agent_restricted: bool = False, unreadable: bool = False):
        self.unreadable = unreadable
        self.deadline = _page_deadline(_PAGE_TOTAL_SEC)
        self.idx = idx
        self.mode = mode
        self.blocked = tuple(blocked)
        self.granted_by_caller = granted_by_caller
        self.agent_restricted = agent_restricted
        self._listed = listed

    def listed(self, url: str) -> bool:
        check = self._listed or host_is_allowed
        try:
            return bool(check(self.idx, url))
        except Exception:  # noqa: BLE001 -- no readable list means not listed
            return False

    def granted(self, url: str) -> bool:
        return self.granted_by_caller or self.listed(url)

    def is_blocked(self, url: str) -> bool:
        return host_is_blocked(url, self.blocked)

    @property
    def redirect_allowed(self):
        """Listed mode's redirect rule, unchanged from before 3.20."""
        if self.mode == SITES_PUBLIC:
            return None
        return self.listed

    @property
    def address_check(self):
        """Installed on every hop only where open-site rules can apply."""
        if self.mode != SITES_PUBLIC:
            return None
        return self.check_addresses

    def check_with_deadline(self, deadline):
        return partial(self.check_addresses, deadline=deadline)

    def not_listed_result(self, url: str) -> dict:
        result = host_not_allowed_result(url)
        if self.agent_restricted:
            result["error"] = f"{result['error']} {_AGENT_SWITCH}"
        return result

    def admit(self, url: str) -> dict | None:
        """The page itself. Returns a refusal, or None. No DNS lookup."""
        if self.unreadable:
            return _unreadable_policy_result()
        if self.is_blocked(url):
            return host_blocked_result(url)
        if self.granted(url):
            return None
        if self.mode != SITES_PUBLIC:
            return self.not_listed_result(url)
        return self._open_site_refusal(url)

    def admit_resource(self, url: str, page_url: str = "") -> dict | None:
        """A page's lead image. Needs no list entry while public pages are open.
        When the capture keeps to the list, the image must be on the page's
        own site or a listed site."""
        if self.unreadable:
            return _unreadable_policy_result()
        if self.is_blocked(url):
            return host_blocked_result(url)
        if self.granted(url):
            return None
        if self.mode != SITES_PUBLIC:
            page_host = _url_site_host(page_url)
            if not page_host or not _same_thumbnail_site(page_host, url):
                return self.not_listed_result(url)
            return self._open_site_refusal(url)
        # The fetch itself refuses IP literals and localhost names on every hop.
        return self._open_site_refusal(url, name_checks=False)

    def _open_site_refusal(self, url: str, *, name_checks: bool = True) -> dict | None:
        try:
            parsed = urlparse(url)
            port = parsed.port
        except ValueError:
            return {"ok": False, "code": "invalid_url", "error": "url must be http(s) with a valid hostname"}
        if parsed.scheme not in _DEFAULT_PORTS:
            return {"ok": False, "code": "invalid_url", "error": "url must be http(s) with a valid hostname"}
        if name_checks:
            # Literal addresses and localhost names, refused before any DNS lookup.
            try:
                source_subscriptions._check_host_name(parsed.hostname or "")
            except source_subscriptions.ServiceError as exc:
                return {"ok": False, "code": exc.code, "error": f"Uoink cannot open this address. {exc}."}
        host = _url_site_host(url)
        if not host or host.endswith(_HOME_NETWORK_SUFFIXES):
            return {"ok": False, "code": "unsupported_source",
                    "error": "Uoink cannot open this address. Internal network names are refused."}
        if port is not None and port != _DEFAULT_PORTS[parsed.scheme]:
            return port_not_allowed_result(url)
        return None

    def check_redirect(self, target: str) -> None:
        """A page redirect hop, before the target is looked up. Raises."""
        if self.is_blocked(target):
            raise source_subscriptions.ServiceError("host_blocked", host_blocked_result(target)["error"])
        if self.mode != SITES_PUBLIC:
            return  # listed redirects require a list entry
        self._check_open_hop(target)

    def check_resource_redirect(self, target: str, page_url: str = "") -> None:
        """A lead-image redirect hop, before the target is looked up. Raises."""
        if self.is_blocked(target):
            raise source_subscriptions.ServiceError("host_blocked", host_blocked_result(target)["error"])
        canonical = normalize_page_url(target)
        if not canonical:
            raise source_subscriptions.ServiceError("page_redirect", _CANNOT_OPEN_REDIRECT)
        if self.admit_resource(canonical, page_url) is not None:
            raise source_subscriptions.ServiceError("page_redirect", _CANNOT_OPEN_REDIRECT)

    def _check_open_hop(self, target: str) -> None:
        canonical = normalize_page_url(target)
        if not canonical:
            # A trailing-dot or non-ASCII host: no rule can name it.
            raise source_subscriptions.ServiceError("page_redirect", _CANNOT_OPEN_REDIRECT)
        if self.listed(canonical):
            return
        if self._open_site_refusal(canonical):
            raise source_subscriptions.ServiceError("page_redirect", _CANNOT_OPEN_REDIRECT)

    def check_addresses(self, host: str, addresses, *, deadline=None) -> None:
        """Every hop, after the public-address checks, on the exact addresses
        the connection will be pinned to. Raises."""
        listed = None

        def host_listed():
            nonlocal listed
            if listed is None:
                listed = self.listed(f"https://{str(host).rstrip('.')}/")
            return listed

        local = _local_network_addresses(deadline)
        if local is None:
            if host_listed():
                return
            raise source_subscriptions.ServiceError(
                "unsupported_source",
                "Uoink could not read this computer's network addresses, so right now it opens only "
                "sites on your list")
        if not any(_on_local_network(address, local) for address in addresses):
            return
        if host_listed():
            return
        raise source_subscriptions.ServiceError(
            "unsupported_source",
            "This site's address is on your own network, and Uoink does not open those for sites "
            "that are not on your list")


def page_site_policy(idx, *, actor: str = ACTOR_AGENT, enforce_allowlist: bool = True,
                     listed=None) -> PageSitePolicy:
    """The rules for one capture. Anything but the user's own dashboard paste
    or extension click counts as an agent. Suite capture keeps to the list."""
    settings = page_site_settings()
    mode = settings["page_capture_sites"]
    agent_restricted = False
    if actor != ACTOR_USER and settings["agent_page_capture"] == AGENT_LISTED and mode == SITES_PUBLIC:
        mode, agent_restricted = SITES_LISTED, True
    if _MINIMUM_LISTED.get():
        mode = SITES_LISTED
    return PageSitePolicy(idx, mode=mode, blocked=settings["page_blocked_sites"],
                          granted_by_caller=not enforce_allowlist, listed=listed,
                          agent_restricted=agent_restricted, unreadable=settings["settings_unreadable"])


# ---- links that go to yt-dlp or a feed reader -----------------------------
# An agent may be following text someone planted in a saved item, and an
# address can carry library text out. These sites run their own servers, so
# whoever planted a link cannot read what was requested there. Any other site
# needs a list entry, as in page capture.
VIDEO_SITES = ("youtube.com", "youtu.be", "x.com", "twitter.com", "tiktok.com", "instagram.com",
               "facebook.com", "reddit.com", "vimeo.com", "twitch.tv", "dailymotion.com", "soundcloud.com")
PODCAST_SITES = ("podcasts.apple.com", "anchor.fm", "podcasters.spotify.com", "acast.com", "art19.com",
                 "buzzsprout.com", "captivate.fm", "feeds.feedburner.com", "libsyn.com", "megaphone.fm",
                 "npr.org", "omnycontent.com", "podbean.com", "redcircle.com", "simplecast.com",
                 "soundcloud.com", "spreaker.com", "transistor.fm")
SITE_RULE_CODES = ("host_blocked", "host_not_allowed", "port_not_allowed")
_LINK_RULES = contextvars.ContextVar("uoink_link_rules", default=None)


class LinkRefused(ValueError, source_subscriptions.ServiceError):
    """The site rules refuse a link or its redirect. result is the reply to send."""

    def __init__(self, result: dict):
        source_subscriptions.ServiceError.__init__(self, result["code"], result["error"])
        self.result = result
        self.by_site_rule = result["code"] in SITE_RULE_CODES  # otherwise the address itself is unusable


class LinkRules:
    """The page site rules for one link that is not fetched as a page.

    The user's own dashboard and extension saves are held only to the block
    list. An agent also needs a known site, a listed site, or
    agent_page_capture set to public. Redirects follow the same rules."""

    def __init__(self, idx, *, actor: str = ACTOR_AGENT, known=()):
        known = () if minimum_listed_active() else known
        self.policy = page_site_policy(
            idx, actor=actor, enforce_allowlist=actor != ACTOR_USER,
            listed=lambda idx, url: host_is_blocked(url, known) or host_is_allowed(idx, url))

    def check(self, url: str) -> None:
        try:  # listing a site cannot make localhost or an IP address usable, so say that first
            source_subscriptions._checked_http_target(url.partition("#")[0])
        except source_subscriptions.ServiceError as exc:
            raise LinkRefused({"ok": False, "code": exc.code, "error": str(exc)}) from exc
        refusal = self.policy.admit(url)
        if refusal:
            raise LinkRefused(refusal)

    @property
    def fetch_options(self) -> dict:
        """Keyword arguments for source_subscriptions.public_http_open."""
        return {"check_public_redirect": self.check,
                "check_addresses": None if self.policy.granted_by_caller else self.policy.address_check}

    @contextlib.contextmanager
    def active(self):
        """Metadata reads inside this block apply the rules to redirects."""
        token = _LINK_RULES.set(self)
        try:
            yield self
        finally:
            _LINK_RULES.reset(token)


def active_link_options() -> dict:
    rules = _LINK_RULES.get()
    return rules.fetch_options if rules else {}


@contextlib.contextmanager
def _agent_fetch_slot(actor: str):
    """Yields False when agents already have the most page fetches running."""
    if actor == ACTOR_USER:
        yield True
        return
    gate = _AGENT_PAGE_FETCHES
    if not gate.acquire(blocking=False):
        yield False
        return
    try:
        yield True
    finally:
        gate.release()


def _page_deadline(seconds: float) -> float:
    return source_subscriptions._monotonic() + seconds


def _deadline_passed(deadline) -> bool:
    return deadline is not None and source_subscriptions._monotonic() >= deadline


def _read_limited(resp, max_bytes: int, deadline=None) -> bytes:
    """Up to max_bytes + 1 bytes, one socket read at a time, stopping at the
    deadline. A body a deadline timer cut short raises TimeoutError."""
    import http.client
    import io
    read = (resp.read1 if isinstance(resp, (http.client.HTTPResponse, io.BufferedIOBase))
            else resp.read)
    chunks = bytearray()
    while len(chunks) <= max_bytes:
        if _deadline_passed(deadline):
            raise TimeoutError("The download ran past its time limit.")
        chunk = read(min(64 * 1024, max_bytes + 1 - len(chunks)))
        if not chunk:
            break
        chunks.extend(chunk)
    if _deadline_passed(deadline):
        raise TimeoutError("The download ran past its time limit.")
    return bytes(chunks)


def _timeout_result(seconds: int, what: str = "page") -> dict:
    return {"code": "network", "network_error": "TimeoutError",
            "error": f"The {what} took longer than {seconds} seconds to download, so Uoink stopped."}


# ---- extraction --------------------------------------------------------
def host_not_allowed_result(canonical: str) -> dict:
    """The allowlist refusal shared by /extract/page and /extract/page/dom."""
    host = urlparse(canonical).hostname
    return {"ok": False, "code": "host_not_allowed",
            "error": (f"Uoink only captures pages from sites you have allowed, and "
                      f"'{host}' is not on that list. Add it in the dashboard under "
                      f"Settings, Sites Uoink works on, then try again.")}


def persist_failed_result(canonical: str) -> dict:
    """The page was read but could not be written to the Library."""
    return {"ok": False, "code": "persist_failed", "url": canonical,
            "error": ("Uoink read this page but could not save it to your Library, so nothing was saved. "
                      "Try again in a moment.")}


def extract_page(idx, url: str, *,
                  render_mode: str = RENDER_MODE_JS,
                  include_screenshot: bool = True,
                  follow_links_depth: int = 0,
                  enforce_allowlist: bool = True,
                  check_url=None, http_open=None, actor: str = "agent", policy=None) -> dict:
    """Extract a single page. Returns the structured response shape per
    PROMPT-V3.2-CC-BACKEND.md Deliverable 2.

    Extract the article and then try the legacy parser on the same checked bytes.

    The page site rules run by default (PageSitePolicy: the block list, then
    the list or open public pages per settings; actor 'user' is the
    dashboard paste box and the extension, anything else is an agent).
    Callers that need to bypass the list (e.g., the Writing Studio URL anchor
    ingestion that wraps this function) pass enforce_allowlist=False; the
    block list still applies. Every path still requires a public network
    target. http_open injects an offline response for tests; production
    checks every static request and redirect. check_url remains accepted for
    callers that previously supplied an optional browser admission check."""
    canonical = normalize_page_url(url)
    if not canonical:
        return {"ok": False, "code": "invalid_url",
                "error": ("url must be http(s) with a valid hostname")}
    if render_mode not in _RENDER_MODES:
        return {"ok": False,
                "error": f"render_mode must be one of {list(_RENDER_MODES)}"}
    if policy is None:
        policy = page_site_policy(idx, actor=actor, enforce_allowlist=enforce_allowlist, listed=host_is_allowed)
    refusal = policy.admit(canonical)
    if refusal:
        return refusal
    depth = max(0, min(int(follow_links_depth or 0),
                          _MAX_FOLLOW_LINKS_DEPTH))

    with _agent_fetch_slot(actor) as slot:
        if not slot:
            return busy_result(canonical)
        result = _extract_article_page(
            canonical, render_mode=render_mode, include_screenshot=include_screenshot,
            follow_links_depth=depth, check_url=check_url, http_open=http_open,
            redirect_allowed=policy.redirect_allowed, policy=policy,
            # The optional browser opens its own sockets, outside DNS pinning
            # and the capture deadline. Keep network capture on the static path.
            allow_renderer=False,
            deadline=policy.deadline)
    source_url = result.get("fetched_url") or canonical
    if source_url != canonical:
        result["final_url"] = source_url
    # Honest handling of X's login/nojs wall: a plain fetch of an x.com
    # Article or page comes back as "JavaScript is not available", not the
    # content. Fail cleanly with actionable copy instead of persisting the
    # wall as a junk uoink (the v3.3.2 behaviour Ryan hit).
    if ((result.get("ok") and _is_x_login_wall(source_url, result)) or
            (urlparse(source_url).hostname in _X_HOSTS and
             "JavaScript page" in result.get("diagnostic", ""))):
        import x_article_extractor  # lazy: keeps this module's import graph flat
        article = x_article_extractor.canonical_article_url(source_url)
        wall = {
            **result,
            "ok": False,
            "code": "x_login_wall",
            "url": canonical,
            "extraction_engine": result.get("extraction_engine"),
            "error": ("X needs a logged-in browser to show this, so Uoink "
                      "can't get past X's login wall from a pasted link. For "
                      "a long-form X Article, open it and use the extension's "
                      "Uoink this article button, which reads it from your "
                      "logged-in page. X posts and threads capture fully from "
                      "a /status/ link."),
        }
        if article:
            # 3.18.0: an Article link gets its own copy and a link to open,
            # so the dashboard can put the Article one click away.
            wall.update(error=x_article_extractor.OPEN_IN_BROWSER, open_url=article)
        return wall
    if result.get("code") == "article_body_not_found":
        # 3.18: say what the fetch got, and offer the page the way the user's
        # browser shows it (the extension's Uoink this page reads that tab).
        state = page_state(result.get("diagnostic") or "")
        result.update(page_state=state, open_url=source_url, error=PAGE_STATE_COPY[state])
    return result


PAGE_STATE_COPY = {
    "wall": ("This page showed Uoink a sign-in, paywall or robot check instead of the article, so "
             "nothing was saved. Open it in your browser and click Uoink this page in the extension "
             "to save what you can see."),
    "shell": ("This page builds its text in the browser, so Uoink's fetch got an empty page and "
              "nothing was saved. Open it in your browser and click Uoink this page in the extension "
              "to save what you can see."),
    "thin": ("Uoink found too little text on this page, so nothing was saved. If it shows more in "
             "your browser, open it there and click Uoink this page in the extension."),
}


def page_state(diagnostic: str) -> str:
    """wall | shell | thin, from an article_body_not_found diagnostic."""
    if "login or paywall" in diagnostic or "robot check" in diagnostic:
        return "wall"
    if "JavaScript" in diagnostic:
        return "shell"
    return "thin"


def _fetch_page_html(url: str, http_open=None, redirect_allowed=None, policy=None, deadline=None):
    """The sole static fetch boundary; admission and redirects stay in policy.
    policy (a PageSitePolicy) adds the block list and the open-site rules to
    every redirect hop, and checks every hop's DNS answers before dialing.
    deadline (source_subscriptions._monotonic time) bounds the whole fetch."""
    chain = [url]

    def admit_redirect(target):
        # Runs after the address checks that need no DNS lookup and before the
        # target is resolved: nothing refused here is ever looked up.
        parsed = urlparse(target)
        if urlparse(chain[-1]).scheme == "https" and parsed.scheme == "http":
            raise source_subscriptions.ServiceError("page_redirect", "This page redirects from HTTPS to HTTP.")
        if target in chain:
            raise source_subscriptions.ServiceError("page_redirect", "This page has a redirect loop.")
        if len(chain) > 5:
            raise source_subscriptions.ServiceError("page_redirect", "This page has more than 5 redirects.")
        if policy is not None:
            policy.check_redirect(target)
        if redirect_allowed is not None and not redirect_allowed(target):
            if not normalize_page_url(target):
                # A trailing-dot or non-ASCII host: the allowlist cannot name it,
                # so "save it" or "allow it" advice could never work.
                raise source_subscriptions.ServiceError(
                    "page_redirect", "This page redirects to an address Uoink cannot open.")
            address = parsed._replace(params="", query="", fragment="").geturl()
            shown = address[:200]
            if shown == address:
                message = f"This page moved to {shown}. Save that link instead, or allow {parsed.hostname} first."
            else:
                message = f"This page moved to an address beginning with {shown}. Open the original link in your browser to copy the full address."
            raise source_subscriptions.ServiceError("page_redirect", message, redirect_url=shown)
        chain.append(target)

    options = {}
    if policy is not None and policy.address_check is not None:
        options["check_addresses"] = policy.check_with_deadline(deadline)
    if deadline is not None and http_open is None:
        options["deadline"] = deadline
    try:
        with (http_open or source_subscriptions.public_http_open)(
                url, headers={"User-Agent": _USER_AGENT},
                timeout=_PAGE_FETCH_TIMEOUT_SEC,
                check_public_redirect=admit_redirect, **options) as resp:
            if resp.status != 200:
                return None, {"fetched_at": _now_iso(), "fetched_url": url}, {"code": "upstream_http_error",
                                        "http_status": resp.status, "error": f"upstream returned HTTP {resp.status}"}
            raw = _read_limited(resp, _PAGE_MAX_BYTES, deadline)
            final_url = resp.geturl() if hasattr(resp, "geturl") else url
        if len(raw) > _PAGE_MAX_BYTES:
            return None, {"fetched_at": _now_iso(), "fetched_url": final_url}, {
                "code": "page_fetch_too_large", "error": "page exceeds the fetch byte limit"}
        return raw, {"fetched_at": _now_iso(), "fetched_url": final_url}, None
    except Exception as exc:
        if isinstance(exc, source_subscriptions.ServiceError) and exc.code in ("page_redirect", "host_blocked"):
            return None, {}, {"code": exc.code, "error": str(exc), **exc.details}
        if isinstance(exc, _InterfaceDeadline) or _deadline_passed(deadline):
            # The deadline timer shuts the socket, so the error can take many shapes.
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            return None, {}, _timeout_result(_PAGE_TOTAL_SEC)
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
            if 300 <= exc.code < 400:
                return None, {}, {"code": "page_redirect", "error": "This page redirects to an address Uoink cannot open."}
        if isinstance(exc, ValueError):
            return None, {}, {"code": "page_fetch_failed", "error": "The page returned an invalid address or response."}
        return None, {}, {
            "code": getattr(exc, "code", None) or "page_fetch_failed",
            **source_subscriptions.capture_network_facts(exc),
            "error": (f"fetch failed: {exc}")[:240] if isinstance(exc, source_subscriptions.ServiceError)
                     else "Uoink could not download this page."}


def _engine_version(engine):
    if engine == ENGINE_READABILITY:
        return article_extractor.VERSION
    if engine == ENGINE_STDLIB:
        return "1"
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("crawl4ai")
    except PackageNotFoundError:
        return "unknown"


def _extract_article_page(url, *, render_mode, include_screenshot,
                          follow_links_depth, check_url=None, http_open=None, redirect_allowed=None,
                          policy=None, allow_renderer=False, deadline=None):
    raw, fetch_info, failure = _fetch_page_html(url, http_open, redirect_allowed, policy, deadline)
    attempts = []

    def label(result, engine):
        result.update(extraction_engine=engine, extraction_version=_engine_version(engine),
                      fetched_at=result.get("fetched_at") or fetch_info["fetched_at"],
                      fetched_url=result.get("fetched_url") or fetch_info["fetched_url"],
                      url=url, extracted_at=_now_iso())
        attempts.append({"engine": engine, "version": result["extraction_version"],
                         "status": "ok" if result.get("ok") else "failed",
                         "diagnostic": (result.get("diagnostic") or result.get("error") or "")[:240]})
        result["extraction_attempts"] = list(attempts)
        return result

    if failure:
        # Admission/fetch failure is not an extraction attempt. Preserve the
        # deterministic error shape shared by the CLI, MCP and HTTP callers.
        return {"ok": False, "url": url, **failure}
    try:
        primary = article_extractor.extract(raw, fetch_info["fetched_url"])
    except Exception as exc:
        diagnostic = f"article extractor failed: {type(exc).__name__}"[:240]
        primary = {"ok": False, "url": url, "diagnostic": diagnostic,
                   "error": diagnostic, "code": "article_extractor_failed"}
        log.warning("%s", diagnostic)
    label(primary, ENGINE_READABILITY)
    if primary.get("ok"):
        return primary

    # A clear wall is terminal. A browser cannot acquire the user's sign-in.
    if "login or paywall" in primary.get("diagnostic", ""):
        return primary
    script_backed = bool(re.search(br"<script\b", raw, re.I))
    # The browser would navigate again outside the pinned redirect chain.
    # For a moved page, use the bytes already admitted for its destination.
    # The renderer resolves names itself and loads subresources unchecked, so
    # it runs only for a listed site or an explicit grant, as before 3.20.
    if _CRAWL4AI_AVAILABLE and allow_renderer and fetch_info["fetched_url"] == url:
        try:
            (check_url or source_subscriptions.check_public_http_url)(url)
        except source_subscriptions.ServiceError as exc:
            return label({"ok": False, "url": url, "code": exc.code,
                          "error": str(exc)[:240]}, ENGINE_CRAWL4AI)
        try:
            result = _extract_crawl4ai(url, render_mode=render_mode,
                                      include_screenshot=include_screenshot,
                                      follow_links_depth=follow_links_depth)
            result["metadata"] = {**primary.get("metadata", {}), **(result.get("metadata") or {})}
            result["title"] = result.get("title") or result["metadata"].get("title") or primary.get("title")
            diagnostic = article_extractor.text_diagnostic(result.get("markdown"), script_backed=script_backed,
                                                            allow_short=bool(result["title"]))
            if diagnostic:
                result.update(ok=False, code="article_body_not_found", diagnostic=diagnostic,
                              error=diagnostic, markdown="", article_status="not_found")
            result["markdown"] = (result.get("markdown") or "")[:article_extractor.MAX_MARKDOWN]
            if result.get("ok"):
                short = len(result["markdown"]) < article_extractor.MIN_TEXT
                result["article_status"] = "short_article" if short else "found"
                if short:
                    result["diagnostic"] = "short article"
            label(result, ENGINE_CRAWL4AI)
            if result.get("ok") or "login or paywall" in (diagnostic or ""):
                return result
        except Exception as exc:
            label({"ok": False, "diagnostic": f"browser extractor failed: {type(exc).__name__}"}, ENGINE_CRAWL4AI)

    result = _extract_stdlib(fetch_info["fetched_url"], include_screenshot=include_screenshot, html=raw)
    result["metadata"] = {**(result.get("metadata") or {}), **primary.get("metadata", {})}
    result["title"] = primary.get("title") or result.get("title")
    diagnostic = (primary.get("diagnostic") if primary.get("code") == "article_body_not_found"
                  else article_extractor.text_diagnostic(result.get("markdown"), script_backed=script_backed,
                                                          allow_short=bool(result["title"])))
    result["markdown"] = (result.get("markdown") or "")[:article_extractor.MAX_MARKDOWN]
    if diagnostic:
        result.update(ok=False, code="article_body_not_found", diagnostic=diagnostic[:240],
                      error=diagnostic[:240], markdown="", article_status="not_found")
    else:
        short = len(result["markdown"]) < article_extractor.MIN_TEXT
        result["article_status"] = "short_article" if short else "found"
        if short:
            result["diagnostic"] = "short article"
    return label(result, ENGINE_STDLIB)


def _extract_crawl4ai(url: str, *, render_mode: str,
                        include_screenshot: bool,
                        follow_links_depth: int) -> dict:
    """Crawl4AI path. Heavy-runtime extraction with optional screenshot
    when render_mode='js'. Bounded surface area -- if Crawl4AI's API
    changes we localise the breakage to this function."""
    # Imported lazily; _CRAWL4AI_AVAILABLE gate above means this won't
    # raise ImportError on the import line, but Crawl4AI's internals
    # might (network, playwright init).
    import asyncio
    from crawl4ai import AsyncWebCrawler  # type: ignore

    async def _run() -> dict:
        async with AsyncWebCrawler(verbose=False) as crawler:
            result = await crawler.arun(
                url=url,
                screenshot=include_screenshot and render_mode == RENDER_MODE_JS,
                bypass_cache=True,
            )
            return result
    result = asyncio.run(_run())
    md = getattr(result, "markdown", None) or getattr(result, "fit_markdown", "")
    title = getattr(result, "metadata", {}).get("title") if hasattr(
        result, "metadata") else None
    metadata = (getattr(result, "metadata", {}) or {}) if hasattr(
        result, "metadata") else {}
    links = list(getattr(result, "links", {}).get("internal", []) or []) if hasattr(
        result, "links") else []
    images = list(getattr(result, "media", {}).get("images", []) or []) if hasattr(
        result, "media") else []
    screenshot_path = None
    screenshot_b64 = getattr(result, "screenshot", None)
    if screenshot_b64:
        screenshot_path = f"<inline-base64:{len(screenshot_b64)}b>"
    return {
        "ok": bool(getattr(result, "success", True)),
        "extraction_engine": ENGINE_CRAWL4AI,
        "url": url,
        "title": title,
        "markdown": md or "",
        "screenshot_path": screenshot_path,
        "screenshot_b64": screenshot_b64,
        "metadata": metadata,
        "links": [{"href": l} if isinstance(l, str) else l for l in links[:50]],
        "images": [{"src": i} if isinstance(i, str) else i for i in images[:50]],
        "extracted_at": _now_iso(),
        "fetched_at": _now_iso(),
    }


# ---- stdlib fallback ---------------------------------------------------
# The alternatives consume disjoint runs. A missing '>' never restarts a
# scan of the remaining document at the next '<'.
_LEGACY_TOKENS = re.compile(r"[^<]+|<+[^<>]*>?")
_TAG_NAME = re.compile(r"<(/?)([a-zA-Z][\w:-]*)")
_BLOCK_MARKS = {"p": "\n\n", "li": "\n- ", "br": "\n",
                **{f"h{n}": "\n\n" + "#" * min(n, 4) + " " for n in range(1, 7)}}
_META_RE = re.compile(
    r'<meta\s+(?:name|property)\s*=\s*["\'](?P<key>[^"\']+)["\']\s+'
    r'content\s*=\s*["\'](?P<val>[^"\']*)["\']',
    re.S | re.IGNORECASE)
_LINK_RE = re.compile(
    r'<a\s+[^>]*href\s*=\s*["\'](?P<href>[^"\'#]+)["\']',
    re.S | re.IGNORECASE)
_IMG_RE = re.compile(
    r'<img\s+[^>]*src\s*=\s*["\'](?P<src>[^"\']+)["\']',
    re.S | re.IGNORECASE)

def _legacy_page(html, url):
    from html import unescape

    body, title, links, images = [], [], [], []
    metadata = {}
    hidden = ""
    in_title = False
    for token in _LEGACY_TOKENS.finditer(html):
        chunk = token.group()
        if not chunk.startswith("<"):
            if not hidden:
                body.append(chunk)
                if in_title:
                    title.append(chunk)
            continue
        tag = _TAG_NAME.match(chunk)
        if not tag or not chunk.endswith(">"):
            continue
        closing, name = tag.group(1), tag.group(2).lower()
        if hidden:
            if closing and name == hidden:
                hidden = ""
            continue
        if name in ("script", "style") and not closing:
            hidden = name
        elif name == "title":
            in_title = not closing
        elif name in _BLOCK_MARKS:
            body.append(_BLOCK_MARKS[name])
        elif not closing and len(chunk) <= 8192:
            if name == "meta" and (m := _META_RE.match(chunk)):
                metadata[m["key"].strip().lower()] = m["val"].strip()
            elif name == "a" and len(links) < 50 and (m := _LINK_RE.match(chunk)):
                if href := article_extractor.safe_link(m["href"].strip(), url):
                    links.append({"href": href})
            elif name == "img" and len(images) < 50 and (m := _IMG_RE.match(chunk)):
                images.append({"src": m["src"].strip()})
    markdown = re.sub(r"[ \t]+", " ", unescape("".join(body)).replace("\xa0", " "))
    markdown = re.sub(r"\n(?:[ \t]*\n)+", "\n\n", markdown).strip()
    return markdown, "".join(title).strip() or None, metadata, links, images


def _html_to_markdown(html: str) -> str:
    return _legacy_page(html, "")[0]


def _extract_stdlib(url: str, *, include_screenshot: bool, http_open=None, html=None) -> dict:
    """Stdlib-only fallback. urllib GET + regex-based HTML-to-markdown.
    Always returns a usable result for static pages; returns
    screenshot_path=None because we can't render. http_open is an explicit
    test injection; production checks the public network on every hop."""
    if html is None:
        html, _, failure = _fetch_page_html(url, http_open)
        if failure:
            return {"ok": False, **failure, "url": url}
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    markdown, title, metadata, links, images = _legacy_page(html, url)
    return {
        "ok": True,
        "extraction_engine": ENGINE_STDLIB,
        "url": url,
        "title": title,
        "markdown": markdown,
        "screenshot_path": None,
        "metadata": metadata,
        "links": links,
        "images": images,
        "extracted_at": _now_iso(),
    }


# ---- persist as a yoink row -------------------------------------------
def _same_thumbnail_site(page_host: str, image_url: str) -> bool:
    """Require the exact host. The short rule-validation table cannot establish site ownership."""
    image_host = (urlparse(image_url).hostname or "").rstrip(".").lower()
    page_host = (page_host or "").rstrip(".").lower()
    if not image_host or not page_host:
        return False
    return image_host == page_host


def _save_page_thumbnail(image_url: str, page_url: str, folder: Path, *,
                         root=None, same_site_only: bool = False, http_open=None,
                         policy=None) -> Path | None:
    """Best-effort Library thumbnail from the page's lead image (og:image,
    then twitter:image, then image_src) at <folder>/thumbnail.jpg, where a
    video capture keeps its own. Reuses the public-network fetch policy and
    the image capture's byte cap, magic-byte check and JPEG re-encode. Any
    failure returns None and the page saves without a preview. http_open is
    an explicit test injection. policy (a PageSitePolicy) adds the block list,
    the list when the capture keeps to it, and the open-site rules to the
    image and every redirect hop. A redirect from HTTPS to HTTP is refused, and
    the whole fetch has its own time limit."""
    import images  # lazy: images imports this module for its taxonomy tags

    url = article_extractor.safe_link((image_url or "").strip(), page_url)
    if not url:
        return None
    chain = [url]

    def admit_hop(target):
        if urlparse(chain[-1]).scheme == "https" and urlparse(target).scheme == "http":
            raise source_subscriptions.ServiceError("page_redirect", "The image redirects from HTTPS to HTTP.")
        if policy is not None:
            policy.check_resource_redirect(target, page_url)
        chain.append(target)

    options = {"check_public_redirect": admit_hop}
    deadline = _page_deadline(_IMAGE_TOTAL_SEC)
    if policy is not None:
        deadline = min(deadline, policy.deadline)
        if _deadline_passed(deadline):
            return None
        if policy.admit_resource(url, page_url) is not None:
            return None
        options["check_addresses"] = policy.check_with_deadline(deadline)
    if http_open is None:
        options["deadline"] = deadline
    if same_site_only:
        page_host = (urlparse(page_url).hostname or "").rstrip(".")
        allowed = partial(_same_thumbnail_site, page_host)
        if not allowed(url):
            return None
        options["redirect_allowed"] = allowed
    thumb_path = folder / "thumbnail.jpg"
    try:
        with (http_open or source_subscriptions.public_http_open)(
                url, headers={"User-Agent": _USER_AGENT},
                timeout=_PAGE_FETCH_TIMEOUT_SEC, **options) as resp:
            if resp.status != 200:
                return None
            data = _read_limited(resp, images.MAX_IMAGE_BYTES, deadline)
        if len(data) > images.MAX_IMAGE_BYTES or images.sniff_mime(data) is None:
            return None
        width, _ = images._write_thumbnail(data, thumb_path, root=root)
    except Exception as e:  # never fail a page save over its preview
        log.warning("page thumbnail failed: %s", e)
        return None
    return thumb_path if width else None


def _serialize_page_write(save):
    @wraps(save)
    def write(idx, extract_result, **kwargs):
        path = getattr(idx, "_path", None)
        if not isinstance(path, Path) or not isinstance(extract_result, dict) or not extract_result.get("ok"):
            return save(idx, extract_result, **kwargs)
        # Manual and queued saves publish the same filenames. Check the
        # library after the previous writer has finished both files and index.
        key = "page-publication-" + str(extract_result.get("url", ""))
        with source_subscriptions.CaptureLock.acquire(path.parent, key):
            return save(idx, extract_result, **kwargs)
    return write


@_serialize_page_write
def persist_page_yoink(idx, extract_result: dict, *,
                         topic: str | None = None,
                         data_root: Path | None = None,
                         source_type: str = SOURCE_TYPE_PAGE,
                         subfolder: str = "Pages",
                         slug_prefix: str = "page",
                         topic_classifier=None,
                         http_open=None, actor: str = "agent", policy=None) -> str | None:
    """Persist a successful extract_page-shaped result as a yoink row.
    Returns the synthetic video_id used (so caller can link to it). When the
    extract result is ok=False, returns None.

    Defaults persist a universal-site page (source_type='page', under
    <data_root>/Pages/). Other HTML->markdown sources that produce the same
    extract_result shape reuse this by overriding source_type / subfolder /
    slug_prefix -- e.g. Reddit threads pass source_type='reddit_thread',
    subfolder='Reddit', slug_prefix='reddit'. The yoink has no real video_id;
    we synthesize one from a stable hash of the canonical URL so re-capturing
    the same source upserts cleanly. A web page's lead image becomes its
    thumbnail.jpg; http_open is an explicit test injection for that fetch."""
    if not isinstance(extract_result, dict) or not extract_result.get("ok"):
        return None
    url = extract_result.get("url") or ""
    title = extract_result.get("title") or url
    md = extract_result.get("markdown") or ""
    metadata = extract_result.get("metadata") or {}
    provenance = {key: extract_result[key] for key in (
        "extraction_engine", "extraction_version", "fetched_at", "fetched_url", "final_url", "extraction_attempts",
        "article_status", "article_text_length", "output_truncated", "diagnostic", "comments_captured")
        if key in extract_result}
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
    video_id = f"{slug_prefix}_{digest[:11]}"
    begin_files = getattr(idx, "begin_capture_files", None)
    if begin_files and not begin_files(video_id):
        return video_id

    # Phase 2 taxonomy: stop hard-coding channel=hostname. Derive the real
    # platform + author from the extractor metadata, and fall back to the host
    # only when there is no better "who" (a generic web page).
    platform = platform_for(source_type, url)
    author = author_for(source_type, metadata, url) or (urlparse(url).hostname or "")
    # `channel` stays populated for every path that still reads it (search,
    # the channel picker, performance tier), but now with the real author
    # instead of "x.com" / "reddit.com".
    channel = author or (urlparse(url).hostname or "")

    # Classify a topic for non-video sources too, so X / Reddit / web stop
    # piling into Uncategorized. The caller injects the classifier (server's
    # _classify_topic) so page_extractor stays standalone. Only runs when the
    # caller didn't already pass a topic.
    if topic is None and topic_classifier is not None:
        try:
            # url, source_type and the extractor metadata (an X post's own
            # text, its quoted post and video length) let the shelf router
            # use more than the title; the classic classifier ignores them.
            topic = topic_classifier({
                "title": title or "",
                "description": (md or "")[:2000],
                "channel": author or "",
                "url": url,
                "source_type": source_type,
                "metadata": metadata,
            }) or None
        except Exception as e:  # defensive: never block a save on classify
            log.warning("persist_page_yoink topic classify failed: %s", e)
            topic = None

    # Readable slug folder (Phase 2), mirroring YouTube's on-disk legibility.
    slug = readable_slug(source_type, metadata, url, digest)

    # Folder for the corpus + sidecar. If data_root is supplied, drop under
    # <data_root>/<subfolder>/<readable-slug>/.
    folder = None
    corpus_path = None
    sidecar_path = None
    if data_root is not None:
        # Keep every file this writes inside data_root. The slug is already
        # sanitized; the prefix check is the containment CodeQL recognizes.
        root = os.path.join(os.path.abspath(data_root), "")
        folder_path = os.path.abspath(os.path.join(root, subfolder, slug))
        if not folder_path.startswith(root):
            raise ValueError(f"capture folder outside the library: {slug!r}")
        folder = Path(folder_path)
        # Folder-based readers resolve <slug>.md and <slug>.json.
        stem = slug if source_type == "hn_thread" else slug_prefix
        corpus_path = folder / f"{stem}.md"
        sidecar_path = folder / f"{stem}.json"
        attribution = ""
        if source_type == SOURCE_TYPE_PAGE:
            final_link = article_extractor.safe_link(provenance.get("final_url"), url)
            if final_link:
                attribution += f"Redirected to: {final_link}\n\n"
            for label, key in (("Author", "author"), ("Published", "published_date"), ("Site", "site_name")):
                if metadata.get(key):
                    attribution += f"**{label}:** {article_extractor._escape(str(metadata[key]))}\n\n"
        body_md = md or ""
        if source_type == SOURCE_TYPE_PAGE:
            first, _, rest = body_md.partition("\n")
            if first.strip() == "# " + article_extractor._escape(title):
                body_md = rest.lstrip()
        # A page title is page data: no "<" in it may open a tag in the file.
        heading = re.sub(r"<(?=[A-Za-z/!?])", "&lt;", str(title).replace("\n", " "))
        if source_type != "hn_thread":  # HN already renders its title and source.
            body_md = f"# {heading}\n\n**Source:** {url}\n\n" + attribution + body_md
        _atomic_write_text(corpus_path, body_md, root=data_root)
        import json as _json
        _atomic_write_text(sidecar_path, _json.dumps({
            "schema_version": 2,
            "video_id": video_id,
            "source_type": source_type,
            "platform": platform,
            "author": author,
            "url": url, "title": title,
            "extraction_engine": extract_result.get("extraction_engine"),
            **provenance,
            "metadata": metadata,
            "links": extract_result.get("links") or [],
            "images": extract_result.get("images") or [],
            "screenshot_path": extract_result.get("screenshot_path"),
            "extracted_at": extract_result.get("extracted_at"),
        }, indent=2, ensure_ascii=False), root=data_root)
        if source_type == SOURCE_TYPE_PAGE and isinstance(metadata.get("image"), str):
            with _agent_fetch_slot(actor) as available:
                if available:
                    if policy is None:
                        policy = page_site_policy(idx, actor=actor, listed=host_is_allowed)
                    _save_page_thumbnail(metadata["image"], extract_result.get("fetched_url") or url,
                                         folder, root=data_root, same_site_only=metadata.get("capture_source") == DOM_CAPTURE_SOURCE,
                                         http_open=http_open, policy=policy)

    # Count extracted text, before adding the title and source attribution.
    # A thread renderer can return a whole page of headings even when the
    # source supplied neither a post body nor a single public comment.
    first, _, rest = md.strip().partition("\n")
    # The title heading may be Markdown-escaped or written as is.
    title_heading = first.strip() in ("# " + article_extractor._escape(title), "# " + str(title).strip())
    body = rest.strip() if title_heading else md.strip()
    if extract_result.get("extraction_engine") in ("reddit-json", "hn-algolia"):
        # Both renderers start with a title. Reddit does not escape that
        # title as Markdown, so it need not match the generic page heading.
        before_comments = rest.rsplit("\n## Top comments", 1)[0]
        has_body = bool(metadata.get("comments_captured") or any(
            line.strip() and not line.startswith(("**r/", "**Hacker News**", "**Source:**",
                "**Story link:**", "## Selected comment", "[This comment]("))
            for line in before_comments.splitlines()))
    else:
        has_body = bool(body)
    import json as _json
    metadata_json = _json.dumps({
        **metadata,
        **provenance,
        "has_body": has_body,
        "url": url,
        "platform": platform,
        "author": author,
        "source_type": source_type,
    }, ensure_ascii=False)

    try:
        idx.upsert_yoink({
            "video_id": video_id,
            "slug": slug,
            "channel": channel,
            "platform": platform,
            "author": author,
            "title": title[:240] if title else None,
            "topic": topic,
            "_storage_root": data_root,
            "yoinked_at": extract_result.get("extracted_at") or _now_iso(),
            "corpus_path": str(corpus_path) if corpus_path else None,
            "sidecar_path": str(sidecar_path) if sidecar_path else None,
            "metadata_json": metadata_json,
            "source_type": source_type,
        }, content=md[:65000])
    except Exception as e:
        log.warning("persist_page_yoink upsert failed: %s", e)
        return None
    return video_id


# ---- Phase 2 backfill: correct existing non-YouTube rows -------------------
def _looks_like_host(channel: str, url: str) -> bool:
    """True when `channel` is a bare hostname (the Bug 3 value) rather than a
    real author. Matches the row's own URL host, a known platform host, or the
    generic www./domain.tld shape."""
    c = (channel or "").strip().lower()
    if not c:
        return True
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if c == host and host:
        return True
    if c in _X_HOSTS or c in _REDDIT_HOSTS or c in _YOUTUBE_HOSTS:
        return True
    # A bare domain with no spaces (example.com, sub.example.co.uk).
    return bool(re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", c)) and " " not in c


def backfill_platform_author(idx, *, dry_run: bool = False) -> dict:
    """Second half of the Phase 2 backfill (the SQL migration did platform +
    YouTube author). Re-reads each non-YouTube row's sidecar to recover the
    real author X / Reddit / web captured, sets the `author` column, and
    corrects `channel` where it's still the hostname (the Bug 3 value).

    Idempotent: a row that already has a real author + a non-hostname channel
    is skipped, so re-running does nothing. Returns before/after counts:
    {total, scanned, author_from_sidecar, channel_corrected, stayed_hostname,
     already_ok, missing_sidecar}."""
    import json as _json
    rows = idx.rows_for_taxonomy_backfill()
    stats = {
        "total": len(rows), "scanned": 0, "author_from_sidecar": 0,
        "channel_corrected": 0, "stayed_hostname": 0, "already_ok": 0,
        "missing_sidecar": 0,
    }
    for row in rows:
        platform = row.get("platform") or platform_for(
            row.get("source_type"), "")
        if platform == PLATFORM_YOUTUBE:
            continue  # handled by the SQL migration (author = channel)
        stats["scanned"] += 1
        channel = row.get("channel") or ""
        author = row.get("author") or ""
        # Read the sidecar for the real author. persist_page_yoink writes a
        # top-level `author` on new rows; older sidecars only nest it under
        # `metadata`, so derive from there as a fallback.
        sidecar_path = row.get("sidecar_path") or ""
        url = ""
        sc_author = ""
        sc_meta: dict = {}
        source_type = row.get("source_type")
        if sidecar_path and Path(sidecar_path).exists():
            try:
                sc = _json.loads(Path(sidecar_path).read_text(encoding="utf-8"))
                url = sc.get("url") or ""
                sc_meta = sc.get("metadata") or {}
                source_type = sc.get("source_type") or source_type
                sc_author = (sc.get("author")
                             or author_for(source_type, sc_meta, url) or "")
            except (OSError, _json.JSONDecodeError, TypeError):
                stats["missing_sidecar"] += 1
        else:
            stats["missing_sidecar"] += 1

        # The best author we can offer: an existing real author wins, then the
        # sidecar's, then the current channel (host) as a last resort.
        new_author = author or sc_author or channel or None
        # Correct channel only when it's still the bare hostname AND we have a
        # genuinely better name (a real author that isn't itself the host).
        new_channel = channel
        if (sc_author and not _looks_like_host(sc_author, url)
                and _looks_like_host(channel, url)):
            new_channel = sc_author

        author_changed = bool(new_author) and new_author != author
        channel_changed = new_channel != channel

        if author_changed and sc_author and new_author == sc_author:
            stats["author_from_sidecar"] += 1
        if channel_changed:
            stats["channel_corrected"] += 1
        if not author_changed and not channel_changed:
            if _looks_like_host(new_channel, url):
                stats["stayed_hostname"] += 1
            else:
                stats["already_ok"] += 1
            continue
        if not author_changed and channel_changed and _looks_like_host(new_channel, url):
            stats["stayed_hostname"] += 1

        if not dry_run:
            idx.update_taxonomy(
                row["video_id"], platform=platform,
                author=new_author, channel=new_channel)
    return stats
