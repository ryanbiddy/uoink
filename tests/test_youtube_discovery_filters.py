"""YouTube discovery uses reported counts. All lookups and queue writes are fakes."""
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import jsonschema
import pytest

import research
import uoink_cli as cli
import uoink_mcp_tools as tools
import youtube_metadata


FILTERS = {"under_subscribers": 250_000, "min_views_per_subscriber": 3}
FLAGS = ["--under-subscribers", "250000", "--min-views-per-subscriber", "3"]


def url(letter):
    return "https://www.youtube.com/watch?v=" + letter * 11


def hits():
    return research.parse_ytsearch({"entries": [
        {"id": letter * 11, "title": "Tides" if letter < "d" else "Harbor", "channel": "Sea",
         "view_count": views, "channel_follower_count": subs}
        for letter, views, subs in [("a", 999999, 250000), ("b", 29999, 10000), ("c", 9000, None),
                                   ("d", 1200, 400), ("e", 749997, 249999), ("f", 9000, 0),
                                   ("g", 15000, 1000), ("h", 8000, 2000)]]})


def test_filters_before_both_caps_preserve_pool_and_smoothed_sort(tmp_path):
    run = research.create_run(tmp_path, {"question": "Tides", "max_sources": 1, **FILTERS})
    saved = research.load_run(tmp_path, run["run_id"])
    assert saved["scope"] == run["scope"]
    rows = hits() + [research._candidate("hn:23", "hn", "", "Tides",
                                          signals={"view_count": 9000, "subscribers": 100})]
    result = research.merge_and_rank(saved, {"candidates": rows}, ["Tides"], now=None)
    assert [c["url"] for c in result["candidates"]] == [url("d"), url("e")]
    assert result["candidates"][0]["outlier_score"] == 1.2
    assert result["capped_by_channel"] == 1
    assert len(result["candidates_pool"]) == len(rows)
    assert result["filter_counts"] == {"match": 4, "no_match": 3, "unknown": 2}
    assert result["matching_urls"] == [url("d"), url("e")]
    sorted_rows, capped = research.rank_candidates(
        rows, ["Tides"], {**saved["scope"], "sort": "outlier"}, now=None)
    assert [c["url"] for c in sorted_rows] == [url("g"), url("h")] and capped == 1


def test_matching_video_survives_storage_cap(monkeypatch):
    monkeypatch.setattr(research, "MAX_CANDIDATES_POOL", 3)
    run = {"scope": {"question": "Tides", **FILTERS}}
    result = research.merge_and_rank(run, {"candidates": hits()[:4]}, ["Tides"], now=None)
    assert result["matching_urls"] == [url("d")]
    assert len(result["candidates_pool"]) == 3
    assert result["candidates"][0] in result["candidates_pool"]


@pytest.mark.parametrize("filters", [{}, FILTERS])
def test_discovery_output_contract_with_and_without_filters(tmp_path, filters):
    run = research.create_run(tmp_path, {"question": "Tides", "source_kinds": ["youtube"], **filters})
    result = research.discover(run, ["Tides"], fetchers={}, consented_kinds=[], now=None)
    result.pop("candidates_pool")
    assert ("matching_urls" in result) == ("filter_counts" in result) == bool(filters)
    jsonschema.validate({"ok": True, "run_id": run["run_id"], "omitted_candidates": 0, **result},
                        tools.OUTPUT_SCHEMAS["research_discover"])


@pytest.mark.parametrize("bad", [True, False, -1, 0.5, float("inf"), float("nan"), 2**64, 10**500])
def test_bad_counts_cannot_qualify(bad):
    for views, subscribers in ((bad, 1), (9000, bad)):
        assert research.youtube_filter_result("yt:" + "a" * 11, views, subscribers, FILTERS)[0] == "unknown"


def test_unfiltered_valid_video_does_not_require_a_subscriber_count():
    assert research.youtube_filter_result("yt:aaaaaaaaaaa", 12, 20, {})[0] == "match"
    assert research.youtube_filter_result("yt:aaaaaaaaaaa", None, None, {})[0] == "match"


def test_preview_and_saved_shortlist_share_the_pool_limit(monkeypatch):
    monkeypatch.setattr(research, "MAX_CANDIDATES_POOL", 1)
    scope = research.normalize_scope({"question": "Tides", **FILTERS})
    preview, _ = research.rank_candidates(hits(), ["Tides"], scope, now=None)
    stored = research.merge_and_rank({"scope": scope}, {"candidates": hits()}, ["Tides"], now=None)
    assert [r["key"] for r in preview] == [r["key"] for r in stored["candidates"]]


def test_integer_precision_at_large_decimal_boundary():
    filters = {"min_views_per_subscriber": 1.1}
    count = 10**18
    key = "yt:" + "a" * 11
    assert research.youtube_filter_result(key, 11 * 10**17 - 1, count, filters)[0] == "no_match"
    assert research.youtube_filter_result(key, 11 * 10**17, count, filters)[0] == "match"


