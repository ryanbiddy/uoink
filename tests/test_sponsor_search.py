"""Opt-in sponsor filtering from the dashboard, Python and MCP search clients."""
import asyncio
import json

import pytest

import library_resources
import server
import uoink_mcp
import uoink_mcp_tools as tools
from test_shelf_audit import library, save
from test_local_search import FakeModel, install, ready, tiny_files
from uoink_core import sponsor_reads


TOOLS = ("search_library", "search_uoinks", "search_clips")


def seed(library, vid, *, clean="Orbital science.", ad="Voucher orbital.", tag=True):
    _, _, idx = library
    corpus, sidecar = save(library, vid, metadata={"has_transcript_words": True,
                                                 "url": "https://example.test/watch"})
    lines = [{"start": 1, "end": 9, "text": ad},
             {"start": 9, "end": 12, "text": clean,
              "source_deep_link": "https://example.test/watch#t=9"}]
    sidecar.write_text(json.dumps({"video_id": vid, "transcript": lines}), encoding="utf-8")
    text = ad + " " + clean
    corpus.write_text(text, encoding="utf-8")
    idx.upsert_yoink(idx.get_yoink(vid), content=text)
    idx.insert_citations(vid, [{"kind": "transcript_chunk", "seq": 0,
                                "timestamp_start": 1, "timestamp_end": 12, "text": text}])
    if tag:
        assert sponsor_reads.dispatch("add", {"item_id": vid, "start": 1, "end": 9}, idx=idx)["ok"]
    return sidecar


@pytest.fixture
def saved(library, monkeypatch):
    root, output, idx = library
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "_get_existing_index", lambda **kwargs: idx)
    monkeypatch.setattr(server, "_check_memory_search_rate_limit", lambda: True)
    monkeypatch.setattr(server, "_read_settings", lambda: {})
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", output)
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(idx, "get_pins", lambda vid: [{"seconds": 3, "lines": [{"text": "Voucher"}]}])
    seed(library, "alpha", clean="Weather.", ad="Voucher orbital orbital orbital.")
    seed(library, "beta")
    return idx


def memory(params, status=200):
    handler = server.Handler.__new__(server.Handler)
    handler.path = "/memory/search?" + params
    replies = []
    handler._send_json = lambda code, body: replies.append((code, body))
    handler._handle_memory_search()
    (code, body), = replies
    assert code == status, body
    return body


@pytest.mark.parametrize("name", TOOLS)
def test_schema_python_and_registry(saved, name):
    schema = tools.TOOL_REGISTRY[name].input_schema["properties"]["skip_sponsors"]
    assert schema["type"] == "boolean" and schema["default"] is False
    if name == "search_library":
        assert library_resources.TOOL_SCHEMAS[name]["properties"]["skip_sponsors"] == schema
    fn = getattr(uoink_mcp, name)
    args = dict(query="orbital", mode="keyword", limit=1)
    collection = "hits" if name == "search_library" else "results"
    assert "Voucher" in str(fn(**args)[collection])
    assert "skip_sponsors" not in fn(**args, skip_sponsors=False)
    reply = fn(**args, skip_sponsors=True)
    assert reply["ok"], reply
    assert reply["skip_sponsors"] and reply["excluded_cues"] == 2
    assert reply["excluded_seconds"] == 16 and reply["skipped_items"] == 0
    assert reply["candidates_checked"] == 2 and not reply["candidates_truncated"]
    assert "Voucher" not in str(reply)
    hit, = reply[collection]
    assert hit["source_id"] == "beta" and hit["passage_id"] == "cue:beta:1"
    assert hit["passage_verified"] and hit["passage"]["text"] == "Orbital science."
    assert hit["timestamp_seconds"] == 9 and hit["span"]["end"] == 12
    assert hit["completeness"] == "complete" and hit["missing"] == []
    if name != "search_uoinks":
        assert hit["deep_link"] == "https://example.test/watch#t=9"
    if name == "search_library":
        assert hit["uris"]["excerpt"] is None and hit["preview"]["text"] == "Orbital science."
    assert not fn("Voucher", mode="keyword", skip_sponsors=True)[collection]
    assert not tools.call_tool(name, dict(args, skip_sponsors="false"))["ok"]


