"""Single saves through the registry and the friendly capture route, offline."""
from contextlib import nullcontext
from dataclasses import replace
import json
import sqlite3
from types import SimpleNamespace
import socket

import pytest

import server
import shelf_router
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_shelf_hand_set import helper, page_result


X = "https://x.com/synthetic/status/1900000000000020001"
REDDIT = "https://www.reddit.com/r/synthetic/comments/a123/fixture/"
HN = "https://news.ycombinator.com/item?id=901"
PAGE = "https://example.test/story"
YT = "https://www.youtube.com/watch?v=abcdefghijk"
SHELF_TOOLS = ("uoink_x", "uoink_url", "uoink_video", "uoink_page", "uoink_reddit_thread")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("DNS access"))
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("network access"))
    monkeypatch.setattr(tools, "_backend", server)
    for name in SHELF_TOOLS:
        spec = tools.TOOL_REGISTRY[name]
        monkeypatch.setitem(tools.TOOL_REGISTRY, name, replace(spec, rate_limiter=None))


@pytest.mark.parametrize("name", SHELF_TOOLS)
def test_optional_shelf_schema(name):
    schema = tools.client_input_schema(tools.TOOL_REGISTRY[name].input_schema, name)
    assert schema["properties"]["shelf"]["type"] == "string"
    assert "shelf" not in schema["required"]


@pytest.mark.parametrize("name,url", [
    ("uoink_x", X), ("uoink_url", HN), ("uoink_reddit_thread", REDDIT), ("uoink_page", PAGE),
    ("capture", X), ("capture", REDDIT), ("capture", HN), ("capture", PAGE),
])
def test_named_shelf_on_save_and_recapture(helper, monkeypatch, name, url):
    if url == HN:
        server.page_extractor.add_allowed(helper, "news.ycombinator.com")
    monkeypatch.setattr(server.x_extractor, "extract_x_thread", lambda u, **kw: page_result(u))
    monkeypatch.setattr(server.reddit_extractor, "extract_reddit_thread", lambda u, **kw: page_result(u))
    monkeypatch.setattr(server.hn_extractor, "extract_hn_thread", lambda u: page_result(u))
    monkeypatch.setattr(server.page_extractor, "extract_page", lambda idx, u, **kw: page_result(u))
    for shelf in ("Research", "Clocks"):
        tool, args = (cli.friendly_call(cli.parser().parse_args(["capture", url, "--shelf", shelf]), server)
                      if name == "capture" else (name, {"url": url, "shelf": shelf}))
        if name == "capture":
            assert tool == {X: "uoink_url", REDDIT: "uoink_reddit_thread", HN: "uoink_page", PAGE: "uoink_page"}[url]
        result = tools.call_tool(tool, args)
        assert result["ok"], result
        assert helper.get_yoink(result["video_id"])["topic"] == shelf
        assert helper.shelf_hand_seq(result["video_id"]) > 0


@pytest.mark.parametrize("name", SHELF_TOOLS)
def test_bad_shelf_precedes_extraction(name, helper, monkeypatch):
    spec = tools.TOOL_REGISTRY[name]
    monkeypatch.setitem(tools.TOOL_REGISTRY, name, replace(spec, handler=lambda _: pytest.fail("extractor ran")))
    assert tools.call_tool(name, {"url": PAGE, "shelf": "CON"})["code"] == "invalid_shelf"


@pytest.mark.parametrize("options", [{}, {"detail": "full"}, {"detail": "light"}])
def test_generic_url_can_replace_a_hand_shelf(helper, monkeypatch, options):
    server.page_extractor.add_allowed(helper, "example.test")
    monkeypatch.setattr(server, "_fetch_metadata", lambda *a, **kw: {"title": "Fixture clip"})
    monkeypatch.setattr(server, "_capture_caption_entries", lambda *a, **kw: ([], None, None))
    monkeypatch.setattr(server, "_read_settings", lambda: {"asr_fallback_enabled": False})
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    first = tools.call_tool("uoink_url", {"url": PAGE, "shelf": "First", **options})
    assert first["ok"] and first["shelf"] == "First"
    assert helper.shelf_hand_seq(first["item_id"]) > 0
    server._reshelve([(first["item_id"], "Moved")])
    again = tools.call_tool("uoink_url", {"url": PAGE, "shelf": "Last", **options})
    assert again["item_id"] == first["item_id"] and again["shelf"] == "Last"


