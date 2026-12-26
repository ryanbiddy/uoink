"""One reader at work for a profile: the lease that counts work, and what a profile is."""
import os
import random
import select
from contextlib import contextmanager
from pathlib import Path
import socket
import socketserver
import subprocess
import sys
import threading
import time

import pytest

from uoink_core import connected
from uoink_core.connected import LinkError, Service, post
from test_connected_library import VIDEO, capture, machines  # noqa: F401
from test_connected_transport import (A, B, _beside, _drain, _phone_key, _raw_request,  # noqa: F401
                                      hold, linked)


def _another(machine, proxy, **options):
    return Service(machine.idx, machine.root, machine.roots, port=0, send=proxy, auto=False, **options)


def _code(call):
    with pytest.raises(LinkError) as caught:
        call()
    return caught.value.code


def test_a_second_reader_on_an_open_profile_only_says_so(machines, linked, monkeypatch):
    a, _, proxy = linked
    token = _phone_key(a, proxy)
    saved = a._statefile.read_bytes()
    opened, read = [], connected.storage.read_checked_bytes

    def recorded(root, path, **options):
        if Path(path) == a._statefile:
            opened.append(threading.current_thread().name)
        return read(root, path, **options)

    monkeypatch.setattr(connected.storage, "read_checked_bytes", recorded)
    again = _another(machines[0], proxy)
    try:
        again.boot()  # Not waited for: the first reader is open, not closing.
        status = again.manage("status", {})
        # It knows nothing of the pairing. The pairing file is the first reader's to open.
        assert status["warning_code"] == "unavailable" and not status["configured"] and not status["phone"]
        assert not again.port and again.catalog is None
        for action, data in (("pause", {}), ("revoke_phone", {}), ("disable", {"confirm": True}), ("sync", {}),
                             ("enable", {"address": A, "confirm": True})):
            assert _code(lambda: again.manage(action, data)) == "unavailable"
        assert _code(again.sync) == "unavailable"
        assert not opened, "a reader without the profile opened the pairing file"
        assert a._statefile.read_bytes() == saved and proxy.request(A, "/api/search", {}, token)[0] == 200
        # The first reader removes the phone and closes. The second reads the file once it has the profile.
        a.manage("revoke_phone", {})
        assert a.close() is True
        status = again.manage("status", {})
        assert status["enabled"] and not status["phone"] and not status["warning_code"] and opened
        proxy.hosts[A] = again
        assert proxy.request(A, "/api/search", {}, token)[0] == 403
    finally:
        again.close()


def test_a_waiting_reader_cannot_get_in_the_way_of_a_save(machines, linked, monkeypatch):
    """On Windows a file that is open for reading cannot be replaced. A waiting
    reader that read the pairing file, and stalled there, made the save of the
    reader that had the profile fail."""
    a, _, proxy = linked
    opening, held, go = connected.storage.open_regular, threading.Event(), threading.Event()

    @contextmanager
    def stalled(root, path, **options):
        with opening(root, path, **options) as stream:
            if Path(path) == a._statefile and threading.current_thread().name == "waiting":
                held.set()
                go.wait(10)
            yield stream

    monkeypatch.setattr(connected.storage, "open_regular", stalled)
    again = _another(machines[0], proxy)
    booting = threading.Thread(target=again.boot, name="waiting", daemon=True)
    try:
        booting.start()
        booting.join(5)
        assert not booting.is_alive() and not held.is_set(), "the waiting reader opened the pairing file"
        a.manage("pause", {})
        assert a.status()["paused"]
    finally:
        go.set()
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


def _pieces_handed(monkeypatch):
    """When each piece of an answer was handed to its socket, and how long it was."""
    write, handed = socketserver._SocketWriter.write, []

    def recorded(writer, data):
        count = write(writer, data)
        handed.append((time.monotonic(), len(data)))
        return count

    monkeypatch.setattr(socketserver._SocketWriter, "write", recorded)
    return handed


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


def test_a_call_that_arrives_while_a_waiting_reader_starts_waits_for_it(machines, linked, hold):
    a, _, proxy = linked
    again = _another(machines[0], proxy)
    try:
        again.boot()
        assert again._passive and a.close() is True
        # The first call has read the pairing file and is starting the reader.
        starting = hold(again, "_start")
        first = _beside(again.manage, "status", {})
        assert starting.reached.wait(5)
        # This action takes no lock of its own before it looks for the port.
        second = _beside(again.manage, "sync", {})
        time.sleep(0.2)
        assert second.is_alive(), "the second call did not wait: %r" % (second.error,)
        starting.release()
        assert first.done(5) and second.done(5), (first.error, second.error)
    finally:
        again.close()


