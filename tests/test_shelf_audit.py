"""Read-only corpus audit contracts, using only an isolated fixture library."""
import json
import os
from pathlib import Path

import pytest

import index
import library_lookup as lookup
import uoink_cli as cli


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / "profile"
    output = root / "output"
    output.mkdir(parents=True)
    db = index.Index.open(root / "index.db")
    monkeypatch.setattr(lookup.isolation, "data_root", lambda _: root)
    monkeypatch.setattr(lookup, "sidecar_roots", lambda _: [output])
    yield root, output, db
    db.close()


def save(library, identity, *, shelf="Research", metadata=None, kind="video", folder=None):
    root, output, db = library
    folder = folder or output / identity
    folder.mkdir(exist_ok=True)
    corpus = folder / f"{identity}.md"
    sidecar = folder / f"{identity}.json"
    corpus.write_text("Saved fixture words.\n", encoding="utf-8", newline="\n")
    sidecar.write_text("{}", encoding="utf-8")
    db.upsert_yoink({
        "video_id": identity, "slug": identity, "title": identity, "topic": shelf,
        "source_type": kind, "yoinked_at": "2026-12-01T12:00:00Z",
        "corpus_path": str(corpus), "sidecar_path": str(sidecar),
        "metadata_json": json.dumps(metadata or {}),
    }, content="Saved fixture words.")
    return corpus, sidecar


def test_audit_counts_completeness_without_writing(library):
    root, output, db = library
    save(library, "complete", metadata={"has_transcript_words": True, "caption_coverage": {"state": "whole"}})
    save(library, "partial", metadata={"has_transcript_words": True, "video_failed": True})
    save(library, "empty", metadata={"has_transcript_words": False})
    save(library, "unknown")
    save(library, "outside", shelf="Elsewhere", metadata={"has_transcript_words": True})
    save(library, "deleted", metadata={"has_transcript_words": True})
    with db.write_transaction() as conn:
        conn.execute("UPDATE yoinks SET deleted_at='2026-12-02' WHERE video_id='deleted'")
    db.close()
    before = {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes())
              for p in root.rglob("*") if p.is_file()}
    result = lookup.audit_library(shelf="  ReSearch  ")
    assert result["ok"] is True
    assert result["total"] == 4
    assert result["with_words"] == 2
    assert result["completeness"] == dict(complete=1, partial=1, empty=1, unknown=1)
    assert result["size_complete"] is True
    assert {row["item_id"] for row in result["items"]} == {"complete", "partial", "empty", "unknown"}
    after = {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes())
             for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_audit_groups_alias_links_and_deduplicates_shared_files(library):
    root, output, db = library
    folder = output / "shared"
    save(library, "first", folder=folder, kind="page", metadata={
        "has_body": True, "url": "https://example.test/story/?utm_source=fixture"})
    save(library, "second", folder=folder, kind="page", metadata={
        "has_body": True, "url": "https://example.test/story"})
    (folder / "media.bin").write_bytes(b"fixture" * 100)
    result = lookup.audit_library()
    assert result["total"] == result["with_words"] == 2
    assert result["size_bytes"] == sum(p.stat().st_size for p in folder.iterdir())
    assert result["duplicate_items"] == 1
    assert [d["item_ids"] for d in result["duplicates"]] == [["first", "second"]]
    assert result["shelves"][0]["size_bytes"] == result["size_bytes"]


def test_audit_missing_and_foreign_files_are_incomplete(library, tmp_path):
    root, output, db = library
    missing, _ = save(library, "missing")
    missing.unlink()
    outside = tmp_path / "private"
    outside.mkdir()
    corpus, sidecar = save(library, "foreign", folder=outside)
    (outside / "do-not-count.bin").write_bytes(b"private" * 1000)
    result = lookup.audit_library()
    assert result["size_complete"] is False
    by_id = {row["item_id"]: row for row in result["items"]}
    assert by_id["foreign"]["size_bytes"] == 0
    assert by_id["foreign"]["size_complete"] is False
    assert by_id["missing"]["size_complete"] is False
    assert result["disk_incomplete_items"] == 2


