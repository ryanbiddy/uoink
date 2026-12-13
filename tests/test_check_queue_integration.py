"""Check uses the shared queue cooldown without starting a lookup or sleeping."""
import pytest

import capture_queue
import server
import uoink_cli as cli


@pytest.mark.parametrize("reason,delay", [("rate_limited", 300), ("bot_check", 1800), ("rate_limited", .85)])
def test_check_returns_shared_cooldown_before_lookup(tmp_path, monkeypatch, reason, delay):
    pacer = capture_queue.YoutubePacer(tmp_path, clock=lambda: 1000.)
    with pacer.state(write=True) as state:
        state.update(until=1000. + delay, reason=reason)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(server, "_youtube_bot_check_clock", server.time.monotonic)
    monkeypatch.setattr(cli, "_helper_youtube_pause", lambda _: None)
    monkeypatch.setattr(cli, "_youtube_lookup", lambda *args: pytest.fail("check started a lookup during cooldown"))
    monkeypatch.setattr(capture_queue.time, "sleep", lambda _: pytest.fail("check slept during cooldown"))
    rows = [(cli._check_row("https://youtu.be/abcdefghijk", "yt:abcdefghijk", "video"),
             "https://www.youtube.com/watch?v=abcdefghijk")]
    count, fatal, api_requests = cli._check_youtube(rows, 10, lambda: server)
    assert count == 0 and fatal is None
    assert api_requests is None
    result = rows[0][0]
    assert result["code"] == reason
    assert result["retryable"] is True
    assert result["retry_after_seconds"] == (1 if delay < 1 else delay)
    assert cli.check_exit({"results": [result]}) == cli.EXIT_PENDING
