"""3.19.1: one long or stalled capture never leaves later saves hanging.

Found 2026-12-08: an X video capture stalled in transcription and every later
/extract and /extract/any waited on the process-wide capture slot until the
client gave up (about 8 minutes). Now:

- a save that cannot get the slot within a few seconds goes into the retry
  queue (`uoink queue`) and answers right away with its pending id, naming
  what is running and since when; the generic /extract/any path, which the
  retry queue cannot replay, answers "busy" instead of waiting;
- a transcription that stops making progress raises TranscriptionStalled,
  and the capture stops as an unfinished save: the downloaded video stays,
  capture-not-finished.txt says what happened, and Finish can reuse it.

The slow worker is a fake. No model, network or subprocess runs.
"""
from __future__ import annotations

import queue
import subprocess
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import asr_worker  # noqa: E402
import index as index_mod  # noqa: E402
import server  # noqa: E402
import uoink_reliability as reliability  # noqa: E402

FIRST = "https://www.youtube.com/watch?v=aaaaaaaaaaa"
SECOND = "https://www.youtube.com/watch?v=bbbbbbbbbbb"


class Probe(server.Handler):
    def __init__(self):
        self.sent = []

    def _send_json(self, status, payload):
        self.sent.append((status, payload))
        return payload


@pytest.fixture
def slot(monkeypatch, tmp_path):
    idx = index_mod.Index.open(tmp_path / "index.db")
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path / "out")
    monkeypatch.setattr(server, "_extract_lock", threading.Lock())
    monkeypatch.setattr(server._ManualOwnership, "_pacing", threading.local())
    # raising=False: before 3.19.1 the setting did not exist and the save hung.
    monkeypatch.setattr(server, "_EXTRACT_SLOT_WAIT_SEC", 0.3, raising=False)
    monkeypatch.setattr(server, "_route_topic", lambda *_a, **_k: "AI")
    monkeypatch.setattr(server, "_fetch_metadata",
                        lambda url, **_k: {"id": url[-11:], "title": "Clip " + url[-1],
                                           "duration": 129, "uploader": "Example"})
    monkeypatch.setattr(server, "_record_single_extract_job", lambda *_a, **_k: None)
    monkeypatch.setattr(server._platform, "capability_refusal", lambda *_a: None)
    stuck, release = threading.Event(), threading.Event()

    def stalled_transcription(url, interval, folder, *, phase_callback=None, **_kw):
        # The fake slow worker: the first save sits in its transcript phase.
        phase_callback("transcript")
        stuck.set()
        release.wait(30)
        return {"ok": True, "folder": str(folder), "screenshot_count": 0,
                "video_slug": folder.name, "title": "Clip a"}
    monkeypatch.setattr(server, "_run_extraction", stalled_transcription)
    yield SimpleNamespace(idx=idx, stuck=stuck, release=release)
    release.set()
    # Let every request finish while the fakes are still in place, so a
    # request that hung (the bug) never reaches a real download.
    for thread in _threads:
        thread.join(10)
    _threads.clear()
    idx.close()


_threads = []


def run(target, *args):
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault("value", target(*args)), daemon=True)
    _threads.append(thread)
    thread.start()
    return thread, box


def test_a_save_behind_a_stalled_capture_is_queued_right_away(slot):
    first = Probe()
    holder, _ = run(server.Handler._handle_extract, first, {"url": FIRST, "interval": 30})
    assert slot.stuck.wait(5), "the first capture never started"

    second = Probe()
    waiter, _ = run(server.Handler._handle_extract, second, {"url": SECOND, "interval": 30})
    waiter.join(5)
    assert not waiter.is_alive(), "the second save hung behind the stalled capture"
    status, reply = second.sent[-1]
    assert status == 200 and reply["ok"] is True and reply["queued"] is True
    assert reply["reason"] == "capture_busy"
    assert FIRST in reply["busy"] and "transcrib" in reply["busy"] and "since" in reply["busy"]
    rows = slot.idx.list_pending(limit=10)
    assert [(r["pending_id"], r["url"], r["status"]) for r in rows] == \
        [(reply["pending_id"], SECOND, "pending")]
    # Round 3: the row carries a code the UI reads; the note is what it shows.
    assert rows[0]["last_error"] == server.PENDING_CAPTURE_BUSY
    assert FIRST in server._pending_with_long_video_mode(rows[0])["busy"]

    # Saving the same link again reuses its queue row.
    third = Probe()
    server.Handler._handle_extract(third, {"url": SECOND, "interval": 30})
    assert third.sent[-1][1]["already_queued"] is True
    assert third.sent[-1][1]["pending_id"] == reply["pending_id"]

    slot.release.set()
    holder.join(5)
    assert first.sent[-1][1]["ok"] is True
    assert not server._extract_lock.locked()


def test_the_retry_queue_still_waits_its_turn(slot):
    """Only request threads give up on the slot; the queue worker waits."""
    owner = server._ManualOwnership()
    server._extract_lock.acquire()
    entered = threading.Event()

    def worker():
        with owner.process_slot():
            entered.set()
    thread, _ = run(worker)
    assert not entered.wait(0.6)
    server._extract_lock.release()
    assert entered.wait(5)
    thread.join(5)
    assert owner.busy is None


