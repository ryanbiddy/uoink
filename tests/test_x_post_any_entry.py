"""3.19.1: every "save this link" entry point saves an X post's text.

`uoink capture <x post>` (CLI), the uoink_url tool and POST /extract/any used
to send X posts straight to the video pipeline, so a text or photo post failed
with "This X post has no video to save." They now save the text the way
/extract/x does, and the video too when the post (or an earlier post in the
same chain) has one, like the dashboard paste box in 3.19.0.

Also: the walk back through earlier posts of a chain has an overall time
budget and says in the saved note when it was cut short.

Saved fixtures only. Never contacts X.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server  # noqa: E402
import test_x_capture_evidence as xt  # noqa: E402
import uoink_cli  # noqa: E402
import uoink_mcp_tools as tools  # noqa: E402
import x_extractor  # noqa: E402

TEXT_URL = "https://x.com/example/status/1800000000000000001"


@pytest.fixture
def capture(monkeypatch):
    """The real /extract/any and /extract/x handlers over fixtures. The video
    pipeline is a recorder so a test can see whether it was asked."""
    def forbidden(*_a, **_k):
        pytest.fail("X post tests must use saved fixtures")
    monkeypatch.setattr(x_extractor, "_urlopen", forbidden)
    state = {"settings": {"x_text_capture_enabled": True}, "result": None,
             "video_calls": [], "video_reply": {"ok": True, "video_slug": "clip",
                                                "screenshot_count": 3}}
    monkeypatch.setattr(server, "_read_settings", lambda: dict(state["settings"]))
    real = x_extractor.extract_x_thread
    # Fixture builders (xt.extract) inject _fetch and get the real extractor.
    monkeypatch.setattr(x_extractor, "extract_x_thread",
                        lambda url, **k: real(url, **k) if k.get("_fetch") else state["result"])
    monkeypatch.setattr(server, "_persist_x_thread", lambda result, topic=None: "x_saved")
    monkeypatch.setattr(server, "_save_x_video_poster", lambda *_a: None)

    def video(self, body):
        state["video_calls"].append(dict(body))
        return self._send_json(200, dict(state["video_reply"]))
    monkeypatch.setattr(server.Handler, "_handle_extract", video)
    tools.bind_backend(server)
    return state


def test_cli_capture_of_a_text_post_saves_the_text(capture):
    capture["result"] = xt.extract("photos")
    name, args = uoink_cli.friendly_call(
        type("NS", (), {"command": "capture", "url": TEXT_URL, "shelf": None})(), server)
    assert name == "uoink_url"
    reply = getattr(tools, name)(args)
    assert reply["ok"] is True, reply
    assert reply["video_id"] == "x_saved"
    assert reply["tweets_captured"] == 1
    assert "no video" not in json.dumps(reply).lower()
    assert capture["video_calls"] == [], "a post with no video never reaches the video pipeline"
    # The terminal view of that reply names the save and does not crash.
    text = uoink_cli.human(reply)
    assert text.startswith("Saved: ") and "[x_saved]" in text


def test_extract_any_saves_a_photo_post_as_text(capture):
    capture["result"] = xt.extract("photos")

    class Probe(server.Handler):
        def __init__(self):
            self.sent = []

        def _send_json(self, status, payload):
            self.sent.append((status, payload))
            return payload

    probe = Probe()
    server.Handler._handle_extract_any(probe, {"url": TEXT_URL})
    assert len(probe.sent) == 1, "one request, one answer"
    status, reply = probe.sent[0]
    assert status == 200 and reply["ok"] is True and reply["video_id"] == "x_saved"
    assert reply["metadata"]["photo_count"] >= 1
    assert "video" not in reply
    assert capture["video_calls"] == []


def test_a_post_with_a_video_saves_the_text_and_the_video(capture):
    capture["result"] = xt.extract("video")
    pasted = capture["result"]["url"]
    capture["video_reply"] = {"ok": True, "video_slug": "clip", "screenshot_count": 3,
                              "title": "Clip", "folder": "X video folder",
                              "yoink_md": "# Clip", "corpus_md_paste": "data:..."}
    reply = tools.uoink_url({"url": pasted})
    assert [call["url"] for call in capture["video_calls"]] == [pasted]
    # Fix round: a saved video answers as /extract/any always did for an X
    # video (the extension copies yoink_md), and x_text names the text save.
    assert reply["ok"] is True and reply["video_slug"] == "clip" and reply["yoink_md"] == "# Clip"
    assert reply["x_text"]["video_id"] == "x_saved" and reply["x_text"]["tweets_captured"] == 1
    assert "corpus_md_paste" not in reply  # (slim X evidence: test_capture_fix_round)
    text = uoink_cli.human(reply)
    assert "Saved the video: Clip in X video folder" in text and "Post text: saved [x_saved]" in text


def test_a_queued_or_failed_video_still_keeps_the_saved_text(capture):
    capture["result"] = xt.extract("video")
    capture["video_reply"] = {"ok": False, "error": "X refused the video download."}
    reply = tools.uoink_url({"url": capture["result"]["url"]})
    assert reply["ok"] is True and reply["video_id"] == "x_saved"
    assert reply["video"] == {"ok": False, "error": "X refused the video download."}
    assert "Video: X refused the video download." in uoink_cli.human(reply)


@pytest.mark.parametrize("code", ["disabled", "empty"])
def test_no_text_to_save_falls_back_to_the_video_pipeline(capture, code):
    if code == "disabled":
        capture["settings"] = {"x_text_capture_enabled": False}
    else:
        capture["result"] = {"ok": False, "code": "empty", "error": "That post has no text."}
    reply = tools.uoink_url({"url": TEXT_URL})
    assert [call["url"] for call in capture["video_calls"]] == [TEXT_URL]
    assert reply["ok"] is True and reply["video_slug"] == "clip"


def test_a_text_fetch_failure_is_reported_as_an_x_problem(capture):
    capture["result"] = {"ok": False, "code": "fetch_failed",
                         "error": "X is rate-limiting (429). Wait a minute and try again."}
    reply = tools.uoink_url({"url": TEXT_URL})
    assert reply["ok"] is False and "rate-limiting" in reply["error"]
    assert capture["video_calls"] == []


def test_video_post_url_picks_the_post_that_holds_the_video():
    metadata = {"has_video": True, "x_capture": {"posts": [
        {"id": "11", "url": "https://x.com/example/status/11", "media": [{"type": "video"}]},
        {"id": "12", "url": "https://x.com/example/status/12", "media": []},
    ]}}
    assert x_extractor.video_post_url(metadata, "https://x.com/example/status/12") == \
        "https://x.com/example/status/11"
    assert x_extractor.video_post_url(metadata, "https://x.com/example/status/11") == \
        "https://x.com/example/status/11"
    assert x_extractor.video_post_url({"has_video": False}, "https://x.com/e/status/12") == ""
    odd = {"has_video": True, "x_capture": {"posts": [
        {"id": "13", "url": "javascript:alert(1)", "media": [{"type": "gif"}]}]}}
    assert x_extractor.video_post_url(odd, "https://x.com/e/status/14") == "https://x.com/i/status/13"


def _chain(length):
    """A same-author chain: post N replies to N-1, down to post 1."""
    def fetch(post_id, **_kwargs):
        number = int(post_id)
        payload = {"id_str": str(number), "text": f"post {number}",
                   "user": {"name": "Example", "screen_name": "example"},
                   "created_at": "2026-12-01T00:00:00.000Z"}
        if number > 1:
            payload.update(in_reply_to_status_id_str=str(number - 1),
                           in_reply_to_screen_name="example")
        return payload
    return fetch


def test_chain_walk_stops_at_its_time_budget_and_says_so(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock["now"])
    fetch = _chain(20)
    timeouts = []

    def slow(post_id, **kwargs):
        timeouts.append(kwargs.get("timeout"))
        clock["now"] += 25  # each earlier post takes 25 seconds to answer
        return fetch(post_id)

    result = x_extractor.extract_x_thread("https://x.com/example/status/20", _fetch=slow)
    assert result["ok"] is True
    budget = x_extractor.CHAIN_TIME_BUDGET_SEC
    assert clock["now"] <= budget + 25, "no new request starts after the budget is spent"
    assert 1 < result["tweets_captured"] < 20
    root = result["metadata"]["x_capture"]["posts"][0]
    assert root["missing_parent"]["reason"] == x_extractor.CHAIN_TIME_LIMIT_REASON
    assert "cut short" in result["markdown"]
    assert all(t is not None and t <= 20 for t in timeouts)
    assert timeouts[-1] < 20, "the last request only gets the time that is left"


def test_a_quick_chain_is_not_marked_cut_short(monkeypatch):
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: 0.0)
    result = x_extractor.extract_x_thread("https://x.com/example/status/4", _fetch=_chain(4))
    assert result["tweets_captured"] == 4
    assert "cut short" not in result["markdown"]
