"""Read saved-link matches and shelf counts without opening a writable index."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3

import _platform
import shelf_router
import transcript_review
from uoink_core import x_evidence
import uoink_install_isolation as isolation

APP_DIR = Path(__file__).resolve().parent


def _lookup_rows(path, query, params):
    """Read a committed snapshot without creating WAL files on an idle library."""
    wal = path.with_name(path.name + "-wal")
    uri = path.resolve().as_uri() + "?mode=ro"
    shm = path.with_name(path.name + "-shm")
    journal = path.with_name(path.name + "-journal")

    def select(options):
        with closing(sqlite3.connect(uri + options, uri=True)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(query, params).fetchall()
    def version():
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino

    for attempt in range(2):
        if wal.exists() and shm.exists():
            return select("")
        if wal.exists() or journal.exists():
            continue  # A detached journal may hold changes missing from the main file.
        before = version()
        try:
            rows = select("&immutable=1")
        except sqlite3.DatabaseError:
            if attempt:
                raise
            continue
        if before == version() and not wal.exists() and not journal.exists():
            return rows
    if wal.exists() and shm.exists():
        return select("")
    raise sqlite3.OperationalError("Cannot read a stable library snapshot. Retry the lookup.")


def _json_object(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def sidecar_roots(data_root):
    binding = isolation.current_binding()
    if binding:
        return (binding.output_dir, data_root / "Podcasts")
    desktop = _platform.desktop_dir()
    roots = [data_root / "output", data_root / "Podcasts", desktop / "Uoink", desktop / "Yoink"]
    for configured in (os.getenv("UOINK_OUTPUT_DIR") or os.getenv("YOINK_OUTPUT_DIR"),
                       _json_object(data_root / "settings.json").get("output_dir")):
        if isinstance(configured, str) and configured:
            roots.append(Path(configured).expanduser())
    return roots


def _stored_links(record):
    return [record.get(k) for k in ("url", "source_url", "original_url", "webpage_url", "final_url", "fetched_url")
            if isinstance(record.get(k), str) and record[k]]


def _shelf_match_key(name):
    """Saves collapse repeated spaces in a shelf name, so the filter does too."""
    return shelf_router.shelf_key(" ".join(str(name or "").split()))


def row_shelves(row):
    return shelf_router.capture_shelves(row["shelf"], row["metadata_json"])


def matches_shelf(row, shelf):
    return shelf_router.has_capture_shelf(row["shelf"], row["metadata_json"], shelf)


def shelf_counts(groups):
    counts = Counter()
    spelling = {}
    for names in groups:
        for name in names:
            key = _shelf_match_key(name)
            spelling.setdefault(key, name)
            counts[key] += 1
    return [{"shelf": spelling[key], "count": counts[key]}
            for key in sorted(counts, key=lambda key: (-counts[key], spelling[key]))]


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def video_capture_facts(sidecar):
    """Small facts for the index. A caption timestamp alone isn't speech."""
    if "transcript" not in sidecar and sidecar.get("source_type") not in (None, "video", "short_video", "episode"):
        return {}
    fact = transcript_review.coverage_fact(sidecar)
    return {
        # A save with words always carries the key: "whole", or why Uoink can't
        # say the words reach the end (transcript_review holds the rule).
        **({"caption_coverage": fact} if fact else {}),
        "has_transcript_words": any(isinstance(entry, dict) and str(entry.get("text") or "").strip()
                                    for entry in sidecar.get("transcript") or []),
        "has_supporting_content": bool(sidecar.get("description") or sidecar.get("screenshots")
                                       or sidecar.get("media_file") or sidecar.get("comments")),
        **({"x_text": sidecar["x_text"]} if sidecar.get("x_text") else {}),
        **({"long_video_mode": "agent_light"} if sidecar.get("long_video_mode") == "agent_light" else {}),
    }


def coverage_state(row):
    """Why a saved row's words may stop early, from the index, or None."""
    state = _object(_object(row.get("metadata_json")).get("caption_coverage")).get("state") if row else None
    return state if state in transcript_review.UNKNOWN_STATES else None


def is_light_capture(row):
    return bool(row) and _object(row.get("metadata_json")).get("long_video_mode") == "agent_light"


_INDEXED_WORDS = """EXISTS (SELECT 1 FROM citations c WHERE c.video_id=y.video_id
    AND c.kind='transcript_chunk' AND trim(c.text, char(9,10,11,12,13,32,160)) <> '')"""


