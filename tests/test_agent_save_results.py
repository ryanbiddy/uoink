from dataclasses import replace
import sqlite3

import pytest

import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_agent_saves import HN, PAGE, REDDIT, YT, helper, media, offline
from tests.test_hn_extractor import api

NAMES = ("uoink_video", "uoink_url", "uoink_x", "uoink_page", "uoink_reddit_thread", "uoink_note", "uoink_image")
FIELDS = {"ok", "item_id", "title", "shelf", "source_type", "url", "requested_url", "code", "error", "queued", "retryable", "partial"}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("state", ["saved", "failure", "queued"])
def test_registry_save_result(name, state, helper, monkeypatch):
    helper.upsert_yoink({"video_id": "fixture", "slug": "fixture-slug", "topic": "Actual shelf",
                         "corpus_path": "fixture.md", "sidecar_path": "fixture.json",
                         "title": "Fixture", "source_type": "page", "yoinked_at": "2026-01-01"}, content="fixture")
    legacy = {"saved": {"ok": True, **({"slug": "fixture-slug", "folder": "f", "corpus_md": "",
                                       "screenshots": [], "transcript_source": None, "captions_skipped_reason": None}
                                      if name == "uoink_video" else {"video_id": "fixture"})},
              "failure": {"ok": False, "error": "fixture failure", "video_id": "fixture"},
              "queued": {"ok": True, "queued": True, "pending_id": 7, "reason": "capture_busy"}}[state]
    spec = tools.TOOL_REGISTRY[name]
    monkeypatch.setitem(tools.TOOL_REGISTRY, name, replace(spec, handler=lambda _: legacy, rate_limiter=None))
    args = {"url": PAGE} if name not in ("uoink_note", "uoink_image") else {}
    result = tools.call_tool(name, args)
    assert FIELDS <= result.keys()
    assert all(result[key] == value for key, value in legacy.items())
    assert result["item_id"] == ("fixture" if state == "saved" else None)
    assert result["shelf"] == ("Actual shelf" if state == "saved" else None)
    assert result["title"] == ("Fixture" if state == "saved" else None)
    assert result["source_type"] == ("page" if state == "saved" else None)
    assert result["url"] == args.get("url")
    assert result["requested_url"] == args.get("url") and "saved_url" not in result
    assert result["queued"] is (state == "queued")
    assert result["partial"] is False
    assert result["retryable"] is False
    if state == "failure":
        assert result["code"] in tools.SAVE_ERROR_CODES
    else:
        assert result["code"] is None
    if name in tools.OUTPUT_SCHEMAS:
        import jsonschema
        jsonschema.validate(result, tools.OUTPUT_SCHEMAS[name])


@pytest.mark.parametrize("payload,expected", [
    ({"ok": True, "queued": True, "item_id": None}, 4),
    ({"ok": False, "retryable": True, "item_id": None, "error": "busy"}, 4),
    ({"ok": True, "item_id": "x", "video": {"queued": True}}, 0),
    ({"ok": True, "queued": 2}, 0),
    ({"ok": False, "error": "permanent"}, 1),
])
def test_save_exit_status(payload, expected):
    assert cli.emit(payload) == expected


@pytest.mark.parametrize("http_status,code", [(403, "blocked"), (404, "not_found"), (429, "rate_limited")])
def test_url_uses_handler_status(monkeypatch, helper, http_status, code):
    import server
    monkeypatch.setattr(server.Handler, "_handle_extract_any",
                        lambda self, body: self._send_json(http_status, {"ok": False, "error": "fixture"}))
    result = tools.call_tool("uoink_url", {"url": PAGE})
    assert result["code"] == code and result["retryable"] is (http_status == 429)


@pytest.mark.parametrize("options", [{}, {"detail":"light"}, {"detail":"full"}])
def test_video_uses_exception_class(helper, monkeypatch, options):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import server
    from tests.test_agent_saves import YT
    owner = SimpleNamespace(raise_if_unavailable=lambda: None, conflict=None, busy=None, completed_while_waiting=False)
    monkeypatch.setattr(server, "_manual_extraction_ownership", lambda _: nullcontext(owner))
    monkeypatch.setattr(server, "_record_single_extract_job", lambda *a, **kw: None)
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    def timeout(_, *, light=False):
        assert light is (options.get("detail") != "full")
        raise TimeoutError("fixture")
    monkeypatch.setattr(server, "_fetch_metadata", timeout)
    result = tools.call_tool("uoink_video", {"url": YT, **options})
    assert result["code"] == "network" and result["retryable"]


