"""A YouTube bot check or session block reads as its own code, with a wait.

The refusal lines are yt-dlp 2026.10.26's own wording (the pinned version):
extractor/youtube/_video.py appends the cookie hint to YouTube's "Sign in to
confirm you're not a bot" (with YouTube's curly apostrophe), adds "YouTube is
requiring a captcha challenge before playback", and words a blocked session as
"This content isn't available, try again later ... rate-limited by YouTube for
up to an hour". Everything is offline.
"""
import json
import subprocess
from contextlib import nullcontext
from datetime import datetime, timedelta

import pytest

import capture_queue
import server
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_agent_saves import YT, helper, media, offline  # noqa: F401
from tests.test_capture_queue_lane import command, queue  # noqa: F401
from tests.test_rate_limit_backoff import URL, _row, retry_queue  # noqa: F401
from tests.test_youtube_bot_check import FakeProc

COOKIES = ("Use --cookies-from-browser or --cookies for the authentication. See  "
           "https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp  for how to manually "
           "pass cookies. Also see  https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies"
           "  for tips on effectively exporting YouTube cookies")
LINE = "ERROR: [youtube] abcdefghijk: "
BOT = LINE + "Sign in to confirm you’re not a bot. " + COOKIES
CAPTCHA = LINE + "Video unavailable. YouTube is requiring a captcha challenge before playback"
SESSION = (LINE + "Video unavailable. This content isn't available, try again later. The current session has "
           "been rate-limited by YouTube for up to an hour. It is recommended to use `-t sleep` to add a delay "
           "between video requests to avoid exceeding the rate limit.")
PRIVATE = LINE + "Private video. Sign in if you've been granted access to this video. " + COOKIES
REMOVED = LINE + "Video unavailable. This video has been removed by the uploader"
AGE = LINE + "Sign in to confirm your age. This video may be inappropriate for some users. " + COOKIES
REGION = LINE + "Video unavailable. The uploader has not made this video available in your country"
MEMBERS = LINE + "Join this channel to get access to members-only content like this video, and other exclusive perks."


def refused(stderr):
    return subprocess.CalledProcessError(1, ["yt-dlp", "--", YT], stderr=stderr.encode("utf-8"))


@pytest.mark.parametrize("entry", ["capture", "uoink_video"])
@pytest.mark.parametrize("stderr,code,wait", [
    (BOT, "bot_check", 1800), (CAPTCHA, "bot_check", 1800), (SESSION, "rate_limited", 3600),
    (PRIVATE, "blocked", None), (REMOVED, "not_found", None), (AGE, "blocked", None),
    (REGION, "blocked", None), (MEMBERS, "blocked", None),
])
def test_each_refusal_has_its_own_code_and_wait(media, helper, monkeypatch, capsys, entry, stderr, code, wait):
    def fail(*args, **kwargs):
        raise refused(stderr)
    monkeypatch.setattr(server, "_fetch_metadata", fail)
    monkeypatch.setattr(helper, "enqueue_pending_once", lambda *a, **k: (_ for _ in ()).throw(OSError("no queue")))
    monkeypatch.setattr(server, "_youtube_bot_check_clock", lambda: 100)
    monkeypatch.setattr(server, "_youtube_bot_check_until", None)
    monkeypatch.setattr(cli, "backend", lambda: server)
    status = cli.main(["capture", YT] if entry == "capture" else ["call", entry, "url=" + YT])
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False and result["code"] == code
    assert result["retryable"] is (wait is not None) and status == (4 if wait else 1)
    assert result.get("retry_after_seconds") == wait
    assert "--cookies" not in result["error"] and result["error"].endswith(".")


