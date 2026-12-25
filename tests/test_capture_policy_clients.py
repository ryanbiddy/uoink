"""3.21 video options on live registry functions and CLI, with offline sources."""
import json
import pytest

import capture_queue
import server
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_light_and_complete import video_env, video_fixture
from tests.test_light_queue_resume import library, sidecar
from tests.test_video_capture_policy import strict, URL


@pytest.fixture(autouse=True)
def isolated_agent_client(monkeypatch):
    # One fresh helper per case, with the actual rate limits and clock intact.
    # Other suites in this process may have already spent their allowance.
    monkeypatch.setattr(tools, "_backend", server)
    for name in ("uoink_video", "uoink_url"):
        monkeypatch.setattr(tools.TOOL_REGISTRY[name].rate_limiter, "_calls", [])


@pytest.mark.parametrize("tool", ["uoink_video", "uoink_url"])
def test_agent_strict_save(strict, tool):
    r = tools.call_tool(tool, {"url":URL, "detail":"captions", "shelf":"Foam"})
    assert r["ok"] and r["detail"] == "captions" and not r["queued"], r
    # The fixture's captions end at 0:06 of 30:00, so the save can't be called complete.
    assert r["completeness"] == "unknown" and "Foam" in r["shelves"]
    assert r["item_id"] == "showep00001" and r["transcript_source"] == "captions"
    assert r["caption_language"] == "en"
    if tool == "uoink_video":
        assert r["screenshots"] == [] and r["corpus_md"]
        assert r["video_id"] == r["item_id"]
    assert sidecar(strict)["processed_media_seconds"] == 0


@pytest.mark.parametrize("tool", ["uoink_video","uoink_url"])
def test_captions_denied_does_not_fall_back_or_report_full_save(strict, tool):
    strict.behaviour["subs"] = "none"
    reply = tools.call_tool(tool, {"url":URL,"detail":"captions"})
    assert reply["ok"] is False and not reply["queued"] and "caption" in reply["error"].lower(), reply
    assert not strict.idx.get_yoink("showep00001")


def test_captions_obey_actual_agent_pacer_without_autoqueue(strict, monkeypatch):
    def wait(*args, **kwargs):
        raise capture_queue.PacerWait("rate_limited", 175)
    monkeypatch.setattr(server,"_fetch_metadata", wait)
    r = tools.call_tool("uoink_video",{"url":URL,"detail":"captions"})
    assert r["retryable"] and r["code"] == "rate_limited" and r["retry_after_seconds"] == 175, r
    assert r["queued"] is False and not strict.idx.list_pending()


@pytest.mark.parametrize("payload",[
    {"detail":"light","highlights":True}, {"detail":"captions","long_video_mode":"lite"},
    {"highlights":True,"url":"https://example.org/paper"}, {"original_language":"true"},
    {"detail":"captions","url":"https://x.com/example/status/1234567890"},
])
def test_before_router_and_shelf_hints(strict, monkeypatch, payload):
    import shelf_router
    monkeypatch.setattr(shelf_router,"remember_hints",lambda *a,**kw: pytest.fail("stored a hint"))
    r = tools.call_tool("uoink_url",dict({"url":URL,"shelf":"Study"},**payload))
    assert not r["ok"] and r["code"] in ("invalid_arguments","invalid_capture_options"), r
    assert not strict.calls


def test_default_is_light_and_upgrade_preserves_explicit_choice(library, monkeypatch):
    assert server._normalize_settings({})["agent_default_detail"] == "light"
    assert server._normalize_settings({"agent_default_detail":"full"})["agent_default_detail"] == "full"
    assert capture_queue.requested_detail(server,None) == "light"
    r = tools.call_tool("uoink_video",{"url":URL})
    assert r["ok"] and r["detail"] == "light" and r["screenshots"] == [], r
    monkeypatch.setattr(server,"_read_settings",lambda: {"agent_default_detail":"full"})
    assert capture_queue.requested_detail(server,None) == "full"


def test_new_cli_detail_reaches_capture_and_queue(strict, capsys):
    assert cli.main(["capture",URL,"--captions-only"]) == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply["detail"] == "captions" and reply["item_id"] == "showep00001"
    assert cli.main(["queue","add","https://youtu.be/showep00002","--captions-only","--original-language"]) == 0
    result = json.loads(capsys.readouterr().out)["results"][0]
    row = strict.idx.get_pending(result["pending_id"])
    assert row["detail"] == "captions" and row["long_video_mode"] == "save_captions_original"
    assert cli.main(["capture",URL,"--captions-only","--highlights"]) == 2
    assert cli.main(["capture",URL,"--light","--full"]) == 2
    assert cli.main(["capture","https://example.org","--original-language"]) == 2


def test_explicit_full_and_highlights_are_supported():
    for flags in (["--full"], ["--highlights"], ["--highlights","--original-language"]):
        ns = cli.parser().parse_args(["capture",URL,*flags])
        name,args = cli.friendly_call(ns,server)
        assert name == "uoink_video" and args["detail"] == "full"
        assert bool(args.get("highlights")) == ("--highlights" in flags)
        assert bool(args.get("original_language")) == ("--original-language" in flags)
