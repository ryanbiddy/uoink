"""A research preview and --yes must give the queue identical permissions."""
import io
import json
from unittest.mock import patch
import shlex

import pytest

import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_research_capture import candidate, helper, run_with, save_library


def _research(helper, rows, flags, *, confirm):
    run = run_with(helper, rows)
    messages = []

    def call(name, args):
        if name == "research_start":
            return {"ok": True, "run_id": run["run_id"]}
        if name == "research_discover":
            return {"ok": True, "candidates": rows}
        assert name == "research_capture"
        return tools.call_tool(name, args)

    ns = cli.parser().parse_args(["research", "Agent evals", "--no-wait", *flags, *(["--yes"] if confirm else [])])
    result = cli.research_command(ns, helper.server, call_tool=call, stdin=io.StringIO(), progress=messages.append)
    assert result["ok"], result
    if confirm:
        return result["capture"], messages
    assert not result["captured"] and not helper.idx.list_pending()
    command = result["next_step"].split("Continue this run with: ", 1)[1].split(". Use --yes", 1)[0]
    args = parse_preview(command)
    assert args == result["capture_args"]
    return tools.call_tool("research_capture", args), messages


def parse_preview(command):
    words = shlex.split(command)
    body = ""
    if words[0] == "echo":
        assert words[2] == "|"
        body = words[1] + "\r\n"
        words = words[3:]
    assert words[:3] == ["uoink", "call", "research_capture"]
    with patch("sys.stdin", io.StringIO(body)):
        return cli.arguments(cli.parser().parse_args(words[1:]))


@pytest.mark.parametrize("windows", [True, False])
def test_resume_is_portable_even_when_shell_discards_nested_quotes(windows):
    # Windows PowerShell 5 drops embedded quotes before the .cmd file sees
    # the args. The JSON must stay intact, including untrusted library ids.
    args = {"run_id": "rr_20261211010203_12345678",
            "keys": ["yt:abcdefghijk", "lib:Ryan's episode | & %USER% (1) ☀"],
            "saved_keys": ["lib:Ryan's episode | & %USER% (1) ☀"]}
    command = cli._research_resume_command(args, windows=windows)
    if windows:
        assert command.endswith(" | uoink call research_capture --args-file -")
        assert "'" not in command.split("'", 1)[1].rsplit("'", 1)[0]
        assert command.isascii()
    assert parse_preview(command) == args


def test_call_can_take_one_strict_object_on_stdin(capsys, monkeypatch):
    ns = cli.parser().parse_args(["call", "research_capture", "--args-file", "-"])
    data = {"keys": ["lib:a \\ note", "lib:quoted \"word\""]}
    monkeypatch.setattr("sys.stdin", io.StringIO("\ufeff" + json.dumps(data)))
    assert cli.arguments(ns) == data
    for bad in ["", "[]", "not json", '{} {}', '{"keys": [], "keys": []}', '{"a": NaN}']:
        monkeypatch.setattr("sys.stdin", io.StringIO(bad))
        with pytest.raises(cli.UsageError):
            cli.arguments(ns)
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("confirm", [True, False])
@pytest.mark.parametrize("sort", ["score", "outlier"])
def test_cli_library_only_does_not_download_a_stale_transcript(helper, confirm, sort):
    ready, empty, removed = [candidate(n, in_library=True, score=n) for n in (2, 3, 4)]
    save_library(helper, ready)
    save_library(helper, empty, transcript=False)
    save_library(helper, removed, deleted=True)
    result, messages = _research(helper, [removed, empty, ready], ["--sources", "library", "--sort", sort],
                                 confirm=confirm)
    assert result["ok"] and not result["queued"] and not helper.idx.list_pending(), result
    assert result["asr_minutes_committed"] == 0
    assert [c["key"] for c in result["already"]] == [ready["key"]]
    assert {c["key"]: c["reason"] for c in result["skipped"]} == {
        c["key"]: "saved_transcript_unavailable" for c in (empty, removed)}
    if confirm:
        assert not any("Capture queued" in m for m in messages)
        assert any("1 saved transcript" in m for m in messages)


@pytest.mark.parametrize("confirm", [True, False])
def test_cli_mixed_selection_only_downloads_new_picks_in_preview_order(helper, confirm):
    stale = candidate(5, in_library=True, score=4, outlier_score=8)
    fresh = candidate(6, score=1, outlier_score=11)
    other = candidate(7, score=15, outlier_score=1)
    save_library(helper, stale, transcript=False)
    result, _ = _research(helper, [other, stale, fresh],
                          ["--sources", "library,youtube", "--max", "2", "--sort", "outlier"], confirm=confirm)
    assert [c["key"] for c in result["queued"]] == [fresh["key"]]
    assert [(c["key"], c["reason"]) for c in result["skipped"]] == [
        (stale["key"], "saved_transcript_unavailable")]
    assert len(helper.idx.list_pending()) == 1


def test_preview_can_round_trip_a_library_key_with_an_apostrophe(helper):
    unusual = candidate(8, key="lib:Ryan's episode", in_library=True)
    result, _ = _research(helper, [unusual], ["--sources", "library", "--sort", "outlier"], confirm=False)
    assert [(c["key"], c["reason"]) for c in result["skipped"]] == [
        (unusual["key"], "saved_transcript_unavailable")]
