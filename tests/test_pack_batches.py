"""Bounded shelf exports must account for every selected row, including skips."""
import json

import pytest

import library_pack as pack
import uoink_cli as cli
from tests.test_shelf_audit import library, save
from tests.test_shelf_comments import _source


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _pair(library):
    comments = [
        {"id": "viewer", "text": "How high?", "author_is_uploader": False, "like_count": 3},
        {"id": "owner", "text": "Mine", "author_is_uploader": True, "like_count": 300},
        {"id": "other", "text": "Why?", "timestamp": 501},
    ]
    return [_source(library, key, comments=comments) for key in ("abcdefghijk", "lmnopqrstuv")]


@pytest.mark.parametrize("command", [["pack"], ["export", "--flat"]])
def test_batch_exports_split_input_and_report_every_id_once(command, library, tmp_path, monkeypatch, capsys):
    paths = _pair(library)
    _source(library, "outside1234", shelf="Other")
    monkeypatch.setattr(pack, "MAX_INPUT_BYTES", max(p.stat().st_size for p in paths))
    out = tmp_path / "result"
    old = pack.pack_library(shelf="Research", output=out)
    assert old["code"] == "input_limit" and not out.exists()
    monkeypatch.setattr(cli, "backend", lambda: pytest.fail("started the helper"))
    reads, writes = [], []
    original, write = pack.lookup._lookup_rows, pack._write

    def snapshot(*args, **kwargs):
        reads.append(args[0])
        return original(*args, **kwargs)

    def trace(folder, name, data, **kwargs):
        writes.append(folder / name)
        return write(folder, name, data, **kwargs)

    monkeypatch.setattr(pack.lookup, "_lookup_rows", snapshot)
    monkeypatch.setattr(pack, "_write", trace)
    args = [*command, "--shelf", "Research", "--output", str(out), "--cues", "--audience-sample", "--batches"]
    assert cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert len(reads) == 1 and writes[-1] == out / "index.json"
    root = _read(out / "index.json")
    assert result["ok"] and result["batches"] == root["batches"]
    assert root["layout"] == "batches" and root["complete"] and not root["partial"]
    assert root["format"] == ("pack" if command[0] == "pack" else "flat")
    assert root["batch_count"] == root["text_file_count"] == root["exported_count"] == 2
    assert root["cue_count"] == 2 and root["comment_count"] == 4 and root["comments_skipped"] == 0
    assert root["uploader_comments_excluded"] == root["comments_not_selected"] == root["uploader_unknown"] == 2
    assert root["comment_selection"] == "saved_top_40_and_newest_20"
    assert [b["folder"] for b in root["batches"]] == ["batch-001", "batch-002"]
    ids = {p.stem for p in paths}
    assert len(root["items"]) == 2 and cli._coverage_ids([out / "index.json"]) == ids
    assert cli._coverage_ids([out / root["cue_coverage_file"]]) == ids
    for item, batch in zip(root["items"], root["batches"]):
        folder = out / batch["folder"]
        assert item["batch"] == batch["folder"] and item["cue_count"] == 1
        assert batch["folder"] + "/INDEX.md" in (out / "INDEX.md").read_text(encoding="utf-8")
        manifest = _read(out / batch["index_file"])
        assert manifest["complete"] and manifest["exported_count"] == 1
        assert manifest["items"][0]["item_id"] == item["item_id"]
        file = manifest["files"][0]
        assert (folder / file["name"]).stat().st_size == file["bytes"]
        assert _read(out / batch["cues_file"])["item_id"] == item["item_id"]
        comments = [json.loads(s) for s in (out / batch["comments_file"]).read_text(encoding="utf-8").splitlines()]
        assert {r["comment_id"] for r in comments} == {"viewer", "other"}
        assert all(r["item_id"] == item["item_id"] for r in comments)
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "output_exists"