def test_generic_extract_any_answers_busy_instead_of_waiting(slot):
    server.page_extractor.add_allowed(server._get_index(), "media.example.com")
    server._extract_lock.acquire()
    try:
        probe = Probe()
        thread, _ = run(server.Handler._handle_extract_any, probe,
                        {"url": "https://media.example.com/clip/1"})
        thread.join(5)
        assert not thread.is_alive(), "/extract/any waited on the busy slot"
        status, reply = probe.sent[-1]
        assert status == 503 and reply["ok"] is False and reply["retryable"] is True
        assert "Another save is still running" in reply["error"]
    finally:
        server._extract_lock.release()


def test_a_silent_transcription_child_raises_stalled(monkeypatch):
    monkeypatch.setattr(asr_worker, "_config", {"closing": False})
    monkeypatch.setattr(asr_worker, "_inactivity_seconds", lambda *_: 0.2)
    child = SimpleNamespace(messages=queue.Queue())
    with pytest.raises(asr_worker.TranscriptionStalled, match="no progress") as caught:
        asr_worker._await(child, "job", 129, None, None, None)
    assert isinstance(caught.value, asr_worker.WorkerCrashed)
    assert caught.value.phase == "startup" and caught.value.seconds == 0.2


def _no_caption_subprocess(cmd, **_kwargs):
    """yt-dlp + ffmpeg fakes: media and one screenshot, never a caption."""
    parts = [str(part) for part in cmd]
    if Path(parts[0]).stem == "ffprobe":
        return subprocess.CompletedProcess(cmd, 0, b'{"streams": [{"index": 1}]}', b"")
    out = parts[parts.index("-o") + 1] if "-o" in parts else (parts[-1] if parts[0].endswith("ffmpeg") else None)
    if parts[0].endswith("ffmpeg") and out:
        shot = Path(out.replace("%04d", "0001"))
        shot.parent.mkdir(parents=True, exist_ok=True)
        shot.write_bytes(b"\xff\xd8\xff\xe0jpg")
    elif out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        (Path(out).parent / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp4")
    return types.SimpleNamespace(returncode=0, stdout="", stderr=b"")


def test_a_stalled_transcription_leaves_an_unfinished_save_with_its_video(
        monkeypatch, tmp_path, public_dns):
    unexpected_io = Mock(side_effect=AssertionError("unmocked external I/O"))
    monkeypatch.setattr(server.subprocess, "run", unexpected_io)
    monkeypatch.setattr(server.subprocess, "Popen", unexpected_io)
    monkeypatch.setattr(server.urllib.request, "urlopen", unexpected_io)
    monkeypatch.setattr(server, "_get_saved_anthropic_key", lambda: None)
    monkeypatch.setattr(server, "_anthropic_key_for_feature", lambda *_args: None)
    root = tmp_path / "corpus"
    root.mkdir()
    idx = index_mod.Index.open(tmp_path / "index.db")
    try:
        monkeypatch.setattr(server, "DESKTOP_ROOT", root)
        monkeypatch.setattr(server, "_get_index", lambda: idx)
        monkeypatch.setattr(server, "_run_subprocess", _no_caption_subprocess)
        for name in ("_download_thumbnail", "_start_comments_thread",
                     "_start_entity_extraction_thread"):
            monkeypatch.setattr(server, name, lambda *_a, **_k: None)
        monkeypatch.setattr(server, "_fetch_channel_context", lambda *_a, **_k: {})
        monkeypatch.setattr(server, "_read_settings", lambda: {
            "asr_fallback_enabled": True, "whisper_model": "tiny",
            "transcript_reliability_auto_check": False})
        monkeypatch.setattr(server, "_reliability_model_status",
                            lambda _model=None: {"model": "tiny", "cached": True})

        def stalled(_media, **_kwargs):
            raise asr_worker.TranscriptionStalled("decode", 1800)
        monkeypatch.setattr(reliability, "transcribe_media", stalled)

        url = "https://x.com/example/status/1812345678901234567"
        metadata = {"id": "1812345678901234567", "title": "Captionless clip",
                    "uploader": "Example", "duration": 129, "thumbnails": [],
                    "webpage_url": url}
        folder = root / "AI" / "captionless-clip"
        with pytest.raises(server.ExtractionPhaseError) as caught:
            server._run_extraction(url, 30, folder, notify=False, metadata=metadata,
                                   generate_paste=False)
        assert caught.value.phase == "transcript"
        assert "30 minutes" in str(caught.value) and "Finish" in str(caught.value)
        assert (folder / "video.mp4").is_file(), "Finish needs the downloaded video"
        note = (folder / server.CAPTURE_INCOMPLETE_NAME).read_text(encoding="utf-8")
        assert "after 30 minutes with no progress" in note and "url: " + url in note
        assert server._capture_incomplete_record(folder)["url"] == url
        assert not list(folder.glob("*.md")), "a stalled save is not published as finished"
    finally:
        idx.close()
