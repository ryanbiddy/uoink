"""One reader per profile, counting every thread that works for it."""
import random
import select
import socket
import sys
import threading
import time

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


def _wait_for(condition, seconds=5):
    until = time.monotonic() + seconds
    while not condition() and time.monotonic() < until:
        time.sleep(0.01)
    return condition()


def _write_in_pieces(monkeypatch, size):
    """Send an answer of `size` bytes in small writes through a small buffer, so
    that a phone which is not reading makes the writer wait. Set when it does."""
    sendall, waiting = socket.socket.sendall, threading.Event()

    def in_pieces(sock, data, *args):
        if len(data) < size:
            return sendall(sock, data, *args)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)
        for start in range(0, len(data), 16384):
            if not select.select([], [sock], [], 0)[1]:
                waiting.set()
            sendall(sock, data[start:start + 16384], *args)

    monkeypatch.setattr(socket.socket, "sendall", in_pieces)
    return waiting


def test_two_calls_at_once_on_a_waiting_reader_start_it_once(machines, linked, hold):
    a, _, proxy = linked
    again = _another(machines[0], proxy)
    try:
        again.boot()
        assert again._passive and a.close() is True
        # The first call is starting the reader when the second arrives and also finds it waiting.
        starting = hold(again, "_boot")
        first = _beside(again.manage, "status", {})
        assert starting.reached.wait(5)
        second = _beside(again.manage, "revoke_phone", {})
        assert _wait_for(lambda: again._lease.count == 2)
        time.sleep(0.1)
        starting.release()
        assert first.done(5) and second.done(5), (first.error, second.error)
        assert again.status()["enabled"] and not again.status()["phone"]
    finally:
        again.close()


def test_booting_a_closed_reader_changes_nothing(machines, linked):
    a, _, proxy = linked
    assert a.close() is True
    before = a.status()
    a.boot()
    assert a.status() == before and not a._passive


def _next_reader_opens(machine, proxy):
    again = _another(machine, proxy)
    try:
        again.boot()
        return not again._passive and again.manage("status", {})["warning_code"] != "unavailable"
    finally:
        again.close()


@pytest.mark.parametrize("failure", ["port busy", "no serve thread", "no sync thread", "pairing file write",
                                     "start interrupted"])
def test_a_reader_that_fails_to_start_leaves_the_profile_usable(failure, machines, linked, monkeypatch):
    a, _, proxy = linked
    a.manage("pause", {})
    a._auto = True
    start, bind, output = threading.Thread.start, connected._Listener.__init__, connected.storage.atomic_output

    def no_thread(thread):
        if thread.name == {"no serve thread": "Private library", "no sync thread": "Library sync"}[failure]:
            raise RuntimeError("can't start new thread")
        return start(thread)

    def busy(listener, service, port):
        raise OSError("The port is busy.")

    def full(path, **options):
        raise OSError("The disk is full.")

    def interrupt(frame, event, arg):
        # The thread exists. Its starter is interrupted before start() returns to it.
        if frame.f_code is threading.Thread.start.__code__ and event == "return":
            raise KeyboardInterrupt
        return interrupt

    with monkeypatch.context() as broken:
        if failure == "port busy":
            broken.setattr(connected._Listener, "__init__", busy)
            assert a.manage("resume", {})["warning_code"] == "port_busy"
        elif failure == "no serve thread":
            broken.setattr(threading.Thread, "start", no_thread)
            assert a.manage("resume", {})["warning_code"] == "start_failed"
        elif failure == "no sync thread":
            broken.setattr(threading.Thread, "start", no_thread)
            with pytest.raises(RuntimeError):
                a.manage("resume", {})
        elif failure == "pairing file write":
            broken.setattr(connected.storage, "atomic_output", full)
            with pytest.raises(OSError):
                a.manage("resume", {})
        else:
            sys.settrace(interrupt)
            try:
                with pytest.raises(KeyboardInterrupt):
                    a.manage("resume", {})
            finally:
                sys.settrace(None)
    assert not a.status()["enabled"]
    # Every thread it did start has finished, and is counted out exactly once.
    assert a._lease.drained(0) is False and a.close() is True and a._lease.count == 0
    assert _next_reader_opens(machines[0], proxy)


