"""The cleaned watch URL identifies a save. A Shorts link also identifies its format."""
from contextlib import contextmanager
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import capture_queue
import moments
import server
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_capture_policy_clients import isolated_agent_client
from tests.test_capture_reuse_and_frames import render_seeks
from tests.test_light_and_complete import video_env, video_fixture
from tests.test_light_queue_resume import library, sidecar
from tests.test_transcript_only_capture import URL


record_job = server._record_single_extract_job
VIDEO = "showep00001"
SHORT = "https://www.youtube.com/shorts/" + VIDEO
PASTE = "https://m.youtube.com/shorts/" + VIDEO + "?si=unused&v=other000001"


@pytest.fixture
def keep_clips(library, monkeypatch):
    monkeypatch.setattr(server, "_read_settings",
                        lambda: {"asr_fallback_enabled": False, "keep_media": True})
    return library


def check_saved(env, *, short=True, kept=False):
    row = env.idx.get_yoink(VIDEO)
    assert row and row["source_type"] == ("short_video" if short else "video")
    side = sidecar(env)
    assert side["url"] == URL
    assert (side.get("source_type") == "short_video") is short
    assert side["transcript"][0]["text"] == "welcome back to the show"
    folder = Path(row["sidecar_path"]).parent
    assert (folder / "video.mp4").exists() is kept
    if kept:
        assert side["media_file"] == "video.mp4"
        assert (folder / side["media_file"]).read_bytes() == b"media"
    else:
        assert "media_file" not in side
    return side


