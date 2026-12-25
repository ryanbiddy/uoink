"""Every public operation on the reader, from several threads, in seeded random order.

The reader is the real code: Service, its gate and lease, the handler class,
the accept-to-handler path of the listener, and the workbench. Its edges are
stand-ins: connections are objects that record every write and shutdown with a
step number, the listener takes connections from a list, the catalog records
what would have changed the index, and file writes go through a wrapper. There
is no network and no waiting, so one run takes a few milliseconds.

Each thread stops at every lock it takes and at every effect (a write to a
connection, a pairing file write, an index write, a bind, a thread start). The
scheduler lets one thread move at a time and picks which with a seeded random
number generator, so a seed names one order of events. After every step it
checks the two rules:

1. Access. No library data is written to a connection after the pairing file
   shows that its key was withdrawn or sharing paused, or after its reader's
   close() returned.
2. One reader. Readers of one profile never take turns: once a second reader
   has done anything, the first does nothing more.

Run more with UOINK_INTERLEAVINGS=<count> and start elsewhere with
UOINK_INTERLEAVING_SEED=<number>. A failure prints the seed and its steps.
"""
import collections
import hashlib
import io
import json
import logging
import os
import random
import socket
import socketserver
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from uoink_core import connected, workbench
from uoink_core.connected import Service

ADDRESS = "https://one.private.ts.net:8443"
PEER = "https://two.private.ts.net:8443"
PORT = 5386
MARK = b"lighthouse"
MAIN = object()  # The test's own thread, which sets a world up before anything runs.
READER_THREADS = ("Private library", "Private reader", "Library sync")


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class Broken(AssertionError):
    pass


class Sched:
    """Lets one controlled thread run at a time and chooses the next by seed."""

    def __init__(self, seed):
        self.rng, self.seed = random.Random(seed), seed
        self.cv = threading.Condition()
        self.tasks, self.active, self.step, self.trace = [], None, 0, []
        self.local = threading.local()

    def me(self):
        return getattr(self.local, "task", None)

    def point(self, label, lock=None):
        """Stop here until chosen. `lock` is what this thread needs free to go on."""
        task = self.me()
        if task is None:
            return
        with self.cv:
            task.at, task.needs, self.active = label, lock, None
            self.cv.notify_all()
            while self.active is not task:
                self.cv.wait()
            task.needs = None

    def thread(self, run, name):
        task = Task(self, run, name)
        task.reader = getattr(self.world, "spawning", None)  # Whose thread this is, if a reader is starting it.
        self.tasks.append(task)
        return task

    def go(self, check, limit=40000):
        while True:
            with self.cv:
                if not self.cv.wait_for(lambda: self.active is None, 20):
                    raise Broken("a thread ran on without reaching a stopping point: %s at %s"
                                 % (self.active.name, self.active.at))
                check()
                waiting = [t for t in self.tasks if t.started and not t.done]
                ready = [t for t in waiting if not (t.needs and t.needs.held_by_other(t))]
                if not waiting:
                    return
                if not ready:
                    raise Broken("every thread is waiting for a lock: " + ", ".join(
                        "%s needs %s" % (t.name, t.needs.name) for t in waiting))
                task = self.rng.choice(ready)
                self.step += 1
                if self.step > limit:
                    raise Broken("no end after %d steps" % limit)
                self.trace.append("%d %s: %s" % (self.step, task.name, task.at))
                self.active = task
                self.cv.notify_all()


class Task:
    """Stands in for a thread object. Stops before its first line."""

    def __init__(self, sched, run, name):
        self.sched, self.run, self.name = sched, run, name
        self.at, self.needs, self.started, self.done, self.error = "start", None, False, False, None

    def start(self):
        if self.name in READER_THREADS and self.sched.world.fails("thread " + self.name):
            self.sched.tasks.remove(self)
            raise RuntimeError("can't start new thread")
        self.started = True
        with self.sched.cv:
            threading.Thread(target=self._body, name=self.name, daemon=True).start()

    def _body(self):
        self.sched.local.task = self
        with self.sched.cv:
            while self.sched.active is not self:
                self.sched.cv.wait()
        try:
            self.run()
        except BaseException as error:  # Kept for the test to look at.
            self.error = error
        finally:
            with self.sched.cv:
                self.done, self.sched.active = True, None
                self.sched.cv.notify_all()

    def is_alive(self):
        return self.started and not self.done

    def join(self, timeout=None):
        steps = 0
        while not self.done and (timeout is None or steps < timeout * 10):
            self.sched.point("join " + self.name)
            steps += 1


