"""Single-save replies as seen by a runner. All source responses are fixtures."""
import json
import subprocess
import sys

import pytest

import server
import uoink_agent_runtime as runtime
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.mcp_wire import ROOT, StdioClient, isolated_env
from tests.test_agent_saves import X, YT, helper, media, offline
from tests.test_shelf_hand_set import page_result


def fail_with(error):
    def fail(*args, **kwargs):
        raise error
    return fail


@pytest.fixture
def post(media, monkeypatch):
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(server.x_extractor, "extract_x_thread",
                        lambda url, **kw: {**page_result(url), "metadata": {"has_video": True}})
    return media


@pytest.mark.parametrize("entry", ["uoink_url", "capture"])
@pytest.mark.parametrize("state,code,exit_code", [
    ("missing", "failed", 5), ("timeout", "network", 4), ("queued", None, 0),
])
def test_x_video_outcome(post, helper, monkeypatch, capsys, entry, state, code, exit_code):
    if state == "queued":
        post.busy = "Another capture is running."
    else:
        error = FileNotFoundError("ffmpeg") if state == "missing" else TimeoutError("fixture")
        monkeypatch.setattr(server, "_fetch_metadata", fail_with(error))
    args = ["capture", X] if entry == "capture" else ["call", entry, "url=" + X]
    status = cli.main(args)
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True
    assert helper.get_yoink(result["item_id"])["source_type"] == "x_thread"
    assert result["item_id"] == result["video_id"]
    assert result["partial"] is (state != "queued")
    assert result["queued"] is False
    assert status == exit_code
    if state == "queued":
        assert result["code"] is None and result["video"]["queued"] is True
        return
    assert result["code"] == "video_failed" and result["video"]["code"] == code
    assert result["retryable"] is result["video"]["retryable"] is (exit_code == 4)
    assert result["partial_reason"] and result["video"]["error"]
    assert cli.main([*args, "--text"]) == exit_code
    line, = capsys.readouterr().out.strip().splitlines()
    assert "text saved" in line.lower() and "video" in line.lower()
    assert result["video"]["error"] in line


@pytest.mark.parametrize("tool,url", [("uoink_x", X), ("uoink_video", YT)])
def test_complete_save(media, monkeypatch, tool, url):
    monkeypatch.setattr(server.x_extractor, "extract_x_thread", page_result)
    result = tools.call_tool(tool, {"url": url})
    assert result["ok"] and result["partial"] is False


def test_partial_preserves_the_video_handlers_retry_decision(post, monkeypatch):
    def refuse(self, body):
        return self._send_json(200, {"ok": False, "code": "save_failed", "retryable": True,
                                     "error": "Storage is temporarily unavailable."})
    monkeypatch.setattr(server.Handler, "_handle_extract", refuse)
    result = tools.call_tool("uoink_url", {"url": X})
    assert result["video"]["code"] == "save_failed"
    assert result["retryable"] is result["video"]["retryable"] is True
    assert cli.emit(result) == 4


@pytest.mark.parametrize("error,program", [
    (FileNotFoundError("ffmpeg"), "ffmpeg"),
    (FileNotFoundError(2, "missing", "/fixture/bin/yt-dlp"), "yt-dlp"),
    (FileNotFoundError(2, "missing", "FFMPEG.EXE"), "ffmpeg"),
    (FileNotFoundError("unknown"), "yt-dlp or ffmpeg"),
])
def test_missing_program(error, program):
    for formatter in (server.friendly_error, server._legacy_friendly_error_unused):
        assert formatter(error).startswith(f"Uoink can't find {program} on this machine. ")
        assert server.INSTALL_HELP_URL in formatter(error)


def test_launch_without_a_filename_knows_the_missing_program(monkeypatch):
    monkeypatch.setattr(server, "SUBPROCESS_KW", {})
    monkeypatch.setattr(subprocess, "Popen", fail_with(FileNotFoundError(2, "Missing executable")))
    with pytest.raises(FileNotFoundError) as missing:
        server._run_subprocess(["ffmpeg", "-version"])
    assert server.friendly_error(missing.value).startswith("Uoink can't find ffmpeg on this machine.")


@pytest.mark.parametrize("entry", ["uoink_video", "uoink_url", "capture"])
@pytest.mark.parametrize("reason,code", [
    ("captions_bot_check", "bot_check"), ("captions_bot_check_cooldown", "bot_check"),
    ("captions_rate_limited", "rate_limited"),
    ("Sign in to confirm you're not a bot", "bot_check"),
    ("This video is private", "blocked"), ("Members-only video", "blocked"),
    ("Sign in to confirm your age", "blocked"), ("This video has been removed", "not_found"),
])
@pytest.mark.parametrize("cooldown", [False, True])
def test_video_refusal(media, helper, monkeypatch, capsys, entry, reason, code, cooldown):
    error = (server._transcript_block_error(reason) if reason.startswith("captions_") else
             subprocess.CalledProcessError(1, ["yt-dlp", YT], stderr="ERROR: [youtube] " + reason))
    monkeypatch.setattr(server, "_fetch_metadata", fail_with(error))
    # /extract normally accepts a bot-checked link into the retry queue.
    monkeypatch.setattr(helper, "enqueue_pending_once", fail_with(OSError("fixture queue unavailable")))
    monkeypatch.setattr(server, "_youtube_bot_check_clock", lambda: 100)
    monkeypatch.setattr(server, "_youtube_bot_check_until", 130.5 if cooldown else None)
    monkeypatch.setattr(cli, "backend", lambda: server)
    status = cli.main(["capture", YT] if entry == "capture" else ["call", entry, "url=" + YT])
    result = json.loads(capsys.readouterr().out)
    temporary = code in ("bot_check", "rate_limited")
    assert result["ok"] is False and result["code"] == code
    assert result["retryable"] is temporary and status == (4 if temporary else 1)
    if cooldown and temporary:
        assert type(result["retry_after_seconds"]) is int and result["retry_after_seconds"] == 30
    else:
        assert "retry_after_seconds" not in result