@pytest.mark.parametrize("payload", [{"ok": False}, {"ok": False, "error": None}, {"ok": True}])
def test_video_schema_requires_failure_detail_or_completed_capture(payload):
    import jsonschema
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(payload, tools.OUTPUT_SCHEMAS["uoink_video"])


# A light save reuses an existing complete item without a new upsert. Keep
# the original full re-save check and exercise both ways to make a light save.
@pytest.mark.parametrize("options,resave", [
    ({"detail":"full"}, False), ({"detail":"full"}, True), ({}, False), ({"detail":"light"}, False),
])
def test_generic_index_write_failure_is_a_failed_save(helper, monkeypatch, options, resave):
    import server
    server.page_extractor.add_allowed(helper, "example.test")
    attempts = []
    def metadata(_, *, light=False):
        assert light is (options.get("detail") != "full")
        return {"title": "Fixture clip"}

    monkeypatch.setattr(server, "_fetch_metadata", metadata)
    monkeypatch.setattr(server, "_capture_caption_entries",
                        lambda *a, **kw: ([(0, 4, "Spoken line.")], "manual", None))
    monkeypatch.setattr(server, "_light_comments", lambda *a, **kw: [])
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    request = {"url": PAGE, **options}
    if resave:
        assert tools.call_tool("uoink_url", request)["ok"]

    def locked(*args, **kwargs):
        attempts.append(True)
        raise sqlite3.OperationalError("fixture index is locked")

    monkeypatch.setattr(helper, "upsert_yoink", locked)
    result = tools.call_tool("uoink_url", request)
    assert attempts
    assert result["ok"] is False and result["code"] == "save_failed"
    assert all(result[field] is None for field in ("item_id", "title", "shelf", "source_type"))


def test_video_slug_resolves_saved_row(media):
    short = "https://youtu.be/abcdefghijk"
    result = tools.call_tool("uoink_video", {"url": short})
    assert result["ok"] and result["item_id"] == "abcdefghijk" and "video_id" not in result
    assert result["url"] == YT and result["requested_url"] == short


def test_reddit_reply_keeps_canonical_url(helper, monkeypatch):
    import server
    from tests.test_agent_saves import REDDIT, page_result
    requested = REDDIT.replace("www.", "old.")
    monkeypatch.setattr(server.reddit_extractor, "extract_reddit_thread", lambda *a, **kw: page_result(REDDIT))
    result = tools.call_tool("uoink_reddit_thread", {"url": requested})
    assert result["ok"] and result["url"] == REDDIT and result["requested_url"] == requested
    assert "saved_url" not in result


@pytest.mark.parametrize("name", NAMES)
def test_schema_lists_common_fields(name):
    assert FIELDS <= tools.OUTPUT_SCHEMAS[name]["properties"].keys()


def test_failure_does_not_read_an_earlier_save(monkeypatch):
    monkeypatch.setattr(tools, "_saved_row", lambda *a: pytest.fail("looked up failed save"))
    raw = {"ok": False, "video_id": "old", "title": "Old title", "source_type": "page"}
    result = tools._single_save_result("uoink_url", {"url": PAGE}, raw)
    assert all(result[field] is None for field in ("item_id", "title", "shelf", "source_type"))


@pytest.mark.parametrize("raw", [{}, {"video_id": "never-indexed"}, {"slug": "missing-slug"}])
def test_success_without_a_row_is_a_failure(helper, raw):
    result = tools._single_save_result("uoink_url", {"url": PAGE}, {"ok": True, **raw})
    assert result["ok"] is False and result["code"] == "save_failed" and result["item_id"] is None


def test_deleted_row_is_not_a_completed_save(helper):
    note = tools.call_tool("uoink_note", {"text": "Fixture note"})
    item_id = note["item_id"]
    assert item_id and helper.soft_delete_yoink(item_id)
    result = tools._single_save_result("uoink_note", {}, {"ok": True, "video_id": item_id})
    assert not result["ok"] and result["code"] == "save_failed" and result["item_id"] is None


