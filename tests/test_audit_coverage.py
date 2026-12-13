"""Compare the saved scope with the sources a pack or downstream digest actually lists."""
import json

import pytest

import library_lookup
import uoink_cli as cli
from tests.test_shelf_audit import library, save


def _file(path, body):
    path.write_text(body, encoding="utf-8")
    return str(path)


def test_digest_from_an_old_directory_reports_gaps_and_other_shelves(library, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "backend", lambda: pytest.fail("started a helper"))
    first, last = "abcDEF01234", "abcDEF01235"
    save(library, first, metadata={"has_transcript_words": True})
    save(library, last, kind="short_video", shelf="Editing", metadata={"has_transcript_words": True})
    save(library, "third", shelf="Editing", metadata={"has_transcript_words": False})
    save(library, "a-page", kind="page", metadata={"has_body": True})
    old = _file(tmp_path / "old.txt", "\ufeff" + first + "\nhttps://youtu.be/" + first + "?t=92\nnot_on_this_shelf\n")
    args = ["audit", "--videos-only", "--covered-by", old]
    assert cli.main(args) == 3
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] and data["total"] == 3 and data["with_words"] == 2
    assert data["coverage"] == {"listed": 2, "matched": 1, "outside": 1,
                                "missing": 2, "missing_ids": [last, "third"]}
    assert {s["shelf"]: (s["matched"], s["missing"]) for s in data["shelves"]} == {
        "Editing": (0, 2), "Research": (1, 0)}
    assert all(row["covered"] is (row["item_id"] == first) for row in data["items"])
    assert cli.main(args + ["--text"]) == 3
    output = capsys.readouterr().out
    assert "1 of 3" in output and "2 missing" in output and last in output
    assert "not_on_this_shelf" not in output
    newer = _file(tmp_path / "new.jsonl", '{"item_id":"abcDEF01235","text":"ignore me"}\n'
                  '{"video_id":"third"}\n{"video_id":"third"}\n')
    assert cli.main(args + ["--covered-by", newer]) == 0
    assert json.loads(capsys.readouterr().out)["coverage"]["matched"] == 3
    assert cli.main(args + ["--shelf", "Research"]) == 0
    assert json.loads(capsys.readouterr().out)["total"] == 1


def test_coverage_counts_shared_item_once_and_skips_failed_export_rows(library, tmp_path, capsys):
    save(library, "one", shelf="Editing", metadata={"has_transcript_words": True})
    save(library, "two", kind="page", metadata={"has_body": True})
    save(library, "gone")
    with library[2].write_transaction() as conn:
        library[2].add_capture_shelves(conn, "one", ["Research"])
        conn.execute("UPDATE yoinks SET deleted_at='2026-12-01' WHERE video_id='gone'")
    index = {"format": "pack", "version": 1, "complete": True, "partial": True, "exported_count": 1,
             "skipped_count": 1, "items": [{"item_id": "one", "status": "exported"},
                                           {"item_id": "two", "status": "skipped"}]}
    filename = _file(tmp_path / "index.json", json.dumps(index))
    assert cli.main(["audit", "--covered-by", filename]) == 3
    result = json.loads(capsys.readouterr().out)
    assert result["total"] == 2 and result["coverage"]["missing_ids"] == ["two"]
    assert result["coverage"]["matched"] == 1 and sum(s["matched"] for s in result["shelves"]) == 2
    regular = library_lookup.audit_library()
    assert "coverage" not in regular
    assert all("covered" not in row for row in regular["items"])


def test_coverage_accepts_real_packs_and_cue_keys(library, tmp_path, capsys):
    from tests.test_shelf_comments import _source
    _source(library)
    out = tmp_path / "pack"
    assert cli.main(["pack", "--shelf", "Research", "--output", str(out), "--cues"]) == 0
    capsys.readouterr()
    for file in ["index.json", "cues.jsonl"]:
        assert cli.main(["audit", "--covered-by", str(out / file)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["coverage"]["matched"] == 1 and not result["coverage"]["missing_ids"]


@pytest.mark.parametrize("name,data", [
    ("index.json", '{"format":"pack","items":[{"item_id":"one"}]}'),
    ("index.json", '{"format":"pack","version":1,"complete":true,"items":[{"status":"exported"}]}'),
    ("bad.jsonl", '{"item_id":"one","video_id":"two"}\n'),
    ("bad.jsonl", '{"item_id":"one"}\n{"text":"unattributed"}\n'),
    ("duplicate.jsonl", '{"item_id":"PrivateValue","item_id":"one"}\n'),
    ("duplicate.jsonl", '{"item_id":"one","PrivateValue":1,"PrivateValue":2}\n'),
    ("invalid.jsonl", '{"item_id":"one","score":NaN}\n'),
    ("invalid.json", '{"format":"pack","version":true,"complete":true,"items":[]}'),
    ("bad.txt", "not an id\n"),
    ("bad.txt", "https://not-a-video.test/?token=PrivateValue\n"),
    pytest.param("bad.txt", "a" * 70000, id="oversized-id"),
])
def test_rejects_ambiguous_coverage_instead_of_reporting_a_match(library, tmp_path, capsys, name, data):
    save(library, "one")
    assert cli.main(["audit", "--covered-by", _file(tmp_path / name, data)]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "--covered-by" in captured.err and "PrivateValue" not in captured.err


def test_empty_digest_cannot_conceal_a_missing_shelf(library, tmp_path, capsys):
    save(library, "one")
    empty = _file(tmp_path / "empty.txt", "")
    assert cli.main(["audit", "--covered-by", empty]) == 3
    assert json.loads(capsys.readouterr().out)["coverage"]["missing_ids"] == ["one"]
    assert cli.main(["audit", "--covered-by", empty, "--shelf", "No such shelf"]) == 3
    assert json.loads(capsys.readouterr().out)["total"] == 0
    assert cli.main(["audit", "--covered-by", str(tmp_path)]) == 2


def test_coverage_does_not_keep_reading_past_the_initial_size():
    import io
    from types import SimpleNamespace

    class AppendingDigest:
        suffix = ".jsonl"

        def stat(self):
            return SimpleNamespace(st_mode=0o100644, st_size=1)

        def open(self, mode):
            assert mode == "rb"
            return stream

    class Stream(io.BytesIO):
        def close(self):
            self.consumed = self.tell()
            super().close()

    stream = Stream(b'{"item_id":"one"}\n' * 100)
    with pytest.raises(cli.UsageError, match="--covered-by"):
        cli._coverage_ids([AppendingDigest()])
    assert stream.consumed <= 2
