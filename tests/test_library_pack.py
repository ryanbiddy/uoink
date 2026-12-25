"""Portable text exports preserve attribution and never change the source library."""
import importlib
import json
from pathlib import Path

import pytest

from tests.test_shelf_audit import library, save


@pytest.fixture
def pack():
    return importlib.import_module("library_pack")


def video(library, identity="abcdefghijk", text="The harbor lights turn on at dusk."):
    corpus, sidecar = save(library, identity, metadata={
        "url": f"https://www.youtube.com/watch?v={identity}", "has_transcript_words": True})
    sidecar.write_text(json.dumps({"url": f"https://www.youtube.com/watch?v={identity}",
        "transcript": [{"start": 65, "end": 70, "text": text},
                       {"start": 71, "end": 72, "text": "  "}],
        "held_transcript_lines": [{"segment": {"start": 0, "end": 1, "text": "Held words must stay out."}}]}),
        encoding="utf-8")
    return corpus, sidecar


def test_pack_exports_clean_cues_and_page_without_library_changes(pack, library, tmp_path):
    root, _, db = library
    video(library)
    corpus, _ = save(library, "page_one", kind="page", metadata={
        "has_body": True, "url": "https://example.test/harbor"})
    corpus.write_text("# Harbor\n\n**Source:** https://example.test/harbor\n\nThe markers show the safe route.\n",
                      encoding="utf-8")
    db.close()
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    output = tmp_path / "packet"
    result = pack.pack_library(shelf="research", output=output)
    assert result["ok"] and result["exported_count"] == 2 and result["skipped_count"] == 0
    manifest = json.loads((output / "index.json").read_text(encoding="utf-8"))
    assert manifest["complete"] is True
    content = "\n".join((output / part["name"]).read_text(encoding="utf-8") for part in manifest["files"])
    assert "The harbor lights turn on at dusk." in content
    assert "The markers show the safe route." in content
    assert "t=65" in content and "01:05" in content
    assert "Held words must stay out." not in content
    assert {item["item_id"] for item in manifest["items"]} == {"abcdefghijk", "page_one"}
    assert (output / "INDEX.md").is_file()
    assert before == {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_pack_budget_preserves_every_word_across_parts(pack, library, tmp_path):
    text = " ".join(f"word{i:04d}" for i in range(1200)) + " 海 🌊"
    video(library, text=text)
    output = tmp_path / "parts"
    result = pack.pack_library(shelf="Research", output=output, token_budget=256)
    assert result["ok"] and len(result["files"]) > 1
    parts = [(output / part["name"]).read_text(encoding="utf-8") for part in result["files"]]
    joined = "\n".join(parts)
    for word in text.split():
        assert joined.count(word) == 1
    for part in parts:
        assert len(part.encode("utf-8")) <= 256 * 4
        assert "abcdefghijk" in part and "https://www.youtube.com/watch?v=abcdefghijk" in part
    manifest = json.loads((output / "index.json").read_text(encoding="utf-8"))
    assert manifest["items"][0]["files"] == [part["name"] for part in result["files"]]


def test_flat_export_uses_separate_safe_files(pack, library, tmp_path):
    video(library)
    save(library, "note_two", kind="note")
    output = tmp_path / "flat"
    result = pack.pack_library(shelf="Research", output=output, flat=True)
    assert result["ok"] and len(result["files"]) == 2
    for item in result["items"]:
        assert len(item["files"]) == 1
        path = output / item["files"][0]
        assert path.parent == output and path.suffix == ".md" and path.is_file()


def test_flat_export_says_who_when_and_how_many_views(pack, library, tmp_path):
    _, _, db = library
    _, sidecar = video(library)
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    sidecar.write_text(json.dumps({**saved, "view_count": 4052, "upload_date": "20260304"}), encoding="utf-8")
    save(library, "note_two", kind="note")
    with db._lock, db._conn:
        db._conn.execute("UPDATE yoinks SET channel='Harbor [Notes]', yoinked_at='2026-05-06T07:08:09Z' "
                         "WHERE video_id='abcdefghijk'")
        db._conn.execute("UPDATE yoinks SET channel=NULL, author=NULL WHERE video_id='note_two'")
    output = tmp_path / "flat"
    result = pack.pack_library(shelf="Research", output=output, flat=True)
    items = {item["item_id"]: item for item in result["items"]}
    clip = items["abcdefghijk"]
    assert (clip["channel"], clip["published"], clip["views_when_saved"], clip["saved"]) == (
        "Harbor [Notes]", "2026-03-04", 4052, "2026-05-06")
    text = (output / clip["files"][0]).read_text(encoding="utf-8")
    assert ("Channel: Harbor \\[Notes\\]\nPublished: 2026-03-04\nViews when saved: 4052\nSaved: 2026-05-06\n"
            in text)
    # A fact that was not saved is null in the index and left out of the file.
    note = items["note_two"]
    assert note["channel"] is note["views_when_saved"] is None
    if note["files"]:
        assert "Channel:" not in (output / note["files"][0]).read_text(encoding="utf-8")
    # Pack parts repeat their header, so these stay in index.json there.
    packed = pack.pack_library(shelf="Research", output=tmp_path / "pack")
    part = next(p for p in packed["files"] if p["item_id"] == "abcdefghijk")
    assert "Channel:" not in (tmp_path / "pack" / part["name"]).read_text(encoding="utf-8")
    assert next(i for i in packed["items"] if i["item_id"] == "abcdefghijk")["views_when_saved"] == 4052


def test_flat_export_finds_facts_in_any_record_and_skips_odd_ones(pack, library, tmp_path):
    _, _, db = library
    _, old = video(library)
    held = json.loads(old.read_text(encoding="utf-8"))
    old.write_text(json.dumps({**held, "channel": "Stored", "published_at": "9999-12-31T23:59:00-08:00"}),
                   encoding="utf-8")
    _, odd = video(library, "zyxwvutsrqp")
    odd.write_text(json.dumps({**held, "channel": ["x"], "author": 7, "view_count": True, "published_at": {},
                               "upload_date": 20260304}), encoding="utf-8")
    with db._lock, db._conn:
        db._conn.execute("UPDATE yoinks SET channel=NULL, author=NULL")
        db._conn.execute("UPDATE yoinks SET metadata_json=json_set(metadata_json,'$.view_count',132) "
                         "WHERE video_id='abcdefghijk'")
    result = pack.pack_library(shelf="Research", output=tmp_path / "flat", flat=True)
    assert result["ok"] and result["exported_count"] == 2
    facts = {item["item_id"]: (item["channel"], item["published"], item["views_when_saved"])
             for item in result["items"]}
    assert facts == {"abcdefghijk": ("Stored", None, 132), "zyxwvutsrqp": (None, None, None)}


def test_flat_export_reads_an_older_saves_dates_and_broken_text(pack, library, tmp_path):
    _, _, db = library
    dates = {"abcdefghijk": {"yoinked_at": "2026-01-02T10:22:33Z", "release_date": "20250504"},
             "zyxwvutsrqp": {"channel": "Tide \ud83d", "published_at": "Fri, 01 Jan 9999999999999999 01:00:00 GMT"},
             "aaaaaaaaaaa": {"published_at": "Fri, 01 Jan 2026 01:00:00 +99999999999999999999"}}
    for item, extra in dates.items():
        _, sidecar = video(library, item)
        held = json.loads(sidecar.read_text(encoding="utf-8"))
        sidecar.write_text(json.dumps({**held, **extra}), encoding="utf-8")
    with db._lock, db._conn:
        db._conn.execute("UPDATE yoinks SET channel=NULL, author=NULL, yoinked_at='', published_day=NULL")
    for flat in (True, False):
        result = pack.pack_library(shelf="Research", output=tmp_path / f"out-{flat}", flat=flat)
        assert result["ok"] and result["exported_count"] == 3, result
        items = {item["item_id"]: item for item in result["items"]}
        assert (items["abcdefghijk"]["saved"], items["abcdefghijk"]["published"]) == ("2026-01-02", "2025-05-04")
        assert (items["zyxwvutsrqp"]["channel"], items["zyxwvutsrqp"]["published"]) == ("Tide \ufffd", None)
        assert items["aaaaaaaaaaa"]["published"] is None


def test_export_reads_the_original_date_over_a_day_an_older_version_misread(pack, library, tmp_path):
    """3.21.0 cached 2026-03-02 for +0060 and 1970-08-23 for a YYYYMMDD number."""
    _, _, db = library
    offset = "Tue, 03 Mar 2026 00:05:00 +0060 (GMT)"
    saves = {"abcdefghijk": ({"published_at": offset}, "2026-03-02", None),
             "zyxwvutsrqp": ({"published_at": 20260304}, "1970-08-23", None),
             "aaaaaaaaaaa": ({"published_at": offset, "upload_date": "20260303"}, "2026-03-02", "2026-03-03"),
             "bbbbbbbbbbb": ({"published_at": 1772496000}, None, "2026-03-03"),
             # Nothing but the cached day is left of this one.
             "ccccccccccc": ({}, "2025-05-04", "2025-05-04")}
    for in_sidecar in (True, False):
        for item, (dates, cached, _day) in saves.items():
            _, sidecar = video(library, item)
            held = json.loads(sidecar.read_text(encoding="utf-8"))
            for key in ("published_at", "published", "upload_date", "release_date"):
                held.pop(key, None)
            sidecar.write_text(json.dumps({**held, **(dates if in_sidecar else {})}), encoding="utf-8")
            with db._lock, db._conn:
                db._conn.execute("UPDATE yoinks SET published_day=?, metadata_json=? WHERE video_id=?",
                                 (cached, json.dumps({} if in_sidecar else dates), item))
        for flat in (True, False):
            result = pack.pack_library(shelf="Research", output=tmp_path / f"o-{in_sidecar}-{flat}", flat=flat)
            assert result["ok"] and result["exported_count"] == 5, result
            assert ({item["item_id"]: item["published"] for item in result["items"]}
                    == {item: day for item, (_, _, day) in saves.items()})


def test_a_date_that_cannot_be_right_falls_back_or_stays_unknown():
    from index import published_day, published_day_from_metadata
    for bad in ("2026-03-03T00:05:00+00:99", "2026-03-03T00:05:00-0060", "Tue, 03 Mar 2026 00:05:00 +0060",
                "Tue, 03 Mar 2026 00:05:00 +0060 (GMT)", "Tue, 03 Mar 2026 00:05:00 +0060 GMT",
                "2026-03-03T000500+0060", "2026-03-03T00+0060", 20260304, 18951228):
        assert published_day(bad) is None, bad
        assert published_day_from_metadata({"published_at": bad, "upload_date": "20260401"}) == "2026-04-01"
    for good, day in (("2026-03-03T00:05:00+05:45", "2026-03-02"), ("Tue, 03 Mar 2026 00:05:00 -0030", "2026-03-03"),
                      ("2026-03-03T00:05:59", "2026-03-03"), ("2026-03-03T00:05:59Z", "2026-03-03"),
                      ("2026-03-03", "2026-03-03"), (1772496000, "2026-03-03"),
                      (94694400, "1973-01-01"), (20261399, "1970-08-23"),
                      (20260304.5, "1970-08-23"), ("2026-03-03T000500+0030", "2026-03-02"),
                      ("Tue, 03 Mar 2026 22:05:00 EST", "2026-03-04"), ("03 Mar 2026 00:05 +0000 (UTC)", "2026-03-03"),
                      ("Tue Mar  3 00:05:00 2026", "2026-03-03"), (float("nan"), None), (float("inf"), None)):
        assert published_day(good) == day, good


def test_export_repairs_half_an_emoji_anywhere_in_a_saved_record(pack, library, tmp_path):
    """The row's metadata and the sidecar are repaired once, as they are read."""
    _, _, db = library
    _, sidecar = video(library)
    held = json.loads(sidecar.read_text(encoding="utf-8"))
    broken = {key: "Tide \ud83d" for key in ("title", "description", "uploader", "channel", "language")}
    held.pop("url", None)
    sidecar.write_text(json.dumps({**held, **broken, "yoinked_at": "2025-01-01T00:00:00Z", "tags": ["\ud83d"]}),
                       encoding="utf-8")
    with db._lock, db._conn:
        db._conn.execute("UPDATE yoinks SET metadata_json=?, yoinked_at='2026-02-15garbage'",
                         (json.dumps({**broken, "url": "https://example.com/a\ud83d"}),))
    for flat in (True, False):
        output = tmp_path / f"out-{flat}"
        result = pack.pack_library(shelf="Research", output=output, flat=flat)
        assert result["ok"] and result["exported_count"] == 1, result
        assert (result["items"][0]["saved"], result["items"][0]["channel"]) == ("2025-01-01", "Tide \ufffd")
        assert (output / result["items"][0]["files"][0]).read_text(encoding="utf-8")


def test_a_comment_with_half_an_emoji_is_repaired_and_marked_edited(pack, library, tmp_path):
    _, sidecar = video(library)
    held = json.loads(sidecar.read_text(encoding="utf-8"))
    sidecar.write_text(json.dumps({**held, "comments_status": "fetched", "comments": [
        {"id": "c1", "text": "Hi \ud83d"}, {"id": "c2", "text": "Hello"}]}), encoding="utf-8")
    result = pack.pack_library(shelf="Research", output=tmp_path / "out", comments=True)
    assert result["ok"], result
    saved = [json.loads(line) for line in (tmp_path / "out" / "comments.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(c["text"], c["edited"]) for c in saved] == [("Hi \ufffd", True), ("Hello", False)]


def test_pack_refuses_existing_output_and_invalid_budget(pack, library, tmp_path):
    video(library)
    output = tmp_path / "existing"
    output.mkdir()
    keep = output / "keep.txt"
    keep.write_text("Leave this alone.", encoding="utf-8")
    result = pack.pack_library(shelf="Research", output=output)
    assert result["ok"] is False and result["code"] == "output_exists"
    assert list(output.iterdir()) == [keep] and keep.read_text() == "Leave this alone."
    new = tmp_path / "invalid"
    result = pack.pack_library(shelf="Research", output=new, token_budget=0)
    assert result["ok"] is False and result["code"] == "invalid_budget" and not new.exists()


def test_pack_reports_missing_and_empty_items(pack, library, tmp_path):
    video(library)
    corpus, sidecar = save(library, "missing", kind="page", metadata={"has_body": True})
    corpus.unlink()
    video(library, identity="emptyvideo1", text="   ")
    output = tmp_path / "partial"
    result = pack.pack_library(shelf="Research", output=output)
    assert result["ok"] is False and result["code"] == "partial_export"
    assert result["exported_count"] == 1 and result["skipped_count"] == 2
    assert {row["item_id"] for row in result["items"] if row["status"] == "skipped"} == {"missing", "emptyvideo1"}
    manifest = json.loads((output / "index.json").read_text(encoding="utf-8"))
    assert manifest["complete"] is True and manifest["partial"] is True


def test_pack_cli_and_flat_alias_do_not_start_helper(pack, library, tmp_path, monkeypatch, capsys):
    import uoink_cli
    video(library)
    monkeypatch.setattr(uoink_cli, "backend", lambda: pytest.fail("export started the helper"))
    assert uoink_cli.main(["pack", "--shelf", "Research", "--output", str(tmp_path / "cli")]) == 0
    assert json.loads(capsys.readouterr().out)["exported_count"] == 1
    assert uoink_cli.main(["export", "--shelf", "Research", "--flat", "--output", str(tmp_path / "flat-cli")]) == 0
    assert json.loads(capsys.readouterr().out)["exported_count"] == 1


def test_pack_keeps_autolinks_and_redacts_private_destinations(pack, library, tmp_path):
    corpus, _ = save(library, "note_links", kind="note")
    corpus.write_text("# Harbor\n\nRead <https://example.test/guide> for the tide table.\n"
                      "[Private](http://127.0.0.1/private) [Local](file:///C:/private/notes.md)\n"
                      "![Remote image](https://example.test/tracker.png)\n"
                      "<script>alert('bad')</script>\n"
                      "The source was C:\\private\\notes.md and /home/ryan/private.txt.\n", encoding="utf-8")
    result = pack.pack_library(shelf="Research", output=tmp_path / "links", flat=True)
    assert result["ok"]
    content = (tmp_path / "links" / result["files"][0]["name"]).read_text(encoding="utf-8")
    assert "https://example.test/guide" in content
    assert "127.0.0.1" not in content and "private/notes.md" not in content
    assert "C:\\private" not in content and "/home/ryan" not in content
    assert "![" not in content and "tracker.png" not in content and "<script>" not in content


def test_pack_rejects_foreign_and_hardlinked_files(pack, library, tmp_path):
    import os
    root, _, db = library
    video(library)
    outside = tmp_path / "outside"
    outside.mkdir()
    save(library, "foreign", kind="note", folder=outside)
    corpus, _ = save(library, "hardlinked", kind="note")
    os.link(corpus, tmp_path / "second-name.md")
    result = pack.pack_library(shelf="Research", output=tmp_path / "safe")
    assert result["code"] == "partial_export" and result["exported_count"] == 1
    assert {i["item_id"] for i in result["items"] if i["status"] == "skipped"} == {"foreign", "hardlinked"}


def test_pack_handles_legacy_cues_and_malformed_optional_words(pack, library, tmp_path):
    _, sidecar = video(library)
    sidecar.write_text(json.dumps({"transcript": [
        [4, 8, "Legacy tuple has speech."],
        {"start": 2, "text": "The valid first cue.", "words": 42},
        {"start": "NaN", "text": "Invalid time must stay out."},
        {"start": 3, "text": "Held row must stay out.", "held_line": "h1"},
        {"start": 6, "text": "A third valid cue.", "youtube_deep_link": "javascript:alert(1)"}]}), encoding="utf-8")
    result = pack.pack_library(shelf="Research", output=tmp_path / "legacy")
    assert result["ok"]
    content = (tmp_path / "legacy" / result["files"][0]["name"]).read_text(encoding="utf-8")
    assert content.index("The valid first cue.") < content.index("Legacy tuple has speech.")
    assert "A third valid cue." in content
    assert "must stay out" not in content and "javascript:" not in content


def test_pack_split_reconstructs_long_unicode_word(pack, library, tmp_path):
    text = "海" * 2500 + "🌊" * 800 + " END"
    corpus, _ = save(library, "long_note", kind="note")
    corpus.write_text(text, encoding="utf-8")
    result = pack.pack_library(shelf="Research", output=tmp_path / "unicode", token_budget=128)
    assert result["ok"] and len(result["files"]) > 1
    chunks = []
    for part in result["files"]:
        raw = (tmp_path / "unicode" / part["name"]).read_bytes()
        assert len(raw) <= 512
        chunks.append(raw[-part["body_bytes"] - 1:-1].decode("utf-8"))
    assert "".join(chunks) == text


def test_failed_export_has_no_completion_index(pack, library, tmp_path, monkeypatch):
    video(library)
    real_write = pack._write
    def fail_index(output, name, text):
        if name == "INDEX.md":
            raise OSError("fixture disk failure")
        return real_write(output, name, text)
    monkeypatch.setattr(pack, "_write", fail_index)
    output = tmp_path / "interrupted"
    result = pack.pack_library(shelf="Research", output=output)
    assert result["ok"] is False and result["code"] == "export_failed"
    assert output.is_dir() and list(output.glob("*.md"))
    assert not (output / "index.json").exists()


def test_pack_input_limit_creates_no_output(pack, library, tmp_path, monkeypatch):
    video(library)
    monkeypatch.setattr(pack, "MAX_INPUT_BYTES", 16)
    output = tmp_path / "limited"
    result = pack.pack_library(shelf="Research", output=output)
    assert result["ok"] is False and result["code"] == "input_limit"
    assert not output.exists()


def test_export_never_overwrites_a_file_created_during_publication(pack, library, tmp_path, monkeypatch):
    from contextlib import contextmanager
    video(library)
    output = tmp_path / "racing"
    original = pack.atomic_output
    @contextmanager
    def injected(path, **kwargs):
        with original(path, **kwargs) as stream:
            yield stream
            (output / "part-00001.md").write_text("Keep concurrent content.", encoding="utf-8")
    monkeypatch.setattr(pack, "atomic_output", injected)
    result = pack.pack_library(shelf="Research", output=output)
    assert result["ok"] is False
    assert (output / "part-00001.md").read_text() == "Keep concurrent content."
    assert not (output / "index.json").exists()
