"""Opt-in CPU retrieval, with no work or optional dependency imports at import time.

Construct LocalSearch with the helper's resolved DATA_ROOT and its existing Index.
Only the derived database and opt-in model state are written here. The helper
owns its lifecycle; search_service supplies shared mode selection and ranking.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import struct
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cached_property
from itertools import islice
from pathlib import Path
from typing import NamedTuple
from urllib.request import Request, urlopen

MODEL_REVISION = "5090578d9565bb06545b4552f76e6bc2c93e4a66"
MODEL_ID = "embeddinggemma-300m-onnx-q8-v1"
MODEL_BASE = f"https://huggingface.co/onnx-community/embeddinggemma-300m-ONNX/resolve/{MODEL_REVISION}/"
MODEL_FILES = (
    ("onnx/model_quantized.onnx", 567874, "172efde319fe1542dc41f31be6154910b05b78f7a861c265c4600eec906bd6d8"),
    ("onnx/model_quantized.onnx_data", 308890624, "705626e28e4c23c82ade34566b4197d97f534c12275fa406dfb71e9937d388c0"),
    ("tokenizer.json", 20323312, "4dda02faaf32bc91031dc8c88457ac272b00c1016cc679757d1c441b248b9c47"),
)
DOWNLOAD_BYTES = sum(size for _, size, _ in MODEL_FILES)
TERMS_VERSION = "gemma-2026-04-01"
POLICY_VERSION = "gemma-prohibited-use-2024-02-21"
DIMENSIONS = 768
BATCH_SIZE = 8
MAX_THREADS = 2
QUERY_PREFIX = "task: search result | query: "
QUERY_WAIT_SECONDS = 5  # Longest a search waits for warm-up or a model load before "not ready".
FILTERS = frozenset({"channel", "topic", "hook_type", "platform", "source_type", "author", "date_from", "date_to"})
_CACHE_VERSION = "clips-or-windows-v1:" + MODEL_REVISION


class TermsRequired(ValueError):
    """Explicit acceptance of the current terms is required."""


class IntegrityError(ValueError):
    """Pinned model bytes did not match."""


class SearchUnavailable(RuntimeError):
    """The transport may fall back to keyword search."""


class _Paused(Exception):
    pass


def verified(path: Path, size: int, checksum: str) -> bool:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
            return False
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == checksum
    except OSError:
        return False


def _atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class ModelManager:
    """One installation's persistent model and dated consent record.

    No paths default to the production profile. Downloads restart a failed file
    and reuse already verified files. The caller must serialize manager writes
    (LocalSearch does so), and must never record acceptance on a user's behalf.
    """

    def __init__(self, data_root):
        self.root = Path(data_root).resolve()
        self.directory = self.root / "models" / MODEL_ID
        self.terms_path = self.root / "embeddinggemma-terms.json"

    def _check_paths(self):
        for path in (self.terms_path, self.terms_path.with_name(self.terms_path.name + ".part"),
                     self.directory, self.directory / "onnx"):
            if path.resolve() != path:
                raise ValueError("Model paths must stay inside the active data root")

    def acceptance(self):
        try:
            self._check_paths()
            if self.terms_path.is_symlink():
                return None
            record = json.loads(self.terms_path.read_text(encoding="utf-8"))
            stamp = datetime.fromisoformat(record["accepted_at"])
            if (record.get("terms_version") == TERMS_VERSION
                    and record.get("policy_version") == POLICY_VERSION
                    and record.get("accepted") is True and stamp.utcoffset() is not None):
                return record
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        return None

    def accept_terms(self, *, accepted: bool, terms_version: str):
        if accepted is not True or terms_version != TERMS_VERSION:
            raise TermsRequired("Accept the current Gemma terms and use policy first")
        self._check_paths()
        record = {"accepted": True, "terms_version": TERMS_VERSION,
                  "policy_version": POLICY_VERSION,
                  "accepted_at": datetime.now(timezone.utc).isoformat()}
        _atomic_json(self.terms_path, record)
        return record

    def require_terms(self):
        if self.acceptance() is None:
            raise TermsRequired("Accept the current Gemma terms and use policy first")

    def present(self):
        return all((self.directory / name).is_file() for name, _, _ in MODEL_FILES)

    def verify(self):
        self.require_terms()
        self._check_paths()
        for name, size, checksum in MODEL_FILES:
            if not verified(self.directory / name, size, checksum):
                raise IntegrityError("Model size or SHA-256 mismatch: " + name)

    def download(self, *, progress=lambda phase, received: None, checkpoint=lambda: None):
        # Enforced here, not just in a route or UI checkbox.
        self.require_terms()
        self._check_paths()
        received = 0
        for name, size, checksum in MODEL_FILES:
            checkpoint()
            target = self.directory / name
            if target.resolve() != target or target.with_name(target.name + ".part").is_symlink():
                raise ValueError("Model file must not be a symlink")
            progress("verifying", received)
            if verified(target, size, checksum):
                received += size
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".part")
            try:
                progress("downloading", received)
                request = Request(MODEL_BASE + name, headers={"User-Agent": "Uoink-local-search/1"})
                with urlopen(request, timeout=30) as response, temporary.open("wb") as out:
                    count = 0
                    while chunk := response.read(1024 * 1024):
                        checkpoint()
                        count += len(chunk)
                        if count > size:
                            raise IntegrityError("Model download exceeded pinned size: " + name)
                        out.write(chunk)
                        progress("downloading", received + count)
                    out.flush()
                    os.fsync(out.fileno())
                progress("verifying", received + count)
                if not verified(temporary, size, checksum):
                    raise IntegrityError("Model size or SHA-256 mismatch: " + name)
                checkpoint()
                temporary.replace(target)
                received += size
            finally:
                temporary.unlink(missing_ok=True)
        progress("verifying", received)
        self.verify()

    def remove(self):
        # Only this fixed child can be removed, never an arbitrary supplied path.
        self._check_paths()
        parent = self.root / "models"
        if parent.resolve() != parent or self.directory.resolve().parent != parent:
            raise ValueError("Model path must stay inside the active data root")
        if self.directory.is_symlink():
            raise ValueError("Model directory must not be a symlink")
        if self.directory.exists():
            shutil.rmtree(self.directory)
        self.terms_path.unlink(missing_ok=True)


class EmbeddingGemma:
    """Verified local tokenizer and ONNX graph, CPU only, bounded batches/threads."""

    def __init__(self, manager: ModelManager, *, threads=MAX_THREADS, batch_size=BATCH_SIZE):
        manager.verify()
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.batch_size = max(1, min(BATCH_SIZE, int(batch_size)))
        self.tokenizer = Tokenizer.from_file(str(manager.directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=2048)
        self.tokenizer.enable_padding(pad_id=0, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, min(MAX_THREADS, int(threads)))
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.add_session_config_entry("session.inter_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(manager.directory / "onnx/model_quantized.onnx"),
                                           sess_options=options, providers=["CPUExecutionProvider"])
        self.lock = threading.Lock()

    def embed(self, texts, *, wait=True):
        texts = list(texts)
        if not texts:
            return self.np.empty((0, DIMENSIONS), dtype="float32")
        if not self.lock.acquire(blocking=wait):
            raise SearchUnavailable("The search model is busy; use keyword search")
        try:
            batches = []
            for start in range(0, len(texts), self.batch_size):
                # Serial encoding avoids the tokenizers global Rayon worker pool.
                batch = [self.tokenizer.encode(text) for text in texts[start:start + self.batch_size]]
                width = max(len(item.ids) for item in batch)
                inputs = {"input_ids": self.np.asarray([
                    item.ids + [0] * (width - len(item.ids)) for item in batch], dtype="int64"),
                    "attention_mask": self.np.asarray([
                        item.attention_mask + [0] * (width - len(item.ids)) for item in batch], dtype="int64")}
                output = self.session.run(["sentence_embedding"], inputs)[0]
                if output.shape != (len(batch), DIMENSIONS) or not self.np.isfinite(output).all():
                    raise ValueError("Invalid embedding output")
                norms = self.np.linalg.norm(output, axis=1, keepdims=True)
                if (norms <= 1e-12).any():
                    raise ValueError("Zero embedding output")
                batches.append((output / norms).astype("float32"))
            return self.np.vstack(batches)
        finally:
            self.lock.release()


@dataclass(frozen=True)
class Passage:
    passage_id: str
    text: str
    span: dict
    timestamp_seconds: float | None = None


@dataclass(frozen=True)
class Source:
    source_id: str
    title: str
    content: str
    passages: tuple[Passage, ...]

    @cached_property
    def fingerprint(self):
        # Includes all content and citation coordinates, even if a clip is reused.
        # Preserve the cache format without recursively copying every span.
        value = {"source_id": self.source_id, "title": self.title, "content": self.content,
                 "passages": [{"passage_id": p.passage_id, "text": p.text, "span": p.span,
                               "timestamp_seconds": p.timestamp_seconds} for p in self.passages]}
        payload = json.dumps([_CACHE_VERSION, value], sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def word_passages(text):
    """230 words / 40 overlap, with exact half-open character and word spans."""
    from uoink_core.search_service import corpus_body_ranges
    ranges = corpus_body_ranges(text)
    pattern = re.compile(r"\S+")
    result = []
    offset = previous = 0
    if ranges is None:
        ranges = [(0, len(text))]
    for lo, hi in ranges:
        offset += sum(1 for _ in pattern.finditer(text, previous, lo))
        words = list(pattern.finditer(text, lo, hi))
        for start in range(0, len(words), 190):
            end = min(start + 230, len(words))
            first, last = words[start].start(), words[end - 1].end()
            result.append(Passage(f"text:{offset + start}", text[first:last],
                                  {"kind": "text", "char_start": first, "char_end": last,
                                   "word_start": offset + start, "word_end": offset + end}))
            if end == len(words):
                break
        previous = hi
        offset += len(words)
    return tuple(result)


class IndexSources:
    """Read current Index snapshots; never opens captures or writes the main DB."""

    def __init__(self, index):
        self.index = index
        self._source_cache = (None, ())  # Publish the stamp and immutable sources together.
        self._cache_lock = threading.RLock()
        self._refresh_worker = None

    def snapshot(self, *, source_id=None, source_ids=None, filters=None, source_types=None, _db=None, wait=True):
        stamp = self.index.source_stamp()
        if not wait:
            cache_stamp, cached_sources = self._source_cache
            if stamp != cache_stamp:
                if self._cache_lock.acquire(blocking=False):
                    try:
                        if self._refresh_worker is None or not self._refresh_worker.is_alive():
                            self._refresh_worker = threading.Thread(target=self._refresh, name="search-source-snapshot", daemon=True)
                            self._refresh_worker.start()
                    finally:
                        self._cache_lock.release()
                raise SearchUnavailable("Source snapshot is refreshing; use keyword search")
            if not (source_id or source_ids is not None or source_types or filters):
                return list(cached_sources)
            with self.index.detached_snapshot() as db:
                return self._snapshot(source_id=source_id, source_ids=source_ids, filters=filters,
                                      source_types=source_types, _db=db, stamp=stamp, cached_sources=cached_sources)
        if _db is not None:
            return self._snapshot(source_id=source_id, source_ids=source_ids, filters=filters, source_types=source_types,
                                  _db=_db, stamp=stamp, cache=False)
        with self._cache_lock:
            with self.index.detached_snapshot() as db:
                return self._snapshot(source_id=source_id, source_ids=source_ids, filters=filters, source_types=source_types,
                                      _db=db, stamp=stamp)

    def _refresh(self):
        try:
            documents = self.snapshot()
            # Fingerprints are lazy. Populate them on this worker too.
            for document in documents:
                document.fingerprint
        except Exception:
            # Keep the previous stamp. The next request retries and continues
            # to use keyword results if storage remains unavailable.
            pass

    def _snapshot(self, *, source_id=None, source_ids=None, filters=None, source_types=None, _db, stamp, cache=True, cached_sources=None):
        from contextlib import nullcontext
        filters = dict(filters or {})
        if filters.keys() - FILTERS:
            raise ValueError("Unknown embedding search filter")
        clauses, params = ["y.deleted_at IS NULL"], []
        if source_id is not None:
            clauses.append("y.video_id = ?")
            params.append(source_id)
        if source_ids is not None:
            clauses.append("y.video_id IN (" + ",".join("?" for _ in source_ids) + ")")
            params.extend(source_ids)
        if source_types:
            clauses.append("COALESCE(NULLIF(y.source_type, ''), 'video') IN ("
                           + ",".join("?" for _ in source_types) + ")")
            params.extend(source_types)
        from index import _register_shelf_filter, capture_time_sql, facet_filter
        if filters.get("topic"):
            # The shelf filter is a SQL function; register it on this connection too.
            _register_shelf_filter(_db)
        for key in sorted(FILTERS - {"date_from", "date_to"}):
            if filters.get(key):
                clauses.append(facet_filter(key))
                params.append(filters[key])
        # Same local-day bounds as the keyword search.
        if filters.get("date_from"):
            datetime.strptime(filters["date_from"], "%Y-%m-%d")
            clauses.append(f"{capture_time_sql('y.yoinked_at')} >= ?")
            params.append(filters["date_from"])
        if filters.get("date_to"):
            end = datetime.strptime(filters["date_to"], "%Y-%m-%d") + timedelta(days=1)
            clauses.append(f"{capture_time_sql('y.yoinked_at')} < ?")
            params.append(end.strftime("%Y-%m-%d"))
        sources = []
        with (nullcontext(_db) if _db is not None else self.index.read_snapshot()) as db:
            # Every source write uses this connection; data_version also detects
            # commits from another process. Reuse immutable passages only while
            # both stamps match. No source text is copied to another database.
            full = not source_id and source_ids is None and not any(filters.values()) and not source_types
            cache_stamp, sources_at_stamp = self._source_cache
            if cached_sources is None and cache and stamp == cache_stamp:
                cached_sources = sources_at_stamp
            if cached_sources is not None:
                if full:
                    return list(cached_sources)
                eligible = {row[0] for row in db.execute(
                    "SELECT y.video_id FROM yoinks y WHERE " + " AND ".join(clauses), params)}
                return [source for source in cached_sources if source.source_id in eligible]
            rows = db.execute("SELECT y.video_id, y.title "
                              "FROM yoinks y "
                              "WHERE " + " AND ".join(clauses) + " ORDER BY y.video_id", params).fetchall()
            # video_id is UNINDEXED in FTS5. Read it once, then join in memory.
            eligible = {row["video_id"] for row in rows}
            contents = {row["video_id"]: row["content"] or "" for row in db.execute(
                "SELECT video_id, content FROM yoinks_fts") if row["video_id"] in eligible}
            for row in rows:
                identity, title = row["video_id"], row["title"] or ""
                content = contents.get(identity, "")
                clips = db.execute("SELECT clip_id, seq, start, end, text, media_revision "
                                   "FROM clips WHERE video_id=? ORDER BY seq, clip_id", (identity,)).fetchall()
                passages = tuple(Passage(f"clip:{clip['clip_id']}", clip["text"],
                                         {"kind": "clip", "clip_id": clip["clip_id"], "seq": clip["seq"],
                                          "start": clip["start"], "end": clip["end"],
                                          "media_revision": clip["media_revision"]}, clip["start"])
                                 for clip in clips if clip["text"].strip())
                if not passages:
                    citations = db.execute(
                        "SELECT kind, seq, text, timestamp_start, timestamp_end FROM citations "
                        "WHERE video_id=? AND kind != 'screenshot' ORDER BY kind, seq", (identity,)).fetchall()
                    passages = tuple(Passage(f"citation:{c['kind']}:{c['seq']}", c["text"],
                                             {"kind": "citation", "citation_kind": c["kind"], "seq": c["seq"],
                                              "start": c["timestamp_start"], "end": c["timestamp_end"]},
                                             c["timestamp_start"])
                                     for c in citations if (c["text"] or "").strip())
                sources.append(Source(identity, title, content, passages or word_passages(content or title)))
            if full and cache:
                for source in sources:
                    source.fingerprint
                self._source_cache = stamp, tuple(sources)
        return sources


class SearchHit(NamedTuple):
    source_id: str
    passage_id: str
    span: dict
    timestamp_seconds: float | None
    score: float
    fingerprint: str | None = None


def _unit_vector(vector):
    values = [float(value) for value in vector]
    if len(values) != DIMENSIONS or not all(math.isfinite(value) for value in values):
        raise ValueError("Invalid embedding vector")
    norm = math.sqrt(math.fsum(value * value for value in values))
    if norm <= 1e-12:
        raise ValueError("Zero embedding vector")
    return [value / norm for value in values]


class VectorStore:
    """Disposable SQLite cache. Each connection closes before returning."""

    def __init__(self, path):
        self.path = Path(path)
        self._cache = None

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("CREATE TABLE IF NOT EXISTS sources (source_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS vectors (source_id TEXT NOT NULL, passage_id TEXT NOT NULL, "
                       "fingerprint TEXT NOT NULL, span TEXT NOT NULL, timestamp_seconds REAL, vector BLOB NOT NULL, "
                       "PRIMARY KEY(source_id, passage_id), FOREIGN KEY(source_id) REFERENCES sources(source_id) ON DELETE CASCADE)")
            return db
        except BaseException:
            db.close()
            raise

    def fingerprints(self):
        if not self.path.exists():
            return {}
        with closing(self._connect()) as db:
            return dict(db.execute("SELECT source_id, fingerprint FROM sources"))

    def invalidate(self, live, *, only=None):
        if not self.path.exists():
            return
        with closing(self._connect()) as db, db:
            for identity, fingerprint in db.execute("SELECT source_id, fingerprint FROM sources").fetchall():
                if (only is None or identity == only) and live.get(identity) != fingerprint:
                    db.execute("DELETE FROM sources WHERE source_id=?", (identity,))

    def replace(self, source, vectors):
        if len(vectors) != len(source.passages):
            raise ValueError("Passage and embedding counts differ")
        fingerprint = source.fingerprint
        rows = [(source.source_id, p.passage_id, fingerprint, json.dumps(p.span, sort_keys=True),
                 p.timestamp_seconds, struct.pack("<768f", *_unit_vector(v)))
                for p, v in zip(source.passages, vectors)]
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM sources WHERE source_id=?", (source.source_id,))
            db.execute("INSERT INTO sources VALUES (?, ?)", (source.source_id, fingerprint))
            db.executemany("INSERT INTO vectors VALUES (?, ?, ?, ?, ?, ?)", rows)

    def _stamp(self):
        return tuple((p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None
                     for p in (self.path, self.path.with_name(self.path.name + "-wal")))

    def refresh(self):
        """Build on the indexing worker, then publish one complete snapshot."""
        stamp = self._stamp()
        if self._cache is not None and self._cache[0] == stamp:
            return
        stored = []
        if self.path.exists():
            with closing(self._connect()) as db:
                stored = db.execute("SELECT * FROM vectors ORDER BY source_id, passage_id").fetchall()
        # Inference already depends on numpy. Fake/stdlib-only callers retain
        # the scalar path. einsum avoids an unbounded BLAS thread pool.
        try:
            import numpy as np
        except ImportError:
            np = None
        if np is not None:
            matrix = (np.vstack([np.frombuffer(row[5], dtype="<f4") for row in stored])
                      if stored else np.empty((0, DIMENSIONS), dtype="float32"))
            if matrix.shape != (len(stored), DIMENSIONS) or not np.isfinite(matrix).all():
                raise ValueError("Invalid stored embedding")
        else:
            matrix = [struct.unpack("<768f", row[5]) for row in stored]
            if any(not math.isfinite(value) for vector in matrix for value in vector):
                raise ValueError("Invalid stored embedding")
        if stamp == self._stamp():
            self._cache = stamp, [row[:5] for row in stored], matrix, np

    def cached(self):
        cache = self._cache
        if cache is None or cache[0] != self._stamp():
            raise SearchUnavailable("Vector snapshot is refreshing; use keyword search")
        return cache

    def search(self, vector, live, limit, *, clips_only=False, allow_span=None):
        _, rows, matrix, np = self.cached()
        query = _unit_vector(vector)
        best = {}
        if np is not None:
            scores = np.einsum("ij,j->i", matrix, np.asarray(query), dtype="float64", optimize=False)
        else:
            scores = (math.fsum(a * b for a, b in zip(query, values)) for values in matrix)
        candidates = zip(rows, scores)
        if allow_span is not None:
            # Check only the highest scoring sources needed to fill this page.
            # Grouping first would lose a source whose best hit is a sponsor.
            candidates = sorted(candidates, key=lambda pair: (-pair[1], pair[0][0], pair[0][1]))
        for row, score in candidates:
            identity, passage, fingerprint, span, timestamp = row
            if live.get(identity) != fingerprint or (clips_only and not passage.startswith("clip:")):
                continue
            key = (identity, passage) if clips_only else identity
            if key not in best or score > best[key].score:
                coords = json.loads(span)
                if allow_span is not None and not allow_span(identity, coords, passage):
                    continue
                best[key] = SearchHit(identity, passage, coords, timestamp, float(score), fingerprint)
                if allow_span is not None and len(best) >= limit:
                    break
        return sorted(best.values(), key=lambda hit: (-hit.score, hit.source_id, hit.passage_id))[:limit]

    def remove(self):
        self._cache = None
        for suffix in ("", "-wal", "-shm", "-journal"):
            self.path.with_name(self.path.name + suffix).unlink(missing_ok=True)


def rrf_merge(keyword_ranked, embedding_ranked, k=60, depth=100):
    """Return (source_id, RRF score) pairs, one vote per source per input list.

    Inputs may contain IDs, SearchHits, tuples beginning with an ID, or mappings
    with source_id/video_id. Ranks start at 1. Depth cuts input rows before
    deduplication. Exact ties retain first encounter order, keyword list first.
    """
    if not isinstance(k, int) or k < 0 or not isinstance(depth, int) or depth < 0:
        raise ValueError("k and depth must be nonnegative integers")
    scores = {}
    for ranking in (keyword_ranked, embedding_ranked):
        seen = set()
        for rank, item in enumerate(islice(ranking, depth), 1):
            identity = (item.get("source_id", item.get("video_id")) if isinstance(item, dict)
                        else item[0] if isinstance(item, (tuple, list)) else item)
            if identity is None:
                raise ValueError("Ranked result has no source id")
            if identity not in seen:
                scores[identity] = scores.get(identity, 0.0) + 1.0 / (k + rank)
                seen.add(identity)
    return sorted(scores.items(), key=lambda item: -item[1])


class LocalSearch:
    """One helper-owned instance. Mutations schedule one cooperative worker.

    start() scans for changes without downloading. download() explicitly fetches
    the model, then indexes. pause() stops at a batch boundary; start() resumes.
    restore() makes saved vectors searchable after a restart without loading the
    model. update_source(id) queues an incremental upsert or deletion. remove()
    waits for work to stop, unloads the model, and deletes model, consent and
    vectors. close() stops work at shutdown without saving a pause. The model
    loads on first use and is released after UOINK_MODEL_IDLE_SECONDS idle.
    """

    def __init__(self, data_root, index, *, model_factory=EmbeddingGemma):
        self.root = Path(data_root).resolve()
        main_path = Path(index._path).resolve()
        if main_path.parent != self.root:
            raise ValueError("Pass the active index's data root")
        self.manager = ModelManager(self.root)
        self.enabled = self.enabled_at(self.root)
        self.sources = IndexSources(index)
        self.store = VectorStore(self.root / "search-vectors.db")
        if (self.store.path.resolve() != self.store.path or self.store.path == main_path
                or (self.store.path.exists() and main_path.exists()
                    and self.store.path.samefile(main_path))):
            raise ValueError("Vector database must be separate from the main index")
        self.model_factory = model_factory
        self._model = None
        try:
            self._idle_seconds = max(1, min(86400, int(os.environ.get("UOINK_MODEL_IDLE_SECONDS", 300))))
        except ValueError:
            self._idle_seconds = 300
        # _model, _users, _last_use and the idle timer belong to _model_lock.
        # It is held only to swap references and adjust the timer, never through
        # inference, so an idle release cannot make a search look busy.
        self._model_lock = threading.Condition()
        self._loading = False
        self._load_error = None  # A background load's failure, raised to the next search.
        self._verify_reload = False
        self._users = 0
        self._idle_timer = None
        self._idle_generation = 0
        self._last_use = 0.0
        # _verified, _owed and _closed belong to _state_lock. _verified is set
        # only after manager.verify(). Download, pause and removal clear it.
        # An idle eviction also requires a fresh hash before the next load.
        self._verified = False
        # File identity when they were last hashed. A load hashes again if it differs.
        self._verified_stamp = None
        self._owed = False
        self._closed = False
        self._state_lock = threading.RLock()
        self._control = threading.RLock()
        self._activity = threading.RLock()
        self._query_lock = threading.Lock()
        self._stop = threading.Event()
        self._worker = None
        self._warm_ready = threading.Event()
        self._warm_ready.set()
        self._pending = set()
        self._full = self._download = self._warm = False
        self._paused = self.settings_at(self.root).get("paused") is True
        self._state = "not_installed"
        self._error = ""
        self._done = self._total = self._received = 0
        self._retry_at = 0.0
        self._retry_delay = 1.0

    @classmethod
    def enabled_at(cls, root):
        return cls.settings_at(root).get("enabled") is True

    @staticmethod
    def settings_at(root):
        path = Path(root) / "search-settings.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8")) if not path.is_symlink() else {}
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}

    def _enable(self, enabled):
        path = self.root / "search-settings.json"
        if path.is_symlink() or path.with_name(path.name + ".part").is_symlink():
            raise ValueError("Search settings must not be a symlink")
        _atomic_json(path, {"enabled": enabled, "paused": self._paused if enabled else False})
        with self._state_lock:
            self.enabled = enabled

    def _set(self, phase, **values):
        with self._state_lock:
            self._state = phase
            if phase == "error":
                self._verified = False
            for name, value in values.items():
                setattr(self, "_" + name, value)

    def status(self):
        def disk_bytes(paths):
            total = 0
            for path in paths:
                try:
                    if path.is_file():
                        total += path.stat().st_size
                except FileNotFoundError:
                    pass  # A download replace or remove can run during polling.
            return total

        model_bytes = disk_bytes(self.manager.directory.rglob("*"))
        vector_bytes = disk_bytes(self.root.glob("search-vectors.db*"))
        acceptance = self.manager.acceptance()
        with self._state_lock:
            return {"state": self._state, "enabled": self.enabled,
                    "warming": not self._warm_ready.is_set() and not self._closed,
                    "message": self._error, "paused": self._paused,
                    "done": self._done, "total": self._total, "bytes": self._received,
                    "download_bytes": DOWNLOAD_BYTES, "terms_version": TERMS_VERSION,
                    "acceptance": acceptance, "model": MODEL_ID,
                    "model_bytes": model_bytes, "vector_bytes": vector_bytes,
                    "disk_bytes": model_bytes + vector_bytes}

    def retry_ready(self):
        with self._state_lock:
            return self._state == "retrying" and time.monotonic() >= self._retry_at

    progress = status

    def accept_terms(self, *, accepted, terms_version):
        with self._control:
            record = self.manager.accept_terms(accepted=accepted, terms_version=terms_version)
            self._set("not_installed", error="")
            return record

    def _require_terms(self):
        try:
            self.manager.require_terms()
        except TermsRequired:
            self._set("terms_needed")
            raise

    def _launch(self):
        # Caller owns _state_lock. Publishing None on exit uses the same lock,
        # so a capture arriving as a worker exits cannot be lost.
        if self._worker is None and not self._closed:
            self._worker = threading.Thread(target=self._run, name="embeddinggemma-index", daemon=True)
            self._worker.start()

    def start(self, *, download=False):
        with self._control:
            self._require_terms()
            with self._state_lock:
                if self._closed:
                    return False
                self._paused = False
            self._enable(True)
            if not download and not self.manager.present():
                self._set("not_installed")
                return False
            with self._state_lock:
                self._stop.clear()
                self._paused = False
                self._full = True
                self._owed = False
                self._download = self._download or download
                if download:
                    # A download replaces the files. A pending restore warm-up
                    # would first verify the old ones and stop on damaged files.
                    self._warm = False
                    self._warm_ready.set()
                self._error = ""
                self._retry_at = 0.0
                self._retry_delay = 1.0
                if self._worker is None:
                    self._state = "downloading" if download else "verifying"
                self._launch()
            return True

    def download(self):
        return self.start(download=True)

    def restore(self):
        """Make saved vectors searchable after a restart without loading the model.

        The first query verifies the files and opens the saved vectors.
        Sources that still need embedding wait for the first search or library
        change, so startup never runs inference.
        """
        if not self.enabled or self._paused or self._closed:
            return False
        if not self.manager.acceptance() or not self.manager.present():
            return False
        with self._state_lock:
            if not self.enabled or self._paused or self._closed or self._worker is not None:
                return False
            self._stop.clear()
            self._warm_ready.clear()
            self._warm = True
            self._state = "ready"
            return True

    def update_source(self, source_id):
        # Capture callbacks must not wait for pause/remove to join an inference
        # worker. They only enqueue; the worker verifies model and consent.
        if not self.enabled or self._closed:
            return False
        present = self.manager.present()
        with self._state_lock:
            if not self.enabled or self._closed:
                return False
            self._pending.add(str(source_id))
            if not self._paused and not self._stop.is_set() and self._state != "error" and present:
                if self._owed:
                    # Sources skipped at startup are indexed on first use.
                    self._full, self._owed = True, False
                self._state = "indexing"
                self._launch()
            return True

    def wait(self, timeout=None):
        with self._state_lock:
            worker = self._worker
        if worker is not None:
            worker.join(30 if timeout is None else timeout)
            return not worker.is_alive()
        return True

    def pause(self, *, timeout=30):
        with self._control:
            with self._state_lock:
                self._paused = True
                self._warm = False
                self._warm_ready.set()
                self._verified = False
                self._stop.set()
            self._enable(self.enabled)
            return self._quiesce(timeout)

    def close(self, *, timeout=5):
        """Stop work for helper shutdown. The saved pause choice stays as the user left it."""
        with self._control:
            with self._state_lock:
                self._closed = True
                self._warm = False
                self._warm_ready.set()
                self._stop.set()
            return self._quiesce(timeout)

    def _quiesce(self, timeout):
        # Caller set _stop. Once the worker is gone, wait out any search that
        # passed its checks, then drop the model and its idle timer.
        with self._model_lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
                self._idle_generation += 1
        timeout = 30 if timeout is None else timeout
        deadline = time.monotonic() + timeout
        if not self.wait(timeout):
            return False
        with self._model_lock:
            if not self._model_lock.wait_for(lambda: not self._users, max(0, deadline - time.monotonic())):
                return False
        self._drop_model()
        return True

    def rebuild(self):
        with self._control:
            if not self.pause():
                raise SearchUnavailable("Wait for the current model batch to stop")
            with self._activity:
                self.store.remove()
            return self.start()

    def remove(self):
        with self._control:
            self._enable(False)
            if not self.pause():
                raise SearchUnavailable("Wait for the model operation to stop, then remove again")
            with self._activity:
                with self._state_lock:
                    self._verified = False
                self._drop_model()
                self.manager.remove()
                self.store.remove()
            with self._state_lock:
                self._pending.clear()
                self._full = self._download = self._paused = self._warm = self._owed = False
                self._set("not_installed", error="", done=0, total=0, received=0)

    def _checkpoint(self):
        if self._stop.is_set():
            raise _Paused()

    def _download_progress(self, phase, received):
        self._set(phase, received=received)

    def _schedule_release_locked(self, delay):
        # Caller holds _model_lock. A generation number retires older timers.
        self._idle_generation += 1
        timer = threading.Timer(delay, self._release_idle_model, args=(self._idle_generation,))
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _release_idle_model(self, generation):
        with self._model_lock:
            if generation != self._idle_generation or self._idle_timer is None:
                return  # Cancelled or replaced.
            self._idle_timer = None
            if self._model is None or self._users:
                return  # The current user schedules a new timer when it finishes.
            remaining = self._last_use + self._idle_seconds - time.monotonic()
            if remaining > 0:
                self._schedule_release_locked(remaining)
                return
            model, self._model = self._model, None
            self._verify_reload = True
        del model  # Free the session outside the lock.

    def _drop_model(self):
        """Release the model now and cancel its idle timer (pause, remove, close, download)."""
        with self._state_lock:
            self._verified = False
        with self._model_lock:
            timer, self._idle_timer = self._idle_timer, None
            self._idle_generation += 1
            model, self._model = self._model, None
            # Resume may verify saved vectors and leave the session unloaded
            # until a much later query. Check the files again at that load.
            self._verify_reload = True
            self._load_error = None
        if timer is not None:
            timer.cancel()
        del model

    def _check_embed_state(self):
        with self._state_lock:
            worker = self._worker is threading.current_thread()
            if worker:
                self._checkpoint()
            if (not self.enabled or not self._verified or self._paused or self._closed
                    or (self._download and not worker)
                    or self._state not in ("ready", "indexing", "retrying")):
                raise SearchUnavailable("Semantic search is unavailable")

    def _model_stamp(self):
        stamp = []
        for name, _, _ in MODEL_FILES:
            try:
                info = (self.manager.directory / name).stat(follow_symlinks=False)
                stamp.append((info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino))
            except OSError:
                stamp.append(None)
        return tuple(stamp)

    def _verify_files(self):
        # Stat first: a change during hashing leaves a stale stamp, so the next load hashes again.
        stamp = self._model_stamp()
        self.manager.verify()
        return stamp

    def _load(self, verify_reload):
        """Hash the files if they changed since their last hash, then create a session."""
        with self._state_lock:
            verified_stamp = self._verified_stamp
        try:
            if verify_reload or self._model_stamp() != verified_stamp:
                stamp = self._verify_files()
                with self._state_lock:
                    self._verified_stamp = stamp
            self._check_embed_state()
            model = self.model_factory(self.manager)
            self._check_embed_state()
            return model
        except IntegrityError as exc:
            self._set("error", error=str(exc))
            raise SearchUnavailable(str(exc)) from exc

    def _finish_load_locked(self, model, error=None):
        # Caller holds _model_lock and set _loading for this load.
        if model is not None:
            self._model = model
            self._verify_reload = False
        self._load_error = error
        self._loading = False
        self._model_lock.notify_all()

    def _release_locked(self):
        # Caller holds _model_lock and owns one reservation.
        self._users -= 1
        self._last_use = time.monotonic()
        if self._stop.is_set():
            self._model = None
        elif self._model is not None and self._idle_timer is None:
            self._schedule_release_locked(self._idle_seconds)
        self._model_lock.notify_all()

    def _background_load(self, verify_reload):
        model = error = None
        try:
            model = self._load(verify_reload)
        except Exception as exc:
            error = exc
        with self._model_lock:
            self._finish_load_locked(model, error)
            self._release_locked()

    def _embed(self, texts, *, wait=True, warm_deadline=None):
        # Reserve the session under the condition. Loads perform disk I/O outside
        # it, and pause/download drain reservations before replacing files.
        with self._model_lock:
            self._check_embed_state()
            if warm_deadline is None and self._model is None:
                warm_deadline = time.monotonic() + QUERY_WAIT_SECONDS
            if not wait and self._model is None and not self._loading:
                if self._load_error is not None:
                    # The last background load failed after its search gave up.
                    error, self._load_error = self._load_error, None
                    raise error
                # A search never loads on its own thread. When its time runs
                # out it answers not ready, and the load serves the next search.
                self._loading = True
                self._users += 1
                try:
                    threading.Thread(target=self._background_load, args=(self._verify_reload,),
                                     name="embeddinggemma-load", daemon=True).start()
                except Exception:
                    self._finish_load_locked(None)
                    self._release_locked()
                    raise
            if self._loading and not self._model_lock.wait_for(
                    lambda: not self._loading, max(0, warm_deadline - time.monotonic())):
                raise SearchUnavailable("Start local search before querying")
            if not wait and self._model is None:
                error, self._load_error = self._load_error, None
                raise error or SearchUnavailable("Start local search before querying")
            self._check_embed_state()
            model = self._model
            loading = model is None
            self._loading = loading
            self._users += 1
            verify_reload = self._verify_reload
        try:
            if loading:
                # Background work (indexing) may wait for its own load.
                loaded = None
                try:
                    model = loaded = self._load(verify_reload)
                finally:
                    with self._model_lock:
                        self._finish_load_locked(loaded)
                        loading = False
            timeout = max(0, warm_deadline - time.monotonic()) if warm_deadline is not None else 0
            if not self._activity.acquire(timeout=-1 if wait else timeout):
                raise SearchUnavailable("The search model is busy; use keyword search")
            try:
                self._check_embed_state()
                return model.embed(texts, wait=wait)
            finally:
                self._activity.release()
        finally:
            with self._model_lock:
                self._release_locked()

    def _sync(self, identities, *, embed=True):
        documents = self.sources.snapshot() if identities is None else self.sources.snapshot(source_ids=sorted(identities))
        live = {doc.source_id: doc.fingerprint for doc in documents}
        if identities is None:
            self.store.invalidate(live)
        else:
            for identity in identities:
                self.store.invalidate(live, only=identity)
        existing = self.store.fingerprints()
        with self.sources.index.detached_snapshot() as db:
            total = db.execute("SELECT COUNT(*) FROM yoinks WHERE deleted_at IS NULL").fetchone()[0]
        if not embed:
            # Open persisted vectors first. Missing documents can be indexed
            # after the worker has served the first query.
            current = sum(existing.get(doc.source_id) == doc.fingerprint for doc in documents)
            self._set("indexing", done=min(current, total), total=total)
            self.store.refresh()
            return current < len(documents)
        completed = len(existing) if identities is not None else 0
        self._set("indexing", done=min(completed, total), total=total)
        for done, doc in enumerate(documents, 1):
            self._checkpoint()
            if existing.get(doc.source_id) != doc.fingerprint:
                vectors = []
                for offset in range(0, len(doc.passages), BATCH_SIZE):
                    self._checkpoint()
                    texts = [f"title: {doc.title or 'none'} | text: {p.text}"
                             for p in doc.passages[offset:offset + BATCH_SIZE]]
                    vectors.extend(self._embed(texts))
                self._checkpoint()
                # A capture can change while inference runs. Never publish it
                # under an obsolete fingerprint or resurrect a deleted source.
                current = self.sources.snapshot(source_id=doc.source_id)
                if current and current[0].fingerprint == doc.fingerprint:
                    self.store.replace(doc, vectors)
                    self.store.refresh()
                    if identities is not None and doc.source_id not in existing:
                        completed += 1
                else:
                    with self._state_lock:
                        self._pending.add(doc.source_id)
            self._set("indexing", done=min(done if identities is None else completed, total))
        # Refresh and fingerprint on this worker after a write. Queries use
        # keyword fallback until a current immutable snapshot is available.
        if identities is not None:
            self.sources.snapshot()
        # Also load persisted vectors at startup and publish deletions when
        # this batch had no replacement to trigger a rebuild.
        self.store.refresh()
        return False

    def _run(self):
        try:
            while True:
                with self._state_lock:
                    warm = self._warm
                    if warm:
                        full, download, identities = True, False, set()
                        self._warm = False
                    else:
                        full, download, identities = self._full, self._download, self._pending
                        self._full = self._download = False
                        self._pending = set()
                    if download:
                        # Before any file changes: no search may start inference.
                        self._state = "downloading"
                        self._verified = False
                    verified = self._verified
                self._checkpoint()
                if download:
                    with self._model_lock:
                        if not self._model_lock.wait_for(lambda: not self._users, timeout=30):
                            raise SearchUnavailable("Wait for the current model batch to stop")
                    self._drop_model()
                    self.manager.download(progress=self._download_progress, checkpoint=self._checkpoint)
                if not verified:
                    self._set("verifying")
                    stamp = self._verify_files()
                    with self._state_lock:
                        self._checkpoint()
                        self._verified = True
                        self._verified_stamp = stamp
                owed = self._sync(None if full else identities, embed=not warm)
                with self._state_lock:
                    if warm:
                        self._warm_ready.set()
                        if owed and self._pending:
                            self._full = True
                        else:
                            self._owed = owed
                    if not (self._pending or self._full or self._download):
                        self._set("ready")
                        self._worker = None
                        return
        except _Paused:
            pass
        except Exception as exc:
            message = (str(exc) if isinstance(exc, (TermsRequired, IntegrityError))
                       else "Local search failed. Retry setup or rebuild the derived index.")
            self._set("error", error=message)
        finally:
            with self._state_lock:
                # A new worker can have started after the ready transition.
                if self._worker is threading.current_thread():
                    self._warm_ready.set()
                    self._worker = None

    def query_with_timeout(self, work, timeout):
        """Bound the caller's wait; at most one unfinished query per engine."""
        deadline = time.monotonic() + timeout
        with self._model_lock:
            warming = self._loading or not self._warm_ready.is_set()
        admission = min(5, max(0, deadline - time.monotonic())) if warming else 0
        if timeout <= 0 or not self._query_lock.acquire(timeout=admission):
            raise SearchUnavailable("Semantic search is busy or out of time. Keyword search still works.")
        done = threading.Event()
        result, errors = [], []

        def run():
            try:
                result.append(work())
            except Exception as exc:
                errors.append(exc)
            finally:
                self._query_lock.release()
                done.set()

        worker = threading.Thread(target=run, name="search-semantic-query", daemon=True)
        try:
            worker.start()
        except Exception:
            self._query_lock.release()
            raise
        if not done.wait(max(0, deadline - time.monotonic())):
            raise SearchUnavailable("Semantic search ran out of time. Keyword search still works.")
        if errors:
            raise errors[0]
        return result[0]

    def source_vectors(self, source_ids=None):
        """Mean stored passage vector per saved source, for shelf routing.
        Uses only the published snapshot and never runs the model. Empty when
        the snapshot is not ready."""
        try:
            _, rows, matrix, np = self.store.cached()
        except SearchUnavailable:
            return {}
        wanted = None if source_ids is None else set(source_ids)
        groups = {}
        for position, row in enumerate(rows):
            if wanted is None or row[0] in wanted:
                groups.setdefault(row[0], []).append(position)
        out = {}
        for identity, positions in groups.items():
            if np is not None:
                values = matrix[positions].mean(axis=0).tolist()
            else:
                values = [math.fsum(column) / len(positions) for column in zip(*(matrix[i] for i in positions))]
            try:
                out[identity] = _unit_vector(values)
            except ValueError:
                continue
        return out

    def document_vector(self, title, text):
        """Embed one new save the way the indexer embeds a passage, without
        waiting: raises SearchUnavailable when the model is busy or off."""
        if self._model is None:
            raise SearchUnavailable("Start local search before routing by meaning")
        if not self._activity.acquire(blocking=False):
            raise SearchUnavailable("The search model is busy")
        try:
            words = str(text or "").split()[:230]
            return self._model.embed([f"title: {title or 'none'} | text: {' '.join(words)}"], wait=False)[0]
        finally:
            self._activity.release()

    def embedding_search(self, query, limit=100, filters=None, *, source_id=None,
                         source_types=None, clips_only=False, skip_sponsors=False):
        if not isinstance(skip_sponsors, bool):
            raise ValueError("skip_sponsors must be true or false")
        if not isinstance(query, str):
            raise TypeError("query must be text")
        filters = dict(filters or {})
        if filters.keys() - FILTERS:
            raise ValueError("Unknown embedding search filter")
        for key in ("date_from", "date_to"):
            if filters.get(key):
                datetime.strptime(filters[key], "%Y-%m-%d")
        limit = max(0, min(100, int(limit)))
        if not query.strip() or not limit:
            return []
        self._require_terms()
        with self._state_lock:
            warming = not self._warm_ready.is_set() and not self._paused and not self._closed
            if warming:
                self._launch()
        warm_deadline = time.monotonic() + QUERY_WAIT_SECONDS if warming else None
        if warming and not self._warm_ready.wait(timeout=QUERY_WAIT_SECONDS):
            raise SearchUnavailable("Start local search before querying")
        try:
            with self._state_lock:
                if self._paused or self._closed:
                    raise SearchUnavailable("Semantic search is paused")
                if (not self.enabled or not self._verified or self._download
                        or self._state not in ("ready", "indexing", "retrying")):
                    raise SearchUnavailable("Start local search before querying")
                owed = self._owed
            # Cache rebuilds and database invalidation belong to the worker.
            self.store.cached()
            documents = self.sources.snapshot(wait=False)
            live = {doc.source_id: doc.fingerprint for doc in documents}
            eligible = ({doc.source_id: doc.fingerprint for doc in self.sources.snapshot(
                filters=filters, source_id=source_id, source_types=source_types, wait=False)}
                if any(filters.values()) or source_id or source_types else live)
            vector = self._embed([QUERY_PREFIX + query], wait=False, warm_deadline=warm_deadline)[0]
            if skip_sponsors:
                from uoink_core.sponsor_reads import semantic_filter
                hits = self.store.search(vector, eligible, limit, clips_only=clips_only,
                                         allow_span=semantic_filter(self.sources.index, documents))
            else:
                hits = self.store.search(vector, eligible, limit, clips_only=clips_only)
            # Recheck after inference so edits/deletes during the query cannot
            # escape through a vector read from the earlier snapshot.
            current = {doc.source_id: doc.fingerprint for doc in self.sources.snapshot(filters=filters, wait=False)}
            with self._state_lock:
                self._retry_at = 0.0
                self._retry_delay = 1.0
                if self._state == "retrying":
                    self._set("ready", error="")
                if (owed and self._owed and self._worker is None and not self._paused
                        and not self._closed and not self._stop.is_set()):
                    # Sources skipped at startup are indexed after this first use.
                    self._owed, self._full = False, True
                    self._state = "indexing"
                    self._launch()
            return [hit for hit in hits if current.get(hit.source_id) == eligible.get(hit.source_id)]
        except SearchUnavailable:
            raise
        except Exception as exc:
            corrupt = (isinstance(exc, sqlite3.DatabaseError) and
                       (getattr(exc, "sqlite_errorcode", 0) & 0xff) in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB))
            message = ("Rebuild the derived search index in Settings." if corrupt else
                       "Local search is temporarily unavailable. Retrying automatically; keyword search still works.")
            with self._state_lock:
                self._retry_at = time.monotonic() + self._retry_delay
                self._retry_delay = min(60.0, self._retry_delay * 2)
                self._set("error" if corrupt else "retrying", error=message)
            raise SearchUnavailable(message) from None