def test_explicit_keys_cannot_capture_rejected_or_unknown_pool_rows(tmp_path):
    run = research.create_run(tmp_path, {"question": "Tides"})
    run["scope"].update(FILTERS)
    rows = hits()[:5]
    run.update(candidates_pool=rows, candidates=rows[3:])
    research.save_run(tmp_path, run)
    index = Mock()
    index.enqueue_pending_once.side_effect = [(1, True), (2, True)]
    index.get_pending.return_value = {"long_video_mode": "lite"}
    result = research.capture(tmp_path, {"run_id": run["run_id"], "keys": [r["key"] for r in reversed(rows)]},
                              index=index, library_lookup=lambda _: None, library_transcript=lambda _: None,
                              publication_pending=lambda _: False, queue_now=lambda: "2026-12-10",
                              asr_expectation=lambda _: {"estimated_minutes_min": 1, "estimated_minutes_max": 2})
    assert [q["url"] for q in result["queued"]] == [url("e"), url("d")]
    assert [q["reason"] for q in result["skipped"]] == ["filter_unknown", "filter_no_match", "filter_no_match"]
    assert index.enqueue_pending_once.call_count == 2


def test_consent_metadata_cap_and_hidden_subscribers(tmp_path):
    run = research.create_run(tmp_path, {"question": "Tides", "source_kinds": ["youtube"],
                                         "max_sources": 1, **FILTERS})
    api = Mock(failure=None)
    api.lookup.return_value = {"a" * 11: {"alive": True, "views": 1500, "subscribers": None},
                               "b" * 11: {"alive": True, "views": 1500, "subscribers": 500}}
    search = Mock(return_value={"entries": [
        {"id": letter * 11, "title": "Tides", "view_count": 1500, "channel_follower_count": 400}
        for letter in "abc"]})
    fetchers = {"youtube": search, "youtube_metadata_client": lambda: api}
    blocked = research.discover(run, ["Tides"], fetchers=fetchers, consented_kinds=[], now=None)
    assert blocked["skipped"] == [{"kind": "youtube", "reason": "needs_consent"}]
    search.assert_not_called()
    api.lookup.assert_not_called()
    found = research.discover(run, ["Tides"], fetchers=fetchers, consented_kinds=["youtube"], now=None)
    search.assert_called_once_with("Tides", 10)
    api.lookup.assert_called_once_with(["a" * 11, "b" * 11], cancelled=None)
    assert found["by_source"] == {"youtube": 3}
    assert found["matching_urls"] == [url("b"), url("c")]
    assert found["filter_counts"]["unknown"] == 1


@pytest.mark.parametrize("name,bad", [
    ("under_subscribers", [True, None, "20", 1.5, 0, -1, 10**500]),
    ("min_views_per_subscriber", [True, None, "3", 0, -1, float("nan"), float("inf"), 10**500])])
def test_schema_and_domain_agree_on_filter_bounds(name, bad):
    field = tools.TOOL_REGISTRY["research_start"].input_schema["properties"][name]
    for value in [field["minimum"], field["maximum"]]:
        assert research.normalize_scope({"question": "Tides", name: value})[name] == value
    for value in [*bad, field["maximum"] + 1, field["minimum"] / 2]:
        with pytest.raises(research.ResearchError, match=name):
            research.normalize_scope({"question": "Tides", name: value})


@pytest.mark.parametrize("command", ["check", "research"])
@pytest.mark.parametrize("flag,value", [("--under-subscribers", "0"), ("--under-subscribers", "1.1"),
                                        ("--min-views-per-subscriber", "nan"),
                                        ("--min-views-per-subscriber", "1e999"),
                                        ("--min-views-per-subscriber", "-1")])
def test_bad_cli_values_stop_before_backend_or_lookup(monkeypatch, command, flag, value):
    monkeypatch.setattr(cli, "backend", lambda: pytest.fail("backend called"))
    monkeypatch.setattr(cli, "check_links", lambda *a, **kw: pytest.fail("lookup called"))
    assert cli.main([command, url("a"), flag, value]) == cli.EXIT_USAGE


def test_research_cli_sends_filters_and_reports_unknowns(tmp_path):
    calls = Mock(side_effect=[{"ok": True, "run_id": "rr_20261103000000_aabbccdd"},
                              {"ok": True, "candidates": [], "filter_counts": {
                                  "match": 0, "no_match": 0, "unknown": 2}}])
    ns = cli.parser().parse_args(["research", "Tides", "--yes", "--sources", "youtube", *FLAGS])
    messages = []
    result = cli.research_command(ns, SimpleNamespace(DATA_ROOT=tmp_path), call_tool=calls,
                                  progress=messages.append, stdin=io.StringIO())
    assert calls.call_args_list[0].args[1].items() >= FILTERS.items()
    assert not result["captured"] and calls.call_count == 2
    assert "No confirmed YouTube matches" in result["next_step"]
    assert any("2 unknown" in message and "count" in message for message in messages)
    with pytest.raises(cli.UsageError):
        cli.research_action(cli.parser().parse_args(["research", "list", *FLAGS]))


