"""Video policies at the handler, queue and subprocess boundaries. No external I/O."""
import json
from pathlib import Path
import subprocess

import pytest

import capture_queue
import server
import yt_extract
from tests.test_light_and_complete import video_env, video_fixture
from tests.test_light_queue_resume import library, sidecar
from tests.test_transcript_only_capture import URL, SRT, _metadata


def post(url=URL, **options):
    handler = object.__new__(server.Handler)
    return server._handler_reply(handler, handler._handle_extract_any, dict(url=url, **options))


def add(detail, url=URL, **options):
    return capture_queue.add(server, [url], None, detail, "normal", **options)["results"][0]


@pytest.fixture
def strict(library, monkeypatch):
    def forbidden(*a, **kw):
        pytest.fail("captions-only touched media or ASR")
    for name in ("_download_thumbnail", "_resolve_video_transcript", "_download_reliability_audio",
                 "_light_transcript", "_light_comments", "_compute_transcript_reliability",
                 "_start_comments_thread", "_start_entity_extraction_thread", "_reliability_model_status"):
        monkeypatch.setattr(server, name, forbidden)
    run = server._run_subprocess

    def guarded(cmd, **kwargs):
        assert "--no-download" in cmd or "--skip-download" in cmd
        assert "--no-check-formats" in cmd and "--no-write-thumbnail" in cmd
        assert "-f" not in cmd
        return run(cmd, **kwargs)

    monkeypatch.setattr(server, "_run_subprocess", guarded)
    return library


def test_strict_handler_and_repeat(strict):
    for attempt in range(2):
        status, result = post(detail="captions")
        assert status == 200 and result["ok"], result
        assert result["detail"] == "captions" and result["transcript_source"] == "captions"
        assert result["screenshot_count"] == 0
    side = sidecar(strict)
    assert side["comments_status"] == "skipped" and side["caption_language"] == "en"
    assert side["detail"] == "captions" and side["asr_fallback"]["status"] == "not_needed"
    assert side["processed_media_seconds"] == 0


def test_missing_captions_no_fallback(strict):
    strict.behaviour["subs"] = "none"
    _, result = post(detail="captions")
    assert not result["ok"] and "caption" in result["error"].lower()
    assert not strict.idx.get_yoink("showep00001")


@pytest.mark.parametrize("options", [
    {"detail": "unknown"}, {"detail": "captions", "highlights": True},
    {"detail": "light", "highlights": True}, {"detail": "captions", "long_video_mode": "chunked"},
    {"original_language": "false"}, {"highlights": 1}, {"highlights": True, "long_video_mode": "lite"},
])
def test_reject_before_fetch(library, options):
    status, result = post(**options)
    assert status == 400 and result["code"] == "invalid_capture_options"
    assert not library.calls


def test_non_youtube(strict):
    url = "https://example.test/post"
    assert post(url, detail="captions")[1]["code"] == "invalid_capture_options"
    assert add("captions", url)["status"] == "rejected"


def test_live_does_not_handoff(strict, monkeypatch):
    monkeypatch.setattr(server, "_detect_live_state", lambda _: server.LIVE_STATE_LIVE)
    monkeypatch.setattr(server.Handler, "_handle_live_extract_dispatch", lambda *a, **kw: pytest.fail("live"))
    assert not post(detail="captions")[1]["ok"]


def test_queue_conflict_both_directions(strict):
    pid = add("captions")["pending_id"]
    assert add("captions")["pending_id"] == pid
    for detail in ("light", "full"):
        assert add(detail)["code"] == "capture_policy_conflict"
    with pytest.raises(ValueError, match="different"):
        strict.idx.enqueue_pending_once(URL, 30, "2000", "lite", require_transcript=True)
    assert strict.idx.get_pending(pid)["detail"] == "captions"
    assert strict.idx.cancel_pending(pid)
    pid = add("full")["pending_id"]
    assert add("captions")["code"] == "capture_policy_conflict"
    assert strict.idx.get_pending(pid)["detail"] == "full"


@pytest.mark.parametrize("direct", [True, False])
def test_retry_and_worker_keep_captions(strict, direct):
    strict.behaviour["subs"] = "429"
    if direct:
        result = post(detail="captions")[1]
        assert result.get("queued"), result
        pid = result["pending_id"]
    else:
        pid = add("captions")["pending_id"]
        assert capture_queue.worker_pass(server)
    row = strict.idx.get_pending(pid)
    assert row["status"] == "pending" and row["detail"] == "captions"
    strict.behaviour["subs"] = "write"
    server._pending_long_video_mode(pid, remove=True)
    assert strict.idx.retry_pending_now(pid)
    assert capture_queue.worker_pass(server)
    row = strict.idx.get_pending(pid)
    assert row["status"] == "succeeded", row
    assert json.loads(row["result_json"])["detail"] == "captions"
    assert sidecar(strict)["transcript_source"] == "captions"


