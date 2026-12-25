"""Import a list: queue videos and saved platform posts for normal capture.

Supported sources (one pasted link each):

- HackerTube (https://hackertube.org, by Andrej Karpathy): a playlist
  (/p/<slug>), a topic category (/c/<id>), a topic area (/a/<id>), one video
  (/watch/<id>), or the whole collection best first ("top N by quality":
  the home page, /browse, or just the word "hackertube"). Fetched from the
  site's public JSON API at import time; nothing is bundled. The dataset is
  ODC-By 1.0, so every imported item keeps the credit line below.
- A Hacker News thread (news.ycombinator.com/item?id=N), read through the
  Algolia HN API, which returns the whole comment tree in one request.
- A Reddit thread, read through the same public .json Uoink's Reddit capture
  uses.
- A YouTube playlist (youtube.com/playlist?list=...), listed with yt-dlp's
  flat playlist mode, so a 2,000-episode playlist can be worked through 50 at
  a time with an offset.

This module owns parsing, previewing and the small import registry. The
Video capture goes through the helper's existing download queue
(pending_yoinks + the retry worker), which takes one video per pass, so a
50-video batch is throttled the same way every other queued capture is.

The registry (DATA_ROOT/list-imports.json) remembers where each queued video
came from: the source label, the list title, HackerTube's "why HN likes it"
note and the credit line. When the capture lands in the library the helper
calls ``apply_on_index`` to add a source tag, and the Library and For You read
the note back from here. No database migration is needed.

Platform saves can also be staged from local CSV/text or extension items.
Watch Later uses the video queue; X bookmarks and Reddit saves use the
helper's serial post worker and keep their status in this registry.
Parsers are pure functions over supplied JSON/text, with no network.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, quote, urlencode, urlparse

from provenance import well_formed

log = logging.getLogger("uoink.list_imports")

SOURCE_HACKERTUBE = "hackertube"
SOURCE_HN = "hn_thread"
SOURCE_REDDIT = "reddit_thread"
SOURCE_PLAYLIST = "youtube_playlist"
SOURCE_WATCH_LATER = "watch_later"
SOURCE_X_BOOKMARKS = "x_bookmarks"
SOURCE_REDDIT_SAVED = "reddit_saved"
SAVE_SOURCES = (SOURCE_WATCH_LATER, SOURCE_X_BOOKMARKS, SOURCE_REDDIT_SAVED)
SOURCES = (SOURCE_HACKERTUBE, SOURCE_HN, SOURCE_REDDIT, SOURCE_PLAYLIST, *SAVE_SOURCES)

SOURCE_LABELS = {
    SOURCE_HACKERTUBE: "HackerTube",
    SOURCE_HN: "HN thread",
    SOURCE_REDDIT: "Reddit thread",
    SOURCE_PLAYLIST: "YouTube playlist",
    SOURCE_WATCH_LATER: "YouTube Watch Later",
    SOURCE_X_BOOKMARKS: "X bookmarks",
    SOURCE_REDDIT_SAVED: "Reddit saved",
}
# Library tags (index.add_tags lower-cases them).
SOURCE_TAGS = {
    SOURCE_HACKERTUBE: "hackertube",
    SOURCE_HN: "hn thread",
    SOURCE_REDDIT: "reddit thread",
    SOURCE_PLAYLIST: "youtube playlist",
    SOURCE_WATCH_LATER: "watch later",
    SOURCE_X_BOOKMARKS: "x bookmarks",
    SOURCE_REDDIT_SAVED: "reddit saved",
}
TAG_SOURCE = "list_import"

HACKERTUBE_ORIGIN = "https://hackertube.org"
HACKERTUBE_CREDIT = (
    "From HackerTube (hackertube.org), ODC-By 1.0. Built on the "
    "open-index/hacker-news dataset; Hacker News data by Y Combinator."
)
HN_ALGOLIA_ITEM = "https://hn.algolia.com/api/v1/items/{id}"

DEFAULT_LIMIT = 50
MAX_LIMIT = 50
MAX_OFFSET = 100_000
HACKERTUBE_PAGE_MAX = 100        # /api/list returns at most 100 rows
NOTE_MAX_CHARS = 400
FETCH_TIMEOUT_SEC = 20
FETCH_MAX_BYTES = 24 * 1024 * 1024
REGISTRY_ITEM_CAP = 5000
SAVES_STAGE_MAX = 5000
SAVES_STAGE_CAP = 20
SAVES_FILE_MAX_BYTES = 5 * 1024 * 1024
SAVES_UPLOAD_CAP = 5
SAVES_UPLOAD_TTL_SEC = 60 * 60
_SAVES_ID_RE = re.compile(r"[0-9a-f]{16}")
_STAGE_TOKEN_RE = re.compile(r"uoink-saves:([0-9a-f]{16})", re.IGNORECASE)
_stage_lock = threading.Lock()
USER_AGENT = "uoink/1.0 (local corpus tool; +https://uoink.app)"

_YT_ID = r"[A-Za-z0-9_-]{11}"
_YT_ID_RE = re.compile(rf"^{_YT_ID}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,120}$")
_PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
# YouTube video links in free text (HN comment HTML, Reddit Markdown).
_YT_LINK_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:https?://)?(?:www\.|m\.|music\.)?"
    r"(?:youtube(?:-nocookie)?\.com/(?:watch\?(?:[^\s\"'<>]*?&)?v=|shorts/|embed/|live/|v/)"
    r"|youtu\.be/)"
    rf"({_YT_ID})(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HT_QUERY_KEYS = ("sort", "dur", "gems", "type", "level", "life", "era")
_UNAVAILABLE_TITLES = {"[private video]", "[deleted video]"}


class ImportListError(ValueError):
    """A user-facing reason the pasted source could not be read."""

    def __init__(self, message: str, code: str = "unreadable"):
        super().__init__(message)
        self.code = code


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z")


def clamp_limit(value: Any, default: int = DEFAULT_LIMIT) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(1, min(MAX_LIMIT, n))


def clamp_offset(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = 0
    return max(0, min(MAX_OFFSET, n))


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _clean(value: Any, cap: int = NOTE_MAX_CHARS) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= cap else text[: cap - 1].rstrip() + "…"


def _strip_html(text: str) -> str:
    text = re.sub(r"<p>", "\n", text or "", flags=re.I)
    return html.unescape(_HTML_TAG_RE.sub("", text))


# ---------------------------------------------------------------------------
# Source classification
# ---------------------------------------------------------------------------

def classify(text: str, data_root: Path | None = None) -> dict:
    """Map pasted text to a source spec, or raise ImportListError.

    Returns {"kind", "url", ...kind specific fields}.
    """
    raw = (text or "").strip()
    if raw.lower().startswith("uoink-saves:"):
        match = _STAGE_TOKEN_RE.fullmatch(raw)
        if not match:
            raise ImportListError("That saves token isn't valid.", "invalid_url")
        stage_id = match.group(1).lower()
        kind = _load_stage(data_root, stage_id)["source"] if data_root is not None else "saves_staged"
        return {"kind": kind, "stage_id": stage_id, "url": f"uoink-saves:{stage_id}"}
    if not raw:
        raise ImportListError("Paste a HackerTube, Hacker News, Reddit or YouTube playlist link.",
                              "empty")
    if raw.lower() in ("hackertube", "hackertube.org", "hackertube:top"):
        return {"kind": SOURCE_HACKERTUBE, "mode": "top", "params": {},
                "url": HACKERTUBE_ORIGIN + "/"}
    try:
        u = urlparse(raw if "://" in raw else "https://" + raw)
    except ValueError:
        raise ImportListError("That doesn't look like a link.", "invalid_url")
    if u.scheme not in ("http", "https"):
        raise ImportListError("That doesn't look like a link.", "invalid_url")
    host = (u.hostname or "").lower()
    path = u.path or "/"
    qs = parse_qs(u.query)

    if host in ("hackertube.org", "www.hackertube.org"):
        parts = [p for p in path.split("/") if p]
        if len(parts) == 2 and parts[0] in ("p", "c", "a", "watch"):
            ident = parts[1]
            if parts[0] == "watch":
                if not _YT_ID_RE.match(ident):
                    raise ImportListError("That HackerTube video link has no valid video id.",
                                          "invalid_url")
                return {"kind": SOURCE_HACKERTUBE, "mode": "video", "id": ident,
                        "url": f"{HACKERTUBE_ORIGIN}/watch/{ident}"}
            if not _SLUG_RE.match(ident):
                raise ImportListError("That HackerTube link has an id Uoink can't read.",
                                      "invalid_url")
            mode = {"p": "playlist", "c": "category", "a": "area"}[parts[0]]
            return {"kind": SOURCE_HACKERTUBE, "mode": mode, "id": ident,
                    "url": f"{HACKERTUBE_ORIGIN}/{parts[0]}/{ident}"}
        if not parts or parts == ["browse"]:
            params = {}
            for key in _HT_QUERY_KEYS:
                value = (qs.get(key) or [""])[0]
                if value and re.match(r"^[a-z0-9_-]{1,24}$", value):
                    params[key] = value
            suffix = ("?" + urlencode(params)) if params else ""
            return {"kind": SOURCE_HACKERTUBE, "mode": "top", "params": params,
                    "url": f"{HACKERTUBE_ORIGIN}/{'browse' if parts else ''}{suffix}"}
        raise ImportListError(
            "Uoink can import a HackerTube playlist, category, area, video or the "
            "whole collection. Paste one of those pages.", "unsupported")

    if host in ("news.ycombinator.com", "www.news.ycombinator.com"):
        item = (qs.get("id") or [""])[0]
        if path.rstrip("/") == "/item" and item.isdigit():
            return {"kind": SOURCE_HN, "id": int(item),
                    "url": f"https://news.ycombinator.com/item?id={int(item)}"}
        raise ImportListError("Paste a Hacker News thread link (news.ycombinator.com/item?id=...).",
                              "unsupported")

    if re.match(r"^(?:www\.|old\.|new\.|np\.)?reddit\.com$", host):
        if re.match(r"^/r/[^/]+/comments/[^/]+", path):
            base = re.sub(r"\.json$", "", path.rstrip("/"))
            return {"kind": SOURCE_REDDIT, "url": "https://www.reddit.com" + base + "/"}
        raise ImportListError("Paste a Reddit thread link (reddit.com/r/.../comments/...).",
                              "unsupported")

    if host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
        list_id = (qs.get("list") or [""])[0]
        if list_id and _PLAYLIST_ID_RE.match(list_id) and path in ("/", "/playlist", "/watch"):
            return {"kind": SOURCE_PLAYLIST, "id": list_id,
                    "url": f"https://www.youtube.com/playlist?list={list_id}"}
        raise ImportListError(
            "That YouTube link is a single video. Paste it in Uoink anything, or paste a "
            "playlist link (youtube.com/playlist?list=...) here.", "unsupported")

    raise ImportListError(
        "Uoink can import HackerTube lists, Hacker News threads, Reddit threads and "
        "YouTube playlists.", "unsupported")


# ---------------------------------------------------------------------------
# Parsers (pure)
# ---------------------------------------------------------------------------

def extract_youtube_ids(text: str) -> list[str]:
    """YouTube video ids in order of first appearance. Handles HTML entity
    escaping (HN encodes '/' as &#x2F;) and &amp; in query strings."""
    clean = html.unescape(html.unescape(text or ""))
    seen: list[str] = []
    for m in _YT_LINK_RE.finditer(clean):
        vid = m.group(1)
        if vid not in seen:
            seen.append(vid)
    return seen


def _item(video_id: str, *, title: str = "", channel: str = "", note: str = "",
          duration: Any = None, quality: Any = None) -> dict:
    try:
        duration_s = int(float(duration)) if duration is not None else None
    except (TypeError, ValueError):
        duration_s = None
    try:
        q = float(quality) if quality is not None else None
    except (TypeError, ValueError):
        q = None
    return {
        "video_id": video_id,
        "kind": "video",
        "item_key": video_id,
        "url": watch_url(video_id),
        "title": _clean(title, 300),
        "channel": _clean(channel, 200),
        "note": _clean(note),
        "duration_seconds": duration_s,
        "quality_score": q,
    }


class _SaveItems(list):
    """A normal item list that also remembers whether parsing hit the cap."""
    truncated = False


# Lists that are a queue or a reaction, not a place the user filed things.
_NOT_FOLDERS = {"watch later", "watch-later", "liked videos", "liked", "bookmarks", "saved"}


def folder_name(value: Any) -> str | None:
    """The user's own folder or playlist name, cleaned to work as a shelf.
    None for empty values and for lists like Watch later."""
    if not isinstance(value, str):
        return None
    import shelf_router  # local: keeps this module importable alone in tests
    name = shelf_router.clean_shelf_name(_clean(value, 200))
    if not name or name.strip().lower() in _NOT_FOLDERS:
        return None
    return name


def _with_folder(item: dict, folder: Any) -> dict:
    name = folder_name(folder)
    if name:
        item["folder"] = name
    return item


def _save_item(source: str, value: Any) -> dict | None:
    import reddit_extractor
    import x_extractor

    row = value if isinstance(value, dict) else {}
    raw = (row.get("url") or row.get("id")) if row else value
    if not isinstance(raw, str):
        return None
    raw = raw.strip().lstrip("\ufeff")
    fields = {"title": row.get("title"), "channel": row.get("channel") or row.get("author"),
              "note": row.get("note")}
    folder = (row.get("folder") or row.get("collection") or row.get("playlist")) if row else None
    if source == SOURCE_WATCH_LATER:
        ids = [raw] if _YT_ID_RE.fullmatch(raw) else extract_youtube_ids(raw)
        return _with_folder(_item(ids[0], **fields), folder) if len(ids) == 1 else None
    try:
        if source == SOURCE_X_BOOKMARKS:
            if re.fullmatch(r"[0-9]+", raw):
                raw = f"https://x.com/i/status/{raw}"
            if not x_extractor.is_x_status_url(raw):
                return None
            parsed = urlparse(raw)
            path = re.fullmatch(r"/([A-Za-z0-9_]{1,15})/status(?:es)?/([0-9]+)/?", parsed.path)
            ident = x_extractor.tweet_id_from_url(raw)
            if not path or not ident or parsed.username or parsed.port:
                return None
            url = f"https://x.com/{path.group(1)}/status/{ident}"
            key, prefix, library_url = f"x:{ident}", "x", url
        else:
            if raw.startswith("/r/"):
                raw = "https://www.reddit.com" + raw
            if not reddit_extractor.is_reddit_thread_url(raw):
                return None
            parsed = urlparse(raw)
            path = re.fullmatch(
                r"/r/([A-Za-z0-9_]+)/comments/([A-Za-z0-9]+)/([^/\s?#]+)(?:/([A-Za-z0-9]+))?/?",
                parsed.path)
            if not path or parsed.username or parsed.port or path.group(3) in (".", ".."):
                return None
            sub, post, slug, comment = path.groups()
            library_url = f"https://www.reddit.com/r/{sub}/comments/{post}/{slug}/"
            url = library_url + (f"{comment}/" if comment else "")
            key = f"reddit:{post.lower()}" + (f":{comment.lower()}" if comment else "")
            prefix = "reddit"
    except ValueError:
        return None
    return _with_folder({
        "item_key": key, "kind": "post", "url": url,
        "video_id": f"{prefix}_{hashlib.sha1(library_url.encode('utf-8')).hexdigest()[:11]}",
        "title": _clean(fields["title"], 300), "channel": _clean(fields["channel"], 200),
        "note": _clean(fields["note"]), "duration_seconds": None, "quality_score": None,
    }, folder)


def parse_save_items(source: str, values: Iterable[Any]) -> list[dict]:
    """Validate extension/file items, dedupe in order, and keep at most 5,000."""
    if source not in SAVE_SOURCES:
        raise ImportListError("Choose watch_later, x_bookmarks or reddit_saved.", "unsupported")
    if isinstance(values, (str, bytes, dict)) or not isinstance(values, Iterable):
        raise ImportListError("items must be an array.", "invalid_items")
    out = _SaveItems()
    seen: set[str] = set()
    for value in values:
        item = _save_item(source, well_formed(value))
        if not item or item["item_key"] in seen:
            continue
        if len(out) == SAVES_STAGE_MAX:
            out.truncated = True
            break
        seen.add(item["item_key"])
        out.append(item)
    return out


def _csv_rows(text: str) -> Iterable[list[str]]:
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""))
    while True:
        try:
            yield next(reader)
        except StopIteration:
            return
        except csv.Error:
            continue  # Invalid/oversized rows don't hide the remaining saves.


