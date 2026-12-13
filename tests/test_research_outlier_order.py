"""Opt-in sorting happens before discovery limits and survives a later capture."""
import io
import json
from types import SimpleNamespace

import pytest

import research
import server
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_agent_check import Tools
from tests.test_research_capture import candidate, capture, helper, run_with


def _hits():
    topical = [{"id": letter * 11, "title": "Tides in the harbor", "channel": "Harbor channel",
                "view_count": 2000, "channel_follower_count": 10000} for letter in "abc"]
    return research.parse_ytsearch({"entries": [*topical,
        {"id": "d" * 11, "title": "An unusual crossing", "channel": "Harbor channel",
         "view_count": 100000, "channel_follower_count": 10000},
        {"id": "e" * 11, "title": "Sunrise", "channel": "Small boats",
         "view_count": 72000, "channel_follower_count": 350},
        {"id": "f" * 11, "title": "Tides in the harbor", "channel": "Other channel",
         "view_count": 2000000}]})


def test_local_search_can_filter_a_saved_video_without_an_external_lookup(tmp_path, monkeypatch):
    saved = {"video_id": "seaway00001", "title": "Tides", "metadata_json": json.dumps({
        "url": "https://youtu.be/seaway00001", "view_count": 1200, "channel_follower_count": 400})}
    monkeypatch.setattr(server, "_get_index", lambda: SimpleNamespace(
        search_mode=lambda *a, **kw: {"results": [saved]}))
    run = research.create_run(tmp_path, {"question": "Tides", "source_kinds": ["library"],
        "sort": "outlier", "under_subscribers": 250000, "min_views_per_subscriber": 3})
    candidates = research.parse_library(server._research_library_search("tides", 3))
    result = research.merge_and_rank(run, {"candidates": candidates}, ["Tides"], now=None)
    assert result["filter_counts"]["match"] == 1
    hit, = result["candidates"]
    assert hit["signals"]["metadata_source"] == "saved"
    assert hit["outlier_score"] == 1.2 and hit["in_library"]


@pytest.mark.parametrize("reverse", [True, False])
def test_saved_counts_are_a_pair_and_cannot_override_a_hidden_api_count(reverse):
    saved, = research.parse_library([{"video_id": "seaway00001", "view_count": 1200,
                                      "channel_follower_count": 400}])
    search, = research.parse_ytsearch({"entries": [{"id": "seaway00001", "view_count": 9100}]})
    def merge():
        merged, = research.merge_candidates([saved, search] if reverse else [search, saved])
        s = merged["signals"]
        return (s.get("view_count"), s.get("subscribers"), s.get("metadata_source"))
    assert merge() == (1200, 400, "saved")
    search["signals"]["subscribers"] = 800
    assert merge() == (9100, 800, None)
    search["signals"].update(metadata_source="youtube_data_api", subscribers=None)
    assert merge() == (9100, None, "youtube_data_api")


@pytest.mark.parametrize("case", ["omitted", "omitted_no_library", "hidden", "network", "fresh"])
def test_mixed_search_keeps_saved_counts_when_video_is_missing_from_api(tmp_path, case):
    ident = "seaway00001"
    saved = {"video_id": ident, "title": "Tides", "url": "https://youtu.be/" + ident,
             "view_count": 1200, "channel_follower_count": 400}
    video = {"id": ident, "title": "Tides", "view_count": 9100}
    response = {"code": "unconfirmed"}
    if case.startswith("omitted"):
        video["channel_follower_count"] = 400  # An unconfirmed hit is not a new observation.
    elif case == "network":
        response = {"code": "network", "retryable": True}
    else:
        response = {"alive": True, "views": 3000, "subscribers": None if case == "hidden" else 600}
    api = SimpleNamespace(failure=None, lookup=lambda ids, **kw: {ident: response})
    run = research.create_run(tmp_path, {"question": "Tides", "source_kinds": ["library", "youtube"],
        "sort": "outlier", "under_subscribers": 250000, "min_views_per_subscriber": 3})
    collected = research.collect(run, ["Tides"], 5, consented_kinds=["youtube"], fetchers={
        "library": lambda q, n: [] if case == "omitted_no_library" else [saved],
        "youtube": lambda q, n: {"entries": [video]}, "youtube_metadata_client": lambda: api})
    result = research.merge_and_rank(run, collected, ["Tides"], now=None)
    candidate, = result["candidates_pool"]
    signals = candidate["signals"]
    if case in ("omitted_no_library", "hidden"):
        assert signals.get("subscribers") is None
        assert result["filter_counts"] == {"match": 0, "no_match": 0, "unknown": 1}
        assert not result["candidates"]
    else:
        expected = (3000, 600, "youtube_data_api", 3.0) if case == "fresh" else (1200, 400, "saved", 1.2)
        assert (signals["view_count"], signals["subscribers"], signals["metadata_source"],
                candidate["outlier_score"]) == expected
        assert result["filter_counts"] == {"match": 1, "no_match": 0, "unknown": 0}
        assert [c["key"] for c in result["candidates"]] == ["yt:" + ident]


