"""Quick notes / musings capture -- a note is a first-class uoink.

First item-model extension toward the context layer (handoff/
CONTEXT-LAYER-VISION-2026-07-08.md, build sequence item 1). A note is the
user's own text (markdown), authored by them, landing in the same corpus as
everything else: the same platform / source-type / author / topic taxonomy
v3.5.0 shipped, queryable over MCP and via search with no special-casing.

This module owns the pure note logic:
- validate the {text, title?} the user jots,
- derive a title from the first line when none is given,
- persist it as a yoink row plus a readable corpus folder under the
  configured output root (NOT %LOCALAPPDATA%).

Transport (the POST /notes route + token gate) is owned by server.py. Topic
classification is injected by the caller (server._classify_topic) so this
module stays standalone and unit-testable. Persist reuses the same index
machinery every capture uses (idx.upsert_yoink + a corpus/sidecar pair), so a
note reads back through /recent, /memory/search, /library/facets, and the MCP
tools exactly like a page, video, or thread.

Voice DNA applies to every user-visible string here.
"""
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from uoink_core.storage import _atomic_write_text, valid_local_name

# The taxonomy helpers (platform + source-type vocabulary) live in
# page_extractor so every source agrees on one set of tags. A note is
# source_type='note' on platform='note'.
from page_extractor import PLATFORM_NOTE

log = logging.getLogger("uoink.notes")

# Source-type tag persisted on the yoink row. Parallels 'page', 'x_article',
# 'reddit_thread', 'episode', 'video'.
SOURCE_TYPE = "note"
PLATFORM = PLATFORM_NOTE
EXTRACTION_ENGINE = "note"

# The default "who" when the corpus has no user identity configured. A note is
# authored by the person who wrote it; until an identity setting exists, that
# is plainly "You". The caller may override with an explicit author.
DEFAULT_AUTHOR = "You"

# A note with no real text is a no-op, not a junk uoink. Below one non-blank
# character we fail honestly.
MIN_TEXT_CHARS = 1
# Hard cap so a runaway paste can't blow up the row / FTS entry.
MAX_TEXT_CHARS = 200_000
from provenance import MAX_TITLE_CHARS, clamp_title, well_formed  # one shared title limit (300)

_SLUG_STRIP_RE = re.compile(r"[^a-z0-9]+")
# Leading markdown heading / quote / list markers to strip when deriving a
# title from the first line.
_LEAD_MARKER_RE = re.compile(r"^\s*(?:#{1,6}\s+|>\s+|[-*+]\s+|\d+\.\s+)")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z")


def _slugify(value: str, *, max_len: int = 40) -> str:
    """Lowercase, ASCII-ish, hyphen-joined slug for a readable folder name.
    Empty / all-punctuation input returns ''."""
    text = _SLUG_STRIP_RE.sub("-", str(value or "").lower()).strip("-")
    return text[:max_len].strip("-")


def derive_title(text: str) -> str:
    """Title from the note body: the first non-blank line, stripped of any
    leading markdown marker (# heading, > quote, - list), trimmed to a sane
    length. Falls back to 'Untitled note' when there is no usable line."""
    for raw_line in (text or "").splitlines():
        line = _LEAD_MARKER_RE.sub("", raw_line).strip()
        if line:
            return clamp_title(line)
    return "Untitled note"


def build_note(text: str, title: str | None = None,
               author: str | None = None) -> dict:
    """Validate a jotted note and shape it for persist_note.

    Returns {ok: True, ...} with a stable id + readable slug, or
    {ok: False, code, error} when the text is empty (nothing gets saved).
    """
    text, title, author = well_formed([text, title, author])
    body = (text or "").strip()
    if len(body) < MIN_TEXT_CHARS:
        return {"ok": False, "code": "empty",
                "error": "A note needs some text. Nothing was saved."}
    if len(body) > MAX_TEXT_CHARS:
        body = body[:MAX_TEXT_CHARS]

    clean_title = (title or "").strip()
    clean_title = clamp_title(clean_title)
    if not clean_title:
        clean_title = derive_title(body)

    who = (author or "").strip() or DEFAULT_AUTHOR

    note_uuid = uuid.uuid4().hex
    video_id = f"note_{note_uuid[:11]}"
    slug = f"{_slugify(clean_title) or 'note'}-{note_uuid[:8]}"

    return {
        "ok": True,
        "video_id": video_id,
        "slug": slug,
        "title": clean_title,
        "author": who,
        "markdown": body,
        "yoinked_at": _now_iso(),
    }


