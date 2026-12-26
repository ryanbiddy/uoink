"""A newer CLI must keep its read limits when talking to an older helper."""
from types import SimpleNamespace

import pytest

import uoink_agent_runtime as runtime
from uoink_core.local_search import LocalSearch


@pytest.mark.parametrize("tool", ["search_library", "search_uoinks", "search_clips"])
def test_old_helper_cannot_return_unfiltered_sponsor_results(monkeypatch, tmp_path, tool):
    monkeypatch.setattr(LocalSearch, "settings_at", staticmethod(lambda path: {"enabled": True}))
    reply = {"ok": True, "search_mode": "hybrid", "results": ["ad copy"]}
    backend = SimpleNamespace(DATA_ROOT=tmp_path, _call_http_registry_tool=lambda *a, **kw: {"ok":True,"result":reply})
    fresh = lambda: {"ok": True, "skip_sponsors": True, "results": ["kept"]}
    run = lambda args: runtime.dispatch_search(tool, args, backend, fresh, running=lambda: True)
    assert run({"query":"text"})["results"] == ["ad copy"]
    filtered = run({"query":"text", "skip_sponsors":True})
    assert filtered["results"] == ["kept"] and filtered["search_mode"] == "keyword"
    reply.update(skip_sponsors=True, results=["fresh"])
    assert run({"query":"text", "skip_sponsors":True})["results"] == ["fresh"]


def test_old_helper_cannot_bypass_the_whole_read_warning():
    item = {"combined_md_text": "long" * 18000, "per_video": [{"ok": True, "folder": "private-path"}]}
    job = {"id": "a" * 32, "state":"done", "result":item, "session_folder":"private-path"}
    result = {"ok": True, "job":job, "helper_recovery":{"available":True}}
    backend = SimpleNamespace(_jobs={}, _call_http_registry_tool=lambda *a, **kw: {"ok":True,"result":result})
    def run(**extra):
        return runtime.call_tool("get_job_status", {"job_id":job["id"], **extra}, backend, running=lambda: True)
    answer = run()
    assert answer["ok"] and answer["job"]["state"] == "done" and answer["helper_recovery"]["available"]
    assert answer["job"]["result"]["corpus_refusal"]["code"] == "full_required"
    assert "private-path" not in str(answer)
    assert run(full=True)["job"]["result"] == item
    assert run(full=1)["code"] == "invalid_arguments"


@pytest.mark.parametrize(("tool", "field", "key"), [
    ("search_library", "hits", "item_id"),
    ("search_uoinks", "results", "video_id"),
    ("search_clips", "results", "video_id"),
])
def test_old_semantic_search_keeps_rank_and_marks_missing_facts_unknown(monkeypatch, tmp_path, tool, field, key):
    monkeypatch.setattr(LocalSearch, "settings_at", staticmethod(lambda path: {"enabled": True}))
    previous = {key: "legacy", "score": 0.9, "title": "Best match"}
    current = {key: "known", "score": 0.7, "completeness": "partial", "missing": ["transcript"]}
    result = {"ok": True, "search_mode": "hybrid", field: [previous, current]}
    backend = SimpleNamespace(DATA_ROOT=tmp_path, _call_http_registry_tool=lambda *a, **kw: {"ok": True, "result": result})
    reply = runtime.dispatch_search(tool, {"query": "match"}, backend, lambda: pytest.fail("reranked"),
                                    running=lambda: True)
    assert reply["search_mode"] == "hybrid"
    assert reply[field] == [{**previous, "completeness": "unknown", "missing": []}, current]
    assert "completeness" not in previous


def test_oversize_playlist_explains_failed_rows_without_paths_credentials_or_raw_details():
    import server

    row = {"ok": False, "index": 17, "status": "failed", "error_phase": "transcript",
           "error": "Caption download failed " + r"C:\Users\private\words.srt" +
                    " https://example.invalid/?token=hidden-value\n" + "x" * 900,
           "error_detail": "unfiltered diagnostics"}
    result = {"combined_md_text": "x" * 65000, "per_video": [row]}
    payload = {"ok": True, "job": {"id": "a" * 32, "kind": "playlist", "result": result}}
    backend = SimpleNamespace(_jobs={}, _sanitize_error=server._sanitize_error,
                              _call_http_registry_tool=lambda *a, **kw: {"ok": True, "result": payload})
    reply = runtime.call_tool("get_job_status", {"job_id": "a" * 32}, backend, running=lambda: True)
    brief, = reply["job"]["result"]["per_video"]
    assert brief["error"].startswith("Caption download failed") and len(brief["error"]) <= 200
    assert brief["error_phase"] == "transcript" and brief["index"] == 17 and not brief["ok"]
    for hidden in ("hidden-value", "private", "words.srt", "unfiltered diagnostics", "\n"):
        assert hidden not in str(brief)
    assert "words.srt" in row["error"]


