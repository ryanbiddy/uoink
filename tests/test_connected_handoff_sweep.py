"""Stop one thread at each line of the reader's starting, stopping and answering
code, close the reader beside it, and check what is true when close returns.

This is the test that would show the design wrong. The rule under test:

When close() returns, no further library data is handed to the network, the
port can be bound, and the pairing file does not change again. Until the
stopped thread has finished, the dashboard is told to try again and no other
reader is opened.

close() passes through the gate, the port lock and the pairing file lock, so
it waits for a thread that is stopped while it holds one of them. Those lines
are checked after the thread is let go. At every other line close() must not
wait.
"""
import logging
import socketserver
import sys
import threading
import time
from types import CodeType, SimpleNamespace
from urllib.parse import urlsplit

import pytest

from uoink_core import connected, workbench
from uoink_core.connected import Service
from test_connected_library import capture, machine
from test_connected_shutdown import _ask, _free
from test_connected_transport import A, Proxy, _beside, _drain, _raw_request

OWNER = ("pause", "revoke_phone", "resume")
READER = connected._Reader
SWEPT = {
    "pause": [(Service, name) for name in ("_save", "_grant", "_cut", "_shut", "_halt")],
    "revoke_phone": [(Service, name) for name in ("_save", "_grant", "_cut", "_shut")],
    "resume": [(Service, name) for name in ("_save", "_grant", "_start", "_listen")],
    "search": [(Service, "begin"), (READER, "do_POST"), (Service, "receive"), (Service, "_holder"), (READER, "_reply"),
               (READER, "_send"), (Service, "sending"), (Service, "finished"), (Service, "end")],
}


def _codes(names):
    # Looked up when the test runs, so the sweep follows whatever code is in place.
    functions = [getattr(owner, name) for owner, name in names]
    found = {getattr(function, "__wrapped__", function).__code__ for function in functions}
    grew = True
    while grew:  # The checks and helpers defined inside them.
        inner = {const for code in found for const in code.co_consts if isinstance(const, CodeType)}
        grew = not inner <= found
        found |= inner
    return found


class _Lines:
    """A trace function that records the lines it sees, or stops once at one of them."""

    def __init__(self, codes, stop_at=None):
        self.codes, self.stop_at, self.seen = codes, stop_at, []
        self.hit, self.go = threading.Event(), threading.Event()

    def __call__(self, frame, event, arg):
        return self.line if frame.f_code in self.codes else None

    def line(self, frame, event, arg):
        if event == "line":
            here = (frame.f_code, frame.f_lineno)
            if self.stop_at is None:
                if here not in self.seen:
                    self.seen.append(here)
            elif here == self.stop_at and not self.hit.is_set():
                self.hit.set()
                self.go.wait(60)
        return self.line


class _World:
    """One library sharing with one paired phone, owned by the workbench."""

    def __init__(self, root, paused):
        self.machine = machine(root, "a")
        capture(self.machine)
        self.proxy = Proxy()
        self.reader = Service(self.machine.idx, self.machine.root, self.machine.roots, port=0,
                              send=self.proxy, auto=False)
        self.proxy.hosts = {A: self.reader}
        self.reader.manage("enable", {"address": A, "confirm": True})
        self.reader.sync()
        invite = self.reader.manage("invite", {"kind": "phone"})["link"]
        self.key = self.proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(invite).fragment)[1]["token"]
        self.port = self.reader.port
        if paused:
            self.reader.manage("pause", {})
        self.backend = SimpleNamespace(DATA_ROOT=self.machine.root, _get_index=lambda: self.machine.idx,
                                       _isolated_binding=lambda: None, log=logging.getLogger("test"))
        self.before = (workbench._reader, workbench._retiring, workbench._pairing_was_missing,
                       workbench._SETTLE, connected.PORT)
        workbench._reader, workbench._retiring, workbench._pairing_was_missing = self.reader, None, False
        workbench._SETTLE, connected.PORT = 0.05, self.port

    def end(self):
        try:
            workbench.close()
            self.reader.close()
        finally:
            (workbench._reader, workbench._retiring, workbench._pairing_was_missing,
             workbench._SETTLE, connected.PORT) = self.before
            self.machine.idx.close()


class _Answer:
    """Holds the phone's answer just before any of it is written, when armed."""

    def __init__(self, monkeypatch):
        self.armed, self.reached, self.go = False, threading.Event(), threading.Event()
        finish = connected._Reader.end_headers

        def end_headers(handler):
            if self.armed and b" 200 " in handler._headers_buffer[0]:
                self.armed = False
                self.reached.set()
                self.go.wait(60)
            return finish(handler)

        monkeypatch.setattr(connected._Reader, "end_headers", end_headers)

    def arm(self):
        self.reached, self.go, self.armed = threading.Event(), threading.Event(), True


