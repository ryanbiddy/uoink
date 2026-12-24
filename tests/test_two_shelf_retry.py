"""A shelf change can leave media bindings to be refreshed at publication retry."""
import json
from pathlib import Path

import pytest

import library_lookup
import server
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests import test_transcript_only_capture as video
from tests.test_connected_library import capture, exchange, machine
from tests.test_light_and_complete import video_env, video_fixture
from tests.test_light_queue_resume import library
from uoink_core.connected_store import Catalog


@pytest.mark.parametrize("action", ["retry", "add_shelf"])
def test_keep_the_other_computers_transcript(library, tmp_path, monkeypatch, capsys, action):
    key = "showep00001"
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: library.root)
    monkeypatch.setattr(video, "SRT", "".join(
        f"{i+1}\n00:00:{10*i:02},000 --> 00:00:{10*i+9:02},000\nTide number {i}\n\n"
        for i in range(4)))

    def save(shelf):
        assert cli.main(["capture", video.URL, "--light", "--shelf", shelf]) == 0
        assert json.loads(capsys.readouterr().out)["completeness"] == "complete"

    save("Tides")
    if action == "retry":
        save("Pools")
    row = library.idx.get_yoink(key)
    side = Path(row["sidecar_path"])
    saved = json.loads(side.read_bytes())
    assert "source_chapters" in saved and len(saved["transcript"]) == 4
    a = Catalog(library.idx, library.root, (server.DESKTOP_ROOT,), "a" * 32)
    b = machine(tmp_path, "b")
    try:
        a.refresh()
        exchange(a, b)
        assert len(b.read(key)["cues"]) == 4
        path = capture(b, key, words="Tides") / "source.json"
        data = json.loads(path.read_bytes())
        data["transcript"] = [dict(start=i*10, end=i*10+9, text=f"Tide number {i}") for i in range(180)]
        path.write_text(json.dumps(data), encoding="utf-8")
        b.refresh()
        exchange(a, b)

        def check_long():
            for peer in (a, b):
                assert len(peer.read(key)["cues"]) == 180
                assert peer.search("Tide number 179")["total"] == 1

        check_long()
        before = a.changes(0)
        if action == "add_shelf":
            assert "Pools" not in b.read(key)["shelves"]
            save("Pools")
        else:
            receipt = server._schedule_publication_retry(
                side.parent, saved, Path(row["corpus_path"]), {"id": key}, markdown_index_attempted=True)
            assert server._retry_publication_one()
            outcome = library.root / "publication-retries" / (receipt + ".result.json")
            assert json.loads(outcome.read_bytes())["status"] == "succeeded"
            assert not server._retry_publication_one()
            current = json.loads(side.read_bytes())
            assert current["media_depth"]["media_revision"] != saved["media_depth"]["media_revision"]
        assert a.refresh() == {"indexed": 1, "skipped": []}
        exchange(a, b)
        check_long()
        for peer in (a, b):
            assert {"Tides", "Pools"} <= set(peer.read(key)["shelves"])
        if action == "retry":
            assert a.changes(0) == before
        else:
            assert [e["field"] for e in a.changes(before[-1]["seq"])] == ["shelf:pools"]
        assert a.refresh() == {"indexed": 0, "skipped": []}
    finally:
        b.idx.close()
