"""Explicit wire baseline regeneration, never run automatically by pytest.

Run with the repository on PYTHONPATH and an isolated parent environment:
    python -B tests/update_mcp_wire_goldens.py
The full protocol baseline still requires SDK 1.28.1. On SDK 2, the default
refresh only appends new tools and prompts after checking that every existing
entry is unchanged. It preserves all other protocol fixtures. Search-only refresh is:
    python -B tests/update_mcp_wire_goldens.py --search-only
This uses the real stdio server with a disposable seeded library. It updates
only the four search tools' schemas/descriptions and the embedded search data
in prompt/success. Protocol envelopes and every other baseline entry are kept.
The modern fixture contains requests only and shares these expected results.
For documentation changes on either supported SDK, use:
    python -B tests/update_mcp_wire_goldens.py --metadata-only
This refreshes all tool metadata after rejecting any input contract or inventory
change and synchronizes the bundle's tool descriptions. All non-tool protocol
fixtures remain unchanged. To apply reviewed optional properties and enum additions:
    python -B tests/update_mcp_wire_goldens.py --reviewed-inputs PATH
The supplied review must explain the entire structural difference. See docs/GLAMA-BUILD.md.
Review the fixture diff. Only VERSION and the platform capability notice are
substituted by the tests; schemas and all other text are exact comparisons.
"""
import argparse
import copy
import importlib.metadata
import json
from pathlib import Path
import tempfile

from uoink_mcp_tools import CORE_STDIO_TOOLS, without_descriptions

from tests.mcp_wire import ROOT, HttpClient, StdioClient, initialize_request, registry_golden, rpc
from tests.mcp_wire_fixtures import seed_library


SEARCH_TOOLS = {"search_uoinks", "search_clips", "search_library", "find_mentions"}


def refresh_inventory(golden, tools):
    """Append tools without blessing changes to existing wire contracts."""
    previous = golden["tools"]
    assert len(tools) >= len(previous), "Inventory refresh cannot remove tools"
    assert tools[:len(previous)] == previous, "Existing tool metadata or order changed"
    assert len({tool["name"] for tool in tools}) == len(tools), "Duplicate tool names"
    updated = copy.deepcopy(golden)
    updated["tools"].extend(copy.deepcopy(tools[len(previous):]))
    return updated


def update_inventory_only():
    target = Path(__file__).parent / "fixtures/mcp_wire/sdk1.json"
    golden = json.loads(target.read_text(encoding="utf-8"))
    scratch = ROOT / "_scratch/research-wire"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        with StdioClient.launch(directory) as client:
            client.initialize()
            tools = client.request(2, "tools/list")["result"]["tools"]
            assert tools == registry_golden(), "Wire registry differs from product schemas"
            prompts = client.request(3, "prompts/list")["result"]["prompts"]
    updated = refresh_inventory(golden, tools)
    previous_prompts = golden["prompts"]["prompts"]
    assert prompts[:len(previous_prompts)] == previous_prompts, "Existing prompt metadata or order changed"
    from library_prompts import PROMPTS
    from research_playbooks import PLAYBOOKS
    from research import PROMPTS as RESEARCH_PROMPTS
    assert prompts == list((*PROMPTS, *PLAYBOOKS, *RESEARCH_PROMPTS))
    updated["prompts"]["prompts"] = prompts
    target.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Inventory refresh: {len(tools)} tools, {len(prompts)} prompts; existing entries and other fixtures unchanged")


def refresh_metadata(golden, tools):
    """Refresh documentation only; reject any input-contract or inventory drift."""
    updated = copy.deepcopy(golden)
    assert [t["name"] for t in tools] == [t["name"] for t in golden["tools"]]
    for old, live in zip(golden["tools"], tools):
        assert without_descriptions(old["inputSchema"]) == without_descriptions(live["inputSchema"]), old["name"]
        allowed = {"description", "title", "annotations", "inputSchema", "outputSchema"}
        assert {k: v for k, v in old.items() if k not in allowed} == {
            k: v for k, v in live.items() if k not in allowed}, old["name"]
    updated["tools"] = copy.deepcopy(tools)
    return updated


