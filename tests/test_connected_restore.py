"""One computer's index.db goes back to a backup. The pair keeps syncing."""
import os
import sqlite3

import pytest

from uoink_core import connected_store
from uoink_core.connected_store import Catalog, LinkError
from test_connected_library import VIDEO, capture, machines  # noqa: F401
from test_connected_transport import A, B, linked  # noqa: F401

OTHER = "xyzxyzxyzxy"
LOST = "lostlostlos"
LOCAL = "localonly_1"


class Released(Catalog):
    """3.21.0 counted from 1, refused restored histories and never renumbered."""

    def _counted(self, method, *args, **kwargs):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(connected_store, "_now", lambda: 0)
            return method(*args, **kwargs)

    def edit(self, *args):
        return self._counted(super().edit, *args)

    def refresh(self, *args):
        return self._counted(super().refresh, *args)

    def changes(self, *args, **kwargs):
        try:
            return super().changes(*args, **kwargs)
        finally:
            self._floor, self._resend = 0, False

    def apply(self, sender, changes, *, restored=False):
        super().apply(sender, changes)
        self._floor = 0


def run_as(service, kind):
    old = service.catalog
    service.catalog = kind(old.idx, old.root, old.roots, old.device)


def meet(*services):
    """Enough passes for a renumbered history to arrive on both sides."""
    for _ in range(3):
        for service in services:
            service.sync()


def view(service, item):
    found = service.catalog.read(item)
    return (found["title"], sorted(found["shelves"]), sorted(n["text"] for n in found["notes"]),
            [p["seconds"] for p in found["pins"]], len(found["cues"]))


def everything(service):
    found = service.catalog.search("", limit=100)
    assert found["total"] == len({item["item_id"] for item in found["items"]})
    return {item["item_id"] for item in found["items"]}


class Pair:
    def __init__(self, machines, linked, tmp_path, a_kind, b_kind):
        self.a, self.b, self.proxy = linked
        self.machines, self.path = machines, tmp_path / "backup.db"
        run_as(self.a, a_kind)
        run_as(self.b, b_kind)
        capture(machines[0])
        capture(machines[0], LOCAL, words="Only on the first computer.")
        capture(machines[1], OTHER, words="Count the ships in the bay.")
        link = self.a.manage("invite", {"kind": "computer"})["link"]
        self.b.manage("join", {"link": link, "confirm": True})
        meet(self.a, self.b)
        self.b.catalog.edit(OTHER, "add_shelf", "Boats")
        self.b.catalog.edit(VIDEO, "add_shelf", "River")
        meet(self.a, self.b)
        self.a.catalog.edit(OTHER, "remove_shelf", "Boats")
        self.a.catalog.edit(LOCAL, "add_shelf", "Kept")
        meet(self.a, self.b)
        with sqlite3.connect(self.path) as backup:
            machines[1].idx._conn.backup(backup)
        backup.close()
        # The history that the backup misses. The first computer reads it.
        capture(machines[1], LOST, words="Saved after the backup.")
        for number in range(6):
            self.b.catalog.edit(VIDEO, "note", "before the restore %d" % number)
        meet(self.a, self.b)
        # It also answers one of those changes.
        self.a.catalog.edit(VIDEO, "remove_shelf", "River")

    def restore(self, kind=Catalog):
        backup = sqlite3.connect(self.path)
        backup.backup(self.machines[1].idx._conn)
        backup.close()
        run_as(self.b, kind)

    def write(self):
        self.b.catalog.edit(OTHER, "note", "after the restore")
        self.b.catalog.edit(VIDEO, "pin", 12)

    def check(self):
        a, b = self.a, self.b
        for service in (a, b):
            assert service._last["online"] and "reason" not in service._last
            assert view(service, OTHER) == ("On the water", ["Water"], ["after the restore"], [], 1)
            found = view(service, VIDEO)
            assert found[1] == ["Water"] and found[3] == [12]  # River and Boats stay removed.
            assert view(service, LOCAL)[1] == ["Kept", "Water"]
        # An older backup is not a delete. The other computer keeps its copies.
        assert everything(a) == {VIDEO, OTHER, LOCAL, LOST}
        assert everything(b) == {VIDEO, OTHER, LOCAL}
        assert len(view(a, VIDEO)[2]) == 6
        # Nothing is sent again once both sides have it.
        before = [dict(row) for row in a.catalog.idx._conn.execute("SELECT * FROM connected_events ORDER BY actor,seq")]
        for _ in range(3):
            assert b.sync()["received"] == a.sync()["received"] == 0
        assert before == [dict(row) for row in
                          a.catalog.idx._conn.execute("SELECT * FROM connected_events ORDER BY actor,seq")]


