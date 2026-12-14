"""A newer CLI must keep its read limits when talking to an older helper."""
from types import SimpleNamespace

import pytest

import uoink_agent_runtime as runtime
from uoink_core.local_search import LocalSearch


@pytest.mark.parametrize("tool", ["search_library", "search_uoinks", "search_clips"])
def test_old_helper_cannot_return_unfiltered_sponsor_results(monkeypatch, tmp_path, tool):
    monkeypatch.setattr(LocalSearch, "enabled_at", staticmethod(lambda path: True))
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
    monkeypatch.setattr(LocalSearch, "enabled_at", staticmethod(lambda path: True))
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
