"""A reader that has closed answers nobody, holds no port and writes nothing.

The dashboard's workbench closes one reader and can open another on the same
profile and port while work on the first is still running.
"""
import json
import logging
import os
import select
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from uoink_core import connected, workbench
from uoink_core.connected import LinkError, Service
from test_connected_library import VIDEO, capture, machines  # noqa: F401
from test_connected_transport import (A, _drain, _hold_answer, _phone_key, _raw_request,  # noqa: F401
                                      _was_cut, hold, linked)


class _start(threading.Thread):
    """Run one call beside the test. `error` is what it raised, if anything."""

    def __init__(self, call, *args):
        super().__init__(daemon=True)
        self.call, self.args, self.error = call, args, None
        self.start()

    def run(self):
        try:
            self.call(*self.args)
        except BaseException as error:
            self.error = error

    def done(self, seconds=5):
        """It finished in time and raised nothing."""
        self.join(seconds)
        return not self.is_alive() and self.error is None


def _wait_for(condition, seconds=5):
    until = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < until, "the test never got to the state it needs"
        time.sleep(0.005)


def _lock_is_taken(service):
    if not service._lock.acquire(blocking=False):
        return True
    service._lock.release()
    return False


def _dashboard(service, machine, monkeypatch):
    """The workbench as the desktop helper runs it, with `service` as its reader."""
    monkeypatch.setattr(workbench, "_reader", service)
    monkeypatch.setattr(connected, "PORT", service.port)
    return SimpleNamespace(DATA_ROOT=machine.root, _get_index=lambda: machine.idx,
                           _isolated_binding=lambda: None, log=logging.getLogger("test"))


def _ask(backend, action, **params):
    return workbench.dispatch(backend, {"group": "connected", "action": action, "params": params})


def _code(call):
    with pytest.raises(LinkError) as caught:
        call()
    return caught.value.code


def _occupy(port):
    """Another program on the reader's port."""
    busy = socket.socket()
    if os.name != "nt":
        # A connection that just closed can keep the port in TIME_WAIT. The
        # reader's listener sets this option too, and still cannot share the
        # port with another listener.
        busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    busy.bind(("127.0.0.1", port))
    busy.listen()
    return busy


def _free(port):
    try:
        _occupy(port).close()
    except OSError:
        return False
    return True


