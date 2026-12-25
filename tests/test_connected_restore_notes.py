"""A note is changed, then one paired computer goes back to an older index.db.

The computer that was not restored must keep the newer note. A restored history that is
sent again looks newer than it is, and the older note then replaced the newer one on both.

When the restored computer made the change itself, it shows the older note again. 3.21.0
does the same. Which version should win there is not decided, so it is not asserted.
"""
import sqlite3

import pytest

from test_connected_library import VIDEO, capture, machines  # noqa: F401
from test_connected_restore import OTHER, Released, meet, run_as
from test_connected_transport import A, B, linked  # noqa: F401
from uoink_core import connected_store
from uoink_core.connected_store import Catalog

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
    if after != "sync_only":  # New changes still arrive, in both directions.
        assert [p["seconds"] for p in other.catalog.read(OTHER)["pins"]] == [12]
        assert [p["seconds"] for p in restored.catalog.read(OTHER)["pins"]] == [12]


@pytest.mark.parametrize("typed_on", ["restored", "other"])
def test_changing_the_note_again_brings_both_back_together(machines, linked, tmp_path, typed_on):  # noqa: F811
    """What docs/connected-library.md tells people to do when the two versions differ."""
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
    backup.backup(machines[1].idx._conn)
    backup.close()
    run_as(restored, Catalog)
    meet(other, restored)

    {"restored": restored, "other": other}[typed_on].catalog.edit(
        VIDEO, "change_note", {"id": note, "text": "third wording"})
    meet(other, restored)
    assert notes(other) == notes(restored) == ["third wording"]


def test_after_a_restore_a_clock_that_is_behind_loses_no_newer_note(
        machines, linked, tmp_path, monkeypatch):  # noqa: F811
    """The first change can be skipped, as in 3.21.0. The newer note stays and later changes arrive."""
    other, restored, _proxy = linked
    capture(machines[0])
    link = other.manage("invite", {"kind": "computer"})["link"]
    restored.manage("join", {"link": link, "confirm": True})
    meet(other, restored)
    backup = sqlite3.connect(tmp_path / "backup.db")
    machines[1].idx._conn.backup(backup)
    restored.catalog.edit(VIDEO, "note", "written after the backup")
    meet(other, restored)
    backup.backup(machines[1].idx._conn)
    backup.close()
    run_as(restored, Catalog)

    past = connected_store._now() - 86_400_000
    monkeypatch.setattr(connected_store, "_now", lambda: past)
    restored.catalog.edit(VIDEO, "note", "first after the restore")
    meet(other, restored)
    restored.catalog.edit(VIDEO, "note", "second after the restore")
    meet(other, restored)
    assert "written after the backup" in notes(other)
    assert "second after the restore" in notes(other)
    assert {"first after the restore", "second after the restore"} <= set(notes(restored))