def test_original_tracks():
    info = dict(language="en", subtitles={"en": [{"name": "English"}]},
                automatic_captions={"fr-orig": [{"url": "https://example.test/?lang=fr"}],
                                    "en": [{"url": "https://example.test/?lang=fr&tlang=en"}]})
    assert yt_extract.original_caption_tracks(info) == [{"kind": "auto_captions", "key": "fr-orig"}]
    info["subtitles"]["fr"] = [{"name": "French"}]
    assert yt_extract.original_caption_tracks(info)[0] == {"kind": "captions", "key": "fr"}
    info["automatic_captions"]["es-orig"] = [{"name": "Spanish"}]
    assert not yt_extract.original_caption_tracks(info)


@pytest.mark.parametrize("bad", [
    {"url": "https://example.test/?lang=es&tlang=fr"}, {"name": "French (dubbed)"},
    {"name": "French translated"}, {"url": "https://example.test/?lang=en"},
])
def test_original_rejects_false_matches(bad):
    info = {"automatic_captions": {"fr-orig": [bad]}, "language": "fr"}
    assert not yt_extract.original_caption_tracks(info)
    assert not yt_extract.original_caption_tracks({"language": "en", "subtitles": {"en": [{}]}})


def test_original_queue_worker(strict, monkeypatch):
    def fake(cmd, **kw):
        strict.calls.append(cmd)
        if "--dump-single-json" in cmd:
            info = _metadata(language="en", subtitles={"en": [{}]}, automatic_captions={"de-orig": [{}]})
            return subprocess.CompletedProcess(cmd, 0, json.dumps(info), "")
        assert "--skip-download" in cmd and cmd[cmd.index("--sub-lang") + 1] == "de-orig"
        Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "de-orig.srt")).write_text(SRT)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(server, "_run_subprocess", fake)
    pid = add("captions", original_language=True)["pending_id"]
    assert add("captions")["code"] == "capture_policy_conflict"
    assert capture_queue.worker_pass(server)
    row = strict.idx.get_pending(pid)
    assert row["status"] == "succeeded", row
    assert sidecar(strict)["caption_language"] == "de"
    assert sidecar(strict)["original_language"] is True


def test_highlights_saved_from_one_video(library, monkeypatch):
    from PIL import Image
    run = server._run_subprocess
    seeks = []

    def fake(cmd, **kw):
        if "-ss" in cmd:
            assert Path(cmd[cmd.index("-i") + 1]).read_bytes() == b"media"
            seconds = float(cmd[cmd.index("-ss") + 1])
            seeks.append(seconds)
            Image.new("RGB", (120, 90), (int(seconds) % 255, 0, 0)).save(cmd[-1])
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        result = run(cmd, **kw)
        if "--dump-single-json" in cmd:
            info = json.loads(result.stdout)
            info.update(duration=43200, chapters=[dict(start_time=x) for x in (0, 10, 600, 43199, 43201)],
                        heatmap=[dict(start_time=x, end_time=x + 2, value=1.0 if i % 2 else 0.2)
                                 for i, x in enumerate(range(0, 240, 10))])
            result.stdout = json.dumps(info)
        return result

    monkeypatch.setattr(server, "_run_subprocess", fake)
    pid = add("full", highlights=True)["pending_id"]
    assert capture_queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert row["status"] == "succeeded", row
    side = sidecar(library)
    assert side["contact_sheet"] == "highlights.jpg"
    folder = Path(library.idx.get_yoink("showep00001")["corpus_path"]).parent
    with Image.open(folder / "highlights.jpg") as sheet:
        assert sheet.width <= 1200 and sheet.height <= 1200
        sheet.verify()
    assert seeks == [f["seconds"] for f in side["highlight_frames"]]
    assert seeks[0] == 0 and 600 in seeks and 43199 in seeks and max(seeks) < 43200
    assert 3 <= sum(f["reason"] == "replay" for f in side["highlight_frames"]) <= 5
    assert len(seeks) <= 12 and all(b - a >= 2 for a, b in zip(seeks, seeks[1:]))
    assert len([c for c in library.calls if "-f" in c]) == 1
    assert not list(folder.glob("video.mp4"))
    assert "highlights.jpg" in (folder / (folder.name + ".md")).read_text(encoding="utf-8")


