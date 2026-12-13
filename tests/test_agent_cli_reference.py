import re
from pathlib import Path

import pytest

import uoink_cli as cli
import uoink_mcp_tools as tools


@pytest.mark.parametrize("command", [[], ["call"], ["capture"], ["has"]])
def test_help_names_exit_codes_and_reference(command, capsys):
    with pytest.raises(SystemExit) as done:
        cli.parser().parse_args([*command, "--help"])
    assert done.value.code == 0
    assert any("Exit" in line and "docs/cli.md" in line for line in capsys.readouterr().out.splitlines())


def test_reference_covers_exit_and_error_constants():
    doc = (Path(__file__).resolve().parents[1] / "docs/cli.md").read_text(encoding="utf-8")
    assert {int(n): meaning for n, meaning in re.findall(r"^\| (\d) \| ([^|]+?) \|", doc, re.M)} == cli.EXIT_CODES
    codes = set(re.findall(r"^\| `([a-z_]+)` \|", doc.partition("## Save error codes")[2], re.M))
    assert codes == tools.SAVE_ERROR_CODES


def test_reference_names_each_tools_codes():
    doc = (Path(__file__).resolve().parents[1] / "docs/cli.md").read_text(encoding="utf-8")
    section = doc.split("## Codes by save tool", 1)[-1].split("## ", 1)[0]
    rows = re.findall(r"^\| `(uoink_\w+)` \| (.+?) \|$", section, re.M)
    assert {name for name, _ in rows} == tools.SINGLE_SAVE_TOOLS
    assert {name: set(re.findall(r"`([a-z_]+)`", codes)) for name, codes in rows} == tools.SAVE_ERROR_CODES_BY_TOOL


def test_reference_describes_saved_at():
    doc = (Path(__file__).resolve().parents[1] / "docs/cli.md").read_text(encoding="utf-8")
    assert "The format of `saved_at` follows the save type." in doc


def test_reference_lists_common_save_fields():
    doc = (Path(__file__).resolve().parents[1] / "docs/cli.md").read_text(encoding="utf-8")
    section = doc.split("## Single-save results", 1)[1].split("## ", 1)[0]
    fields = set(re.findall(r"^\| `([a-z_]+)` \|", section, re.M))
    assert "`shelves`" in section or '"shelves"' in section
    assert "`files_not_updated`" in section
    assert "partial" in fields
    assert fields == set(tools.OUTPUT_SCHEMAS["uoink_note"]["allOf"][0]["then"]["required"]) | {"ok"}


def test_reference_explains_light_saves_and_complete_lookups():
    root = Path(__file__).resolve().parents[1]
    reference = (root / "docs/cli.md").read_text(encoding="utf-8")
    for term in ("--light", "--complete", "agent_default_detail", "completeness",
                 "complete_only", "transcript", "thread", "video", "body", "unknown"):
        assert term in reference
    mcp_doc = (root / "docs/v2-mcp.md").read_text(encoding="utf-8")
    for tool in ("uoink_video", "uoink_url"):
        section = mcp_doc.split(f"### {tool}\n", 1)[1].split("\n### ", 1)[0]
        assert "detail=light" in section
        assert "detail=light" in tools.TOOL_REGISTRY[tool].description
        schema = tools.client_input_schema(tools.TOOL_REGISTRY[tool].input_schema, tool)
        assert "agent_default_detail" in schema["properties"]["detail"]["description"]
    for path in ("skills/uoink", "agent-kit/skills/uoink", "agent-kit/plugins/uoink/skills/uoink"):
        skill = (root / path / "SKILL.md").read_text(encoding="utf-8")
        assert "detail=light" in skill and "complete_only" in skill
