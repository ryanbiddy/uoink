"""A reader that has closed answers nobody, holds no port and writes nothing.

The dashboard's workbench closes one reader and can open another on the same
profile and port while requests on the first are still running.
"""
import logging
import select
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from uoink_core import connected, workbench
from uoink_core.connected import LinkError, Service
from test_connected_library import capture, machines  # noqa: F401
from test_connected_transport import (A, _drain, _hold_answer, _phone_key, _raw_request,  # noqa: F401
                                      hold, linked)


def _start(call, *args):
    thread = threading.Thread(target=call, args=args, daemon=True)
    thread.start()
    return thread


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
            assert not closing.is_alive()
            # A new reader has the port. The owner removed the phone there.
            assert (status, reply["phone"], reply["port"]) == (200, False, port), reply
            assert workbench._reader is not a
            proxy.hosts[A] = workbench._reader
            assert proxy.request(A, "/api/search", {}, token)[0] == 403
            answer.release()
            head, _, body = _drain(client).partition(b"\r\n\r\n")
            assert body == b"" and (stage == "started") == head.startswith(b"HTTP/1.0 200 ")
        assert not answer.timed_out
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
        closing.join(3)
        assert not closing.is_alive() and asking.is_alive()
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
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", port))
            busy.listen()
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
        closing.join(5)
        stale._worker.join(5)
        assert not closing.is_alive() and not stale._worker.is_alive()
        assert stale.port is None and not stale.status()["enabled"]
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


def test_the_next_reader_waits_for_a_pairing_file_write_already_under_way(linked, machines, hold):
    a, _, proxy = linked
    token = _phone_key(a, proxy)
    # The owner removes the phone, and the file write is slow.
    writing = hold(connected, "encode", lambda value: "address" in value and not value.get("phone"))
    removing = _start(a.manage, "revoke_phone", {})
    assert writing.reached.wait(5)
    closing = _start(a.close)
    closing.join(3)
    assert not closing.is_alive(), "closing waited for the file"
    m = machines[0]
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        opening = _start(again.boot)
        opening.join(0.3)
        assert opening.is_alive() and not again.status()["configured"]
        writing.release()
        opening.join(5)
        removing.join(5)
        assert not opening.is_alive() and not removing.is_alive() and not writing.timed_out
        # It read the file after that write, so it never knew the phone.
        assert again.port and not again.status()["phone"]
        proxy.hosts[A] = again
        assert proxy.request(A, "/api/search", {}, token)[0] == 403
    finally:
        writing.release()
        again.close()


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
