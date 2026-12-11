"""Durable capture list and YouTube admission shared by helper and CLI."""
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import random
import sys
import threading
import time

import library_lookup
import shelf_router
from source_subscriptions import CaptureLock


ACTIVE = ("pending", "running", "publishing")
STATE = {"pending": "waiting", "publishing": "running", "running": "running",
         "succeeded": "done", "cancelled": "cancelled", "failed": "failed"}
PRIORITY = {"high": 0, "normal": 1, "low": 2}
RETRIES = {"busy": (60, 120, 240, 480), "network": (60, 120, 240, 480),
           "bot_check": (1800, 3600, 14400, 14400), "rate_limited": (300, 1200, 3600, 3600)}
local = threading.local()


def add(server, urls, shelf, detail, priority):
    idx = server._get_index()
    # Read through the same snapshot/sidecar code as 'has'. The write reservation
    # also closes the race with another adder or a save publishing its index row.
    results = []
    with idx.write_transaction() as db:
        lookup = library_lookup.lookup_library(urls)
        if not lookup["ok"]:
            return lookup
        active = {r["lookup_key"] or shelf_router.lookup_key(r["url"]): r["pending_id"]
                  for r in db.execute("SELECT pending_id, url, lookup_key FROM pending_yoinks "
                                      "WHERE status IN ('pending','running','publishing')")}
        now = server._now_iso()
        for url, match in zip(urls, lookup["results"], strict=True):
            result = {"url": url}
            results.append(result)
            key = shelf_router.lookup_key(url)
            if match["saved"]:
                result.update(status="already_saved")
                continue
            if key and key in active:
                result.update(status="already_queued", pending_id=active[key])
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
                             "(url,interval_seconds,queued_at,retry_after,status,source,lookup_key,shelf,detail,priority) "
                             "VALUES (?,30,?,?,'pending',?,?,?,?,?)",
                             (route["canonical"], now, now, route["source"], key, shelf, detail, priority))
            active[key] = cur.lastrowid
            result.update(status="queued", pending_id=cur.lastrowid)
    summary = Counter(r["status"] for r in results)
    import uoink_agent_runtime
    running = uoink_agent_runtime.helper_running(server)
    out = {"ok": not summary["rejected"], "results": results, "summary": dict(summary), "helper_running": running}
    if not running:
        out["message"] = "The queue will start when Uoink is open."
    if summary["rejected"]:
        out.update(error="One or more links were rejected.", code="rejected")
    return out


def settle(server, idx, row):
    registry = server._mcp_tools_module()
    pending_id = row["pending_id"]
    try:
        # After a crash, publication can already have finished.
        previous = library_lookup.lookup_library([row["url"]])
        if not previous["ok"]:
            result = dict(previous, code="busy")
        elif previous["results"][0]["saved"] and not row.get("result_json") and not row.get("last_error_code"):
            matches = previous["results"][0].get("items") or [{}]
            result = dict(matches[0], ok=True)
        else:
            name, key = server._capture_tools()[row["source"]]
            args = {key: row["url"]}
            if row["shelf"]:
                args["shelf"] = row["shelf"]
            if row["detail"] and "detail" in registry.TOOL_REGISTRY[name].input_schema["properties"]:
                args["detail"] = row["detail"]
            with idx.capture_writer(pending_id):
                result = registry.call_tool(name, args)
    except Exception as exc:
        result = {"ok": False, "code": "network" if isinstance(exc, OSError) else "save_failed",
                  "error": str(exc)}
    receipt = {k: result[k] for k in ("ok", "item_id", "title", "url", "shelf", "source_type",
                                        "partial", "partial_reason", "code", "retryable", "queued") if k in result}
    video = result.get("video") or {}
    if video:
        receipt["video"] = {k: video[k] for k in ("ok", "queued", "pending_id", "reason", "code", "retryable")
                            if k in video}
    video_pending = video.get("queued") and video.get("pending_id") == pending_id
    if result.get("ok") and not result.get("queued") and not result.get("partial") and not video_pending:
        with idx.write_transaction() as db:
            db.execute("UPDATE pending_yoinks SET status='succeeded', succeeded_job_id=?, result_json=?, "
                       "last_error=NULL,last_error_code=NULL WHERE pending_id=? AND status IN ('running','publishing')",
                       (result.get("job_id"), json.dumps(receipt), pending_id))
        return True
    code = result.get("code") or result.get("reason") or "save_failed"
    if video_pending:
        code = video.get("code") or video.get("reason") or "busy"
    code = {"youtube_bot_check": "bot_check", "capture_busy": "busy", "youtube_rate_limit": "rate_limited"}.get(code, code)
    attempts = row["attempt_count"] + 1
    retry_code = (result.get("video") or {}).get("code") if result.get("partial") else code
    delay = RETRIES.get(retry_code)
    retry = delay and attempts < 5
    when = datetime.now() + timedelta(seconds=delay[attempts - 1] if retry else 0)
    message = server._sanitize_error(str(result.get("error") or result.get("partial_reason") or code))
    with idx.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET status=?, attempt_count=?, last_error_code=?, "
                   "last_error=?, retry_after=?, result_json=? WHERE pending_id=? AND status IN ('running','publishing')",
                   ("pending" if retry else "failed", attempts, "gave_up" if delay and not retry else code,
                    message, when.isoformat(timespec="seconds"), json.dumps(receipt), pending_id))
    return True