def test_bad_capture_shelf_is_a_usage_error_before_backend(monkeypatch, capsys):
    monkeypatch.setattr(cli, "backend", lambda: pytest.fail("loaded backend"))
    for invalid in ("", "CON"):
        assert cli.main(["capture", PAGE, "--shelf", invalid]) == 2
        output = capsys.readouterr()
        assert output.out == "" and "shelf" in output.err


@pytest.fixture
def media(helper, monkeypatch):
    owner = SimpleNamespace(ok=True, raise_if_unavailable=lambda: None, conflict=None, busy=None,
                            completed_while_waiting=False, reused=None)
    monkeypatch.setattr(server, "_manual_extraction_ownership", lambda url: nullcontext(owner))
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    monkeypatch.setattr(server, "_fetch_metadata", lambda url, **kw: {"id": "abcdefghijk", "title": "Clip"})
    monkeypatch.setattr(server, "_record_single_extract_job", lambda *a, **kw: None)

    def save(url, interval, folder, *, topic, metadata, **kw):
        helper.upsert_yoink({"video_id": metadata["id"], "slug": folder.name, "topic": topic, "title": "Clip",
                             "source_type": "video", "metadata_json": json.dumps({"url": url}),
                             "yoinked_at": "2026-01-01", "corpus_path": str(folder/"clip.md"),
                             "sidecar_path": str(folder/"clip.json")}, content="Offline video fixture")
        return {"ok": True, "title": "Clip", "folder": str(folder), "video_slug": folder.name, "screenshot_count": 0}
    monkeypatch.setattr(server, "_run_extraction", save)
    return owner