def test_audit_bounds_disk_walk(library, monkeypatch):
    save(library, "one")
    monkeypatch.setattr(lookup, "AUDIT_MAX_FILES", 1)
    result = lookup.audit_library()
    assert result["ok"] and not result["size_complete"]
    assert result["disk_incomplete_items"] == 1


def test_audit_cli_does_not_start_helper(library, monkeypatch, capsys):
    save(library, "one", metadata={"has_transcript_words": True})
    monkeypatch.setattr(cli, "backend", lambda: pytest.fail("audit started the helper"))
    assert cli.main(["audit", "--shelf", "Research"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] and result["total"] == 1
    assert cli.main(["shelves", "counts", "--size", "--text"]) == 0
    text = capsys.readouterr().out
    assert "Research" in text and "bytes" in text and "words" in text


def test_audit_unreadable_index_returns_stable_error(tmp_path, monkeypatch):
    monkeypatch.setattr(lookup.isolation, "data_root", lambda _: tmp_path / "absent")
    result = lookup.audit_library()
    assert result["ok"] is False and result["code"] == "library_unreadable"
    assert not (tmp_path / "absent").exists()


def test_audit_root_launcher(tmp_path):
    from tests.test_agent_cli import test_root_launcher_sends_agent_subcommands_to_cli
    test_root_launcher_sends_agent_subcommands_to_cli(tmp_path, ["audit"], "uoink_cli.py")


def test_audit_rejects_symlinks_and_hardlinks(library, tmp_path):
    _, output, _ = library
    save(library, "one")
    private = tmp_path / "private.txt"
    private.write_text("Do not count outside files.", encoding="utf-8")
    os.link(private, output / "one" / "hard.txt")
    try:
        (output / "one" / "linked.txt").symlink_to(private)
    except OSError:
        pass  # The hardlink check still runs on systems without symlink permission.
    result = lookup.audit_library()
    assert not result["size_complete"]
    assert result["size_bytes"] == len(b"Saved fixture words.\n{}")


def test_audit_does_not_scan_siblings_of_a_loose_root_file(library):
    _, output, _ = library
    save(library, "loose", folder=output)
    (output / "unrelated.bin").write_bytes(b"unrelated" * 1000)
    result = lookup.audit_library()
    assert result["size_complete"]
    assert result["size_bytes"] == len(b"Saved fixture words.\n{}")


def test_audit_duplicate_groups_join_transitive_redirects(library):
    for identity, meta in [
        ("a", {"url": "https://example.test/one"}),
        ("b", {"url": "https://example.test/two"}),
        ("c", {"url": "https://example.test/one", "final_url": "https://example.test/two"}),
    ]:
        save(library, identity, metadata=meta, kind="page")
    result = lookup.audit_library()
    assert result["duplicates"] == [{"item_ids": ["a", "b", "c"]}]
    assert result["duplicate_items"] == 2


def test_plain_shelf_counts_keep_existing_result(library, capsys):
    save(library, "one")
    assert cli.main(["shelves", "counts"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "ok": True, "total": 1, "shelves": [{"shelf": "Research", "count": 1}]}


def test_audit_empty_shelf_is_usage_error(library, capsys):
    assert cli.main(["audit", "--shelf", "  "]) == 2
    assert "--shelf must name a shelf" in capsys.readouterr().err


def test_audit_explicit_empty_fact_outranks_old_citations(library):
    _, _, db = library
    save(library, "old", metadata={"has_transcript_words": False})
    save(library, "inferred", metadata={"duration_seconds": 3})
    for identity in ("old", "inferred"):
        db.insert_citations(identity, [{"seq": 0, "kind": "transcript_chunk",
                                       "text": "Previously indexed words.", "timestamp_start": 1, "timestamp_end": 3}])
    result = lookup.audit_library()
    by_id = {row["item_id"]: row for row in result["items"]}
    assert by_id["old"]["has_words"] is False and by_id["old"]["completeness"] == "empty"
    assert by_id["inferred"]["has_words"] is True and by_id["inferred"]["completeness"] == "complete"
