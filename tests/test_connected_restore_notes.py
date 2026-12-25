"""One paired computer goes back to an older index.db. The other keeps what is newer.

This is the app as it ships, with SYNC_AFTER_RESTORE off. A change or a restored history that
is sent after a restore looks newer than it is, and it replaced the newer version on both
computers. Off, the restored computer behaves like 3.21.0. The two can stop updating each
other, which is not asserted: pairing again fixes it, and which version should win is not decided.
"""
import sqlite3

import pytest

import moments
from test_connected_library import VIDEO, capture, machines  # noqa: F401
from test_connected_restore import LOST, OTHER, Released, everything, meet, run_as, view
from test_connected_transport import A, B, linked  # noqa: F401
from uoink_core.connected_store import Catalog, LinkError

# The other computer, the restored computer before its restore, and after it.
VERSIONS = {
    "both_current": (Catalog, Catalog, Catalog),
    "updated_after_the_backup": (Catalog, Released, Catalog),
    "other_on_3_21_0": (Released, Catalog, Catalog),
}


def notes(service):
    return sorted(note["text"] for note in service.catalog.read(VIDEO)["notes"])


@pytest.mark.parametrize("after", ["sync_only", "restored_edits_elsewhere", "other_edits_elsewhere"])
@pytest.mark.parametrize("changed_by", ["restored", "other"])
@pytest.mark.parametrize("written_by", ["restored", "other"])
@pytest.mark.parametrize("versions", list(VERSIONS))
def test_the_other_computer_keeps_the_newer_note(
        machines, linked, tmp_path, versions, written_by, changed_by, after):  # noqa: F811
    other, restored, _proxy = linked
    other_kind, before, updated = VERSIONS[versions]
    run_as(other, other_kind)
    run_as(restored, before)
    capture(machines[0])
    capture(machines[1], OTHER, words="Count the ships in the bay.")
    link = other.manage("invite", {"kind": "computer"})["link"]
    restored.manage("join", {"link": link, "confirm": True})
    meet(other, restored)

    who = {"restored": restored, "other": other}
    who[written_by].catalog.edit(VIDEO, "note", "first wording")
    meet(other, restored)
    note = restored.catalog.read(VIDEO)["notes"][0]["id"]
    backup = sqlite3.connect(tmp_path / "backup.db")
    machines[1].idx._conn.backup(backup)
    who[changed_by].catalog.edit(VIDEO, "change_note", {"id": note, "text": "second wording"})
    meet(other, restored)
    assert notes(other) == notes(restored) == ["second wording"]

    backup.backup(machines[1].idx._conn)
    backup.close()
    run_as(restored, updated)
    if after == "restored_edits_elsewhere":
        restored.catalog.edit(OTHER, "pin", 12)
    if after == "other_edits_elsewhere":
        other.catalog.edit(OTHER, "pin", 12)
    meet(other, restored)
    meet(other, restored)

    assert notes(other) == ["second wording"]
    if changed_by == "other":
        assert notes(restored) == ["second wording"]