# A row saved before the coverage fact existed (or judged by an older rule,
# which stored null) is judged by its last indexed cue until the background
# scan reads its sidecar. The unique (video_id, kind, seq) index finds it.
_INDEXED_END = """CASE WHEN json_valid(y.metadata_json)
    AND json_extract(y.metadata_json, '$.caption_coverage') IS NULL THEN (
    SELECT json_array(c.timestamp_start, c.timestamp_end, length(trim(c.text))) FROM citations c
    WHERE c.video_id=y.video_id AND c.kind='transcript_chunk' ORDER BY c.seq DESC LIMIT 1) END"""


def _words_end_state(row, meta, kind):
    """The stored reason the words may stop early, else one from the last
    indexed cue, else None. A provisional reason has no numbers to show."""
    state = coverage_state({"metadata_json": meta})
    fact = meta.get("caption_coverage")
    if meta.get("transcript_source") not in (None, "captions"):
        return state if state == "sampled" else None  # a caption fact an older save left behind
    if state or _object(fact).get("state") or "indexed_end" not in row.keys() or not row["indexed_end"]:
        return state
    if kind in ("episode", "podcast"):
        return None
    try:
        start, end, length = json.loads(row["indexed_end"])
    except (TypeError, ValueError):
        return None
    start, end = transcript_review._seconds(start), transcript_review._seconds(end)
    if start is None and end is None:
        return None
    start = end if start is None else start
    reach = transcript_review.cue_end(start, max(start, end or 0), length or 0)
    duration = transcript_review._seconds(meta.get("duration_seconds"))
    if not duration or transcript_review.past_the_end(reach, duration):
        return "no_length"
    return transcript_review.tail_state(reach, duration)


def uses_indexed_words(meta, kind):
    return kind not in ("note", "image") and "has_transcript_words" not in meta and "has_body" not in meta


def saved_item_completeness(row, get_index, *, db=None, coverage=True):
    """For an old row, use the same positive citation evidence as a batch lookup."""
    meta = _object(row.get("metadata_json"))
    words = False
    if "metadata_json" in row and (uses_indexed_words(meta, row.get("source_type"))
                                   or not meta.get("caption_coverage")):
        try:
            from contextlib import nullcontext
            with (nullcontext(db) if db is not None else get_index().read_snapshot()) as conn:
                evidence = conn.execute(f"SELECT {_INDEXED_WORDS}, {_INDEXED_END} FROM yoinks y "
                                        "WHERE y.video_id=?", (row["video_id"],)).fetchone()
                words = bool(evidence and evidence[0])
                row = dict(row, indexed_end=evidence and evidence[1])
        except (OSError, sqlite3.Error):
            pass
    return item_completeness(row, meta, indexed_words=words, coverage=coverage)


def add_search_completeness(idx, rows, *, key="video_id", query=None):
    """Decorate a result page in place. Repeated clips share one evidence lookup.

    A bounded reader can supply its own deadline-aware SQL executor. Keep
    metadata and paths out of the public rows, including on a lookup miss.
    """
    ids = tuple(dict.fromkeys(row[key] for row in rows if row.get(key)))
    facts = {}
    if ids:
        # Drive the join from the page. An IN list plus deleted_at IS NULL
        # can make SQLite scan the entire live library via the deletion index.
        sql = f"""WITH page(id) AS (VALUES {','.join('(?)' for _ in ids)})
                  SELECT y.video_id, y.source_type, y.metadata_json, y.health_score_json,
                         {_INDEXED_WORDS} AS indexed_words, {_INDEXED_END} AS indexed_end
                  FROM page CROSS JOIN yoinks y ON y.video_id=page.id
                  WHERE y.deleted_at IS NULL"""
        if query is not None:
            evidence = query(sql, ids)
        else:
            read = getattr(idx, "search_read", None) or getattr(idx, "read_snapshot", None)
            evidence = []
            if read:
                try:
                    with read() as db:
                        evidence = db.execute(sql, ids).fetchall()
                except (OSError, sqlite3.Error):
                    # An old or unavailable index cannot prove a save complete.
                    pass
        for item in evidence:
            facts[item["video_id"]] = item_completeness(
                item, _object(item["metadata_json"]), indexed_words=bool(item["indexed_words"]))
    for row in rows:
        row.update(facts.get(row.get(key), {"completeness": "unknown", "missing": []}))


