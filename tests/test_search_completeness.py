"""Search must distinguish saved text from a title match on an incomplete save."""
import json

import pytest

import corpus_contract
import corpus_provider
import index
import library_lookup
import server
import uoink_cli
import uoink_mcp_tools as tools


@pytest.fixture
def library(tmp_path, monkeypatch):
    with index.Index.open(tmp_path / "index.db") as idx:
        monkeypatch.setattr(server, "_get_index", lambda: idx)
        monkeypatch.setattr(server, "_get_existing_index", lambda **kwargs: idx)
        monkeypatch.setattr(server, "_check_memory_search_rate_limit", lambda: True)
        monkeypatch.setattr(server, "_read_settings", lambda: {})
        monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
        monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
        monkeypatch.setattr(tools, "_backend", server)
        for vid, kind, meta in (
            ("empty", "video", {"has_transcript_words": False}),
            ("partial", "video", {"has_transcript_words": False, "has_supporting_content": True}),
            ("thread", "x_thread", {"has_body": True, "cut_off_reason": "later_posts"}),
            ("page", "page", {"has_body": False}),
            ("legacy", "video", {"duration_seconds": 4}),
            ("unknown", "video", {}),
        ):
            corpus = tmp_path / f"{vid}.md"
            corpus.write_text("Quasar discovery", encoding="utf-8")
            item = {"video_id": vid, "slug": vid, "title": f"Quasar {vid}",
                    "source_type": kind, "corpus_path": str(corpus),
                    "sidecar_path": str(tmp_path / f"{vid}.json"),
                    "metadata_json": json.dumps(meta), "yoinked_at": "2026-01-01T12:00:00"}
            idx.upsert_yoink(item, content="Quasar discovery")
        for vid, text in (("legacy", "Quasar evidence"), ("empty", " \t\n")):
            idx.insert_citations(vid, [{"kind": "transcript_chunk", "seq": 0, "timestamp_start": 1,
                                        "timestamp_end": 3, "text": text}])
        idx.record_entities("thread", [{"name": "Quasar", "type": "other",
                                        "mentions": [{"timestamp": 2, "context": "Quasar"}]}])
        yield idx


EXPECTED = {
    "legacy": ("complete", []), "empty": ("empty", ["transcript"]),
    "partial": ("partial", ["transcript"]), "thread": ("partial", ["thread"]),
    "page": ("empty", ["body"]), "unknown": ("unknown", []),
}


def facts(rows, key="video_id"):
    return {r[key]: (r["completeness"], r["missing"]) for r in rows}


@pytest.mark.parametrize("tool,collection,key", [
    ("search_uoinks", "results", "video_id"),
    ("search_library", "hits", "item_id"),
    ("list_recent_uoinks", "yoinks", "slug"),
    ("query_by_facets", "yoinks", "video_id"),
])
def test_saved_search_and_browse_agree(library, tool, collection, key):
    args = {"query": "quasar", "mode": "keyword"} if tool.startswith("search") else {}
    reply = tools.call_tool(tool, {**args, "limit": 10})
    assert reply["ok"], reply
    assert facts(reply[collection], key) == EXPECTED


def test_timed_and_entity_search_describe_the_parent_item(library):
    clips = tools.search_clips({"query": "quasar"})["results"]
    assert facts(clips) == {"legacy": EXPECTED["legacy"]}
    mentions = tools.find_mentions({"entity": "Quasar"})["mentions"]
    assert facts(mentions) == {"thread": EXPECTED["thread"]}


@pytest.mark.parametrize("details", [False, True])
def test_corpus_search_passes_the_wire_contract(library, tmp_path, details):
    provider = corpus_provider.UoinkCorpusProvider(library, tmp_path)
    page = provider.search(corpus_contract.SearchRequest(q="quasar", search_details=details))
    corpus_contract.validate_data("search", page, search_details=details)
    if details:
        assert facts(page["items"], "id") == EXPECTED
        for invalid in ({"completeness": "complete", "missing": ["body"]},
                        {"missing": ["body", "body"]}, {"missing": ["nonsense"]},
                        {"completeness": "unknown", "missing": None}):
            bad = {**page, "items": [{**page["items"][0], **invalid}]}
            with pytest.raises(corpus_contract.ContractError):
                corpus_contract.validate_data("search", bad, search_details=True)
    else:
        # Contract v1 clients check exact keys and reject all unknown fields.
        assert {item["id"] for item in page["items"]} == set(EXPECTED)
        assert all("completeness" not in item and "missing" not in item for item in page["items"])


