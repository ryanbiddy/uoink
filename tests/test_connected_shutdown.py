"""A reader that has closed answers nobody, holds no port and writes nothing,
and no other reader opens on its profile while it still has work running.

The dashboard's workbench owns the reader. It closes it when the helper exits.
A dashboard request that was already on its way can arrive after that.
"""
import json
import logging
import os
import select
import socket
import socketserver
import threading
import time
from types import SimpleNamespace

import pytest

from uoink_core import connected, storage, workbench
from uoink_core.connected import LinkError, Service
from test_connected_library import VIDEO, capture, machines  # noqa: F401
from test_connected_transport import (A, _answer, _beside, _drain, _hold_answer, _phone_key,  # noqa: F401
                                      _raw_request, _was_cut, hold, linked)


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
    monkeypatch.setattr(workbench, "_retiring", None)
    monkeypatch.setattr(workbench, "_pairing_was_missing", False)
    monkeypatch.setattr(workbench, "_SETTLE", 0.2)  # These tests ask while old work is held on purpose.
    monkeypatch.setattr(connected, "PORT", service.port)
    return SimpleNamespace(DATA_ROOT=machine.root, _get_index=lambda: machine.idx,
                           _isolated_binding=lambda: None, log=logging.getLogger("test"))


def _ask(backend, action, **params):
    return workbench.dispatch(backend, {"group": "connected", "action": action, "params": params})