_FOLDER_COLUMNS = ("folder", "collection", "playlist", "playlist title", "list")


def _csv_values(text: str, header: str) -> Iterable[Any]:
    """Find the real header after optional Takeout playlist metadata.
    Yields the link, or {url, folder} when the file names a folder: a
    folder/collection/playlist column, or the Title in the playlist
    metadata block of a legacy Takeout file."""
    column = folder_col = title_col = None
    folder = None
    for row in _csv_rows(text):
        cells = [cell.strip() for cell in row]
        lowered = [cell.lower() for cell in cells]
        if header in lowered:
            column = lowered.index(header)
            folder_col = next((lowered.index(c) for c in _FOLDER_COLUMNS if c in lowered), None)
        elif "playlist id" in lowered and "title" in lowered:
            title_col = lowered.index("title")
        elif title_col is not None:
            folder = cells[title_col] if len(cells) > title_col else None
            title_col = None
        elif column is not None and len(cells) > column:
            name = cells[folder_col] if folder_col is not None and len(cells) > folder_col else folder
            yield {"url": cells[column], "folder": name} if name else cells[column]
        elif len(cells) == 1:
            yield cells[0]


def folder_from_filename(filename: Any) -> str | None:
    """Google Takeout names each playlist file "<playlist>-videos.csv"."""
    if not isinstance(filename, str):
        return None
    stem = Path(filename).stem
    if not stem.lower().endswith("-videos"):
        return None
    return folder_name(stem[: -len("-videos")])


