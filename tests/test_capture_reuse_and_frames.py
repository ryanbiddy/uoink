"""Policy checks at the identity lock, queue and checked FFmpeg launcher."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

import capture_queue
import server
from tests.test_light_and_complete import video_env, video_fixture, _files
from tests.test_light_queue_resume import library, sidecar
from tests.test_transcript_only_capture import URL, _metadata
from tests.test_video_capture_policy import add, post
from uoink_core.capture_options import CaptureOptions, make_sheet


VIDEO = "showep00001"


def test_highlights_override_only_implicit_light(library):
    assert CaptureOptions.from_body({"highlights": True}, agent_light=True).detail == "full"
    with pytest.raises(ValueError):
        CaptureOptions.from_body({"detail": "light", "highlights": True}, agent_light=True)


def test_highlights_queue_default_and_active_join(library):
    item = add(None, highlights=True)
    assert item["status"] == "queued" and item["detail"] == "full"
    pid = item["pending_id"]
    assert library.idx.get_pending(pid)["long_video_mode"] == "save_full_highlights"
    assert add("full", highlights=True)["pending_id"] == pid
    assert add("full")["code"] == "capture_policy_conflict"
    assert add("full", highlights=True, original_language=True)["code"] == "capture_policy_conflict"


@pytest.mark.parametrize("bundled", [False, True])
def test_original_video_only_honors_mac_codec_policy(library, monkeypatch, bundled):
    platform = server._platform
    monkeypatch.setattr(platform, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(platform, "mac_bundle_contents", lambda: library.root if bundled else None)
    monkeypatch.setattr(platform, "media_binary", lambda name: name)
    info = _metadata(formats=[dict(language="en", format_note="English original")],
                     subtitles={"en": [{}]})
    result = server._run_extraction(URL, 30, server.DESKTOP_ROOT / "episode", metadata=info,
                                    detail="full", original_language=True)
    assert result["ok"] and result["caption_language"] == "en"
    selector, = [cmd[cmd.index("-f") + 1] for cmd in library.calls if "-f" in cmd]
    guard = '[vcodec~="^(avc1|h264|vp0?8|vp0?9)"]' if bundled else ""
    assert selector == f"worstvideo{guard}[height>=360]/worstvideo{guard}"


def waited(monkeypatch):
    # Only the pre-lock read misses. The next read sees the completed capture.
    read = server._ManualOwnership.corpus_row
    calls = []

    def observed(video_id):
        calls.append(video_id)
        return read(video_id) if len(calls) > 1 else None

    monkeypatch.setattr(server._ManualOwnership, "corpus_row", staticmethod(observed))
    evidence = SimpleNamespace(complete=True, conflict=False)
    monkeypatch.setattr(server, "_source_service", lambda: SimpleNamespace(
        publication_evidence_for_reuse=lambda _: evidence))


@pytest.mark.parametrize("mode", ["full", "agent_light"])
@pytest.mark.parametrize("wait", [True, False])
def test_strict_can_use_saved_caption_words_offline(library, monkeypatch, mode, wait):
    before = library.save_video(mode)
    library.calls.clear()
    if wait:
        waited(monkeypatch)
    monkeypatch.setattr(server._platform, "media_capability", lambda: pytest.fail("media probe"))
    status, result = post(detail="captions", shelf="Waves")
    assert status == 200 and result["ok"] and result["already_saved"] and result["reused"], result
    assert not library.calls
    assert result["requested_long_video_mode"] == "save_captions"
    assert result["saved_detail"] == ("light" if mode == "agent_light" else "full")
    assert result["long_video_mode"] == mode and result["transcript_source"] == "captions"
    assert "welcome back to the show" in result["yoink_md"]
    after = sidecar(library)
    assert "Waves" in after["shelves"]
    assert before["screenshots"] == after["screenshots"]
    assert before["transcript"] == after["transcript"]


def test_queue_recognizes_richer_captions_even_after_enqueue(library):
    pid = add("captions")["pending_id"]
    library.save_video("full")
    library.calls.clear()
    assert capture_queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert row["status"] == "succeeded" and json.loads(row["result_json"])["already_saved"]
    assert not library.calls
    assert add("captions")["status"] == "already_saved"


@pytest.mark.parametrize("bad", [
    {"transcript_source": "asr"}, {"transcript": [{"text": " "}]},
    {"pending_transcript_review": True}, {"held_transcript_lines": [{"text": "Held"}]},
    {"caption_kind": "translated"}, {"is_dubbed": True}, {"translated": True},
    {"video_id": "other000001"},
])
def test_no_strict_reuse_of_uncertain_words(library, bad):
    saved = library.save_video("full")
    row = library.idx.get_yoink(VIDEO)
    path = Path(row["sidecar_path"])
    path.write_text(json.dumps(dict(saved, **bad)), encoding="utf-8")
    before = _files(path.parent)
    library.calls.clear()
    assert not capture_queue._matches_options(server, row, CaptureOptions("captions"))
    _, result = post(detail="captions")
    assert not result["ok"] and not library.calls
    assert _files(path.parent) == before


def test_original_reuse_needs_evidence_and_gives_a_recovery_route(library, monkeypatch):
    library.save_video("full")
    library.calls.clear()
    waited(monkeypatch)
    _, result = post(detail="captions", original_language=True)
    assert not result["ok"] and "full" in result["error"].lower()
    assert "original" in result["error"].lower() and not library.calls


def test_verified_original_captions_satisfy_a_narrower_request(library):
    info = _metadata(formats=[dict(language="en", format_note="English original")],
                     subtitles={"en": [{}]})
    server._run_extraction(URL, 30, server.DESKTOP_ROOT / "episode", metadata=info,
                           detail="full", original_language=True)
    library.calls.clear()
    assert add("captions", original_language=True)["status"] == "already_saved"
    _, reply = post(detail="captions", original_language=True)
    assert reply["already_saved"] and reply["caption_language"] == "en"
    assert reply["original_language"] is True and not library.calls


def render_seeks(monkeypatch, failures):
    run = server._run_subprocess

    def fixture(cmd, **kwargs):
        if "-ss" not in cmd:
            return run(cmd, **kwargs)
        seconds = int(cmd[cmd.index("-ss") + 1])
        path = Path(cmd[-1])
        if failures.get(seconds) == "bad":
            path.write_bytes(b"truncated")
        elif failures.get(seconds) == "exit":
            raise subprocess.CalledProcessError(1, cmd)
        elif failures.get(seconds) == "timeout":
            raise subprocess.TimeoutExpired(cmd, 20)
        elif seconds not in failures:
            Image.new("RGB", (320, 180), "blue").save(path)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(server, "_run_subprocess", fixture)


@pytest.mark.parametrize("failure", ["bad", "missing", "exit", "timeout"])
def test_sheet_reports_only_readable_tiles(library, monkeypatch, failure):
    render_seeks(monkeypatch, {4: failure})
    info = _metadata(subtitles={"en": [{}]}, chapters=[{"start_time": t} for t in (4, 9)])
    reply = server._run_extraction(URL, 30, server.DESKTOP_ROOT / "episode", metadata=info,
                                   highlights=True)
    assert reply["highlight_frames"] == sidecar(library)["highlight_frames"] == [
        {"seconds": 0, "reason": "opening"}, {"seconds": 9, "reason": "chapter"}]
    with Image.open(Path(reply["folder"]) / reply["contact_sheet"]) as img:
        assert img.size == (640, 204)


def test_checked_launcher_accepts_seek_arguments(tmp_path, monkeypatch):
    def launch(*cmd, **kwargs):
        Image.new("RGB", (320, 180), "red").save(cmd[-1])

    monkeypatch.setattr(server, "_run_child", launch)
    make_sheet(tmp_path / "video.mp4", [{"seconds": 0, "reason": "opening"}],
               run=server._run_subprocess, ffmpeg="ffmpeg", cancel_event=None,
               check_cancel=server._raise_if_cancelled)
    assert (tmp_path / "highlights.jpg").is_file()


def test_empty_sheet_fails_and_keeps_previous_save(library, monkeypatch):
    library.save_video("full")
    folder = Path(library.idx.get_yoink(VIDEO)["corpus_path"]).parent
    before = _files(folder)
    render_seeks(monkeypatch, {0: "missing"})
    _, result = post(highlights=True)
    assert not result["ok"] and result["failure_phase"] == "screenshots"
    assert _files(folder) == before


@pytest.mark.parametrize("queued", [False, True])
def test_waiting_highlights_upgrade_owns_slot_then_reuses_sheet(library, monkeypatch, queued):
    if queued:
        pid = add("full", highlights=True)["pending_id"]
    before = library.save_video("full")
    if queued:
        # A concurrent publisher wins the gap between settle's lookup and identity acquisition.
        monkeypatch.setattr(capture_queue, "saved_match", lambda *a, **kw: None)
    else:
        waited(monkeypatch)
    render_seeks(monkeypatch, {})
    fetch = server._fetch_metadata

    def in_slot(*args, **kwargs):
        assert server._ManualOwnership.holder()[0].process_lock_held
        return fetch(*args, **kwargs)

    monkeypatch.setattr(server, "_fetch_metadata", in_slot)
    if queued:
        assert capture_queue.worker_pass(server)
        row = library.idx.get_pending(pid)
        assert row["status"] == "succeeded", row
        result = json.loads(row["result_json"])
    else:
        status, result = post(highlights=True)
        assert status == 200 and result["ok"], result
    assert result["contact_sheet"] == "highlights.jpg"
    assert sidecar(library)["transcript"] == before["transcript"]
    assert sidecar(library)["highlight_frames"] == result["highlight_frames"]
    assert server._ManualOwnership.holder() is None
    library.calls.clear()
    waited(monkeypatch)
    status, saved = post(highlights=True)
    assert status == 200 and saved["already_saved"] and saved["highlight_frames"]
    assert not library.calls


def test_direct_strict_reuse_precedes_metadata_and_dns(library, monkeypatch):
    library.save_video("full")
    library.calls.clear()
    monkeypatch.setattr(server.socket, "getaddrinfo", lambda *a: pytest.fail("DNS during local reuse"))
    result = server._run_extraction(URL, 30, server.DESKTOP_ROOT / "unused", detail="captions")
    assert result["already_saved"] and result["long_video_mode"] == "full"
    assert not library.calls


def test_light_original_reuses_verified_full_capture(library):
    info = _metadata(formats=[dict(language="en", format_note="English original")],
                     subtitles={"en": [{}]})
    server._run_extraction(URL, 30, server.DESKTOP_ROOT / "episode", metadata=info,
                           detail="full", original_language=True)
    library.calls.clear()
    assert add("light", original_language=True)["status"] == "already_saved"
    _, result = post(detail="light", original_language=True)
    assert result["already_saved"] and result["long_video_mode"] == "full"
    assert not library.calls


def test_waiting_highlights_cannot_erase_words_when_captions_disappear(library, monkeypatch):
    before = library.save_video("full")
    waited(monkeypatch)
    library.behaviour["subs"] = "none"
    render_seeks(monkeypatch, {})
    _, result = post(highlights=True)
    assert sidecar(library)["transcript"] == before["transcript"]
    assert result["ok"] and sidecar(library)["highlight_frames"]


def test_cancel_after_a_missed_seek_still_stops_the_save(tmp_path):
    def cancel_after_seek(cmd, **kwargs):
        if cmd[cmd.index("-ss") + 1] == "0":
            return subprocess.CompletedProcess(cmd, 0)  # No JPEG.
        raise server.PlaylistJobCancelled("stop")

    frames = [{"seconds": 0, "reason": "opening"}, {"seconds": 5, "reason": "chapter"}]
    with pytest.raises(server.PlaylistJobCancelled):
        make_sheet(tmp_path / "video.mp4", frames,
                   run=cancel_after_seek, ffmpeg="ffmpeg", cancel_event=None,
                   check_cancel=server._raise_if_cancelled)
    assert not (tmp_path / "highlights.jpg").exists()


@pytest.mark.parametrize("language", ["en-dubbed", "translated", True])
def test_bad_original_language_marker_is_not_evidence(library, language):
    info = _metadata(formats=[dict(language="en", format_note="English original")],
                     subtitles={"en": [{}]})
    server._run_extraction(URL, 30, server.DESKTOP_ROOT / "episode", metadata=info,
                           detail="full", original_language=True)
    row = library.idx.get_yoink(VIDEO)
    Path(row["sidecar_path"]).write_text(json.dumps(dict(sidecar(library), caption_language=language)),
                                         encoding="utf-8")
    library.calls.clear()
    _, reply = post(detail="captions", original_language=True)
    assert not reply["ok"] and "full" in reply["error"].lower() and not library.calls
