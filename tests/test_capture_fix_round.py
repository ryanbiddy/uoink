"""3.19.1 fix round (review of the capture-slot and X-post fixes).

Each test names the review finding it covers. Fakes only: no network, no
model, no real capture. The one cross-process test starts a plain Python
child that holds a lock file; it never runs a model.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

import asr_worker  # noqa: E402
import index as index_mod  # noqa: E402
import server  # noqa: E402
import uoink_mcp_tools as tools  # noqa: E402
import x_extractor  # noqa: E402
from test_capture_slot_busy import (  # noqa: E402,F401  (slot is a fixture)
    FIRST, SECOND, Probe, run, slot, _no_caption_subprocess)

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _hold_first(slot):
    first = Probe()
    run(server.Handler._handle_extract, first, {"url": FIRST, "interval": 30})
    assert slot.stuck.wait(5), "the first capture never started"
    return first


def _answer_within(target, *args, seconds=5):
    thread, box = run(target, *args)
    thread.join(seconds)
    assert not thread.is_alive(), "the save hung instead of answering"
    return box.get("value")


# ---- finding 1 (round 3): a link being saved is waited for, as on main -----

def _published(slot, video_id="aaaaaaaaaaa"):
    slot.idx.upsert_yoink({"video_id": video_id, "slug": "clip-a", "title": "Clip a",
                           "topic": "AI", "yoinked_at": "2026-12-01T00:00:00",
                           "corpus_path": str(Path(server.DESKTOP_ROOT) / "AI" / "clip-a" / "clip-a.md"),
                           "sidecar_path": "", "metadata_json": "{}"}, content="Clip a")


def _reuse_is_complete(monkeypatch):
    monkeypatch.setattr(server, "_source_service", lambda: SimpleNamespace(
        publication_evidence_for_reuse=lambda vid: SimpleNamespace(complete=True, conflict=None, reason="")))


def test_same_link_during_a_healthy_capture_waits_and_reuses_it(slot, monkeypatch):
    _reuse_is_complete(monkeypatch)
    _hold_first(slot)
    again = Probe()
    thread, _ = run(server.Handler._handle_extract, again, {"url": FIRST, "interval": 30})
    thread.join(1.0)  # well past the 0.3 s slot wait: still waiting for the save
    assert thread.is_alive() and again.sent == [], "a second request must wait, not fail"
    _published(slot)
    slot.release.set()
    thread.join(5)
    status, reply = again.sent[-1]
    assert status == 200 and reply["ok"] is True and reply.get("reused") is True, reply
    assert slot.idx.list_pending(limit=10) == []


def test_an_in_flight_moment_pin_is_still_recorded(slot, monkeypatch):
    _reuse_is_complete(monkeypatch)
    _hold_first(slot)
    pin = Probe()
    thread, _ = run(server.Handler._handle_extract, pin, {"url": FIRST + "&t=95", "interval": 30})
    thread.join(1.0)
    assert thread.is_alive()
    _published(slot)
    slot.release.set()
    thread.join(5)
    status, reply = pin.sent[-1]
    assert status == 200 and reply.get("reused") is True, reply
    seconds = [row[0] for row in slot.idx._conn.execute(
        "SELECT seconds FROM item_moments WHERE video_id='aaaaaaaaaaa'")]
    assert seconds == [95]


def test_link_the_retry_worker_waits_on_answers_already_queued(slot, monkeypatch):
    monkeypatch.setattr(server._platform, "require_media", lambda: None)
    _hold_first(slot)
    second = Probe()
    _answer_within(server.Handler._handle_extract, second, {"url": SECOND, "interval": 30})
    queued = second.sent[-1][1]
    assert queued["queued"] is True and FIRST in queued["busy"]
    # The retry worker claims the row, takes SECOND's identity and waits on the slot.
    worker, _ = run(server._retry_pending_one)
    for _ in range(100):
        if (slot.idx.get_pending(queued["pending_id"]) or {}).get("status") == "running":
            break
        time.sleep(0.05)
    time.sleep(0.2)
    assert worker.is_alive(), "the retry worker should be waiting on the busy slot"
    again = Probe()
    _answer_within(server.Handler._handle_extract, again, {"url": SECOND, "interval": 30})
    status, reply = again.sent[-1]
    assert status == 200 and reply["already_queued"] is True
    assert reply["pending_id"] == queued["pending_id"]


# ---- finding 2: uoink_video gets the bounded wait --------------------------

def test_uoink_video_answers_busy_instead_of_waiting(slot):
    _hold_first(slot)
    tools.bind_backend(server)
    reply = _answer_within(tools.uoink_video, {"url": SECOND})
    assert reply["ok"] is True and reply["queued"] is True and reply["reason"] == "capture_busy"
    assert FIRST in reply["busy"]


def test_a_save_waits_its_turn_behind_another_process(tmp_path, monkeypatch):
    """Round 3: processes take turns on the foreground transcription slot as
    on main. A real second process holds it for a moment; this save waits,
    then gets the slot (no give-up, no TranscriptionBusy)."""
    holder = subprocess.Popen(
        [sys.executable, "-B", "-c", textwrap.dedent("""
            import sys, time
            sys.path.insert(0, sys.argv[1])
            import asr_worker as w
            from pathlib import Path
            lease = w._try_file(Path(sys.argv[2]) / "asr-foreground.request.lock")
            print("held", flush=True)
            time.sleep(1.5)
        """), str(ROOT), str(tmp_path)],
        stdout=subprocess.PIPE, text=True, creationflags=NO_WINDOW)
    try:
        assert holder.stdout.readline().strip() == "held"

        def got_the_slot(_lease):
            raise RuntimeError("got the slot")
        monkeypatch.setattr(asr_worker, "_spawn", got_the_slot)
        asr_worker.enable_offload(log_dir=tmp_path)
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="got the slot"):
            asr_worker.call("transcribe_media", {"media_path": "clip.wav"})
        assert time.monotonic() - started >= 0.8, "it must wait for the other process"
        assert not hasattr(asr_worker, "TranscriptionBusy")
    finally:
        holder.kill()
        holder.wait(10)
        asr_worker.disable_offload()


# ---- finding 3: callers read the new answers right -------------------------

def test_extract_any_x_text_answer_carries_folder_and_markdown(monkeypatch, tmp_path):
    import test_x_capture_evidence as xt
    result = xt.extract("photos")
    note = tmp_path / "X" / "example-1" / "x.md"
    note.parent.mkdir(parents=True)
    note.write_text("# Post text", encoding="utf-8")
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
    monkeypatch.setattr(server, "_read_settings", lambda: {"x_text_capture_enabled": True})
    monkeypatch.setattr(x_extractor, "extract_x_thread", lambda _url, **_k: result)
    monkeypatch.setattr(server, "_persist_x_thread", lambda result, topic=None: "x_saved")
    monkeypatch.setattr(server, "_save_x_video_poster", lambda *_a: None)
    monkeypatch.setattr(server, "_get_index", lambda: SimpleNamespace(
        get_yoink=lambda vid: {"corpus_path": str(note), "slug": "example-1"} if vid == "x_saved" else None))
    probe = Probe()
    server.Handler._handle_extract_any(probe, {"url": "https://x.com/example/status/1800000000000000001"})
    status, reply = probe.sent[-1]
    # The extension's right-click save copies yoink_md and names the folder.
    assert status == 200 and reply["ok"] is True and reply["video_id"] == "x_saved"
    assert reply["yoink_md"] == "# Post text" and reply["folder"] == str(note.parent)


def test_suite_job_follows_a_queued_answer_to_its_retry_row(monkeypatch, tmp_path):
    idx = index_mod.Index.open(tmp_path / "index.db")
    try:
        pending_id, _ = idx.enqueue_pending_once(SECOND, 30, "2026-01-01T00:00:00", "full")
        monkeypatch.setattr(server, "_get_index", lambda: idx)
        monkeypatch.setattr(server, "_suite_capture_jobs", {})
        monkeypatch.setattr(server, "_suite_capture_find_saved", lambda *_a: {"video_id": "bbbbbbbbbbb"})
        monkeypatch.setattr(server, "_suite_capture_run_tool", lambda *_a: {
            "ok": True, "queued": True, "pending_id": pending_id, "reason": "capture_busy"})
        job_id = "job_20260101_000000_abcdef"
        server._suite_capture_jobs[job_id] = {"status": "queued", "source": "youtube_video",
                                              "canonical": SECOND, "item_id": None, "message": None}
        server._suite_capture_settle(job_id, "youtube_video", SECOND, "uoink_video", "url")
        status, body = server._suite_capture_job_status(job_id)
        assert status == 202 and body["status"] == "queued", body
        idx.mark_pending_running(pending_id)
        idx.mark_pending_succeeded(pending_id, "job_x", expected_status="running")
        status, body = server._suite_capture_job_status(job_id)
        assert status == 200 and body["status"] == "saved"
    finally:
        idx.close()


def test_dashboard_library_box_does_not_blame_youtube_for_a_busy_queue():
    from test_dashboard_launch_capture_status import run_js
    note = run_js("""
        state.libraryRuns = [{id: 'r1'}];
        finishLibraryRun({id: 'r1', endpoint: '/extract', label: 'X post', source: 'x_video'},
          {ok: true, queued: true, reason: 'capture_busy', pending_id: 4,
           busy: 'Another save is still running: https://example.com/v (transcribing, since 2026-12-09 10:00:00).'});
        els.libraryCaptureNote.textContent""")
    assert "YouTube" not in note
    assert note.startswith("Another save is still running: https://example.com/v")
    assert "queued" in note


def test_extension_queued_notice_says_another_save_is_running():
    script = r"""
        const fs = require('node:fs'); const vm = require('node:vm');
        const ctx = {console, Date, Number, String, JSON}; vm.createContext(ctx);
        vm.runInContext(fs.readFileSync('extension/lib/ui.js', 'utf8'), ctx);
        process.stdout.write(JSON.stringify([
          ctx.UoinkUI.queuedMessage({ok: true, queued: true, reason: 'capture_busy', pending_id: 3}),
          ctx.UoinkUI.queuedMessage({ok: true, queued: true}),
        ]));"""
    done = subprocess.run(["node", "-e", script], cwd=ROOT, text=True, capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    busy, plain = json.loads(done.stdout)
    assert busy.startswith("Queued - another save is still running")
    assert plain == "Queued - will retry soon."


# ---- finding 4: honest stall messages on retries and sampled sections -----

def _unfinished(folder, *media):
    folder.mkdir(parents=True)
    (folder / server.CAPTURE_INCOMPLETE_NAME).write_text(
        "Uoink has not finished saving this capture yet.\n\nurl: https://example.com/v\n"
        "started: 2026-12-09T10:00:00\n", encoding="utf-8")
    for name in media:
        (folder / name).write_bytes(b"\x00\x00\x00\x18ftypmp4")


def test_a_second_stall_on_an_unfinished_folder_points_to_finish(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
    folder = tmp_path / "AI" / "clip"
    _unfinished(folder, "video.mp4")
    error = server._transcription_stalled_error(folder, {"error": "Transcription stopped."})
    assert "earlier save is unchanged" not in str(error)
    assert "video is kept" in str(error) and "Finish" in str(error)
    assert "What happened" in (folder / server.CAPTURE_INCOMPLETE_NAME).read_text(encoding="utf-8")


def test_sampled_sections_do_not_promise_finish_reuses_them(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
    folder = tmp_path / "AI" / "long"
    _unfinished(folder, "video-chunk-001.mp4", "video-chunk-002.mp4")
    error = server._transcription_stalled_error(folder, {"error": "Transcription stopped."})
    assert "video is kept" not in str(error) and "downloads the video again" in str(error)


def test_a_finished_save_being_refreshed_stays_as_it_was(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
    folder = tmp_path / "AI" / "done"
    folder.mkdir(parents=True)
    (folder / "done.md").write_text("# Done", encoding="utf-8")
    error = server._transcription_stalled_error(folder, {"error": "Transcription stopped."})
    assert "earlier save is unchanged" in str(error)


# ---- finding 5: the chain budget covers every request ----------------------

def _post(number, reply_to=None, **extra):
    payload = {"id_str": str(number), "text": f"post {number}",
               "user": {"name": "Example", "screen_name": "example"},
               "created_at": "2026-12-01T00:00:00.000Z", **extra}
    if reply_to:
        payload.update(in_reply_to_status_id_str=str(reply_to), in_reply_to_screen_name="example")
    return payload


def test_a_hop_cut_off_by_the_budget_is_marked_cut_short(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock["now"])

    def fetch(post_id, **_kwargs):
        if post_id == "3":
            clock["now"] += 30
            return _post(3, 2)
        clock["now"] += 40  # the earlier post's request runs out the budget
        raise x_extractor.XFetchError("Couldn't reach X: timed out", "network")
    result = x_extractor.extract_x_thread("https://x.com/example/status/3", _fetch=fetch)
    root = result["metadata"]["x_capture"]["posts"][0]
    assert root["missing_parent"]["reason"] == x_extractor.CHAIN_TIME_LIMIT_REASON
    assert "cut short" in result["markdown"]


def test_the_supplement_for_a_post_only_gets_the_time_left(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock["now"])
    monkeypatch.setattr(x_extractor, "_urlopen", lambda *_a, **_k: pytest.fail("no network"))
    supplements = []

    def syndication(post_id, timeout=20):
        clock["now"] += 50  # X answered slowly
        return _post(2, 1, parent=_post(1))

    def complete(data, post_id, *, timeout=20, **_kwargs):
        supplements.append(timeout)
        return data
    monkeypatch.setattr(x_extractor, "fetch_syndication_json", syndication)
    monkeypatch.setattr(x_extractor, "complete_payload", complete)
    # 3.20: the switch is set here, not read from this computer's settings,
    # and the thread lookup it now makes gets only the time left too.
    monkeypatch.setattr(x_extractor, "_fxtwitter_gate", lambda: True)
    monkeypatch.setattr(x_extractor, "_fxtwitter_thread_gate", lambda: True)
    x_extractor.reset_fxtwitter_state()
    lookups = []

    def thread(post_id, *, timeout=20):
        lookups.append(timeout)
        return []
    monkeypatch.setattr(x_extractor, "fetch_fxtwitter_thread", thread)
    x_extractor.extract_x_thread("https://x.com/example/status/2", fxtwitter=True)
    assert supplements and all(t <= 10 for t in supplements), supplements
    assert lookups and all(t <= 10 for t in lookups), lookups


def test_an_embedded_parent_supplement_only_gets_the_time_left(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock["now"])
    timeouts = []

    def fetch(post_id, **_kwargs):
        clock["now"] += 45
        return _post(2, 1, parent=_post(1))

    def supplement(post_id, timeout=20):
        timeouts.append(timeout)
        return None
    x_extractor.extract_x_thread("https://x.com/example/status/2", _fetch=fetch, _supplement=supplement)
    assert timeouts == [15]


# ---- finding 6: pins and the right owner -----------------------------------

def test_a_pin_on_a_saved_video_while_busy_is_not_requeued(slot):
    slot.idx.upsert_yoink({"video_id": "bbbbbbbbbbb", "slug": "clip-b", "title": "Clip b",
                           "topic": "AI", "yoinked_at": "2026-12-01T00:00:00",
                           "corpus_path": str(Path(server.DESKTOP_ROOT) / "AI" / "clip-b" / "clip-b.md"),
                           "sidecar_path": "", "metadata_json": "{}"}, content="Clip b")
    _hold_first(slot)
    pin = Probe()
    _answer_within(server.Handler._handle_extract, pin,
                   {"url": SECOND + "&t=95", "interval": 30})
    status, reply = pin.sent[-1]
    assert status == 200 and reply.get("reused") is True and reply.get("queued") is None, json.dumps(reply)
    assert slot.idx.list_pending(limit=10) == []


def test_the_busy_note_names_a_playlist_save_that_holds_the_slot(slot):
    playlist_video = "https://www.youtube.com/watch?v=ccccccccccc"
    held, release = threading.Event(), threading.Event()

    def playlist_worker():  # the playlist worker takes the slot with no live entry
        with server._manual_extraction_ownership(playlist_video):
            held.set()
            release.wait(10)
    thread, _ = run(playlist_worker)
    assert held.wait(5)
    try:
        second = Probe()
        _answer_within(server.Handler._handle_extract, second, {"url": SECOND, "interval": 30})
        assert playlist_video in second.sent[-1][1]["busy"]
    finally:
        release.set()
        thread.join(5)


# ---- finding 7: a stall through the real worker call -----------------------

def test_a_stall_through_asr_worker_call_stops_the_transcript(monkeypatch, tmp_path):
    """A real transcription child (fake faster-whisper that never answers)
    goes silent; asr_worker.call ends it and the capture is told to stop."""
    fakes = tmp_path / "fakes" / "faster_whisper"
    fakes.mkdir(parents=True)
    (fakes / "__init__.py").write_text(textwrap.dedent('''
        import time
        class _Info:
            language, language_probability, duration = "en", 0.99, 129.0
        class WhisperModel:
            def __init__(self, *a, **k):
                pass
            def transcribe(self, audio, **k):
                time.sleep(60)
                return iter([]), _Info()
    '''), encoding="utf-8")
    media = tmp_path / "video.mp4"
    media.write_bytes(b"\x00\x00\x00\x18ftypmp4")
    monkeypatch.setenv("PYTHONPATH", str(fakes.parent))
    monkeypatch.setattr(asr_worker, "_inactivity_seconds", lambda *_: 1.5)
    monkeypatch.setattr(server, "_reliability_model_status", lambda _m=None: {"model": "tiny", "cached": True})
    monkeypatch.setattr(server, "_media_has_audio", lambda *_a, **_k: True)
    asr_worker.enable_offload(log_dir=tmp_path / "asr")
    try:
        entries, source, fallback = server._resolve_video_transcript(
            [], media, 129, settings={"asr_fallback_enabled": True, "whisper_model": "tiny"})
    finally:
        asr_worker.disable_offload()
    assert entries == [] and source is None
    assert fallback["status"] == "failed" and fallback["stopped"] is True
    assert "stopped making progress" in fallback["error"]
    assert asr_worker.status()["last_exit"]["reason"] == "timeout"


# ---- live check 2026-12-09: a video in a quoted post -----------------------

def test_a_video_in_a_quoted_post_still_goes_to_the_video_pipeline():
    """The 2026-12-08 bookmark (an X post quoting a video) has no media of its
    own. /extract/any used to save that video through yt-dlp; it still does."""
    url = "https://x.com/example/status/2090586056118726717"
    metadata = {"has_video": False, "x_capture": {"posts": [
        {"id": "2090586056118726717", "media": [], "quote": {"id": "9", "media": [{"type": "video"}]}}]}}
    assert x_extractor.video_post_url(metadata, url) == url
    plain = {"has_video": False, "x_capture": {"posts": [{"id": "1", "media": [], "quote": {"media": []}}]}}
    assert x_extractor.video_post_url(plain, url) == ""


# ---- round 3 ----------------------------------------------------------------

def test_a_busy_queue_row_reads_as_waiting_with_its_note(slot):
    _hold_first(slot)
    second = Probe()
    _answer_within(server.Handler._handle_extract, second, {"url": SECOND, "interval": 30})
    row, = slot.idx.list_pending(limit=10)
    assert row["last_error"] == server.PENDING_CAPTURE_BUSY  # a code, not words
    shaped = server._pending_with_long_video_mode(row)
    assert shaped["reason"] == "capture_busy" and shaped["last_error"] is None
    assert FIRST in shaped["busy"]


def test_dashboard_library_and_activity_show_a_busy_row_as_waiting():
    from test_dashboard_launch_capture_status import run_js
    out = run_js("""
        state.queue = {pending: [{pending_id: 7, url: 'https://www.youtube.com/watch?v=bbbbbbbbbbb',
          status: 'pending', attempt_count: 0, retry_after: '2026-12-09T10:00:00', last_error: null,
          reason: 'capture_busy', busy: 'Another save is still running: https://example.com/v (transcribing, since 2026-12-09 10:00:00).'}]};
        const item = libraryCaptureItems().find((i) => i.key === 'pending:7');
        const steps = activitySteps(state.queue.pending[0]);
        ({word: item.word, tone: item.tone, detail: item.detail, failed: steps.failed, label: steps.label})""")
    assert out["word"] == "Waiting" and out["tone"] == "wait"
    assert out["detail"].startswith("Another save is still running") and "YouTube" not in out["detail"]
    assert out["failed"] is False and out["label"] == "Waiting · another save is running"
    html = (ROOT / "assets" / "dashboard" / "index.html").read_text(encoding="utf-8")
    rule = html[html.index("    .state-detail {"):][:120]
    assert "overflow-wrap: anywhere" in rule and "min-width: 0" in rule


VIDEO_RULE_CASES = [
    ("own video", {"has_video": True, "x_capture": {"posts": [
        {"id": "12", "url": "https://x.com/e/status/12", "media": [{"type": "video"}]}]}},
     "https://x.com/e/status/12"),
    ("earlier post", {"has_video": True, "x_capture": {"posts": [
        {"id": "11", "url": "https://x.com/e/status/11", "media": [{"type": "gif"}]},
        {"id": "12", "url": "https://x.com/e/status/12", "media": []}]}},
     "https://x.com/e/status/12"),
    ("odd link", {"has_video": True, "x_capture": {"posts": [
        {"id": "13", "url": "javascript:alert(1)", "media": [{"type": "video"}]}]}},
     "https://x.com/e/status/14"),
    ("quoted video", {"has_video": False, "x_capture": {"posts": [
        {"id": "12", "media": [], "quote": {"id": "9", "media": [{"type": "video"}]}}]}},
     "https://x.com/e/status/12"),
    ("no video", {"has_video": False, "x_capture": {"posts": [
        {"id": "12", "media": [{"type": "photo"}], "quote": {"media": [{"type": "photo"}]}}]}},
     "https://x.com/e/status/12"),
]


def test_one_rule_for_the_video_half_in_python_dashboard_and_extension():
    expected = [x_extractor.video_post_url(meta, url) for _name, meta, url in VIDEO_RULE_CASES]
    assert expected == ["https://x.com/e/status/12", "https://x.com/e/status/11",
                        "https://x.com/i/status/13", "https://x.com/e/status/12", ""]
    cases = json.dumps([[meta, url] for _name, meta, url in VIDEO_RULE_CASES])
    script = r"""
        const fs = require('node:fs'); const vm = require('node:vm');
        const cases = JSON.parse(process.argv[1]);
        const ui = {console}; vm.createContext(ui);
        vm.runInContext(fs.readFileSync('extension/lib/ui.js', 'utf8'), ui);
        const html = fs.readFileSync('assets/dashboard/index.html', 'utf8');
        const start = html.indexOf('    function xPostVideoUrl(data, url) {');
        const dash = {}; vm.createContext(dash);
        vm.runInContext(html.slice(start, html.indexOf('    function xSavedLabel', start)), dash);
        process.stdout.write(JSON.stringify(cases.map(([meta, url]) => [
          ui.UoinkUI.xVideoPostUrl(meta, url), dash.xPostVideoUrl({metadata: meta}, url)])));"""
    done = subprocess.run(["node", "-e", script, cases], cwd=ROOT, text=True,
                          capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [[want, want] for want in expected]


def test_the_slot_holder_is_one_value_and_never_leaks_the_slot(monkeypatch):
    monkeypatch.setattr(server, "_extract_lock", threading.Lock())
    owner = server._ManualOwnership()
    owner.url = "https://example.com/v"
    with owner.process_slot():
        held = server._ManualOwnership.holder()
        assert isinstance(held, tuple) and held[0] is owner and held[1] == "https://example.com/v"
    assert server._ManualOwnership.holder() is None
    broken = server._ManualOwnership()
    monkeypatch.setattr(server._ManualOwnership, "claim_holder",
                        lambda self: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        with broken.process_slot():
            pass
    assert not server._extract_lock.locked(), "an error while taking the slot leaked it"


def test_suite_jobs_waiting_in_the_retry_queue_are_not_pruned(monkeypatch):
    jobs = {f"job_{n}": {"status": "saved"} for n in range(server._SUITE_CAPTURE_JOB_CAP - 1)}
    jobs["job_waiting"] = {"status": "queued", "pending_id": 4}
    jobs = {"job_waiting": jobs.pop("job_waiting"), **jobs}
    monkeypatch.setattr(server, "_suite_capture_jobs", jobs)
    server._suite_capture_prune_locked()
    assert "job_waiting" in server._suite_capture_jobs


def test_the_x_text_only_answer_stays_slim_for_agents(monkeypatch):
    """Moved here from the round-1 video test, where it became vacuous: an
    answer that carries the X evidence gives agents the slim view (F31)."""
    import test_x_capture_evidence as xt
    result = xt.extract("video")
    assert "variants" in json.dumps(result["metadata"]["x_capture"])  # the full record has them
    monkeypatch.setattr(server, "_read_settings", lambda: {"x_text_capture_enabled": True})
    monkeypatch.setattr(x_extractor, "extract_x_thread", lambda _url, **_k: result)
    monkeypatch.setattr(server, "_persist_x_thread", lambda result, topic=None: "x_saved")
    monkeypatch.setattr(server, "_save_x_video_poster", lambda *_a: None)
    monkeypatch.setattr(server.Handler, "_handle_extract",
                        lambda self, body: self._send_json(200, {"ok": False, "error": "no video"}))
    tools.bind_backend(server)
    reply = tools.uoink_url({"url": result["url"]})
    assert reply["ok"] is True and reply["video"] == {"ok": False, "error": "no video"}
    assert "x_capture" in reply["metadata"]
    assert "variants" not in json.dumps(reply) and "source_descriptors" not in json.dumps(reply)


# ---- round 4 ----------------------------------------------------------------

def test_a_finished_save_is_reused_when_another_capture_takes_the_slot_first(slot, monkeypatch):
    """B2: request 2 waits on the link's identity; the moment request 1 frees
    the slot another capture takes it. Request 2 still answers with the
    finished save instead of queueing a re-extract."""
    _reuse_is_complete(monkeypatch)
    _hold_first(slot)
    other_holds, other_release = threading.Event(), threading.Event()

    def other_capture():  # a playlist video waiting for the slot
        with server._manual_extraction_ownership("https://www.youtube.com/watch?v=ccccccccccc"):
            other_holds.set()
            other_release.wait(10)
    run(other_capture)
    again = Probe()
    thread, _ = run(server.Handler._handle_extract, again, {"url": FIRST, "interval": 30})
    time.sleep(0.5)
    _published(slot)
    slot.release.set()
    try:
        assert other_holds.wait(5), "the other capture should take the slot"
        thread.join(5)
        assert not thread.is_alive(), "request 2 waited on the slot the other capture holds"
        status, reply = again.sent[-1]
        assert status == 200 and reply.get("reused") is True, reply
        assert slot.idx.list_pending(limit=10) == [], "no re-extract was queued"
    finally:
        other_release.set()


def test_a_playlist_waiter_on_the_same_video_answers_right_away(slot):
    """B3: a playlist worker holds the video's identity and waits for the
    slot. A request for the same video (another URL form) answers at once."""
    _hold_first(slot)
    held = threading.Event()

    def playlist_worker():
        held.set()
        with server._manual_extraction_ownership(SECOND):
            pass
    run(playlist_worker)
    assert held.wait(5)
    for _ in range(100):
        if server._ManualOwnership.slot_waiters:
            break
        time.sleep(0.02)
    assert server._manual_capture_key(SECOND) in server._ManualOwnership.slot_waiters
    probe = Probe()
    _answer_within(server.Handler._handle_extract, probe,
                   {"url": "https://youtu.be/bbbbbbbbbbb", "interval": 30})
    status, reply = probe.sent[-1]
    assert status == 503 and reply["retryable"] is True and FIRST in reply["busy"], reply
    assert slot.idx.list_pending(limit=10) == [], "the playlist saves it; no second queue row"


@pytest.mark.parametrize("case", ["video_queued", "video_failed", "row_cancelled", "row_failed_busy"])
def test_suite_job_reads_nested_video_and_settled_rows_right(monkeypatch, tmp_path, case):
    idx = index_mod.Index.open(tmp_path / "index.db")
    try:
        pending_id, _ = idx.enqueue_pending_once(SECOND, 30, "2026-01-01T00:00:00", "full")
        idx.set_pending_error(pending_id, server.PENDING_CAPTURE_BUSY)
        monkeypatch.setattr(server, "_get_index", lambda: idx)
        monkeypatch.setattr(server, "_suite_capture_jobs", {})
        monkeypatch.setattr(server, "_suite_capture_find_saved", lambda *_a: {"video_id": "x_saved"})
        text = {"ok": True, "video_id": "x_saved", "title": "@example: a post", "tweets_captured": 1}
        result = {"video_queued": dict(text, video={"ok": True, "queued": True, "pending_id": pending_id}),
                  "video_failed": dict(text, video={"ok": False, "error": "X refused the video download."}),
                  }.get(case, {"ok": True, "queued": True, "pending_id": pending_id})
        monkeypatch.setattr(server, "_suite_capture_run_tool", lambda *_a: result)
        job_id = "job_20260101_000000_abcdef"
        server._suite_capture_jobs[job_id] = {"status": "queued", "source": "x_video",
                                              "canonical": SECOND, "item_id": None, "message": None}
        server._suite_capture_settle(job_id, "x_video", SECOND, "uoink_url", "url")
        if case == "row_cancelled":
            idx.cancel_pending(pending_id)
        elif case == "row_failed_busy":
            idx.mark_pending_running(pending_id)
            idx._conn.execute("UPDATE pending_yoinks SET status='failed' WHERE pending_id=?", (pending_id,))
            idx._conn.commit()
        status, body = server._suite_capture_job_status(job_id)
        if case == "video_queued":
            assert status == 202 and body["status"] == "queued", body
        elif case == "video_failed":
            assert body["status"] == "saved" and "X refused the video download" in body["message"], body
        elif case == "row_cancelled":
            assert body["status"] == "error" and "cancelled" in body["message"], body
        else:
            assert body["status"] == "error" and "capture_busy" not in body["message"], body
    finally:
        idx.close()


def test_activity_row_shows_the_busy_note_or_the_same_fallback():
    from test_dashboard_launch_capture_status import run_js
    out = run_js("""
        const row = {pending_id: 7, url: 'https://www.youtube.com/watch?v=bbbbbbbbbbb', status: 'pending',
          attempt_count: 0, last_error: null, reason: 'capture_busy',
          busy: 'Another save is still running: https://example.com/v (transcribing, since 2026-12-09 10:00:00).'};
        const later = {...row, busy: undefined};
        [activityRowHtml({key: 'pending:7', row, pending: row}),
         activityRowHtml({key: 'pending:7', row: later, pending: later}),
         libraryCaptureItems.toString().includes('BUSY_ROW_FALLBACK')]""")
    with_note, after_restart, library_shares = out
    assert "Another save is still running: https://example.com/v" in with_note
    assert "Waiting · another save is running" in with_note and "Failed" not in with_note
    assert "Another save was running when this one was saved." in after_restart
    assert library_shares


def test_the_stall_note_uses_the_media_rule_finish_uses(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
    folder = tmp_path / "AI" / "audio-only"
    _unfinished(folder, "audio.m4a")
    error = server._transcription_stalled_error(folder, {"error": "Transcription stopped."})
    assert "video is kept" not in str(error) and "downloads the video again" in str(error)


def test_the_identity_is_released_when_the_early_recheck_raises(slot, monkeypatch):
    """Round-4 review: the recheck that runs right after the identity wait sat
    outside the try, so an exception there kept the link's identity forever."""
    url = "https://www.youtube.com/watch?v=ddddddddddd"

    def boom(self, *args, **kwargs):
        raise RuntimeError("recheck failed")
    monkeypatch.setattr(server._ManualOwnership, "recheck", boom)
    with pytest.raises(RuntimeError):
        with server._manual_extraction_ownership(url):
            pass
    monkeypatch.undo()
    done = threading.Event()

    def again():
        with server._manual_extraction_ownership(url):
            done.set()
    run(again)
    assert done.wait(5), "the identity was never released"