@pytest.mark.parametrize("name", TOOLS)
def test_a_late_helper_does_not_lose_the_sponsor_filter(saved, monkeypatch, name):
    import uoink_agent_runtime
    from uoink_core.local_search import LocalSearch

    def late(*args, **kwargs):
        raise TimeoutError()
    monkeypatch.setattr(LocalSearch, "settings_at", staticmethod(lambda root: {"enabled": True}))
    monkeypatch.setattr(server, "_call_http_registry_tool", late)
    reply = uoink_agent_runtime.call_tool(name, dict(query="orbital", limit=1, skip_sponsors=True), server,
                                          running=lambda: True)
    assert reply["ok"] and reply["skip_sponsors"] and reply["search_mode"] == "keyword"
    hit, = reply["hits" if name == "search_library" else "results"]
    assert hit["source_id"] == "beta" and hit["timestamp_seconds"] == 9
    assert hit["passage"]["text"] == "Orbital science." and "Voucher" not in str(reply)


@pytest.mark.parametrize("extra", ["", "&sort=title", "&kind=videos&sort=oldest"])
def test_memory_paging_and_match_times(saved, library, extra):
    seed(library, "gamma")
    base = "q=orbital&skip_sponsors=true&mode=keyword&limit=1" + extra
    rows = []
    for offset in range(2):
        page = memory(base + f"&offset={offset}")
        assert page["total"] == 2 and page["corpus_total"] == 3
        assert page["excluded_cues"] == 3 and page["candidates_checked"] == 3
        assert "Voucher" not in str(page)
        hit, = page["results"]
        rows.append(hit["video_id"])
        assert hit["match_seconds"] == hit["timestamp_seconds"] == 9
        assert hit["completeness"] == "complete"
    assert set(rows) == {"beta", "gamma"}
    assert not memory("q=voucher&skip_sponsors=true" + extra)["results"]
    assert memory("q=voucher&skip_sponsors=false" + extra)["total"] == 3


def test_invalid_flag_and_truncated_candidates(saved, monkeypatch):
    assert not memory("q=test&skip_sponsors=oops", 400)["ok"]
    assert not memory("q=test&skip_sponsors=", 400)["ok"]
    assert not memory("q=test&skip_sponsors=false&skip_sponsors=true", 400)["ok"]
    with pytest.raises(ValueError):
        saved.search_mode("orbital", skip_sponsors=1)
    monkeypatch.setattr(sponsor_reads, "SEARCH_CANDIDATES", 1)
    page = memory("q=orbital&sort=title&skip_sponsors=true")
    assert page["candidates_truncated"] and page["candidates_checked"] == 1
    assert page["total"] == 0


def test_missing_source_and_strict_phrase(saved, library):
    seed(library, "broken").write_bytes(b"{")
    for query in ('"voucher orbital"', "voucher science"):
        page = saved.search_mode(query, match="strict", mode="semantic", skip_sponsors=True)
        assert page["search_mode"] == "keyword" and page["fallback_reason"]
        assert page["skipped_items"] == 1 and not page["results"]


def test_title_only_match_has_no_rehydrated_excerpt(saved):
    for name in ("search_uoinks", "search_library"):
        result = tools.call_tool(name, dict(query="alpha", mode="keyword", skip_sponsors=True))
        hit, = result.get("hits", result.get("results"))
        assert not hit["passage_verified"] and hit["citation_reason"]
        assert not hit.get("start") and not hit.get("excerpt_id")
        assert "Voucher" not in str(result)


