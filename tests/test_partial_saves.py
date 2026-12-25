"""Single-save replies as seen by a runner. All source responses are fixtures."""
import io
import json
import subprocess
import sys
import threading
import time
from unittest.mock import Mock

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
    ("missing", "media_requires_ffmpeg", 5), ("timeout", "network", 4), ("queued", None, 0),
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
    (FileNotFoundError(2, "The system cannot find the file specified"), "yt-dlp or ffmpeg"),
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
    elif temporary:
        # No known cooldown: the first wait Uoink's own queue would use.
        assert result["retry_after_seconds"] == (1800 if code == "bot_check" else 300)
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


def test_x_nested_bot_check(post, monkeypatch):
    # This tests propagation of the video handler's structured result.
    def refuse(handler, body):
        assert body["url"] == X
        return handler._send_json(200, {"ok": False, "code": "bot_check", "retryable": True,
                                       "error": "YouTube asked for a bot check.", "retry_after_seconds": 32})
    monkeypatch.setattr(server.Handler, "_handle_extract", refuse)
    result = tools.call_tool("uoink_url", {"url": X})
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


def test_save_never_probes_a_resident_helper(media, monkeypatch):
    monkeypatch.setattr(server, "_fetch_metadata", fail_with(server._transcript_block_error("captions_bot_check")))
    monkeypatch.setattr(server, "_youtube_bot_check_until", None)
    monkeypatch.setattr(runtime, "helper_running", lambda _: True)
    monkeypatch.setattr(server, "_helper_health_status", lambda: pytest.fail("save probed HTTP"))
    # The default wait, not a pause read from the helper.
    assert tools.call_tool("uoink_video", {"url": YT})["retry_after_seconds"] == 1800


CAPTION_WARNING = "WARNING: Unable to download video subtitles: HTTP Error 429"
BOT_WARNING = "WARNING: [youtube] Sign in to confirm you're not a bot"


@pytest.mark.parametrize("warning,error,code", [
    (CAPTION_WARNING, "This video is private", "blocked"),
    (CAPTION_WARNING, "Sign in to confirm you're not a bot", "bot_check"),
    (BOT_WARNING, "Private video", "blocked"),
    (BOT_WARNING, "Members-only", "blocked"),
    (BOT_WARNING, "Sign in to confirm your age", "blocked"),
    (BOT_WARNING, "This video is not available", "not_found"),
    (CAPTION_WARNING, "", "rate_limited"),
    ("", "Unable to fetch captions: HTTP Error 429", "rate_limited"),
    # A generic last ERROR does not explain the stop; the warning before it does.
    (BOT_WARNING, "Requested format is not available. Use --list-formats", "bot_check"),
    (BOT_WARNING, "Unable to extract player response", "bot_check"),
    (CAPTION_WARNING, "Giving up after 3 retries", "rate_limited"),
])
def test_terminal_video_refusal(warning, error, code, monkeypatch):
    exc = subprocess.CalledProcessError(1, ["yt-dlp", YT], stderr=warning,
                                        output=f"ERROR: [youtube] {error}" if error else "")
    monkeypatch.setattr(runtime, "helper_running", lambda _: False)
    assert server._is_youtube_bot_check(exc) is (code == "bot_check")
    assert server._is_youtube_captions_refusal(exc) is (code == "rate_limited")
    assert server._video_refusal_facts(exc)["code"] == code
    caption_reason = server._caption_failure_reason(exc)
    assert (caption_reason == "captions_rate_limited") is (code == "rate_limited")
    assert (caption_reason == "captions_bot_check") is (code == "bot_check")


@pytest.mark.parametrize("url,extractor", [(X, "twitter"), ("https://vimeo.com/123", "vimeo"),
                                          ("https://example.test/v", "generic")])
def test_other_sources_bot_message(url, extractor):
    cmd = ["yt-dlp", "--extractor-args", "youtube:player_client=web", url]
    error = subprocess.CalledProcessError(1, cmd, stderr=f"ERROR: [{extractor}] Confirm you're not a bot")
    assert not server._is_youtube_bot_check(error)
    assert not server._is_youtube_block(error)
    assert server._video_refusal_facts(error).get("code") != "bot_check"
    assert "bot check" not in server.friendly_error(error)


