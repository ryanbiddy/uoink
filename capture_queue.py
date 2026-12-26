"""Durable capture list and YouTube admission shared by helper and CLI."""
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta
from concurrent.futures import Future, TimeoutError as ProbeTimeout
from functools import lru_cache, partial
import json
import logging
import math
import os
from pathlib import Path
import random
import sys
import threading
import time

import library_lookup
import shelf_router
from uoink_core.capture_options import CaptureOptions, PolicyConflict, capture_url, short_watch_url
from source_subscriptions import CaptureLock


ACTIVE = ("pending", "running", "publishing")
STATE = {"pending": "waiting", "publishing": "running", "running": "running",
         "succeeded": "done", "cancelled": "cancelled", "failed": "failed"}
PRIORITY = {"high": 0, "normal": 1, "low": 2}
RETRIES = {"busy": (60, 120, 240, 480), "network": (60, 120, 240, 480),
           "bot_check": (1800, 3600, 14400, 14400), "rate_limited": (300, 1200, 3600, 3600)}
CAPTION_RETRIES = {"captions_bot_check": "bot_check", "captions_bot_check_cooldown": "bot_check",
                   "captions_rate_limited": "rate_limited", "captions_failed": "network"}
local = threading.local()


def requested_detail(server, detail):
    if detail:
        return detail
    read_settings = getattr(server, "_read_settings", None)
    settings = (read_settings() or {}) if read_settings else {}
    return "full" if settings.get("agent_default_detail") == "full" else "light"


def add(server, urls, shelf, detail, priority, *, original_language=False, highlights=False):
    if detail is None:
        detail = "full" if highlights is True else requested_detail(server, None)
    try:
        options = CaptureOptions(detail, original_language, highlights)
    except ValueError as exc:
        return {"ok": False, "code": "invalid_capture_options", "error": str(exc)}
    idx = server._get_index()
    results = []
    sync = []
    # Sidecar reads may touch a large library. Finish them before reserving
    # the writer, then recheck indexed links against the latest commit.
    lookup = library_lookup.lookup_library(urls, data_root=server.DATA_ROOT)
    if not lookup["ok"]:
        return lookup
    compatible = {}
    if options.special:
        for match in lookup["results"]:
            for item in match.get("items", ()):
                row = idx.get_yoink(item["item_id"])
                if _matches_options(server, row, options):
                    compatible[item["item_id"]] = row
    retries = set()
    if detail == "light" and not shelf:
        gaps = {item["item_id"] for match in lookup["results"] for item in match.get("items", ())
                if "transcript" in item.get("missing", ())}
        retries = {item_id for item_id in gaps if _caption_needs_retry(server, idx.get_yoink(item_id))}
    with idx.write_transaction() as db:
        indexed = library_lookup.lookup_library(urls, data_root=server.DATA_ROOT, db=db,
                                                resolve_sidecar_roots=lambda _: ())
        if not indexed["ok"]:
            return indexed
        active = {r["lookup_key"] or shelf_router.lookup_key(r["url"]): r["pending_id"]
                  for r in db.execute("SELECT pending_id, url, lookup_key FROM capture_queue_rows "
                                      "WHERE status IN ('pending','running','publishing') AND session_id IS NULL")}
        now = server._now_iso()
        for url, match, latest in zip(urls, lookup["results"], indexed["results"], strict=True):
            result = {"url": url}
            results.append(result)
            key = shelf_router.lookup_key(url)
            pending_id = active.get(key)
            try:
                options.validate(youtube=bool(key and key.startswith("yt:")))
                if pending_id:
                    options.check_join(db.execute("SELECT long_video_mode,detail FROM pending_yoinks "
                                                  "WHERE pending_id=?", (pending_id,)).fetchone())
            except ValueError as exc:
                result.update(status="rejected", code="capture_policy_conflict" if isinstance(exc, PolicyConflict)
                              else "invalid_capture_options", error=str(exc))
                continue
            if options.special:
                result.update(options.fields())
            if pending_id and key and key.startswith("yt:") and server._is_youtube_short_url(url.strip()):
                idx.remember_pending_short(db, pending_id, "https://www.youtube.com/shorts/" + key[3:])
            if pending_id and shelf:
                idx.remember_pending_shelf(db, pending_id, shelf)
            if pending_id and not options.special and detail != "light":
                db.execute("UPDATE pending_yoinks SET detail='full',long_video_mode=CASE WHEN long_video_mode='agent_light' "
                           "THEN 'full' ELSE long_video_mode END WHERE pending_id=? AND (detail='light' OR long_video_mode='agent_light')",
                           (pending_id,))
            continuation = {}
            matches = latest if latest["saved"] else match
            if matches["saved"]:
                items = list(matches.get("items") or [])
                needs_capture = False
                for item in items:
                    row = idx.get_yoink(item["item_id"])
                    if not row or row.get("deleted_at"):
                        needs_capture = True
                        continue
                    if options.special and compatible.get(item["item_id"]) != row:
                        needs_capture = True
                        continue
                    target = x_video_target(url, item, row)
                    if target:
                        video = saved_match(server.DATA_ROOT, target, video=True, db=db)
                        if video and all(other["item_id"] != video["item_id"] for other in items):
                            items.append(video)
                        if not video or needs_refresh(video, idx.get_yoink(video["item_id"]), shelf, detail):
                            continuation = {"remaining_video_url": target, "text_item_id": item["item_id"]}
                            needs_capture = True
                    repair = (not options.special and not target
                              and needs_refresh(item, row, shelf, detail, retry=item["item_id"] in retries))
                    needs_capture |= repair
                    if shelf and (pending_id or not repair):
                        names = idx.add_capture_shelves(db, item["item_id"], [shelf])
                        result.update(shelf=names[0], shelves=names)
                        sync.append((item["item_id"], result))
                if not needs_capture and not pending_id:
                    result.update(status="already_saved")
                    continue
            if pending_id:
                result.update(status="already_queued", pending_id=pending_id)
                continue
            try:
                route = server._classify_capture_url(url)
                if key and key.startswith("yt:") and route.get("source") not in ("short_video", "youtube_video"):
                    route = server._classify_capture_url("https://www.youtube.com/watch?v=" + key[3:])
            except ValueError:
                route = {}
            if not key or not route.get("ok"):
                result.update(status="rejected", code="invalid")
                continue
            if route["source"] in ("youtube_playlist", "podcast_feed", "podcast_episode"):
                result.update(status="rejected", code="unsupported")
                continue
            cur = db.execute("INSERT INTO pending_yoinks "
                             "(url,interval_seconds,queued_at,retry_after,status,source,lookup_key,shelf,detail,priority,long_video_mode) "
                             "VALUES (?,30,?,?,'pending',?,?,?,?,?,?)",
                             (route["canonical"], now, now, route["source"], key, shelf, detail, priority,
                              options.mode if options.special else "full"))
            active[key] = cur.lastrowid
            if continuation:
                db.execute("UPDATE pending_yoinks SET result_json=? WHERE pending_id=?",
                           (json.dumps(continuation), cur.lastrowid))
            result.update(status="queued", pending_id=cur.lastrowid)
    for item_id, result in sync:
        if not idx.sync_capture_shelves(item_id):
            result.setdefault("files_not_updated", []).append(item_id)
    summary = Counter(r["status"] for r in results)
    import uoink_agent_runtime
    running = uoink_agent_runtime.helper_running(server)
    out = {"ok": not summary["rejected"], "results": results, "summary": dict(summary), "helper_running": running}
    if not running:
        out["message"] = "The queue will start when Uoink is open."
    if summary["rejected"]:
        out.update(error="One or more links were rejected.", code="rejected")
    return out