def refresh_reviewed_inputs(golden, tools, changes):
    """Apply the reviewed additions to a copy, then require an exact live match."""
    baseline = copy.deepcopy(golden["tools"])
    by_name = {item["name"]: item["inputSchema"] for item in baseline}
    if not isinstance(changes, dict) or not changes or len(by_name) != len(baseline):
        raise ValueError("Expected a review of named input changes and unique tools")
    for name, review in changes.items():
        if name not in by_name or not isinstance(review, dict) or set(review) - {"add", "extend"}:
            raise ValueError(f"Unexpected tool or operation for {name}")
        add, extend = review.get("add", {}), review.get("extend", {})
        if not (isinstance(add, dict) and isinstance(extend, dict) and (add or extend)):
            raise ValueError(f"Expected additions for {name}")
        schema = by_name[name]
        properties = schema["properties"]
        for field, values in extend.items():
            choices = properties.get(field, {}).get("enum")
            if (not isinstance(choices, list) or not isinstance(values, list) or not values
                    or any(not isinstance(v, str) or v in choices for v in values)
                    or len(set(values)) != len(values)):
                raise ValueError(f"Expected new enum strings for {name}.{field}")
            choices.extend(values)
        for field, spec in add.items():
            if (field in properties or field in schema.get("required", ())
                    or not isinstance(spec, dict) or not spec):
                raise ValueError(f"Expected a new optional property for {name}.{field}")
            properties[field] = copy.deepcopy(spec)

    def contract(inventory):
        compared = copy.deepcopy(inventory)
        for tool in compared:
            tool.pop("description", None)
            tool["inputSchema"] = without_descriptions(tool["inputSchema"])
        # JSON distinguishes a boolean false from the number zero.
        return json.dumps(compared, sort_keys=True, allow_nan=False)

    if contract(baseline) != contract(tools):
        raise ValueError("Live tools differ from the reviewed inputs. No files written.")
    return {**copy.deepcopy(golden), "tools": copy.deepcopy(tools)}


def update_metadata_only(review_file=None):
    target = Path(__file__).parent / "fixtures/mcp_wire/sdk1.json"
    golden = json.loads(target.read_text(encoding="utf-8"))
    scratch = ROOT / "_scratch/tdqs-wire"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        with StdioClient.launch(directory) as client:
            client.initialize()
            tools = client.request(2, "tools/list")["result"]["tools"]
            assert tools == registry_golden(), "Wire registry differs from product schemas"
            client.save(scratch / "metadata-generation-stdio.jsonl")
    if review_file is None:
        updated = refresh_metadata(golden, tools)
    else:
        changes = json.loads(review_file.read_text(encoding="utf-8"))
        updated = refresh_reviewed_inputs(golden, tools, changes)
    manifest_path = ROOT / ".mcpb/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert [t["name"] for t in manifest["tools"]] == list(CORE_STDIO_TOOLS)
    descriptions = {tool["name"]: tool["description"] for tool in tools}
    for bundled in manifest["tools"]:
        bundled["description"] = descriptions[bundled["name"]]
    target.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if review_file is None:
        print(f"Metadata-only refresh: {len(tools)} tools; input contracts and other wire fixtures unchanged")
    else:
        print(f"Reviewed input additions on {len(changes)} tools. Other wire fixtures unchanged.")


def refresh_search(golden, tools, prompt, success):
    """Return a narrow update; refuse changes outside search-owned fields."""
    updated = copy.deepcopy(golden)
    assert [t["name"] for t in tools] == [t["name"] for t in golden["tools"]]
    for old, live, target in zip(golden["tools"], tools, updated["tools"]):
        if old["name"] in SEARCH_TOOLS:
            for field in ("inputSchema", "description"):
                if target[field] != live[field]:
                    target[field] = live[field]
        assert target == live, f"Non-search tool change: {old['name']}"

    # Only the second prompt message's search data may change. Keep the
    # instructions, wrapper, contract versions, topic and message envelope exact.
    old_text = golden["prompt"]["messages"][1]["content"]["text"]
    new_text = prompt["messages"][1]["content"]["text"]
    opening = "<untrusted_uoink_library_context>\n"
    closing = "\n</untrusted_uoink_library_context>"
    old_prefix, old_body = old_text.split(opening)
    new_prefix, new_body = new_text.split(opening)
    old_body, old_suffix = old_body.split(closing)
    new_body, new_suffix = new_body.split(closing)
    assert (old_prefix, old_suffix) == (new_prefix, new_suffix)
    old_data, new_data = json.loads(old_body), json.loads(new_body)
    for field in ("hits", "hit_count", "next_step", "note", "omitted", "dropped_for_budget"):
        old_data.pop(field, None)
        new_data.pop(field, None)
    assert old_data == new_data, "Non-search prompt data changed"
    updated["prompt"]["messages"][1]["content"]["text"] = new_text
    assert updated["prompt"] == prompt, "Prompt envelope or instructions changed"

    old_data = json.loads(golden["success"]["content"][0]["text"])
    new_text = success["content"][0]["text"]
    new_data = json.loads(new_text)
    for field in ("results", "search_mode", "requested_mode", "fallback_reason"):
        old_data.pop(field, None)
        new_data.pop(field, None)
    assert old_data == new_data, "Non-search tool result data changed"
    updated["success"]["content"][0]["text"] = new_text
    assert updated["success"] == success, "Tool result envelope changed"
    return updated


