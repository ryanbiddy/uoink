"""Saved-link lookup through the public CLI, stdio, and local HTTP transports."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

import uoink_mcp_tools as registry
from tests.mcp_wire import ROOT, HttpClient, StdioClient, isolated_env, rpc
from tests.test_agent_has import YT, library


NAME = "uoink_has"
URLS = [f"https://youtu.be/{YT}?si=fixture", "https://twitter.com/i/status/123",
        "https://example.test/missing", "no link"]


@pytest.fixture
def env(tmp_path, library):
    environment = isolated_env(tmp_path)
    shutil.copyfile(library, Path(environment["UOINK_ISOLATED_PROFILE"]) / "index.db")
    return environment


@pytest.fixture(params=["full", "core"])
def stdio(tmp_path, env, request):
    env["UOINK_MCP_TOOLSET"] = request.param
    with StdioClient([sys.executable, str(ROOT / "uoink_cli.py"), "mcp"], tmp_path, env) as client:
        client.initialize()
        yield client


def cli(env, *args):
    run = subprocess.run([sys.executable, str(ROOT / "uoink_cli.py"), *args],
                         env=env, capture_output=True, text=True, timeout=30)
    return run.returncode, json.loads(run.stdout)


def call(client, args, request_id=3):
    return client.request(request_id, "tools/call", {"name": NAME, "arguments": args})["result"]


def test_full_and_core_only():
    names = registry.stdio_tool_names("full")
    assert len(names) == 100 and names[40] == NAME
    assert list(registry.TOOL_REGISTRY)[-1] == NAME
    core = registry.stdio_tool_names("core")
    assert len(core) == 42 and core[40] == NAME
    for mode, count in (("search", 9), ("research", 7)):
        subset = registry.stdio_tool_names(mode)
        assert len(subset) == count and NAME not in subset
    assert registry.TOOL_REGISTRY[NAME].rate_limiter is not None


def test_stdio_schema(stdio):
    tool = stdio.request(2, "tools/list")["result"]["tools"][40]
    assert tool["name"] == NAME and tool["title"] == "Check saved links"
    schema = tool["inputSchema"]
    assert schema["required"] == ["urls"] and schema["additionalProperties"] is False
    urls = schema["properties"]["urls"]
    assert (urls["type"], urls["minItems"], urls["maxItems"]) == ("array", 1, 100)
    item = urls["items"]
    assert (item["type"], item["minLength"], item["maxLength"]) == ("string", 1, 2048)
    assert schema["properties"]["shelf"]["type"] == "string"
    for key, value in {"readOnlyHint": True, "destructiveHint": False,
                       "idempotentHint": True, "openWorldHint": False}.items():
        assert tool["annotations"][key] is value


@pytest.mark.parametrize("shelf,saved", [(None, [True, True, False, False]),
                                         ("Media", [False, True, False, False])])
def test_stdio_matches_cli_without_writing(stdio, env, shelf, saved):
    args = {"urls": URLS}
    options = []
    if shelf:
        args["shelf"] = shelf
        options = ["--shelf", shelf]
    status, expected = cli(env, "has", *URLS, *options)
    assert status == 3
    profile = Path(env["UOINK_ISOLATED_PROFILE"])
    before = set(profile.iterdir())
    assert not {profile / "index.db-shm", profile / "index.db-wal"} & before
    index = profile / "index.db"
    index_before = (index.stat().st_mtime_ns, index.read_bytes())
    reply = call(stdio, args)
    assert not reply["isError"]
    payload = json.loads(reply["content"][0]["text"])
    assert payload.pop("untrusted_content") == registry.UNTRUSTED_CONTENT_NOTICE
    assert payload == expected
    assert [row["saved"] for row in payload["results"]] == saved
    assert set(profile.iterdir()) == before
    assert (index.stat().st_mtime_ns, index.read_bytes()) == index_before


INVALID = [({}, "urls", "invalid_arguments"), ({"urls": []}, "urls", "invalid_arguments"),
           ({"urls": [YT] * 101}, "urls", "invalid_arguments"), ({"urls": [1]}, "urls", "invalid_arguments"),
           ({"urls": [""]}, "urls", "invalid_arguments"), ({"urls": ["x" * 2049]}, "urls", "invalid_arguments"),
           ({"urls": [YT], "extra": 1}, "extra", "invalid_arguments"),
           ({"urls": [YT], "shelf": "bad/name"}, "shelf", "invalid_shelf")]


def test_invalid_calls_leave_stdio_usable(stdio):
    for request_id, (args, field, code) in enumerate(INVALID, 10):
        reply = call(stdio, args, request_id)
        payload = json.loads(reply["content"][0]["text"])
        assert reply["isError"] and payload["ok"] is False and payload["code"] == code, args
        assert field in payload["error"], args
    assert not call(stdio, {"urls": [YT]}, 30)["isError"]


def test_unreadable_index(stdio, env):
    (Path(env["UOINK_ISOLATED_PROFILE"]) / "index.db").write_bytes(b"invalid fixture index")
    reply = call(stdio, {"urls": [YT]})
    payload = json.loads(reply["content"][0]["text"])
    assert reply["isError"] and payload["ok"] is False and payload["code"] == "library_unreadable"


def test_stdio_reports_when_a_complete_batch_cannot_fit(stdio):
    # The largest batch of ordinary links is answered in full.
    reply = call(stdio, {"urls": [URLS[1]] * 100})
    payload = json.loads(reply["content"][0]["text"])
    assert not reply["isError"] and len(payload["results"]) == 100 and payload["summary"]["saved"] == 100
    # Long links echo back in the answer; when it cannot fit, say so instead of trimming rows.
    reply = call(stdio, {"urls": ["https://example.test/" + "a" * 2000] * 20}, request_id=4)
    payload = json.loads(reply["content"][0]["text"])
    assert reply["isError"] and payload["code"] == "result_too_large" and "results" not in payload


def test_call_returns_success_for_missing(env):
    profile = Path(env["UOINK_ISOLATED_PROFILE"])
    before = set(profile.iterdir())
    status, payload = cli(env, "call", NAME, "--args", json.dumps({"urls": URLS}))
    assert status == 0 and payload["ok"] and payload["summary"]["missing"] == 2
    assert set(profile.iterdir()) == before


def test_http_mcp_and_openapi(tmp_path, env):
    args = {"urls": URLS}
    with HttpClient(tmp_path) as client:
        status, listing = client.post(rpc(1, "tools/list"))
        assert status == 200 and listing["result"]["tools"][40]["name"] == NAME
        status, reply = client.post(rpc(2, "tools/call", {"name": NAME, "arguments": args}))
        assert status == 200 and not reply["result"]["isError"]
        answer = reply["result"]["structuredContent"]
        expected = cli(env, "has", *URLS)[1]
        assert {k: v for k, v in answer.items() if k != "untrusted_content"} == expected
        assert answer["untrusted_content"] == registry.UNTRUSTED_CONTENT_NOTICE
        status, rest = client.post(args, path="/tools/" + NAME)
        assert status == 200 and rest == {"ok": True, "result": answer}
        # Arguments the schema rejects stop at the door and never reach the tool.
        for bad, field, code in INVALID:
            if code == "invalid_arguments":
                status, refused = client.post(bad, path="/tools/" + NAME)
                assert status == 400 and field in json.dumps(refused), bad