def enqueue_session(idx, session_id, url, interval, now, due, reason):
    key = shelf_router.lookup_key(url)
    with idx.write_transaction() as db:
        prior = db.execute(
            "SELECT pending_id,retry_after,status FROM capture_queue_rows WHERE session_id=? AND lookup_key=? "
            "AND status IN ('pending','running','publishing') ORDER BY pending_id LIMIT 1",
            (session_id, key)).fetchone()
        if prior:
            if prior["status"] != "pending":
                return prior["pending_id"], prior["retry_after"], True
            idx.remember_pending_short(db, prior["pending_id"], url)
            due = max(prior["retry_after"], due)
            db.execute("UPDATE pending_yoinks SET retry_after=?,last_error_code=? WHERE pending_id=?",
                       (due, reason, prior["pending_id"]))
            return prior["pending_id"], due, True
        watch = short_watch_url(url)
        cur = db.execute(
            "INSERT INTO pending_yoinks(session_id,url,lookup_key,source,interval_seconds,queued_at,"
            "retry_after,status,last_error_code) VALUES (?,?,?,?,?,?,?,'pending',?)",
            (session_id, watch or url, key, "short_video" if watch else "youtube_video", interval, now, due, reason))
        return cur.lastrowid, due, False


def cancel_session(idx, session_id):
    with idx.read_snapshot() as db:
        rows = db.execute("SELECT pending_id FROM capture_queue_rows WHERE session_id=? "
                          "AND status IN ('pending','running')", (session_id,)).fetchall()
    for row in rows:
        idx.cancel_pending(row["pending_id"])


def x_video_target(url, item, row):
    if (not row or row.get("source_type") != "x_thread" or not row["video_id"].startswith("x_")
            or set(item.get("missing") or []) - {"video"}):
        return None
    from x_extractor import video_post_url
    return video_post_url(library_lookup._object(row.get("metadata_json")), url)


def saved_match(root, url, *, video=False, db=None):
    options = {"db": db, "resolve_sidecar_roots": lambda _: ()} if db is not None else {}
    lookup = library_lookup.lookup_library([url], data_root=root, **options)
    if not lookup["ok"]:
        raise OSError("Cannot read the library before capture.")
    match = lookup["results"][0]
    if not match["saved"]:
        return None
    x_video = video and (shelf_router.lookup_key(url) or "").startswith("x:")
    items = match.get("items") or [{}]
    if not video and (shelf_router.lookup_key(url) or "").startswith("x:"):
        items = sorted(items, key=lambda i: library_lookup.capture_kind(i) != "x_thread")
    for item in items:
        if not x_video or library_lookup.capture_kind(item) in ("video", "short_video"):
            return dict(item, ok=True, already_saved=True)
    return None


def x_post_ids(row):
    """The ids of every video of the X post this saved video belongs to, when
    the post has several."""
    ids = library_lookup._object((row or {}).get("metadata_json")).get("x_post_videos")
    return [str(item_id) for item_id in ids] if isinstance(ids, list) else []


def _x_siblings(idx, row):
    """This saved video and the other saved videos of its X post, in X's order."""
    ids = x_post_ids(row)
    rows = [idx.get_yoink(item_id) for item_id in ids if item_id != row["video_id"]]
    rows = [other for other in rows if other and not other.get("deleted_at")]
    return sorted([row, *rows], key=lambda other: ids.index(other["video_id"]) if other["video_id"] in ids else 0)


def x_post_rows(server, url):
    """The saved videos of the X post at ``url``."""
    match = saved_match(server.DATA_ROOT, url, video=True)
    row = server._get_index().get_yoink(match["item_id"]) if match else None
    return _x_siblings(server._get_index(), row) if row else []


def repairs(idx, item, row, shelf, detail, *, retry=False):
    """The saved items a queued save may write again, at the revision seen
    now. A missing video of an X post is no reason to save the others again."""
    own = dict(item)
    if _misses_video(item, row):
        rest = [name for name in item["missing"] if name != "video"]
        own.update(missing=rest, completeness=item["completeness"] if rest else "complete")
    out = [row] if needs_refresh(own, row, shelf, detail, retry=retry) else []
    if x_post_ids(row):
        out += [other for other in _x_siblings(idx, row) if other["video_id"] != row["video_id"]
                and needs_refresh({}, other, None, detail)]
    return {other["video_id"]: (other.get("metadata_json"), other.get("yoinked_at")) for other in out}


def _misses_video(item, row):
    # X videos are x_thread rows as well; only a post's words have an x_ id.
    return bool(row) and not row["video_id"].startswith("x_") and "video" in (item.get("missing") or ())


def _holds_several_as_one(row):
    """Through 3.22.0 the videos of an X post became one item under the post's
    id, with no length. A single video's item has the video's own id."""
    meta = library_lookup._object((row or {}).get("metadata_json"))
    return bool(row) and not meta.get("duration_seconds") and not meta.get("x_post_videos") and (
        shelf_router.lookup_key(meta.get("url") or "") == f"x:{row['video_id']}")


def _matches_options(server, row, options):
    """Check actual files before dedup, including after a worker restart."""
    from uoink_core.capture_options import matching_sidecar
    return matching_sidecar(server.DESKTOP_ROOT, row, options) is not None


def _caption_needs_retry(server, row):
    # The reason is saved in the sidecar, including for older partial saves.
    # Check only wordless light copies, outside the queue write transaction.
    if not library_lookup.is_light_capture(row) or not row.get("sidecar_path"):
        return False
    try:
        side = server.read_checked_json(server.DESKTOP_ROOT, Path(row["sidecar_path"]))
    except (OSError, ValueError):
        return False
    return (isinstance(side, dict) and side.get("video_id") == row["video_id"]
            and side.get("long_video_mode") == "agent_light" and side.get("transcript") == []
            and not side.get("pending_transcript_review") and not side.get("held_transcript_lines")
            and isinstance(side.get("captions_skipped_reason"), str)
            and side.get("captions_skipped_reason") in CAPTION_RETRIES)