def saved_text(idx, item_id: str, *, storage_root) -> str | None:
    """The user's text alone, without the export title, date or attribution."""
    from uoink_core.storage import read_checked_json
    row = idx.get_yoink(item_id) if idx else None
    if not row or row.get("source_type") != SOURCE_TYPE or row.get("deleted_at"):
        return None
    try:
        data = read_checked_json(storage_root, Path(row["sidecar_path"]))
        return data["note"] if isinstance(data, dict) and isinstance(data.get("note"), str) else None
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        return None


def compute_note_health(sidecar: dict) -> dict:
    """Check actual note text; type tags and fixture markers are not content."""
    def has_text(value):
        return isinstance(value, str) and bool(value.strip())

    present = any(has_text(sidecar.get(key)) for key in
                  ("note", "text", "markdown", "body", "transcript"))
    transcript = sidecar.get("transcript")
    if isinstance(transcript, list):
        present = present or any(isinstance(segment, dict) and
                                 has_text(segment.get("text"))
                                 for segment in transcript)
    return {
        "transcript": "ok" if present else "missing",
        "screenshots": "skipped",
        "comments": "skipped",
        "hook": "skipped",
        "comment_intelligence": "skipped",
    }


def persist_note(idx, note: dict, *, data_root: Path | None = None,
                 subfolder: str = "Notes",
                 topic_classifier=None) -> str | None:
    """Persist a built note as a yoink row + a readable corpus folder.

    Mirrors page_extractor.persist_page_yoink: writes <data_root>/Notes/<slug>/
    <slug>.md (title + body) and a <slug>.json sidecar, then upserts the row so
    it surfaces in /recent, /memory/search, /library/facets, and MCP with no
    special-casing. The corpus file is named after the folder slug so the
    disk-walk fallback (_resolve_corpus_path / MCP _iter_yoink_folders) finds it
    too, not just the index. Returns the video_id, or None if the note is
    invalid or the upsert fails.
    """
    if not isinstance(note, dict) or not note.get("ok"):
        return None

    video_id = note["video_id"]
    slug = note.get("slug")
    if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9-]{1,40}-[0-9a-f]{8}", slug):
        return None
    if not valid_local_name(subfolder):
        return None
    title = note["title"]
    author = note["author"]
    md = note["markdown"]
    yoinked_at = note.get("yoinked_at") or _now_iso()

    # Classify a topic over the note text so notes join the topic facet instead
    # of piling into Uncategorized. The caller injects the classifier so this
    # module stays standalone; a classify failure never blocks the save.
    # A short jot does not provide enough context for a reliable topic.
    topic = None
    if topic_classifier is not None and len(re.findall(r"\b\w+\b", md or "")) >= 12:
        try:
            topic = topic_classifier({
                "title": title or "",
                "description": (md or "")[:2000],
                "channel": author or "",
            }) or None
        except Exception as e:  # defensive: never block a save on classify
            log.warning("persist_note topic classify failed: %s", e)
            topic = None

    health = compute_note_health({"note": md})
    corpus_path = None
    sidecar_path = None
    if data_root is not None:
        root = os.path.normpath(Path(data_root).absolute() / subfolder)
        full = os.path.normpath(os.path.join(root, slug))
        if not full.startswith(root + os.sep):
            return None
        folder = Path(full)
        corpus_path = folder / f"{folder.name}.md"
        sidecar_path = folder / f"{folder.name}.json"
        _atomic_write_text(corpus_path, f"# {title}\n\n" + (md or ""), root=data_root)
        _atomic_write_text(sidecar_path, json.dumps({
            "schema_version": 2,
            "source_type": SOURCE_TYPE,
            "platform": PLATFORM,
            "author": author,
            "title": title,
            "note": md,
            "extraction_engine": EXTRACTION_ENGINE,
            "yoinked_at": yoinked_at,
            "extracted_at": yoinked_at,
            "health": health,
        }, indent=2, ensure_ascii=False), root=data_root)

    metadata_json = json.dumps({
        "author": author,
        "platform": PLATFORM,
        "source_type": SOURCE_TYPE,
        "note": True,
    }, ensure_ascii=False)

    try:
        idx.upsert_yoink({
            "video_id": video_id,
            "slug": slug,
            # `channel` stays populated for every path that still reads it
            # (search, the channel/author picker): the note's author.
            "channel": author,
            "platform": PLATFORM,
            "author": author,
            "title": title[:240] if title else None,
            "topic": topic,
            "yoinked_at": yoinked_at,
            "corpus_path": str(corpus_path) if corpus_path else None,
            "sidecar_path": str(sidecar_path) if sidecar_path else None,
            "health_score_json": json.dumps(health, ensure_ascii=False),
            "metadata_json": metadata_json,
            "source_type": SOURCE_TYPE,
        }, content=md[:65000])
    except Exception as e:
        log.warning("persist_note upsert failed: %s", e)
        return None
    return video_id