class Lock:
    """A lock whose waiting is visible to the scheduler. Works as Lock and RLock."""

    def __init__(self, sched, name):
        self.sched, self.name, self.owner, self.depth = sched, name, None, 0

    def held_by_other(self, task):
        return self.owner is not None and self.owner is not task

    def acquire(self, blocking=True, timeout=-1):
        me = self.sched.me() or MAIN
        if self.held_by_other(me) and not blocking:
            return False
        if self.owner is not me:
            self.sched.point("take " + self.name, self)
        self.owner, self.depth = me, self.depth + 1
        return True

    def release(self):
        self.depth -= 1
        if not self.depth:
            self.owner = None
            self.sched.point("left " + self.name)

    def locked(self):
        return self.owner is not None

    __enter__ = acquire

    def __exit__(self, *exc):
        self.release()


class Event:
    def __init__(self, sched):
        self.sched, self.flag = sched, False

    def set(self):
        self.flag = True

    def clear(self):
        self.flag = False

    def is_set(self):
        return self.flag

    def wait(self, timeout=None):
        steps = 0
        while not self.flag and (timeout is None or steps < min(timeout, 3) * 10):
            self.sched.point("wait")
            steps += 1
        return self.flag


class Conn:
    """One connection from a paired device. Records what is written to it and when."""

    def __init__(self, world, reader, token, raw):
        self.world, self.reader, self.token = world, reader, token
        self.arrived, self.raw, self.sent, self.shut, self.closed = world.sched.step, raw, [], None, False

    def makefile(self, mode, buffering=None):
        return io.BytesIO(self.raw)

    def settimeout(self, seconds):
        pass

    def setsockopt(self, *args):
        pass

    def sendall(self, data):
        self.world.sched.point("write to connection")
        if self.shut is not None or self.closed:
            raise BrokenPipeError("The connection was shut.")
        self.world.did(self.reader, "write")
        self.sent.append((self.world.sched.step, bytes(data)))

    def shutdown(self, how):
        if self.closed:
            raise OSError("The connection is closed.")
        if how == socket.SHUT_RDWR and self.shut is None:
            self.shut = self.world.sched.step
            self.world.counts["connection shut by the reader"] += 1

    def close(self):
        self.closed = True

    def answer(self):
        data = b"".join(part for _, part in self.sent)
        head, _, body = data.partition(b"\r\n\r\n")
        return (int(head.split()[1]) if head else None), body


class Listener(connected._Listener):
    """The real accept-to-handler code over a list of connections."""

    def __init__(self, service, port):
        world = service.world
        world.sched.point("bind")
        if port in world.bound:
            raise OSError("The port is busy.")
        world.did(service, "bind")
        world.bound[port] = self
        socketserver.BaseServer.__init__(self, ("127.0.0.1", port), connected._Reader)
        self.service, self.world, self.server_port = service, world, port
        self.slots, self.inbox, self.stop, self.finished = threading.BoundedSemaphore(8), [], False, False

    def serve_forever(self, poll_interval=0.5):
        while not self.stop:
            self.world.sched.point("serve")
            if self.inbox:
                request = self.inbox.pop(0)
                try:
                    self.process_request(request, ("device", 0))
                except Exception:
                    self.shutdown_request(request)
        self.finished = True

    def shutdown(self):
        self.stop = True
        while not self.finished:
            self.world.sched.point("wait for the serve loop")

    def server_close(self):
        if self.world.bound.get(self.server_port) is self:
            del self.world.bound[self.server_port]
        for request in self.inbox:
            request.close()

    def fileno(self):
        return 3

    def shutdown_request(self, request):
        request.close()

    def handle_error(self, request, client_address):
        self.world.errors.append(("handler", repr(sys.exc_info()[1])))