def test_a_listener_that_cannot_be_closed_does_not_strand_its_thread(machines, linked, hold, monkeypatch):
    monkeypatch.setattr(connected, "_SETTLE", 0.3)
    a, _, proxy = linked
    a.manage("pause", {})
    close, failed = connected._Listener.server_close, []

    def close_then_fail(listener):
        close(listener)
        if not failed:
            failed.append(listener)
            raise OSError("The listener could not be closed.")

    # The serve thread exists and is waiting to be told whether to serve.
    spawned = hold(connected._Lease, "spawn", lambda lease, target, *args, name: name == "Private library", after=True)
    resuming = _beside(a.manage, "resume", {})
    assert spawned.reached.wait(5)
    monkeypatch.setattr(connected._Listener, "server_close", close_then_fail)
    assert a.close() is False  # The resume and its serve thread are still running.
    spawned.release()
    assert resuming.done(5) and failed
    assert a._lease.drained(3) and _next_reader_opens(machines[0], proxy)




@pytest.mark.parametrize("device", ["stops reading", "sends nothing"])
def test_a_device_that_stalls_cannot_hold_a_closed_reader_past_its_timeout(device, machines, linked, monkeypatch):
    """A device cannot make close() wait, and cannot keep a closed reader's
    thread past the handler's socket timeout. Where a shutdown wakes a thread
    that is waiting on the network (Linux, macOS) it ends at once. Windows does
    not wake it, so it ends when the timeout does."""
    timeout = 1.5
    monkeypatch.setattr(connected._Reader, "timeout", timeout)
    monkeypatch.setattr(connected, "_SETTLE", 0.2)
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    size = 8 * 1024 * 1024
    if device == "stops reading":
        # An answer far larger than the socket buffers, to a phone that never reads it.
        monkeypatch.setattr(a.catalog, "search", lambda *args, **kwargs: {"items": ["x" * size]})
        waiting = _write_in_pieces(monkeypatch, size)
        client = _raw_request(a, "search", {}, token, receive_buffer=4096)
        if not waiting.wait(5):
            client.close()
            pytest.skip("This platform took the whole answer without making the writer wait.")
        time.sleep(0.2)
    else:
        client = socket.create_connection(("127.0.0.1", a.port))
        assert _wait_for(lambda: a._accepted)
    began = time.monotonic()
    closing = _beside(a.close)
    assert closing.done(5), "close() did not return"
    assert time.monotonic() - began < 2
    assert a._lease.drained(timeout + 2), "a thread of the closed reader outlived its socket timeout"
    assert len(_drain(client)) < size and _next_reader_opens(machines[0], proxy)


def test_close_always_returns_whatever_else_is_happening(machines, linked, monkeypatch):
    """Real threads and sockets, with a limit on how long each close() may take.
    Devices read their answers, hang up, or stop reading. The owner pauses,
    resumes, removes the phone and asks for status. After every close the old
    reader's threads finish and the next reader opens."""
    timeout = 0.75
    monkeypatch.setattr(connected._Reader, "timeout", timeout)
    monkeypatch.setattr(connected, "_SETTLE", 0.2)
    reader, _, proxy = linked
    capture(machines[0])
    reader.sync()
    token = _phone_key(reader, proxy)
    choose = random.Random(20261225)
    for turn in range(8):
        stop, stalled = threading.Event(), []

        def device(kind, reader=reader, stop=stop, stalled=stalled):
            while not stop.is_set():
                try:
                    client = _raw_request(reader, "search", {"query": "lighthouse"}, token)
                except (OSError, TypeError):  # Nobody is listening just now.
                    time.sleep(0.005)
                    continue
                if kind == "reads":
                    _drain(client)
                elif kind == "hangs up":
                    client.close()
                else:
                    stalled.append(client)
                    time.sleep(0.02)

        def owner(reader=reader, stop=stop, order=random.Random(turn)):
            while not stop.is_set():
                try:
                    reader.manage(order.choice(["pause", "resume", "resume", "status", "revoke_phone", "sync"]), {})
                except (LinkError, OSError):
                    pass  # Refused once the reader has closed.

        beside = [_beside(device, kind) for kind in ("reads", "reads", "hangs up", "stops reading")]
        beside += [_beside(owner), _beside(owner)]
        time.sleep(choose.uniform(0.02, 0.2))
        closing = _beside(reader.close)
        closing.join(8)
        try:
            assert not closing.is_alive() and closing.error is None, "close() did not return in turn %d" % turn
        finally:
            stop.set()
        for thread in beside:
            assert thread.done(10), "turn %d: %r" % (turn, thread.error)
        for client in stalled:
            client.close()
        assert reader._lease.drained(timeout + 3), "turn %d: the closed reader still has %d threads" % (
            turn, reader._lease.count)
        reader = _another(machines[0], proxy)
        proxy.hosts[A] = reader
        reader.boot()
        assert not reader._passive, "turn %d: the next reader could not open the profile" % turn
        if reader.status()["paused"]:
            reader.manage("resume", {})
    reader.close()