@pytest.fixture
def library_writes(monkeypatch):
    """When each piece of library data was handed to a socket, successfully."""
    moments, write = [], socketserver._SocketWriter.write

    def recorded(writer, data):
        count = write(writer, data)
        if b"lighthouse" in data:
            moments.append(time.monotonic())
        return count

    monkeypatch.setattr(socketserver._SocketWriter, "write", recorded)
    return moments


def _run(world, action, lines, answer):
    """Start the action with `lines` tracing the thread that does it. Returns the
    thread to wait for, and the phone's connection if there is one."""
    client = None
    if action in OWNER:
        if action != "resume":
            # The phone has an answer under way while the owner acts.
            answer.arm()
            client = _raw_request(world.reader, "search", {"query": "lighthouse"}, world.key)
            assert answer.reached.wait(10)

        def traced():
            sys.settrace(lines)
            try:
                _ask(world.backend, action)
            finally:
                sys.settrace(None)

        return _beside(traced), client
    threading.settrace(lines)  # For the handler thread that takes the phone's request.
    try:
        client = _raw_request(world.reader, "search", {"query": "lighthouse"}, world.key)
        if lines.stop_at is None:
            assert b"lighthouse" in _drain(client)
            return None, None
        lines.hit.wait(10)
    finally:
        threading.settrace(None)
    return None, client


def _lines_of(tmp_path, action, answer):
    world = _World(tmp_path / ("lines-" + action), action == "resume")
    try:
        lines = _Lines(_codes(SWEPT[action]))
        thread, client = _run(world, action, lines, answer)
        answer.go.set()
        if thread:
            assert thread.done(10)
        if client:
            _drain(client)
        assert world.reader.idle(5)
        return lines.seen
    finally:
        world.end()


def _stopped_at(tmp_path, number, action, where, answer, library_writes):
    """Everything that was wrong when the reader closed beside a thread stopped at `where`."""
    world, wrong = _World(tmp_path / ("%s-%d" % (action, number)), action == "resume"), []
    reader, port = world.reader, world.port
    lines = _Lines(_codes(SWEPT[action]), where)
    try:
        thread, client = _run(world, action, lines, answer)
        if not lines.hit.wait(5):
            wrong.append("the line was not reached this time")
            return wrong
        holding = reader._gate.locked() or reader._port_use.locked() or reader._file.locked()
        closing = _beside(workbench.close)
        closing.join(1.0)
        returned = None if closing.is_alive() else time.monotonic()
        if returned and not _free(port):
            wrong.append("the port was still held when close returned")
        if returned and not reader.idle():
            status, reply = _ask(world.backend, "status")
            if (status, reply.get("code")) != (400, "unavailable") or workbench._reader is not None:
                wrong.append("another reader was opened while this one had work running")
        if not returned and not holding:
            wrong.append("close waited for a thread that held none of the locks it passes through")
        saved = reader._statefile.read_bytes() if returned else None
        answer.go.set()
        lines.go.set()
        if not closing.done(15):
            wrong.append("close did not finish: %r" % (closing.error,))
        returned = returned or time.monotonic()
        saved = saved or reader._statefile.read_bytes()
        if thread and not thread.done(15):
            wrong.append("the stopped thread did not finish: %r" % (thread.error,))
        if client:
            _drain(client)
        if not reader.idle(10):
            wrong.append("the closed reader never became idle")
        if any(moment > returned for moment in library_writes):
            wrong.append("library data was handed to the network after close returned")
        if reader._statefile.read_bytes() != saved:
            wrong.append("the pairing file changed after close returned")
        if not _free(port):
            wrong.append("the port was not free at the end")
        status, reply = _ask(world.backend, "status")
        if status != 200:
            wrong.append("the dashboard could not open a reader afterwards: %r" % (reply,))
        return wrong
    finally:
        answer.go.set()
        lines.go.set()
        world.end()


@pytest.mark.parametrize("action", ["pause", "revoke_phone", "resume", "search"])
def test_closing_beside_a_thread_stopped_at_any_line(action, tmp_path, monkeypatch, library_writes):
    answer = _Answer(monkeypatch)
    places = _lines_of(tmp_path, action, answer)
    assert len(places) > 10, "the sweep found too few lines to mean anything"
    failures = []
    for number, where in enumerate(places):
        del library_writes[:]
        for problem in _stopped_at(tmp_path, number, action, where, answer, library_writes):
            failures.append("%s line %d: %s" % (where[0].co_name, where[1], problem))
    assert not failures, "\n".join(failures)