@pytest.mark.parametrize("client", ["cli", "uoink_url", "uoink_video", "any", "extract"])
@pytest.mark.parametrize("detail", ["captions", "light", "full"])
def test_short_reaches_the_saved_row(keep_clips, client, detail, capsys):
    if client == "cli":
        flag = "--captions-only" if detail == "captions" else "--" + detail
        assert cli.main(["capture", PASTE, flag]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["requested_url"] == PASTE
    elif client in ("any", "extract"):
        handler = object.__new__(server.Handler)
        endpoint = handler._handle_extract_any if client == "any" else handler._handle_extract
        status, result = server._handler_reply(handler, endpoint, {"url": PASTE, "detail": detail})
        assert status == 200, result
    else:
        result = tools.call_tool(client, {"url": PASTE, "detail": detail})
    assert result["ok"] and not result.get("queued"), result
    check_saved(keep_clips, kept=detail == "full")
    if client not in ("any", "extract"):
        assert result["url"] == URL
        assert result["source_type"] == "short_video" and result["item_id"] == VIDEO


@pytest.mark.parametrize("url", [URL, "https://youtu.be/" + VIDEO, URL + "&ref=/shorts/" + VIDEO])
@pytest.mark.parametrize("client", ["any", "extract", "uoink_video"])
def test_watch_url_and_untrusted_fields_never_enable_retention(keep_clips, url, client):
    body = {"url": url, "detail": "full", "source_type": "short_video", "__source_type": "short_video"}
    if client == "uoink_video":
        result = tools.call_tool(client, body)
    else:
        handler = object.__new__(server.Handler)
        endpoint = handler._handle_extract_any if client == "any" else handler._handle_extract
        status, result = server._handler_reply(handler, endpoint, body)
        assert status == 200, result
    assert result["ok"], result
    check_saved(keep_clips, short=False)


@pytest.mark.parametrize("detail", ["full", "captions", "light"])
@pytest.mark.parametrize("short_first", [True, False])
def test_same_queue_item_keeps_both_shelves_and_short_evidence(keep_clips, detail, short_first):
    links = [PASTE, URL] if short_first else [URL, PASTE]
    items = [capture_queue.add(server, [link], shelf, detail, "normal")["results"][0]
             for link, shelf in zip(links, ["Birds", "Rivers"])]
    assert [item["status"] for item in items] == ["queued", "already_queued"]
    assert items[0]["pending_id"] == items[1]["pending_id"]
    assert capture_queue.worker_pass(server)
    pending = keep_clips.idx.get_pending(items[0]["pending_id"])
    assert pending["status"] == "succeeded", pending
    assert set(json.loads(pending["result_json"])["shelves"]) == {"Birds", "Rivers"}
    check_saved(keep_clips, kept=detail == "full")


def test_previous_queue_format_and_highlights_survive_dispatch(keep_clips, monkeypatch):
    render_seeks(monkeypatch, {})
    pending_id = capture_queue.add(server, [SHORT], "Test", None, "normal",
                                   highlights=True)["results"][0]["pending_id"]
    # This is how the queue already stored the distinction before 3.21.
    row = keep_clips.idx.get_pending(pending_id)
    assert row["url"] == URL and row["source"] == "short_video"
    assert capture_queue.worker_pass(server)
    assert keep_clips.idx.get_pending(pending_id)["status"] == "succeeded"
    assert check_saved(keep_clips, kept=True)["contact_sheet"] == "highlights.jpg"


@pytest.mark.parametrize("detail", ["captions", "full"])
def test_busy_short_reaches_the_retry_worker(keep_clips, monkeypatch, detail):
    @contextmanager
    def held(url):
        yield SimpleNamespace(ok=True, conflict=False, busy="Another capture is running.")

    with monkeypatch.context() as patch:
        patch.setattr(server, "_manual_extraction_ownership", held)
        handler = object.__new__(server.Handler)
        status, result = server._handler_reply(handler, handler._handle_extract, {
            "url": SHORT, "detail": detail})
        assert status == 200 and result["queued"], result
    assert capture_queue.worker_pass(server)
    row = keep_clips.idx.get_pending(result["pending_id"])
    assert row["status"] == "succeeded", row
    check_saved(keep_clips, kept=detail == "full")


@pytest.mark.parametrize("first", ["captions", "light", "full"])
def test_watch_link_refresh_preserves_previously_verified_short(keep_clips, first):
    handler = object.__new__(server.Handler)
    for link, detail in [(SHORT, first), (URL, "full")]:
        status, result = server._handler_reply(handler, handler._handle_extract, {"url": link, "detail": detail})
        assert status == 200 and result["ok"], result
        check_saved(keep_clips, kept=detail == "full")


@pytest.mark.parametrize("detail", ["captions", "full"])
def test_finish_after_interrupt_keeps_youtube_short_format(keep_clips, monkeypatch, detail):
    folder = server.DESKTOP_ROOT / "Shows" / "episode"

    def stop(*args, **kwargs):
        raise server.PlaylistJobCancelled("stopped before captions")

    with monkeypatch.context() as patch:
        patch.setattr(server, "_capture_caption_entries", stop)
        with pytest.raises(server.PlaylistJobCancelled):
            server._run_extraction(URL, 30, folder, source_type=server.SOURCE_TYPE_SHORT_VIDEO,
                                   detail=detail, topic="Shows")
    marker = server._capture_incomplete_record(folder)
    assert marker["url"] == URL
    result = server._transcript_backfill_finish({"folder": str(folder), "url": marker["url"]},
                                               lambda *a: None, None, lambda host: True)
    assert result["outcome"] == "transcribed", result
    check_saved(keep_clips, kept=detail == "full")


@pytest.mark.parametrize("paused", [True, False])
def test_short_in_session_survives_scheduled_retry(keep_clips, monkeypatch, paused):
    from tests.test_capture_queue_fix2 import isolate_sessions, refuse_metadata
    isolate_sessions(keep_clips.root, monkeypatch)
    handler = object.__new__(server.Handler)
    status, started = server._handler_reply(handler, handler._handle_session_start, {"name": "Wild birds"})
    assert status == 200, started
    sid = started["session_id"]
    with monkeypatch.context() as patch:
        if paused:
            refuse_metadata(keep_clips.root, patch, "bot_check")
        status, result = server._handler_reply(handler, handler._handle_session_add,
                                               {"url": PASTE, "session_id": sid})
        assert status == 200 and result["ok"], result
    if paused:
        assert result["queued"]
        with keep_clips.idx.write_transaction() as db:
            db.execute("UPDATE pending_yoinks SET retry_after='2000-01-01' WHERE pending_id=?",
                       (result["pending_id"],))
        assert capture_queue.worker_pass(server)
        row = keep_clips.idx.get_pending(result["pending_id"])
        assert row["status"] == "succeeded", row
    assert len(server._read_session(sid)["videos"]) == 1
    check_saved(keep_clips, kept=True)


@pytest.mark.parametrize("detail", ["full", "captions"])
def test_busy_watch_link_can_gain_short_format_on_join(keep_clips, monkeypatch, detail):
    handler = object.__new__(server.Handler)

    @contextmanager
    def held(url):
        yield SimpleNamespace(ok=True, conflict=False, busy="Another capture is running.")

    with monkeypatch.context() as patch:
        patch.setattr(server, "_manual_extraction_ownership", held)
        status, busy = server._handler_reply(handler, handler._handle_extract, {"url": URL, "detail": detail})
        assert status == 200 and busy["queued"]
    duplicate = capture_queue.add(server, [PASTE], "Wrens", detail, "normal")["results"][0]
    assert duplicate["status"] == "already_queued" and duplicate["pending_id"] == busy["pending_id"]
    assert capture_queue.worker_pass(server)
    check_saved(keep_clips, kept=detail == "full")


@pytest.mark.parametrize("queued_url,pin_url", [(SHORT, URL), (URL, SHORT), (SHORT, SHORT)])
def test_timestamp_joins_same_retry_and_keeps_short_format(keep_clips, queued_url, pin_url):
    idx = keep_clips.idx
    pid = idx.enqueue_pending(queued_url, 30, "2000-01-01")
    assert moments.pending_capture(idx, queued_url)["pending_id"] == pid
    assert moments.pending_capture(idx, pin_url)["pending_id"] == pid
    handler = object.__new__(server.Handler)
    status, answer = server._handler_reply(handler, handler._handle_extract, {
        "url": pin_url + ("?t=22s" if pin_url == SHORT else "&t=22s"), "shelf": "Nesting"})
    assert status == 200 and answer["queued"] and answer["pending_id"] == pid, answer
    assert answer["pinned_seconds"] == 22
    assert not idx.get_yoink(VIDEO)
    assert capture_queue.worker_pass(server)
    assert idx.get_pending(pid)["status"] == "succeeded"
    assert [p["seconds"] for p in idx.get_pins(VIDEO)] == [22]
    check_saved(keep_clips, kept=True)
    # Legacy retries publish the shelf in the library without a queue receipt.
    assert idx.get_yoink(VIDEO)["topic"] == "Nesting"


def test_pin_cannot_bypass_a_captions_only_retry(keep_clips):
    idx = keep_clips.idx
    pid = idx.enqueue_pending(SHORT, 30, "2000-01-01", "save_captions")
    handler = object.__new__(server.Handler)
    status, response = server._handler_reply(handler, handler._handle_extract, {"url": URL + "&t=18s"})
    assert status == 409 and response["code"] == "capture_policy_conflict", response
    assert not idx.get_yoink(VIDEO) and not idx.get_pins(VIDEO)
    assert idx.get_pending(pid)["status"] == "pending"
    assert capture_queue.worker_pass(server)
    check_saved(keep_clips)


@pytest.mark.parametrize("short_first", [True, False])
def test_paused_session_joins_either_link_order(keep_clips, monkeypatch, short_first):
    from tests.test_capture_queue_fix2 import isolate_sessions, refuse_metadata
    isolate_sessions(keep_clips.root, monkeypatch)
    handler = object.__new__(server.Handler)
    _, started = server._handler_reply(handler, handler._handle_session_start, {"name": "Finches"})
    sid = started["session_id"]
    links = [PASTE, URL] if short_first else [URL, PASTE]
    with monkeypatch.context() as patch:
        refuse_metadata(keep_clips.root, patch, "bot_check")
        answers = [server._handler_reply(handler, handler._handle_session_add, {
            "url": link, "session_id": sid})[1] for link in links]
    pid = answers[0]["pending_id"]
    assert answers[1]["pending_id"] == pid and answers[1]["already_queued"]
    row = keep_clips.idx.get_pending(pid)
    assert (row["source"], row["url"]) == ("short_video", URL)
    with keep_clips.idx.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET retry_after='2000-01-01' WHERE pending_id=?", (pid,))
    assert capture_queue.worker_pass(server)
    assert len(server._read_session(sid)["videos"]) == 1
    check_saved(keep_clips, kept=True)


@pytest.mark.parametrize("via", ["direct", "worker", "uoink_video"])
def test_failed_capture_keeps_a_retryable_short_link(keep_clips, monkeypatch, via):
    jobs = []
    def failed(*a, **kw):
        raise RuntimeError("fixture metadata unavailable")

    def record(job):
        jobs.append(job)
        return job

    handler = object.__new__(server.Handler)
    with monkeypatch.context() as patch:
        patch.setattr(server, "_record_single_extract_job", record_job)
        patch.setattr(server, "_add_job_record", record)
        patch.setattr(server, "_fetch_metadata", failed)
        if via == "worker":
            keep_clips.idx.enqueue_pending(SHORT, 30, "2000-01-01")
            assert capture_queue.worker_pass(server)
        elif via == "direct":
            _, response = server._handler_reply(handler, handler._handle_extract, {"url": PASTE})
            assert not response["ok"]
        else:
            assert not tools.call_tool("uoink_video", {"url": PASTE, "detail": "full"})["ok"]
    job, = jobs
    assert job["state"] == "failed" and job["source_url"] == SHORT
    status, response = server._handler_reply(handler, handler._handle_extract, {"url": job["source_url"]})
    assert status == 200 and response["ok"]
    check_saved(keep_clips, kept=True)


def test_wait_for_live_end_preserves_short_format_and_timestamp(keep_clips, monkeypatch):
    handler = object.__new__(server.Handler)
    with monkeypatch.context() as patch:
        patch.setattr(server, "_fetch_metadata", lambda url: {"id": VIDEO, "live_status": "is_live"})
        status, result = server._handler_reply(handler, handler._handle_extract, {"url": SHORT+"?t=24s"})
        assert status == 200 and result["reason"] == "live_stream", result
    pid = result["pending_id"]
    with keep_clips.idx.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET retry_after='2000-01-01' WHERE pending_id=?", (pid,))
    assert capture_queue.worker_pass(server)
    assert [p["seconds"] for p in keep_clips.idx.get_pins(VIDEO)] == [24]
    check_saved(keep_clips, kept=True)


@pytest.mark.parametrize("queued,incoming", [(SHORT, URL), (URL, SHORT)])
def test_busy_waiter_joins_an_alias_without_creating_a_second_job(keep_clips, monkeypatch, queued, incoming):
    idx = keep_clips.idx
    pid = idx.enqueue_pending(queued, 30, "2000-01-01")
    handler = object.__new__(server.Handler)
    with monkeypatch.context() as patch:
        patch.setitem(server._ManualOwnership.slot_waiters, server._manual_capture_key(URL), 1)
        status, result = server._handler_reply(handler, handler._handle_extract,
                                               {"url": incoming, "shelf": "Chicks"})
    assert status == 200 and result["already_queued"] and result["pending_id"] == pid, result
    assert not idx.get_yoink(VIDEO)
    assert capture_queue.worker_pass(server)
    assert idx.get_pending(pid)["status"] == "succeeded"
    assert idx.get_yoink(VIDEO)["topic"] == "Chicks"
    check_saved(keep_clips, kept=True)
    assert not capture_queue.worker_pass(server)


@pytest.mark.parametrize("link", [SHORT + "?start=1m4s&si=unused", URL + "&t=64s&si=unused"])
def test_any_video_paste_keeps_the_requested_moment(keep_clips, link):
    handler = object.__new__(server.Handler)
    status, result = server._handler_reply(handler, handler._handle_extract_any, {"url": link})
    assert status == 200 and result["ok"], result
    assert [pin["seconds"] for pin in keep_clips.idx.get_pins(VIDEO)] == [64]
    check_saved(keep_clips, short=link.startswith(SHORT), kept=link.startswith(SHORT))


@pytest.mark.parametrize("mode,compatible", [("full", False), ("save_captions", True)])
def test_captions_pin_respects_the_pending_policy(keep_clips, mode, compatible):
    idx = keep_clips.idx
    pid = idx.enqueue_pending(URL, 30, "2000-01-01", mode)
    handler = object.__new__(server.Handler)
    status, result = server._handler_reply(handler, handler._handle_extract,
                                           {"url": SHORT + "?t=21s", "detail": "captions"})
    if compatible:
        assert status == 200 and result["queued"] and result["pending_id"] == pid, result
        assert result["detail"] == "captions" and result["pinned_seconds"] == 21
    else:
        assert status == 409 and result["code"] == "capture_policy_conflict", result
    assert not idx.get_yoink(VIDEO)
    assert capture_queue.worker_pass(server)
    assert idx.get_pending(pid)["status"] == "succeeded"
    assert [p["seconds"] for p in idx.get_pins(VIDEO)] == ([21] if compatible else [])
    check_saved(keep_clips, short=compatible)


@pytest.mark.parametrize("request_url,retry_url,seconds", [
    (PASTE + "&t=4s", SHORT + "?t=4s", 4),
    (SHORT + "?start=0&si=ignored", SHORT + "?t=0s", 0),
    (URL + "&si=ignored&start=1m2s", URL + "&t=62s", 62),
    ("https://youtu.be/" + VIDEO + "?t=2h1s", URL + "&t=7201s", 7201),
])
def test_failed_pin_can_retry_from_helper_history_after_restart(
        keep_clips, monkeypatch, request_url, retry_url, seconds):
    """A second popup or Activity has only the job, not the first browser's URL."""
    idx = keep_clips.idx
    handler = object.__new__(server.Handler)
    monkeypatch.setattr(server, "_jobs", {})
    monkeypatch.setattr(server, "_record_single_extract_job", record_job)

    def fail(*a, **kw):
        raise RuntimeError("fixture interruption before download")

    with monkeypatch.context() as patch:
        patch.setattr(server, "_fetch_metadata", fail)
        status, failed = server._handler_reply(handler, handler._handle_extract, {"url": request_url})
        assert status == 200 and not failed["ok"]
        assert not idx.get_yoink(VIDEO) and not idx.get_pins(VIDEO)
    server._jobs.clear()
    server._restore_jobs_from_disk()
    job, = server._list_public_jobs("single")
    assert job["id"] == failed["job_id"] and job["state"] == "failed"
    assert job["source_url"] == retry_url
    # A stale publication must not supersede the failed retry, in either spelling.
    for spelling in (SHORT, URL):
        assert server._publication_retry_superseded_locked(spelling, "old-receipt", {})
        assert not server._publication_retry_superseded_locked(
            spelling, "own-receipt", {"job_id": job["id"]})
    status, saved = server._handler_reply(handler, handler._handle_extract, {"url": job["source_url"]})
    assert status == 200 and saved["ok"] and saved["pinned_seconds"] == seconds
    assert [pin["seconds"] for pin in idx.get_pins(VIDEO)] == [seconds]
    check_saved(keep_clips, short=retry_url.startswith(SHORT), kept=retry_url.startswith(SHORT))
    server._jobs.clear()
    server._restore_jobs_from_disk()
    completed, = server._list_public_jobs("single")
    assert completed["state"] == "completed" and completed["source_url"] == URL
    assert idx.get_job(failed["job_id"]) is None


@pytest.mark.parametrize("link", [SHORT + "?t=4s", URL + "&start=4"])
def test_pacer_busy_after_ownership_keeps_the_pending_pin(keep_clips, monkeypatch, link):
    def busy(*a, **kw):
        raise capture_queue.PacerWait("busy")

    handler = object.__new__(server.Handler)
    with monkeypatch.context() as patch:
        patch.setattr(server, "_fetch_metadata", busy)
        status, response = server._handler_reply(handler, handler._handle_extract, {"url": link})
    assert status == 200 and response["queued"]
    assert response["pinned_seconds"] == 4
    pid = response["pending_id"]
    idx = keep_clips.idx
    assert idx.get_pending(pid)["url"] == (SHORT if link.startswith(SHORT) else URL)
    assert capture_queue.worker_pass(server)
    assert idx.get_pending(pid)["status"] == "succeeded"
    assert [p["seconds"] for p in idx.get_pins(VIDEO)] == [4]
    check_saved(keep_clips, short=link.startswith(SHORT), kept=link.startswith(SHORT))


def test_retry_identity_never_merges_other_query_fields_or_platforms(keep_clips, monkeypatch):
    jobs = {}
    monkeypatch.setattr(server, "_jobs", jobs)
    others = (SHORT + "?t=2s&v=other000001", URL + "&feature=share", SHORT + "?t=oops",
              "https://x.com/example/status/123?t=2s", "https://x.com/example/status/123",
              "https://www.youtube.com/shorts/other000001?t=2s")
    for link in others + (URL, SHORT + "?t=4s", URL + "&t=0s"):
        record_job(link, server._now_iso(), error="test")
    assert {job["source_url"] for job in jobs.values()} == {*others, URL + "&t=0s"}


@pytest.mark.parametrize("link", [SHORT + "?t=4s", URL + "&t=4s"])
@pytest.mark.parametrize("options", [{}, {"detail": "light"}])
def test_retried_pin_resolves_the_failure_after_an_independent_save(keep_clips, monkeypatch, link, options):
    """Another path, such as a playlist, can publish the video before Retry."""
    idx = keep_clips.idx
    handler = object.__new__(server.Handler)
    monkeypatch.setattr(server, "_jobs", {})
    monkeypatch.setattr(server, "_record_single_extract_job", record_job)

    def fail(*a, **kw):
        raise RuntimeError("fixture interruption before download")

    with monkeypatch.context() as patch:
        patch.setattr(server, "_fetch_metadata", fail)
        status, failed = server._handler_reply(handler, handler._handle_extract, {"url": link, **options})
        assert status == 200 and not failed["ok"]
    keep_clips.save_video("full")
    server._jobs.clear()
    server._restore_jobs_from_disk()
    original, = server._list_public_jobs("single")
    assert original["state"] == "failed" and original["source_url"] == link
    monkeypatch.setattr(server, "_fetch_metadata", lambda *a, **k: pytest.fail("fetched again"))
    status, reply = server._handler_reply(handler, handler._handle_extract, {"url": link, **options})
    assert status == 200 and reply["ok"] and reply["reused"] and reply["pinned_seconds"] == 4
    assert [pin["seconds"] for pin in idx.get_pins(VIDEO)] == [4]
    server._jobs.clear()
    server._restore_jobs_from_disk()
    finished, = server._list_public_jobs("single")
    assert finished["state"] == "completed" and finished["source_url"] == URL
    assert idx.get_job(failed["job_id"]) is None


@pytest.mark.parametrize("prior,mode", [
    (SHORT + "?t=5s", "full"),
    (SHORT + "?t=4s", "save_captions"),
    (SHORT, "full"),
    ("https://www.youtube.com/shorts/other000001?t=4s", "full"),
])
def test_pin_alone_does_not_hide_an_unrelated_failure(keep_clips, monkeypatch, prior, mode):
    handler = object.__new__(server.Handler)
    monkeypatch.setattr(server, "_jobs", {})
    monkeypatch.setattr(server, "_record_single_extract_job", record_job)
    keep_clips.save_video("full")
    first = record_job(prior, server._now_iso(), error="test", long_video_mode=mode)
    status, result = server._handler_reply(handler, handler._handle_extract, {"url": SHORT + "?t=4s"})
    assert status == 200 and result["pinned_seconds"] == 4 and result["reused"]
    assert server._list_public_jobs("single") == [first]
    assert keep_clips.idx.get_job(first["id"])["status"] == "failed"


def test_a_newer_attempt_during_repin_keeps_its_activity_entry(keep_clips, monkeypatch):
    handler = object.__new__(server.Handler)
    monkeypatch.setattr(server, "_jobs", {})
    monkeypatch.setattr(server, "_record_single_extract_job", record_job)
    keep_clips.save_video("full")
    link = SHORT + "?t=4s"
    record_job(link, server._now_iso(), error="first", long_video_mode="full")
    add = moments.add

    def finish_during_pin(*args, **kwargs):
        saved = add(*args, **kwargs)
        record_job(link, server._now_iso(), error="newer", long_video_mode="full")
        return saved

    monkeypatch.setattr(moments, "add", finish_during_pin)
    status, reply = server._handler_reply(handler, handler._handle_extract, {"url": link})
    assert status == 200 and reply["pinned_seconds"] == 4
    newer, = server._list_public_jobs("single")
    assert newer["state"] == "failed" and newer["error"] == "newer"
    assert keep_clips.idx.get_job(newer["id"])["error"] == "newer"


@pytest.fixture
def extension_capture(keep_clips, monkeypatch):
    from io import BytesIO

    monkeypatch.setattr(server, "_jobs", {})
    monkeypatch.setattr(server, "_record_single_extract_job", record_job)
    monkeypatch.setattr(server, "TOKEN", "fixture")
    monkeypatch.setattr(server, "_allowed_extension_ids", lambda: {"fixture"})

    def submit(link, *, origin="chrome-extension://fixture", token="fixture", **options):
        handler = object.__new__(server.Handler)
        handler.path, handler.command = "/extract", "POST"
        handler.server = SimpleNamespace(server_address=("127.0.0.1", 18121))
        handler.client_address = ("127.0.0.1", 18121)
        data = json.dumps(dict(url=link, interval=30, **options)).encode()
        handler.headers = {"Host": "127.0.0.1:18121", "Origin": origin, "X-Uoink-Token": token,
                           "Content-Length": str(len(data)), "Content-Type": "application/json"}
        handler.wfile, handler.rfile = BytesIO(), BytesIO(data)
        handler.connection = SimpleNamespace(gettimeout=lambda: None, settimeout=lambda timeout: None)
        res = {}
        handler.send_response = lambda status: res.update(status=status)
        handler.send_header = lambda *a: None
        handler.end_headers = lambda: None
        handler.do_POST()
        return res["status"], json.loads(handler.wfile.getvalue())

    return submit


@pytest.mark.parametrize("source", [URL, SHORT])
@pytest.mark.parametrize("seconds", [None, 0, 4])
def test_old_extension_retries_captions_without_media(keep_clips, extension_capture, source, seconds):
    def at(link):
        return link if seconds is None else moments.citation_link(link, seconds, youtube=True, lead=0)

    record_job(at(source), server._now_iso(), error="interrupted", long_video_mode="save_captions")
    # 3.18.1 and 3.20 convert Shorts to watch links and send only the interval.
    status, result = extension_capture(at(URL))
    assert status == 200 and result["ok"]
    side = check_saved(keep_clips, short=source == SHORT, kept=False)
    assert side["detail"] == "captions" and not side["comments"]
    assert not any("-f" in cmd or "--write-comments" in cmd for cmd in keep_clips.calls)
    assert [p["seconds"] for p in keep_clips.idx.get_pins(VIDEO)] == ([] if seconds is None else [seconds])
    job, = server._list_public_jobs("single")
    assert job["state"] == "completed"


@pytest.mark.parametrize("other", ["dashboard", "explicit", "different_pin", "done", "unrelated"])
def test_only_matching_implicit_extension_retry_uses_previous_choices(keep_clips, extension_capture, other):
    failed = SHORT + "?t=4s" if other != "unrelated" else "https://www.youtube.com/shorts/other000001?t=4s"
    record_job(failed, server._now_iso(), error="interrupted", long_video_mode="save_captions")
    if other == "done":
        record_job(URL, server._now_iso(), result={"ok": True}, long_video_mode="save_captions")
    options = {"origin": "http://127.0.0.1:18121"} if other == "dashboard" else {}
    if other == "explicit":
        options["long_video_mode"] = "full"
    link = URL + ("&t=5s" if other == "different_pin" else "&t=4s")
    status, result = extension_capture(link, **options)
    assert status == 200 and result["ok"]
    check_saved(keep_clips, short=False)
    assert any("-f" in cmd for cmd in keep_clips.calls)


@pytest.mark.parametrize("spelling", ["4", "04s", "0m4s", "00h00m04s"])
def test_legacy_paste_matches_the_saved_pin_after_restart(keep_clips, extension_capture, spelling):
    # An old popup keeps the spelling of the pasted timestamp, even for start=.
    record_job(SHORT + "?t=4s", server._now_iso(), error="interrupted", long_video_mode="save_captions")
    server._jobs.clear()
    server._restore_jobs_from_disk()
    status, result = extension_capture(URL + "&t=" + spelling)
    assert status == 200 and result["ok"] and result["pinned_seconds"] == 4
    assert not any("-f" in cmd or "--write-comments" in cmd for cmd in keep_clips.calls)
    side = check_saved(keep_clips, short=True, kept=False)
    assert side["detail"] == "captions"
    assert [pin["seconds"] for pin in keep_clips.idx.get_pins(VIDEO)] == [4]
    job, = server._list_public_jobs("single")
    assert job["state"] == "completed"


@pytest.mark.parametrize("suffix", [
    "&t=4&t=5", "&t=4&feature=share", "&feature=x&t=0m4s", "&t=4#other", "&t=4%73",
    "&t=invalid", "&t=2147483648", "&t=", "&t=4s&start=4", "&start=4", "&t=0m5s",
])
def test_legacy_paste_rejects_unrelated_or_ambiguous_pins(keep_clips, extension_capture, suffix):
    record_job(SHORT + "?t=4s", server._now_iso(), error="interrupted", long_video_mode="save_captions")
    request = {"url": URL + suffix, "interval": 30}
    assert server._legacy_extension_retry(request) is request
    # A malformed timestamp also must not match a failed save with no pin.
    record_job(SHORT, server._now_iso(), error="interrupted", long_video_mode="save_captions")
    assert server._legacy_extension_retry(request) is request


def test_old_extension_light_retry_preserves_the_pin_and_light_save(keep_clips, extension_capture):
    record_job(SHORT + "?t=4s", server._now_iso(), error="interrupted", long_video_mode="agent_light")
    status, result = extension_capture(URL + "&t=4s")
    assert status == 200 and result["ok"] and result["pinned_seconds"] == 4
    side = check_saved(keep_clips)
    assert side["long_video_mode"] == "agent_light"
    assert not any("-f" in cmd for cmd in keep_clips.calls)


def test_legacy_retry_still_requires_the_helper_token(keep_clips, extension_capture):
    failed = record_job(SHORT, server._now_iso(), error="interrupted", long_video_mode="save_captions")
    status, result = extension_capture(URL, token="incorrect")
    assert status == 403 and not result["ok"]
    assert not keep_clips.calls and not keep_clips.idx.get_yoink(VIDEO)
    assert server._list_public_jobs("single") == [failed]
