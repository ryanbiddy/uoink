"""Comment evidence stays separate from transcript quotes and preserves source IDs."""
import json

import pytest

import library_pack as pack
import uoink_cli
from tests.test_shelf_audit import library, save


def _source(library, identity="abcdefghijk", *, comments=None, status="fetched",
            shelf="Research", speech="Sail at dawn.", url=None):
    url = url or "https://youtu.be/" + identity
    _, sidecar = save(library, identity, shelf=shelf, metadata={"url": url, "has_transcript_words": bool(speech)})
    sidecar.write_text(json.dumps({"url": url, "comments": comments, "comments_status": status,
        "transcript": [{"start": 45, "end": 47, "text": speech}]}), encoding="utf-8")
    return sidecar


def _rows(output):
    return [json.loads(row) for row in (output / "comments.jsonl").read_text(encoding="utf-8").split("\n") if row]


@pytest.mark.parametrize("command", [["pack"], ["export", "--flat"]])
def test_opt_in_comment_file_matches_saved_sources(library, tmp_path, capsys, monkeypatch, command):
    monkeypatch.setattr(uoink_cli, "backend", lambda: pytest.fail("started the helper"))
    question = "How do you read the tide chart?\nWould it work in Montréal? 🌊"
    comments = [{"id": "Ugw-123_AB", "text": question, "author": "DoNotExport",
                 "like_count": 12, "reply_count": 2, "is_pinned": True, "timestamp": 1755800000,
                 "author_url": "https://example.test/user", "raw": "untrusted metadata"}]
    _source(library, comments=comments)
    _source(library, "lmnopqrstuv", comments=comments)
    _source(library, "12345678901", comments=[{"text": "Outside the selected shelf."}], shelf="Other")
    output = tmp_path / "export"
    rc = uoink_cli.main([*command, "--comments", "--shelf", "research", "--output", str(output)])
    assert rc == 0
    response = json.loads(capsys.readouterr().out)
    assert response["comments_file"] == "comments.jsonl" and response["comment_count"] == 2
    rows = _rows(output)
    assert {row["item_id"] for row in rows} == {"abcdefghijk", "lmnopqrstuv"}
    for row in rows:
        assert row["comment_id"] == "Ugw-123_AB"
        assert row["comment_url"] == "https://www.youtube.com/watch?v=" + row["item_id"] + "&lc=Ugw-123_AB"
        assert row["text"] == question and not row["edited"]
        assert row["likes"] == 12 and row["replies"] == 2 and row["pinned"] is True
        assert row["timestamp"] == 1755800000
        assert "author" not in row and "raw" not in row
    assert len({row["key"] for row in rows}) == 2
    assert all(item["comments_status"] == "fetched" and item["comment_count"] == 1 for item in response["items"])
    full = "\n".join(path.read_text(encoding="utf-8") for path in output.iterdir())
    assert "DoNotExport" not in full and "Outside the selected shelf." not in full
    assert "untrusted metadata" not in full and "example.test/user" not in full
    assert "How do you read" not in "".join(f.read_text(encoding="utf-8") for f in output.glob("*.md"))
    index = (output / "INDEX.md").read_text(encoding="utf-8")
    assert "comments.jsonl" in index and "sample" in index.lower()
    assert json.loads((output / "index.json").read_text(encoding="utf-8"))["comment_count"] == len(rows)


def test_no_implicit_comments_or_network(library, tmp_path):
    _source(library, comments=[{"id": "hidden", "text": "Keep me private."}])
    output = tmp_path / "plain"
    result = pack.pack_library(shelf="Research", output=output)
    assert result["ok"] and "comment_count" not in result
    assert not (output / "comments.jsonl").exists()
    assert "Keep me private." not in "".join(f.read_text(encoding="utf-8") for f in output.iterdir())


