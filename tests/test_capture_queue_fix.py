"""Cases reported in the queue review. All captures use local fixtures."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import capture_queue as cq
import index
import library_lookup
import server
import uoink_cli as cli
import uoink_mcp_tools as registry
from tests.test_after_save_setting import _handler
from tests.test_rate_limit_backoff import retry_queue
from tests.test_capture_queue_lane import command, queue


def test_pace_post(monkeypatch):
    handler, writes, replies = _handler(monkeypatch)
    handler._handle_settings_post({"youtube_pace_seconds": 90})
    assert replies[-1][0] == 200 and writes[-1]["youtube_pace_seconds"] == 90


@pytest.mark.parametrize("raw,expected", [(True, 60), ("x", 60), (-5, 0), (9999, 900)])
def test_pace_read(raw, expected):
    assert server._normalize_settings({"youtube_pace_seconds": raw})["youtube_pace_seconds"] == expected


@pytest.mark.parametrize("raw", ["", "{", "[]", "null", '{"hits":42}', '{"until":"forever"}',
                                 '{"next":1e100}', '{"until":1e100}', '{"multiplier":-1}',
                                 '{"clean":[]}', '{"next":NaN}', '{"hits":[99999]}'])
def test_bad_state(tmp_path, raw, caplog):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    pacer.path.write_text(raw)
    state = pacer.status()
    assert 0 <= state["next_allowed_at"] <= 2800 and state["hits"] == 0
    assert 0 <= state["gap_seconds"] <= 900 and caplog.records
    pacer.clean_save()


@pytest.mark.parametrize("lock", [False, True])
def test_interactive_does_not_sleep(tmp_path, monkeypatch, lock):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    pacer.refused("rate_limited")
    held = cq.CaptureLock.try_acquire(tmp_path, "youtube-network") if lock else None
    monkeypatch.setattr(cq.time, "sleep", lambda _: pytest.fail("interactive pacer slept"))
    try:
        try:
            with pacer.request(interactive=True):
                pass
        except RuntimeError as exc:
            assert getattr(exc, "reason", None) in {"busy", "rate_limited"}
    finally:
        if held:
            held.release()


def test_custom_library_root(tmp_path, monkeypatch):
    with index.Index.open(tmp_path / "index.db") as db:
        monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
        monkeypatch.setattr(server, "_get_index", lambda: db)
        monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: tmp_path / "wrong")
        assert command("add", "https://example.test/item")["ok"]


def test_waiting_saved_after_failure(queue, monkeypatch):
    command("add", "https://example.test/a")
    save = Mock(return_value={"ok": False, "code": "network"})
    monkeypatch.setattr(registry, "call_tool", save)
    server._retry_pending_one()
    row = queue.get_pending(1)
    assert not server._pending_with_long_video_mode(row)["last_error"]
    queue.retry_pending_now(1)
    monkeypatch.setattr(library_lookup, "lookup_library", lambda *a, **kw: {"ok": True, "results": [{"saved": True}]})
    server._retry_pending_one()
    assert save.call_count == 1 and queue.pending_status(1) == "succeeded"
    assert command("--all")["queue"][0]["result"]["already_saved"]


def test_retry_null_key_alias(queue):
    pid = queue.enqueue_pending("https://youtu.be/abcdefghijk", 30, "2000")
    with queue.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET lookup_key=NULL,status='failed'")
    command("add", "https://www.youtube.com/watch?v=abcdefghijk")
    assert not queue.retry_pending_now(pid)


def test_paused_foreground_returns(queue, monkeypatch):
    command("add", "https://example.test/news")
    command("pause")
    monkeypatch.setattr(cq.time, "sleep", lambda _: pytest.fail("paused drain kept polling"))
    assert "paused" in cq.foreground(server)["message"].lower()


def test_idle_status(queue):
    assert command()["paused_reason"] is None


def test_live_and_partial(queue, monkeypatch):
    command("add", "https://www.youtube.com/shorts/abcdefghijk")
    monkeypatch.setattr(registry, "call_tool", lambda *a, **kw: {"ok": True, "queued": True, "reason": "live_stream"})
    server._retry_pending_one()
    row = queue.get_pending(1)
    assert row["status"] == "pending" and row["attempt_count"] == 0


@pytest.mark.parametrize("reason,expected", [("youtube_rate_limit","rate_limited"),("blocked","blocked")])
def test_partial_reason(queue, monkeypatch, reason, expected):
    command("add", "https://x.com/fixture/status/123456789012345678")
    monkeypatch.setattr(registry, "call_tool", lambda *a, **kw: {"ok": True, "partial": True, "code": "video_failed",
                                                                "video": {"code": reason}})
    server._retry_pending_one()
    assert queue.get_pending(1)["last_error_code"] == expected


def test_all_digit_alias(queue):
    command("add", "https://youtu.be/12345678901")
    assert command("cancel", "12345678901")["changed"] == 1


def test_text_queued_job():
    assert "Nones" not in cli.human({"ok": True, "jobs": [{"id": "a", "kind": "playlist", "elapsed_seconds": None}]})


def test_zero_gap_refusal(tmp_path):
    pacer = cq.YoutubePacer(tmp_path, 0)
    pacer.refused("bot_check")
    assert pacer.status()["gap_seconds"] > 0


def test_queue_bypasses_mcp_limit(queue, monkeypatch):
    from tests.test_shelf_hand_set import page_result
    monkeypatch.setattr(server, "DESKTOP_ROOT", server.DATA_ROOT / "out")
    monkeypatch.setattr(server.page_extractor, "extract_page", lambda idx, url, **kwargs: page_result(url))
    command("add", *[f"https://example.test/{i}" for i in range(17)])
    for _ in range(17):
        assert cq.worker_pass(server, "page")
    assert command("--all")["state_counts"]["done"] == 17


def test_cli_publication_fence(queue):
    with cq.tracked_job(server, "https://example.test/item") as timing:
        assert cq.jobs(server, timing["cancel_event"].job_id)["ok"]
        with pytest.raises(RuntimeError, match="cancel"):
            queue.upsert_yoink({"video_id": "fixture", "slug": "fixture", "title": "Fixture", "yoinked_at": "2026-01-01",
                                "corpus_path": "fixture.md", "sidecar_path": "fixture.json"})


def test_recover_legacy_after_first_pass(queue):
    pid = queue.enqueue_pending("https://youtu.be/abcdefghijk", 30, "9999")
    with queue.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET status='publishing'")
    cq.worker_pass(server)
    with queue.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET status='publishing'")
    cq.worker_pass(server)
    assert queue.pending_status(pid) == "failed"

def test_cancel_before_page_files(queue, tmp_path):
    from tests.test_shelf_hand_set import page_result
    command("add", "https://example.test/article")
    queue.mark_pending_running(1)
    with queue.capture_writer(1):
        queue.cancel_pending(1)
        try:
            server.page_extractor.persist_page_yoink(queue, page_result(), data_root=tmp_path)
        except RuntimeError:
            pass
    assert not list(tmp_path.rglob("page.md"))


def test_racing_page_save_keeps_richer_copy(queue, tmp_path):
    from tests.test_shelf_hand_set import page_result
    url = "https://example.test/keep"
    command("add", url)
    queue.mark_pending_running(1)
    saved = server.page_extractor.persist_page_yoink(queue, page_result(url, title="Original", text="Full text"),
                                                    data_root=tmp_path)
    with queue.capture_writer(1):
        server.page_extractor.persist_page_yoink(queue, page_result(url, title="Less", text=""), data_root=tmp_path)
    assert queue.get_yoink(saved)["title"] == "Original"
    assert "Full text" in next(tmp_path.rglob("page.md")).read_text(encoding="utf-8")


def test_x_half_commits_resumable_video(queue, tmp_path):
    url = "https://x.com/fixture/status/123456789012345678"
    command("add", url)
    queue.mark_pending_running(1)
    with queue.capture_writer(1):
        saved = server.page_extractor.persist_page_yoink(queue, {"ok": True, "url": url, "title": "Post",
            "markdown": "Post text", "metadata": {"has_video": True}}, source_type="x_thread", slug_prefix="x", data_root=tmp_path)
    row = queue.get_pending(1)
    assert saved and row["status"] == "running"
    assert json.loads(row["result_json"])["remaining_video_url"] == url
    assert queue.cancel_pending(1)


def test_activity_keeps_failed_rows_and_pause(queue, monkeypatch):
    command("add", "https://example.test/item")
    monkeypatch.setattr(registry, "call_tool", lambda *a: {"ok": False, "code": "blocked"})
    server._retry_pending_one()
    command("pause")
    handler = SimpleNamespace(_send_json=lambda status, body: replies.append(body))
    replies = []
    server.Handler._handle_queue_status(handler)
    assert replies[-1]["paused"]
    failed, = replies[-1]["recent_failed"]
    assert failed["last_error_code"] == "blocked"


def test_no_raw_epoch_in_text():
    status = {"ok": True, "data_dir": "fixture", "version": "fixture", "helper_running": False,
              "tool_counts": {"full": 100, "core": 36}, "youtube_pacer": {"gap_seconds": 60, "reason": "pace",
              "next_allowed_at": 1796971234.51234}}
    assert "1796971234.51234" not in cli.human(status)


def test_lost_helper_falls_back(queue, monkeypatch):
    import uoink_agent_runtime as runtime
    monkeypatch.setattr(runtime, "helper_running", lambda _: True)
    monkeypatch.setattr(cli, "_helper_post", Mock(side_effect=ConnectionError("stopped")))
    assert cq.jobs(server)["ok"]


def test_legacy_worker_does_not_sleep_on_pacer(queue, monkeypatch):
    from contextlib import nullcontext
    url = "https://youtu.be/abcdefghijk"
    pid = queue.enqueue_pending(url, 30, "2000")
    pacer = cq.YoutubePacer(server.DATA_ROOT, clock=lambda: 1000)
    pacer.refused("rate_limited")
    owner = SimpleNamespace(ok=True, conflict=None, completed_while_waiting=False)
    monkeypatch.setattr(server, "_manual_extraction_ownership", lambda _: nullcontext(owner))
    monkeypatch.setattr(server._platform, "require_media", lambda: None)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    def fetch(*a, **kw):
        with server._youtube_network_slot(kw["cancel_event"]):
            pytest.fail("active cooldown admitted background traffic")
    monkeypatch.setattr(server, "_fetch_metadata", fetch)
    slept = []
    def sleep(_):
        slept.append(True)
        raise ValueError("worker slept in the pacer")
    monkeypatch.setattr(cq.time, "sleep", sleep)
    cq.worker_pass(server)
    assert not slept and queue.pending_status(pid) == "pending"
    assert queue.get_pending(pid)["attempt_count"] == 0


@pytest.mark.parametrize("reason", ["bot_check", "rate_limited"])
def test_shared_refusal_seconds(tmp_path, monkeypatch, reason):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    for _ in range(3):
        pacer.refused(reason)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    import subprocess
    stderr = "ERROR: [youtube] Sign in to confirm you're not a bot" if reason == "bot_check" else "ERROR: unable to download video data: HTTP Error 429"
    error = subprocess.CalledProcessError(1, ["yt-dlp"], stderr=stderr)
    assert server._video_refusal_facts(error)["retry_after_seconds"] == (1800 if reason == "bot_check" else 300)


def test_wall_clock_jump_forward(tmp_path, caplog):
    clock = [1000]
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: clock[0])
    pacer.refused("bot_check")
    clock[0] += 10**7
    assert pacer.status()["gap_seconds"] == 60 and caplog.records


def test_state_lock_busy_defers_queue(queue, monkeypatch):
    command("add", "https://youtu.be/abcdefghijk")
    pacer = cq.YoutubePacer(server.DATA_ROOT)
    held = cq.CaptureLock.try_acquire(server.DATA_ROOT, "youtube-pacer-state")
    def capture(*args):
        with pacer.request():
            pytest.fail("admitted with locked state")
    monkeypatch.setattr(registry, "call_tool", capture)
    try:
        assert cq.worker_pass(server)
        row = queue.get_pending(1)
        assert row["status"] == "pending" and row["attempt_count"] == 0
    finally:
        held.release()


@pytest.mark.parametrize("reason,expected", [("bot_check","youtube_bot_check"), ("rate_limited","youtube_rate_limit")])
def test_interactive_http_queues_during_cooldown(retry_queue, tmp_path, monkeypatch, reason, expected):
    from tests.test_rate_limit_backoff import URL
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    for _ in range(3):
        pacer.refused(reason)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    def metadata(*a, **kw):
        with server._youtube_network_slot(None):
            pytest.fail("started upstream request during cooldown")
    monkeypatch.setattr(server, "_fetch_metadata", metadata)
    monkeypatch.setattr(cq.time, "sleep", lambda _: pytest.fail("HTTP request slept in the pacer"))
    retry_queue.handler._handle_extract({"url": URL, "interval": 30})
    status, reply = retry_queue.handler.response
    assert status == 200 and reply["queued"] and reply["reason"] == expected
    assert retry_queue.index.get_pending(reply["pending_id"])["attempt_count"] == 0


def test_existing_x_text_resumes_only_its_video(queue, monkeypatch):
    url = "https://x.com/fixture/status/123456789012345678"
    command("add", url)
    with queue.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET result_json=?", (json.dumps({"remaining_video_url":url}),))
    monkeypatch.setattr(library_lookup, "lookup_library", lambda *a, **kw: {"ok": True, "results": [
        {"saved": True, "items": [{"source_type": "x_thread", "item_id": "x_text"}]}]})
    monkeypatch.setattr(registry, "call_tool", lambda *a: pytest.fail("text captured again"))
    video = Mock(return_value=(200, {"ok": True, "item_id": "video"}))
    monkeypatch.setattr(server, "_capture_x_video", video)
    assert cq.worker_pass(server, "x"), queue.get_pending(1)
    assert video.call_count == 1, queue.get_pending(1)
    assert queue.pending_status(1) == "succeeded"


def test_channel_verification_honors_pause(queue, monkeypatch):
    pacer = cq.YoutubePacer(server.DATA_ROOT)
    pacer.refused("rate_limited")
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(server.channels, "verify_channel", lambda *args: pytest.fail("started verification"))
    handler = SimpleNamespace(_send_json=lambda status, reply:(status,reply))
    status, reply = server.Handler._handle_channels_verify(handler, {"handle": "@fixture"})
    assert status == 429 and reply["code"] == "rate_limited"


def test_foreground_visible_between_claims(queue):
    command("add", "https://example.test/story")
    with cq.CaptureLock.try_acquire(server.DATA_ROOT, "foreground-queue"):
        assert command()["paused_reason"] is None


def test_page_writer_race_preserves_files(queue, monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from tests.test_shelf_hand_set import page_result

    url = "https://example.test/concurrent"
    command("add", url)
    queue.mark_pending_running(1)
    writing, release = threading.Event(), threading.Event()
    writer = server.page_extractor._atomic_write_text
    def hold_first(path, content, **kwargs):
        if path.suffix == ".md" and "First save" in content:
            writing.set()
            assert release.wait(4)
        return writer(path, content, **kwargs)
    monkeypatch.setattr(server.page_extractor, "_atomic_write_text", hold_first)
    def persist(title, queued=False):
        from contextlib import nullcontext
        with queue.capture_writer(1) if queued else nullcontext():
            return server.page_extractor.persist_page_yoink(queue, page_result(url, title=title), data_root=tmp_path)
    with ThreadPoolExecutor(2) as workers:
        first = workers.submit(persist, "First save")
        assert writing.wait(2)
        second = workers.submit(persist, "Less", True)
        try:
            with pytest.raises(TimeoutError):
                second.result(.2)
        finally:
            release.set()
        assert first.result(2) == second.result(2)
    assert "First save" in next(tmp_path.rglob("page.md")).read_text(encoding="utf-8")


def test_pacer_returns_to_owner_before_waiting(tmp_path, monkeypatch):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    with pacer.request():
        pass
    monkeypatch.setattr(cq.time, "sleep", lambda _: pytest.fail("ownership remained held during pace wait"))
    with pytest.raises(cq.PacerWait) as wait:
        with pacer.request(ready=lambda: True):
            pytest.fail("admitted early")
    assert wait.value.reason == "pace"


def test_mcp_url_does_not_mark_request_interactive(monkeypatch):
    monkeypatch.setattr(registry, "_backend", server)
    called = []
    def handler(self, body):
        called.append((getattr(cq.local, "capture", None) or {}).get("interactive"))
        self._send_json(200, {"ok": True})
    monkeypatch.setattr(server.Handler, "_handle_extract_any", handler)
    registry.uoink_url({"url": "https://youtube.com/shorts/abcdefghijk"})
    assert called == [False]


def test_interactive_caption_refusal_allows_local_fallback(tmp_path):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    with cq.capture_scope(interactive=True):
        with pacer.request(interactive=True):
            pacer.refused("rate_limited", captions=True)
        # Metadata/captions have already been attempted by this save.
        with pacer.request(interactive=True):
            pass
    assert pacer.status()["reason"] == "rate_limited"


def test_cli_playlist_visible_with_helper_closed(queue):
    import threading
    jid = "job_" + "a" * 32
    queue.upsert_job({"job_id": jid, "kind": "playlist", "status": "running", "started_at": server._now_iso()})
    stop = threading.Event()
    try:
        cq.watch_playlist_cancel(server, jid, stop)
        assert jid in {job["id"] for job in cq.jobs(server)["jobs"]}
    finally:
        stop.set()


def test_local_receipt_shares_video_worker_reservation(queue, tmp_path, monkeypatch):
    receipt = {"pending_id": 1, "sidecar": {"url": "https://youtu.be/abcdefghijk"}, "folder": str(tmp_path)}
    monkeypatch.setattr(index.PublicationRetryQueue, "next_pending", lambda _: ("receipt", receipt))
    monkeypatch.setattr(server, "_manual_extraction_ownership", lambda *_: pytest.fail("claimed while worker active"))
    with cq.CaptureLock.try_acquire(tmp_path, "pending-worker-video"):
        assert not server._retry_publication_one()


def test_saved_while_legacy_retry_waited(queue, monkeypatch):
    url = "https://youtu.be/abcdefghijk"
    pid = queue.enqueue_pending(url, 30, "2000")
    monkeypatch.setattr(library_lookup, "lookup_library", lambda *a, **kw: {
        "ok": True, "results": [{"saved": True, "items": [{"item_id": "abcdefghijk", "shelf":"Original"}]}]})
    monkeypatch.setattr(server, "_manual_extraction_ownership", lambda *a: pytest.fail("started another capture"))
    assert cq.worker_pass(server)
    assert queue.pending_status(pid) == "succeeded"
    assert json.loads(queue.get_pending(pid)["result_json"])["already_saved"]


def test_settings_post_get_and_hand_edit(tmp_path, monkeypatch):
    settings = tmp_path / "settings.json"
    monkeypatch.setattr(server, "_settings_path", lambda: settings)
    monkeypatch.setattr(server, "_get_saved_anthropic_key", lambda: None)
    monkeypatch.setattr(server, "_get_saved_scrapecreators_key", lambda: None)
    monkeypatch.setattr(server, "_autostart_enabled", lambda: False)
    monkeypatch.setattr(server, "_load_topics", lambda: {})
    handler = object.__new__(server.Handler)
    replies = []
    handler._send_json = lambda status, body: replies.append((status, body))
    handler._handle_settings_post({"youtube_pace_seconds": 90})
    assert replies[-1][0] == 200
    handler._handle_settings_get()
    assert replies[-1][1]["settings"]["youtube_pace_seconds"] == 90
    settings.write_text(json.dumps({"youtube_pace_seconds": 9999}), encoding="utf-8")
    handler._handle_settings_get()
    assert replies[-1][1]["settings"]["youtube_pace_seconds"] == 900


def test_research_head_ignores_due_pages(queue, monkeypatch):
    command("add", "https://example.test/page", "--priority", "high")
    pid = queue.enqueue_pending("https://youtu.be/abcdefghijk", 30, "2000")
    waits = []
    monkeypatch.setattr(server.research, "active_research_pending_ids", lambda _: {pid: False})
    result = server._retry_pending_wait(server._RESEARCH_RETRY_PAUSE_SEC, 1, pid, sleep=waits.append)
    assert result == 1 and waits == [server._RESEARCH_RETRY_PAUSE_SEC]


@pytest.mark.parametrize("raw", ["", "[", '{"next":"bad"}'])
def test_bad_state_cannot_fail_queue_item(queue, monkeypatch, raw):
    command("add", "https://youtu.be/abcdefghijk")
    pacer = cq.YoutubePacer(server.DATA_ROOT, clock=lambda: 1000)
    pacer.path.write_text(raw)
    def save(*args):
        with pacer.request():
            return {"ok": True}
    monkeypatch.setattr(registry, "call_tool", save)
    assert cq.worker_pass(server)
    assert queue.pending_status(1) == "succeeded"


def test_queued_video_reuses_row_at_identity_lock(queue, monkeypatch):
    command("add", "https://youtu.be/abcdefghijk")
    queue.mark_pending_running(1)
    owner = server._ManualOwnership()
    with cq.capture_scope() as group:
        group["pending_id"] = 1
        owner.recheck("abcdefghijk", {"title":"Earlier save","video_id":"abcdefghijk",
                                     "metadata_json":"{}", "corpus_path":"fixture.md"}, existed_before=True)
    assert owner.completed_while_waiting and owner.reused["video_id"] == "abcdefghijk"


def test_stop_finishes_publication(queue, monkeypatch):
    import threading
    command("add", "https://example.test/item")
    queue.mark_pending_running(1)
    assert queue.mark_pending_publishing(1)
    stop = threading.Event()
    monkeypatch.setattr(cq.local, "stop", stop, raising=False)
    event = cq.RowCancellation(queue, pending_id=1)
    stop.set()
    assert not event.is_set()



def test_busy_pacer_state_still_reports_cooldown(tmp_path):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    pacer.refused("rate_limited")
    with cq.CaptureLock.try_acquire(tmp_path, "youtube-pacer-state"):
        assert pacer.status()["until"] == 1300


def test_busy_clean_save_preserves_success(tmp_path):
    pacer = cq.YoutubePacer(tmp_path)
    with cq.CaptureLock.try_acquire(tmp_path, "youtube-pacer-state"):
        pacer.clean_save()


def test_http_save_counts_toward_pacer_recovery(queue, monkeypatch):
    pacer = Mock()
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    with cq.capture_scope(interactive=True) as group:
        with server._manual_extraction_ownership("https://youtu.be/abcdefghijk") as owner:
            assert owner.ok
            group["admitted"] = True
    pacer.clean_save.assert_called_once_with()


def test_standing_capture_defers_before_charging(queue, tmp_path):
    pacer = server._get_youtube_pacer()
    pacer.refused("rate_limited")
    backend = server._ServerCaptureBackend()
    start = {"capture_key": "yt:abcdefghijk", "start_id": "waiting"}
    try:
        outcome = backend.acquire(start, {}, {"kind": "youtube_channel"})
        assert outcome is not None and outcome.status == "busy"
    finally:
        backend.release(start)


def test_availability_probe_defers_without_a_request(queue, tmp_path, monkeypatch):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    pacer.refused("rate_limited")
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(cq.time, "sleep", lambda _: pytest.fail("availability worker held its slot"))
    fetch = Mock(side_effect=AssertionError("network request during cooldown"))
    monkeypatch.setattr(server.source_availability, "default_fetch", fetch)
    from datetime import datetime, timezone
    summary = {"requests": 0}
    requests = server.source_availability._Requests(queue, server._availability_fetch,
        lambda: datetime.now(timezone.utc), cq.time.sleep, 5, summary)
    with pytest.raises(server.source_availability.HostBackoff):
        requests("GET", "https://www.youtube.com/oembed")
    assert summary["requests"] == requests.transport_errors == 0
    fetch.assert_not_called()



def test_foreground_waiting_for_youtube_isnt_paused(queue, tmp_path, monkeypatch):
    pacer = cq.YoutubePacer(tmp_path)
    pacer.refused("rate_limited")
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    command("add", "https://youtu.be/abcdefghijk")
    with cq.CaptureLock.try_acquire(tmp_path, "foreground-queue"):
        result = command()
    assert result["paused_reason"] is None and result["pacer"]["reason"] == "rate_limited"


def test_legacy_scheduled_status_keeps_reason_and_waiting_state(queue):
    pid = queue.enqueue_pending("https://youtu.be/abcdefghijk", 30, "2099-01-01")
    queue.set_pending_error(pid, "youtube_rate_limit")
    row, = command()["queue"]
    activity = server._pending_with_long_video_mode(queue.get_pending(pid))
    for shaped in (row, activity):
        assert shaped["queue_state"] == "waiting" and shaped["last_error"] == "youtube_rate_limit"



def test_state_replacement_failure_defers_instead_of_failing(queue, monkeypatch):
    pacer = cq.YoutubePacer(server.DATA_ROOT)
    pacer.path.mkdir()  # An unreadable, unreplaceable state object on both platforms.
    command("add", "https://youtu.be/abcdefghijk")
    def capture(*args):
        with pacer.request():
            pytest.fail("admitted without durable pacing state")
    monkeypatch.setattr(registry, "call_tool", capture)
    assert cq.worker_pass(server)
    row = queue.get_pending(1)
    assert (row["status"], row["attempt_count"]) == ("pending", 0)


def test_refusal_survives_busy_state_lock(tmp_path):
    pacer = cq.YoutubePacer(tmp_path)
    with cq.capture_scope() as group, cq.CaptureLock.try_acquire(tmp_path, "youtube-pacer-state"):
        pacer.refused("rate_limited", captions=True)
        assert group["refused"] and group["caption_refused"]



def test_cli_unwritable_pacer_returns_busy_once(queue, tmp_path, monkeypatch):
    pacer = cq.YoutubePacer(tmp_path)
    pacer.path.mkdir()
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    calls = []
    def capture(*args):
        calls.append(True)
        if len(calls) > 1:
            pytest.fail("CLI redispatched against the same unwritable pacer")
        try:
            with pacer.request(ready=lambda: True):
                pytest.fail("CLI started a request without a pacing reservation")
        except cq.PacerWait:
            return {"ok": False, "code": "busy"}
    url = "https://youtu.be/abcdefghijk"
    with cq.tracked_job(server, url, cli=True) as timing:
        assert cq.call_cli_save(server, capture, "uoink_video", {"url": url}, timing)["code"] == "busy"



@pytest.mark.parametrize("video_exists", [False, True])
def test_legacy_x_video_waits_for_the_video_half(queue, monkeypatch, video_exists):
    from contextlib import nullcontext
    url = "https://x.com/fixture/status/123456789012345678"
    pid = queue.enqueue_pending(url, 30, "2000-01-01")
    items = [{"item_id": "x_fixture", "source_type": "x_thread"}]
    if video_exists:
        items.append({"item_id": "123456789012345678", "source_type": "video"})
    monkeypatch.setattr(library_lookup, "lookup_library", lambda *args, **kw: {
        "ok": True, "results": [{"saved": True, "items": items}]})
    owner = SimpleNamespace(ok=True, conflict=None, completed_while_waiting=False)
    monkeypatch.setattr(server, "_manual_extraction_ownership", lambda _: nullcontext(owner))
    monkeypatch.setattr(server._platform, "require_media", lambda: None)
    fetch = Mock(return_value={"is_live": True})
    monkeypatch.setattr(server, "_fetch_metadata", fetch)
    monkeypatch.setattr(server, "_detect_live_state", lambda _: server.LIVE_STATE_LIVE)
    assert cq.worker_pass(server)
    if video_exists:
        assert json.loads(queue.get_pending(pid)["result_json"])["item_id"] == items[1]["item_id"]
        fetch.assert_not_called()
    else:
        assert queue.pending_status(pid) == "pending" and fetch.call_count == 1