@pytest.mark.parametrize("stage", ["committed", "started"])
def test_a_closing_reader_ends_its_answer_before_another_opens_on_its_port(
        stage, linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    m = machines[0]
    capture(m)
    a.sync()
    token, port = _phone_key(a, proxy), a.port
    backend = _dashboard(a, m, monkeypatch)
    answer = _hold_answer(hold, stage)
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert answer.reached.wait(5)
    searching = closing = None
    try:
        with m.idx._lock:
            # An owner search waits for the index and keeps the reader's lock.
            searching = _start(_ask, backend, "search")
            _wait_for(lambda: _lock_is_taken(a))
            closing = _start(workbench.close)
            # The answer ends as the reader closes. It does not wait for that search.
            assert select.select([client], [], [], 5)[0]
            status, reply = _ask(backend, "revoke_phone")
            assert closing.done(1)
            # A new reader has the port. The owner removed the phone there.
            assert (status, reply["phone"], reply["port"]) == (200, False, port), reply
            assert workbench._reader is not a
            proxy.hosts[A] = workbench._reader
            assert proxy.request(A, "/api/search", {}, token)[0] == 403
            answer.release()
            head, _, body = _drain(client).partition(b"\r\n\r\n")
            assert body == b"" and (stage == "started") == head.startswith(b"HTTP/1.0 200 ")
        assert _was_cut(answer)
    finally:
        answer.release()
        client.close()
        for thread in (searching, closing):
            if thread:
                thread.join(5)
        workbench.close()


@pytest.mark.parametrize("action", ["search", "disable"])
def test_closing_does_not_wait_for_an_owner_request(action, linked, machines, monkeypatch):
    a, _, proxy = linked
    m = machines[0]
    capture(m)
    a.sync()
    backend = _dashboard(a, m, monkeypatch)
    with m.idx._lock:
        asking = _start(lambda: _ask(backend, action, **({"confirm": True} if action == "disable" else {})))
        _wait_for(lambda: _lock_is_taken(a))
        if action == "disable":
            _wait_for(lambda: a.port is None)
        closing = _start(workbench.close)
        assert closing.done(3) and asking.is_alive()
        assert a.port is None and workbench._reader is None
    asking.join(5)
    assert not asking.is_alive()
    if action == "disable":
        # The closed reader could not record that the disconnect finished. The
        # next one says so, and choosing Disconnect again finishes it.
        status, reply = _ask(backend, "status")
        try:
            assert (reply["warning_code"], reply["paused"], reply["port"]) == ("disconnect_pending", True, None)
            status, reply = _ask(backend, "disable", confirm=True)
            assert status == 200 and not reply["configured"], reply
        finally:
            workbench.close()


def test_a_reader_that_closes_while_binding_its_port_stays_closed(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    m = machines[0]
    capture(m)
    a.sync()
    token, port = _phone_key(a, proxy), a.port
    backend = _dashboard(a, m, monkeypatch)
    workbench.close()
    stale = None
    try:
        with _occupy(port):
            # The next reader finds the port busy and its sync worker tries again.
            binding = hold(Service, "_listen", lambda *args: threading.current_thread().name == "Library sync")
            workbench.boot(backend)
            stale = workbench._reader
            assert binding.reached.wait(5)
            assert stale.status()["warning_code"] == "port_busy"
            closing = _start(workbench.close)
            _wait_for(stale._stop.is_set)
        # The port is free now, and the worker is past its check that the reader was running.
        binding.release()
        assert closing.done()
        stale._worker.join(5)
        assert not stale._worker.is_alive()
        # The worker did go on to listen, and the closed reader refused.
        assert binding.outcome == ("returned", False)
        assert stale.port is None and not stale.status()["enabled"] and _free(port)
        # Nobody listens on the port, so the next reader gets it and the owner's removal counts.
        workbench.boot(backend)
        assert workbench._reader is not stale and workbench._reader.port == port
        status, reply = _ask(backend, "revoke_phone")
        assert (status, reply["phone"]) == (200, False), reply
        proxy.hosts[A] = workbench._reader
        assert proxy.request(A, "/api/search", {"query": "lighthouse"}, token)[0] == 403
        assert not binding.timed_out
    finally:
        workbench.close()
        if stale:
            stale.close()


def test_a_closed_reader_cannot_be_started_again(linked, machines, monkeypatch):
    a, _, proxy = linked
    backend = _dashboard(a, machines[0], monkeypatch)
    a.manage("pause", {})
    paused = a._statefile.read_bytes()
    workbench.close()
    # A dashboard request that had already picked this reader arrives after it closed.
    assert _code(lambda: a.manage("resume", {})) == "unavailable"
    assert _code(lambda: a.manage("status", {})) == "unavailable"
    # The same if closing lands after that request's first check.
    assert _code(lambda: a._start({k: v for k, v in a._cfg.items() if k != "paused"})) == "unavailable"
    assert a._listen() is False
    assert a.port is None and a._worker is None and a._statefile.read_bytes() == paused
    # The owner asks again and the workbench opens a new reader.
    status, reply = _ask(backend, "resume")
    try:
        assert (status, reply["enabled"]) == (200, True) and workbench._reader is not a
    finally:
        workbench.close()


def test_a_closed_reader_never_writes_the_pairing_file(linked, machines):
    a, b, proxy = linked
    b.manage("join", {"link": a.manage("invite", {"kind": "computer"})["link"], "confirm": True})
    token = _phone_key(a, proxy)
    pending = a._cfg["peer"]
    assert pending["pending"] is True
    a.close()
    m = machines[0]
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        again.boot()
        proxy.hosts[A] = again
        again.manage("revoke_phone", {})
        saved = a._statefile.read_bytes()
        # Work that was under way on the old reader still holds the phone's key
        # in memory. Writing that down would pair the phone again at the next start.
        with a._lock:
            assert _code(lambda: a._confirm(pending)) == "unavailable"
            assert _code(lambda: a._save(dict(a._cfg, paused=True))) == "unavailable"
        assert _code(lambda: a.manage("pause", {})) == "unavailable"
        assert a._statefile.read_bytes() == saved
        assert proxy.request(A, "/api/search", {}, token)[0] == 403
    finally:
        again.close()
    last = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        last.boot()
        assert not last.status()["phone"] and last.status()["paired"]
    finally:
        last.close()


def test_the_pairing_file_is_final_once_a_reader_has_closed(linked, machines, hold):
    a, _, proxy = linked
    token = _phone_key(a, proxy)
    # The owner removes the phone, and the file write is slow.
    writing = hold(connected, "encode", lambda value: "address" in value and not value.get("phone"))
    removing = _start(a.manage, "revoke_phone", {})
    assert writing.reached.wait(5)
    closing = _start(a.close)
    closing.join(0.3)
    assert closing.is_alive()  # It lets a write that has begun finish, so no write can come later.
    writing.release()
    assert closing.done() and removing.done()
    saved = a._statefile.read_bytes()
    assert json.loads(saved)["phone"] is None and writing.outcome[0] == "returned"
    with a._lock:
        assert _code(lambda: a._save(dict(a._cfg, phone="0" * 64))) == "unavailable"
    assert a._statefile.read_bytes() == saved
    m = machines[0]
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        again.boot()
        proxy.hosts[A] = again
        assert again.port and not again.status()["phone"]
        assert proxy.request(A, "/api/search", {}, token)[0] == 403
    finally:
        again.close()


def test_a_disconnect_left_running_on_a_closed_reader_removes_nothing(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    m = machines[0]
    capture(m)
    a.sync()
    backend = _dashboard(a, m, monkeypatch)
    a.manage("edit", {"item_id": VIDEO, "operation": "note", "value": "first owner note"})
    archive = m.root / "connected" / ("my-edits-" + a.catalog.device + ".jsonl")
    # The old reader's disconnect has marked the pairing and is about to clear the library.
    clearing = hold(a.catalog, "forget")
    old = []
    disconnecting = _start(lambda: old.append(_ask(backend, "disable", confirm=True)))
    assert clearing.reached.wait(5)
    try:
        workbench.close()
        # The owner finishes the disconnect on the next reader and starts over.
        assert _ask(backend, "status")[1]["disconnecting"]
        assert _ask(backend, "disable", confirm=True)[0] == 200
        assert "first owner note" in archive.read_text(encoding="utf-8")
        status, reply = _ask(backend, "enable", confirm=True, address=A)
        assert status == 200 and reply["device"] != a.catalog.device
        workbench._reader.catalog.refresh()
        assert _ask(backend, "edit", item_id=VIDEO, operation="note", value="second owner note")[0] == 200
        clearing.release()
        disconnecting.join(5)
        assert not disconnecting.is_alive() and old[0][1]["code"] == "unavailable"
        assert isinstance(clearing.outcome, LinkError) and clearing.outcome.code == "unavailable"
        for _ in range(2):
            # Now, and after the helper starts again.
            assert "first owner note" in archive.read_text(encoding="utf-8")
            assert _ask(backend, "read", item_id=VIDEO)[1]["notes"][0]["text"] == "second owner note"
            workbench.close()
            workbench.boot(backend)
            workbench._reader.catalog.refresh()
    finally:
        clearing.release()
        workbench.close()


def test_a_sync_page_left_running_on_a_closed_reader_is_not_applied(linked, machines, monkeypatch, hold):
    a, b, proxy = linked
    m = machines[0]
    capture(machines[1])
    b.manage("join", {"link": a.manage("invite", {"kind": "computer"})["link"], "confirm": True})
    b.sync()
    a.close()
    auto = Service(m.idx, m.root, m.roots, port=0, send=proxy)
    proxy.hosts[A] = auto
    applying = hold(connected.Catalog, "apply", lambda catalog, *args, **kwargs: catalog.idx is m.idx)

    def offline(*args):
        raise OSError("offline")

    def without_a_peer(backend, make=workbench._new_reader):
        reader = make(backend)
        reader._send = offline
        return reader

    try:
        auto.boot()
        assert applying.reached.wait(5)
        backend = _dashboard(auto, m, monkeypatch)
        monkeypatch.setattr(workbench, "_new_reader", without_a_peer)
        workbench.close()
        assert auto._worker.is_alive()
        # The owner disconnects on the next reader. The other computer's copies are gone.
        status, reply = _ask(backend, "disable", confirm=True)
        assert status == 200 and not reply["configured"] and not connected.Catalog.leftovers(m.idx)
        applying.release()
        auto._worker.join(5)
        assert not auto._worker.is_alive()
        assert isinstance(applying.outcome, LinkError) and applying.outcome.code == "unavailable"
        assert not connected.Catalog.leftovers(m.idx)
        status, reply = _ask(backend, "enable", address=A, confirm=True)
        assert status == 200 and reply["enabled"], reply
    finally:
        applying.release()
        workbench.close()
        auto.close()


def test_closing_while_sharing_resumes_leaves_nothing_running(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    backend = _dashboard(a, machines[0], monkeypatch)
    port = a.port
    a.manage("pause", {})
    a._auto = True
    # Resume has the listener up and is about to start the sync worker.
    starting = hold(threading.Thread, "start", lambda thread: thread.name == "Library sync")
    resuming = _start(_ask, backend, "resume")
    assert starting.reached.wait(5)
    closing = _start(workbench.close)
    assert closing.done() and a.port is None and _free(port)
    starting.release()
    assert resuming.done() and starting.outcome == ("returned", None)
    a._worker.join(5)
    assert not a._worker.is_alive() and a.port is None


def test_the_port_is_free_when_close_returns_during_a_pause(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    backend = _dashboard(a, machines[0], monkeypatch)
    port = a.port
    # Pause has taken the listener and has not shut it down yet.
    stopping = hold(a._listener, "shutdown")
    pausing = _start(_ask, backend, "pause")
    assert stopping.reached.wait(5)
    closing = _start(workbench.close)
    closing.join(0.3)
    assert closing.is_alive() and not _free(port)
    stopping.release()
    assert closing.done() and _free(port)
    assert pausing.done()
    status, reply = _ask(backend, "resume")
    try:
        assert (status, reply["enabled"], reply["port"]) == (200, True, port), reply
    finally:
        workbench.close()


def test_the_port_is_free_when_close_returns_during_a_bind(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    backend = _dashboard(a, machines[0], monkeypatch)
    port = a.port
    workbench.close()
    on_worker = lambda *args: threading.current_thread().name == "Library sync"
    stale = None
    try:
        busy = _occupy(port)
        # The next reader finds the port busy. Its sync worker is about to bind again.
        binding = hold(connected._Listener, "server_bind", on_worker)
        bound = hold(connected._Listener, "server_activate", on_worker, after=True)
        workbench.boot(backend)
        stale = workbench._reader
        assert binding.reached.wait(5) and stale.status()["warning_code"] == "port_busy"
        closing = _start(workbench.close)
        closing.join(3)  # Longer than close gives the sync worker to finish.
        busy.close()
        binding.release()
        assert bound.reached.wait(5) and not _free(port)
        # The closed reader holds the port for a moment, so close has not returned.
        assert closing.is_alive()
        bound.release()
        assert closing.done() and binding.outcome == ("returned", None)
        assert stale.port is None and _free(port)
        workbench.boot(backend)
        assert workbench._reader is not stale and workbench._reader.port == port
    finally:
        workbench.close()
        if stale:
            stale.close()


def test_closing_is_not_held_up_by_a_sync_in_progress(linked, machines, hold):
    a, b, proxy = linked
    m = machines[0]
    capture(machines[1])
    b.manage("join", {"link": a.manage("invite", {"kind": "computer"})["link"], "confirm": True})
    b.sync()
    a.close()
    auto = Service(m.idx, m.root, m.roots, port=0, send=proxy)
    proxy.hosts[A] = auto
    # Its sync worker holds the reader's lock while it writes a page of changes.
    applying = hold(connected.Catalog, "apply", lambda catalog, *args, **kwargs: catalog.idx is m.idx)
    try:
        auto.boot()
        assert applying.reached.wait(5)
        began = time.monotonic()
        auto.close()
        # The worker gets two seconds to finish. Closing never waits for the lock it holds.
        assert time.monotonic() - began < 4
        assert auto.port is None and auto._worker.is_alive()
    finally:
        applying.release()
        auto._worker.join(5)
        auto.close()
    assert not auto._worker.is_alive() and not applying.timed_out