@pytest.mark.parametrize("message,bot", [
    ("confirm your age", False), ("confirm your identity", False), ("confirm you're over 18", False),
    ("captcha", True), ("bot check", True), ("confirm you’re human", True),
])
def test_bot_check_code_and_message_agree(message, bot):
    error = subprocess.CalledProcessError(1, ["yt-dlp", YT], stderr=f"ERROR: [youtube] {message}")
    assert server._is_youtube_bot_check(error) is bot
    assert ("bot check" in server.friendly_error(error)) is bot


def test_warning_only_bot_check_identifies_the_source():
    error = subprocess.CalledProcessError(1, ["yt-dlp"], stderr=BOT_WARNING)
    assert server._is_youtube_bot_check(error)
    assert "YouTube asked this network for a bot check" in server.friendly_error(error)


@pytest.mark.parametrize("message,code", [
    ("Video unavailable. The uploader has not made this video available in your country", "blocked"),
    ("Video unavailable in your country", "blocked"), ("Not available in your region", "blocked"),
    ("Geo-restricted", "blocked"), ("Geoblocked", "blocked"), ("age verification", "blocked"),
    ("Video unavailable", "not_found"), ("This video is unavailable", "not_found"),
    ("This content has been removed", "not_found"), ("Video deleted", "not_found"),
])
def test_unavailable_video_refusal(message, code):
    error = subprocess.CalledProcessError(1, ["yt-dlp", YT], stderr=f"ERROR: [youtube] {message}")
    assert server._video_refusal_facts(error) == {"code": code}


@pytest.mark.parametrize("args", [["call", "uoink_url", "url=" + YT],
                                  ["capture", "https://www.youtube.com/shorts/abcdefghijk"]])
def test_bot_checked_video_enters_queue(media, helper, monkeypatch, capsys, args):
    error = subprocess.CalledProcessError(1, ["yt-dlp", YT], stderr="ERROR: [youtube] not a bot")
    monkeypatch.setattr(server, "_fetch_metadata", fail_with(error))
    monkeypatch.setattr(cli, "backend", lambda: server)
    assert cli.main(args) == 4
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True and result["queued"] is True
    assert result["reason"] == "youtube_bot_check"
    assert helper.get_pending(result["pending_id"])["status"] == "pending"


@pytest.mark.parametrize("path", ["docs/cli.md", "CHANGELOG.md"])
def test_bot_check_queue_documented(path):
    text = (ROOT / path).read_text(encoding="utf-8").split("## [3.19.0]")[0]
    outcomes = next((line for line in text.splitlines() if "reason: youtube_bot_check" in line), "")
    assert all(term in outcomes.lower() for term in ("queued: true", "code: bot_check", "exit 4", "wait", "retry"))


def test_partial_text_uses_structured_error(post, monkeypatch, capsys):
    error = {"code": "media_requires_ffmpeg", "message": "Install ffmpeg first.", "retryable": False}
    monkeypatch.setattr(server.Handler, "_handle_extract",
                        lambda h, body: h._send_json(501, {"ok": False, "error": error}))
    assert cli.main(["capture", X, "--text"]) == 5
    assert capsys.readouterr().out.strip().endswith(cli.error_text({"error": error}))


def test_partial_text_without_a_message_keeps_the_error_code(capsys):
    video = {"code": "save_failed", "error": {"code": "save_failed"}}
    payload = {"ok": True, "partial": True, "code": "video_failed", "partial_reason": "Text saved.", "video": video}
    cli.emit(payload, text=True)
    line = capsys.readouterr().out
    assert "save_failed" in line and "{" not in line


def test_partial_publication_error_redacts_paths(post, monkeypatch):
    error = OSError("fixture publication failed")
    error.publication_error = "Capture publication failed. Files kept in /home/fixture-user/clips."
    monkeypatch.setattr(server, "_fetch_metadata", fail_with(error))
    result = tools.call_tool("uoink_url", {"url": X})
    assert result["partial"] is True
    assert result["video"]["error"] == "Capture publication failed. Files kept in <path>."


def test_partial_structured_error_redacts_paths(post, monkeypatch):
    error = {"code": "save_failed", "message": "Files kept in /home/fixture-user/clips.",
             "details": {"paths": ["/home/fixture-user/clips"]}}
    monkeypatch.setattr(server.Handler, "_handle_extract",
                        lambda h, body: h._send_json(200, {"ok": False, "error": error}))
    result = tools.call_tool("uoink_url", {"url": X})
    assert result["video"]["error"] == {**error, "message": "Files kept in <path>.",
                                        "details": {"paths": ["<path>"]}}


