"""Stop one thread at each line of the reader's starting, stopping, answering and
accepting code, close the reader beside it, and check what is true afterwards.

This is the test that would show the design wrong. At every line:

- close() returns. It may wait only for a thread that is stopped while it holds
  the gate or the profile table's lock, or for the serving thread to hand over
  the connection it has just accepted.
- After close() returned, no library data is handed to the network.
- While the stopped thread still counts as working for the closed reader, the
  dashboard gets a reader that only says so: its status says "unavailable", an
  action is refused, it has no port, and it does not open the pairing file.
- Nothing the closed reader does to the pairing file or the port comes after
  the first thing another reader does to them.
- When the stopped thread goes on, it finishes, the closed reader's count
  reaches zero, the owner's call is told nothing it should not be, and the
  dashboard can open a reader.

The threads swept: an owner pausing, removing the phone, resuming and
disconnecting, an update, the first call to a reader that was waiting for the
profile, the handler thread of a phone's request, and the serving thread.
Only lines that a normal run reaches are swept, not the lines that run after
something fails.

What is not promised, and not checked: that the port is free or the pairing
file final at the moment close() returns. The next reader waits for the count
instead.
"""
import functools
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
from test_connected_transport import A, Proxy, _beside, _drain, _raw_request

OWNER = ("pause", "revoke_phone", "resume", "disable", "sync", "promotion")
WITH_AN_ANSWER_UNDER_WAY = ("pause", "revoke_phone", "disable")
STARTS_PAUSED = ("resume", "accept")
# What an owner's call may be told when the reader closes beside it.
REFUSALS = ("unavailable", "disabled", "disconnect_pending")
READER, LISTENER, LEASE = connected._Reader, connected._Listener, connected._Lease
SWEPT = {
    "pause": [(Service, name) for name in ("manage", "_manage", "_save", "_grant", "_cut", "_shut", "_halt")]
             + [(LEASE, "enter"), (LEASE, "leave")],
    "revoke_phone": [(Service, name) for name in ("manage", "_manage", "_save", "_grant", "_cut", "_shut")]
                    + [(LEASE, "enter"), (LEASE, "leave")],
    "resume": [(Service, name) for name in ("manage", "_manage", "_save", "_grant", "_start", "_listen")]
              + [(LEASE, "enter"), (LEASE, "leave"), (LEASE, "spawn")],
    "disable": [(Service, name) for name in ("manage", "_manage", "_save", "_grant", "_cut", "_shut", "_halt")]
               + [(LEASE, "enter"), (LEASE, "leave")],
    # An update, called the way the sync worker calls it.
    "sync": [(Service, "sync"), (Service, "_sync"), (LEASE, "enter"), (LEASE, "leave")],
    # A reader that was waiting for the profile is started by the first call after it is free.
    "promotion": [(Service, name) for name in ("manage", "_boot", "_start", "_listen", "_grant", "_cut")]
                 + [(LEASE, name) for name in ("enter", "leave", "spawn", "_holds", "_holder", "_same")],
    # The handler thread that takes the phone's request.
    "search": [(LISTENER, "process_request_thread"), (READER, "do_POST"), (Service, "receive"), (Service, "_holder"),
               (READER, "_reply"), (READER, "_send"), (Service, "sending"), (Service, "finished"), (Service, "_gone")],
    # The serving thread, from the connection it accepted to the handler thread it starts.
    "accept": [(LISTENER, "process_request"), (Service, "_accept"), (LEASE, "spawn"), (Service, "_gone")],
}
ONLY = {"accept": "Private library"}  # Of the threads started while tracing, the one that is swept.