def test_booting_a_reader_twice_changes_nothing(machines, linked):
    a, _, proxy = linked
    before = a.status()
    a.boot()
    assert a.status() == before and a.port == before["port"]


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
        handed = _pieces_handed(monkeypatch)
        client = _raw_request(a, "search", {}, token, receive_buffer=4096)
        # The writer has stopped making progress: the phone is not reading.
        assert _wait_for(lambda: handed and time.monotonic() - handed[-1][0] > 0.3)
        if sum(length for _, length in handed) >= size:
            client.close()
            pytest.skip("This platform took the whole answer without making the writer wait.")
    else:
        client = socket.create_connection(("127.0.0.1", a.port))
        assert _wait_for(lambda: a._accepted)
    began = time.monotonic()
    closing = _beside(a.close)
    assert closing.done(5), "close() did not return"
    assert time.monotonic() - began < 4  # It did not wait for the device. The machine may be slow.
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


@pytest.mark.parametrize("spelling", ["through another folder", "in capitals", "through a link"])
def test_another_spelling_of_the_folder_is_the_same_profile(spelling, machines, linked, tmp_path):
    a, _, proxy = linked
    root = machines[0].root
    if spelling == "through another folder":
        other = root / "output" / ".."
    elif spelling == "in capitals":
        other = root.with_name(root.name.upper())
    else:
        other = tmp_path / "link"
        try:
            other.symlink_to(root, target_is_directory=True)
        except OSError:
            pytest.skip("Links cannot be made here.")
    if str(other) == str(root) or not other.exists() or not other.samefile(root):
        pytest.skip("That is not another spelling of the folder on this system.")
    again = Service(machines[0].idx, other, machines[0].roots, port=0, send=proxy, auto=False)
    try:
        again.boot()
        assert a.port and again._passive and again.port is None
        assert again.manage("status", {})["warning_code"] == "unavailable"
    finally:
        again.close()


def _link(link, folder):
    """Make `link` another way into `folder`. False where that is not allowed."""
    try:
        if os.name == "nt":  # A junction needs no special rights.
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(folder)], capture_output=True)
            return made.returncode == 0
        link.symlink_to(folder, target_is_directory=True)
    except OSError:
        return False
    return True


@pytest.mark.parametrize("trouble", ["the folder is not there yet", "the folders cannot be compared for a moment"])
def test_a_profile_is_the_same_profile_whenever_it_is_asked(trouble, machines, tmp_path, monkeypatch):
    """What a profile is, is asked each time two readers meet and never kept
    from an earlier look. Trouble looking must not make two profiles of one
    folder. Neither case has an index object in common to settle it."""
    m = machines[0]
    root = other = tmp_path / "later"  # Nothing is there when the first reader is built.
    failed = []
    if trouble != "the folder is not there yet":
        # One folder, reached two ways. The second way is made after its
        # reader is built, so the two readers hold different paths.
        root, other = m.root, tmp_path / "another-way-in"
        same = connected.os.path.samefile

        def not_ready(one, two):
            if not failed:
                failed.append((one, two))
                raise PermissionError("The drive is not ready.")
            return same(one, two)

        monkeypatch.setattr(connected.os.path, "samefile", not_ready)
    first = Service(None, root, m.roots, port=0, auto=False)
    again = Service(None, other, m.roots, port=0, auto=False)
    try:
        if other is not root and not _link(other, root):
            pytest.skip("Another way into the folder cannot be made here.")
        root.mkdir(exist_ok=True)
        first.boot()
        assert not first._passive
        again.boot()
        assert again._passive and again.port is None
        if other is not root:
            assert failed and again._lease.path != first._lease.path, "the comparison was never made to fail"
        # Once they can be compared, they are still one profile.
        assert _code(lambda: again.manage("pause", {})) == "unavailable"
    finally:
        again.close()
        first.close()


def test_a_folder_that_is_not_there_is_not_another_that_is(machines, tmp_path):
    a = Service(None, machines[0].root, machines[0].roots, port=0, auto=False)
    b = Service(None, tmp_path / "nowhere", machines[0].roots, port=0, auto=False)
    try:
        a.boot()
        b.boot()
        assert not a._passive and not b._passive
    finally:
        b.close()
        a.close()