def item_completeness(row, metadata=None, *, indexed_words=False, coverage=True):
    """Assess the indexed evidence, using the same rules after a save and on lookup.

    Words that may stop early are "unknown", never "complete": nothing proves
    that any are missing, and nothing proves that they are all there.

    coverage=False leaves caption coverage out, as before it existed. The
    connected library uses it, so its documents and how it picks between
    copies stay exactly as they were."""
    if not row:
        return {"completeness": "empty", "missing": []}
    meta = _object(row.get("metadata_json")) if metadata is None else metadata
    kind = row["source_type"] or "video"
    posts = _object(meta.get("x_capture")).get("posts")
    posts = [post for post in posts if isinstance(post, dict)] if isinstance(posts, list) else []
    indexed_words = indexed_words and uses_indexed_words(meta, kind)
    media = kind in ("video", "short_video", "episode", "podcast") or "has_transcript_words" in meta or indexed_words
    missing = []
    judge_coverage, coverage, unexplained = coverage, None, None
    health = _object(row["health_score_json"]) if "health_score_json" in row.keys() else {}
    usable = (meta.get("has_supporting_content") is True or health.get("screenshots") == "ok"
              or str(health.get("comments") or "").startswith("ok"))
    if media:
        body = True if indexed_words else meta.get("has_transcript_words")
        if body is None and health.get("transcript") in ("missing", "no audio", "no speech"):
            body = False
        if judge_coverage:
            if meta.get("transcript_source") in (None, "captions"):
                coverage = transcript_review.coverage_field(meta.get("caption_coverage"))
            unexplained = _words_end_state(row, meta, kind)
        if body is False:
            missing.append("transcript")
    elif kind in ("page", "x_article", "x_thread", "reddit_thread", "hn_thread"):
        body = meta.get("has_body")
        if posts:
            # The X extractor's own rule: text, media, a quote, a poll or a card.
            body = any(x_evidence.has_content(post) for post in posts)
        elif body is None and type(meta.get("article_text_length")) is int:
            body = meta["article_text_length"] > 0
        elif body is None and type(meta.get("comments_captured")) is int and meta["comments_captured"] > 0:
            body = True
        if body is False:
            missing.append("body")
    else:
        # Note and image writers validate their contents before indexing.
        body = True if kind in ("note", "image") else None
    cut = meta.get("text_cut_off")
    if (meta.get("cut_off_reason") == "later_posts" or (cut and not _object(cut).get("saved_as"))
            or x_evidence.marker_cut_off(_object(meta.get("x_text")))
            or any(post.get("text_completeness") == "truncated"
                   or _object(post.get("quote")).get("text_completeness") == "truncated"
                   or (post.get("missing_parent") and
                       _object(post["missing_parent"]).get("reason") != "outside same-author scope")
                   for post in posts)):
        missing.append("thread")
    if meta.get("video_failed") is True:
        missing.append("video")
    if missing:
        status = "empty" if body is False and not usable else "partial"
    else:
        status = "complete" if body is True and not unexplained else "unknown"
    if coverage and body is True:
        return {"completeness": status, "missing": missing, "caption_coverage": coverage}
    return {"completeness": status, "missing": missing}


def capture_kind(item):
    # Older X media rows use x_thread. Text items use the x_ identifier
    # assigned by the text extractor and keep their own completeness facts.
    kind = item.get("source_type")
    if kind == "x_thread" and not item["item_id"].startswith("x_"):
        return "video"
    return kind


def _same_capture(previous, current):
    if previous == current:
        return True
    if not current:
        return False
    if any(current[key] != value for key, value in previous.items() if key not in ("topic", "metadata_json")):
        return False
    old_names = shelf_router.capture_shelves(previous["topic"], previous["metadata_json"])
    new_names = shelf_router.capture_shelves(current["topic"], current["metadata_json"])
    if not set(map(_shelf_match_key, old_names)).issubset(map(_shelf_match_key, new_names)):
        return False
    before, after = _object(previous["metadata_json"]), _object(current["metadata_json"])
    before.pop("capture_other_shelves", None)
    after.pop("capture_other_shelves", None)
    return before == after


def saved_video_fields(side):
    entries = side.get("transcript") or []
    return {"screenshot_count": len(side.get("screenshots") or []),
            "caption_count": len(entries) if side.get("transcript_source") == "captions" else 0,
            "transcript_segment_count": len(entries), "transcript_source": side.get("transcript_source"),
            "transcript_note": side.get("transcript_note"), "asr_fallback": side.get("asr_fallback"),
            "captions_skipped_reason": side.get("captions_skipped_reason"),
            "captions_refused": side.get("captions_skipped_reason") == "captions_rate_limited",
            "long_video_mode": side.get("long_video_mode"), "long_video_chunks": side.get("long_video_chunks") or [],
            "processed_media_seconds": side.get("processed_media_seconds"),
            "source_duration_seconds": side.get("duration_seconds"),
            **caption_coverage_of(side)}