@pytest.fixture
def pair(machines, linked, tmp_path):  # noqa: F811
    return lambda a_kind=Catalog, b_kind=Catalog: Pair(machines, linked, tmp_path, a_kind, b_kind)


@pytest.mark.parametrize("order", ["read_first", "write_first", "write_many"])
@pytest.mark.parametrize("reader", [Catalog, Released])
def test_changes_after_a_restore_reach_a_new_or_released_reader(pair, reader, order):
    p = pair(reader)
    p.restore()
    if order == "read_first":
        meet(p.a, p.b)
    p.write()
    if order == "write_many":
        # The new history has more changes than the reader's old position.
        for number in range(60):
            p.b.catalog.edit(OTHER, "pin", number)
            p.b.catalog.edit(OTHER, "unpin", number)
    meet(p.a, p.b)
    p.check()


@pytest.mark.parametrize("reader", [Catalog, Released])
def test_changes_stranded_by_the_released_version_arrive_after_an_update(pair, reader):
    p = pair(reader, Released)
    p.restore(Released)
    p.write()
    stuck = p.a.sync()
    assert stuck["online"] and stuck["received"] == 0  # What 3.21.0 reports.
    assert p.b.sync()["reason"] == "sync_reset"
    run_as(p.b, Catalog)
    meet(p.a, p.b)
    p.check()


def test_a_released_source_behaves_as_before(pair):
    p = pair(Catalog, Released)
    p.restore(Released)
    p.write()
    copies = everything(p.a)
    for _ in range(3):
        result = p.a.sync()
        assert result["online"] and result["received"] == 0 and "reason" not in result
        assert p.b.sync()["reason"] == "sync_reset"
    assert everything(p.a) == copies and view(p.a, OTHER)[2] == []


def test_a_clock_that_went_back_cannot_strand_changes(pair, monkeypatch):
    p = pair()
    p.restore()
    past = connected_store._now() - 86_400_000
    monkeypatch.setattr(connected_store, "_now", lambda: past)
    p.write()
    meet(p.a, p.b)
    p.check()


def test_an_interrupted_resend_continues_without_duplicates(pair, monkeypatch):
    p = pair(Catalog, Released)
    p.restore(Released)
    p.write()
    run_as(p.b, Catalog)
    p.a.sync()  # Tells the restored computer how far this one had read.
    p.b.sync()
    pages = p.b.catalog.changes
    calls = []

    def one_page(cursor):
        calls.append(cursor)
        if len(calls) == 2:
            raise LinkError("Cannot reach the other computer.", "peer_offline")
        return pages(cursor, limit=1)

    monkeypatch.setattr(p.b.catalog, "changes", one_page)
    first = p.a.sync()
    assert first["received"] == 1 and not first["online"]
    assert everything(p.a) == {VIDEO, OTHER, LOCAL, LOST}
    run_as(p.a, Catalog)  # The reader restarts here.
    second = p.a.sync()
    assert second["online"] and second["received"] and calls[2] == calls[1] > calls[0]
    meet(p.a, p.b)
    p.check()


def test_a_failed_resend_changes_nothing_and_is_retried(pair, monkeypatch):
    p = pair(Catalog, Released)
    p.restore(Released)
    p.write()
    run_as(p.b, Catalog)
    p.a.sync()
    db = p.b.catalog.idx._conn
    rows = "SELECT seq,item_id,field FROM connected_events WHERE actor=? ORDER BY seq"
    before = [tuple(row) for row in db.execute(rows, (p.b.catalog.device,))]
    db.execute("CREATE TEMP TRIGGER stop BEFORE UPDATE OF seq ON connected_events "
               "WHEN OLD.field LIKE 'pin:%' BEGIN SELECT RAISE(ABORT,'disk full'); END")
    with pytest.raises(sqlite3.Error):
        p.b.sync()
    assert before == [tuple(row) for row in db.execute(rows, (p.b.catalog.device,))]
    db.execute("DROP TRIGGER stop")
    meet(p.a, p.b)
    p.check()