class Catalog:
    """Stands in for the index. Every change to it is recorded against its reader."""

    def __init__(self, world, reader, device):
        self.world, self.reader, self.device = world, reader, device

    def _changes_index(self, label):
        self.world.sched.point("index: " + label)
        self.world.did(self.reader, "index")

    def search(self, *args, **kwargs):
        self.world.sched.point("index: read")
        return {"items": [{"title": MARK.decode()}], "total": 1, "offset": 0, "has_more": False}

    def read(self, key):
        self.world.sched.point("index: read")
        return {"title": MARK.decode(), "media": [], "notes": []}

    def changes(self, cursor, limit=64):
        self.world.sched.point("index: read")
        return [{"seq": 1, "observed": 0, "item_id": "a", "field": "source", "value": MARK.decode()}] if not cursor else []

    def cursor(self, actor):
        return 0

    def refresh(self, cancel=None):
        self._changes_index("scan")
        return {"indexed": 0, "skipped": []}

    def edit(self, key, operation, value):
        self._changes_index("edit")
        return {"item_id": key, "updated": True}

    def forget(self):
        self._changes_index("forget")

    def resend(self):
        self._changes_index("resend")

    def apply(self, sender, changes, *, restored=False):
        self._changes_index("apply")


class Catalogs:
    """What the reader calls to make its catalog."""

    def __init__(self, world):
        self.world = world

    def __call__(self, idx, root, roots, device):
        return Catalog(self.world, self.world.starting, device)

    @staticmethod
    def leftovers(idx):
        return False


class Storage:
    """The real storage module, with pairing file writes seen by the scheduler."""

    def __init__(self, world, real):
        self.world, self.real = world, real

    def __getattr__(self, name):
        return getattr(self.real, name)

    def atomic_output(self, path, **options):
        world = self.world
        world.sched.point("write the pairing file")
        if world.fails("pairing file write"):
            raise OSError("The disk is full.")
        world.did(world.writer, "file")
        world.file_step = world.sched.step
        return self.real.atomic_output(path, **options)


