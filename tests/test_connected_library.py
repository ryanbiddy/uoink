"""Independent indexes with real on-disk captures and no network or user data."""
import json
import os

import pytest

import index
import moments
from uoink_core.connected_store import Catalog, LinkError

VIDEO = "abcdefghijk"


def machine(parent, label):
    root = parent / label
    output = root / "output"
    output.mkdir(exist_ok=True, parents=True)
    idx = index.Index.open(root / "index.db")
    return Catalog(idx, root, (output,), label * 32)


@pytest.fixture
def machines(tmp_path):
    a, b = (machine(tmp_path, label) for label in ("a", "b"))
    yield a, b
    for m in (a, b):
        m.idx.close()


def capture(m, item=VIDEO, *, words="The river passed the old lighthouse.", shelf="Water", kind="video"):
    folder = m.root / "output" / item
    folder.mkdir(exist_ok=True)
    corpus = folder / "source.md"
    meta = folder / "source.json"
    url = "https://www.youtube.com/watch?v=" + item if kind == "video" else "https://example.org/harbor"
    corpus.write_text("# On the water\n\n" + (words or "unverified fallback") + "\n", encoding="utf-8")
    data = {"url": url, "title": "On the water", "video_id": item, "comments": [
        {"id": "reply1", "text": "How long is this river?", "author": "private-name"}],
        "internal": "not for transfer", "transcript": [
            {"start": 34.7, "end": 40, "text": words or ""},
            {"start": 41, "end": 42, "text": "held back", "held_line": True}]}
    meta.write_text(json.dumps(data), encoding="utf-8")
    m.idx.upsert_yoink(dict(video_id=item, slug=item, title=data["title"], topic=shelf,
                          channel="Sample", source_type=kind, platform="youtube" if kind == "video" else "web",
                          yoinked_at="2026-11-12T03:00:00Z",
                          sidecar_path=str(meta), corpus_path=str(corpus),
                          metadata_json=json.dumps({"url": url, "has_transcript_words": bool(words)})),
                       content=words or "")
    return folder


def exchange(a, b, limit=5):
    for sender, receiver in [(a, b), (b, a)]:
        for _ in range(100):
            batch = sender.changes(receiver.cursor(sender.device), limit=limit)
            if not batch:
                break
            receiver.apply(sender.device, batch)
        else:
            raise AssertionError("Sync did not make progress")


def test_real_saves_search_offline_and_fetch_only_requested_media(machines, tmp_path):
    a, b = machines
    folder = capture(a)
    (folder / "thumbnail.jpg").write_bytes(b"\xff\xd8\xff" + b"sample data" * 150)
    moments.add(a.idx, VIDEO, 34)
    capture(b, "note_42", words="Check the old chart.", kind="note", shelf="Notes")
    assert a.refresh()["indexed"] == 1
    b.refresh()
    before = a.changes(0)
    assert "private-name" not in str(before)
    assert "held back" not in str(before)
    assert "not for transfer" not in str(before)
    assert str(a.root) not in str(before)
    assert "sample data" not in str(before)
    exchange(a, b, 1)
    assert a.search("chart")["items"][0]["item_id"] == "note_42"
    assert b.search("lighthouse")["total"] == 1
    assert b.search("", url="https://youtu.be/abcdefghijk?t=20")["total"] == 1
    assert b.search("", url="https://youtu.be/xxxxxxxxxxx")["total"] == 0
    assert b.search("river", shelf="WATER")["total"] == 1
    assert b.search("river", shelf="boats")["total"] == 0
    assert a.changes(b.cursor(a.device)) == []
    assert len(a.changes(0)) == len(before)
    assert not list((b.root / "output").rglob("*.jpg"))
    b.idx.close()
    other = machine(tmp_path, "b")
    try:
        result = other.read(VIDEO)
        assert result["cues"][0]["start"] == 34.7 and len(result["cues"]) == 1
        assert result["pins"][0]["seconds"] == 34
        assert result["comments"][0]["text"] == "How long is this river?"
        assert result["media"][0]["device"] == a.device
        assert a.media(VIDEO, result["media"][0]["key"], 0)["size"] > 1000
        assert other.cursor(a.device) == before[-1]["seq"]
        assert other.idx.get_yoink(VIDEO) is None
    finally:
        other.idx.close()