def test_filtered_preview_and_automatic_outlier_pick_agree(tmp_path):
    run = {}
    queued = []

    def local_tool(name, args):
        if name == "research_start":
            run.update(research.create_run(tmp_path, args))
            return {"ok": True, "run_id": run["run_id"]}
        if name == "research_discover":
            return {"ok": True, **research.merge_and_rank(run, {"candidates": hits()}, args["queries"], now=None)}
        assert name == "research_capture"
        queued.extend(args["keys"])
        return {"ok": True, "queued": [], "already": [], "skipped": [], "eta": {}}

    ns = cli.parser().parse_args(["research", "Tides", "--max", "1", "--sort", "outlier",
                                  "--yes", "--no-wait", *FLAGS])
    result = cli.research_command(ns, SimpleNamespace(DATA_ROOT=tmp_path), call_tool=local_tool,
                                  progress=lambda _: None)
    assert result["discovery"]["matching_urls"] == [url("g"), url("h")]
    assert queued == ["yt:" + "g" * 11]


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.isolation, "data_root", lambda _: tmp_path)
    client = Mock(failure=None, video_lookups=0, requests=0)
    data = {"a": (1200, 400), "b": (29999, 10000), "c": (9000, None), "d": (9000, 0),
            "e": (999999, 250000), "f": (None, 400), "g": (29, 100)}

    def lookup(ids):
        client.video_lookups += len(ids)
        client.requests += 1
        return {i: ({"alive": True, "views": data[i[0]][0], "subscribers": data[i[0]][1]}
                    if i[0] in data else {"alive": False, "code": "not_found"}) for i in ids}

    client.lookup.side_effect = lookup
    monkeypatch.setattr(youtube_metadata, "configured_client", lambda: client)
    monkeypatch.setattr(cli, "backend", lambda: pytest.fail("unexpected backend"))
    return client


def test_check_keeps_rows_order_exits_and_explains_actual_counts(api, capsys):
    links = [url(c) for c in "abcdefz"] + ["https://youtu.be/" + "a" * 11, "bad link"]
    assert cli.main(["check", *links, *FLAGS, "--fail-on-dead"]) == 3
    payload = json.loads(capsys.readouterr().out)
    assert [r["url"] for r in payload["results"]] == links
    assert [r["filter_status"] for r in payload["results"]] == [
        "match", "no_match", "unknown", "unknown", "no_match", "unknown", "no_match", "match", "no_match"]
    assert payload["results"][0]["outlier_score"] == 1.2
    assert payload["results"][1]["outlier_score"] == 3
    assert payload["matching_urls"] == [url("a")]
    assert payload["summary"]["youtube_lookups"] == 7 and api.lookup.call_count == 1
    text = cli.check_text(payload).splitlines()
    assert len(text) == len(links) + 1
    for line, row in zip(text, payload["results"]):
        assert row["filter_status"].replace("_", " ") in line and row["filter_reason"] in line
    assert "3" in text[1] and "subscriber" in text[2] and "zero" in text[3] and "250,000" in text[4]
    assert cli.main(["check", *links, *FLAGS, "--max", "1"]) == 4
    assert json.loads(capsys.readouterr().out)["results"][1]["filter_status"] == "unknown"


def test_independent_flags_decimal_boundary_and_defaults(api, capsys):
    assert cli.main(["check", url("a")]) == 0
    plain = json.loads(capsys.readouterr().out)
    assert "filter_status" not in plain["results"][0] and "matching_urls" not in plain
    assert cli.main(["check", url("g"), "--min-views-per-subscriber", "0.29"]) == 0
    assert json.loads(capsys.readouterr().out)["matching_urls"] == [url("g")]
    assert cli.main(["check", url("f"), url("d"), "--under-subscribers", "401"]) == 0
    assert json.loads(capsys.readouterr().out)["matching_urls"] == [url("f"), url("d")]


def test_filtered_check_text_keeps_every_input(api, capsys):
    assert cli.main(["check", url("a"), url("b"), url("d"), *FLAGS, "--text"]) == 0
    match, below, unknown, summary = capsys.readouterr().out.splitlines()
    assert "match | " in match and "1,200 views" in match and "400 subscribers" in match
    assert "no match | " in below and "below" in below
    assert "unknown | " in unknown and "zero" in unknown
    assert "3 YouTube lookups" in summary


@pytest.mark.parametrize("command", ["check", "research"])
def test_help_describes_boundaries(command, capsys):
    with pytest.raises(SystemExit):
        cli.parser().parse_args([command, "--help"])
    help_text = " ".join(capsys.readouterr().out.split())
    assert "--under-subscribers" in help_text and "fewer than" in help_text
    assert "--min-views-per-subscriber" in help_text and "at least" in help_text
