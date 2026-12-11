"""Queue regressions exercised through the same entry points as clients."""
import json
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

import capture_queue as cq
import index
import server
import uoink_mcp_tools as registry
from tests.test_capture_queue_lane import command, queue
from tests.test_rate_limit_backoff import URL, retry_queue


def post(path, body):
    handler = object.__new__(server.Handler)
    handler.path = path
    handler._reject_bad_host = lambda: False
    handler._require_token = lambda: True
    handler._read_json_body = lambda **kwargs: body
    replies = []
    handler._send_json = lambda status, reply: replies.append((status, reply))
    handler.do_POST()
    return replies.pop()


def isolate_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SESSIONS_ROOT", server.DESKTOP_ROOT / "_sessions")
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    monkeypatch.setattr(server._platform, "capability_refusal", lambda _: None)


def refuse_metadata(root, monkeypatch, reason):
    clock = [1000]
    pacer = cq.YoutubePacer(root, clock=lambda: clock[0], jitter=lambda: 0)
    for _ in range(3):
        pacer.refused(reason)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(cq.time, "sleep", lambda _: pytest.fail("slept during admission"))

    def fetch(*args, **kwargs):
        with server._youtube_network_slot(kwargs.get("cancel_event")):
            pytest.fail("started a request during cooldown")

    monkeypatch.setattr(server, "_fetch_metadata", fetch)
    return pacer


@pytest.mark.parametrize("close_first", [False, True])
@pytest.mark.parametrize("reason,expected", [("bot_check", "youtube_bot_check"),
                                           ("rate_limited", "youtube_rate_limit")])
def test_session_post_defers_and_completes_in_original_session(retry_queue, tmp_path, monkeypatch, reason, expected, close_first):
    isolate_sessions(tmp_path, monkeypatch)
    pacer = refuse_metadata(tmp_path, monkeypatch, reason)
    status, opened = post("/session/start", {"name": "Field notes"})
    assert status == 200
    sid = opened["session_id"]
    body = {"url": URL, "interval": 40, "session_id": sid}
    status, reply = post("/session/add", body)
    assert status == 200 and reply["ok"] and reply["queued"], reply
    assert reply["reason"] == expected and reply["session_id"] == sid and reply["video_count"] == 0
    pid = reply["pending_id"]
    row = retry_queue.index.get_pending(pid)
    assert row["attempt_count"] == 0 and row["retry_after"] == reply["retry_after"]
    assert datetime.fromisoformat(row["retry_after"]) == retry_queue.now + timedelta(seconds=reply["retry_after_seconds"])
    assert reply["retry_after_seconds"] >= pacer.status()["until"] - 1000
    assert post("/session/add", body)[1]["pending_id"] == pid
    retry_queue.record_job.assert_not_called()
    retry_queue.extract.assert_not_called()
    assert not server._read_session(sid)["videos"]

    if close_first:
        monkeypatch.setattr(server, "maybe_toast", lambda *args: None)
        assert post("/session/close", {"session_id": sid})[1]["ok"]
        assert post("/session/start", {"name": "New session"})[1]["ok"]

    assert not cq.worker_pass(server, "video")
    pacer.clock = lambda: 1000 + reply["retry_after_seconds"]
    def metadata(*args, **kwargs):
        with server._youtube_network_slot(None):
            return {"id": "abcdef12345", "title": "Fixture"}
    monkeypatch.setattr(server, "_fetch_metadata", metadata)
    def save(url, interval, target, **kwargs):
        assert interval == 40 and target.parent == server._session_folder(sid)
        (target / "yoink.md").write_text("Fixture transcript", encoding="utf-8")
        return {"ok": True, "title": "Fixture", "video_slug": target.name,
                "folder": str(target), "screenshot_count": 0, "caption_count": 1}
    monkeypatch.setattr(server, "_run_extraction", save)
    retry_queue.now = datetime.fromisoformat(row["retry_after"])
    # Reopen the index as a new worker would after a helper restart.
    with index.Index.open(tmp_path / "index.db") as reopened:
        monkeypatch.setattr(server, "_get_index", lambda: reopened)
        assert cq.worker_pass(server, "video")
        assert reopened.pending_status(pid) == "succeeded"
    member, = server._read_session(sid)["videos"]
    assert member["url"] == URL and member["caption_count"] == 1
    assert "Fixture transcript" in server._build_corpus(server._read_session(sid))
    if close_first:
        assert "Fixture transcript" in (server._session_folder(sid) / "corpus.md").read_text(encoding="utf-8")
        assert not server._active_session()["videos"]


