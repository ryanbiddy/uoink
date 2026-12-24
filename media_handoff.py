"""Authenticated kept-media handoff contract owned by Uoink."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote

import corpus_contract
import corpus_provider

CONTRACT = "uoink.media.handoff"
VERSION = 1
OPERATION = "resolve"
X_VIDEO_MAX_SECONDS = 10 * 60
_SUPPORTED_MEDIA_TYPES = {
    "video/mp4",
    "video/mpeg",
    "video/quicktime",
    "video/webm",
    "video/x-matroska",
}


class ContractError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        retryable: bool = False,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable


def success(data: dict) -> dict:
    return {
        "ok": True,
        "contract": CONTRACT,
        "version": VERSION,
        "operation": OPERATION,
        "data": data,
    }


def failure(error: ContractError) -> dict:
    return {
        "ok": False,
        "contract": CONTRACT,
        "version": VERSION,
        "operation": OPERATION,
        "error": {
            "code": error.code,
            "message": error.message,
            "retryable": error.retryable,
        },
    }


def _provider_error(error: corpus_contract.ContractError) -> ContractError:
    return ContractError(
        error.code,
        error.message,
        status=error.status,
        retryable=error.retryable,
    )


def _json_object(value) -> dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _unsafe(message: str = "kept media sidecar is nonconformant") -> ContractError:
    return ContractError(
        "provider_nonconformant",
        message,
        status=500,
        retryable=False,
    )


def _safe_sidecar(folder: Path, raw_path) -> Path:
    if not isinstance(raw_path, str) or not raw_path:
        raise _unsafe("corpus sidecar is nonconformant")
    candidate = Path(raw_path)
    try:
        base = folder.resolve(strict=True)
        if candidate.is_symlink():
            raise _unsafe("corpus sidecar is nonconformant")
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(base)
    except ContractError:
        raise
    except (OSError, ValueError) as error:
        raise _unsafe("corpus sidecar is nonconformant") from error
    if not resolved.is_file():
        raise _unsafe("corpus sidecar is nonconformant")
    return resolved


def _relative_media_parts(raw_path: str) -> tuple[str, ...]:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise _unsafe()
    value = raw_path.strip()
    windows = PureWindowsPath(value)
    posix = PurePosixPath(value.replace("\\", "/"))
    if windows.is_absolute() or windows.drive or posix.is_absolute():
        raise _unsafe()
    parts = tuple(posix.parts)
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise _unsafe()
    return parts


def _resolve_media(folder: Path, raw_path: str) -> Path | None:
    parts = _relative_media_parts(raw_path)
    try:
        base = folder.resolve(strict=True)
    except OSError as error:
        raise _unsafe() from error
    candidate = base.joinpath(*parts)
    cursor = base
    for part in parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise _unsafe()
    if not candidate.exists():
        return None
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(base)
    except (OSError, ValueError) as error:
        raise _unsafe() from error
    if not resolved.is_file():
        raise _unsafe()
    return resolved


_UNC_PREFIXES = ("\\\\", "//")
_LOCAL_LONG_PREFIX = re.compile(r"^\\\\\?\\[A-Za-z]:\\")
_WINDOWS_MAX_PATH = 260


def _wire_path(resolved: str, stored: str) -> str:
    """The kept file's path as handed to sibling apps.

    Normally this is the resolved path: a plain local path, or the
    extended-length form of a long local path, which siblings accept.
    Path.resolve() also turns a mapped network drive letter into a UNC path,
    which siblings refuse; then the stored drive-letter path goes instead,
    with the extended-length prefix if it is too long for MAX_PATH. A library
    stored on a UNC share stays UNC. Containment is checked on the resolved
    path in _resolve_media either way.
    """
    if not resolved.startswith(_UNC_PREFIXES) or _LOCAL_LONG_PREFIX.match(resolved):
        return resolved
    if stored.startswith(_UNC_PREFIXES):
        return resolved
    if len(stored) >= _WINDOWS_MAX_PATH:
        return "\\\\?\\" + stored
    return stored


def _hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                size += len(chunk)
                digest.update(chunk)
    except OSError as error:
        raise ContractError(
            "unavailable",
            "kept media is unavailable",
            status=503,
            retryable=True,
        ) from error
    return size, digest.hexdigest()


def _media_source(row: dict):
    raw_corpus_path = row.get("corpus_path")
    if not isinstance(raw_corpus_path, str) or not raw_corpus_path:
        raise _unsafe("corpus item path is nonconformant")
    folder = Path(raw_corpus_path).parent
    sidecar_path = _safe_sidecar(folder, row.get("sidecar_path"))
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise _unsafe("corpus sidecar is nonconformant") from error
    if not isinstance(sidecar, dict):
        raise _unsafe("corpus sidecar is nonconformant")
    metadata = _json_object(row.get("metadata_json"))
    source_url = (
        sidecar.get("url")
        or sidecar.get("source_url")
        or metadata.get("url")
        or metadata.get("source_url")
        or None
    )
    try:
        corpus_contract.validate_source_url(
            source_url, "kept media source_url")
    except corpus_contract.ContractError as error:
        raise _provider_error(error) from error
    schema_version = sidecar.get("schema_version", 1)
    if not isinstance(schema_version, int) or isinstance(schema_version, bool):
        raise _unsafe()
    return folder, sidecar, source_url, schema_version


def resolve(idx, item_id: str) -> dict:
    """Resolve one indexed item's explicitly retained video, without globbing."""
    provider = corpus_provider.UoinkCorpusProvider(idx, Path("."))
    try:
        row = provider._live_row(item_id)
    except corpus_contract.ContractError as error:
        raise _provider_error(error) from error
    folder, sidecar, source_url, schema_version = _media_source(row)
    if row.get("source_type") == "x_thread" and item_id.startswith("x_") and source_url:
        import capture_queue
        import x_extractor

        # Use capture's post selection. TwitterIE keys the video by media ID,
        # so find the live video by post URL and verify its sidecar separately.
        target = x_extractor.video_post_url(_json_object(row.get("metadata_json")), source_url)
        post_id = x_extractor.tweet_id_from_url(target)
        if post_id and (match := capture_queue.saved_match(idx._path.parent, target, video=True)):
            try:
                video = provider._live_row(match["item_id"])
                video_folder, clip, clip_url, version = _media_source(video)
                if (clip.get("video_id") == match["item_id"]
                        and x_extractor.tweet_id_from_url(clip_url) == post_id):
                    return _handoff(item_id, source_url, video_folder, clip, version)
            except corpus_contract.ContractError as error:
                if error.code != "not_found":
                    raise _provider_error(error) from error
            except ContractError as error:
                # A malformed sibling must not break the text save.
                if error.code != "provider_nonconformant":
                    raise
    return _handoff(item_id, source_url, folder, sidecar, schema_version)