def test_unavailable_semantic_never_bypasses_filter(saved, monkeypatch):
    from types import SimpleNamespace
    from uoink_core.local_search import SearchUnavailable

    def timeout(*args, **kwargs):
        raise SearchUnavailable("timeout")

    engine = SimpleNamespace(enabled=True, query_with_timeout=timeout, embedding_search=timeout,
                             status=lambda: {"acceptance": True, "paused": False, "state": "ready"})
    monkeypatch.setattr(saved, "_local_search", engine)
    for name in TOOLS:
        result = tools.call_tool(name, dict(query="orbital", mode="hybrid", skip_sponsors=True))
        assert result["search_mode"] == "keyword" and result["fallback_reason"]
        hit, = result.get("hits", result.get("results"))
        assert hit["source_id"] == "beta" and "Voucher" not in str(result)


def test_default_semantic_hydration_error_falls_back_to_keywords(saved, monkeypatch):
    from types import SimpleNamespace
    engine = SimpleNamespace(enabled=True, embedding_search=lambda *a, **kw: [],
                             status=lambda: {"acceptance": True, "paused": False, "state": "ready"})
    monkeypatch.setattr(saved, "_local_search", engine)
    original = saved._search_passages

    def hydrate(rows, query, match):
        if not rows:
            raise RuntimeError("fixture temporarily unavailable")
        return original(rows, query, match)

    monkeypatch.setattr(saved, "_search_passages", hydrate)
    reply = saved.search_mode("orbital", mode="semantic")
    assert reply["search_mode"] == "keyword" and reply["fallback_reason"]
    assert len(reply["results"]) == 2


@pytest.mark.parametrize("name", TOOLS)
def test_clean_cue_path_is_redacted(saved, library, name):
    seed(library, "path", clean="Glossary /home/fixture/personal.log")
    page = tools.call_tool(name, dict(query="glossary", mode="keyword", skip_sponsors=True))
    assert page["ok"] and "Glossary" in str(page) and "personal.log" not in str(page)


def test_filtered_browse_does_not_limit_the_library(saved, library):
    seed(library, "broken").write_bytes(b"{")
    page = memory("skip_sponsors=true&limit=1&offset=2")
    assert page["total"] == 3 and len(page["results"]) == 1
    assert page["skip_sponsors"] and page["candidates_checked"] == 0
    assert "snippet" not in page["results"][0]