class World:
    """One profile with a paired phone and a paired computer, and the checks."""

    def __init__(self, seed, root, monkeypatch):
        self.sched = Sched(seed)
        self.sched.world = self
        self.root, self.monkeypatch = root, monkeypatch
        self.bound, self.conns, self.done, self.errors, self.readers = {}, [], [], [], []
        self.withdrawn, self.closed, self.counts = [], {}, collections.Counter()
        self.writer, self.file_step, self.fail_rate, self.checked, self.spawning = None, 0, 0.0, 0, None
        self.phones, self.computer = ["P" * 43], "C" * 43
        statefile = root / "connected" / "device.json"
        statefile.parent.mkdir(parents=True, exist_ok=True)
        self.statefile = statefile
        statefile.write_text(json.dumps({
            "device": "a" * 32, "address": ADDRESS, "phone": _digest(self.phones[0]),
            "peer": {"address": PEER, "id": "b" * 32, "send": "S" * 43, "receive": _digest(self.computer)}}),
            encoding="utf-8")
        self.shown = self._file()
        patch = monkeypatch.setattr
        patch(connected, "_thread", self.sched.thread)
        patch(connected, "_event", lambda: Event(self.sched))
        patch(connected, "_nap", lambda: self.sched.point("give a closing reader time"))
        patch(connected, "_clock", lambda: self.sched.step * 0.01)
        # How long a close or a claim waits for old threads. With none at all,
        # only the lease stands between an old reader's leftovers and the next reader.
        patch(connected, "_SETTLE", self.sched.rng.choice([0.0, 0.03, 0.4]))
        patch(connected._Lease, "spawn", self._spawning(connected._Lease.spawn))
        patch(connected, "_Listener", Listener)
        patch(connected, "storage", Storage(self, connected.storage))
        patch(connected, "Catalog", Catalogs(self))
        patch(connected, "_PROFILES", {})
        patch(Service, "_save", self._watched(Service._save, "writer"))
        patch(Service, "_start", self._watched(Service._start, "starting"))
        patch(workbench, "_lock", Lock(self.sched, "workbench"))
        patch(workbench, "_reader", None)
        patch(workbench, "_pairing_was_missing", False)
        patch(workbench, "_new_reader", lambda backend: self.reader())
        self.backend = SimpleNamespace(DATA_ROOT=root, log=logging.getLogger("test"))
        self.starting = None

    def _spawning(self, spawn):
        def spawning(lease, target, *args, name):
            self.spawning = next(reader for reader in self.readers if reader._lease is lease)
            try:
                return spawn(lease, target, *args, name=name)
            finally:
                self.spawning = None
        return spawning

    def _watched(self, method, attribute):
        def watched(service, *args):
            setattr(self, attribute, service)
            return method(service, *args)
        return watched

    def _file(self):
        try:
            return json.loads(self.statefile.read_bytes())
        except (OSError, ValueError):
            return {}

    def fails(self, what):
        if self.sched.rng.random() < self.fail_rate:
            self.counts["made to fail: " + what.split()[0]] += 1
            return True
        return False

    def reader(self):
        service = Service(None, self.root, (), port=PORT, send=self.peer)
        service.world, service.number = self, len(self.readers) + 1
        service._lock, service._gate = Lock(self.sched, "lock"), Lock(self.sched, "gate")
        self.readers.append(service)
        return service

    def peer(self, address, action, body, token):
        self.sched.point("ask the other computer")
        return {"device": "b" * 32, "changes": [], "ok": True}

    def did(self, reader, kind):
        self.done.append((self.sched.step, reader, kind))

    def connect(self, token, action="search", body=None):
        """A paired device sends one request to whoever is listening."""
        self.sched.point("device connects")
        listener = self.bound.get(PORT)
        if listener is None:
            self.counts["nobody listening"] += 1
            return None
        payload = json.dumps(body or {"query": "x"}).encode()
        raw = ("POST /api/%s HTTP/1.0\r\nHost: one.private.ts.net:8443\r\nTailscale-User-Login: me\r\n"
               "Content-Type: application/json\r\nAuthorization: Bearer %s\r\nContent-Length: %d\r\n\r\n"
               % (action, token, len(payload))).encode() + payload
        conn = Conn(self, listener.service, token, raw)
        self.conns.append(conn)
        listener.inbox.append(conn)
        return conn

    def ask(self, action, **params):
        status, reply = workbench.dispatch(self.backend, {"group": "connected", "action": action, "params": params})
        self.counts["%s -> %s" % (action, reply.get("code") or status)] += 1
        return status, reply

    def close(self):
        reader = workbench._reader
        workbench.close()
        if reader is not None:
            self.closed[reader] = self.sched.step
            self.counts["closed with work still running" if not reader._lease.drained() else "closed clean"] += 1

    def check(self):
        """The two rules, after every step."""
        now = self._file()
        if now != self.shown:
            before, self.shown = self.shown, now
            keys = lambda cfg: {cfg.get("phone"), (cfg.get("peer") or {}).get("receive")} - {None}
            everyone = bool(now.get("paused") and not before.get("paused")) or bool(before and not now)
            self.withdrawn.append((self.file_step, keys(before) - keys(now), everyone))
        for conn in self.conns:
            for step, part in conn.sent:
                if MARK not in part:
                    continue
                closed = self.closed.get(conn.reader)
                if closed is not None and step > closed:
                    raise Broken("library data was written at step %d, after its reader closed at step %d"
                                 % (step, closed))
                for when, dead, everyone in self.withdrawn:
                    if when < step and (_digest(conn.token) in dead or everyone and conn.arrived <= when):
                        raise Broken("library data was written at step %d, after access was withdrawn at step %d"
                                     % (step, when))
        order = []
        for step, reader, kind in self.done:
            if not order or order[-1] is not reader:
                if reader in order:
                    raise Broken("reader %d did something (%s, step %d) after reader %d had started"
                                 % (reader.number, kind, step, order[-1].number))
                order.append(reader)
        if len(self.done) > self.checked:
            step, reader, kind = self.done[-1]
            for task in self.sched.tasks:
                if task.is_alive() and task.reader not in (None, reader):
                    raise Broken("reader %d did something (%s, step %d) while a thread of reader %d (%s) was alive"
                                 % (reader.number, kind, step, task.reader.number, task.name))
            self.checked = len(self.done)