def parse_watch_later_csv(text: str) -> list[dict]:
    """Current/legacy Takeout playlist CSV, or one YouTube link per line."""
    return parse_save_items(SOURCE_WATCH_LATER, _csv_values(text, "video id"))


def parse_reddit_saved_csv(text: str) -> list[dict]:
    """Reddit saved_posts.csv / saved_comments.csv, or permalinks per line."""
    return parse_save_items(SOURCE_REDDIT_SAVED, _csv_values(text, "permalink"))


def _staged_path(data_root: Path, name: str) -> Path:
    """Resolve a direct child of the staging directory before using it."""
    try:
        root = (Path(data_root) / "saves-staged").resolve()
        path = (root / name).resolve()
        if os.path.commonpath([str(root), str(path)]) == str(root) and path.parent == root:
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    raise ImportListError("That staged saves path wasn't found.", "not_found")


def _find_staged(data_root: Path, name: str) -> Path:
    """Return an existing staging file by exact name from the directory
    listing, so a client-supplied id never becomes part of a path."""
    root = Path(data_root) / "saves-staged"
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if entry.name == name and entry.is_file(follow_symlinks=False):
                    return Path(entry.path)
    except OSError:
        pass
    raise ImportListError("That staged saves list wasn't found. Import the file again.", "not_found")