def test_new_text_can_be_shorter_empty_copy_cannot_displace_words(machines):
    a, b = machines
    capture(a)
    a.refresh()
    exchange(a, b)
    capture(b, words=None, shelf="Boats")
    b.refresh()
    exchange(a, b)
    for m in (a, b):
        assert m.search("river")["total"] == 1
        assert set(m.read(VIDEO)["shelves"]) == {"Boats", "Water"}
    capture(a, words="OK.")
    a.refresh()
    exchange(a, b)
    for m in (a, b):
        assert m.search("lighthouse")["total"] == 0
        assert m.read(VIDEO)["cues"][0]["text"] == "OK."


def test_shelf_changes_notes_pins_undo_and_offline_conflicts(machines):
    a, b = machines
    capture(a)
    a.refresh()
    exchange(a, b)
    a.edit(VIDEO, "remove_shelf", "Water")
    b.edit(VIDEO, "add_shelf", "Water")
    b.edit(VIDEO, "add_shelf", "Boats")
    a.edit(VIDEO, "add_shelf", "River")
    a.edit(VIDEO, "note", "Use the opening.")
    b.edit(VIDEO, "note", "Check the map.")
    b.edit(VIDEO, "pin", 20)
    exchange(a, b)
    for m in (a, b):
        item = m.read(VIDEO)
        assert set(item["shelves"]) == {"Boats", "River", "Water"}
        assert {n["text"] for n in item["notes"]} == {"Use the opening.", "Check the map."}
        assert item["pins"][0]["seconds"] == 20
    a.edit(VIDEO, "remove_shelf", "Water")
    b.edit(VIDEO, "unpin", 20)
    exchange(a, b)
    b.refresh()
    a.refresh()
    assert "Water" not in b.read(VIDEO)["shelves"]
    assert a.read(VIDEO)["pins"] == []
    b.edit(VIDEO, "hide", True)
    exchange(a, b)
    a.refresh()
    assert a.search("")["total"] == 0
    assert a.search("", hidden=True)["total"] == 1
    assert a.idx.get_yoink(VIDEO)["deleted_at"] is None
    with pytest.raises(LinkError):
        a.read(VIDEO)
    a.edit(VIDEO, "restore", True)
    exchange(a, b)
    assert b.search("")["total"] == 1
    a.idx.soft_delete_yoink(VIDEO)
    a.refresh()
    exchange(a, b)
    assert b.search("")["total"] == 0
    a.idx.restore_yoink(VIDEO)
    a.refresh()
    exchange(a, b)
    assert b.search("")["total"] == 1


def test_resume_gaps_do_not_duplicate_and_bad_batch_is_atomic(machines):
    a, b = machines
    for i in range(17):
        capture(a, f"video{i:06d}")
    a.refresh()
    batch = a.changes(0, limit=4)
    with pytest.raises(LinkError):
        b.apply(a.device, batch + [dict(batch[-1], seq=batch[-1]["seq"] + 1, field="path")])
    assert b.cursor(a.device) == 0 and b.search("")["total"] == 0
    b.apply(a.device, batch)
    b.apply(a.device, batch)
    exchange(a, b, 3)
    assert b.search("")["total"] == 17
    assert b.cursor(a.device) == a.changes(0, limit=100)[-1]["seq"]
    assert b.changes(0) == []
    assert a.refresh()["indexed"] == 0


def test_media_requires_known_item_and_fresh_single_link(machines, tmp_path):
    a, _ = machines
    folder = capture(a)
    thumb = folder / "thumbnail.jpg"
    thumb.write_bytes(b"\xff\xd8\xffTEST")
    a.refresh()
    key = a.read(VIDEO)["media"][0]["key"]
    for invalid in ["../source.json", "source.json", "thumbnail.jpg", "/tmp/test", ""]:
        with pytest.raises(LinkError):
            a.media(VIDEO, invalid, 0)
    os.link(thumb, tmp_path / "another")
    with pytest.raises(LinkError):
        a.media(VIDEO, key, 0)
    a.refresh()
    assert a.read(VIDEO)["media"] == []


def test_invalid_edit_cannot_manufacture_an_item_or_field(machines):
    a, _ = machines
    capture(a)
    a.refresh()
    for operation, value in [("remove_shelf", "../"), ("pin", True), ("pin", -1),
                             ("note", {}), ("hide", "false"), ("source", "foo")]:
        with pytest.raises(LinkError):
            a.edit(VIDEO, operation, value)
    with pytest.raises(LinkError):
        a.edit("arbitrary", "note", "test")