def _restarting(backend, action="status", **params):
    """The dashboard is told to try again, and no reader was opened for it."""
    status, reply = _ask(backend, action, **params)
    return (status, reply.get("code")) == (400, "unavailable") and workbench._reader is None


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
def test_a_closing_reader_ends_its_answer_and_no_other_opens_while_it_is_busy(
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
            searching = _beside(_ask, backend, "search")
            _wait_for(lambda: _lock_is_taken(a))
            closing = _beside(workbench.close)
            # The answer ends as the reader closes. It does not wait for that search.
            assert select.select([client], [], [], 5)[0]
            assert closing.done() and a.port is None and _free(port)
            # The search is still running on the closed reader, so the owner
            # cannot get a second reader yet, to remove the phone or for anything else.
            assert _restarting(backend, "revoke_phone") and _restarting(backend)
            answer.release()
            head, _, body = _drain(client).partition(b"\r\n\r\n")
            assert body == b"" and (stage == "started") == head.startswith(b"HTTP/1.0 200 ")
        assert _was_cut(answer) and searching.done()
        _wait_for(a.idle)
        status, reply = _ask(backend, "revoke_phone")
        assert (status, reply["phone"], reply["port"]) == (200, False, port), reply
        assert workbench._reader is not a
        proxy.hosts[A] = workbench._reader
        assert proxy.request(A, "/api/search", {}, token)[0] == 403
    finally:
        answer.release()
        client.close()
        workbench.close()


@pytest.mark.parametrize("action", ["search", "disable"])
def test_closing_does_not_wait_for_an_owner_request(action, linked, machines, monkeypatch):
    a, _, proxy = linked
    m = machines[0]
    capture(m)
    a.sync()
    backend = _dashboard(a, m, monkeypatch)
    with m.idx._lock:
        asking = _beside(lambda: _ask(backend, action, **({"confirm": True} if action == "disable" else {})))
        _wait_for(lambda: _lock_is_taken(a))
        if action == "disable":
            _wait_for(lambda: a.port is None)
        closing = _beside(workbench.close)
        assert closing.done() and asking.is_alive()
        assert a.port is None and not a.idle() and _restarting(backend)
    assert asking.done()
    _wait_for(a.idle)
    if action == "disable":
        # The closed reader could not clear the library or record that the
        # disconnect finished. The next one says so, and Disconnect finishes it.
        status, reply = _ask(backend, "status")
        try:
            assert (reply["warning_code"], reply["paused"], reply["port"]) == ("disconnect_pending", True, None)
            assert a.catalog.read(VIDEO)["title"] == "On the water"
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
            closing = _beside(workbench.close)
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
        _wait_for(stale.idle)
        workbench.boot(backend)
        assert workbench._reader is not stale and workbench._reader.port == port
        status, reply = _ask(backend, "revoke_phone")
        assert (status, reply["phone"]) == (200, False), reply
        proxy.hosts[A] = workbench._reader
        assert proxy.request(A, "/api/search", {"query": "lighthouse"}, token)[0] == 403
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
    removing = _beside(a.manage, "revoke_phone", {})
    assert writing.reached.wait(5)
    closing = _beside(a.close)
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
    disconnecting = _beside(lambda: old.append(_ask(backend, "disable", confirm=True)))
    assert clearing.reached.wait(5)
    try:
        workbench.close()
        # Nothing else can open this profile while that disconnect is running.
        assert _restarting(backend) and _restarting(backend, "disable", confirm=True)
        clearing.release()
        assert disconnecting.done() and old[0][1]["code"] == "unavailable"
        # It ran on after the reader had closed, and cleared nothing.
        assert isinstance(clearing.outcome, LinkError) and clearing.outcome.code == "unavailable"
        assert not archive.exists() and a.catalog.read(VIDEO)["notes"][0]["text"] == "first owner note"
        _wait_for(a.idle)
        # The owner finishes the disconnect on the next reader and starts over.
        assert _ask(backend, "status")[1]["disconnecting"]
        assert _ask(backend, "disable", confirm=True)[0] == 200
        assert "first owner note" in archive.read_text(encoding="utf-8")
        status, reply = _ask(backend, "enable", confirm=True, address=A)
        assert status == 200 and reply["device"] != a.catalog.device
        workbench._reader.catalog.refresh()
        assert _ask(backend, "edit", item_id=VIDEO, operation="note", value="second owner note")[0] == 200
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
        # Its sync worker is still inside a page of changes.
        assert auto._worker.is_alive() and _restarting(backend, "disable", confirm=True)
        applying.release()
        auto._worker.join(5)
        assert not auto._worker.is_alive()
        # The page was not applied after the reader had closed.
        assert isinstance(applying.outcome, LinkError) and applying.outcome.code == "unavailable"
        assert auto.catalog.search("lighthouse")["total"] == 0
        _wait_for(auto.idle)
        status, reply = _ask(backend, "disable", confirm=True)
        assert status == 200 and not reply["configured"] and not connected.Catalog.leftovers(m.idx)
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
    resuming = _beside(_ask, backend, "resume")
    assert starting.reached.wait(5)
    closing = _beside(workbench.close)
    assert closing.done() and a.port is None and _free(port)
    starting.release()
    assert resuming.done() and starting.outcome == ("returned", None)
    a._worker.join(5)
    assert not a._worker.is_alive() and a.port is None
    _wait_for(a.idle)


def test_the_port_is_free_when_close_returns_during_a_pause(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    backend = _dashboard(a, machines[0], monkeypatch)
    port = a.port
    # Pause is part way through shutting the listener down.
    stopping = hold(a._listener, "shutdown")
    pausing = _beside(_ask, backend, "pause")
    assert stopping.reached.wait(5)
    closing = _beside(workbench.close)
    closing.join(0.3)
    assert closing.is_alive() and not _free(port)
    stopping.release()
    assert closing.done() and _free(port)
    assert pausing.done()
    _wait_for(a.idle)
    status, reply = _ask(backend, "resume")
    try:
        assert (status, reply["enabled"], reply["port"]) == (200, True, port), reply
    finally:
        workbench.close()


def test_the_port_is_free_when_close_returns_just_after_pause_stops_answering(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    backend = _dashboard(a, machines[0], monkeypatch)
    port = a.port
    # Pause has stopped answers and has not reached the listener yet.
    between = hold(a, "_shut", lambda *args: a._stop.is_set())
    pausing = _beside(_ask, backend, "pause")
    assert between.reached.wait(5)
    assert a._stop.is_set() and a.port == port
    closing = _beside(workbench.close)
    # Nobody is shutting the listener down, so close does it and does not wait.
    assert closing.done() and a.port is None and _free(port)
    between.release()
    assert pausing.done() and _free(port)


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
        closing = _beside(workbench.close)
        closing.join(3)  # Longer than close gives the sync worker to finish.
        busy.close()
        binding.release()
        assert bound.reached.wait(5) and not _free(port)
        # The closed reader holds the port for a moment, so close has not returned.
        assert closing.is_alive()
        bound.release()
        assert closing.done() and binding.outcome == ("returned", None)
        assert stale.port is None and _free(port)
        _wait_for(stale.idle)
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
        assert auto.port is None and auto._worker.is_alive() and not auto.idle()
    finally:
        applying.release()
        auto._worker.join(5)
        auto.close()
    assert not auto._worker.is_alive() and auto.idle() and not applying.timed_out


def test_an_answer_another_thread_is_still_cutting_is_ended_by_close(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    m = machines[0]
    capture(m)
    a.sync()
    token, port = _phone_key(a, proxy), a.port
    backend = _dashboard(a, m, monkeypatch)
    # The handler is about to hand the library data to the network.
    body = hold(socketserver._SocketWriter, "write", lambda writer, data: b"lighthouse" in data)
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert body.reached.wait(5)
    # The owner removes the phone. That request is stopped just before it shuts the socket.
    cutting = hold(socket.socket, "shutdown", lambda sock, how: how == socket.SHUT_RDWR)
    removing = _beside(_ask, backend, "revoke_phone")
    assert cutting.reached.wait(5)
    try:
        closing = _beside(workbench.close)
        assert closing.done() and _free(port)
        # The removal and the handler are both still running on the closed reader.
        assert _restarting(backend, "revoke_phone")
        body.release()
        head, _, sent = _drain(client).partition(b"\r\n\r\n")
        assert sent == b"" and isinstance(body.outcome, OSError) and not isinstance(body.outcome, TimeoutError)
        cutting.release()
        assert removing.done()
        _wait_for(a.idle)
        status, reply = _ask(backend, "revoke_phone")
        assert (status, reply["phone"]) == (200, False), reply
        proxy.hosts[A] = workbench._reader
        assert proxy.request(A, "/api/search", {}, token)[0] == 403
    finally:
        body.release()
        cutting.release()
        workbench.close()


def test_a_request_whose_key_was_not_checked_yet_ends_when_the_reader_closes(linked, machines, hold):
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    arriving = hold(a, "receive")
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert arriving.reached.wait(5)
    a.close()
    assert not a.idle()  # Its handler thread is still running.
    arriving.release()
    assert _drain(client) == b""  # Its connection was shut when the reader closed.
    _wait_for(a.idle)
    assert isinstance(arriving.outcome, LinkError) and arriving.outcome.code == "paused"


def test_requests_are_refused_before_the_file_or_status_says_paused(linked, machines, hold):
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    reading = hold(a.catalog, "search")
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert reading.reached.wait(5)
    # Pause is writing the pairing file, slowly.
    writing = hold(connected, "encode", lambda value: "address" in value and value.get("paused"))
    pausing = _beside(a.manage, "pause", {})
    assert writing.reached.wait(5)
    assert not json.loads(a._statefile.read_bytes()).get("paused") and not a.status()["paused"]
    reading.release()
    status, reply = _answer(client)
    assert (status, reply["code"]) == (503, "paused")
    writing.release()
    assert pausing.done() and a.status()["paused"] and json.loads(a._statefile.read_bytes())["paused"]


def test_a_pause_that_cannot_be_saved_leaves_sharing_on(linked, machines, monkeypatch, hold):
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    saved = a._statefile.read_bytes()
    committed = _hold_answer(hold, "committed")
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert committed.reached.wait(5)

    def full_disk(*args, **kwargs):
        raise OSError("The disk is full.")

    with monkeypatch.context() as broken:
        broken.setattr(storage, "atomic_output", full_disk)
        with pytest.raises(OSError):
            a.manage("pause", {})
    # Nothing was written and sharing is still on. The answer that was under
    # way was stopped while the pause was being tried, and stays stopped.
    assert a._statefile.read_bytes() == saved and not a.status()["paused"] and a.port
    committed.release()
    assert _drain(client) == b"" and _was_cut(committed)
    assert proxy.request(A, "/api/search", {"query": "lighthouse"}, token)[1]["total"] == 1


@pytest.mark.parametrize("how", ["boot", "resume", "enable"])
def test_a_reader_that_cannot_start_its_sync_worker_does_not_keep_listening(how, linked, machines, monkeypatch):
    a, _, proxy = linked
    m = machines[0]
    backend = _dashboard(a, m, monkeypatch)
    port = a.port
    if how == "resume":
        assert _ask(backend, "pause")[0] == 200
        a._auto = True
    else:
        if how == "enable":
            assert _ask(backend, "disable", confirm=True)[0] == 200
        workbench.close()
        _wait_for(a.idle)
        if how == "enable":
            workbench.boot(backend)  # As at the helper's next start: a reader with nothing to share yet.
    start = threading.Thread.start

    def no_sync_thread(thread):
        if thread.name == "Library sync":
            raise RuntimeError("can't start new thread")
        return start(thread)

    try:
        with monkeypatch.context() as broken:
            broken.setattr(threading.Thread, "start", no_sync_thread)
            if how == "boot":
                workbench.boot(backend)
                assert workbench._reader is None
            else:
                params = {"address": A, "confirm": True} if how == "enable" else {}
                status, reply = _ask(backend, how, **params)
                assert (status, reply["code"]) == (400, "operation_failed"), reply
                # The reader that tried is still the workbench's, and it is not listening.
                assert workbench._reader.port is None and not workbench._reader.status()["enabled"]
        assert _free(port)
        # The owner tries again and it works.
        status, reply = _ask(backend, "resume" if how != "boot" else "status")
        assert (status, reply["enabled"]) == (200, True) and reply["port"], reply
    finally:
        workbench.close()


# The serving thread is left on a closed socket by the failure this test makes up.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_close_that_fails_part_way_still_frees_the_port(linked, machines, monkeypatch):
    a, _, proxy = linked
    backend = _dashboard(a, machines[0], monkeypatch)
    port = a.port

    def broken():
        raise RuntimeError("The listener could not be stopped.")

    monkeypatch.setattr(a._listener, "shutdown", broken)
    with pytest.raises(RuntimeError):
        workbench.close()
    # The reader is forgotten, its socket is closed, and the owner can go on.
    assert workbench._reader is None and a.port is None and _free(port)
    status, reply = _ask(backend, "status")
    try:
        assert (status, reply["enabled"], reply["port"]) == (200, True, port), reply
    finally:
        workbench.close()