def test_session_cooldown_returns_before_capture_ownership(retry_queue, tmp_path, monkeypatch):
    isolate_sessions(tmp_path, monkeypatch)
    refuse_metadata(tmp_path, monkeypatch, "rate_limited")
    sid = post("/session/start", {"name": "Field notes"})[1]["session_id"]
    def unavailable(url):
        pytest.fail("waited for capture ownership during a known cooldown")
    monkeypatch.setattr(server, "_manual_extraction_ownership", unavailable)
    reply = post("/session/add", {"session_id": sid, "url": URL})[1]
    assert reply["queued"] and reply["reason"] == "youtube_rate_limit"
    assert retry_queue.index.get_pending(reply["pending_id"])["attempt_count"] == 0


def test_cancel_session_cancels_only_its_pending_capture(retry_queue, tmp_path, monkeypatch):
    isolate_sessions(tmp_path, monkeypatch)
    refuse_metadata(tmp_path, monkeypatch, "rate_limited")
    sid = post("/session/start", {"name": "Field notes"})[1]["session_id"]
    legacy, _ = retry_queue.index.enqueue_pending_once(URL, 30, "2000")
    reply = post("/session/add", {"session_id": sid, "url": URL + "&t=12s"})[1]
    assert reply["pending_id"] != legacy and reply["pinned_seconds"] == 12
    with retry_queue.index.read_snapshot() as db:
        pin = db.execute("SELECT pending_id FROM item_moments WHERE seconds=12").fetchone()
        assert pin["pending_id"] == reply["pending_id"]
    assert post("/session/cancel", {"session_id": sid})[1]["ok"]
    row = retry_queue.index.get_pending(reply["pending_id"])
    assert row["status"] == "cancelled" and row["attempt_count"] == 0
    assert retry_queue.index.pending_status(legacy) == "pending"
    with retry_queue.index.read_snapshot() as db:
        assert db.execute("SELECT COUNT(*) FROM item_moments").fetchone()[0] == 0


def test_session_wait_begins_inside_metadata(retry_queue, tmp_path, monkeypatch):
    isolate_sessions(tmp_path, monkeypatch)
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    def metadata(*args):
        pacer.refused("rate_limited")
        with server._youtube_network_slot(None):
            pytest.fail("admitted during a new cooldown")
    monkeypatch.setattr(server, "_fetch_metadata", metadata)
    sid = post("/session/start", {"name": "Late pause"})[1]["session_id"]
    reply = post("/session/add", {"session_id": sid, "url": URL})[1]
    assert reply["queued"] and reply["reason"] == "youtube_rate_limit"
    assert retry_queue.index.get_pending(reply["pending_id"])["session_id"] == sid
    retry_queue.record_job.assert_not_called()


def test_session_charges_only_real_refusals_and_stops_at_five(retry_queue, tmp_path, monkeypatch):
    isolate_sessions(tmp_path, monkeypatch)
    pacer = refuse_metadata(tmp_path, monkeypatch, "rate_limited")
    start = retry_queue.now
    monkeypatch.setattr(cq, "datetime", server.datetime)
    pacer.clock = lambda: 1000 + (retry_queue.now - start).total_seconds()
    sid = post("/session/start", {"name": "Budget"})[1]["session_id"]
    pid = post("/session/add", {"session_id": sid, "url": URL})[1]["pending_id"]
    refused = subprocess.CalledProcessError(1, ["yt-dlp"], stderr=b"ERROR: unable to download video data: HTTP Error 429")
    def upstream(*args):
        with server._youtube_network_slot(None):
            pacer.refused("rate_limited")
            raise refused
    fetch = Mock(side_effect=upstream)
    monkeypatch.setattr(server, "_fetch_metadata", fetch)
    for attempt in range(1, 6):
        retry_queue.now = datetime.fromisoformat(retry_queue.index.get_pending(pid)["retry_after"])
        assert cq.worker_pass(server)
        row = retry_queue.index.get_pending(pid)
        assert row["attempt_count"] == attempt
        assert (row["status"], row["last_error_code"]) == (
            ("pending", "rate_limited") if attempt < 5 else ("failed", "gave_up"))
    assert fetch.call_count == 5 and not server._read_session(sid)["videos"]


