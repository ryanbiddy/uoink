"""A large saved document needs an explicit opt-in on every whole-item route."""
import json
from types import SimpleNamespace

import pytest

import uoink_cli
import uoink_mcp_tools as tools

LIMIT = 48 * 1024
READS = ("get_uoink_corpus", "get_citation_map")


@pytest.fixture
def saved(tmp_path, monkeypatch):
    folder = tmp_path / "private-folder"
    folder.mkdir()
    corpus = folder / "example.md"
    corpus.write_bytes(b"short")
    sidecar = folder / "private-folder.json"
    sidecar.write_text(json.dumps({"video_id": "example"}), encoding="utf-8")
    citations = [{"kind": "transcript_chunk", "text": "spoken words"}]
    idx = SimpleNamespace(get_by_slug=lambda slug: {"corpus_path": str(corpus)},
                          get_citations=lambda video_id: citations)
    backend = SimpleNamespace(_get_index=lambda: idx, DESKTOP_ROOT=tmp_path, DATA_ROOT=tmp_path)
    monkeypatch.setattr(tools, "_backend", backend)
    monkeypatch.setattr(uoink_cli, "backend", lambda: backend)
    return SimpleNamespace(corpus=corpus, sidecar=sidecar, citations=citations, backend=backend)


def assert_refused(reply):
    assert reply["ok"] is False
    assert reply["code"] == "full_required"
    assert reply["size_bytes"] > reply["limit_bytes"] == LIMIT
    assert "full=true" in reply["error"]
    assert "read_library_resource" in str(reply["next_step"])
    assert "get_library_item" in str(reply["next_step"])
    assert "private-folder" not in json.dumps(reply)
    assert "private-text" not in json.dumps(reply)
    assert len(json.dumps(reply)) < 1024


@pytest.mark.parametrize("name", READS)
def test_small_reads_stay_compatible_and_schema_requires_a_boolean(saved, name):
    small = tools.call_tool(name, {"slug": "example"})
    assert small["ok"]
    assert small == tools.call_tool(name, {"slug": "example", "full": False})
    assert small == tools.call_tool(name, {"slug": "example", "full": True})
    spec = tools.TOOL_REGISTRY[name]
    field = tools.client_input_schema(spec.input_schema, name)["properties"]["full"]
    assert field["type"] == "boolean" and field["default"] is False
    assert "full" not in spec.input_schema["required"]


@pytest.mark.parametrize("name", READS)
def test_citations_alone_can_exceed_the_limit(saved, name):
    saved.citations[0]["text"] = "private-text" + "雪" * 17000
    args = {"slug": "example"}
    assert_refused(tools.call_tool(name, args))
    assert_refused(tools.TOOL_REGISTRY[name].handler(args))
    for value in (1, "true", "false", [True], None):
        bad = tools.call_tool(name, {**args, "full": value})
        assert bad["ok"] is False and bad["code"] == "invalid_arguments"
    reply = tools.call_tool(name, {**args, "full": True})
    key = "transcript_citations" if name == "get_citation_map" else "citations"
    assert reply["ok"] and reply[key][0]["text"] == saved.citations[0]["text"]


def test_large_markdown_refused_before_sidecar_or_citation_work(saved, monkeypatch):
    text = "private-text" + "雪" * 17000
    saved.corpus.write_bytes(text.encode())
    with monkeypatch.context() as patch:
        patch.setattr(tools, "_read_sidecar", lambda *a, **kw: pytest.fail("read sidecar"))
        reply = tools.call_tool("get_uoink_corpus", {"slug": "example"})
    assert_refused(reply)
    assert reply["size_bytes"] == len(text.encode())
    assert tools.call_tool("get_uoink_corpus", {"slug": "example", "full": True})["corpus_md"] == text


def test_exact_wire_boundary_counts_notice_and_json_escaping(saved):
    args = {"slug": "example"}
    saved.corpus.write_bytes(b'"' * 1000)
    initial = tools.call_tool("get_uoink_corpus", args)
    padding = LIMIT - tools._json_len(initial)
    saved.corpus.write_bytes(b'"' * 1000 + b"x" * padding)
    reply = tools.call_tool("get_uoink_corpus", args)
    assert reply["ok"] and tools._json_len(reply) == LIMIT
    saved.corpus.write_bytes(saved.corpus.read_bytes() + b"x")
    assert_refused(tools.call_tool("get_uoink_corpus", args))