def test_a_peer_cannot_use_up_the_numbers(machines):  # noqa: F811
    a, b = machines
    capture(a)
    a.refresh()
    assert a.changes(2**53 - 2) == []
    a.resend()
    a.edit(VIDEO, "note", "Still small enough.")
    assert a.cursor(a.device) < 2**42
    page = [dict(row, observed=2**53 - 2) for row in a.changes(0)]
    with pytest.raises(LinkError) as caught:
        b.apply(a.device, page, restored=True)
    assert caught.value.code == "sync_reset" and b.search("")["total"] == 0


LONG, SHORT, FIXED = "The longer copy", "Short", "Genuine correction"


def texts(a, b, key=VIDEO):
    return [service.catalog.read(key)["cues"][0]["text"] for service in (a, b)]


def rewritten(folder):
    """The same files written again with new times, as a retry, a shelf change or a file restore does."""
    for path in folder.iterdir():
        if path.is_file():
            path.write_bytes(path.read_bytes())
            later = path.stat().st_mtime + 7
            os.utime(path, (later, later))


def short_then_long(machines, linked):
    """The second computer saved a short copy. The first one has the long one, and both show it."""
    a, b, _ = linked
    folder = capture(machines[1], words=SHORT)
    b.manage("join", {"link": a.manage("invite", {"kind": "computer"})["link"], "confirm": True})
    meet(a, b)
    capture(machines[0], words=LONG)
    meet(a, b)
    assert texts(a, b) == [LONG, LONG]
    return a, b, folder


def test_writing_the_same_save_again_keeps_the_other_computers_copy(machines, linked):
    a, b, folder = short_then_long(machines, linked)
    before = b.catalog.cursor(b.catalog.device)
    rewritten(folder)
    assert b.sync()["indexed"] == 1
    meet(a, b)
    # Nothing was sent, and nothing is found to do on the next pass.
    assert texts(a, b) == [LONG, LONG] and b.catalog.cursor(b.catalog.device) == before
    assert b.sync()["indexed"] == 0
    # A real change to the short copy still counts, even though it is shorter.
    capture(machines[1], words="Trimmed on purpose")
    meet(a, b)
    assert texts(a, b) == ["Trimmed on purpose"] * 2


@pytest.mark.parametrize("files_too", [False, True])
def test_a_restore_leaves_a_save_it_did_not_change_alone(machines, linked, tmp_path, files_too):
    a, b, folder = short_then_long(machines, linked)
    rewritten(folder)
    meet(a, b)
    with sqlite3.connect(tmp_path / "backup.db") as backup:
        machines[1].idx._conn.backup(backup)
    backup.close()
    capture(machines[1], OTHER, words="Saved after the backup.")
    meet(a, b)
    backup = sqlite3.connect(tmp_path / "backup.db")
    backup.backup(machines[1].idx._conn)
    backup.close()
    if files_too:
        rewritten(folder)
    run_as(b, Catalog)
    meet(a, b)
    meet(a, b)
    assert texts(a, b) == [LONG, LONG]


@pytest.mark.parametrize("before_they_meet", ["nothing", "a_note", "a_scan"])
def test_a_save_changed_after_the_backup_is_kept_where_it_still_exists(machines, linked, tmp_path, before_they_meet):
    a, b, folder = short_then_long(machines, linked)
    with sqlite3.connect(tmp_path / "backup.db") as backup:
        machines[1].idx._conn.backup(backup)
    backup.close()
    capture(machines[1], words=FIXED)
    meet(a, b)
    assert texts(a, b) == [FIXED, FIXED]
    # The second computer goes back to its backup, files and all.
    backup = sqlite3.connect(tmp_path / "backup.db")
    backup.backup(machines[1].idx._conn)
    backup.close()
    capture(machines[1], words=SHORT)
    run_as(b, Catalog)
    if before_they_meet == "a_note":
        b.catalog.edit(VIDEO, "note", "typed after the restore")
    elif before_they_meet == "a_scan":
        b.catalog.refresh()
    meet(a, b)
    meet(a, b)
    # The first computer keeps the correction. The restored one shows what its
    # backup showed. Neither falls back to the short copy.
    assert texts(a, b) == [FIXED, LONG]
    # The next change on either computer brings them back together.
    capture(machines[0], words="Edited again")
    meet(a, b)
    assert texts(a, b) == ["Edited again"] * 2
