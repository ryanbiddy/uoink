"""Search refresh must not bless unrelated registry or protocol changes."""
import copy
import json
from pathlib import Path

import pytest

from tests.update_mcp_wire_goldens import refresh_search


@pytest.mark.parametrize("change", ["other_tool", "annotations", "prompt_instructions",
                                    "prompt_contract", "structured_content", "is_error"])
def test_search_refresh_refuses_non_search_changes(change):
    golden = json.loads((Path(__file__).parent / "fixtures/mcp_wire/sdk1.json").read_text(encoding="utf-8"))
    live = copy.deepcopy(golden)
    if change == "other_tool":
        live["tools"][0]["description"] = "changed"
    elif change == "annotations":
        next(t for t in live["tools"] if t["name"] == "search_clips")["annotations"]["readOnlyHint"] = False
    elif change == "prompt_instructions":
        live["prompt"]["messages"][0]["content"]["text"] = "changed"
    elif change == "prompt_contract":
        content = live["prompt"]["messages"][1]["content"]
        content["text"] = content["text"].replace("phase4-v1-2026-09-08", "changed")
    elif change == "structured_content":
        live["success"]["structuredContent"] = {"ok": True}
    else:
        live["success"]["isError"] = True
    original = copy.deepcopy(golden)
    with pytest.raises(AssertionError):
        refresh_search(golden, live["tools"], live["prompt"], live["success"])
    assert golden == original



def _reviewed_case():
    base = {"tools": [{"name": "read", "description": "Old text", "annotations": {},
                       "inputSchema": {"required": ["slug"], "additionalProperties": False,
                                       "properties": {"slug": {"type": "string"},
                                                      "mode": {"type": "string", "enum": ["short"]}}}}],
            "prompt": {"text": "Keep me."}}
    live = copy.deepcopy(base["tools"])
    live[0]["description"] = "New text"
    inputs = live[0]["inputSchema"]["properties"]
    inputs["full"] = {"type": "boolean", "default": False, "description": "Read all."}
    inputs["mode"]["enum"].append("long")
    changes = {"read": {"add": {"full": {"type": "boolean", "default": False}},
                        "extend": {"mode": ["long"]}}}
    return base, live, changes


def test_reviewed_refresh_changes_only_named_additions_and_descriptions():
    from tests.update_mcp_wire_goldens import refresh_reviewed_inputs
    base, live, changes = _reviewed_case()
    assert refresh_reviewed_inputs(base, live, changes) == {**base, "tools": live}
    assert (base, live, changes) == _reviewed_case()


@pytest.mark.parametrize("change", [
    "name", "annotation", "outputs", "required", "new_required", "default", "new_field",
    "removed", "extra_enum", "old_enum", "wrong_case", "misspelled", "duplicate", "empty",
])
def test_reviewed_refresh_rejects_unexplained_differences(change):
    from tests.update_mcp_wire_goldens import refresh_reviewed_inputs
    base, live, changes = _reviewed_case()
    inputs = live[0]["inputSchema"]
    fields = inputs["properties"]
    if change == "name":
        live[0]["name"] = "changed"
    elif change == "annotation":
        live[0]["annotations"]["readOnlyHint"] = True
    elif change == "outputs":
        live[0]["outputSchema"] = {}
    elif change == "required":
        inputs["required"].clear()
    elif change == "new_required":
        inputs["required"].append("full")
    elif change == "default":
        fields["full"]["default"] = 0
    elif change == "new_field":
        fields["another"] = {"type": "integer"}
    elif change == "removed":
        del fields["slug"]
    elif change == "extra_enum":
        fields["mode"]["enum"].append("other")
    elif change == "old_enum":
        fields["mode"]["enum"][0] = "tiny"
    elif change == "wrong_case":
        changes["Read"] = changes.pop("read")
    elif change == "misspelled":
        changes["read"]["extras"] = {}
    elif change == "duplicate":
        changes["read"]["extend"]["mode"].append("short")
    else:
        changes.clear()
    with pytest.raises(ValueError):
        refresh_reviewed_inputs(base, live, changes)
    assert base == _reviewed_case()[0]