def test_local_save_wait_is_bounded(monkeypatch):
    monkeypatch.setattr(server, "_youtube_bot_check_clock", lambda: 0)
    monkeypatch.setattr(server, "_youtube_bot_check_until", 10**15)
    error = server._transcript_block_error("captions_bot_check")
    assert server._video_refusal_facts(error)["retry_after_seconds"] == server.YOUTUBE_BOT_CHECK_COOLDOWN_SEC


@pytest.mark.parametrize("pause", [[], {"active": "false", "until": "tomorrow"},
                                  {"active": True, "until": [], "seconds_left": 2},
                                  {"active": True, "until": "tomorrow", "seconds_left": 5, "hits": 1},
                                  {"active": True, "until": "2026-01-01T10:00:00+00:00",
                                   "seconds_left": True, "hits": 1}])
def test_status_ignores_malformed_pause(helper, monkeypatch, capsys, pause):
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(runtime, "helper_running", lambda _: True)
    monkeypatch.setattr(server, "_helper_health_status", lambda: {"ok": True, "payload": {"youtube_bot_check": pause}})
    assert cli.main(["status"]) == 0
    assert "youtube_bot_check" not in json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("seconds,shown", [(-1, 0), (10**15, server.YOUTUBE_BOT_CHECK_COOLDOWN_SEC)])
def test_status_clamps_resident_wait(monkeypatch, seconds, shown):
    pause = {"active": True, "until": "2026-01-01T10:00:00+00:00", "seconds_left": seconds, "hits": 3}
    body = io.BytesIO(json.dumps({"ok": True, "youtube_bot_check": pause}).encode())
    body.status = 200
    opener = Mock()
    opener.open.return_value = body
    monkeypatch.setattr(server.urllib.request, "build_opener", lambda *a: opener)
    assert server._resident_youtube_pause() == {**pause, "seconds_left": shown}


def test_health_probe_ignores_proxies_and_bounds_body(monkeypatch):
    body = io.BytesIO(b'{"ok":true}' + b" " * 65536 + b"!")
    body.status = 200
    consumed = []
    read = body.read
    def counted(size=-1):
        data = read(size)
        consumed.append(len(data))
        return data
    body.read = counted
    opener = Mock()
    opener.open.return_value = body
    build = Mock(return_value=opener)
    monkeypatch.setattr(server.urllib.request, "build_opener", build)
    monkeypatch.setattr(server.urllib.request, "urlopen", lambda *a, **kw: body)
    assert not server._helper_health_status()["ok"]
    assert 0 < sum(consumed) <= 65536
    handlers = build.call_args.args
    assert any(isinstance(h, server.urllib.request.ProxyHandler) and h.proxies == {} for h in handlers)


def test_status_health_deadline_includes_body(helper, monkeypatch, capsys):
    entered, release = threading.Event(), threading.Event()
    class SlowBody(io.BytesIO):
        status = 200
        def read(self, size=-1):
            entered.set()
            release.wait(2.5)
            return super().read(size)
    body = SlowBody(b'{"ok":true}')
    opener = Mock()
    opener.open.return_value = body
    monkeypatch.setattr(server.urllib.request, "build_opener", lambda *a: opener)
    monkeypatch.setattr(server.urllib.request, "urlopen", lambda *a, **kw: body)
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(runtime, "helper_running", lambda _: True)
    start = time.monotonic()
    try:
        assert cli.main(["status"]) == 0
        assert entered.is_set() and time.monotonic() - start < 1.7
        assert "youtube_bot_check" not in json.loads(capsys.readouterr().out)
    finally:
        release.set()


def test_partial_over_stdio(tmp_path):
    # Replace only source I/O, then start the real stdio transport.
    bootstrap = """
import runpy, sys
sys.path.insert(0, sys.argv[1])
import server
import uoink_agent_runtime
from tests.test_shelf_hand_set import page_result
server.x_extractor.extract_x_thread = lambda url, **kw: dict(page_result(url), metadata={"has_video": True})
server._platform.media_capability = lambda: {"available": True}
def missing(url, **kw):
    if "youtube.com" in url:
        raise server._transcript_block_error("captions_bot_check")
    raise FileNotFoundError("ffmpeg")
server._fetch_metadata = missing
uoink_agent_runtime.helper_running = lambda _: True
def forbidden_probe():
    raise AssertionError("stdio save probed HTTP")
server._helper_health_status = forbidden_probe
sys.argv = ["uoink_mcp.py"]
runpy.run_module("uoink_mcp", run_name="__main__")
"""
    env = isolated_env(tmp_path)
    with StdioClient([sys.executable, "-c", bootstrap, str(ROOT)], tmp_path, env) as client:
        client.initialize()
        reply = client.request(2, "tools/call", {"name": "uoink_url", "arguments": {"url": X}})["result"]
        refusal = client.request(3, "tools/call", {"name": "uoink_video", "arguments": {"url": YT}})["result"]
    refused = json.loads(refusal["content"][0]["text"])
    assert refused["code"] == "bot_check" and refused["retry_after_seconds"] == 1800
    result = json.loads(reply["content"][0]["text"])
    assert result["ok"] and result["item_id"] and result["partial"]
    assert result["code"] == "video_failed" and result["video"]["code"] == "media_requires_ffmpeg"
    assert result["retryable"] is False and result["partial_reason"]