def _ask(backend, action, **params):
    return workbench.dispatch(backend, {"group": "connected", "action": action, "params": params})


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

    def __init__(self, codes, stop_at=None, only=None):
        self.codes, self.stop_at, self.only, self.seen = codes, stop_at, only, []
        self.hit, self.go = threading.Event(), threading.Event()

    def __call__(self, frame, event, arg):
        if self.only and threading.current_thread().name != self.only:
            return None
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

    def __init__(self, root, paused, waiting=False):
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
        self.first = self.reader
        if waiting:
            # A second reader finds the profile taken and waits. The first then
            # closes, so the next call to the second one has to start it.
            self.reader = Service(self.machine.idx, self.machine.root, self.machine.roots, port=0,
                                  send=self.proxy, auto=False)
            self.reader.boot()
            assert self.reader._passive and self.first.close() is True
            self.proxy.hosts = {A: self.reader}
        self.backend = SimpleNamespace(DATA_ROOT=self.machine.root, _get_index=lambda: self.machine.idx,
                                       _isolated_binding=lambda: None, log=logging.getLogger("test"))
        self.before = (workbench._reader, workbench._pairing_was_missing, connected.PORT, connected._SETTLE)
        workbench._reader, workbench._pairing_was_missing = self.reader, False
        # Readers the dashboard opens use the same port. Nobody waits long for old threads.
        connected.PORT, connected._SETTLE = self.port, 0.05

    def end(self):
        try:
            workbench.close()
            self.reader.close()
            self.first.close()
        finally:
            workbench._reader, workbench._pairing_was_missing, connected.PORT, connected._SETTLE = self.before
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


@pytest.fixture
def effects(monkeypatch):
    """Each pairing file write and each port taken, with the reader that did it, when it was done."""
    done = []
    for name in ("_save", "_listen"):
        real = getattr(Service, name)

        def recorded(service, *args, _real=real, _name=name):
            result = _real(service, *args)
            if _name == "_save" or result:
                done.append((time.monotonic(), service))
            return result

        monkeypatch.setattr(Service, name, functools.wraps(real)(recorded))
    return done


@pytest.fixture
def opened(monkeypatch):
    """Each time the pairing file is opened to read, and by which reader's thread."""
    times, read = [], connected.storage.read_checked_bytes

    def recorded(root, path, **options):
        if getattr(path, "name", "") == "device.json":
            times.append(time.monotonic())
        return read(root, path, **options)

    monkeypatch.setattr(connected.storage, "read_checked_bytes", recorded)
    return times


def _out_of_turn(effects):
    """A reader did something after another reader had started doing things."""
    order = []
    for _, reader in sorted(effects, key=lambda effect: effect[0]):
        if not order or order[-1] is not reader:
            if reader in order:
                return True
            order.append(reader)
    return False


def _call(world, action):
    """Make the owner's call and return what it was told, as the dashboard would see it."""
    if action == "sync":
        try:
            world.reader.sync()
        except connected.LinkError as error:
            return 400, {"code": error.code, "error": str(error)}
        return 200, {}
    name, params = {"promotion": ("status", {}), "disable": ("disable", {"confirm": True})}.get(action, (action, {}))
    return _ask(world.backend, name, **params)


def _run(world, action, lines, answer):
    """Start the action with `lines` tracing the thread that does it. Returns the
    thread to wait for, and the phone's connection if there is one."""
    client = None
    if action in OWNER:
        if action in WITH_AN_ANSWER_UNDER_WAY:
            # The phone has an answer under way while the owner acts.
            answer.arm()
            client = _raw_request(world.reader, "search", {"query": "lighthouse"}, world.key)
            assert answer.reached.wait(10)
        told = []

        def traced():
            sys.settrace(lines)
            try:
                told.append(_call(world, action))
            finally:
                sys.settrace(None)

        thread = _beside(traced)
        thread.told = told
        return thread, client
    if action == "accept":
        # Only the serving thread is traced. Resuming creates it. It may stop
        # at one of its first lines, with the resume that started it still running.
        threading.settrace(lines)
        try:
            resuming = _beside(world.reader.manage, "resume", {})
            until = time.monotonic() + 10
            while resuming.is_alive() and not lines.hit.is_set() and time.monotonic() < until:
                time.sleep(0.01)
        finally:
            threading.settrace(None)
        if resuming.is_alive() or not world.reader.port:
            return resuming, None
        world.port = connected.PORT = world.reader.port
        client = _raw_request(world.reader, "search", {"query": "lighthouse"}, world.key)
        if lines.stop_at is None:
            assert b"lighthouse" in _drain(client)
            return None, None
        lines.hit.wait(10)
        return resuming, client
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
    world = _World(tmp_path / ("lines-" + action), action in STARTS_PAUSED, action == "promotion")
    try:
        lines = _Lines(_codes(SWEPT[action]), only=ONLY.get(action))
        thread, client = _run(world, action, lines, answer)
        answer.go.set()
        if thread:
            assert thread.done(10)
        if client:
            _drain(client)
        return list(lines.seen)  # Not the lines that only run when the reader closes.
    finally:
        world.end()