def test_session_restart_after_copy_before_membership(retry_queue, tmp_path, monkeypatch):
    isolate_sessions(tmp_path, monkeypatch)
    refuse_metadata(tmp_path, monkeypatch, "rate_limited")
    sid = post("/session/start", {"name": "Crash recovery"})[1]["session_id"]
    pid = post("/session/add", {"session_id": sid, "url": URL})[1]["pending_id"]
    source = server.DESKTOP_ROOT / "research" / "source"
    target = server._session_folder(sid) / source.name
    for folder in (source, target):
        folder.mkdir(parents=True)
        (folder / "yoink.md").write_text("Saved body", encoding="utf-8")
        (folder / ".capture-source.json").write_text(json.dumps({"url": URL}), encoding="utf-8")
    retry_queue.ownership.completed_while_waiting = True
    retry_queue.ownership.reused = {"ok": True, "title": "Source", "folder": str(source),
                                    "video_id": "abcdef12345", "screenshot_count": 0}
    retry_queue.now = datetime.fromisoformat(retry_queue.index.get_pending(pid)["retry_after"])
    assert cq.worker_pass(server)
    assert retry_queue.index.pending_status(pid) == "succeeded"
    member, = server._read_session(sid)["videos"]
    assert member["pending_id"] == pid and member["video_slug"] == target.name
    assert "Saved body" in server._build_corpus(server._read_session(sid))
    retry_queue.extract.assert_not_called()


@pytest.mark.parametrize("microseconds", [0, 850000])
def test_due_legacy_row_waits_until_admission(retry_queue, tmp_path, monkeypatch, microseconds):
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server._platform, "require_media", lambda: None)
    retry_queue.now = retry_queue.now.replace(microsecond=microseconds)
    pid = retry_queue.index.enqueue_pending(URL, 30, "2000")
    refuse_metadata(tmp_path, monkeypatch, "rate_limited")
    assert not cq.worker_pass(server)
    row = retry_queue.index.get_pending(pid)
    assert row["status"] == "pending" and row["attempt_count"] == 0
    expected = retry_queue.now + timedelta(seconds=300)
    assert expected <= datetime.fromisoformat(row["retry_after"]) < expected + timedelta(seconds=1)
    retry_queue.now += timedelta(seconds=299)
    assert retry_queue.index.next_pending(retry_queue.now.isoformat()) is None
    retry_queue.record_job.assert_not_called()


@pytest.mark.parametrize("reason,delay", [("bot_check", 1800), ("rate_limited", 300)])
def test_mcp_video_real_cooldown(queue, tmp_path, monkeypatch, reason, delay):
    monkeypatch.setattr(registry, "_backend", server)
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path / "out")
    monkeypatch.setattr(server._platform, "capability_refusal", lambda _: None)
    refuse_metadata(tmp_path, monkeypatch, reason)
    record = Mock()
    monkeypatch.setattr(server, "_record_single_extract_job", record)
    limiter = registry.TOOL_REGISTRY["uoink_video"].rate_limiter
    monkeypatch.setattr(limiter, "_calls", [])
    reply = registry.call_tool("uoink_video", {"url": URL})
    assert reply["ok"] is False and reply["code"] == reason and reply["retryable"]
    assert reply["retry_after_seconds"] == delay and reply["error"] and reply["queued"] is False
    assert not queue.list_pending(include_terminal=True)
    record.assert_not_called()