def test_missing_launcher_path_is_never_copied_into_the_error(monkeypatch):
    """A launch through a full interpreter path must not put that path in the exception."""
    def missing(cmd, **kw):
        raise FileNotFoundError(2, "The system cannot find the file specified")
    monkeypatch.setattr(subprocess, "Popen", missing)
    monkeypatch.setattr(server, "SUBPROCESS_KW", {})
    launcher = ["C:/Users/fixture-user/python.exe", "-m", "yt_dlp"]
    monkeypatch.setattr(server, "YTDLP_CMD", launcher)
    monkeypatch.setattr(server._platform, "media_binary", lambda name: f"C:/tools/{name}.exe")
    for cmd, expected in (([*launcher, "--version"], None),
                          (["C:/tools/ffmpeg.exe", "-version"], "ffmpeg")):
        with pytest.raises(FileNotFoundError) as caught:
            server._run_subprocess(cmd, check=True, stderr=subprocess.PIPE)
        assert caught.value.filename == expected
        assert "fixture-user" not in str(caught.value)


def test_two_error_lines_end_on_the_permanent_refusal():
    for first in ("Unable to download video subtitles for 'en': HTTP Error 429: Too Many Requests",
                  "Sign in to confirm you're not a bot"):
        exc = subprocess.CalledProcessError(
            1, ["yt-dlp", YT], stderr=f"ERROR: [youtube] {first}\nERROR: [youtube] abcdefghijk: This video is private")
        assert server._video_refusal_facts(exc) == {"code": "blocked"}
        assert not server._is_youtube_bot_check(exc) and not server._is_youtube_block(exc)
        assert "private" in server._plain_error_from_text(exc.stderr).lower()


def test_page_data_on_stdout_is_not_a_rate_limit():
    exc = subprocess.CalledProcessError(1, ["yt-dlp", YT], output='{"title": "HTTP Error 429 explainer"}', stderr="")
    assert not server._is_youtube_rate_limit(exc) and server._video_refusal_facts(exc) == {}


def test_warning_only_bot_check_still_starts_the_cooldown_path():
    exc = subprocess.CalledProcessError(
        1, ["yt-dlp", YT], stderr=BOT_WARNING + "\nERROR: [youtube] abcdefghijk: Requested format is not available")
    assert server._is_youtube_bot_check(exc) and server._is_youtube_block(exc)


def test_status_pause_drops_unchecked_keys(monkeypatch):
    pause = {"active": True, "until": "2026-01-01T10:00:00+00:00", "seconds_left": 10, "hits": 3,
             "extra": float("nan")}
    monkeypatch.setattr(server, "_helper_health_status",
                        lambda: {"ok": True, "payload": {"ok": True, "youtube_bot_check": pause}})
    assert server._resident_youtube_pause() == {
        "active": True, "until": "2026-01-01T10:00:00+00:00", "seconds_left": 10, "hits": 3}


@pytest.mark.parametrize("stdout", ['{"title": "The captcha", "description": "confirm you\'re not a bot"}',
                                    '{"title": "I deleted my channel"}', '{"title": "withheld in review"}'])
def test_page_data_on_stdout_is_never_a_refusal(stdout):
    exc = subprocess.CalledProcessError(1, ["yt-dlp", YT], output=stdout,
                                        stderr="ERROR: [youtube] abcdefghijk: Requested format is not available")
    assert not server._is_youtube_bot_check(exc) and server._video_refusal_facts(exc) == {}
    assert server._video_refusal_facts(subprocess.CalledProcessError(1, ["yt-dlp", YT], output=stdout, stderr="")) == {}