def test_bad_original_markers_cannot_validate_other_tracks():
    for row in ({"name": "French (dubbed)"}, {"url": "https://example.test/?lang=es&tlang=fr"},
                {"is_dubbed": True}, {"translated": True}, {"url": "https://example.test/?lang=es"}):
        info = {"automatic_captions": {"fr-orig": [row]}, "subtitles": {"fr": [{"name": "French"}]}}
        assert not yt_extract.original_caption_tracks(info), row


def test_explicit_original_metadata_and_dub():
    formats = [dict(language="en", format_note="English (dubbed)"),
               dict(language="ja", format_note="Japanese original")]
    info = {"language": "en", "formats": formats, "subtitles": {"ja": [{}], "en": [{}]}}
    assert yt_extract.original_caption_tracks(info) == [{"kind": "captions", "key": "ja"}]
    info["formats"] = [formats[0]]
    assert not yt_extract.original_caption_tracks(info)


def test_original_unavailable_stops_before_media(strict):
    _, result = post(detail="full", original_language=True)
    assert not result["ok"] and "original language" in result["error"]
    assert not strict.idx.get_yoink("showep00001")


def test_restart_from_active_busy_row(strict):
    from types import SimpleNamespace
    _, reply = server._queue_busy_capture(URL, 30, "save_captions", "Busy")
    pid = reply["pending_id"]
    assert reply["detail"] == "captions"
    server._pending_long_video_mode(pid, remove=True)
    row = strict.idx.get_pending(pid)
    owner = SimpleNamespace(same_link=row, busy="Busy")
    assert server._busy_reply(URL, 30, "full", owner)[1]["code"] == "capture_policy_conflict"
    assert server._busy_reply(URL, 30, "save_captions", owner)[1]["pending_id"] == pid
    assert capture_queue.worker_pass(server)
    assert strict.idx.get_pending(pid)["status"] == "succeeded"


def test_retry_marker_cannot_be_overridden(strict):
    status, reply = post(long_video_mode="save_captions", detail="full")
    assert status == 400 and not strict.calls
    status, reply = post(long_video_mode="save_captions")
    assert status == 200 and reply["detail"] == "captions"
    assert "Skipped for a transcript-only save" in reply["yoink_md"]


def test_persisted_detail_and_join_around_stored_capture(strict):
    assert post(detail="captions")[1]["ok"]
    indexed = json.loads(strict.idx.get_yoink("showep00001")["metadata_json"])
    assert indexed["detail"] == "captions"
    assert indexed["transcript_source"] == "captions"
    assert add("captions")["status"] == "already_saved"
    assert add("full")["status"] == "queued"


def test_strict_refuses_existing_asr_without_modifying_files(library, monkeypatch):
    library.save_video("full")
    row = library.idx.get_yoink("showep00001")
    path = Path(row["sidecar_path"])
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["transcript_source"] = "asr"
    path.write_text(json.dumps(saved), encoding="utf-8")
    before = {p: p.read_bytes() for p in path.parent.rglob("*") if p.is_file()}
    library.calls.clear()
    result = post(detail="captions", shelf="Waves")[1]
    assert not result["ok"]
    assert not [c for c in library.calls if "--no-download" not in c]
    assert {p: p.read_bytes() for p in path.parent.rglob("*") if p.is_file()} == before


def test_sheet_plan_bounded_and_safe():
    from uoink_core.capture_options import highlight_frames
    info = {"chapters": [{"start_time": t} for t in
                         [True, None, float("nan"), float("inf"), -1, 1, 2, 3, 1e12, *range(5, 5000, 5)]]}
    rows = highlight_frames(info, 5000)
    assert len(rows) == 12 and rows[0]["seconds"] == 0 and rows[-1]["seconds"] == 4995
    assert highlight_frames(info, 0) == [{"seconds": 0, "reason": "opening"}]


def test_original_audio_fallback_light(library, monkeypatch):
    run = server._run_subprocess
    def fake(cmd, **kwargs):
        if "-f" in cmd:
            selector = cmd[cmd.index("-f") + 1]
            assert "language=ja" in selector and "original" in selector and "/" not in selector
            library.calls.append(cmd)
            Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "m4a")).write_bytes(b"audio")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        return run(cmd, **kwargs)
    monkeypatch.setattr(server, "_run_subprocess", fake)
    monkeypatch.setattr(server, "_read_settings", lambda: {"asr_fallback_enabled": True})
    monkeypatch.setattr(server, "_reliability_model_status", lambda *a: {"cached": True})
    monkeypatch.setattr(server, "_media_has_audio", lambda *a: True)
    monkeypatch.setattr(server.uoink_reliability, "transcribe_media", lambda *a, **kw: [(1, 2, "Words")])
    info = _metadata(formats=[dict(language="ja", format_note="Japanese original"),
                              dict(language="en", format_note="English dubbed")], subtitles={"en": [{}]})
    reply = server._run_extraction(URL, 30, library.root / "lib" / "episode", metadata=info,
                                   detail="light", original_language=True)
    assert reply["transcript_source"] == "asr" and reply["original_language"] is True
    assert len([c for c in library.calls if "-f" in c]) == 1