@pytest.mark.parametrize("first", ["restored", "other"])
@pytest.mark.parametrize("versions", list(VERSIONS))
def test_a_change_the_backup_caught_before_it_was_shared_replaces_nothing(
        machines, linked, tmp_path, versions, first):  # noqa: F811
    """Sharing looks for changes every 90 seconds, so a backup can hold one it has not seen."""
    other, restored, _proxy = linked
    other_kind, before, updated = VERSIONS[versions]
    run_as(other, other_kind)
    run_as(restored, before)
    idx = machines[1].idx
    capture(machines[1], words="The old transcript.", shelf="Land")
    link = other.manage("invite", {"kind": "computer"})["link"]
    restored.manage("join", {"link": link, "confirm": True})
    meet(other, restored)

    capture(machines[1], words="The old transcript.", shelf="Water")
    moments.add(idx, VIDEO, 5)
    backup = sqlite3.connect(tmp_path / "backup.db")
    idx._conn.backup(backup)
    meet(other, restored)
    assert view(other, VIDEO)[1] == ["Water"] and view(other, VIDEO)[3] == [5]

    # Save it again into another folder. The backup still points at the old files.
    old = machines[1].root / "output" / VIDEO
    held = old.rename(old.with_name("held"))
    capture(machines[1], words="The newer transcript.", shelf="Land")
    newer = old.rename(old.with_name("newer"))
    held.rename(old)
    row = dict(idx.get_yoink(VIDEO), corpus_path=str(newer / "source.md"), sidecar_path=str(newer / "source.json"))
    idx.upsert_yoink(row, content="The newer transcript.")
    moments.remove(idx, VIDEO, 5)
    meet(other, restored)
    kept = other.catalog.read(VIDEO)
    assert "newer" in kept["cues"][0]["text"] and kept["shelves"] == ["Land"] and kept["pins"] == []

    backup.backup(idx._conn)
    backup.close()
    run_as(restored, updated)
    {"restored": restored, "other": other}[first].sync()
    meet(other, restored)
    assert other.catalog.read(VIDEO) == kept


def test_pairing_again_after_a_restore_shares_new_changes_both_ways(machines, linked, tmp_path):  # noqa: F811
    """The steps in docs/connected-library.md. Connected notes don't survive them, so people copy those first."""
    other, restored, _proxy = linked
    capture(machines[0])
    capture(machines[1], OTHER, words="Count the ships in the bay.")
    link = other.manage("invite", {"kind": "computer"})["link"]
    restored.manage("join", {"link": link, "confirm": True})
    meet(other, restored)
    backup = sqlite3.connect(tmp_path / "backup.db")
    machines[1].idx._conn.backup(backup)
    for number in range(4):
        restored.catalog.edit(VIDEO, "note", "after the backup %d" % number)
    meet(other, restored)
    other.catalog.edit(VIDEO, "pin", 12)
    backup.backup(machines[1].idx._conn)
    backup.close()

    for service, address in ((other, A), (restored, B)):
        service.manage("disable", {"confirm": True})
        service.manage("enable", {"address": address, "confirm": True})
    link = other.manage("invite", {"kind": "computer"})["link"]
    restored.manage("join", {"link": link, "confirm": True})
    meet(other, restored)
    assert everything(other) == everything(restored) == {VIDEO, OTHER}
    assert notes(other) == notes(restored) == []
    restored.catalog.edit(VIDEO, "note", "typed again")
    other.catalog.edit(OTHER, "pin", 7)
    meet(other, restored)
    for service in (other, restored):
        assert service._last["online"] and "reason" not in service._last
        assert notes(service) == ["typed again"]
        assert [pin["seconds"] for pin in service.catalog.read(OTHER)["pins"]] == [7]


def test_a_restored_computer_refuses_a_peer_that_saw_later_changes(machines, linked, tmp_path):  # noqa: F811
    """As in 3.21.0. Taking the change would mix it with a history the peer has already moved past."""
    other, restored, _proxy = linked
    capture(machines[0])
    link = other.manage("invite", {"kind": "computer"})["link"]
    restored.manage("join", {"link": link, "confirm": True})
    meet(other, restored)
    restored.catalog.edit(VIDEO, "note", "first wording")
    meet(other, restored)
    note = restored.catalog.read(VIDEO)["notes"][0]["id"]
    backup = sqlite3.connect(tmp_path / "backup.db")
    machines[1].idx._conn.backup(backup)
    restored.catalog.edit(VIDEO, "change_note", {"id": note, "text": "second wording"})
    meet(other, restored)
    other.catalog.edit(VIDEO, "pin", 12)
    backup.backup(machines[1].idx._conn)
    backup.close()
    run_as(restored, Catalog)

    cursor = restored.catalog.cursor(other.catalog.device)
    result = restored.sync()
    assert result["reason"] == "sync_reset" and result["received"] == 0 and not result["online"]
    assert restored.catalog.cursor(other.catalog.device) == cursor
    assert notes(restored) == ["first wording"] and view(restored, VIDEO)[3] == []


