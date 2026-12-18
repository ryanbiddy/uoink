"""Fail closed on drift between the registry and shipped stdio inventories.

Uses only the standard library and registry schemas, so both static CI jobs
can run it without installing the MCP SDK or importing the helper.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uoink_mcp_tools as tools  # noqa: E402


def literal_pin(path: str, name: str):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
    assert len(nodes) == 1, f"{path}: missing or duplicate {name}"
    return ast.literal_eval(nodes[0].value)


def check() -> None:
    names = tools.stdio_tool_names()
    assert len(names) == len(set(names)) == len(tools.TOOL_REGISTRY) == 100
    assert all(tools.OUTPUT_SCHEMAS[n]["properties"]["shelves"]["items"]["type"] == "string"
               for n in tools.SHELF_SAVE_TOOLS)
    assert names[:42] == tools.CORE_STDIO_TOOLS
    assert names[35:42] == ("get_transcript", "uoink_x", "uoink_page", "uoink_note",
                            "uoink_reddit_thread", "uoink_has", "add_monitored_playlist")
    assert tools.stdio_tool_names("core") == tools.CORE_STDIO_TOOLS
    assert len(set(tools.SEARCH_STDIO_TOOLS)) == 9 and set(tools.SEARCH_STDIO_TOOLS) <= set(names), "search toolset drift"
    research = tuple(n for n in tools.TOOL_REGISTRY if n.startswith("research_")) + ("uoink_url",)
    assert tools.stdio_tool_names("research") == research and len(research) == 7
    doc = (ROOT / "docs/v2-mcp.md").read_text(encoding="utf-8")
    headings = re.findall(r"^### ([a-z][a-z_]+)$", doc, re.M)
    assert len(headings) == len(names) and set(headings) == set(names), "tool reference drift"
    manifest = json.loads((ROOT / ".mcpb/manifest.json").read_text(encoding="utf-8"))
    assert manifest["server"]["mcp_config"]["env"]["UOINK_MCP_TOOLSET"] == "core"
    assert [t["name"] for t in manifest["tools"]] == list(tools.CORE_STDIO_TOOLS), "MCPB inventory/order drift"
    stale = [t["name"] for t in manifest["tools"]
             if t["description"] != tools.TOOL_REGISTRY[t["name"]].description]
    if stale:
        raise AssertionError(
            f"MCPB description drift in .mcpb/manifest.json: {', '.join(stale)}. "
            "Review the registry and input schemas before refreshing metadata. See docs/GLAMA-BUILD.md."
        )
    assert literal_pin("tests/test_c01_mcp_stdio.py", "CANONICAL_STDIO_TOOLS") == set(names)
    assert literal_pin("tests/test_c01_mcp_stdio.py", "CORE_STDIO_TOOLS") == names[:42]
    assert literal_pin("scripts/install_receipt/p4_common.py", "EXPECTED_STDIO_TOOLS") == names
    hints = {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
    for name, spec in tools.TOOL_REGISTRY.items():
        assert spec.name == name and spec.title and spec.title.strip(), name
        assert set(spec.annotations or {}) == hints, name
        assert all(type(v) is bool for v in spec.annotations.values()), name
    for path in ("README.md", "CHANGELOG.md"):
        text = (ROOT / path).read_text(encoding="utf-8")
        pattern = r"MCP server[^\n]*?\b(\d+)\s+tools\b"
        if path == "CHANGELOG.md":
            # History is immutable. Unreleased states the count when it
            # changes; otherwise the current release's statement must hold.
            sections = re.split(r"^## (?=\[)", text, maxsplit=3, flags=re.M)[1:]
            assert sections, "CHANGELOG.md: missing release heading"
            text = sections[0]
            if text.startswith("[Unreleased]") and not re.search(pattern, text, re.I):
                text = sections[1] if len(sections) > 1 else ""
        counts = [int(n) for n in re.findall(pattern, text, re.I)]
        assert counts and all(n == len(names) for n in counts), (path, counts)
    print(f"MCP inventory OK: full={len(names)}, core=42, search=9, research={len(research)}; docs, bundle, receipt and metadata agree")


if __name__ == "__main__":
    check()