def test_pinned_wording_is_classified_without_the_cli():
    assert server._video_refusal_facts(refused(SESSION)) == {"code": "rate_limited", "retry_after_seconds": 3600}
    assert server._permanent_video_refusal(SESSION) is None
    assert server._permanent_video_refusal(REMOVED) == "not_found"
    assert server._is_youtube_bot_check(refused(BOT)) and not server._is_youtube_bot_check(refused(PRIVATE))
    assert server._youtube_block_delay(refused(SESSION), 0) == 3600
    assert server._youtube_block_delay(refused(SESSION), 2) == 3600
    assert "up to an hour" in server.friendly_error(refused(SESSION))


@pytest.mark.parametrize("stderr,reason,seconds", [
    (BOT, "youtube_bot_check", 1800), (SESSION, "youtube_rate_limit", 3600)])
def test_a_queued_link_says_how_long_it_waits(retry_queue, monkeypatch, stderr, reason, seconds):
    state = retry_queue
    monkeypatch.setattr(server, "_youtube_bot_check_clock", lambda: 100)
    monkeypatch.setattr(server, "_youtube_bot_check_until", None)
    state.extract.side_effect = refused(stderr)
    for already in (False, True):
        state.handler._handle_extract({"url": URL, "interval": 30})
        status, result = state.handler.response
        assert status == 200 and result["queued"] is True and result["reason"] == reason
        assert result.get("already_queued", False) is already
        assert result["retry_after_seconds"] == seconds
        assert datetime.fromisoformat(_row(state)["retry_after"]) == state.now + timedelta(seconds=seconds)


@pytest.mark.parametrize("code,hint,wait", [
    ("rate_limited", 3600, 3600), ("rate_limited", None, 300), ("bot_check", 600, 1800),
    ("rate_limited", 10 ** 9, 3600), ("network", 3600, 60)])
def test_the_queue_waits_out_the_hint(queue, monkeypatch, code, hint, wait):
    command("add", "https://example.test/item")
    reply = {"ok": False, "code": code, "retryable": True, "error": "fixture"}
    if hint is not None:
        reply["retry_after_seconds"] = hint
    monkeypatch.setattr(tools, "call_tool", lambda *a, **kw: dict(reply))
    started = datetime.now()
    assert server._retry_pending_one()
    row = queue.get_pending(1)
    assert (row["status"], row["attempt_count"], row["last_error_code"]) == ("pending", 1, code)
    due = (datetime.fromisoformat(row["retry_after"]) - started).total_seconds()
    assert wait - 2 <= due <= wait + 2
    receipt = command()["queue"][0]["result"]
    assert receipt.get("retry_after_seconds") == hint


@pytest.mark.parametrize("stderr,until", [(SESSION, 1800), (LINE + "HTTP Error 429: Too Many Requests", 300)])
def test_a_session_block_pauses_the_youtube_lane(tmp_path, monkeypatch, stderr, until):
    pacer = capture_queue.YoutubePacer(tmp_path, clock=lambda: 1000.0)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(server, "_youtube_network_slot", lambda _cancel: nullcontext())
    monkeypatch.setattr(server, "SUBPROCESS_KW", {})  # plain Popen on every platform
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: FakeProc(stderr.encode(), 1))
    with pytest.raises(subprocess.CalledProcessError):
        server._run_subprocess([*server.YTDLP_CMD, "--dump-single-json", "--", YT], check=True,
                               stderr=subprocess.PIPE)
    assert (pacer.status()["reason"], pacer.status()["until"]) == ("rate_limited", 1000.0 + until)


def test_a_session_block_outlasts_a_shorter_local_pause(tmp_path, monkeypatch):
    pacer = capture_queue.YoutubePacer(tmp_path, clock=lambda: 1000.0)
    pacer.refused("rate_limited", 120)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    assert server._video_refusal_facts(refused(SESSION))["retry_after_seconds"] == 3600
    # A plain 429 reports the pause as it stands.
    assert server._video_refusal_facts(refused(LINE + "HTTP Error 429: Too Many Requests")) == {
        "code": "rate_limited", "retry_after_seconds": 120}