def needs_refresh(item, row, shelf, detail, *, retry=False):
    return (_misses_video(item, row)
            or (detail != "light" and _holds_several_as_one(row))
            or (detail != "light" and library_lookup.is_light_capture(row))
            or (retry and "transcript" in item.get("missing", ()) and library_lookup.is_light_capture(row))
            or (row and library_lookup._object(row.get("metadata_json")).get("cut_off_reason") == "later_posts")
            or (bool(shelf) and item.get("completeness") in ("partial", "empty")))


def requires_full(entry):
    return CaptureOptions.from_mode(entry["long_video_mode"], entry["detail"]).detail == "full"


def apply_pending_shelves(idx, db, pending_id, receipt, targets):
    names = idx.pending_capture_shelves(db, pending_id)
    for target in dict.fromkeys(targets):
        if target and names:
            memberships = idx.add_capture_shelves(db, target, names)
            if memberships and target == (receipt.get("item_id") or receipt.get("video_id")):
                receipt.update(shelf=memberships[0], shelves=memberships)
            if memberships and not idx._sync_capture_shelves(db, target):
                receipt.setdefault("files_not_updated", []).append(target)


def settle_light_only(idx, db, pending_id, attempts, receipt):
    if attempts < 3:
        db.execute("UPDATE pending_yoinks SET status='pending',detail='full',succeeded_job_id=NULL,"
                   "attempt_count=attempt_count+1 WHERE pending_id=?", (pending_id,))
        return "requeued"
    apply_pending_shelves(idx, db, pending_id, receipt, [receipt["item_id"]])
    db.execute("UPDATE pending_yoinks SET status='failed',succeeded_job_id=NULL,last_error=?,"
               "last_error_code='light_only',result_json=? WHERE pending_id=?",
               ("Only a light copy could be saved. The full save did not work after 3 tries.",
                json.dumps(receipt), pending_id))
    return "light_only"


def requires_transcript(entry, root, pending_id):
    if json.loads(entry["result_json"] or "{}").get("require_transcript"):
        return True
    # Research entries queued before the flag existed still belong to their saved run.
    if not (shelf_router.lookup_key(entry["url"]) or "").startswith("yt:"):
        return False
    import research
    return pending_id in research.active_research_pending_ids(root, include_older=True)


def fail_missing_transcript(db, entry, root, pending_id, item_id, transcript_reader):
    if not requires_transcript(entry, root, pending_id) or (item_id and transcript_reader and transcript_reader(item_id)):
        return False
    db.execute("UPDATE pending_yoinks SET status='failed',succeeded_job_id=NULL,last_error_code='missing_transcript',"
               "last_error='The saved video has no usable transcript.' WHERE pending_id=?", (pending_id,))
    return True


def finish_row(idx, pending_id, receipt, job_id=None, *, transcript_reader=None, caption_reason=None):
    with idx.write_transaction() as db:
        state = db.execute("SELECT queue_status,url,detail,long_video_mode,result_json,attempt_count FROM pending_yoinks WHERE pending_id=?", (pending_id,)).fetchone()
        if not state or state[0] not in ("running", "publishing"):
            return False
        item_id = receipt.get("item_id") or receipt.get("video_id")
        row = idx.get_yoink(item_id) if item_id else None
        options = CaptureOptions.from_mode(state["long_video_mode"], state["detail"])
        if options.special:
            receipt.update(options.fields())
        if row and receipt.get("already_saved") and not options.special:
            receipt["detail"] = "light" if library_lookup.is_light_capture(row) else "full"
            receipt.update(library_lookup.saved_item_completeness(row, lambda: idx, db=db))

        if row and requires_full(state) and library_lookup.is_light_capture(row):
            receipt["item_id"] = item_id
            settle_light_only(idx, db, pending_id, state["attempt_count"], receipt)
            return True
        if (isinstance(caption_reason, str) and caption_reason in CAPTION_RETRIES
                and "transcript" in receipt.get("missing", ())
                and library_lookup.is_light_capture(row)):
            # A light copy was published. Keep it and its shelves while the
            # same row retries the missing words, including any research join.
            apply_pending_shelves(idx, db, pending_id, receipt, [item_id])
            message = ("The caption download failed." if caption_reason == "captions_failed"
                       else "YouTube paused the caption download.")
            _record_failure(db, pending_id, state["attempt_count"], receipt,
                            CAPTION_RETRIES[caption_reason], message, state["result_json"])
            return True
        if fail_missing_transcript(db, state, idx._path.parent, pending_id, item_id, transcript_reader):
            return True
        text_id = (receipt.get("x_text") or {}).get("video_id") or json.loads(state["result_json"] or "{}").get("text_item_id")
        if text_id and row:
            db.execute("UPDATE yoinks SET metadata_json=json_remove(metadata_json,'$.video_failed') "
                       "WHERE video_id=? AND source_type='x_thread' AND json_valid(metadata_json)", (text_id,))
        videos = _x_siblings(idx, row) if len(x_post_ids(row)) > 1 else []
        if videos and "x_videos" not in receipt:  # a restart found them all saved
            receipt["x_videos"] = {"in_post": len(x_post_ids(row)), "queued": [], "failed": [], "saved": [
                {"video_id": video["video_id"], "title": video["title"],
                 "url": library_lookup._object(video.get("metadata_json")).get("url")} for video in videos]}
        apply_pending_shelves(idx, db, pending_id, receipt,
                              (text_id, *(video["video_id"] for video in videos), item_id))
        db.execute("UPDATE pending_yoinks SET status='succeeded', succeeded_job_id=?, result_json=?, "
                   "last_error=NULL,last_error_code=NULL WHERE pending_id=? AND queue_status IN ('running','publishing')",
                   (job_id, json.dumps(receipt), pending_id))
    return True