def test_held_lines_count_only_when_requested(saved):
    held = {"line": 2, "reason": "non_speech",
            "segment": {"start": 4, "text": "private-text" * 5000}}
    saved.sidecar.write_text(json.dumps({"video_id": "example", "held_transcript_lines": [held]}),
                             encoding="utf-8")
    assert tools.get_uoink_corpus({"slug": "example"})["corpus_md"] == "short"
    args = {"slug": "example", "include_held": True}
    assert_refused(tools.get_uoink_corpus(args))
    assert "private-text" in tools.get_uoink_corpus({**args, "full": True})["corpus_md"]


def test_cli_can_opt_in_to_an_untrimmed_read(saved, capsys):
    saved.corpus.write_bytes(b"private-text" * 8000)
    call = ["call", "get_uoink_corpus", "slug=example"]
    assert uoink_cli.main(call) == 1
    assert_refused(json.loads(capsys.readouterr().out))
    assert uoink_cli.main(call + ["full=true"]) == 0
    assert json.loads(capsys.readouterr().out)["corpus_md"] == "private-text" * 8000


def test_job_poll_keeps_progress_without_leaking_a_large_combined_corpus(saved, monkeypatch):
    import uoink_supervisor
    monkeypatch.setattr(uoink_supervisor, "status", lambda: {})
    job = {"state": "completed", "videos_done": 3, "session_folder": str(saved.corpus.parent), "result": {
        "per_video": [{"ok": True, "index": 1, "folder": str(saved.corpus.parent),
                       "md_path": str(saved.corpus), "json_path": str(saved.sidecar)}],
        "combined_md_text": "private-text" * 5000, "combined_md_path": str(saved.corpus)}}
    saved.backend._is_valid_job_id = lambda value: True
    saved.backend._get_public_job = lambda value: job
    args = {"job_id": "job_example"}
    reply = tools.call_tool("get_job_status", args)
    assert reply["ok"] and reply["job"]["videos_done"] == 3
    assert reply["job"]["result"]["per_video"][0]["ok"]
    assert "private-text" not in json.dumps(reply)
    assert "private-folder" not in json.dumps(reply)
    assert_refused(reply["job"]["result"]["corpus_refusal"])
    assert tools.call_tool("get_job_status", {**args, "full": True})["job"] == job
    assert job["result"]["combined_md_text"] == "private-text" * 5000


def test_large_job_keeps_usable_selectors_without_exposing_paths(tmp_path):
    folder = tmp_path / "private-study" / "harbor-film"
    saved = {"index": 1, "url": "https://youtu.be/demo0000001", "ok": True,
             "md_path": str(folder / "harbor-film.md"), "folder": str(folder)}
    failed = {"index": 2, "ok": False, "url": "https://youtu.be/demo0000002",
              "folder": str(tmp_path/"private-draft")}
    job = {"kind": "playlist", "result": {"combined_md_text": "a" * (LIMIT+1),
                                          "per_video": [saved, failed]}}
    body = tools.bounded_job_status({}, {"ok": True, "job": job})
    good, bad = body["job"]["result"]["per_video"]
    assert good["video_id"] == "demo0000001" and good["slug"] == "harbor-film"
    assert "slug" not in bad and "video_id" not in bad
    assert "private-" not in json.dumps(body)
    assert "slug" not in saved and "video_id" not in saved
    one = {"kind": "single", "source_url": "https://www.youtube.com/watch?v=demo0000003",
           "result": {"combined_md_path": saved["md_path"], "folder": saved["folder"],
                      "combined_md_text": "a" * (LIMIT+1)}}
    summary = tools.bounded_job_status({}, {"job": one})["job"]["result"]
    assert summary["video_id"] == "demo0000003" and summary["slug"] == "harbor-film"
    assert "private-" not in json.dumps(summary)
    assert "stdio" in str(summary["corpus_refusal"]).lower()
    assert tools.bounded_job_status({"full": True}, {"job": one})["job"] == one