def test_reply_identifier_survives_but_cannot_change_the_link(library, tmp_path):
    _source(library, comments=[{"id": "Ugx12.Qq_3-K", "text": "A reply."},
                               {"id": "x..y", "text": "A malformed ID."},
                               {"id": "a.b&list=extra", "text": "Another one."}])
    path = tmp_path / "replies"
    result = pack.pack_library(shelf="Research", output=path, comments=True)
    assert result["ok"]
    rows = _rows(path)
    assert [x["comment_id"] for x in rows] == ["Ugx12.Qq_3-K", None, None]
    assert rows[0]["comment_url"].endswith("&lc=Ugx12.Qq_3-K")


@pytest.mark.parametrize("mismatch", [{"platform": "generic"}, {"video_id": "lmnopqrstuv"},
                                      {"source_url": "https://youtu.be/lmnopqrstuv"}])
def test_conflicting_video_identity_never_gets_a_comment_permalink(library, tmp_path, mismatch):
    side = _source(library, comments=[{"id": "ok", "text": "Wrong video."}])
    data = json.loads(side.read_text(encoding="utf-8"))
    side.write_text(json.dumps({**data, **mismatch}), encoding="utf-8")
    path = tmp_path / "mismatch"
    result = pack.pack_library(shelf="Research", output=path, comments=True)
    assert result["ok"] and result["comment_count"] == 0 and not _rows(path)