def settle(server, idx, row):
    options = None
    pending_id = row["pending_id"]
    try:
        if row.get("source") and not row.get("detail"):
            persisted = CaptureOptions.from_mode(row.get("long_video_mode"))
            detail = persisted.detail if persisted.special else requested_detail(server, None)
            with idx.write_transaction() as db:
                db.execute("UPDATE pending_yoinks SET detail=coalesce(detail,?) WHERE pending_id=?", (detail, pending_id))
                row = dict(row, detail=db.execute("SELECT detail FROM pending_yoinks WHERE pending_id=?", (pending_id,)).fetchone()[0])
        options = CaptureOptions.from_mode(row["long_video_mode"], row["detail"])
        # After a crash, publication can already have finished.
        previous = json.loads(row.get("result_json") or "{}")
        continuation = previous.get("remaining_video_url")
        text_id = previous.get("text_item_id")
        repair = {}
        existing = None
        if not continuation and not row.get("session_id"):
            existing = saved_match(server.DATA_ROOT, row["url"])
            item_id = (existing or {}).get("item_id")
            saved = idx.get_yoink(item_id) if item_id else None
            if saved and (target := x_video_target(row["url"], existing, saved)):
                continuation, text_id = target, item_id
                with idx.write_transaction() as db:
                    db.execute("UPDATE pending_yoinks SET result_json=? WHERE pending_id=? AND queue_status='running'",
                               (json.dumps({"remaining_video_url": target, "text_item_id": text_id}), pending_id))
            elif saved:
                retry = (row["detail"] == "light" and not row["shelf"]
                         and "transcript" in existing.get("missing", ()) and _caption_needs_retry(server, saved))
                if options.special and _matches_options(server, saved, options):
                    return finish_row(idx, pending_id, existing, transcript_reader=server._research_library_transcript)
                if (options.special or needs_refresh(existing, saved, row["shelf"], row["detail"], retry=retry)
                        or (requires_transcript(row, server.DATA_ROOT, pending_id)
                            and not server._research_library_transcript(item_id))):
                    if x_post_ids(saved) and not options.special:
                        repair.update(repairs(idx, existing, saved, row["shelf"], row["detail"], retry=retry))
                    else:
                        repair[item_id] = (saved.get("metadata_json"), saved.get("yoinked_at"))
                    existing = None
        if options.special:
            if continuation or row.get("session_id"):
                raise ValueError("Video save options cannot be used for this queue entry.")
            handler = object.__new__(server.Handler)
            args = dict(url=capture_url(row["source"], row["url"]), interval=row["interval_seconds"], **options.fields())
            if row["shelf"]:
                args["shelf"] = row["shelf"]
            with idx.capture_writer(pending_id, repair=repair):
                group = getattr(local, "capture", None)
                if group is not None:
                    group["repair"] = repair
                _, result = server._handler_reply(handler, handler._handle_extract, args)
                if result.get("video_id"):
                    result["item_id"] = result["video_id"]
        elif row.get("session_id"):
            handler = object.__new__(server.Handler)
            session_save = partial(handler._handle_session_add, pending_id=pending_id)
            _, result = server._handler_reply(handler, session_save, {
                "session_id": row["session_id"], "url": capture_url(row["source"], row["url"]),
                "interval": row["interval_seconds"]})
        elif continuation:
            existing = saved_match(server.DATA_ROOT, continuation, video=True)
            saved = idx.get_yoink(existing["item_id"]) if existing and existing.get("item_id") else None
            if existing:
                repair = repairs(idx, existing, saved, row["shelf"], row["detail"])
                if not repair and not _misses_video(existing, saved):
                    return finish_row(idx, pending_id, existing, transcript_reader=server._research_library_transcript)
            handler = object.__new__(server.Handler)
            handler.agent_light = row["detail"] == "light"
            with idx.capture_writer(pending_id, repair=repair):
                group = getattr(local, "capture", None)
                if group is not None:
                    group["repair"] = repair
                _, result = server._capture_x_video(handler, {
                    "shelf": row["shelf"], "interval": row["interval_seconds"],
                    **({"long_video_mode": row["long_video_mode"]}
                       if row["long_video_mode"] in ("chunked", "lite") else {})}, continuation)
                if result.get("video_id"):
                    result["item_id"] = result["video_id"]
                if text_id:
                    result["x_text"] = {"video_id": text_id}
                    if not result.get("ok"):
                        result = {"ok": True, "partial": True, "item_id": text_id, "video": result,
                                  "partial_reason": "The post text saved, but the video did not."}
                elif (result.get("video") or {}).get("ok") is False:
                    result["partial"] = True  # some of the post's videos saved
        elif existing:
            return finish_row(idx, pending_id, existing, transcript_reader=server._research_library_transcript)
        else:
            registry = server._mcp_tools_module()
            name, key = server._capture_tools()[row["source"]]
            args = {key: capture_url(row["source"], row["url"])}
            if row["shelf"]:
                args["shelf"] = row["shelf"]
            if row["detail"] and "detail" in registry.TOOL_REGISTRY[name].input_schema["properties"]:
                args["detail"] = row["detail"]
            with idx.capture_writer(pending_id, repair=repair):
                group = getattr(local, "capture", None)
                if group is not None:
                    group["repair"] = repair
                result = registry.call_tool(name, args)
    except Exception as exc:
        result = {"ok": False, "code": "network" if isinstance(exc, OSError) else "save_failed",
                  "error": str(exc)}
    group = getattr(local, "capture", None) or {}
    if group.get("existing") and not row.get("session_id") and options and not options.special:
        return finish_row(idx, pending_id, group["existing"], transcript_reader=server._research_library_transcript)
    stop = getattr(local, "stop", None)
    if stop is not None and stop.is_set() and idx.pending_status(pending_id) == "running":
        return idx.defer_pending(pending_id, server._now_iso())
    pause = (getattr(local, "capture", None) or {}).get("defer")
    if pause:
        return idx.defer_pending(pending_id, pause.retry_at(datetime.now()))
    receipt = {k: result[k] for k in ("ok", "already_saved", "item_id", "title", "url", "shelf", "source_type",
                                        "detail", "original_language", "highlights", "caption_language",
                                        "contact_sheet", "highlight_frames", "transcript_source", "completeness",
                                        "missing", "caption_coverage", "shelves", "files_not_updated", "x_text",
                                        "x_videos", "partial",
                                        "partial_reason", "code", "retryable", "queued") if k in result}
    if receipt.get("x_videos"):
        # Which video is where, and why one failed. Paths stay out of the queue.
        receipt["x_videos"] = {k: v if not isinstance(v, list) else [
            {name: server._sanitize_error(str(entry[name])) if name == "error" else entry[name]
             for name in ("video_id", "title", "url", "pending_id", "code", "error") if entry.get(name) is not None}
            for entry in v] for k, v in receipt["x_videos"].items()}
    video = result.get("video") or {}
    if video:
        receipt["video"] = {k: video[k] for k in ("ok", "url", "queued", "pending_id", "reason", "code", "retryable")
                            if k in video}
    video_pending = video.get("queued") and video.get("pending_id") == pending_id
    if result.get("ok") and not result.get("queued") and not result.get("partial") and not video_pending:
        return finish_row(idx, pending_id, receipt, result.get("job_id"),
                          transcript_reader=server._research_library_transcript,
                          caption_reason=result.get("captions_skipped_reason") if not row.get("session_id") else None)
    code = result.get("code") or result.get("reason") or "save_failed"
    if code == "live_stream":
        due = datetime.now() + timedelta(seconds=server._LIVE_RETRY_INTERVAL_SEC)
        return idx.defer_pending(pending_id, due.isoformat(timespec="seconds"))
    if video_pending or result.get("partial"):
        code = video.get("code") or video.get("reason") or ("busy" if video_pending else code)
    code = {"youtube_bot_check": "bot_check", "capture_busy": "busy", "youtube_rate_limit": "rate_limited"}.get(code, code)
    if isinstance(result.get("retry_after_seconds"), int):
        receipt["retry_after_seconds"] = result["retry_after_seconds"]
    error = result.get("error") or result.get("partial_reason") or code
    if isinstance(error, dict):  # a platform refusal, with install steps longer than the usual limit
        error = error.get("message") or code
    message = server._sanitize_error(str(error), max_len=500)
    with idx.write_transaction() as db:
        stored = db.execute("SELECT result_json FROM pending_yoinks WHERE pending_id=?", (pending_id,)).fetchone()
        _record_failure(db, pending_id, row["attempt_count"], receipt, code, message, stored[0] if stored else None)
    return True