@pytest.mark.parametrize("url", [YT, "https://www.youtube.com/shorts/abcdefghijk", X])
def test_media_capture_named_shelf(media, helper, monkeypatch, url, capsys):
    def extract(u, **kw):
        return {**page_result(u), "metadata": {"has_video": True}}
    monkeypatch.setattr(server.x_extractor, "extract_x_thread", extract)
    monkeypatch.setattr(cli, "backend", lambda: server)
    assert cli.main(["capture", url, "--shelf", "Harbor"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["item_id"] == "abcdefghijk" and result["requested_url"] == url
    assert result["url"] == (X if url == X else YT)
    assert "saved_url" not in result
    assert helper.get_yoink(result["item_id"])["topic"] == result["shelf"] == "Harbor"
    if url == X:
        assert helper.get_yoink(result["x_text"]["video_id"])["topic"] == "Harbor"


def test_completed_while_waiting_moves_saved_video(helper, media):
    first = tools.call_tool("uoink_video", {"url": YT, "shelf": "First"})
    assert first["shelf"] == "First"
    media.completed_while_waiting = True
    media.reused = {"ok": True, "folder": first["folder"]}
    again = tools.call_tool("uoink_video", {"url": YT, "shelf": "Second"})
    assert again["item_id"] == first["item_id"]
    assert again["shelf"] == helper.get_yoink(first["item_id"])["topic"] == "Second"
    assert shelf_router.hint_entry(server.DATA_ROOT, YT) is None


def test_completed_while_waiting_uses_the_existing_shelf_spelling(helper, media, monkeypatch):
    first = tools.call_tool("uoink_video", {"url": YT, "shelf": "First"})
    monkeypatch.setattr(server, "_known_shelves", lambda: ["Research", "First"])
    media.completed_while_waiting = True
    media.already_captured = first["item_id"]
    media.reused = {"ok": True, "video_id": first["item_id"], "folder": first["folder"]}
    again = tools.call_tool("uoink_url", {"url": YT, "shelf": "research"})
    assert again["shelf"] == helper.get_yoink(first["item_id"])["topic"] == "Research"


def test_failed_x_save_does_not_place_a_later_save(helper, monkeypatch):
    monkeypatch.setattr(server.x_extractor, "extract_x_thread", lambda u: {"ok": False, "error": "Fixture"})
    assert not tools.call_tool("uoink_x", {"url": X, "shelf": "Research"})["ok"]
    monkeypatch.setattr(server.x_extractor, "extract_x_thread", page_result)
    saved = tools.call_tool("uoink_x", {"url": X})
    assert saved["ok"] and saved["shelf"] != "Research"
    assert helper.shelf_hand_seq(saved["item_id"]) == 0


@pytest.mark.parametrize("state", ["old", "import", "pending", "superseded"])
def test_unshelved_save_leaves_hints_it_did_not_write(helper, monkeypatch, state):
    # A hint that was already there may belong to another capture still running.
    from concurrent.futures import ThreadPoolExecutor

    root = helper._path.parent
    monkeypatch.setattr(server, "DATA_ROOT", root)
    shelf_router.remember_hints(root, [(X, "First")], by_hand=state != "import")
    if state == "pending":
        helper.enqueue_pending_once(X, 30, "2027-01-01", "full")

    def fail(url):
        if state == "superseded":
            with ThreadPoolExecutor(1) as pool:
                pool.submit(shelf_router.remember_hints, root, [(url, "Newer")], by_hand=True).result()
        return {"ok": False, "error": "Fixture"}

    monkeypatch.setattr(server.x_extractor, "extract_x_thread", fail)
    assert not tools.call_tool("uoink_x", {"url": X})["ok"]
    assert shelf_router.hint_for(root, X) == {"old": "First", "import": "First", "pending": "First",
                                              "superseded": "Newer"}[state]


@pytest.mark.parametrize("placed", [False, True])
def test_page_query_does_not_inherit_another_shelf(helper, monkeypatch, placed):
    one, two = ("https://example.test/article?id=" + n for n in ("1", "2"))
    monkeypatch.setattr(server.page_extractor, "extract_page", lambda idx, url, **kw: page_result(url))
    original = tools.call_tool("uoink_page", {"url": two})
    expected = original["shelf"]
    if placed:
        expected = "Cooking"
        assert server._reshelve([(original["item_id"], expected)])["moved"] == 1
    assert tools.call_tool("uoink_page", {"url": one, "shelf": "Research"})["shelf"] == "Research"
    saved = tools.call_tool("uoink_page", {"url": two})
    assert saved["shelf"] == expected
    assert helper.shelf_hand_seq(saved["item_id"]) == int(placed)


@pytest.mark.parametrize("write_ok", [True, False])
def test_hn_comment_does_not_leave_a_hint_on_the_story(helper, monkeypatch, write_ok):
    server.page_extractor.add_allowed(helper, "news.ycombinator.com")
    story = HN + "1"
    monkeypatch.setattr(server.hn_extractor, "extract_hn_thread", lambda _: page_result(story))
    if not write_ok:
        monkeypatch.setattr(server.page_extractor, "persist_page_yoink", lambda *a, **kw: None)
    result = tools.call_tool("uoink_page", {"url": HN, "shelf": "Research"})
    assert result["ok"] is write_ok
    assert shelf_router.hint_entry(server.DATA_ROOT, story) is None
    assert shelf_router.hint_entry(server.DATA_ROOT, HN) is None


def test_generic_call_x_and_capture_with_video_waiting(helper, media, monkeypatch, capsys):
    monkeypatch.setattr(server, "DATA_ROOT", helper._path.parent)
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(server.x_extractor, "extract_x_thread",
                        lambda url, **kw: {**page_result(url), "metadata": {"has_video": True}})
    assert cli.main(["call", "uoink_x", "url="+X, "shelf=Research"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert helper.get_yoink(first["item_id"])["topic"] == first["shelf"] == "Research"
    media.busy = "A fixture capture owns the slot."
    assert cli.main(["capture", X, "--shelf", "Harbor"]) == 0
    text = json.loads(capsys.readouterr().out)
    assert text["item_id"] == first["item_id"] and text["shelf"] == "Harbor"
    assert text["queued"] is False and text["video"]["queued"] is True
    assert helper.get_pending(text["video"]["pending_id"])["status"] == "pending"
    assert shelf_router.hint_entry(server.DATA_ROOT, X) == {"shelf": "Harbor", "by_hand": True}


def test_cancelling_a_queued_save_retires_the_shelf(helper, media, monkeypatch):
    monkeypatch.setattr(server, "DATA_ROOT", helper._path.parent)
    media.busy = "Another save is running"
    queued = tools.call_tool("uoink_video", {"url": YT, "shelf": "Research"})
    handler = object.__new__(server.Handler)
    handler._send_json = lambda status, payload: (status, payload)
    server.Handler._handle_queue_cancel(handler, {"pending_id": queued["pending_id"]})
    assert helper.get_pending(queued["pending_id"])["status"] == "cancelled"
    assert shelf_router.hint_entry(server.DATA_ROOT, YT) is None


def test_pending_hints_count_toward_the_cap(helper, monkeypatch):
    root = helper._path.parent
    monkeypatch.setattr(shelf_router, "HINT_CAP", 1)
    shelf_router.remember_hints(root, [(YT, "First")], by_hand=True)
    helper.enqueue_pending_once(YT, 30, "2027-01-01", "full")
    shelf_router.remember_hints(root, [(PAGE, "Second")], by_hand=True)
    assert shelf_router.hint_for(root, YT) == "First"
    assert len(json.loads(shelf_router.hints_path(root).read_text())["hints"]) == 1


@pytest.mark.parametrize("tool", SHELF_TOOLS)
def test_full_hint_file_refuses_a_new_shelf_before_capture(helper, monkeypatch, tool):
    root = helper._path.parent
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(shelf_router, "HINT_CAP", 1)
    shelf_router.remember_hints(root, [(YT, "First")], by_hand=True)
    helper.enqueue_pending_once(YT, 30, "2027-01-01", "full")
    spec = tools.TOOL_REGISTRY[tool]
    monkeypatch.setitem(tools.TOOL_REGISTRY, tool, replace(spec, handler=lambda _: pytest.fail("capture started")))
    saved = tools.call_tool(tool, {"url": X, "shelf": "Second"})
    assert saved["code"] == "busy" and saved["retryable"] and not saved["queued"]
    assert [row["url"] for row in helper.list_pending()] == [YT]
    assert shelf_router.hint_for(root, YT) == "First"


@pytest.mark.parametrize("error", [sqlite3.OperationalError, OSError])
def test_pending_shelf_keys_tolerates_read_errors(helper, monkeypatch, error):
    def unavailable(*args, **kwargs):
        raise error("fixture unavailable")
    root = helper._path.parent
    shelf_router.remember_hints(root, [(YT, "First")], by_hand=True)
    monkeypatch.setattr(sqlite3, "connect", unavailable)
    assert shelf_router._pending_shelf_keys(root) is None
    # The queue cannot be read, so a hand choice that may still be waiting is kept.
    assert shelf_router.forget_hints(root, [YT], finished_only=True) == 0
    assert shelf_router.hint_for(root, YT) == "First"


def test_shelf_survives_busy_queue(helper, monkeypatch, media):
    monkeypatch.setattr(server, "DATA_ROOT", helper._path.parent)
    media.busy = "Another save is running"
    result = tools.call_tool("uoink_video", {"url": YT, "shelf": "Research"})
    assert result["queued"]
    pending = helper.get_pending(result["pending_id"])
    assert server._route_topic({}, url=pending["url"]) == "Research"
    assert shelf_router.hint_entry(server.DATA_ROOT, pending["url"])["by_hand"]
    # A helper may remain closed longer than the ordinary hint lifetime.
    now = shelf_router.time.time()
    monkeypatch.setattr(shelf_router.time, "time", lambda: now + shelf_router.HINT_TTL_SECONDS + 1)
    monkeypatch.setattr(shelf_router, "HINT_CAP", 1)
    shelf_router.remember_hints(server.DATA_ROOT, [(PAGE, "Other")])
    media.busy = None
    assert server._retry_pending_one()
    assert helper.get_pending(result["pending_id"])["status"] == "succeeded"
    assert helper.get_yoink("abcdefghijk")["topic"] == "Research"
    assert helper.shelf_hand_seq("abcdefghijk") > 0
    assert shelf_router.url_key(YT) not in json.loads(shelf_router.hints_path(server.DATA_ROOT).read_text())["hints"]