def test_finish_after_interrupted_caption_request_keeps_policy(strict, monkeypatch):
    folder = server.DESKTOP_ROOT / "Shows" / "episode"
    def interrupt(*args, **kw):
        raise server.PlaylistJobCancelled("stop before captions")
    with monkeypatch.context() as patch:
        patch.setattr(server, "_capture_caption_entries", interrupt)
        with pytest.raises(server.PlaylistJobCancelled):
            server._run_extraction(URL, 30, folder, detail="captions", topic="Shows")
    result = server._transcript_backfill_finish({"folder": str(folder), "url": URL},
                                               lambda *a: None, None, lambda host: True)
    assert result["outcome"] == "transcribed", result
    assert sidecar(strict)["detail"] == "captions"


def test_worker_after_reopening_database(strict, monkeypatch):
    import index
    pid = add("captions")["pending_id"]
    path = strict.idx._path
    strict.idx.close()
    with index.Index.open(path) as reopened:
        reopened.corpus_root = server.DESKTOP_ROOT
        monkeypatch.setattr(server, "_get_index", lambda: reopened)
        assert capture_queue.worker_pass(server)
        assert reopened.get_pending(pid)["status"] == "succeeded"
        assert reopened.get_yoink("showep00001")


def test_legacy_worker_respects_explicit_captions_detail(strict):
    pid = strict.idx.enqueue_pending(URL, 30, "2000")
    with strict.idx.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET detail='captions' WHERE pending_id=?", (pid,))
    assert capture_queue.worker_pass(server)
    assert strict.idx.get_pending(pid)["status"] == "succeeded"
    assert sidecar(strict)["detail"] == "captions"


def test_original_language_does_not_inherit_unverified_light_words(library, monkeypatch):
    library.save_video("agent_light")
    run = server._run_subprocess
    def choose(cmd, **kw):
        if "--skip-download" in cmd and "--write-auto-subs" in cmd:
            library.calls.append(cmd)
            assert cmd[cmd.index("--sub-lang") + 1] == "fr-orig"
            Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "fr-orig.srt")).write_text(
                SRT.replace("welcome back to the show", "bonjour ici"), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        return run(cmd, **kw)
    monkeypatch.setattr(server, "_run_subprocess", choose)
    info = _metadata(subtitles={"en": [{}]}, automatic_captions={"fr-orig": [{}]})
    reply = server._run_extraction(URL, 30, server.DESKTOP_ROOT / "episode", metadata=info,
                                   detail="full", original_language=True)
    assert "bonjour ici" in reply["yoink_md"] and reply["caption_language"] == "fr"
    assert "welcome back to the show" not in reply["yoink_md"]
    assert sidecar(library)["transcript"][0]["text"] == "bonjour ici"


def test_timestamp_cannot_join_incompatible_pending_save(strict):
    pid = add("captions")["pending_id"]
    handler = object.__new__(server.Handler)
    status, result = server._handler_reply(handler, handler._handle_extract, {"url": URL + "&t=5"})
    assert status == 409 and result["code"] == "capture_policy_conflict"
    assert strict.idx.get_pending(pid)["detail"] == "captions"
    assert strict.idx.get_pins("showep00001") == []


def test_pending_policy_only_survives_missing_detail(strict):
    pid = add("captions")["pending_id"]
    with strict.idx.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET detail=NULL WHERE pending_id=?", (pid,))
    assert capture_queue.worker_pass(server)
    assert strict.idx.get_pending(pid)["status"] == "succeeded"
    assert sidecar(strict)["detail"] == "captions"


def test_sheet_does_not_replace_unrelated_file(library):
    library.save_video("full")
    path = Path(library.idx.get_yoink("showep00001")["corpus_path"]).parent / "highlights.jpg"
    path.write_bytes(b"kept")
    _, result = post(highlights=True)
    assert not result["ok"] and "highlights.jpg" in result["error"]
    assert path.read_bytes() == b"kept"