def test_stdio_http_and_python_clients_enforce_the_same_limit(saved, monkeypatch):
    import asyncio
    import server
    import uoink_mcp

    monkeypatch.setattr(tools, "_backend", saved.backend)
    monkeypatch.setattr(server, "_mcp_tools_module", lambda: tools)
    monkeypatch.setattr(uoink_mcp, "STDIO_TOOLSET", "full")
    saved.corpus.write_bytes(b"private-text" * 4400)
    handler = server.Handler.__new__(server.Handler)
    handler._send_mcp_result = lambda request_id, result: result
    for i, full in enumerate((False, True), 1):
        args = {"slug": "example", "full": full}
        http = handler._handle_mcp_post("/mcp/v1", {
            "id": i, "method": "tools/call", "params": {"name": "get_uoink_corpus", "arguments": args}})
        stdio = asyncio.run(uoink_mcp.mcp.call_tool("get_uoink_corpus", args))
        direct = uoink_mcp.get_uoink_corpus("example", full=full)
        assert http["structuredContent"] == json.loads(http["content"][0]["text"]) == direct
        assert json.loads(stdio.content[0].text) == direct
        assert http["isError"] is stdio.is_error is (not full)
        if full:
            assert direct["corpus_md"] == "private-text" * 4400
        else:
            assert_refused(direct)


def test_stale_or_invalid_markdown_cannot_return_paths(saved):
    saved.corpus.write_bytes(b"\xff")
    for full in (False, True):
        reply = tools.get_uoink_corpus({"slug": "example", "full": full})
        assert reply["ok"] is False
        assert "private-folder" not in json.dumps(reply)


def test_persisted_large_job_can_be_opened_without_a_full_read(tmp_path, monkeypatch):
    """Follow a completed capture across a real index reopen into the bounded reader."""
    import index
    import server
    import uoink_install_isolation as isolation
    import uoink_supervisor
    from tests.mcp_wire import unused_port

    root = tmp_path / "profile"
    folder = root / "output" / "Private" / "harbor-film"
    folder.mkdir(parents=True)
    url = "https://www.youtube.com/watch?v=demo0000001"
    body = "An unabridged text.\n" * 3000
    corpus = folder / "harbor-film.md"
    corpus.write_bytes(body.encode())
    sidecar = folder / "harbor-film.json"
    sidecar.write_text(json.dumps({"video_id":"demo0000001", "title":"Harbor film",
                                   "url":url, "transcript":[]}), encoding="utf-8")
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", root / "output")
    monkeypatch.setattr(server, "_jobs", {})
    monkeypatch.setattr(uoink_supervisor, "status", lambda: {})
    with isolation.bound_isolation(profile=root, port=unused_port()):
        with index.Index.open(root / "index.db") as idx:
            monkeypatch.setattr(server, "_get_index", lambda: idx)
            idx.upsert_yoink(dict(video_id="demo0000001", slug="harbor-film", title="Harbor film",
                source_type="video", platform="youtube", topic="Private", yoinked_at=server._now_iso(),
                corpus_path=str(corpus), sidecar_path=str(sidecar), metadata_json=json.dumps({"url":url})),
                content=body)
            job = server._record_single_extract_job(url, server._now_iso(),
                result={"title":"Harbor film", "folder":str(folder), "ok":True})
            job_id = job["id"]
            assert job["state"] == "completed"
            assert "unabridged" not in json.dumps(idx.list_jobs(limit=1))
        server._jobs.clear()
        with index.Index.open(root / "index.db") as idx:
            monkeypatch.setattr(server, "_get_existing_index", lambda: idx)
            server._restore_jobs_from_disk()
            bounded = tools.call_tool("get_job_status", {"job_id":job_id})
            assert bounded["ok"], bounded.get("error")
            summary = bounded["job"]["result"]
            assert_refused(summary["corpus_refusal"])
            assert json.dumps(str(root))[1:-1] not in json.dumps(bounded)
            assert "unabridged" not in json.dumps(bounded) and bounded["job"]["session_folder"] is None
            for field, key in (("slug", "harbor-film"), ("video_id", "demo0000001")):
                assert summary[field] == key
                item = tools.call_tool("get_library_item", {field:summary[field]})
                assert item["ok"] and item["item_id"] == "demo0000001", item.get("error")
                assert item["corpus_admission"]["total_bytes"] == len(body.encode())
                assert item["uris"]["corpus"].startswith("uoink://")
            full = tools.call_tool("get_job_status", {"job_id":job_id, "full":True})
            assert full["job"]["result"]["combined_md_text"].strip() == body.strip()