def caption_coverage_of(side):
    """{"caption_coverage": ...} for a sidecar whose captions stop early, else {}."""
    shown = transcript_review.coverage_field(transcript_review.caption_coverage(side))
    return {"caption_coverage": shown} if shown else {}


def reuse_for_shelf(idx, data_root, storage_root, url, shelf, kinds, *, light=False):
    """Reuse only a complete matching capture that gains a new membership,
    or one whose captions may stop early: a new shelf never downloads again.
    A request for a shelf it already holds still reaches the normal extractor."""
    from uoink_core.storage import checked_path, open_regular, read_checked_json
    shelf = shelf_router.clean_shelf_name(shelf)
    if not shelf:
        return None
    with idx.read_snapshot() as db:
        match = lookup_library([url], data_root=data_root, db=db,
                               resolve_sidecar_roots=lambda _: [storage_root])
        if not match["ok"]:
            return None
        items = [item for item in match["results"][0]["items"] if capture_kind(item) in kinds or
                 ("generic" in kinds and capture_kind(item) == "page")]
        if len(items) != 1 or items[0]["completeness"] not in ("complete", "unknown"):
            return None
        item = items[0]
        if any(_shelf_match_key(name) == _shelf_match_key(shelf) for name in item["shelves"]):
            return None
        item_id = item["item_id"]
        row = idx.get_yoink(item_id)
        if row and item["completeness"] == "unknown" and saved_item_completeness(
                row, lambda: idx, db=db, coverage=False)["completeness"] != "complete":
            return None
    if not row or row.get("deleted_at") or (not light and is_light_capture(row)):
        return None
    try:
        corpus = Path(row["corpus_path"])
        side = read_checked_json(storage_root, row["sidecar_path"])
        if not isinstance(side, dict) or side.get("video_id", item_id) != item_id:
            return None
        with open_regular(storage_root, corpus) as source:
            markdown = source.read()
        if not markdown.strip() or (not light and side.get("long_video_mode") == "agent_light"):
            return None
        generic = side.get("extraction_mode") == "generic"
        if capture_kind(item) not in kinds and not ("generic" in kinds and generic):
            return None
        if capture_kind(item) in ("video", "short_video"):
            shots = checked_path(storage_root, corpus.parent / "screenshots")
            screenshots = [str(path) for path in sorted(shots.glob("shot_*.jpg")) if not path.is_symlink()]
    except (OSError, ValueError, TypeError):
        return None
    with idx.write_transaction() as db:
        if not _same_capture(row, idx.get_yoink(item_id)):
            return None
        idx._claim_capture_publication(db)
        names = idx.add_capture_shelves(db, item_id, [shelf])
    metadata = _object(row["metadata_json"])
    reply = {"ok": True, "already_saved": True, "video_id": item_id, "title": row["title"],
             "url": metadata.get("url") or url, "topic": names[0], "shelf": names[0], "shelves": names,
             "folder": str(corpus.parent), "slug": row["slug"], "video_slug": row["slug"],
             "corpus_path": str(corpus),
             "metadata": side.get("metadata") or dict(metadata), "source_type": row["source_type"]}
    if capture_kind(item) in ("video", "short_video"):
        reply.update(corpus_md=markdown, yoink_md=markdown, screenshots=screenshots, corpus_md_paste=None,
                     requested_long_video_mode=side.get("requested_long_video_mode"), **saved_video_fields(side))
    else:
        if row["source_type"] != "x_thread":
            reply["markdown"] = markdown
        reply.update({k: side[k] for k in (
            "links", "images", "screenshot_path", "extraction_engine", "extracted_at", "extraction_version",
            "fetched_at", "fetched_url", "final_url", "extraction_attempts", "article_status",
            "article_text_length", "output_truncated", "diagnostic", "comments_captured") if k in side})
        reply.update({k: metadata[k] for k in ("comments_captured", "text_cut_off", "cut_off_reason",
                                               "posts_saved", "later_posts_checked", "notice") if k in metadata})
        if row["source_type"] == "x_article":
            reply.update(image_count=reply["metadata"].get("image_count", len(side.get("images") or [])),
                         tweets_captured=1, posts_saved=1, cut_off_reason=None, later_posts_checked=False,
                         text_cut_off=None, notice=None)
        if row["source_type"] == "x_thread":
            import x_extractor
            posts = _object(metadata.get("x_capture")).get("posts") or []
            reply.update(tweets_captured=len(posts), posts_saved=metadata.get("posts_saved", len(posts)),
                         text_cut_off=metadata.get("text_cut_off"), cut_off_reason=metadata.get("cut_off_reason"),
                         later_posts_checked=bool(metadata.get("later_posts_checked")))
            last = posts[-1] if posts and isinstance(posts[-1], dict) else {}
            reply["notice"] = x_extractor.cut_off_notice(
                reply["cut_off_reason"], fxtwitter=bool(metadata.get("fxtwitter_thread")),
                fxtwitter_thread=metadata.get("fxtwitter_thread"), later_posts_checked=reply["later_posts_checked"],
                may_have_later=last.get("id") == x_extractor.tweet_id_from_url(url) and
                _object(last.get("engagement")).get("replies") != 0)
    if generic:
        reply.update(mode="generic", platform=side.get("platform"), host=side.get("host"),
                     transcript_segments=len(side.get("transcript") or []), has_thumbnail=bool(side.get("thumbnail_url")))
    if not idx.sync_capture_shelves(item_id, root=storage_root):
        reply["files_not_updated"] = [item_id]
    return reply