def test_native_http_and_stdio_keep_filtered_results(saved, monkeypatch):
    monkeypatch.setattr(server, "_mcp_tools_module", lambda: tools)
    monkeypatch.setattr(uoink_mcp, "STDIO_TOOLSET", "full")
    handler = server.Handler.__new__(server.Handler)
    handler._send_mcp_result = lambda request_id, result: result
    http = handler._handle_mcp_post("/mcp/v1", {"id": 1, "method": "tools/list"})
    props = {t["name"]: t["inputSchema"]["properties"] for t in http["tools"]}
    stdio = {t.name: t.input_schema["properties"] for t in asyncio.run(uoink_mcp.mcp.list_tools())}
    for i, name in enumerate(TOOLS, 2):
        assert props[name]["skip_sponsors"] == stdio[name]["skip_sponsors"]
        args = {"query": "orbital", "skip_sponsors": True, "mode": "keyword"}
        result = handler._handle_mcp_post("/mcp/v1", {
            "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}})
        reply = asyncio.run(uoink_mcp.mcp.call_tool(name, args))
        assert not reply.is_error and not result["isError"]
        assert result["structuredContent"] == json.loads(reply.content[0].text)
        assert "Voucher" not in str(result)
        assert "cue:beta:1" in str(result)


def test_local_cli_search_keeps_the_filtered_quote(saved, capsys):
    import uoink_cli
    args = ["search", "orbital", "--limit", "1", "--skip-sponsors"]
    assert uoink_cli.main(args) == 0
    page = json.loads(capsys.readouterr().out)
    assert page["skip_sponsors"] and page["hits"][0]["passage_id"] == "cue:beta:1"
    assert uoink_cli.main([*args, "--text"]) == 0
    text = capsys.readouterr().out
    assert "Orbital science." in text and "Voucher" not in text


def test_dashboard_keeps_the_source_without_reopening_sidecar(saved, monkeypatch):
    from pathlib import Path
    original = Path.read_text

    def guarded(path, *args, **kwargs):
        if path.name == "beta.json":
            pytest.fail("reopened the source without the sponsor read budget")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded)
    hit, = memory("q=orbital&skip_sponsors=true")["results"]
    assert hit["source_url"] == "https://example.test/watch"
    assert hit["has_transcript"] and hit["sidecar_path"].endswith("beta.json")


def test_clean_untagged_and_untimed_items(saved, library):
    seed(library, "clean", clean="Birch tree.", tag=False)
    _, _, idx = library
    save(library, "post", kind="page")
    idx.upsert_yoink(idx.get_yoink("post"), content="Birch forest")
    results = memory("q=birch&skip_sponsors=true&sort=title")["results"]
    assert [r["video_id"] for r in results] == ["clean", "post"]
    assert results[0]["has_transcript"] and results[0]["passage_verified"]
    assert "Birch forest" in results[1]["snippet"]


def test_large_cue_cannot_be_verified_or_rehydrated(saved, library):
    seed(library, "long", clean="Glossary " + "x" * 3000)
    for name in TOOLS:
        result = tools.call_tool(name, {"query": "glossary", "mode": "keyword", "skip_sponsors": True})
        row, = result["hits" if name == "search_library" else "results"]
        assert not row["passage_verified"] and "passage" not in row
        assert "Voucher" not in str(result) and "x" * 300 not in str(result)
        assert not row.get("start") and not row.get("deep_link")


@pytest.mark.parametrize("mode", ["semantic", "hybrid", "auto"])
def test_semantic_clean_runner_up(library, saved, tiny_files, mode, monkeypatch):
    from uoink_core.local_search import LocalSearch
    root, _, idx = library
    seed(library, "planet", ad="Mars voucher.", clean="Red planet.")
    with idx.write_transaction() as db:
        db.execute("DELETE FROM clips")
        db.execute("DELETE FROM citations WHERE video_id='planet'")
        db.executemany("INSERT INTO citations(video_id,kind,seq,timestamp_start,timestamp_end,text) "
                       "VALUES ('planet','transcript_chunk',?,?,?,?)",
                       [(0, 1, 9, "Mars voucher."), (1, 9, 12, "Red planet.")])
    engine = LocalSearch(root, idx, model_factory=FakeModel)
    install(engine.manager, tiny_files)
    monkeypatch.setattr(idx, "_local_search", engine)
    try:
        ready(engine)
        assert idx.search_mode("mars", mode=mode)["results"][0]["timestamp_seconds"] == 1
        read = sponsor_reads.read_checked_bytes
        seen = []

        def tracked(root, path, *, limit):
            seen.append(path.name)
            return read(root, path, limit=limit)

        monkeypatch.setattr(sponsor_reads, "read_checked_bytes", tracked)
        for page in (idx.search_mode("mars", mode=mode, skip_sponsors=True),
                     memory(f"q=mars&sort=title&mode={mode}&skip_sponsors=true"),
                     tools.call_tool("search_library", dict(query="mars", mode=mode, skip_sponsors=True))):
            assert page["search_mode"] == ("hybrid" if mode == "auto" else mode), page
            assert page["excluded_cues"] == 3
            row, = page.get("hits", page.get("results"))
            assert row["passage"]["text"] == "Red planet." and row["timestamp_seconds"] == 9
        assert sorted(seen) == sorted(["alpha.json", "beta.json", "planet.json"] * 3)
    finally:
        engine.close()