def test_dashboard_keeps_the_last_pre_cap_tally_across_reopen(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from threading import Event
    import capture_queue
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "_read_settings", lambda: {})
    monkeypatch.setattr(server, "_list_import_in_library", lambda _id: False)
    monkeypatch.setattr(capture_queue, "tracked_job", lambda *args: nullcontext({"cancel_event": Event()}))
    monkeypatch.setattr(research, "collect", lambda *a, **kw: {"candidates": _hits()})
    run = research.create_run(tmp_path, {"question": "Tides", "max_sources": 1,
                                         "under_subscribers": 250000, "min_views_per_subscriber": 3})
    run_id = run["run_id"]
    assert "filter_counts" not in research.run_view(tmp_path, run_id)
    found = server._research_discover({"run_id": run_id, "queries": ["Tides"]})
    opened = research.run_view(tmp_path, run_id)
    assert opened["filter_counts"] == found["filter_counts"] == {"match": 2, "no_match": 3, "unknown": 1}
    assert "candidates_pool" not in opened


def test_sort_is_applied_before_response_and_channel_caps():
    scope = research.normalize_scope({"question": "Tides", "max_sources": 1})
    default, _ = research.rank_candidates(_hits(), ["Tides"], scope, now=None)
    assert "yt:eeeeeeeeeee" not in [row["key"] for row in default]
    shortlist, capped = research.rank_candidates(_hits(), ["Tides"], {**scope, "sort": "outlier"}, now=None)
    assert [row["key"] for row in shortlist] == ["yt:eeeeeeeeeee", "yt:ddddddddddd"]
    assert capped == 1 and shortlist[0]["outlier_score"] == 72
    assert "outlier" in " ".join(shortlist[0]["why_ranked"]).lower()


def test_outlier_scope_roundtrips_across_discovery_and_saved_run(tmp_path):
    run = research.create_run(tmp_path, {"question": "Tides", "sort": "outlier"})
    result = research.merge_and_rank(run, {"candidates": _hits()}, ["Tides"], now=None)
    assert result["candidates"][-1]["outlier_score"] is None
    assert [c["key"] for c in result["candidates_pool"][:2]] == ["yt:eeeeeeeeeee", "yt:ddddddddddd"]
    assert research.run_view(tmp_path, run["run_id"])["scope"]["sort"] == "outlier"


@pytest.mark.parametrize("bad", ["", "views", None, ["outlier"], True])
def test_sort_never_adds_a_network_source(bad):
    with pytest.raises(research.ResearchError):
        research.normalize_scope({"question": "Tides", "sort": bad})
    assert research.normalize_scope({"question": "Tides", "source_kinds": ["library"],
                                     "sort": "outlier"})["source_kinds"] == ["library"]


def test_cli_and_mcp_send_the_requested_sort_before_discovery(tmp_path):
    calls = Tools([])
    ns = cli.parser().parse_args(["research", "Tides", "--sort", "outlier"])
    cli.research_command(ns, SimpleNamespace(DATA_ROOT=tmp_path), call_tool=calls,
                         progress=lambda _: None, stdin=io.StringIO())
    assert calls.calls[0][0] == "research_start" and calls.calls[0][1]["sort"] == "outlier"
    schema = tools.TOOL_REGISTRY["research_start"].input_schema
    assert set(schema["properties"]["sort"]["enum"]) == {"score", "outlier"}


def test_top_uses_the_selected_ranking_and_an_explicit_order_still_wins(helper):
    scope = [candidate(1, score=40, outlier_score=None), candidate(2, score=2, outlier_score=9),
             candidate(3, score=6, outlier_score=9)]
    run = run_with(helper, scope)
    run["scope"]["sort"] = "outlier"
    research.save_run(helper.root, run)
    result = capture(run, top=1)
    assert [q["key"] for q in result["queued"]] == [scope[2]["key"]]
    result = capture(run, keys=[scope[0]["key"], scope[1]["key"]])
    assert [q["key"] for q in result["queued"]] == [scope[0]["key"], scope[1]["key"]]