def _lookup_items(rows, wanted, shelf, data_root, sidecar_roots):
    from uoink_core.storage import read_checked_json
    matches = {key: [] for key in wanted if key}
    roots = None
    wanted_web = {key for key in matches if key.startswith("url:")}
    for row in rows:
        if shelf is not None and not matches_shelf(row, shelf):
            continue
        meta = _object(row["metadata_json"])
        links = _stored_links(meta)
        if (row["source_type"] in ("video", "short_video")
                and (row["platform"] == "youtube" or (not links and not row["platform"]))
                and re.fullmatch(r"[A-Za-z0-9_-]{11}", row["item_id"])):
            links.append(row["item_id"])
        keys = {shelf_router.lookup_key(link) for link in links}
        needs_sidecar = (not links or (row["source_type"] == "page" and "has_body" not in meta
                                       and not meta.get("final_url") and not meta.get("fetched_url")))
        if (wanted_web - keys and needs_sidecar and row["source_type"] != "note" and row["sidecar_path"]
                and not any(key and not key.startswith("url:") for key in keys)):
            path = Path(row["sidecar_path"])
            if path.is_absolute() and path.suffix.lower() == ".json":
                if roots is None:
                    # A sidecar path is stored as the folder was configured, which
                    # can be a link to the resolved folder. Accept either spelling.
                    roots = list(dict.fromkeys(form for root in sidecar_roots(data_root)
                                               for form in (root.absolute(), root.resolve())))
                for root in roots:
                    if path.is_relative_to(root):
                        try:
                            sidecar = read_checked_json(root, path)
                            if isinstance(sidecar, dict):
                                keys.update(shelf_router.lookup_key(link) for link in _stored_links(sidecar))
                        except (ValueError, OSError):
                            pass
                        break
        for key in keys & matches.keys():
            item = {field: row[field] for field in ("item_id", "title", "shelf", "source_type", "saved_at")}
            matches[key].append({**item, "shelves": row_shelves(row), **item_completeness(row, meta, indexed_words=bool(row["indexed_words"]))})
    return matches


_SHELF_SELECT = shelf_router.display_shelf_sql("topic") + " AS shelf"
_ITEMS_QUERY = (f"SELECT {_SHELF_SELECT}, video_id AS item_id, title, "
                "COALESCE(NULLIF(source_type, ''), 'video') AS source_type, "
                "platform, yoinked_at AS saved_at, "
                "metadata_json, health_score_json, sidecar_path, CASE WHEN source_type IN ('note','image') THEN 0 "
                "WHEN json_valid(metadata_json) AND "
                "coalesce(json_type(metadata_json, '$.has_transcript_words'), json_type(metadata_json, '$.has_body')) "
                f"IS NOT NULL THEN 0 ELSE {_INDEXED_WORDS} END AS indexed_words, {_INDEXED_END} AS indexed_end "
                "FROM yoinks y WHERE deleted_at IS NULL ORDER BY video_id")
# A link's best match: complete, then partial or empty (known gaps), and
# unknown only when every match is unknown (an older save the index can't
# judge, or captions that may stop early). link_complete says the same.
_RANK = {"complete": 0, "partial": 1, "empty": 2, "unknown": 3}


def _best_match(items):
    return min(items, key=lambda item: _RANK[item["completeness"]]) if items else None


def _link_complete(items):
    """True, null (every match unknown, none complete) or false."""
    best = _best_match(items)
    if best is None:
        return False
    return {"complete": True, "unknown": None}.get(best["completeness"], False)


