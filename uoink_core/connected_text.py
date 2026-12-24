"""Build an allow-listed text document from an indexed capture.

The transfer protocol carries no local paths. Media requests are resolved from
the index again and may only read a recognized, single-link capture file.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import stat
from pathlib import Path

import library_lookup
import library_pack
import transcript_review
from library_resources import LibraryReader
from uoink_core import storage

MAX_DOCUMENT = 8 * 1024 * 1024
BLOCK = 256 * 1024
MEDIA_LIMIT = 2 * 1024**3
_KEY = re.compile(r"[0-9a-f]{32}")
_ITEM = re.compile(r"[a-zA-Z0-9._:-]{1,200}")
_SHOT = re.compile(r"(?:chunk_\d{3,6}_)?shot_\d{4,8}\.jpg")
_TYPE = {"jpg": "image/jpeg", "png": "image/png", "mp4": "video/mp4", "webm": "video/webm",
         "m4a": "audio/mp4", "mp3": "audio/mpeg", "ogg": "audio/ogg", "mkv": "video/x-matroska"}


class LinkError(ValueError):
    def __init__(self, message="Invalid connected library request.", code="invalid_request"):
        self.code = code
        super().__init__(message)


def require(ok, message="Invalid connected library request.", code="invalid_request"):
    if not ok:
        raise LinkError(message, code)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def valid_id(key):
    return isinstance(key, str) and _ITEM.fullmatch(key) and key not in (".", "..")


def device_id(key):
    return isinstance(key, str) and _KEY.fullmatch(key) is not None


def _text(value, limit):
    return isinstance(value, str) and len(value) <= limit and not re.search(r"[\0\ud800-\udfff]", value)


def valid_time(number):
    return type(number) in (int, float) and 0 <= number <= 10**8 and math.isfinite(number)


def validate_document(doc):
    require(isinstance(doc, dict) and set(doc) == {
        "title", "channel", "kind", "saved", "url", "completeness", "missing",
        "body", "cues", "comments", "media"})
    for key, limit in (("title", 500), ("channel", 300), ("kind", 48), ("saved", 80), ("body", MAX_DOCUMENT)):
        require(_text(doc[key], limit))
    require(doc["url"] is None or (_text(doc["url"], 4096) and library_pack._public_link(doc["url"]) == doc["url"]))
    require(doc["completeness"] in ("complete", "partial", "empty", "unknown"))
    require(isinstance(doc["missing"], list) and len(doc["missing"]) <= 12 and
            all(_text(t, 50) for t in doc["missing"]))
    for field, bound in (("cues", 80000), ("comments", 20000), ("media", 2000)):
        require(isinstance(doc[field], list) and len(doc[field]) <= bound)
    for cue in doc["cues"]:
        require(isinstance(cue, dict) and set(cue) == {"start", "end", "text"} and
                valid_time(cue["start"]) and valid_time(cue["end"]) and cue["end"] >= cue["start"] and
                _text(cue["text"], 250000))
    for comment in doc["comments"]:
        require(isinstance(comment, dict) and set(comment) == {"id", "text", "parent"} and
                _text(comment["text"], 50000) and all(
                    value is None or _text(value, 160) for value in (comment["id"], comment["parent"])))
    for medium in doc["media"]:
        require(isinstance(medium, dict) and set(medium) == {"key", "label", "mime", "size"} and
                device_id(medium["key"]) and _text(medium["label"], 64) and
                medium["mime"] in _TYPE.values() and type(medium["size"]) is int and
                0 < medium["size"] <= MEDIA_LIMIT)
    require(len(encode(doc).encode()) <= MAX_DOCUMENT, "This item exceeds the 8 MiB text limit.", "item_limit")


def _inside(roots, path):
    if not path.is_absolute():
        return None
    for root in roots:
        try:
            if path != root and (path.is_relative_to(root) or path.is_relative_to(root.resolve())):
                return root, storage.checked_path(root, path)
        except (OSError, ValueError):
            continue
    return None


def _stamp(roots, path):
    inside = _inside(roots, path)
    if not inside:
        return None
    try:
        st = inside[1].lstat()
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not storage._redirected(st):
            return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    return None


def signature(row, roots):
    # The signature never leaves this machine. The caption coverage fact is
    # read out of it: storing that fact alone is not a new save to publish.
    stamps = [_stamp(roots, Path(row.get(k) or "")) for k in ("corpus_path", "sidecar_path")]
    if "metadata_json" in row:
        row = dict(row, metadata_json=transcript_review.without_coverage_fact(row["metadata_json"]))
    return hashlib.sha256(encode([row, stamps]).encode()).hexdigest()


def media_files(row, roots):
    loc = _inside(roots, Path(row.get("corpus_path") or ""))
    if not loc or loc[1].parent == loc[0]:
        return {}
    root, source = loc
    folder = source.parent
    if not _stamp((root,), source):
        return {}
    candidates = [(folder / "thumbnail.jpg", "Thumbnail"), (folder / "highlights.jpg", "Highlights")]
    for filename in ("video.mp4", "video.webm", "video.mkv", "audio.m4a", "audio.mp3", "audio.ogg"):
        candidates.append((folder / filename, "Video" if filename.startswith("video") else "Audio"))
    shots = folder / "screenshots"
    try:
        with storage.pinned_directory(root, shots) as directory:
            for name in sorted(os.listdir(directory)):
                if _SHOT.fullmatch(name):
                    candidates.append((shots / name, "Screenshot " + name[:-4].rsplit("_", 1)[-1]))
                    if len(candidates) >= 2000:
                        break
    except OSError:
        pass
    files = {}
    for path, label in candidates:
        stamp = _stamp((root,), path)
        if stamp and 0 < stamp[2] <= MEDIA_LIMIT:
            key = hashlib.sha256(encode([row.get("video_id"), str(path.relative_to(folder)), stamp]).encode()).hexdigest()[:32]
            files[key] = (root, path, {"key": key, "size": stamp[2],
                                      "mime": _TYPE[path.suffix[1:]], "label": label})
    return files


def media_chunk(row, roots, key, offset):
    require(device_id(key) and type(offset) is int and 0 <= offset < MEDIA_LIMIT)
    try:
        root, path, info = media_files(row, roots)[key]
        require(offset < info["size"])
        with storage.open_regular(root, path, binary=True) as stream:
            st = os.fstat(stream.fileno())
            require(st.st_size == info["size"])
            stream.seek(offset)
            raw = stream.read(min(BLOCK, info["size"] - offset))
            require(raw and len(raw) == min(BLOCK, info["size"] - offset))
        return dict(info, offset=offset, data=base64.b64encode(raw).decode("ascii"))
    except (KeyError, OSError):
        raise LinkError("That media file is no longer available.", "media_unavailable") from None


def document(row, roots, reader: LibraryReader, media):
    row = dict(row, item_id=row["video_id"], source_type=row.get("source_type") or "video")
    budget = [0]
    url, side, error = library_pack._source(row, roots, budget)
    if url and len(url) > 4096:
        url = None
    def display(field, limit):
        return reader._redact(str(row.get(field) or ""), row)[0][:limit]

    # Documents keep their verdict from before caption coverage: what peers
    # receive and how the connected library picks between copies are unchanged.
    facts = library_lookup.item_completeness(row, coverage=False)
    cues = []
    def add(_position, cue, text, _speaker, _link):
        cues.append(dict(start=cue["start"], end=cue["end"], text=text))
    try:
        body = library_pack._content(row, roots, reader, budget, url, side, error, add_cue=add)
    except library_pack.PackError as exc:
        if exc.code != "empty_text":
            raise
        body = ""
        facts = {"completeness": "empty", "missing": ["text"]}
    item = {"source_url": url}
    comments = [dict(id=c["comment_id"], text=c["text"], parent=c["parent_id"])
                for c in library_pack._comment_records(row, item, side, reader)]
    doc = dict(title=display("title", 500), channel=display("channel", 300),
               saved=display("yoinked_at", 80), kind=row["source_type"], url=url,
               body="" if cues else body, cues=cues, comments=comments, media=media, **facts)
    validate_document(doc)
    return doc