def update_search_only():
    target = Path(__file__).parent / "fixtures/mcp_wire/sdk1.json"
    golden = json.loads(target.read_text(encoding="utf-8"))
    scratch = ROOT / "_scratch/sdk2/m2"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        seed_library(directory)
        with StdioClient.launch(directory) as client:
            client.initialize()
            tools = client.request(2, "tools/list")["result"]["tools"]
            assert tools == registry_golden(), "Wire registry differs from product schemas"
            prompt = client.request(3, "prompts/get", {
                "name": "consult-library", "arguments": {"topic": "absent-m2-topic"}})["result"]
            success = client.request(4, "tools/call", {
                "name": "search_clips", "arguments": {"query": "absent-m2-topic"}})["result"]
            client.save(scratch / "search-golden-generation-stdio.jsonl")
    updated = refresh_search(golden, tools, prompt, success)
    target.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    changed = [key for key in golden if updated[key] != golden[key]]
    print(f"Search-only refresh: {', '.join(changed) or 'no changes'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--reviewed-inputs", type=Path, metavar="PATH",
                       help="Accept only reviewed new optional fields and enum additions")
    modes.add_argument("--search-only", action="store_true",
                        help="Refresh only search data, allowed on SDK 2")
    modes.add_argument("--metadata-only", action="store_true",
                        help="Refresh tool documentation with structural input-contract checks")
    args = parser.parse_args()
    if args.metadata_only or args.reviewed_inputs is not None:
        update_metadata_only(args.reviewed_inputs)
        return
    if args.search_only:
        update_search_only()
        return
    if importlib.metadata.version("mcp").startswith("2."):
        update_inventory_only()
        return
    assert importlib.metadata.version("mcp") == "1.28.1", "Regenerate the protocol baseline on pinned SDK 1"
    import _platform
    from library_resources import TEMPLATES
    from library_prompts import PROMPTS
    from research_playbooks import PLAYBOOKS
    from research import PROMPTS as RESEARCH_PROMPTS

    scratch = ROOT / "_scratch/sdk2/m2"
    scratch.mkdir(parents=True, exist_ok=True)
    golden = {"tools": registry_golden()}
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        uri = seed_library(directory)
        with StdioClient.launch(directory) as client:
            golden["stdio_initialize"] = client.initialize()["result"]
            assert client.request(2, "tools/list")["result"]["tools"] == golden["tools"]
            cases = [
                ("templates", "resources/templates/list", None),
                ("prompts", "prompts/list", None),
                ("resource", "resources/read", {"uri": uri}),
                ("prompt", "prompts/get", {"name": "consult-library", "arguments": {"topic": "absent-m2-topic"}}),
                ("success", "tools/call", {"name": "search_clips", "arguments": {"query": "absent-m2-topic"}}),
                ("invalid", "tools/call", {"name": "get_playbook_input", "arguments": {}}),
            ]
            for n, (label, method, params) in enumerate(cases, 3):
                golden[label] = client.request(n, method, params)["result"]
            assert golden["templates"]["resourceTemplates"] == list(TEMPLATES)
            assert golden["prompts"]["prompts"] == list((*PROMPTS, *PLAYBOOKS, *RESEARCH_PROMPTS))
            golden["unknown_stdio"] = client.request(9, "m2/unknown")["error"]
            client.send_raw("{")
            golden["parser_notification"] = client.receive()
            client.send_raw(" " * 65537)
            golden["oversized"] = client.receive()
            client.save(scratch / "golden-generation-stdio.jsonl")
        with HttpClient(directory) as client:
            golden["http_initialize"] = client.post(initialize_request("2025-11-25"))[1]["result"]
            golden["http_token_refusal"] = client.post(rpc(2, "tools/list"), token=None)[1]
            golden["http_host_refusal"] = client.post(rpc(3, "tools/list"), host="attacker.invalid")[1]
            golden["unknown_http"] = client.post(rpc(4, "m2/unknown"))[1]["error"]
        for transport in ("stdio", "http"):
            init = golden[transport + "_initialize"]
            init["serverInfo"]["version"] = "${VERSION}"
            init["protocolVersion"] = "${LEGACY_VERSION}"
            notice = _platform.capability_notice()
            if notice:
                assert init["instructions"].endswith(notice)
                init["instructions"] = init["instructions"][:-len(notice)]
    target = Path(__file__).parent / "fixtures/mcp_wire/sdk1.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(golden, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {target}: 100 tools, 5 templates, 11 prompts, stdio and HTTP baseline")


if __name__ == "__main__":
    main()