def _record_failure(db, pending_id, prior_attempts, receipt, code, message, previous):
    attempts = prior_attempts + 1
    delay = RETRIES.get(code)
    retry = delay and attempts < 5
    wait = delay[attempts - 1] if retry else 0
    if retry and code in ("bot_check", "rate_limited"):
        # Wait out the refusal's own hint (a known cooldown or YouTube's hour
        # on this session) so the next try does not spend an attempt early.
        hint = receipt.get("retry_after_seconds")
        wait = max(wait, min(hint, delay[-1]) if type(hint) is int and hint > 0 else 0)
    when = datetime.now() + timedelta(seconds=wait)
    pending_result = json.loads(previous or "{}")
    for key in ("require_transcript", "text_item_id", "remaining_video_url"):
        if pending_result.get(key):
            receipt[key] = pending_result[key]
    db.execute("UPDATE pending_yoinks SET status=?, attempt_count=?, last_error_code=?, "
               "last_error=?, retry_after=?, result_json=? WHERE pending_id=? AND queue_status IN ('running','publishing')",
               ("pending" if retry else "failed", attempts, "gave_up" if delay and not retry else code,
                message, when.isoformat(timespec="seconds"), json.dumps(receipt), pending_id))


def control(idx, action, ids=(), *, every=False):
    if action in ("pause", "resume", "clear"):
        with idx.write_transaction() as db:
            if action == "clear":
                changed = db.execute("DELETE FROM pending_yoinks WHERE queue_status='succeeded'").rowcount
            else:
                changed = db.execute("UPDATE capture_queue_control SET paused=? WHERE id=1",
                                     (action == "pause",)).rowcount
        return {"ok": True, "changed": changed, "action": action}
    keys = {shelf_router.lookup_key(i) for i in ids}
    numbers = {i for i in ids if i.isdecimal()}
    with idx.read_snapshot() as db:
        states = ("failed",) if every and action == "retry" else (
            ("pending", "failed") if action == "retry" else ("pending", "running"))
        rows = list(db.execute("SELECT pending_id,url,lookup_key,status FROM capture_queue_rows"))
        targets = [r["pending_id"] for r in rows if r["status"] in states and
                   (every or str(r["pending_id"]) in numbers or
                    (r["lookup_key"] or shelf_router.lookup_key(r["url"])) in (keys - {None}))]
    change = idx.cancel_pending if action == "cancel" else idx.retry_pending_now
    return {"ok": True, "action": action, "changed": sum(change(i) for i in targets)}


def status(server, ns):
    import uoink_agent_runtime
    idx = server._get_index()
    with idx.read_snapshot() as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM capture_queue_rows ORDER BY pending_id DESC")]
        paused = db.execute("SELECT paused FROM capture_queue_control").fetchone()[0]
        extra = {}
        for member in db.execute("SELECT pending_id,shelf FROM pending_capture_shelves ORDER BY rowid"):
            extra.setdefault(member["pending_id"], []).append(member["shelf"])
        for row in rows:
            row["shelves"] = shelf_router.shelf_names(row["shelf"], extra.get(row["pending_id"]))
    requested_shelf = getattr(ns, "shelf", None)
    if requested_shelf:
        rows = [r for r in rows if any(shelf_router.shelf_key(s) == shelf_router.shelf_key(
            shelf_router.clean_shelf_name(requested_shelf)) for s in r["shelves"])]
    counts = Counter(r["status"] for r in rows)
    states = dict.fromkeys(STATE.values(), 0)
    for r in rows:
        try:
            options = CaptureOptions.from_mode(r["long_video_mode"], r["detail"])
        except ValueError:
            r.update(option_error="invalid_capture_options", reason="invalid_capture_options")
        else:
            if options.special:
                r.update(options.fields())
        r["queue_state"] = STATE[r["status"]]
        states[r["queue_state"]] += 1
        raw_result = r.pop("result_json", None)
        r["result"] = json.loads(raw_result) if raw_result else None
        if r["source"] and r["status"] == "pending":
            r.update(last_error=None, reason=r.get("option_error") or r["last_error_code"])
        elif r["last_error"] == "capture_busy":
            r.update(last_error=None, reason="capture_busy")
        elif r["last_error"]:
            r["last_error"] = server._sanitize_error(r["last_error"])
    waiting = [r for r in rows if r["status"] == "pending"]
    now = time.time()
    running = [r for r in rows if r["status"] in ("running", "publishing")]
    for row in running:
        row["elapsed_seconds"] = max(0, int(now - datetime.fromisoformat(row["started_at"] or row["queued_at"]).timestamp()))
    pacer = server._get_youtube_pacer().status() if hasattr(server, "_get_youtube_pacer") else {}
    gap = pacer.get("gap_seconds", 60)
    next_youtube = pacer.get("next_allowed_at", 0)
    next_item = None
    cursor = now
    # ETA measures time to the last start. Only YouTube work consumes a pace interval.
    remaining = sorted(waiting, key=lambda r: (PRIORITY[r["priority"]], r["queued_at"], r["pending_id"]))
    youtube_times = []
    first = math.inf
    for row in remaining:
        key = row["lookup_key"] or shelf_router.lookup_key(row["url"]) or ""
        due = max(now, datetime.fromisoformat(row["retry_after"]).timestamp())
        if key.startswith("yt:"):
            due = max(due, next_youtube)
            youtube_times.append(due)
        if due < first:
            first = due
            next_item = dict(row, starts_at=datetime.fromtimestamp(due).isoformat(timespec="seconds"))
        cursor = max(cursor, due)
    for due in sorted(youtube_times):
        start = max(next_youtube, due)
        cursor = max(cursor, start)
        next_youtube = start + gap
    foreground_active = (waiting and not running and hasattr(server, "DATA_ROOT")
                         and CaptureLock.in_use(server.DATA_ROOT, "foreground-queue"))
    reason = None
    if paused:
        reason = "paused_by_user"
    elif (waiting and not running and hasattr(server, "DATA_ROOT")
          and not foreground_active
          and not uoink_agent_runtime.helper_running(server)):
        reason = "helper_not_running"
    elif not foreground_active and not running and next_item and pacer.get("reason") in ("bot_check", "rate_limited") and all(
            (r["lookup_key"] or shelf_router.lookup_key(r["url"]) or "").startswith("yt:") for r in waiting):
        reason = pacer["reason"]
    filtered = [r for r in rows if (r["status"] == "failed" if getattr(ns, "failed", False)
                                    else ns.all or r["status"] in ACTIVE)]
    return {"ok": True, "counts": dict(counts), "state_counts": states, "running": running[0] if running else None,
            "next": next_item, "next_retry_at": min((r["retry_after"] for r in waiting), default=None),
            "queue": filtered[:ns.limit], "paused_reason": reason, "eta_seconds": math.ceil(cursor-now),
            "pacer": pacer}