def _operations(world, rng):
    """A handful of things an owner, a phone and the other computer might do at once."""
    def phone():
        conn = world.connect(world.phones[-1])
        return conn

    def computer():
        return world.connect(world.computer, "changes", {"cursor": 0})

    def new_phone():
        status, reply = world.ask("invite", kind="phone")
        if status == 200:
            conn = world.connect(reply["link"].split("/#")[1], "claim", {"kind": "phone"})
            for _ in range(200):
                if conn is None or conn.closed:
                    break
                world.sched.point("wait for the new key")
            status, body = conn.answer() if conn is not None else (None, b"")
            if status == 200 and body.endswith(b"}"):
                world.phones.append(json.loads(body)["token"])
                world.counts["phone replaced"] += 1

    menu = [(phone, 8), (computer, 3), (new_phone, 1),
            (lambda: world.ask("revoke_phone"), 2), (lambda: world.ask("pause"), 2), (lambda: world.ask("resume"), 2),
            (lambda: world.ask("status"), 2), (lambda: world.ask("sync"), 1),
            (lambda: world.ask("disable", confirm=True), 1), (lambda: world.ask("enable", address=ADDRESS, confirm=True), 1),
            (lambda: world.ask("edit", item_id="a", operation="note", value="n"), 1), (world.close, 2)]
    chosen = rng.choices([op for op, _ in menu], [weight for _, weight in menu], k=rng.randint(4, 9))
    return chosen


CURRENT = [None]  # The world of the run in progress, for anything that needs to find it.


def _run(seed, root, monkeypatch, fail_rate=0.0):
    world = CURRENT[0] = World(seed, root, monkeypatch)
    sched = world.sched
    workbench.boot(world.backend)  # Before anything is scheduled: the helper starts with the pairing on file.
    world.fail_rate = fail_rate
    ops = [sched.thread(op, "op %d" % number) for number, op in enumerate(_operations(world, sched.rng), 1)]

    def finish():
        # After everything else: the helper exits. Then the profile has to be free again.
        while any(not task.done for task in ops):
            sched.point("wait for the others")
        world.fail_rate = 0.0
        world.close()
        for _ in range(4000):
            if all(reader._lease.sealed and reader._lease.drained() or not reader._lease.count
                   for reader in world.readers):
                break
            sched.point("wait for old readers")
        last = world.reader()
        last.boot()
        if last._passive:
            raise Broken("after everything had finished, a new reader still could not open the profile")
        last.close()

    tasks = ops + [sched.thread(finish, "the end")]
    for task in tasks:
        task.start()
    try:
        sched.go(world.check)
        world.check()
        for task in tasks:
            if task.error is not None:
                raise Broken("%s raised %r" % (task.name, task.error))
        if world.errors:
            raise Broken("a thread of the reader raised: %r" % (world.errors[:3],))
    except Broken as problem:
        raise AssertionError("seed %d: %s\nlast steps:\n%s" % (seed, problem, "\n".join(sched.trace[-60:]))) from None
    finally:
        workbench._reader = None
    for conn in world.conns:
        status, body = conn.answer()
        world.counts["answer: %s" % ("library data" if MARK in body else status)] += 1
        if conn.shut is not None and conn.sent and MARK not in body and status == 200:
            world.counts["answer cut part way"] += 1
    return world.counts


@pytest.mark.parametrize("fail_rate", [0.0, 0.03])
def test_seeded_interleavings_keep_both_rules(tmp_path, fail_rate):
    count = int(os.environ.get("UOINK_INTERLEAVINGS", "300"))
    first = int(os.environ.get("UOINK_INTERLEAVING_SEED", "1"))
    seen = collections.Counter()
    for seed in range(first, first + count):
        with pytest.MonkeyPatch.context() as monkeypatch:
            seen.update(_run(seed, tmp_path, monkeypatch, fail_rate))
    print("\n%d interleavings from seed %d, failures made up at rate %s" % (count, first, fail_rate))
    for what, times in sorted(seen.items()):
        print("  %-44s %d" % (what, times))
    # The runs have to have reached the cases that matter, or passing means nothing.
    for needed in ("answer: library data", "answer: 403", "answer: 503", "answer cut part way",
                   "connection shut by the reader", "closed with work still running", "revoke_phone -> unavailable"):
        if count >= 300:
            assert seen[needed], "no run reached: " + needed
