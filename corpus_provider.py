"""Uoink's SQLite/filesystem provider for corpus read contract v1."""

from __future__ import annotations

import json
import mimetypes
import os
from pathlib import Path

from uoink_core.storage import checked_path, open_regular
from urllib.parse import quote

import corpus_contract
import corpus_intelligence
import memory_layer

MAX_CONTENT_BYTES = 2 * 1024 * 1024
_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def _json_object(value) -> dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _youtube_handle(metadata: dict) -> str | None:
    for name in ("creator_handle", "author_handle", "channel_handle"):
        value = str(metadata.get(name) or "").strip()
        if value:
            return value if value.startswith("@") else f"@{value}"
    channel_url = str(metadata.get("channel_url") or "")
    if "/@" in channel_url:
        value = channel_url.rsplit("/@", 1)[-1].strip("/").split("/", 1)[0]
        return f"@{value}" if value else None
    return None


class UoinkCorpusProvider:
    def __init__(self, idx, data_root: Path, *,
                 facet_labeler=None, vault_path: str | None = None, output_root=None):
        self.idx = idx
        self.data_root = Path(data_root)
        self.output_root = Path(output_root) if output_root is not None else self.data_root
        self.facet_labeler = facet_labeler or self._default_label
        self.vault_path = vault_path

    @staticmethod
    def _default_label(name: str, value: str) -> str:
        del name
        return str(value or "").replace("_", " ").replace("-", " ").title()

    def _item_ref(self, row: dict, *, search_details=False) -> dict:
        metadata = _json_object(row.get("metadata_json"))
        author = (
            row.get("author")
            or metadata.get("author")
            or row.get("channel")
            or None
        )
        source_url = (
            metadata.get("url")
            or metadata.get("source_url")
            or None
        )
        source_type = str(
            row.get("source_type")
            or metadata.get("source_type")
            or "unknown"
        )
        platform = str(
            row.get("platform")
            or metadata.get("platform")
            or source_type
        )
        duration = (
            metadata.get("duration_seconds")
            or metadata.get("duration")
        )
        return {
            "id": str(row.get("video_id") or ""),
            **({key: row[key] for key in ("passage", "source_id", "passage_id", "span", "timestamp_seconds", "passage_verified", "citation_reason") if key in row} if search_details else {}),
            "title": str(row.get("title") or ""),
            "author": str(author) if author else None,
            "source_type": source_type,
            "platform": platform,
            "source_url": str(source_url) if source_url else None,
            "captured_at": (
                str(row.get("yoinked_at"))
                if row.get("yoinked_at") else None
            ),
            "duration_seconds": _number(duration),
            "credit": {
                "creator": str(author) if author else None,
                "handle": _youtube_handle(metadata),
                "source_url": str(source_url) if source_url else None,
            },
            "facets": {
                "topic": row.get("topic"),
                "hook_type": row.get("hook_type"),
                "format": row.get("format"),
                "performance_tier": row.get("performance_tier"),
                "length_bucket": row.get("length_bucket"),
            },
            "preview": self._thumbnail_descriptor(row),
        }

    def search(self, request: corpus_contract.SearchRequest) -> dict:
        import podcasts
        try:
            result = self.idx.search_mode(
                request.q, mode=request.mode, match=request.match,
                filters={key: getattr(request, key) for key in (
                    "channel", "topic", "hook_type", "platform", "source_type", "author", "date_from", "date_to")},
                limit=request.limit,
                offset=request.offset,
                passages=request.search_details,
            )
            corpus_total = self.idx.count_corpus()
        except Exception as error:
            raise corpus_contract.ContractError(
                "unavailable",
                "corpus search is unavailable",
                status=503,
                retryable=True,
            ) from error
        total = int(result.get("total") or 0)
        if total:
            state = "matches"
        elif corpus_total:
            state = "no_matches"
        else:
            state = "empty_corpus"
        items = [
            self._item_ref(dict(row), search_details=request.search_details and bool(request.q))
            for row in podcasts.repair_corpus_titles(
                self.idx, result.get("results") or [], data_root=self.data_root)
        ]
        # Existing v1 readers (including Writer) require the original exact keys.
        if request.search_details:
            from library_lookup import add_search_completeness
            add_search_completeness(self.idx, items, key="id")
        return {
            "items": items,
            **({key: result[key] for key in ("search_mode", "requested_mode", "fallback_reason") if key in result} if request.search_details else {}),
            "page": {
                "state": state,
                "total": total,
                "corpus_total": int(corpus_total),
                "limit": request.limit,
                "offset": request.offset,
            },
        }

    def assemble(self, request: corpus_contract.AssemblyRequest) -> dict:
        return corpus_intelligence.assemble(
            self.idx,
            request,
            data_root=self.data_root,
        )

    def _live_row(self, item_id: str) -> dict:
        item_id = str(item_id or "").strip()
        if not item_id or len(item_id) > 200:
            raise corpus_contract.ContractError(
                "invalid_request", "item id is invalid")
        try:
            row = self.idx.get_yoink(item_id)
        except Exception as error:
            raise corpus_contract.ContractError(
                "unavailable",
                "corpus item lookup is unavailable",
                status=503,
                retryable=True,
            ) from error
        if not row or row.get("deleted_at"):
            raise corpus_contract.ContractError(
                "not_found", "corpus item not found", status=404)
        import podcasts
        return podcasts.repair_corpus_titles(self.idx, [dict(row)], data_root=self.data_root)[0]

    def _content(self, row: dict) -> dict:
        raw_path = row.get("corpus_path")
        path = Path(raw_path) if raw_path else None
        if path is None:
            return {
                "available": False,
                "media_type": "text/markdown",
                "text": "",
                "byte_length": 0,
                "truncated": False,
            }
        try:
            with open_regular(self.output_root, path, binary=True) as source:
                size = os.fstat(source.fileno()).st_size
                data = source.read(MAX_CONTENT_BYTES)
        except OSError:
            return {
                "available": False,
                "media_type": "text/markdown",
                "text": "",
                "byte_length": 0,
                "truncated": False,
            }
        truncated = size > MAX_CONTENT_BYTES
        return {
            "available": True,
            "media_type": "text/markdown",
            "text": data[:MAX_CONTENT_BYTES].decode(
                "utf-8", errors="replace"),
            "byte_length": size,
            "truncated": truncated,
        }

    def _safe_file(self, folder: Path, raw_path) -> Path | None:
        if not raw_path or not isinstance(raw_path, (str, Path)):
            return None
        try:
            checked_path(self.output_root, folder)
            candidate = Path(raw_path)
            if not candidate.is_absolute():
                candidate = folder / candidate
            checked_path(self.output_root, candidate)
            candidate.relative_to(folder)
        except (OSError, ValueError):
            return None
        return candidate if candidate.is_file() else None

    def _thumbnail_descriptor(self, row: dict) -> dict | None:
        raw_corpus = row.get("corpus_path")
        if not raw_corpus:
            return None
        path = self._safe_file(Path(raw_corpus).parent, "thumbnail.jpg")
        if path is None:
            return None
        media_type = mimetypes.guess_type(path.name)[0] or ""
        if media_type not in _IMAGE_MIMES:
            return None
        item_id = quote(str(row.get("video_id") or ""), safe="")
        return {
            "id": "thumbnail",
            "kind": "image",
            "role": "thumbnail",
            "media_type": media_type,
            "label": "thumbnail",
            "byte_length": path.stat().st_size,
            "href": (
                f"/api/corpus/v1/items/{item_id}/attachments/thumbnail"
            ),
        }

    def _attachment_records(self, row: dict) -> list[tuple[dict, Path]]:
        raw_corpus = row.get("corpus_path")
        if not raw_corpus:
            return []
        folder = Path(raw_corpus).parent
        sidecar = {}
        raw_sidecar = row.get("sidecar_path")
        sidecar_path = self._safe_file(folder, raw_sidecar)
        if sidecar_path:
            try:
                with open_regular(self.output_root, sidecar_path) as source:
                    sidecar = _json_object(source.read())
            except OSError:
                sidecar = {}
        candidates: list[tuple[str, str, str, object]] = [
            ("thumbnail", "image", "thumbnail", "thumbnail.jpg"),
            (
                "primary",
                "image",
                "primary",
                sidecar.get("image_filename") or sidecar.get("image"),
            ),
            (
                "capture-screenshot",
                "image",
                "screenshot",
                sidecar.get("screenshot_path"),
            ),
        ]
        for index, shot in enumerate(sidecar.get("screenshots") or []):
            raw = shot.get("path") if isinstance(shot, dict) else shot
            candidates.append((
                f"screenshot-{index}",
                "image",
                "screenshot",
                raw,
            ))
        seen: set[str] = set()
        records: list[tuple[dict, Path]] = []
        item_id = quote(str(row.get("video_id") or ""), safe="")
        for attachment_id, kind, role, raw in candidates:
            path = self._safe_file(folder, raw)
            if path is None:
                continue
            key = str(path).casefold()
            if key in seen:
                continue
            seen.add(key)
            media_type = mimetypes.guess_type(path.name)[0] or ""
            if media_type not in _IMAGE_MIMES:
                continue
            descriptor = {
                "id": attachment_id,
                "kind": kind,
                "role": role,
                "media_type": media_type,
                "label": path.stem.replace("_", " ").replace("-", " "),
                "byte_length": path.stat().st_size,
                "href": (
                    f"/api/corpus/v1/items/{item_id}/attachments/"
                    f"{quote(attachment_id, safe='')}"
                ),
            }
            records.append((descriptor, path))
        return records

    def get(self, item_id: str) -> dict:
        row = self._live_row(item_id)
        return {
            "item": self._item_ref(row),
            "content": self._content(row),
            "attachments": [
                descriptor
                for descriptor, _path in self._attachment_records(row)
            ],
        }

    def attachment(self, item_id: str, attachment_id: str) -> tuple[Path, str]:
        row = self._live_row(item_id)
        for descriptor, path in self._attachment_records(row):
            if descriptor["id"] == attachment_id:
                return path, descriptor["media_type"]
        raise corpus_contract.ContractError(
            "not_found", "corpus attachment not found", status=404)

    def facets(self) -> dict:
        try:
            raw = self.idx.corpus_facets()
        except Exception as error:
            raise corpus_contract.ContractError(
                "unavailable",
                "corpus facets are unavailable",
                status=503,
                retryable=True,
            ) from error
        labelled = {}
        for name in corpus_contract.FACET_NAMES:
            labelled[name] = [
                {
                    "value": str(item["value"]),
                    "label": str(
                        self.facet_labeler(name, item["value"])),
                    "count": int(item["count"]),
                }
                for item in raw.get(name, [])
            ]
        bounds = raw.get("date_bounds") or {}
        return {
            "facets": labelled,
            "date_bounds": {
                "min": bounds.get("min"),
                "max": bounds.get("max"),
            },
        }

    def taste(self) -> dict:
        try:
            result = memory_layer.read_taste(
                self.idx,
                self.data_root,
                vault_path=self.vault_path,
            )
            raw_anchors = memory_layer.get_taste_anchors(self.idx)
        except Exception as error:
            raise corpus_contract.ContractError(
                "unavailable",
                "corpus taste is unavailable",
                status=503,
                retryable=True,
            ) from error
        if not result.get("ok"):
            raise corpus_contract.ContractError(
                "unavailable",
                "corpus taste is unavailable",
                status=503,
                retryable=True,
            )

        def anchor_items(name: str) -> list[dict]:
            out = []
            for item in raw_anchors.get(name) or []:
                if isinstance(item, dict):
                    item_id = str(
                        item.get("video_id") or item.get("id") or "")
                    title = str(item.get("title") or item_id)
                else:
                    item_id = str(item)
                    title = item_id
                if item_id:
                    out.append({"id": item_id, "title": title})
            return out

        admired = []
        for item in raw_anchors.get("admired_channels") or []:
            if isinstance(item, dict):
                value = str(item.get("name") or item.get("id") or "")
            else:
                value = str(item)
            if value:
                admired.append(value)
        return {
            "markdown": str(result.get("content") or ""),
            "anchors": {
                "best": anchor_items("best"),
                "worst": anchor_items("worst"),
                "admired_channels": admired,
            },
        }