@lru_cache(maxsize=8)
def profile_pacer(root, gap, clock_override):
    # Include the isolated clock selection in the cache identity.
    return YoutubePacer(root, gap)


class PacerWait(RuntimeError):
    def __init__(self, reason, seconds=1):
        # People read this on saved-later rows and in Activity; code reads .reason.
        super().__init__({
            "busy": "Waiting for another YouTube save to finish.",
            "pace": "Waiting a moment between YouTube saves.",
            "rate_limited": "YouTube asked Uoink to slow down. This save waits, then tries again.",
            "bot_check": "YouTube is checking for bots. This save waits, then tries again.",
        }.get(reason, "This YouTube save is waiting its turn."))
        self.reason = reason
        self.seconds = max(1, math.ceil(seconds))

    def retry_at(self, now):
        # Queue timestamps have second precision. Never round an admission down.
        return datetime.fromtimestamp(math.ceil(now.timestamp() + self.seconds)).isoformat(timespec="seconds")


class YoutubePacer:
    """Serialize YouTube children across interpreters. Release the state lock before starting the network request."""
    def __init__(self, root, gap=60, *, clock=None, jitter=None):
        self.root = Path(root)
        self.path = self.root / "youtube-pacer.json"
        self.base = gap
        self.clock = clock or time.time
        clock_file = os.getenv("UOINK_TEST_PACER_CLOCK")
        if clock_file:
            import uoink_install_isolation as isolation
            binding = isolation.current_binding()
            if not binding or self.root.resolve() != binding.profile.resolve():
                raise ValueError("The test clock needs an isolated profile.")
            path = (self.root / "test-clock").resolve()
            if Path(clock_file).resolve() != path or path.parent != self.root.resolve():
                raise ValueError("The test clock must be inside the isolated data directory.")
            self.clock = lambda: float(path.read_text(encoding="ascii"))
        self.jitter = jitter or (lambda: random.uniform(0, .2))

    @contextmanager
    def state(self, write=False, *, best_effort=False):
        # os.replace publishes a complete snapshot. Readers can use the last
        # committed state even while another process is preparing its update.
        lock = CaptureLock.try_acquire(self.root, "youtube-pacer-state") if write else None
        if write and not lock:
            if best_effort:
                logging.getLogger(__name__).warning("Could not record YouTube outcome: pacing state busy")
                yield {}
                return
            raise PacerWait("busy")
        try:
            try:
                with self.path.open("rb") as stream:
                    raw = stream.read(16385)
                if len(raw) > 16384:
                    raise ValueError("file too large")
                state = json.loads(raw)
                now = self.clock()
                def number(value, low, high):
                    return type(value) in (int, float) and low <= value <= high
                if (not isinstance(state, dict)
                        or not number(state.get("next", 0), 0, now + 900)
                        or not number(state.get("until", 0), 0, now + 1800)
                        or not number(state.get("multiplier", 1), 1, 900)
                        or type(state.get("clean", 0)) is not int or not 0 <= state.get("clean", 0) < 10
                        or state.get("reason") not in (None, "bot_check", "rate_limited")
                        or not isinstance(state.get("hits", []), list)
                        or any(not number(t, 0, now) for t in state.get("hits", []))
                        or ("updated" in state and not number(state["updated"], now - 86400, now))):
                    raise ValueError("invalid pacing values or clock change")
            except FileNotFoundError:
                state = {}
            except (OSError, ValueError, RecursionError) as exc:
                logging.getLogger(__name__).warning("Ignoring YouTube pacing state (%s)", type(exc).__name__)
                state = {}
            before = state.copy()
            yield state
            if write and state != before:
                state["updated"] = self.clock()
                temp = self.path.with_suffix(".tmp")
                try:
                    temp.write_text(json.dumps(state), encoding="utf-8")
                    os.replace(temp, self.path)
                except OSError as exc:
                    logging.getLogger(__name__).warning("Could not update YouTube pacing state (%s)", type(exc).__name__)
                    if not best_effort:
                        raise PacerWait("busy") from exc
        finally:
            if lock:
                lock.release()

    def _gap(self, state):
        multiplier = state.get("multiplier", 1)
        base = self.base or (30 if multiplier > 1 else 0)
        return min(900, base * multiplier)

    def status(self):
        with self.state() as state:
            until = state.get("until", 0)
            blocked = until > self.clock()
            return {"gap_seconds": self._gap(state),
                    "reason": state.get("reason") if blocked else
                              ("after_bot_check" if state.get("multiplier", 1) > 1 else "pace"),
                    "next_allowed_at": max(state.get("next", 0), until),
                    "until": until if blocked else None,
                    "hits": sum(t > self.clock()-900 for t in state.get("hits", []))}

    def refused(self, reason, seconds=None, *, captions=False):
        group = getattr(local, "capture", None)
        if group is not None:
            group["refused"] = True
            if captions:
                group["caption_refused"] = True
        with self.state(True, best_effort=True) as state:
            now = self.clock()
            if state.get("reason") == "bot_check" and state.get("until", 0) > now:
                return
            if reason == "bot_check":
                hits = [t for t in state.get("hits", []) if t > now-900] + [now]
                state.update(hits=hits, clean=0, multiplier=min(900 / max(1, self.base),
                                                               state.get("multiplier", 1)*2))
                state["next"] = max(state.get("next", 0), now + self._gap(state))
                seconds = 1800 if len(hits) >= 3 else 0
            elif seconds is None:
                seconds = 300
            seconds = min(1800, seconds or 0)
            if seconds and now + seconds >= state.get("until", 0):
                state.update(until=now+seconds, reason=reason)

    def clean_save(self):
        with self.state(True, best_effort=True) as state:
            state["clean"] = state.get("clean", 0) + 1
            if state["clean"] >= 10:
                state.update(multiplier=1, clean=0)

    @contextmanager
    def request(self, *, interactive=False, ready=None, check=None, reserve=True, wait=True):
        group = getattr(local, "capture", None)
        waited = False
        start = self.clock()
        while True:
            if check:
                check()
            lock = CaptureLock.try_acquire(self.root, "youtube-network")
            reason, delay = "busy", 1
            if lock:
                try:
                    try:
                        with self.state(write=True) as state:
                            now = self.clock()
                            same_save = group and group.get("single", True) and group.get("admitted")
                            fallback = interactive and same_save and group.get("caption_refused")
                            due = 0 if fallback else state.get("until", 0)
                            if not (interactive or same_save):
                                due = max(due, state.get("next", 0))
                            if due > now:
                                reason = state.get("reason") if state.get("until", 0) > now else "pace"
                                delay = due - now
                            admitted = now >= due and (not ready or ready())
                            if admitted and reserve:
                                state["next"] = now + min(900, self._gap(state) * (1+self.jitter()))
                    except PacerWait as exc:
                        if isinstance(exc.__cause__, OSError):
                            if group is not None:
                                group["defer"] = exc
                            raise
                        admitted = False
                    if admitted:
                        if group is not None:
                            if reserve:
                                group["admitted"] = True
                            if waited:
                                group["waited"] += max(0, self.clock()-start)
                        yield
                        return
                finally:
                    lock.release()
            cooldown = reason in ("bot_check", "rate_limited") and group and group.get("stop_on_cooldown")
            if cooldown or not wait or interactive or ready is not None or getattr(local, "worker", False):
                pause = PacerWait(reason or "busy", delay)
                if group:
                    group["defer"] = pause
                raise pause
            if not waited and group and group.get("cli"):
                print("Waiting for the next YouTube request.", file=sys.stderr, flush=True)
            waited = True
            time.sleep(.1)