@pytest.mark.parametrize("suffix", ["", "&sort=oldest"])
def test_memory_search_preserves_status_on_both_sort_paths(library, suffix):
    handler = server.Handler.__new__(server.Handler)
    handler.path = "/memory/search?q=quasar&mode=keyword" + suffix
    replies = []
    handler._send_json = lambda code, body: replies.append((code, body))
    handler._handle_memory_search()
    (status, body), = replies
    assert status == 200, body
    assert facts(body["results"]) == EXPECTED


def test_cli_search_reports_incomplete_title_matches(library, capsys):
    assert uoink_cli.main(["search", "quasar", "--limit", "10"]) == 0
    assert facts(json.loads(capsys.readouterr().out)["hits"], "item_id") == EXPECTED


def test_cues_list_agrees_on_cli_and_http(library, capsys):
    assert uoink_cli.main(["cues", "--words", "quasar"]) == 0
    cli = json.loads(capsys.readouterr().out)
    handler = server.Handler.__new__(server.Handler)
    handler.path = "/api/cues/v1/items?q=quasar"
    handler._send_json = lambda status, body: (status, body)
    status, response = handler._handle_timed_cues("/api/cues/v1/items")
    assert status == 200 and response == cli
    assert facts(response["data"]["items"], "id") == EXPECTED


def test_one_index_query_per_page_including_duplicate_clips_and_unknown_ids(library, monkeypatch):
    rows = [{"video_id": key} for key in [*EXPECTED, "gone"] * 20]
    calls = []

    def query(sql, params):
        calls.append(params)
        return library._conn.execute(sql, params).fetchall()

    def forbidden(*args, **kwargs):
        pytest.fail("completeness opened a file or looked up a single row")

    monkeypatch.setattr(library, "get_yoink", forbidden)
    monkeypatch.setattr(library, "get_citations", forbidden)
    monkeypatch.setattr(library_lookup.Path, "read_text", forbidden)
    library_lookup.add_search_completeness(library, rows, query=query)
    assert len(calls) == 1 and len(calls[0]) == 7
    assert facts(rows) == {**EXPECTED, "gone": ("unknown", [])}
    assert all(set(row) == {"video_id", "completeness", "missing"} for row in rows)
    library_lookup.add_search_completeness(library, [], query=query)
    assert len(calls) == 1


def test_short_page_does_not_scan_every_undeleted_item(library):
    with library.write_transaction() as db:
        db.executemany("INSERT INTO yoinks(video_id,slug,yoinked_at,corpus_path,sidecar_path) "
                       "VALUES (?,?, '2026-01-01','','')", [(f"other{i}", f"other{i}") for i in range(4000)])
    steps = 0

    def progress():
        nonlocal steps
        steps += 100
        return 0

    rows = [{"video_id": vid} for vid in EXPECTED]
    with library.search_read() as db:
        db.set_progress_handler(progress, 100)
        try:
            library_lookup.add_search_completeness(library, rows)
        finally:
            db.set_progress_handler(None, 0)
    assert facts(rows) == EXPECTED
    assert steps < 5000


def test_timed_cue_openapi_describes_hit_completeness_and_filtered_counts():
    import timed_cues

    paths = timed_cues.openapi_paths()

    def schema(endpoint):
        response = paths[endpoint]["get"]["responses"]["200"]["content"]["application/json"]
        return response["schema"]["properties"]["data"]["properties"]

    found = schema("/api/cues/v1/items")["items"]["items"]["properties"]
    assert set(found["completeness"]["enum"]) == {"complete", "partial", "unknown", "empty"}
    assert found["missing"]["items"] == {"type": "string"}
    assert found["cues_url"]["type"] == "string"
    fetched = schema("/api/cues/v1/items/{id}")
    assert fetched["excluded_cues"]["type"] == "integer"
    assert fetched["excluded_seconds"]["type"] == "number"
    assert "completeness" not in fetched["item"]["properties"]