def _closed_320_schema(name, added):
    """3.20's /tools route rejected new fields before calling the tool."""
    schema = runtime.registry.TOOL_REGISTRY[name].input_schema
    assert schema["additionalProperties"] is False and added in schema["properties"]
    return {**schema, "properties": {k: v for k, v in schema["properties"].items() if k != added}}


@pytest.mark.parametrize("full", [True, False])
def test_remote_job_with_strict_320_http_validation(full):
    import openapi_bridge

    schema = _closed_320_schema("get_job_status", "full")
    job_id = "c" * 32
    words = "Sailing " * 9000
    result = {"combined_md_text": words, "video_id": "reel0000006"}
    job = {"id": job_id, "kind": "single", "state": "completed", "result": result}
    calls = []

    def http(name, body):
        assert name == "get_job_status"
        calls.append(body.copy())
        error = openapi_bridge.validate_arguments(body, schema)
        if error:
            return {"ok": False, "status": 400, "error": error}
        return {"ok": True, "result": {"ok": True, "job": job}}

    backend = SimpleNamespace(_jobs={}, _call_http_registry_tool=http)
    args = {"job_id": job_id, "full": full}
    reply = runtime.call_tool("get_job_status", args, backend, running=lambda: True)
    assert reply["ok"] and reply["job"]["state"] == "completed"
    saved = reply["job"]["result"]
    if full:
        assert saved["combined_md_text"] == words
    else:
        assert saved["corpus_refusal"]["code"] == "full_required"
        assert saved["video_id"] == result["video_id"]
        assert "Sailing" not in str(reply)
    assert args == {"job_id": job_id, "full": full}
    assert calls == ([args] if full else []) + [{"job_id": job_id}]


@pytest.mark.parametrize("name,status,error,attempts", [
    ("get_job_status", 400, "unexpected field: full", 2),
    ("get_job_status", 400, "unexpected field: other", 1),
    ("get_job_status", 403, "unexpected field: full", 1),
    ("get_job_status", 500, "unexpected field: full", 1),
    ("cancel_job", 400, "unexpected field: full", 1),
])
def test_only_the_specific_read_schema_error_can_retry_once(name, status, error, attempts):
    calls = []
    failure = {"ok": False, "status": status, "error": error}

    def http(tool, body):
        calls.append((tool, body.copy()))
        return failure

    original = {"job_id": "d" * 32, "full": True, "other": 7}
    backend = SimpleNamespace(_jobs={}, _call_http_registry_tool=http)
    assert runtime.call_tool(name, original.copy(), backend, running=lambda: True) == failure
    assert len(calls) == attempts
    assert calls[0] == (name, original)
    if attempts == 2:
        assert calls[1] == (name, {"job_id": original["job_id"], "other": 7})


def test_current_helper_honors_explicit_full_once_and_invalid_values_stay_local():
    calls = []
    job = {"id": "b" * 32, "result": {"combined_md_text": "a" * 60000}}

    def http(name, body):
        calls.append((name, body.copy()))
        return {"ok": True, "result": {"ok": True, "job": job}}

    backend = SimpleNamespace(_jobs={}, _call_http_registry_tool=http)
    args = {"job_id": job["id"], "full": True}
    assert runtime.call_tool("get_job_status", args, backend, running=lambda: True)["job"] == job
    for bad in ("false", 1, 0, None):
        reply = runtime.call_tool("get_job_status", {**args, "full": bad}, backend, running=lambda: True)
        assert not reply["ok"] and reply["code"] == "invalid_arguments"
    assert calls == [("get_job_status", args)]


@pytest.mark.parametrize("name,field", [
    ("search_library", "hits"), ("search_uoinks", "results"), ("search_clips", "results"),
])
def test_explicit_false_preserves_old_helper_search_ranking(monkeypatch, tmp_path, name, field):
    import openapi_bridge

    monkeypatch.setattr(LocalSearch, "settings_at", staticmethod(lambda path: {"enabled": True}))
    schema = _closed_320_schema(name, "skip_sponsors")
    sent = []

    def http(tool, body, *, timeout):
        sent.append(body.copy())
        error = openapi_bridge.validate_arguments(body, schema)
        if error:
            return {"ok": False, "status": 400, "error": error}
        return {"ok": True, "result": {"ok": True, "search_mode": "hybrid", field: [{"score": 0.82}]}}

    backend = SimpleNamespace(DATA_ROOT=tmp_path, _call_http_registry_tool=http)
    args = {"query": "tidal", "skip_sponsors": False}
    reply = runtime.dispatch_search(name, args, backend, lambda: pytest.fail("lost ranking"), running=lambda: True)
    assert args["skip_sponsors"] is False and sent == [{"query": "tidal"}]
    assert reply["search_mode"] == "hybrid"
    assert reply[field] == [{"score": 0.82, "completeness": "unknown", "missing": []}]