@contextmanager
def capture_scope(cli=False, interactive=False):
    previous = getattr(local, "capture", None)
    current = {"cli": cli, "interactive": interactive, "waited": 0., "admitted": False, "refused": False}
    local.capture = current
    try:
        yield current
    finally:
        local.capture = previous


SOURCE_CLASSES = ("video", "page", "reddit", "hn", "x")


_OUTPUT_CHECK_SECONDS = 5
_output_check_lock = threading.Lock()
_output_checks = {}


def _probe_output(root, writable, result):
    try:
        root.mkdir(parents=True, exist_ok=True)
        ok = writable(root)
    except (OSError, ValueError, RuntimeError):
        ok = False
    with _output_check_lock:
        _output_checks.pop(root, None)
    result.set_result(ok)


def check_output(server):
    """One bounded check per active root, shared by concurrent queue workers.

    A disconnected volume can leave a filesystem call waiting in the OS. A
    daemon lets the foreground CLI exit in that case. Keep sharing the same
    check until it finishes, rather than leaking a new thread on every poll.
    """
    root = server.DESKTOP_ROOT
    with _output_check_lock:
        result = _output_checks.get(root)
        if result is None:
            result = Future()
            thread = threading.Thread(target=_probe_output, name="output-check", daemon=True,
                                      args=(root, server._is_writable_dir, result))
            thread.start()
            _output_checks[root] = result
    info = {"output_dir": str(root)}
    try:
        writable = result.result(timeout=_OUTPUT_CHECK_SECONDS)
    except ProbeTimeout:
        return dict(info, ok=False, output_writable=None, code="output_check_timeout",
                    error="The output folder did not respond. Check the drive and try again.")
    if not writable:
        return dict(info, ok=False, output_writable=False, code="output_unwritable",
                    error="Uoink could not write to the output folder. Check permissions and free space.")
    return dict(info, ok=True, output_writable=True)


def worker_pass(server, source_class="video", *, on_blocked=None):
    idx = server._get_index()
    if not idx.queue_work_due(source_class, server._now_iso(), recover_publication=True):
        return False
    lock = CaptureLock.try_acquire(server.DATA_ROOT, "pending-worker-" + source_class)
    if lock is None:
        return False
    try:
        # Do not claim a row, reset interrupted work, or reserve a YouTube
        # slot until this process can actually write to its capture folder.
        output = check_output(server)
        if not output["ok"]:
            if on_blocked:
                on_blocked(output)
            elif time.monotonic() >= getattr(local, "warn_output_after", 0):
                logging.getLogger(__name__).warning("Queue waiting. %s", output["error"])
                local.warn_output_after = time.monotonic() + 60
            return False
        local.worker = True
        idx.reset_running_pending(source_class)
        return server._retry_pending_one(source_class)
    finally:
        local.worker = False
        lock.release()


def grouped_saves(items):
    for item in items:
        with capture_scope():
            yield item


def call_cli_save(server, save, name, args, timing):
    """Retry admission after the save dispatcher has released identity ownership."""
    while True:
        result = save(name, args, server)
        pause = timing.pop("defer", None)
        if (not pause or isinstance(pause.__cause__, OSError) or timing["admitted"] or result.get("ok")
                or not (shelf_router.lookup_key(args.get("url")) or "").startswith("yt:")):
            return result
        try:
            with server._get_youtube_pacer().request(reserve=False,
                    check=lambda: server._raise_if_cancelled(timing["cancel_event"])):
                pass
        except server.PlaylistJobCancelled:
            return {"ok": False, "code": "cancelled", "error": "Capture cancelled."}


def start_text_workers(server, stop=None, source_classes=SOURCE_CLASSES[1:], *, on_blocked=None):
    stop = stop or threading.Event()
    threads = []
    def drain(source_class):
        local.stop = stop
        while not stop.is_set():
            try:
                if worker_pass(server, source_class, on_blocked=on_blocked):
                    continue
            except Exception:
                logging.getLogger(__name__).exception("Queue worker failed for %s", source_class)
            stop.wait(1)
    for source_class in source_classes:
        thread = threading.Thread(target=drain, args=(source_class,), name="queue-" + source_class, daemon=True)
        thread.start()
        threads.append(thread)
    return threads


def current_cancel_event():
    return (getattr(local, "capture", None) or {}).get("cancel_event")