def control(idx, action, ids=(), *, every=False):
    if action in ("pause", "resume", "clear"):
        with idx.write_transaction() as db:
            if action == "clear":
                changed = db.execute("DELETE FROM pending_yoinks WHERE status='succeeded'").rowcount
            else:
                changed = db.execute("UPDATE capture_queue_control SET paused=? WHERE id=1",
                                     (action == "pause",)).rowcount
        return {"ok": True, "changed": changed, "action": action}
    keys = {shelf_router.lookup_key(i) for i in ids if not i.isdecimal()}
    numbers = {i for i in ids if i.isdecimal()}
    with idx.read_snapshot() as db:
        states = ("failed",) if every and action == "retry" else (
            ("pending", "failed") if action == "retry" else ("pending", "running"))
        rows = list(db.execute("SELECT pending_id,url,lookup_key,status FROM pending_yoinks"))
        targets = [r["pending_id"] for r in rows if r["status"] in states and
                   (every or str(r["pending_id"]) in numbers or
                    (r["lookup_key"] or shelf_router.lookup_key(r["url"])) in (keys - {None}))]
    change = idx.cancel_pending if action == "cancel" else idx.retry_pending_now
    return {"ok": True, "action": action, "changed": sum(change(i) for i in targets)}


def status(server, ns):
    import uoink_agent_runtime
    idx = server._get_index()
    with idx.read_snapshot() as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM pending_yoinks ORDER BY pending_id DESC")]
        paused = db.execute("SELECT paused FROM capture_queue_control").fetchone()[0]
    requested_shelf = getattr(ns, "shelf", None)
    if requested_shelf:
        rows = [r for r in rows if shelf_router.shelf_key(r["shelf"] or "") == shelf_router.shelf_key(requested_shelf)]
    counts = Counter(r["status"] for r in rows)
    states = dict.fromkeys(STATE.values(), 0)
    for r in rows:
        states[STATE[r["status"]]] += 1
        raw_result = r.pop("result_json", None)
        r["result"] = json.loads(raw_result) if raw_result else None
        if r["last_error"] == "capture_busy":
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
    reason = None
    if paused:
        reason = "paused_by_user"
    elif hasattr(server, "DATA_ROOT") and not uoink_agent_runtime.helper_running(server):
        reason = "helper_not_running"
    elif next_item and cursor >= now and pacer.get("reason") in ("bot_check", "rate_limited") and all(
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


class YoutubePacer:
    """Serialize YouTube children across interpreters. Never hold the state lock over I/O."""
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
    def state(self, write=False):
        lock = CaptureLock.acquire(self.root, "youtube-pacer-state", timeout=5, interval=.02)
        if not lock:
            raise RuntimeError("YouTube pacing state is busy.")
        try:
            try:
                state = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                state = {}
            before = state.copy()
            yield state
            if write and state != before:
                temp = self.path.with_suffix(".tmp")
                temp.write_text(json.dumps(state), encoding="utf-8")
                os.replace(temp, self.path)
        finally:
            lock.release()

    def _gap(self, state):
        return min(900, self.base * state.get("multiplier", 1))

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

    def refused(self, reason, seconds=None):
        group = getattr(local, "capture", None)
        if group is not None:
            group["refused"] = True
        with self.state(True) as state:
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
            if seconds and now + seconds >= state.get("until", 0):
                state.update(until=now+seconds, reason=reason)

    def clean_save(self):
        with self.state(True) as state:
            state["clean"] = state.get("clean", 0) + 1
            if state["clean"] >= 10:
                state.update(multiplier=1, clean=0)

    @contextmanager
    def request(self, *, interactive=False, ready=None, check=None):
        group = getattr(local, "capture", None)
        waited = False
        start = self.clock()
        while True:
            if check:
                check()
            lock = CaptureLock.try_acquire(self.root, "youtube-network")
            if lock:
                try:
                    with self.state(True) as state:
                        now = self.clock()
                        same_save = group and group.get("single", True) and group.get("admitted")
                        due = state.get("until", 0)
                        if not (interactive or same_save):
                            due = max(due, state.get("next", 0))
                        admitted = now >= due and (not ready or ready())
                        if admitted:
                            state["next"] = now + min(900, self._gap(state) * (1+self.jitter()))
                    if admitted:
                        if group is not None:
                            group["admitted"] = True
                            if waited:
                                group["waited"] += max(0, self.clock()-start)
                        yield
                        return
                finally:
                    lock.release()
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
_recovered = set()


def worker_pass(server, source_class="video"):
    key = (server.DATA_ROOT, source_class)
    idx = server._get_index()
    if not idx.queue_work_due(source_class, server._now_iso(), recover_publication=key not in _recovered):
        return False
    lock = CaptureLock.try_acquire(server.DATA_ROOT, "pending-worker-" + source_class)
    if lock is None:
        return False
    try:
        idx.reset_running_pending(source_class, publication=key not in _recovered)
        _recovered.add(key)
        return server._retry_pending_one(source_class)
    finally:
        lock.release()


def start_text_workers(server, stop=None):
    import logging
    stop = stop or threading.Event()
    def drain(source_class):
        while not stop.is_set():
            try:
                if worker_pass(server, source_class):
                    continue
            except Exception:
                logging.getLogger(__name__).exception("Queue worker failed for %s", source_class)
            stop.wait(1)
    for source_class in SOURCE_CLASSES[1:]:
        threading.Thread(target=drain, args=(source_class,), name="queue-" + source_class, daemon=True).start()
    return stop


class RowCancellation:
    """The child polling loop can see a cancellation committed by another process."""
    def __init__(self, idx, *, pending_id=None, job_id=None):
        self.idx, self.pending_id, self.job_id = idx, pending_id, job_id

    def is_set(self):
        if self.pending_id is not None:
            return self.idx.pending_status(self.pending_id) == "cancelled"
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
            yield timing
    finally:
        try:
            idx.delete_job(job_id)
        finally:
            lock.release()


def watch_playlist_cancel(server, job_id, event):
    if event is None or getattr(server, "_TOKEN_OWNED", False):
        return
    def observe():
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
        elif cancel.startswith("cli_"):
            with idx.write_transaction() as db:
                changed = db.execute("UPDATE jobs SET status='cancelled' WHERE job_id=? AND status='running'",
                                     (cancel,)).rowcount
        elif server._is_valid_job_id(cancel):
            if resident:
                reply = uoink_cli._helper_post(server, "/jobs/" + cancel + "/cancel", {})
                if reply.get("ok") or reply.get("error") != "job not found":
                    return reply
            with idx.write_transaction() as db:
                changed = db.execute("UPDATE jobs SET cancel_requested=1 WHERE job_id=? AND kind='playlist' "
                                     "AND status IN ('queued','running')", (cancel,)).rowcount
        else:
            changed = False
        return {"ok": True} if changed else {"ok": False, "code": "not_found", "error": "No active job with that ID."}
    with idx.read_snapshot() as db:
        records = [dict(r) for r in db.execute("SELECT * FROM jobs WHERE status IN ('running','pending','queued')")]
        pending = [dict(r) for r in db.execute("SELECT * FROM pending_yoinks WHERE status IN ('running','publishing')")]
    result = {}
    for r in records:
        jid = r["job_id"]
        if jid.startswith("cli_") and not CaptureLock.in_use(server.DATA_ROOT, jid):
            continue
        meta = json.loads(r["metadata_json"] or "{}")
        result[jid] = dict(meta, id=jid, kind=r["kind"], title=r["title"], started_at=r["started_at"])
    if resident:
        snapshot = uoink_cli._helper_post(server, "/jobs", None, timeout=5)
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
    stop = start_text_workers(server)
    try:
        while True:
            if worker_pass(server):
                continue
            counts = server._get_index().pending_counts()["counts"]
            if not any(counts.get(s) for s in ACTIVE):
                return {"ok": True, "message": "Queue empty."}
            time.sleep(.25)
    except KeyboardInterrupt:
        return {"ok": True, "message": "Stopped. Remaining rows are saved."}
    finally:
        stop.set()