def test_the_documented_steps_keep_a_hidden_note_and_the_newer_transcript(machines, linked, tmp_path):  # noqa: F811
    """Every step of "Restoring a backup" in docs/connected-library.md, in order."""
    other, restored, _proxy = linked
    capture(machines[1], words="The old transcript.", shelf="Land")
    link = other.manage("invite", {"kind": "computer"})["link"]
    restored.manage("join", {"link": link, "confirm": True})
    meet(other, restored)
    # The backup catches a shelf and a pin that were not shared yet.
    capture(machines[1], words="The old transcript.", shelf="Water")
    moments.add(machines[1].idx, VIDEO, 5)
    backup = sqlite3.connect(tmp_path / "backup.db")
    machines[1].idx._conn.backup(backup)
    moments.remove(machines[1].idx, VIDEO, 5)
    capture(machines[1], words="The newer transcript.", shelf="Land")
    capture(machines[1], LOST, words="Saved after the backup.")
    restored.sync()
    restored.catalog.edit(VIDEO, "note", "on a hidden save")
    restored.catalog.edit(VIDEO, "hide", True)
    meet(other, restored)

    def background():
        # Sharing runs on its own between any two steps.
        other_result, restored_result = other.port and other.sync(), restored.port and restored.sync()
        return [r["online"] for r in (other_result, restored_result) if r]

    # 1 and 2. Pause the other computer, then restore.
    other.manage("pause", {})
    assert background() == [False]
    backup.backup(machines[1].idx._conn)
    backup.close()
    run_as(restored, Catalog)
    assert background() == [False]

    # 3. Copy, with the hidden saves shown and restored.
    assert {item["item_id"] for item in other.catalog.search("")["items"]} == {LOST}
    hidden = [item["item_id"] for item in other.catalog.search("", hidden=True)["items"]]
    for item in hidden:
        with pytest.raises(LinkError):
            other.catalog.read(item)
        other.manage("edit", {"item_id": item, "operation": "restore", "value": True})
    copied = {item: other.catalog.read(item) for item in everything(other)}
    assert [note["text"] for note in copied[VIDEO]["notes"]] == ["on a hidden save"]
    assert copied[VIDEO]["shelves"] == ["Land"] and copied[VIDEO]["pins"] == []

    # 4. A newer transcript under an old date, and a save the backup doesn't have.
    assert "newer" in copied[VIDEO]["cues"][0]["text"] and "after the backup" in copied[LOST]["cues"][0]["text"]
    assert machines[1].idx.get_yoink(LOST) is None
    assert copied[VIDEO]["saved"] == restored.catalog.search("")["items"][0]["saved"]
    capture(machines[1], LOST, words="Saved after the backup.")

    # 5. Neither file has the note, so copying it was the only way to keep it.
    archive = other.manage("disable", {"confirm": True})["archive"]
    text = (machines[0].root / "connected" / archive).read_text(encoding="utf-8")
    assert '"hidden"' in text and "on a hidden save" not in text
    assert not restored.manage("disable", {"confirm": True}).get("archive")
    assert not Catalog.leftovers(machines[0].idx) and not Catalog.leftovers(machines[1].idx)

    # 6. Pair again and add everything back.
    for service, address in ((other, A), (restored, B)):
        service.manage("enable", {"address": address, "confirm": True})
    link = other.manage("invite", {"kind": "computer"})["link"]
    restored.manage("join", {"link": link, "confirm": True})
    meet(other, restored)
    assert everything(other) == everything(restored) == {VIDEO, LOST}
    other.catalog.edit(VIDEO, "note", copied[VIDEO]["notes"][0]["text"])
    other.catalog.edit(VIDEO, "hide", True)
    meet(other, restored)
    for service in (other, restored):
        assert service._last["online"] and "reason" not in service._last
        assert [item["item_id"] for item in service.catalog.search("", hidden=True)["items"]] == hidden == [VIDEO]
        assert "after the backup" in service.catalog.read(LOST)["cues"][0]["text"]