class RowCancellation(threading.Event):
    """The child polling loop can see a cancellation committed by another process."""
    def __init__(self, idx, *, pending_id=None, job_id=None):
        super().__init__()
        self.idx, self.pending_id, self.job_id = idx, pending_id, job_id
        self.stop = getattr(local, "stop", None)

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.is_set():
            if deadline is not None and time.monotonic() >= deadline:
                return False
            super().wait(.1 if deadline is None else min(.1, max(0, deadline - time.monotonic())))
        return True

    def is_set(self):
        if super().is_set():
            return True
        stopping = self.stop is not None and self.stop.is_set()
        if self.pending_id is not None:
            status = self.idx.pending_status(self.pending_id)
            return status == "cancelled" or (stopping and status == "running")
        row = self.idx.get_job(self.job_id)
        return not row or row["status"] == "cancelled"


@contextmanager
def tracked_job(server, url, kind="save", *, cli=False):
    active = getattr(local, "capture", None)
    if active and active.get("kind") == kind:
        yield active
        return
    import uuid
    idx = server._get_index()
    job_id = "cli_" + uuid.uuid4().hex
    lock = CaptureLock.try_acquire(server.DATA_ROOT, job_id)
    if lock is None:
        raise RuntimeError("Could not open the capture job.")
    try:
        with capture_scope(cli=cli) as timing:
            timing.update(kind=kind, single=kind == "save")
            idx.upsert_job({"job_id": job_id, "kind": kind, "status": "running", "title": url,
                            "started_at": server._now_iso(), "metadata_json": json.dumps({"source_url": url})})
            timing["cancel_event"] = RowCancellation(idx, job_id=job_id)
            with (idx.capture_writer(job_id=job_id) if kind == "save" else nullcontext()):
                yield timing
    finally:
        try:
            idx.delete_job(job_id)
        finally:
            lock.release()


def watch_playlist_cancel(server, job_id, event):
    if event is None or getattr(server, "_TOKEN_OWNED", False):
        return
    owner = CaptureLock.try_acquire(server.DATA_ROOT, job_id)
    if owner is None:
        return
    def observe():
        with owner:
            while not event.wait(.5):
                row = server._get_index().get_job(job_id)
                if not row or row["status"] not in ("queued", "running"):
                    return
                if row.get("cancel_requested"):
                    server._cancel_playlist_job(job_id)
                    return
    threading.Thread(target=observe, daemon=True, name="playlist-cancel").start()


def jobs(server, cancel=None):
    import uoink_agent_runtime
    import uoink_cli
    idx = server._get_index()
    resident = uoink_agent_runtime.helper_running(server)
    if cancel:
        if cancel.startswith("queue-") and cancel[6:].isdecimal():
            changed = idx.cancel_pending(int(cancel[6:]))
        elif cancel.startswith("cli_") and CaptureLock.in_use(server.DATA_ROOT, cancel):
            with idx.write_transaction() as db:
                changed = db.execute("UPDATE jobs SET status='cancelled' WHERE job_id=? AND status='running'",
                                     (cancel,)).rowcount
        elif server._is_valid_job_id(cancel):
            if resident:
                try:
                    reply = uoink_cli._helper_post(server, "/jobs/" + cancel + "/cancel", {})
                except (OSError, ValueError):
                    pass
                else:
                    if reply.get("ok") or reply.get("error") != "job not found":
                        return reply
            with idx.write_transaction() as db:
                changed = db.execute("UPDATE jobs SET cancel_requested=1 WHERE job_id=? AND kind='playlist' "
                                     "AND status IN ('queued','running')", (cancel,)).rowcount
        else:
            changed = False
        return {"ok": True} if changed else {"ok": False, "code": "not_found", "error": "No active job with that ID."}
    with idx.read_snapshot() as db:
        records = [dict(r) for r in db.execute("SELECT * FROM jobs WHERE status IN ('running','pending','queued','publishing')")]
        pending = [dict(r) for r in db.execute("SELECT * FROM capture_queue_rows WHERE status IN ('running','publishing')")]
    snapshot = {}
    if resident:
        try:
            snapshot = uoink_cli._helper_post(server, "/jobs", None, timeout=5)
        except (OSError, ValueError):
            resident = False
    result = {}
    for r in records:
        jid = r["job_id"]
        if (not resident or jid.startswith("cli_")) and not CaptureLock.in_use(server.DATA_ROOT, jid):
            continue
        meta = json.loads(r["metadata_json"] or "{}")
        result[jid] = dict(meta, id=jid, kind=r["kind"], title=r["title"], started_at=r["started_at"])
    if resident:
        for job in snapshot.get("jobs", []):
            if job.get("state") not in server._JOB_TERMINAL_STATES:
                result[job["id"]] = job
        for live in snapshot.get("live_captures", []):
            jid = live.get("id") or live.get("capture_ref") or live.get("source_url")
            result[jid] = dict(live, id=jid, kind="save")
    for row in pending:
        jid = "queue-" + str(row["pending_id"])
        result[jid] = {"id": jid, "kind": "queue_item", "source_url": row["url"], "phase": row["status"],
                       "started_at": row["started_at"] or row["queued_at"]}
    now = time.time()
    for job in result.values():
        job["elapsed_seconds"] = max(0, int(now-datetime.fromisoformat(job["started_at"]).timestamp())) if job.get("started_at") else None
        job["phase"] = job.get("current_video_phase") or job.get("phase")
        job["kind"] = {"single": "save", "podcast_transcribe": "transcription",
                       "retranscribe": "transcription"}.get(job["kind"], job["kind"])
    return {"ok": True, "jobs": list(result.values())}


def foreground(server):
    import signal
    idx = server._get_index()
    lock = CaptureLock.try_acquire(server.DATA_ROOT, "foreground-queue")
    if lock is None:
        return {"ok": False, "code": "busy", "error": "A foreground queue is already running."}
    stop = threading.Event()
    threads = []
    handlers = {}
    blocked = []

    def stop_on_blocked(output):
        blocked.append(output)
        stop.set()

    try:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, getattr(signal, "SIGBREAK", None)):
                if sig is not None:
                    handlers[sig] = signal.signal(sig, lambda *_: stop.set())
        with tracked_job(server, "Foreground capture queue", "queue_run") as job:
            previous_due = None
            while not stop.is_set() and not job["cancel_event"].is_set():
                overview = idx.pending_counts()
                if overview["paused"]:
                    return {"ok": True, "message": "Queue is paused."}
                if not any(overview["counts"].get(s) for s in ACTIVE):
                    return {"ok": True, "message": "Queue empty."}
                if not threads:
                    threads = start_text_workers(server, stop, SOURCE_CLASSES, on_blocked=stop_on_blocked)
                due = overview["next_retry_at"]
                if due and due > server._now_iso() and due != previous_due:
                    print("Next queued retry at " + due, file=sys.stderr, flush=True)
                    previous_due = due
                stop.wait(.25)
            if blocked:
                return blocked[0]
            return {"ok": True, "message": "Stopped. Remaining rows are saved."}
    finally:
        stop.set()
        for thread in threads:
            thread.join()
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        lock.release()