def test_capture_preserves_handler_url_on_failure(helper, monkeypatch, capsys):
    import json
    import server
    requested = "https://youtu.be/abcdefghijk"
    spec = tools.TOOL_REGISTRY["uoink_video"]
    monkeypatch.setitem(tools.TOOL_REGISTRY, spec.name, replace(spec, handler=lambda _: {
        "ok": False, "url": YT, "error": "Unavailable"}))
    monkeypatch.setattr(cli, "backend", lambda: server)
    assert cli.main(["capture", requested]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["url"] == YT and result["requested_url"] == requested


def test_usage_exit_status():
    assert cli.main(["call", "uoink_note", "--args", "{"]) == 2


def _raise_at_fetch(error):
    def fetch(*args, **kwargs):
        raise error
    return fetch


@pytest.mark.parametrize("name", sorted(tools.SHELF_SAVE_TOOLS))
@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_save_link(name, blank, helper):
    assert tools.call_tool(name, {"url": blank})["code"] == "invalid_url"


@pytest.mark.parametrize("name,args", [
    ("uoink_video", {"url": 17}),
    ("uoink_url", {"url": PAGE, "long_video_mode": "future"}),
    ("uoink_x", {"url": []}),
    ("uoink_page", {"url": PAGE, "follow_links_depth": "bad"}),
    ("uoink_page", {"url": PAGE, "render_mode": "bogus"}),
    ("uoink_reddit_thread", {"url": "bad", "depth_limit": False}),
    ("uoink_note", []), ("uoink_note", {"text": 4}),
    ("uoink_image", {"image_base64": 8}),
])
def test_save_argument_type_and_enum(name, args, helper, monkeypatch):
    # Malformed arguments must stop before the handler.
    spec = tools.TOOL_REGISTRY[name]
    monkeypatch.setitem(tools.TOOL_REGISTRY, name, replace(spec, handler=lambda _: {"ok": False}))
    assert tools.call_tool(name, args)["code"] == "invalid_arguments"


@pytest.mark.parametrize("status,code", [(404, "not_found"), (410, "not_found"), (429, "rate_limited"),
                                          (502, "busy"), (503, "busy"), (504, "busy")])
@pytest.mark.parametrize("name,url", [("uoink_url", PAGE), ("uoink_video", YT),
                                      ("uoink_page", PAGE), ("uoink_reddit_thread", REDDIT)])
def test_extractor_http_failure(name, url, status, code, helper, media, monkeypatch):
    from urllib.error import HTTPError
    import server
    fetch = _raise_at_fetch(HTTPError(url, status, "fixture", {}, None))
    monkeypatch.setattr(server, "_fetch_metadata", fetch)
    monkeypatch.setattr(server.source_subscriptions, "public_http_open", fetch)
    monkeypatch.setattr(server.page_extractor, "host_is_allowed", lambda *_: True)
    result = tools.call_tool(name, {"url": url})
    if name == "uoink_reddit_thread" and status == 429:
        code = "reddit_blocked"  # Reddit's own refusal keeps its code and its advice
    assert result["code"] == code
    assert result["retryable"] is (code in ("busy", "rate_limited"))


@pytest.mark.parametrize("name", ["uoink_page", "uoink_url"])
@pytest.mark.parametrize("status,code", [(429, "rate_limited"), (404, "not_found"), (503, "busy")])
def test_hn_extractor_http_failure(name, status, code, helper, api):
    import page_extractor
    page_extractor.add_allowed(helper, "news.ycombinator.com")
    api.status = status
    assert tools.call_tool(name, {"url": HN})["code"] == code


@pytest.mark.parametrize("name,url", [("uoink_url", PAGE), ("uoink_url", YT), ("uoink_video", YT),
                                      ("uoink_page", PAGE), ("uoink_reddit_thread", REDDIT)])
def test_extractor_network_failure(name, url, helper, media, monkeypatch):
    from urllib.error import URLError
    import server
    error = URLError(ConnectionRefusedError("fixture"))
    monkeypatch.setattr(server, "_fetch_metadata", _raise_at_fetch(error))
    monkeypatch.setattr(server.source_subscriptions, "public_http_open", _raise_at_fetch(error))
    monkeypatch.setattr(server.page_extractor, "host_is_allowed", lambda *_: True)
    result = tools.call_tool(name, {"url": url})
    assert result["code"] == "network" and result["retryable"]


def test_hn_network_failure(helper, monkeypatch):
    import hn_extractor
    import page_extractor
    page_extractor.add_allowed(helper, "news.ycombinator.com")
    monkeypatch.setattr(hn_extractor.source_subscriptions, "public_http_open", _raise_at_fetch(TimeoutError()))
    assert tools.call_tool("uoink_url", {"url": HN})["code"] == "network"


@pytest.mark.parametrize("phase,code", [("download", "network"), ("screenshots", "failed")])
def test_video_timed_out_phase(phase, code, helper, media, monkeypatch):
    import subprocess
    import server
    def extract(*args, **kwargs):
        try:
            raise subprocess.TimeoutExpired("fixture", 5)
        except subprocess.TimeoutExpired as exc:
            raise server.ExtractionPhaseError(phase, "fixture") from exc
    monkeypatch.setattr(server, "_run_extraction", extract)
    assert tools.call_tool("uoink_video", {"url": YT})["code"] == code


def test_unclassified_url_error(helper, media, monkeypatch):
    from urllib.error import URLError
    import server
    monkeypatch.setattr(server, "_fetch_metadata", _raise_at_fetch(URLError("HTTP 429 timeout")))
    assert tools.call_tool("uoink_video", {"url": YT})["code"] == "failed"


@pytest.mark.parametrize("code", ["page_redirect", "host_not_allowed", "disabled"])
def test_specific_save_refusal_survives_status(helper, monkeypatch, code):
    import server
    def refuse(self, body):
        return self._send_json(403, {"ok": False, "code": code, "error": "fixture"})
    monkeypatch.setattr(server.Handler, "_handle_extract_any", refuse)
    assert tools.call_tool("uoink_url", {"url": PAGE})["code"] == code


def test_service_error_keeps_upstream_status(helper, media, monkeypatch):
    import server
    server.page_extractor.add_allowed(helper, "example.test")
    error = server.source_subscriptions.ServiceError("fetch_failed", "fixture", http_status=502)
    monkeypatch.setattr(server, "_fetch_metadata", _raise_at_fetch(error))
    assert tools.call_tool("uoink_url", {"url": PAGE})["code"] == "busy"


def test_unreachable_network_errno(media, monkeypatch):
    import errno
    import server
    from urllib.error import URLError
    error = URLError(OSError(errno.ENETUNREACH, "fixture"))
    monkeypatch.setattr(server, "_fetch_metadata", _raise_at_fetch(error))
    assert tools.call_tool("uoink_video", {"url": YT})["code"] == "network"


def test_saved_item_stays_ok_when_reading_it_back_fails(helper, monkeypatch):
    # The handler saved the item; a busy library on the read-back is not a failed save.
    def busy(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(tools, "_saved_row", busy)
    result = tools._single_save_result("uoink_note", {}, {"ok": True, "video_id": "note_fixture", "title": "Harbor"})
    assert result["ok"] is True and result["code"] is None
    assert result["item_id"] == "note_fixture" and result["title"] == "Harbor"


def test_queued_save_keeps_its_title():
    result = tools._single_save_result("uoink_url", {"url": YT}, {"ok": True, "queued": True, "title": "Live fixture"})
    assert result["queued"] is True and result["item_id"] is None and result["title"] == "Live fixture"


@pytest.mark.parametrize("check,code", [("_is_youtube_rate_limit", "rate_limited"), ("_is_youtube_bot_check", "bot_check")])
def test_ytdlp_refusals_keep_their_codes(monkeypatch, check, code):
    import subprocess
    import server
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(server, "_is_youtube_rate_limit", lambda exc: check == "_is_youtube_rate_limit")
    monkeypatch.setattr(server, "_is_youtube_bot_check", lambda exc: check == "_is_youtube_bot_check")
    result = tools._save_exception("fixture", subprocess.CalledProcessError(1, ["yt-dlp"]))
    assert result["code"] == code


def test_save_phase_failure_is_save_failed(monkeypatch):
    import server
    monkeypatch.setattr(tools, "_backend", server)
    assert tools._save_exception("fixture", RuntimeError("disk"), phase="save")["code"] == "save_failed"