@pytest.mark.parametrize("start", [41, 42])
def test_upgrade_backs_up_committed_wal_and_preserves_draft(tmp_path, monkeypatch, start):
    path = tmp_path / "index.db"
    migrations = index._discover_migrations()
    with monkeypatch.context() as m:
        m.setattr(index, "_discover_migrations", lambda: [p for p in migrations if p[0] <= start])
        old = index.Index.open(path)
    try:
        with old.write_transaction() as conn:
            conn.execute("INSERT INTO pending_yoinks(url,status,queued_at,retry_after,attempt_count) "
                         "VALUES ('https://example.test/legacy','pending','2000','2000',2)")
            if start == 42:
                conn.execute("INSERT INTO pending_yoinks(url,status,source,queued_at,retry_after,result_json) "
                             "VALUES ('https://example.test/draft','publishing','web_page','2001','2001','{}')")
        assert path.with_name("index.db-wal").stat().st_size > 0
        with index.Index.open(path) as db:
            assert db.schema_version() == 43
            assert db.get_pending(1)["status"] == "pending" and db.get_pending(1)["attempt_count"] == 2
            if start == 42:
                assert db.get_pending(2)["status"] == "publishing" and db.get_pending(2)["result_json"] == "{}"
        backup = path.with_name(f"index.db.pre-queue-{start}.bak")
        with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as saved:
            assert saved.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            assert saved.execute("SELECT max(version) FROM schema_version").fetchone()[0] == start
            assert saved.execute("SELECT attempt_count FROM pending_yoinks WHERE pending_id=1").fetchone()[0] == 2
            if start == 42:
                assert saved.execute("SELECT status FROM pending_yoinks WHERE pending_id=2").fetchone()[0] == "publishing"
        with index.Index.open(path) as reopened:
            assert len(reopened.list_pending(include_terminal=True)) == (2 if start == 42 else 1)
    finally:
        old.close()


def test_backup_failure_leaves_draft_ready_to_retry(tmp_path, monkeypatch):
    path = tmp_path / "index.db"
    migrations = index._discover_migrations()
    with monkeypatch.context() as patch:
        patch.setattr(index, "_discover_migrations", lambda: [m for m in migrations if m[0] <= 42])
        with index.Index.open(path) as draft, draft.write_transaction() as db:
            db.execute("INSERT INTO pending_yoinks(url,status,source,queued_at,retry_after) "
                       "VALUES ('https://example.test/page','running','web_page','2000','2000')")

    with monkeypatch.context() as patch:
        patch.setattr(index.os, "replace", Mock(side_effect=PermissionError("backup unavailable")))
        with pytest.raises(PermissionError, match="backup unavailable"):
            index.Index.open(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 42
        assert db.execute("SELECT status FROM pending_yoinks").fetchone()[0] == "running"
    with index.Index.open(path) as upgraded:
        assert upgraded.schema_version() == 43 and upgraded.pending_status(1) == "running"


def test_0041_sql_cannot_select_reset_or_prune_explicit_rows(queue):
    states = ("pending", "running", "publishing", "succeeded", "failed", "cancelled")
    for i, state in enumerate(states, 1):
        command("add", f"https://example.test/item{i}")
        with queue.write_transaction() as db:
            db.execute("UPDATE pending_yoinks SET status=? WHERE pending_id=?", (state, i))
    before = [queue.get_pending(i) for i in range(1, 7)]
    with queue.write_transaction() as db:
        assert not db.execute("SELECT pending_id FROM pending_yoinks WHERE status='pending' AND retry_after<='9999'").fetchall()
        db.execute("UPDATE pending_yoinks SET status='failed' WHERE status='publishing'")
        db.execute("UPDATE pending_yoinks SET status='pending' WHERE status='running'")
        db.execute("DELETE FROM pending_yoinks WHERE status IN ('failed','cancelled','succeeded')")
    assert [queue.get_pending(i) for i in range(1, 7)] == before
    assert tuple(row["status"] for row in before) == states