def test_youtube_human_confirmation_still_counts_as_a_bot_check(media, monkeypatch):
    error = subprocess.CalledProcessError(1, ["yt-dlp", YT], stderr="ERROR: [youtube] Confirm you are human")
    monkeypatch.setattr(server, "_fetch_metadata", fail_with(error))
    assert tools.call_tool("uoink_video", {"url": YT})["code"] == "bot_check"


def test_uoink_x_stays_text_only_on_a_video_post(post, monkeypatch):
    """uoink_x is the light text save: it never starts a video download."""
    monkeypatch.setattr(server, "_fetch_metadata", lambda *a, **k: pytest.fail("uoink_x started a video save"))
    result = tools.call_tool("uoink_x", {"url": X})
    assert result["ok"] and result["partial"] is False and "video" not in result


@pytest.mark.parametrize("entry", ["uoink_url"])
def test_x_nested_bot_check(post, helper, monkeypatch, entry):
    monkeypatch.setattr(server, "_fetch_metadata", fail_with(server._transcript_block_error("captions_bot_check")))
    monkeypatch.setattr(helper, "enqueue_pending_once", fail_with(OSError("fixture queue unavailable")))
    monkeypatch.setattr(server, "_youtube_bot_check_clock", lambda: 10)
    monkeypatch.setattr(server, "_youtube_bot_check_until", 42)
    result = tools.call_tool(entry, {"url": X})
    assert result["code"] == "video_failed" and result["video"]["code"] == "bot_check"
    assert result["retry_after_seconds"] == result["video"]["retry_after_seconds"] == 32


@pytest.mark.parametrize("running,active", [(True, True), (True, False), (False, False)])
def test_status_pause(helper, monkeypatch, capsys, running, active):
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(runtime, "helper_running", lambda _: running)
    pause = {"active": active, "until": "2026-01-01T10:00:00+00:00" if active else None,
             "seconds_left": 30 if active else 0, "hits": 2}
    def health():
        assert running
        return {"ok": True, "payload": {"youtube_bot_check": pause}}
    monkeypatch.setattr(server, "_helper_health_status", health)
    assert cli.main(["status"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["helper_running"] is running
    assert cli.main(["status", "--text"]) == 0
    message = capsys.readouterr().out
    if active:
        assert data["youtube_bot_check"] == pause
        assert "YouTube" in message and "bot check" in message and pause["until"] in message
    else:
        assert "youtube_bot_check" not in data and "bot check" not in message


def test_save_reads_a_resident_helpers_pause(media, monkeypatch):
    monkeypatch.setattr(server, "_fetch_metadata", fail_with(server._transcript_block_error("captions_bot_check")))
    monkeypatch.setattr(server, "_youtube_bot_check_until", None)
    monkeypatch.setattr(runtime, "helper_running", lambda _: True)
    monkeypatch.setattr(server, "_helper_health_status", lambda: {
        "ok": True, "payload": {"youtube_bot_check": {"active": True, "seconds_left": 24}}})
    assert tools.call_tool("uoink_video", {"url": YT})["retry_after_seconds"] == 24


def test_partial_over_stdio(tmp_path):
    # Replace only source I/O, then start the real stdio transport.
    bootstrap = """
import runpy, sys
sys.path.insert(0, sys.argv[1])
import server
from tests.test_shelf_hand_set import page_result
server.x_extractor.extract_x_thread = lambda url, **kw: dict(page_result(url), metadata={"has_video": True})
server._platform.media_capability = lambda: {"available": True}
def missing(*args, **kw):
    raise FileNotFoundError("ffmpeg")
server._fetch_metadata = missing
sys.argv = ["uoink_mcp.py"]
runpy.run_module("uoink_mcp", run_name="__main__")
"""
    env = isolated_env(tmp_path)
    with StdioClient([sys.executable, "-c", bootstrap, str(ROOT)], tmp_path, env) as client:
        client.initialize()
        reply = client.request(2, "tools/call", {"name": "uoink_url", "arguments": {"url": X}})["result"]
    result = json.loads(reply["content"][0]["text"])
    assert result["ok"] and result["item_id"] and result["partial"]
    assert result["code"] == "video_failed" and result["video"]["code"] == "failed"
    assert result["retryable"] is False and result["partial_reason"]