def _stopped_at(tmp_path, number, action, where, answer, library_writes, effects, opened):
    """Everything that was wrong when the reader closed beside a thread stopped at `where`."""
    world, wrong = _World(tmp_path / ("%s-%d" % (action, number)), action in STARTS_PAUSED, action == "promotion"), []
    reader = world.reader
    lines = _Lines(_codes(SWEPT[action]), where, ONLY.get(action))
    try:
        thread, client = _run(world, action, lines, answer)
        if not lines.hit.wait(5):
            wrong.append("the line was not reached this time")
            return wrong
        may_wait = action == "accept" or reader._gate.locked() or connected._PROFILES_LOCK.locked()
        closing = _beside(workbench.close)
        closing.join(1.0)
        returned = None if closing.is_alive() else time.monotonic()
        if not returned and not may_wait:
            wrong.append("close waited for a thread that held nothing it needs")
        if returned:
            # The dashboard asks again at once, whatever the closed reader's
            # count says. If the count is wrong and a reader opens here, what
            # the stopped thread does next shows up below as out of turn.
            counted = not reader._lease.drained()
            del opened[:]
            status, reply = _ask(world.backend, "status")
            waiting = workbench._reader
            if counted and opened:
                wrong.append("a reader that was only waiting for the profile opened the pairing file")
            if counted:
                # The stopped thread still counts as working for the closed reader.
                if (status, reply.get("warning_code"), reply.get("enabled")) != (200, "unavailable", False) \
                        or waiting is None or waiting.port or waiting.catalog is not None:
                    wrong.append("another reader was opened while this one had a thread running: %r" % (reply,))
                if _ask(world.backend, "pause")[1].get("code") != "unavailable":
                    wrong.append("a reader that was only waiting for the profile acted on it")
            elif status != 200:
                wrong.append("the profile was free and the dashboard could not open a reader: %r" % (reply,))
        answer.go.set()
        lines.go.set()
        if not closing.done(15):
            wrong.append("close did not finish: %r" % (closing.error,))
        returned = returned or time.monotonic()
        if thread and not thread.done(15):
            wrong.append("the stopped thread did not finish: %r" % (thread.error,))
        for status, reply in getattr(thread, "told", ()):
            if status != 200 and reply.get("code") not in REFUSALS:
                wrong.append("the owner's call was told something it should not be: %r" % (reply,))
        if client:
            _drain(client)
        if not reader._lease.drained(10):
            wrong.append("the closed reader's threads never finished (count %d)" % reader._lease.count)
        if any(moment > returned for moment in library_writes):
            wrong.append("library data was handed to the network after close returned")
        status, reply = _ask(world.backend, "status")
        if status != 200 or reply.get("warning_code") == "unavailable":
            wrong.append("the dashboard could not open a reader afterwards: %r" % (reply,))
        if _out_of_turn(effects):
            wrong.append("the closed reader wrote the pairing file or took the port after another reader had")
        return wrong
    finally:
        answer.go.set()
        lines.go.set()
        world.end()


@pytest.mark.parametrize("action", ["pause", "revoke_phone", "resume", "disable", "sync", "promotion", "search", "accept"])
def test_closing_beside_a_thread_stopped_at_any_line(action, tmp_path, monkeypatch, library_writes, effects, opened):
    answer = _Answer(monkeypatch)
    places = _lines_of(tmp_path, action, answer)
    assert len(places) > 10, "the sweep found too few lines to mean anything"
    failures = []
    for number, where in enumerate(places):
        del library_writes[:], effects[:]
        for problem in _stopped_at(tmp_path, number, action, where, answer, library_writes, effects, opened):
            failures.append("%s line %d: %s" % (where[0].co_name, where[1], problem))
    print("\n%s: closed beside a thread stopped at each of %d lines" % (action, len(places)))
    assert not failures, "\n".join(failures)