def link_completeness(url, get_index):
    """For a queued or failed save: how complete the link's saved items are,
    from the open index and without opening a sidecar. "none" when nothing
    is saved for the link, "unknown" when the index can't be read."""
    key = shelf_router.lookup_key(url) if isinstance(url, str) else None
    if not key:
        return {"completeness": "none", "missing": []}
    try:
        with get_index().read_snapshot() as conn:
            rows = conn.execute(_ITEMS_QUERY, (shelf_router.FALLBACK,)).fetchall()
    except (OSError, sqlite3.Error, RuntimeError):
        return {"completeness": "unknown", "missing": []}
    items = _lookup_items(rows, [key], None, None, lambda _root: [])[key]
    best = _best_match(items)
    if best is None:
        return {"completeness": "none", "missing": []}
    return {k: best[k] for k in ("completeness", "missing", "caption_coverage") if k in best}


def _add_connected(root, db, matches, shelf):
    """Use only the opted-in replica. Match saved URLs using the same rules as local saves."""
    from uoink_core.storage import read_checked_bytes
    from uoink_core.connected_text import device_id
    try:
        config_path = root / "connected" / "device.json"
        cfg = json.loads(read_checked_bytes(root, config_path, limit=8192))
        if not isinstance(cfg, dict) or not device_id(cfg.get("device")):
            raise FileNotFoundError()
        sql = "SELECT summary FROM connected_items WHERE hidden=0 ORDER BY saved DESC,item_id"
        rows = db.execute(sql).fetchall() if db is not None else _lookup_rows(root / "index.db", sql, ())
        for record in rows:
            row = json.loads(record[0])
            key = shelf_router.lookup_key(row.get("url"))
            if key not in matches:
                continue
            names = row["shelves"]
            # A connected hand edit can add or remove a shelf without moving local files.
            hits = matches[key]
            previous = next((i for i in hits if i["item_id"] == row["item_id"]), None)
            if previous is not None:
                hits.remove(previous)
            if shelf is not None and not any(_shelf_match_key(name) == _shelf_match_key(shelf) for name in names):
                continue
            item = dict(item_id=row["item_id"], title=row["title"], source_type=row["kind"], saved_at=row["saved"],
                        shelf=names[0] if names else shelf_router.FALLBACK, shelves=names,
                        completeness=row["completeness"], missing=row["missing"],
                        connected=True, local=previous is not None)
            # The shared copy of a local save doesn't carry how far its captions
            # reach, so "unknown" here is not overruled by its "complete".
            if previous and (previous["completeness"] == "unknown" or _best_match([previous, item]) is previous):
                item.update({k: previous[k] for k in ("completeness", "missing", "caption_coverage") if k in previous})
            hits.append(item)
    except FileNotFoundError:
        return {"ok": False, "code": "disabled", "error": "Set up the connected library in Settings first."}
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, RecursionError, AttributeError):
        return {"ok": False, "code": "library_unreadable", "error": "Could not read the connected library."}


def lookup_library(urls=None, *, shelf=None, complete_only=False, strict=False,
                   data_root=None, db=None, resolve_sidecar_roots=sidecar_roots, connected=False):
    """Look up links in input order, or count items per shelf when urls is None.

    A link's ``complete`` is true when a match is complete, null when every
    match is ``unknown`` (an older save the index can't judge, or captions
    that may stop early), else false. ``complete_only`` counts false links as missing; ``strict``
    (which implies it) counts null links as missing too."""
    root = data_root or isolation.data_root(_platform.user_data_dir())
    topics = _platform.topics_source(APP_DIR, _platform.app_state_path(APP_DIR, root, "topics.json"))
    fallback = _json_object(topics).get("fallback") or shelf_router.FALLBACK
    if urls is None:
        query = (f"SELECT {_SHELF_SELECT}, {shelf_router.CAPTURE_MEMBERSHIP_METADATA} "
                 "FROM yoinks WHERE deleted_at IS NULL ORDER BY video_id")
    else:
        query = _ITEMS_QUERY
    try:
        rows = (db.execute(query, (fallback,)).fetchall() if db is not None else
                _lookup_rows(root / "index.db", query, (fallback,)))
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "code": "library_unreadable", "error": f"Cannot read the library index: {exc}"}
    if urls is None:
        return {"ok": True, "total": len(rows), "shelves": shelf_counts(row_shelves(row) for row in rows)}
    keys = [shelf_router.lookup_key(url) for url in urls]
    matches = _lookup_items(rows, keys, shelf, root, resolve_sidecar_roots)
    if connected:
        failure = _add_connected(root, db, matches, shelf)
        if failure:
            return failure
    results = []
    distinct = {item["item_id"]: item["shelves"] for items in matches.values() for item in items}
    for url, key in zip(urls, keys):
        items = matches.get(key, [])
        complete = _link_complete(items)
        results.append({"url": url, "key": key, "saved": bool(items), "complete": complete, "items": items,
                        **({} if key else {"note": "No lookup key for this link."})})
    if strict:
        saved = sum(r["complete"] is True for r in results)
    elif complete_only:
        saved = sum(r["complete"] is not False for r in results)
    else:
        saved = sum(r["saved"] for r in results)
    # checked = saved + missing. partial and unknown count saved links by
    # their best match and are reported whatever the counting mode.
    partial = sum(r["saved"] and r["complete"] is False for r in results)
    unknown = sum(r["complete"] is None for r in results)
    return {"ok": True, "results": results, **({"connected": True} if connected else {}),
            "summary": {"checked": len(urls), "saved": saved,
            "missing": len(urls) - saved, "partial": partial, "unknown": unknown, "items": len(distinct),
            "by_shelf": {r["shelf"]: r["count"] for r in shelf_counts(distinct.values())}}}