def x_video_limit_text(seconds: float) -> str:
    if seconds % 60 == 0:
        minutes = int(seconds // 60)
        return "1 minute" if minutes == 1 else f"{minutes} minutes"
    return "1 second" if seconds == 1 else f"{seconds} seconds"


def _handoff(item_id, source_url, folder, sidecar, schema_version):
    data = {
        "item_ref": f"uoink://item/{quote(str(item_id), safe='')}",
        "state": "not_kept",
        "source_url": source_url,
        "media": None,
        "provenance": {
            "kind": "uoink_sidecar",
            "sidecar_schema_version": schema_version,
            "field": "media_file",
        },
    }
    raw_media = sidecar.get("media_file")
    if raw_media is None:
        limit = sidecar.get("x_video_limit_seconds")
        if sidecar.get("platform") == "twitter" and type(limit) in (int, float) and limit > 0:
            data["message"] = (f"This X video runs longer than {x_video_limit_text(limit)}, "
                               "so Uoink didn't keep the file.")
        return success(data)
    media_path = _resolve_media(folder, raw_media)
    if media_path is None:
        data["state"] = "missing"
        return success(data)
    media_type = mimetypes.guess_type(media_path.name)[0] or ""
    if media_type not in _SUPPORTED_MEDIA_TYPES:
        raise _unsafe("kept media type is unsupported")
    byte_length, sha256 = _hash_file(media_path)
    data["state"] = "available"
    data["media"] = {
        "path": _wire_path(
            str(media_path),
            os.path.abspath(folder.joinpath(*_relative_media_parts(raw_media))),
        ),
        "media_type": media_type,
        "byte_length": byte_length,
        "sha256": sha256,
    }
    return success(data)


def resolve_http(idx, item_id: str) -> tuple[dict, int]:
    try:
        return resolve(idx, item_id), 200
    except ContractError as error:
        return failure(error), error.status
    except Exception:
        unavailable = ContractError(
            "unavailable",
            "kept media is unavailable",
            status=503,
            retryable=True,
        )
        return failure(unavailable), unavailable.status