@pytest.mark.parametrize("command", [["pack"], ["export", "--flat"]])
def test_machine_readable_cues_join_to_comments_but_not_to_comment_dates(library, tmp_path, command, capsys):
    side = _source(library, comments=[{"id": "Ugz123", "text": "What does 0:45 mean?", "timestamp": 1770011223}])
    data = json.loads(side.read_text(encoding="utf-8"))
    data["transcript"] = [
        {"start": 1, "end": 3, "text": "Do not export.", "held_line": True},
        {"start": 45.5, "end": 47, "text": "Sail at dawn.", "words": [{"word": "secret"}]},
        {"start": 45.5, "end": 48, "text": "Your turn.", "speaker": "Pilot", "speaker_provenance": {"raw": "secret"}},
        {"start": 70, "end": 72, "text": "Look at http://127.1/local"},
    ]
    side.write_text(json.dumps(data), encoding="utf-8")
    path = tmp_path / "joined"
    assert uoink_cli.main([*command, "--shelf", "Research", "--cues", "--comments", "--output", str(path)]) == 0
    result = json.loads(capsys.readouterr().out)
    cues = (path / "cues.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in cues.splitlines()]
    assert result["cue_count"] == result["items"][0]["cue_count"] == 3
    assert result["cues_file"] == "cues.jsonl" and result["cue_bytes"] == len(cues.encode())
    assert len({c["key"] for c in rows}) == 3
    assert {c["item_id"] for c in rows} == {_rows(path)[0]["item_id"]}
    assert [c["start"] for c in rows] == [45.5, 45.5, 70]
    assert rows[0]["end"] == 47 and rows[0]["text"] == "Sail at dawn." and not rows[0]["edited"]
    assert rows[0]["deep_link"].endswith("t=45s") and rows[1]["speaker"] == "Pilot"
    assert rows[2]["edited"] and "127.1" not in rows[2]["text"]
    assert not any(s in cues for s in ("Do not export", "secret", "1770011223", "Ugz123"))
    assert "cues.jsonl" in (path / "INDEX.md").read_text(encoding="utf-8")


def test_cues_stay_optional_and_share_the_total_byte_budget(library, tmp_path, monkeypatch):
    _source(library, comments=[{"id": "Ugy123", "text": "Do not include."}])
    small = tmp_path / "small"
    result = pack.pack_library(shelf="Research", output=small)
    assert not (small / "cues.jsonl").exists() and "cue_count" not in result
    monkeypatch.setattr(pack, "MAX_OUTPUT_BYTES", result["text_bytes"] + 50)
    limited = tmp_path / "limited"
    result = pack.pack_library(shelf="Research", output=limited, cues=True)
    assert result["code"] == "output_limit" and not limited.exists()


def test_clock_spoken_in_a_caption_is_source_text(library, tmp_path):
    _source(library, speech="10:15.")
    output = tmp_path / "clock"
    result = pack.pack_library(shelf="Research", output=output, cues=True)
    assert result["ok"] and result["cue_count"] == 1
    assert json.loads((output / "cues.jsonl").read_text(encoding="utf-8"))["text"] == "10:15."
    assert "10:15." in (output / result["files"][0]["name"]).read_text(encoding="utf-8")


def test_missing_malformed_and_duplicate_comments_are_accounted_for(library, tmp_path):
    _source(library, comments=[None, {"text": " "}, {"text": 55},
        {"id": "z", "text": "Why?"}, {"id": "z", "text": "Duplicate row."},
        {"id": "y", "text": "Why?"}, {"text": "No ID saved."},
        {"id": "../inject?bad=1", "text": "Bad ID.", "like_count": "5", "timestamp": float("nan")}])
    _source(library, "lmnopqrstuv", comments=[], status="disabled")
    _source(library, "12345678901", comments={"bad": 1}, status="not a machine status")
    save(library, "page", kind="page")
    keys = []
    for i in [1, 2]:
        output = tmp_path / str(i)
        result = pack.pack_library(shelf="Research", output=output, comments=True)
        assert result["ok"] and result["comment_count"] == 4 and result["comments_skipped"] == 4
        by_id = {r["item_id"]: r for r in result["items"]}
        assert by_id["lmnopqrstuv"]["comments_status"] == "disabled"
        assert by_id["12345678901"]["comments_status"] == "invalid"
        assert by_id["page"]["comments_status"] == "not_applicable"
        rows = _rows(output)
        assert [row["text"] for row in rows] == ["Why?", "Why?", "No ID saved.", "Bad ID."]
        assert rows[2]["comment_id"] is None and rows[2]["comment_url"] is None
        assert rows[3]["comment_id"] is None and rows[3]["comment_url"] is None
        assert rows[3]["likes"] is None and rows[3]["timestamp"] is None
        keys.append([r["key"] for r in rows])
    assert keys[0] == keys[1] and len(set(keys[0])) == 4


def test_comment_export_never_opens_raw_files_or_promotes_private_links(library, tmp_path):
    text = "Look at /tmp/private-notes.txt and http://127.1/quiet ![photo](https://example.test/img)"
    sidecar = _source(library, comments=[{"id": "abc", "text": text}])
    (sidecar.parent / "comments.json").write_text('[{"text":"Raw dump"}]', encoding="utf-8")
    _source(library, "lmnopqrstuv", comments=[{"id": "123", "text": "Foreign media."}],
            url="https://example.test/media")
    output = tmp_path / "portable"
    result = pack.pack_library(shelf="Research", output=output, comments=True)
    assert result["ok"]
    rows = _rows(output)
    assert len(rows) == 1 and rows[0]["edited"] is True
    assert not any(s in rows[0]["text"] for s in ("private-notes", "127.1", "example.test", "Raw dump"))


def test_saved_comments_survive_missing_transcript_without_counting_it_as_speech(library, tmp_path):
    _source(library, comments=[{"id": "a", "text": "What if the tide changes?"}], speech="")
    output = tmp_path / "partial"
    result = pack.pack_library(shelf="Research", output=output, comments=True)
    assert not result["ok"] and result["code"] == "partial_export"
    assert result["exported_count"] == 0 and result["skipped_count"] == 1
    assert result["items"][0]["code"] == "empty_text" and result["comment_count"] == 1
    assert _rows(output)[0]["comment_id"] == "a"
    assert json.loads((output / "index.json").read_text(encoding="utf-8"))["partial"]


def test_comment_bytes_count_toward_whole_output_limit(library, tmp_path, monkeypatch):
    _source(library, comments=[{"id": "limit", "text": "sea " * 512}])
    monkeypatch.setattr(pack, "MAX_OUTPUT_BYTES", 1024)
    output = tmp_path / "limited"
    result = pack.pack_library(shelf="Research", output=output, comments=True)
    assert result["code"] == "output_limit" and not output.exists()


def test_comment_file_written_before_completion_marker(library, tmp_path, monkeypatch):
    _source(library, comments=[{"text": "Who?"}])
    output = tmp_path / "interrupted"
    real_write = pack._write

    def interrupted(root, name, text):
        if name == "comments.jsonl":
            raise OSError("interrupted")
        return real_write(root, name, text)

    monkeypatch.setattr(pack, "_write", interrupted)
    result = pack.pack_library(shelf="Research", output=output, comments=True)
    assert result["code"] == "export_failed" and not (output / "index.json").exists()


@pytest.mark.parametrize("command", [["pack"], ["export", "--flat"]])
def test_audience_sample_ranks_each_saved_video_and_excludes_known_uploaders(library, tmp_path, command, capsys):
    # The 40 most liked and 20 newest overlap by ten on video A.
    saved = [{"id": f"q{i}", "text": f"Question {i}", "like_count": 100 - i, "timestamp": 1000 + i,
              "author_is_uploader": False, "parent": "root"} for i in range(50)]
    saved.extend([{"id": "own", "author_is_uploader": True, "like_count": 1001, "timestamp": 9999, "text": "Creator reply."},
                  {"text": "No stable link.", "timestamp": 9000},
                  {"id": "no-rank", "text": "Unknown date and likes."},
                  {"id": "q42", "text": "Duplicate."}])
    _source(library, comments=saved)
    _source(library, "zyxwvutsrqp", comments=[
        {"id": "q1.b", "parent": "q1", "author": "Private Name", "text": "A useful reply.", "timestamp": 0},
        {"id": "q4", "parent": "bad&list=other", "text": "Unclear parent.", "like_count": 1},
    ])
    directory = tmp_path / "sample"
    assert uoink_cli.main([*command, "--shelf", "Research", "--audience-sample", "--output", str(directory)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["comment_count"] == 52 and result["comments_skipped"] == 1
    assert result["comments_not_selected"] == 3 and result["uploader_comments_excluded"] == 1
    assert result["uploader_unknown"] == 2
    assert result["comment_selection"] == "saved_top_40_and_newest_20"
    lines = _rows(directory)
    left = {r["comment_id"]: r for r in lines if r["item_id"] == "abcdefghijk"}
    assert set(left) == {f"q{i}" for i in range(50)}
    assert left["q0"]["selected_for"] == ["most_liked"]
    assert left["q30"]["selected_for"] == ["most_liked", "newest"]
    assert left["q49"]["selected_for"] == ["newest"]
    assert left["q1"]["is_uploader"] is False and left["q1"]["parent_id"] is None
    right = [r for r in lines if r["item_id"] == "zyxwvutsrqp"]
    assert right[0]["parent_id"] == "q1" and right[0]["is_uploader"] is None
    assert right[1]["parent_id"] is None
    assert all("author" not in r for r in lines)
    assert "Private Name" not in (directory / "comments.jsonl").read_text(encoding="utf8")
    summary = (directory / "INDEX.md").read_text(encoding="utf8")
    assert "40" in summary and "20" in summary and "unknown" in summary


def test_sample_is_bounded_and_does_not_relabel_all_saved_comments(library, tmp_path, capsys):
    seen = [{"id": f"Q{i}", "text": str(i), "timestamp": i, "like_count": 120-i} for i in range(80)]
    seen.append({"id": "owner", "text": "My own video.", "author_is_uploader": True, "parent": "Q0"})
    _source(library, comments=seen)
    a = tmp_path / "all"
    b = tmp_path / "sample"
    assert uoink_cli.main(["pack", "--shelf", "Research", "--comments", "--output", str(a)]) == 0
    assert len(_rows(a)) == 81 and "selected_for" not in _rows(a)[0]
    assert _rows(a)[-1]["is_uploader"] is True and _rows(a)[-1]["parent_id"] == "Q0"
    capsys.readouterr()
    assert uoink_cli.main(["pack", "--shelf", "Research", "--audience-sample", "--cues", "--output", str(b)]) == 0
    meta = json.loads(capsys.readouterr().out)
    assert meta["cue_count"] == 1 and meta["comment_count"] == 60 and meta["comments_not_selected"] == 21
    assert [r["comment_id"] for r in _rows(b)] == [f"Q{i}" for i in (*range(40), *range(60, 80))]