def _replace_file(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _staged_files(data_root: Path, pattern: str) -> list[Path]:
    """List only validated, contained stage or upload files for cleanup."""
    files = []
    for entry in (Path(data_root) / "saves-staged").glob(pattern):
        ident = entry.stem.removeprefix("upload-") if entry.suffix == ".part" else entry.stem
        if not _SAVES_ID_RE.fullmatch(ident):
            continue
        try:
            path = _staged_path(data_root, entry.name)
            if path.is_file():
                files.append(path)
        except ImportListError:
            continue
    return sorted(files, key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)


def _load_stage(data_root: Path | None, stage_id: str) -> dict:
    if data_root is None or not isinstance(stage_id, str) or not _SAVES_ID_RE.fullmatch(stage_id):
        raise ImportListError("That staged saves list wasn't found. Import the file again.", "not_found")
    path = _find_staged(data_root, f"{stage_id}.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["source"] not in SAVE_SOURCES or not isinstance(data["items"], list):
            raise ValueError("invalid stage")
        return data
    except (OSError, ValueError, KeyError, TypeError):
        raise ImportListError("That staged saves list wasn't found. Import the file again.", "not_found")


def _write_new_stage(data_root: Path, data: dict) -> tuple[str, Path]:
    """Write a new stage under a server-generated id."""
    stage_id = secrets.token_hex(8)
    path = _staged_path(data_root, f"{stage_id}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    _replace_file(path, data)
    return stage_id, path


def _stage_result(stage_id: str, data: dict) -> dict:
    return {"stage_id": stage_id, "url": f"uoink-saves:{stage_id}", "count": len(data["items"]),
            "source": data["source"], "truncated": bool(data.get("truncated"))}


def _default_folder(items: list[dict], folder: str | None) -> None:
    if folder:
        for item in items:
            item.setdefault("folder", folder)


def stage_saves(data_root: Path, source: str, items: list[dict], *, filename=None, folder=None) -> dict:
    """Atomically stage a bounded list; keep the newest 20 lists. ``folder``
    (an X bookmark folder) or a Takeout playlist file name becomes each
    item's shelf unless the item names its own."""
    filename, folder = well_formed([filename, folder])
    parsed = parse_save_items(source, items)
    if not parsed:
        raise ImportListError("Found nothing to import in that file.", "empty_file")
    _default_folder(parsed, folder_name(folder) or folder_from_filename(filename))
    data = {"source": source, "items": parsed,
            "filename": Path(filename).name if filename else None,
            "truncated": bool(getattr(items, "truncated", False) or parsed.truncated)}
    with _stage_lock:
        stage_id, path = _write_new_stage(data_root, data)
        older = [p for p in _staged_files(data_root, "*.json") if p != path]
        for old in older[SAVES_STAGE_CAP - 1:]:
            old.unlink(missing_ok=True)
    return _stage_result(stage_id, data)


def append_stage_items(data_root: Path, token: str, source: str, items: Iterable[Any], *,
                       folder=None) -> dict:
    """Append unique items to a stage, preserving its order and token."""
    match = _STAGE_TOKEN_RE.fullmatch(token) if isinstance(token, str) else None
    if not match:
        raise ImportListError("That saves token isn't valid.", "invalid_url")
    stage_id = match.group(1).lower()
    with _stage_lock:
        data = _load_stage(data_root, stage_id)
        if source != data["source"]:
            raise ImportListError("source must match the staged saves list.", "invalid_items")
        parsed = parse_save_items(source, items)
        _default_folder(parsed, folder_name(well_formed(folder)))
        merged = list(data["items"])
        seen = {item["item_key"] for item in merged}
        truncated = bool(data.get("truncated") or getattr(items, "truncated", False) or parsed.truncated)
        for item in parsed:
            if item["item_key"] in seen:
                continue
            if len(merged) == SAVES_STAGE_MAX:
                truncated = True
                break
            seen.add(item["item_key"])
            merged.append(item)
        data.update(items=merged, truncated=truncated)
        _replace_file(_find_staged(data_root, f"{stage_id}.json"), data)
    return _stage_result(stage_id, data)


def _upload_part_path(data_root: Path, upload_id: str) -> Path:
    """An existing upload part, found by name in the staging listing."""
    if not isinstance(upload_id, str) or not _SAVES_ID_RE.fullmatch(upload_id):
        raise ImportListError("upload_id must be 16 lowercase hex characters.", "invalid_items")
    try:
        return _find_staged(data_root, f"upload-{upload_id}.part")
    except ImportListError:
        raise ImportListError("That saves upload wasn't found. Import the file again.", "not_found")


def _join_cut_emoji(path: Path, chunk: bytes) -> tuple[bytes, int]:
    """When a client cut an emoji between two chunks, return the chunk with the
    emoji whole and how many bytes of its first half to drop from the file."""
    if chunk[:1] != b"\xed":
        return chunk, 0
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 3))
        tail = stream.read(3)
    if tail[:1] != b"\xed":
        return chunk, 0
    pair = well_formed((tail + chunk[:3]).decode("utf-8", "surrogatepass"))
    return (pair.encode("utf-8") + chunk[3:], 3) if len(pair) == 1 else (chunk, 0)


def append_upload_chunk(data_root: Path, text: str, upload_id=None) -> dict:
    """Append UTF-8 text to a bounded upload, keeping at most five parts."""
    if not isinstance(text, str):
        raise ImportListError("csv_text must be a string.", "invalid_items")
    # Join the halves of an emoji. Keep a lone half as sent: the next chunk may
    # bring the other one.
    text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")
    chunk = text.encode("utf-8", "surrogatepass")
    new = upload_id is None
    if new:
        upload_id = secrets.token_hex(8)
        path = _staged_path(data_root, f"upload-{upload_id}.part")
    else:
        path = _upload_part_path(data_root, upload_id)
    with _stage_lock:
        try:
            received = 0 if new else path.stat().st_size
            chunk, drop = (chunk, 0) if new else _join_cut_emoji(path, chunk)
        except OSError:
            raise ImportListError("That saves upload wasn't found. Import the file again.", "not_found")
        received += len(chunk) - drop
        if received > SAVES_FILE_MAX_BYTES:
            path.unlink(missing_ok=True)
            raise ImportListError("Saves files must be 5 MB or smaller.", "too_large")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab" if new else "r+b") as stream:
            if drop:
                stream.truncate(received - len(chunk))
            stream.seek(0, 2)
            stream.write(chunk)
        if new:
            cutoff = time.time() - SAVES_UPLOAD_TTL_SEC
            kept = 1
            for old in _staged_files(data_root, "upload-*.part"):
                if old == path:
                    continue
                if old.stat().st_mtime < cutoff or kept >= SAVES_UPLOAD_CAP:
                    old.unlink(missing_ok=True)
                else:
                    kept += 1
    return {"ok": True, "upload_id": upload_id, "received_bytes": received}


def finish_upload(data_root: Path, text: str, upload_id=None, *, source=None, filename=None) -> dict:
    """Consume an upload's part file and stage the combined text."""
    if not isinstance(text, str):
        raise ImportListError("csv_text must be a string.", "invalid_items")
    if upload_id is not None:
        path = _upload_part_path(data_root, upload_id)
        with _stage_lock:
            try:
                with path.open("rb") as stream:
                    prefix = stream.read(SAVES_FILE_MAX_BYTES + 1)
            except OSError:
                raise ImportListError("That saves upload wasn't found. Import the file again.", "not_found")
            finally:
                path.unlink(missing_ok=True)
        text = prefix.decode("utf-8", "surrogatepass") + text  # stage_saves_text checks the whole size
    return stage_saves_text(data_root, text, source=source, filename=filename)


def stage_saves_text(data_root: Path, text: str, source=None, filename=None) -> dict:
    if not isinstance(text, str):
        raise ImportListError("csv_text must be a string.", "invalid_items")
    text = well_formed(text)
    if len(text.encode("utf-8")) > SAVES_FILE_MAX_BYTES:
        raise ImportListError("Saves files must be 5 MB or smaller.", "too_large")
    if source is None:
        headers = {cell.strip().lower() for row in _csv_rows(text)
                   for cell in row}
        if "video id" in headers:
            source = SOURCE_WATCH_LATER
        elif "permalink" in headers:
            source = SOURCE_REDDIT_SAVED
        elif extract_youtube_ids(text):
            source = SOURCE_WATCH_LATER
        elif parse_reddit_saved_csv(text):
            source = SOURCE_REDDIT_SAVED
        elif parse_save_items(SOURCE_X_BOOKMARKS, text.splitlines()):
            source = SOURCE_X_BOOKMARKS
        else:
            raise ImportListError("Found nothing to import in that file.", "empty_file")
    if source == SOURCE_WATCH_LATER:
        items = parse_watch_later_csv(text)
    elif source == SOURCE_REDDIT_SAVED:
        items = parse_reddit_saved_csv(text)
    else:
        items = parse_save_items(source, text.splitlines())
    return stage_saves(data_root, source, items, filename=filename)


def _require_local_saves_path(path):
    if str(path).replace("\\", "/").startswith("//"):
        raise ImportListError("Choose a file on this computer.", "unsupported")
    if os.name == "nt":
        import ctypes
        path = Path(path).absolute()
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 4 or ":" in str(path)[len(path.anchor):]:
            raise ImportListError("Choose a file on this computer.", "unsupported")


def _local_saves_parent(parent: Path) -> Path:
    if os.name == "nt":
        from uoink_core.storage import _redirected
        # Asking Windows to resolve a junction first can already contact its
        # target. Read each substitute name locally before following it.
        remaining = list(reversed(parent.parts[1:]))
        current = Path(parent.anchor)
        links = 0
        while remaining:
            name = remaining.pop()
            if name == "..":
                current = current.parent
                continue
            current /= name
            if _redirected(current.lstat()):
                links += 1
                if links > 40:
                    raise OSError("Too many linked directories.")
                target = str(current.readlink())
                if re.match(r"^\\\\\?\\[a-z]:\\", target, re.I):
                    target = target[4:]
                linked = current.parent / target
                _require_local_saves_path(linked)
                remaining.extend(reversed(linked.parts[1:]))
                current = Path(linked.anchor)
        parent = current
    parent = parent.resolve()
    _require_local_saves_path(parent)
    return parent


def stage_saves_file(data_root: Path, path, source=None) -> dict:
    from uoink_core.storage import open_regular
    _require_local_saves_path(path)
    path = Path(path).absolute()
    if path.suffix.lower() not in (".csv", ".txt"):
        raise ImportListError("Choose a .csv or .txt saves file.", "unsupported")
    try:
        parent = _local_saves_parent(path.parent)
        actual = parent / path.name
        with open_regular(parent, actual, binary=True) as stream:
            profile = Path(data_root).resolve()
            if actual.is_relative_to(profile) and any(
                    part.lower().startswith(("token", "settings", "credential", ".env"))
                    for part in actual.relative_to(profile).parts):
                raise ImportListError("Choose a saves export outside Uoink's private files.", "unsupported")
            if os.fstat(stream.fileno()).st_size > SAVES_FILE_MAX_BYTES:
                raise ImportListError("Saves files must be 5 MB or smaller.", "too_large")
            raw = stream.read(SAVES_FILE_MAX_BYTES + 1)
    except OSError:
        raise ImportListError("That saves file wasn't found or couldn't be read.", "not_found")
    if len(raw) > SAVES_FILE_MAX_BYTES:
        raise ImportListError("Saves files must be 5 MB or smaller.", "too_large")
    return stage_saves_text(data_root, raw.decode("utf-8-sig", errors="replace"),
                            source=source, filename=path.name)


def parse_hackertube_videos(rows: Any) -> list[dict]:
    """HackerTube /api/list rows or /api/playlist videos -> items."""
    out: list[dict] = []
    seen: set[str] = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        vid = row.get("vid")
        if not isinstance(vid, str) or not _YT_ID_RE.match(vid) or vid in seen:
            continue
        seen.add(vid)
        out.append(_item(
            vid, title=row.get("title") or "", channel=row.get("channel") or "",
            note=row.get("why_hn") or row.get("note") or "",
            duration=row.get("duration_s"), quality=row.get("score")))
    return out


def parse_hackertube_playlist(payload: Any) -> tuple[str, list[dict]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("videos"), list):
        raise ImportListError("HackerTube didn't return that playlist.", "not_found")
    # A playlist row carries both why_hn and the curator's per-video note.
    # Keep HN's why first; it is the dataset field this import credits.
    return (str(payload.get("title") or payload.get("slug") or "HackerTube playlist"),
            parse_hackertube_videos(payload["videos"]))


def hackertube_name(browse: Any, mode: str, ident: str) -> str | None:
    """The display name of a category or area from /api/browse."""
    for area in browse if isinstance(browse, list) else []:
        if not isinstance(area, dict):
            continue
        if mode == "area" and area.get("id") == ident:
            return area.get("name")
        for cat in area.get("categories") or []:
            if mode == "category" and isinstance(cat, dict) and cat.get("id") == ident:
                return cat.get("name")
    return None


def parse_hn_thread(payload: Any) -> tuple[str, list[dict]]:
    """Algolia HN item tree -> (thread title, items in reading order)."""
    if not isinstance(payload, dict) or "id" not in payload:
        raise ImportListError("Hacker News didn't return that thread.", "not_found")
    title = str(payload.get("title") or f"HN item {payload.get('id')}")
    out: list[dict] = []
    seen: set[str] = set()

    def add(ids: Iterable[str], note: str) -> None:
        for vid in ids:
            if vid not in seen:
                seen.add(vid)
                out.append(_item(vid, note=note))

    add(extract_youtube_ids(payload.get("url") or ""),
        f"The link of the Hacker News thread “{_clean(title, 160)}”.")
    stack = [payload]
    while stack:
        node = stack.pop()
        text = node.get("text") or ""
        if node is not payload or text:
            ids = extract_youtube_ids(text)
            if ids:
                excerpt = _clean(_strip_html(text), 240)
                who = node.get("author") or "someone"
                add(ids, f"Shared by {who} on Hacker News: “{excerpt}”")
        children = [c for c in (node.get("children") or []) if isinstance(c, dict)]
        stack.extend(reversed(children))
    return title, out


def parse_reddit_thread(payload: Any) -> tuple[str, list[dict]]:
    """Reddit thread .json ([post listing, comment listing]) -> items."""
    if not isinstance(payload, list) or len(payload) < 2:
        raise ImportListError("Reddit didn't return that thread.", "not_found")
    try:
        post = payload[0]["data"]["children"][0]["data"]
    except (KeyError, IndexError, TypeError):
        raise ImportListError("Reddit didn't return that thread.", "not_found")
    title = str(post.get("title") or "Reddit thread")
    out: list[dict] = []
    seen: set[str] = set()

    def add(ids: Iterable[str], note: str) -> None:
        for vid in ids:
            if vid not in seen:
                seen.add(vid)
                out.append(_item(vid, note=note))

    sub = post.get("subreddit")
    where = f"r/{sub}" if sub else "Reddit"
    add(extract_youtube_ids(" ".join(str(post.get(k) or "") for k in
                                     ("url_overridden_by_dest", "url", "selftext"))),
        f"From the {where} post “{_clean(title, 160)}”.")

    def walk(children: Any) -> None:
        for child in children if isinstance(children, list) else []:
            if not isinstance(child, dict) or child.get("kind") != "t1":
                continue
            data = child.get("data") or {}
            body = str(data.get("body") or "")
            if body and body not in ("[deleted]", "[removed]"):
                ids = extract_youtube_ids(body)
                if ids:
                    who = data.get("author") or "someone"
                    add(ids, f"Shared by u/{who} in {where}: “{_clean(body, 240)}”")
            replies = data.get("replies")
            if isinstance(replies, dict):
                walk((replies.get("data") or {}).get("children"))

    try:
        walk(payload[1]["data"]["children"])
    except (KeyError, TypeError):
        pass
    return title, out


def parse_ytdlp_flat_playlist(payload: Any) -> tuple[str, list[dict], int | None]:
    """yt-dlp --flat-playlist --dump-single-json -> (title, items, total)."""
    if not isinstance(payload, dict):
        raise ImportListError("yt-dlp couldn't list that playlist.", "not_found")
    out: list[dict] = []
    seen: set[str] = set()
    for e in payload.get("entries") or []:
        if not isinstance(e, dict):
            continue
        vid = e.get("id")
        if not isinstance(vid, str) or not _YT_ID_RE.match(vid) or vid in seen:
            continue
        title = str(e.get("title") or "")
        if title.strip().lower() in _UNAVAILABLE_TITLES:
            continue
        seen.add(vid)
        out.append(_item(vid, title=title,
                         channel=e.get("channel") or e.get("uploader") or "",
                         duration=e.get("duration")))
    total = payload.get("playlist_count")
    try:
        total = int(total) if total is not None else None
    except (TypeError, ValueError):
        total = None
    return str(payload.get("title") or "YouTube playlist"), out, total


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def http_get_json(url: str, *, timeout: int = FETCH_TIMEOUT_SEC) -> Any:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https hosts
            raw = resp.read(FETCH_MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ImportListError("That list wasn't found (404).", "not_found")
        if e.code == 429:
            raise ImportListError("The site is rate-limiting. Wait a minute and try again.",
                                  "rate_limited")
        raise ImportListError(f"The site answered HTTP {e.code}.", "fetch_failed")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise ImportListError(f"Couldn't reach the site: {reason}", "fetch_failed")
    if len(raw) > FETCH_MAX_BYTES:
        raise ImportListError("That list is too large to read.", "too_large")
    try:
        return well_formed(json.loads(raw.decode("utf-8", errors="replace")))
    except json.JSONDecodeError:
        raise ImportListError("The site didn't return JSON.", "fetch_failed")


def _slice(items: list[dict], offset: int, limit: int) -> list[dict]:
    return items[offset: offset + limit]


def fetch_source(spec: dict, *, offset: int, limit: int,
                 data_root: Path | None = None,
                 fetch_json: Callable[[str], Any] | None = None,
                 reddit_fetch: Callable[[str], Any] | None = None,
                 ytdlp_playlist: Callable[[str, int, int], Any] | None = None) -> dict:
    """Fetch one batch: {title, items, total, credit}. ``offset``/``limit``
    select the window; ``total`` is the full list size when known."""
    fetch_json = fetch_json or http_get_json
    kind = spec["kind"]
    if "stage_id" in spec:
        stage = _load_stage(data_root, spec["stage_id"])
        return {"source": stage["source"], "title": SOURCE_LABELS[stage["source"]],
                "items": _slice(stage["items"], clamp_offset(offset), clamp_limit(limit)),
                "total": len(stage["items"]), "credit": None}
    if kind == SOURCE_HACKERTUBE:
        mode = spec["mode"]
        if mode == "playlist":
            title, items = parse_hackertube_playlist(fetch_json(
                f"{HACKERTUBE_ORIGIN}/api/playlist?slug={quote(spec['id'])}"))
            items = [_with_folder(item, title) for item in items]
            return {"title": title, "items": _slice(items, offset, limit),
                    "total": len(items), "credit": HACKERTUBE_CREDIT}
        if mode == "video":
            payload = fetch_json(f"{HACKERTUBE_ORIGIN}/api/video?vid={quote(spec['id'])}")
            row = payload.get("video") if isinstance(payload, dict) else None
            items = parse_hackertube_videos([row] if row else [])
            if not items:
                raise ImportListError("HackerTube doesn't list that video.", "not_found")
            return {"title": items[0]["title"] or "HackerTube video",
                    "items": _slice(items, offset, limit), "total": 1,
                    "credit": HACKERTUBE_CREDIT}
        params: dict[str, Any] = dict(spec.get("params") or {})
        title = "HackerTube, best first"
        total = None
        if mode in ("category", "area"):
            params["cat" if mode == "category" else "area"] = spec["id"]
            try:
                browse = fetch_json(f"{HACKERTUBE_ORIGIN}/api/browse")
            except ImportListError:
                browse = None
            name = hackertube_name(browse, mode, spec["id"])
            title = f"HackerTube: {name or spec['id']}"
            for area in browse if isinstance(browse, list) else []:
                if mode == "area" and area.get("id") == spec["id"]:
                    total = area.get("count")
                for cat in area.get("categories") or []:
                    if mode == "category" and cat.get("id") == spec["id"]:
                        total = cat.get("count")
        rows = fetch_json(f"{HACKERTUBE_ORIGIN}/api/list?" + urlencode(
            {**params, "offset": offset, "n": min(limit, HACKERTUBE_PAGE_MAX)}))
        items = parse_hackertube_videos(rows)[:limit]
        if total is None and len(items) < limit:
            total = offset + len(items)
        return {"title": title, "items": items,
                "total": int(total) if isinstance(total, (int, float)) else None,
                "credit": HACKERTUBE_CREDIT}
    if kind == SOURCE_HN:
        from hn_extractor import wait_for_algolia
        wait_for_algolia()
        title, items = parse_hn_thread(fetch_json(HN_ALGOLIA_ITEM.format(id=spec["id"])))
        return {"title": title, "items": _slice(items, offset, limit),
                "total": len(items), "credit": None}
    if kind == SOURCE_REDDIT:
        if reddit_fetch is None:
            import reddit_extractor  # local: keeps this module importable alone
            reddit_fetch = reddit_extractor.fetch_thread_json
        try:
            payload = reddit_fetch(spec["url"])
        except ImportListError:
            raise
        except ValueError as e:
            raise ImportListError(str(e), "fetch_failed")
        title, items = parse_reddit_thread(payload)
        return {"title": title, "items": _slice(items, offset, limit),
                "total": len(items), "credit": None}
    if kind == SOURCE_PLAYLIST:
        if ytdlp_playlist is None:
            raise ImportListError("YouTube playlists need the local media tools.", "unavailable")
        payload = ytdlp_playlist(spec["url"], offset + 1, offset + limit)
        title, items, total = parse_ytdlp_flat_playlist(payload)
        # The playlist's own name is the user's folder (Watch later is not).
        named = payload.get("title") if isinstance(payload, dict) else None
        items = [_with_folder(item, named) for item in items]
        return {"title": title, "items": items[:limit], "total": total, "credit": None}
    raise ImportListError("Unsupported list source.", "unsupported")


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------

def build_preview(spec: dict, batch: dict, *, offset: int, limit: int,
                  in_library: Callable[[str], bool], removed: Callable[[str], bool] | None = None,
                  data_root: Path | None = None) -> dict:
    items = []
    already = 0
    left_out = 0
    registry = load_registry(data_root)["items"] if data_root is not None else {}
    captured_ids = {key for key, row in registry.items()
                    if row.get("kind") == "post" and row.get("status") == "captured"}
    captured_keys = {row.get("item_key") for row in registry.values()
                     if row.get("kind") == "post" and row.get("status") == "captured"}
    for it in batch["items"]:
        have = False
        try:
            have = bool(in_library(it["video_id"]))
        except Exception:
            have = False
        if it.get("kind") == "post":
            have = have or it["video_id"] in captured_ids or it["item_key"] in captured_keys
        already += int(have)
        items.append({**it, "in_library": have})
        if not have and removed is not None and removed(it["video_id"]):
            items[-1]["removed"] = True
            left_out += 1
    found = len(items)
    total = batch.get("total")
    end = offset + found
    has_more = (total is not None and end < total) or (total is None and found >= limit)
    kind = batch.get("source", spec["kind"])
    new_count = found - already - left_out
    return {
        "ok": True,
        "source": {
            "kind": kind,
            "label": SOURCE_LABELS[kind],
            "title": batch.get("title") or SOURCE_LABELS[kind],
            "url": spec["url"],
            "credit": batch.get("credit"),
        },
        "offset": offset,
        "limit": limit,
        "total": total,
        "found": found,
        "already": already,
        "removed": left_out,
        "new": new_count,
        "has_more": bool(has_more and found > 0),
        "next_offset": end if (has_more and found > 0) else None,
        "message": preview_message(found, already, left_out, total=total, offset=offset,
                                   noun="post" if kind in (SOURCE_X_BOOKMARKS, SOURCE_REDDIT_SAVED) else "video"),
        "videos": items,
    }


def preview_message(found: int, already: int, removed: int = 0, *, total: int | None = None,
                    offset: int = 0, noun: str = "video") -> str:
    if found == 0:
        return f"Found no {noun}s in this list." if offset == 0 else f"No more {noun}s in this list."
    noun = noun if found == 1 else noun + "s"
    text = f"Found {found} {noun}"
    if total is not None and (total > found or offset):
        text += f" ({offset + 1}-{offset + found} of {total})"
    if already:
        text += f", {already} already in your library"
    if removed:
        text += f", {removed} you removed from your library"
    return text + "."


# ---------------------------------------------------------------------------
# Registry (DATA_ROOT/list-imports.json)
# ---------------------------------------------------------------------------

_registry_lock = threading.Lock()
_cache: dict[str, Any] = {"path": None, "mtime": None, "data": None}


def registry_path(data_root: Path) -> Path:
    return Path(data_root) / "list-imports.json"


def _empty() -> dict:
    return {"version": 1, "items": {}, "imports": []}


def load_registry(data_root: Path) -> dict:
    path = registry_path(data_root)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return _empty()
    if _cache["path"] == str(path) and _cache["mtime"] == mtime and _cache["data"] is not None:
        return _cache["data"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.warning("list import registry unreadable; starting fresh view")
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        return _empty()
    data.setdefault("imports", [])
    _cache.update(path=str(path), mtime=mtime, data=data)
    return data


def _save_registry(data_root: Path, data: dict) -> None:
    path = registry_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    items = data.get("items") or {}
    if len(items) > REGISTRY_ITEM_CAP:
        # Queued posts are the durable work queue: never evict unfinished work,
        # even when the queue alone exceeds the normal history cap.
        queued = {key: row for key, row in items.items()
                  if row.get("kind") == "post" and row.get("status") == "queued"}
        history = sorted(((key, row) for key, row in items.items() if key not in queued),
                         key=lambda kv: kv[1].get("imported_at") or "", reverse=True)
        data["items"] = {**queued, **dict(history[:max(0, REGISTRY_ITEM_CAP - len(queued))])}
    data["imports"] = (data.get("imports") or [])[-200:]
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    _cache.update(path=None, mtime=None, data=None)


def record_import(data_root: Path, preview: dict, queued: list[dict]) -> dict:
    """Remember origins and enqueue posts under the registry lock.

    Post rows are annotated in place with already_queued/in_library so the
    caller's counts also reflect imports or captures since its preview.
    Video rows additionally carry their existing pending_id.
    """
    src = preview["source"]
    now = _now_iso()
    import_id = "imp_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    with _registry_lock:
        data = load_registry(data_root)
        data = json.loads(json.dumps(data))  # never mutate the cached copy
        for row in queued:
            if row.get("kind") == "post":
                # Match stable item keys as well as best-effort library hashes:
                # X can return a different handle; Reddit comments share a post.
                prev = next((entry for key, entry in data["items"].items()
                             if (key == row["video_id"] or entry.get("item_key") == row["item_key"])
                             and entry.get("status") in ("queued", "captured")), {})
                if prev.get("status") in ("queued", "captured"):
                    row["already_queued"] = prev["status"] == "queued"
                    row["in_library"] = prev["status"] == "captured"
                    continue
                row["already_queued"] = False
            prev = data["items"].get(row["video_id"]) or {}
            data["items"][row["video_id"]] = {
                "source": src["kind"],
                "label": src["label"],
                "tag": SOURCE_TAGS[src["kind"]],
                "list_title": src.get("title"),
                "list_url": src.get("url"),
                "note": row.get("note") or prev.get("note") or "",
                "credit": src.get("credit"),
                "title": row.get("title") or "",
                "channel": row.get("channel") or "",
                "quality_score": row.get("quality_score"),
                "pending_id": row.get("pending_id"),
                "import_id": import_id,
                "imported_at": now,
                "applied": bool(prev.get("applied")),
            }
            if row.get("folder"):
                data["items"][row["video_id"]]["folder"] = row["folder"]
            if row.get("kind") == "post":
                data["items"][row["video_id"]].update(
                    kind="post", item_key=row["item_key"], url=row["url"], status="queued",
                    attempts=0, error=None, retry_after=0, captured_video_id=None, applied=False)
        data["imports"].append({
            "id": import_id, "source": src["kind"], "title": src.get("title"),
            "url": src.get("url"), "offset": preview.get("offset"),
            "queued": sum(not row.get("in_library") for row in queued), "at": now,
        })
        _save_registry(data_root, data)
    return {"import_id": import_id, "imported_at": now}


def lookup(data_root: Path, video_id: str) -> dict | None:
    if not video_id:
        return None
    items = load_registry(data_root)["items"]
    item = items.get(video_id) or next(
        (row for row in items.values() if row.get("captured_video_id") == video_id), None)
    return dict(item) if isinstance(item, dict) else None


def public_origin(item: dict | None) -> dict | None:
    """The fields the Library, For You and MCP show for an imported item."""
    if not item:
        return None
    return {
        "source": item.get("source"),
        "label": item.get("label"),
        "list_title": item.get("list_title"),
        "list_url": item.get("list_url"),
        "note": item.get("note") or "",
        "credit": item.get("credit"),
    }


def imported_video_ids(data_root: Path) -> set[str]:
    return {row.get("captured_video_id") or key
            for key, row in load_registry(data_root)["items"].items()}


def apply_on_index(idx, data_root: Path, video_id: str) -> bool:
    """Called after a capture is indexed: tag it with its list source once."""
    item = lookup(data_root, video_id)
    if not item or item.get("applied"):
        return False
    tags = [item.get("tag") or SOURCE_TAGS.get(item.get("source"), "imported")]
    idx.add_tags(video_id, tags, source=TAG_SOURCE)
    with _registry_lock:
        data = json.loads(json.dumps(load_registry(data_root)))
        if video_id in data["items"]:
            data["items"][video_id]["applied"] = True
            _save_registry(data_root, data)
    return True
