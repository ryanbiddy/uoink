from dataclasses import replace

import pytest

import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_agent_saves import PAGE, helper, offline

NAMES = ("uoink_video", "uoink_url", "uoink_x", "uoink_page", "uoink_reddit_thread", "uoink_note", "uoink_image")
FIELDS = {"ok", "item_id", "title", "shelf", "source_type", "url", "code", "error", "queued", "retryable"}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("state", ["saved", "failure", "queued"])
def test_registry_save_result(name, state, helper, monkeypatch):
    helper.upsert_yoink({"video_id": "fixture", "slug": "fixture-slug", "topic": "Actual shelf",
                         "corpus_path": "fixture.md", "sidecar_path": "fixture.json",
                         "title": "Fixture", "source_type": "page", "yoinked_at": "2026-01-01"}, content="fixture")
    legacy = {"saved": {"ok": True, **({"slug": "fixture-slug", "folder": "f", "corpus_md": "",
                                       "screenshots": [], "transcript_source": None, "captions_skipped_reason": None}
                                      if name == "uoink_video" else {"video_id": "fixture"})},
              "failure": {"ok": False, "error": "fixture failure"},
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
    assert result["queued"] is (state == "queued")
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


def test_video_uses_exception_class(helper, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import server
    from tests.test_agent_saves import YT
    owner = SimpleNamespace(raise_if_unavailable=lambda: None, conflict=None, busy=None, completed_while_waiting=False)
    monkeypatch.setattr(server, "_manual_extraction_ownership", lambda _: nullcontext(owner))
    monkeypatch.setattr(server, "_record_single_extract_job", lambda *a, **kw: None)
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    def timeout(_):
        raise TimeoutError("fixture")
    monkeypatch.setattr(server, "_fetch_metadata", timeout)
    result = tools.call_tool("uoink_video", {"url": YT})
    assert result["code"] == "network" and result["retryable"]


@pytest.mark.parametrize("payload", [{"ok": False}, {"ok": False, "error": None}, {"ok": True}])
def test_video_schema_requires_failure_detail_or_completed_capture(payload):
    import jsonschema
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(payload, tools.OUTPUT_SCHEMAS["uoink_video"])


def test_usage_exit_status():
    assert cli.main(["call", "uoink_note", "--args", "{"]) == 2