def test_a_name_lookup_counts_as_the_reader_until_the_resolver_returns(machines, linked, monkeypatch):
    monkeypatch.setattr(connected, "_SETTLE", 0.2)
    a, _, proxy = linked
    a._send = post  # The real transport, as far as its name lookup.
    answered = threading.Event()

    def stalled(*args):
        answered.wait(30)
        return []

    monkeypatch.setattr(socket, "getaddrinfo", stalled)
    try:
        with pytest.raises(LinkError) as refused:
            a.manage("join", {"confirm": True, "link": B + "/#" + "A" * 43})
        assert refused.value.code == "peer_offline"  # The caller gave up after four seconds.
        lookups = [thread for thread in threading.enumerate() if thread.name == "Library DNS"]
        assert len(lookups) == 1 and lookups[0].is_alive()
        assert a.close() is False  # The lookup is still one of this reader's threads.
        again = _another(machines[0], proxy)
        try:
            again.boot()
            assert again._passive
            answered.set()
            lookups[0].join(5)
            assert a._lease.drained(2) and again.manage("status", {})["enabled"]
        finally:
            again.close()
    finally:
        answered.set()


def test_a_name_lookup_gives_its_place_back_when_its_thread_cannot_start(monkeypatch):
    start = threading.Thread.start

    def no_thread(thread):
        if thread.name == "Library DNS":
            raise RuntimeError("can't start new thread")
        return start(thread)

    with monkeypatch.context() as broken:
        broken.setattr(threading.Thread, "start", no_thread)
        for _ in range(4):  # More times than there are places.
            assert _code(lambda: connected._resolve("two.private.ts.net", 8443)) == "peer_offline"
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, port, *args: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.64.0.2", port))])
    assert connected._resolve("two.private.ts.net", 8443) == "100.64.0.2"


def test_an_answer_leaves_in_pieces_and_stops_between_them(machines, linked, monkeypatch):
    """Even if the socket cannot be shut and still takes writes, at most the
    piece being written when the phone is removed follows."""
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    piece = connected._PIECE
    monkeypatch.setattr(a.catalog, "search", lambda *args, **kwargs: {"items": ["x" * (20 * piece)]})
    monkeypatch.setattr(a, "_shut", lambda connection: None)  # As if every shutdown failed.
    write = socketserver._SocketWriter.write
    written, third, go = [], threading.Event(), threading.Event()

    def held(writer, data):
        if len(data) == piece:
            if len(written) == 2:
                third.set()
                go.wait(20)
            written.append(len(data))
        return write(writer, data)

    monkeypatch.setattr(socketserver._SocketWriter, "write", held)
    client, received = _raw_request(a, "search", {}, token), []
    reading = _beside(lambda: received.append(_drain(client)))
    assert third.wait(5)
    a.manage("revoke_phone", {})
    go.set()
    assert reading.done(10)
    body = received[0].partition(b"\r\n\r\n")[2]
    assert len(written) == 3 and len(body) == 3 * piece


def test_a_phone_that_stops_reading_gets_no_more_once_it_is_removed(machines, linked, monkeypatch):
    """On a real connection. What the system had already taken may still
    arrive. Nothing is handed over after the removal."""
    monkeypatch.setattr(connected._Reader, "timeout", 1.5)
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    piece, size = connected._PIECE, 8 * 1024 * 1024
    monkeypatch.setattr(a.catalog, "search", lambda *args, **kwargs: {"items": ["x" * size]})
    handed = _pieces_handed(monkeypatch)
    client = _raw_request(a, "search", {}, token, receive_buffer=4096)
    # The writer has stopped making progress: the phone is not reading.
    assert _wait_for(lambda: handed and time.monotonic() - handed[-1][0] > 0.3)
    before = sum(length for _, length in handed)
    if before >= size:
        client.close()
        pytest.skip("This platform took the whole answer without making the writer wait.")
    a.manage("revoke_phone", {})
    removed = time.monotonic()
    received = len(_drain(client))
    assert _no_turns(a)
    assert all(moment < removed for moment, _ in handed), "a piece was handed over after the phone was removed"
    assert received <= before + piece < size


def _no_turns(service):
    return _wait_for(lambda: not service._turns)