@pytest.mark.parametrize("limit", ["MAX_OUTPUT_BYTES", "MAX_PARTS", "BATCH_ITEMS"])
def test_output_limits_split_whole_items_and_text_summary(limit, library, tmp_path, monkeypatch, capsys):
    _pair(library)
    out = tmp_path / "flat"
    # Each fixture produces 184 bytes, so the pair exceeds 256 but either fits.
    monkeypatch.setattr(pack, limit, 256 if limit == "MAX_OUTPUT_BYTES" else 1)
    if limit != "BATCH_ITEMS":
        retry = pack.pack_library(shelf="Research", output=out, flat=True)
        assert retry["code"] == "output_limit" and "--batches" in retry["error"] and not out.exists()
    assert cli.main(["export", "--flat", "--batches", "--shelf", "Research",
                     "--output", str(out), "--text"]) == 0
    msg = capsys.readouterr().out
    assert "2 batches" in msg and "2 text files" in msg and "INDEX.md" in msg
    assert "comments" not in msg and "cues" not in msg
    root = _read(out / "index.json")
    assert root["batch_count"] == 2 and "cue_coverage_file" not in root
    assert not list(out.rglob("*.jsonl"))
    assert root["text_bytes"] == sum(_read(out / b["index_file"])["text_bytes"] for b in root["batches"])


def test_skips_without_files_do_not_claim_text_or_cue_coverage(library, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pack, "BATCH_ITEMS", 1)
    save(library, "wordless123")
    out = tmp_path / "evidence"
    empty = pack.pack_library(shelf="Research", output=out, batches=True)
    assert empty["code"] == "no_text" and empty["skipped_count"] == 1 and not out.exists()
    save(library, "article1234", kind="page")
    _source(library, "timedvideo1")
    assert cli.main(["pack", "--shelf", "Research", "--output", str(out), "--batches", "--cues"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["code"] == "partial_export" and result["skipped_count"] == 1
    root = _read(out / "index.json")
    assert root["partial"] and root["complete"] and root["batch_count"] == 2
    assert sorted(r["item_id"] for r in root["items"]) == ["article1234", "timedvideo1", "wordless123"]
    skipped = next(r for r in root["items"] if r["status"] == "skipped")
    assert skipped["code"] and "batch" not in skipped
    assert cli._coverage_ids([out / "index.json"]) == {"article1234", "timedvideo1"}
    assert cli._coverage_ids([out / "cue-coverage.jsonl"]) == {"timedvideo1"}


def test_interrupted_batch_has_no_final_index(library, tmp_path, monkeypatch):
    _pair(library)
    monkeypatch.setattr(pack, "BATCH_ITEMS", 1)
    out, write = tmp_path / "unfinished", pack._write

    def interrupt(folder, name, text, **kwargs):
        if folder.name == "batch-002" and name == "index.json":
            raise OSError("interrupted")
        return write(folder, name, text, **kwargs)

    monkeypatch.setattr(pack, "_write", interrupt)
    result = pack.pack_library(shelf="Research", output=out, batches=True)
    assert result["code"] == "export_failed"
    assert result["complete"] is False and result["completed_batches"] == ["batch-001"]
    assert result["output"] == str(out) and "new folder" in result["error"]
    assert (out / "batch-001/index.json").exists()
    assert not (out / "batch-002/index.json").exists() and not (out / "index.json").exists()
    assert pack.pack_library(shelf="Research", output=out, batches=True)["code"] == "output_exists"


def test_limits_are_still_enforced(library, tmp_path, monkeypatch):
    _pair(library)
    out = tmp_path / "too-many"
    monkeypatch.setattr(pack, "MAX_ITEMS", 1)
    assert pack.pack_library(shelf="Research", output=out, batches=True)["code"] == "item_limit"
    monkeypatch.setattr(pack, "MAX_ITEMS", 2)
    monkeypatch.setattr(pack, "MAX_INPUT_BYTES", 1)
    assert pack.pack_library(shelf="Research", output=out, batches=True)["code"] == "input_limit"
    assert not out.exists()
    monkeypatch.setattr(pack, "MAX_INPUT_BYTES", 500)
    monkeypatch.setattr(pack, "BATCH_ITEMS", 1)
    monkeypatch.setattr(pack, "MAX_BATCHES", 1)
    stopped = pack.pack_library(shelf="Research", output=out, batches=True)
    assert stopped["code"] == "batch_limit" and stopped["completed_batches"] == ["batch-001"]
    assert not (out / "index.json").exists()


def test_batch_subfolders_are_checked_from_the_user_selected_parent(library, tmp_path, monkeypatch):
    _source(library)
    out = tmp_path / "new"
    pin, roots = pack.pinned_parent, []

    def check(parent, path):
        roots.append(parent)
        return pin(parent, path)

    monkeypatch.setattr(pack, "pinned_parent", check)
    assert pack.pack_library(shelf="Research", output=out, batches=True)["ok"]
    # A directory created inside the export is never a trusted root. On macOS
    # the selected parent may be a link, but no child of it may be one.
    assert roots and set(roots) == {tmp_path}