# Read-only shelf health and file accounting.
AUDIT_MAX_FILES = 50000
_AUDIT_QUERY = ("SELECT y.*, video_id AS item_id, "
                f"{_SHELF_SELECT}, {_INDEXED_WORDS} AS indexed_words, {_INDEXED_END} AS indexed_end "
                "FROM yoinks y WHERE deleted_at IS NULL ORDER BY video_id")


def _audit_disk(row, roots, cache, budget):
    """Measure capture folders, never following a link beneath a selected root."""
    import stat
    from uoink_core.storage import checked_path, pinned_parent, _redirected

    files, complete = {}, True
    paths = [Path(row[name]) for name in ("corpus_path", "sidecar_path") if row.get(name)]
    if not paths:
        return files, False
    for path in paths:
        selected = next((root for root in roots if path.is_absolute() and path.is_relative_to(root)), None)
        if selected is None or path in roots:
            complete = False
            continue
        try:
            checked_path(selected, path)
            with pinned_parent(selected, path) as (_, fd):
                entry = os.stat(path if fd is None else path.name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
                raise OSError("The saved path is not a regular file.")
        except OSError:
            complete = False
        # A loose file at the root must not make an audit scan the whole library.
        folder = path.parent
        key = (selected, folder if folder != selected else path)
        if key not in cache:
            found, finished, pending = {}, True, [folder] if folder != selected else []
            if folder == selected:
                pending_files = [path]
            else:
                pending_files = []
            while pending or pending_files:
                if budget[0] <= 0:
                    finished = False
                    break
                if pending_files:
                    candidate = pending_files.pop()
                    budget[0] -= 1
                    try:
                        checked_path(selected, candidate)
                        with pinned_parent(selected, candidate) as (_, fd):
                            info = os.stat(candidate if fd is None else candidate.name,
                                           dir_fd=fd, follow_symlinks=False)
                        if _redirected(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                            finished = False
                            continue
                        found[(info.st_dev, info.st_ino) if info.st_ino else str(candidate)] = info.st_size
                    except OSError:
                        finished = False
                    continue
                directory = pending.pop()
                try:
                    checked_path(selected, directory)
                    with pinned_parent(selected, directory / ".audit-entry") as (_, fd):
                        with os.scandir(directory if fd is None else fd) as children:
                            for child in children:
                                if budget[0] <= 0:
                                    finished = False
                                    break
                                budget[0] -= 1
                                candidate = directory / child.name
                                # Windows DirEntry.stat may omit inode and link count.
                                info = os.stat(candidate if fd is None else child.name,
                                               dir_fd=fd, follow_symlinks=False)
                                if _redirected(info):
                                    finished = False
                                elif stat.S_ISDIR(info.st_mode):
                                    pending.append(candidate)
                                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                                    found[(info.st_dev, info.st_ino) if info.st_ino else str(candidate)] = info.st_size
                                else:
                                    finished = False
                except OSError:
                    finished = False
            cache[key] = found, finished
        found, finished = cache[key]
        files.update(found)
        complete = complete and finished
    return files, complete


def _audit_duplicates(rows):
    """Group indexed URL aliases, including transitive redirect matches."""
    owners, groups = {}, {}
    for row in rows:
        identity = row["item_id"]
        links = _stored_links(_object(row.get("metadata_json")))
        if (row["source_type"] in ("video", "short_video")
                and (row.get("platform") == "youtube" or (not links and not row.get("platform")))
                and re.fullmatch(r"[A-Za-z0-9_-]{11}", identity)):
            links.append(identity)
        keys = {key for link in links if (key := shelf_router.lookup_key(link))}
        joined = {identity}
        for key in keys:
            if key in owners:
                joined.update(groups[owners[key]])
        representative = min(joined)
        for member in joined:
            groups[member] = joined
        # Earlier keys must point at the merged group as well.
        for key in keys:
            owners[key] = representative
    unique = {tuple(sorted(members)) for members in groups.values() if len(members) > 1}
    return [{"item_ids": list(members)} for members in sorted(unique)]


def audit_library(*, shelf=None, videos_only=False, covered_by=None):
    """Read completeness evidence and file sizes without opening a writable index."""
    root = isolation.data_root(_platform.user_data_dir())
    topics = _platform.topics_source(APP_DIR, _platform.app_state_path(APP_DIR, root, "topics.json"))
    fallback = _json_object(topics).get("fallback") or shelf_router.FALLBACK
    try:
        rows = [dict(row) for row in _lookup_rows(root / "index.db", _AUDIT_QUERY, (fallback,))]
    except (sqlite3.Error, OSError):
        return {"ok": False, "code": "library_unreadable", "error": "Cannot read the library index."}
    if shelf is not None:
        rows = [row for row in rows if matches_shelf(row, shelf)]
    if videos_only:
        rows = [row for row in rows if (row.get("source_type") or "video") in ("video", "short_video")]
    roots = list(dict.fromkeys(form for configured in sidecar_roots(root)
                              for form in (configured.absolute(), configured.resolve())))
    all_files, shelf_files, cache, items = {}, {}, {}, []
    budget = [AUDIT_MAX_FILES]
    for row in rows:
        row["source_type"] = row["source_type"] or "video"
        meta = _object(row.get("metadata_json"))
        indexed = bool(row["indexed_words"]) and uses_indexed_words(meta, row["source_type"])
        words = meta.get("has_transcript_words", meta.get("has_body"))
        words = words if isinstance(words, bool) else (True if indexed else None)
        facts = item_completeness(row, meta, indexed_words=indexed)
        files, complete = _audit_disk(row, roots, cache, budget)
        all_files.update(files)
        name = row["shelf"]
        names = row_shelves(row)
        for member in names:
            shelf_files.setdefault(_shelf_match_key(member), {}).update(files)
        items.append({"item_id": row["item_id"], "title": row["title"], "shelf": name, "shelves": names,
                      "source_type": row["source_type"], "has_words": words, **facts,
                      "size_bytes": sum(files.values()), "size_complete": complete})

    if covered_by is not None:
        for item in items:
            item["covered"] = item["item_id"] in covered_by

    def counts(members, files):
        incomplete = sum(not item["size_complete"] for item in members)
        return {"total": len(members), "with_words": sum(item["has_words"] is True for item in members),
                "words_unknown": sum(item["has_words"] is None for item in members),
                "completeness": {state: sum(item["completeness"] == state for item in members)
                                 for state in ("complete", "partial", "empty", "unknown")},
                "size_bytes": sum(files.values()), "size_complete": incomplete == 0,
                "disk_incomplete_items": incomplete}

    by_shelf = {}
    spellings = {}
    for item in items:
        for name in item["shelves"]:
            key = _shelf_match_key(name)
            spellings.setdefault(key, name)
            by_shelf.setdefault(key, []).append(item)
    shelves = [{"shelf": spellings[key], **counts(members, shelf_files[key])}
               for key, members in sorted(by_shelf.items())]
    duplicates = _audit_duplicates(rows)
    result = {"ok": True, "audit": True, "shelf": shelf, **counts(items, all_files),
              "duplicate_items": sum(len(group["item_ids"]) - 1 for group in duplicates),
              "duplicates": duplicates, "shelves": shelves, "items": items}
    if covered_by is not None:
        # A shared item counts on each shelf but only once in the total.
        for group in shelves:
            members = by_shelf[_shelf_match_key(group["shelf"])]
            group["matched"] = sum(item["covered"] for item in members)
            group["missing"] = len(members) - group["matched"]
        missing = sorted(item["item_id"] for item in items if not item["covered"])
        matched = len(items) - len(missing)
        result["coverage"] = {"listed": len(covered_by), "matched": matched, "outside": len(covered_by) - matched,
                              "missing": len(missing), "missing_ids": missing}
    return result
