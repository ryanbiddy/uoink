"""One reader per profile, counting every thread that works for it."""
import select
import threading

import pytest

from uoink_core import connected
from uoink_core.connected import LinkError, Service
from test_connected_library import VIDEO, capture, machines  # noqa: F401
from test_connected_transport import (A, _beside, _drain, _phone_key, _raw_request,  # noqa: F401
                                      hold, linked)


def _another(machine, proxy, **options):
    return Service(machine.idx, machine.root, machine.roots, port=0, send=proxy, auto=False, **options)


def _code(call):
    with pytest.raises(LinkError) as caught:
        call()
    return caught.value.code


def test_a_second_reader_on_an_open_profile_only_reports(machines, linked):
    a, _, proxy = linked
    token = _phone_key(a, proxy)
    saved = a._statefile.read_bytes()
    again = _another(machines[0], proxy)
    try:
        again.boot()  # Not waited for: the first reader is open, not closing.
        status = again.manage("status", {})
        assert status["warning_code"] == "unavailable" and status["phone"] and status["address"] == A
        assert not again.port and again.catalog is None
        for action, data in (("pause", {}), ("revoke_phone", {}), ("disable", {"confirm": True}), ("sync", {})):
            assert _code(lambda: again.manage(action, data)) == "unavailable"
        assert _code(again.sync) == "unavailable"
        assert a._statefile.read_bytes() == saved and proxy.request(A, "/api/search", {}, token)[0] == 200
        # The first reader removes the phone and closes. The second reads the file again before it acts.
        a.manage("revoke_phone", {})
        assert a.close() is True
        status = again.manage("status", {})
        assert status["enabled"] and not status["phone"] and not status["warning_code"]
        proxy.hosts[A] = again
        assert proxy.request(A, "/api/search", {}, token)[0] == 403
    finally:
        again.close()


def test_an_owner_call_that_arrives_after_close_changes_nothing(machines, linked):
    a, _, proxy = linked
    a.manage("pause", {})
    saved = a._statefile.read_bytes()
    assert a.close() is True
    assert _code(lambda: a.manage("resume", {})) == "unavailable"
    assert _code(lambda: a.manage("revoke_phone", {})) == "unavailable"
    assert a.manage("status", {})["paused"]  # It can still say what it was.
    # The same if the call had got in just before the reader closed.
    with a._lock:
        assert _code(lambda: a._save(dict(a._cfg, phone=None))) == "unavailable"
        assert _code(lambda: a._start({k: v for k, v in a._cfg.items() if k != "paused"})) == "unavailable"
    assert a._listen() is False
    assert a.port is None and a._statefile.read_bytes() == saved


def test_a_connection_accepted_just_before_close_is_shut_and_counted(machines, linked, hold, monkeypatch):
    monkeypatch.setattr(connected, "_SETTLE", 0.3)
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    # The serve thread has accepted the connection. Its handler thread has not run a line yet.
    starting = hold(connected._Listener, "process_request_thread")
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert starting.reached.wait(5)
    assert a.close() is False and select.select([client], [], [], 2)[0]
    again = _another(machines[0], proxy)
    try:
        again.boot()
        assert again.status()["warning_code"] == "unavailable" and not again.port
        starting.release()
        assert _drain(client) == b""
        assert a._lease.drained(5)
        assert again.manage("status", {})["enabled"]
    finally:
        starting.release()
        again.close()


def test_a_reader_whose_sync_worker_cannot_start_stops_listening(machines, linked, monkeypatch):
    a, _, proxy = linked
    a.manage("pause", {})
    a._auto = True
    start = threading.Thread.start

    def no_sync_thread(thread):
        if thread.name == "Library sync":
            raise RuntimeError("can't start new thread")
        return start(thread)

    with monkeypatch.context() as broken:
        broken.setattr(threading.Thread, "start", no_sync_thread)
        with pytest.raises(RuntimeError):
            a.manage("resume", {})
    assert a.port is None and not a.status()["enabled"]
    # The owner tries again and it works.
    assert a.manage("resume", {})["enabled"] and a._worker.is_alive()


def test_close_counts_a_disconnect_that_is_still_running(machines, linked, hold, monkeypatch):
    monkeypatch.setattr(connected, "_SETTLE", 0.3)
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    a.manage("edit", {"item_id": VIDEO, "operation": "note", "value": "owner note"})
    clearing = hold(a.catalog, "forget")
    disconnecting = _beside(a.manage, "disable", {"confirm": True})
    assert clearing.reached.wait(5)
    assert a.close() is False
    again = _another(machines[0], proxy)
    try:
        again.boot()
        assert again.status()["warning_code"] == "unavailable" and again.catalog is None
        clearing.release()
        disconnecting.join(5)
        # The closed reader cleared its copies and could not record that it had finished.
        assert isinstance(disconnecting.error, LinkError) and disconnecting.error.code == "unavailable"
        assert a._lease.drained(5)
        # The next reader says so, and Disconnect finishes it. Nothing ran beside it.
        status = again.manage("status", {})
        assert (status["warning_code"], status["paused"]) == ("disconnect_pending", True)
        assert not again.manage("disable", {"confirm": True})["configured"]
    finally:
        clearing.release()
        again.close()
