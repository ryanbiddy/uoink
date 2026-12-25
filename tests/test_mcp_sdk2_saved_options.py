"""A stock MCP client must accept the 3.21 inputs and read the bounded responses."""
import json
import sys

import anyio
from mcp import Client
from mcp.client.stdio import StdioServerParameters
import pytest

import index
from tests.mcp_wire import ROOT, isolated_env
from tests.test_shelf_audit import save


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_sdk_client_reads_saved_text_and_keeps_sponsor_times(tmp_path, mode):
    profile = tmp_path / "profile"
    output = profile / "output"
    output.mkdir(parents=True)
    text = "Saved words. " * 3980
    with index.Index.open(profile / "index.db") as idx:
        corpus, _ = save((profile, output, idx), "large")
        corpus.write_bytes(text.encode())
        words, sidecar = save((profile, output, idx), "timed", metadata={"has_transcript_words": True, "duration_seconds": 14})
        cues = [{"start": 1, "end": 5, "text": "Coastal voucher."},
                {"start": 8, "end": 13, "text": "Coastal harbor."}]
        transcript = " ".join(cue["text"] for cue in cues)
        words.write_bytes(transcript.encode())
        sidecar.write_text(json.dumps({
            "video_id": "timed", "transcript": cues,
            "source_chapters": [{"start_time": 1, "end_time": 5, "title": "Sponsor"}],
        }), encoding="utf-8")
        idx.upsert_yoink(idx.get_yoink("timed"), content=transcript)
        idx.insert_citations("timed", [{"kind": "transcript_chunk", "seq": 0,
                                        "timestamp_start": 1, "timestamp_end": 13, "text": transcript}])

    async def check():
        launch = StdioServerParameters(command=sys.executable, args=["-B", "-P", str(ROOT / "uoink_mcp.py")],
                                       env=isolated_env(tmp_path), cwd=tmp_path)
        with anyio.fail_after(35):
            async with Client(launch, mode=mode, read_timeout_seconds=12) as client:
                listing = await client.list_tools()
                schemas = {tool.name: tool.input_schema for tool in listing.tools}
                assert len(schemas) == 100
                assert schemas["get_uoink_corpus"]["properties"]["full"]["type"] == "boolean"
                assert "captions" in schemas["uoink_video"]["properties"]["detail"]["enum"]
                assert "skip_sponsors" in schemas["search_clips"]["properties"]
                denied = await client.call_tool("get_uoink_corpus", {"slug": "large"})
                assert denied.is_error and "Saved words." not in denied.content[0].text
                refusal = json.loads(denied.content[0].text)
                assert refusal["code"] == "full_required" and refusal["limit_bytes"] == 49152
                accepted = await client.call_tool("get_uoink_corpus", {"slug": "large", "full": True})
                assert not accepted.is_error
                assert json.loads(accepted.content[0].text)["corpus_md"] == text
                matches = await client.call_tool("search_clips", {
                    "query": "coastal", "mode": "keyword", "skip_sponsors": True,
                })
                assert not matches.is_error
                body = json.loads(matches.content[0].text)
                assert body["skip_sponsors"] and "voucher" not in str(body)
                item, = body["results"]
                assert item["timestamp_seconds"] == 8
                assert item["passage"]["text"] == "Coastal harbor."
                assert item["completeness"] == "complete" and not item["missing"]

    anyio.run(check)
