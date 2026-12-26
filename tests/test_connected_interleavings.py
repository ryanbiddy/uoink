"""Every public operation on the reader, from several threads, in seeded random order.

The reader is the real code: Service, its gate and lease, the handler class,
the accept-to-handler path of the listener, and the workbench. Its edges are
stand-ins: connections are objects that record every write and shutdown with a
step number, the listener takes connections from a list, the catalog records
what would have changed the index, and file writes go through a wrapper. There
is no network and no waiting, so one run takes a few milliseconds.

Each thread stops at every lock it takes and at every effect (a write to a
connection, a pairing file write, an index read or write, a bind, a thread
start). The scheduler lets one thread move at a time and picks which with a
seeded random number generator, so a seed names one order of events. After
every step World.check() holds the run against the two rules, clause by clause:

1. Access. From the moment access is withdrawn, no library data is handed to
   the network for a request accepted before that moment.
   1a. Withdrawn by the owner (a device removed or replaced, a pause, a
       disconnect): no write of library data to a connection after the step
       in which the pairing file shows it.
   1b. Withdrawn by closing: none after the step in which the closing reader
       stopped its requests.
2. One reader at work. Nothing a reader does to its shared things (the pairing
   file, the index, the port, an answer) happens after another reader of the
   same profile has started on them.
   2a. Readers never take turns: once a second reader has read or written
       the pairing file, read or written the index, taken the port or
       written to a connection, the first does none of those again.
   2b. Work that could still do so is counted, and the next reader waits for
       it: at the moment a reader does any of those things, no thread another
       reader started is alive, and no owner call is still inside another
       reader. A thread given up by an interrupted start, which does nothing
       when it runs, is not work. If it did anything, 2a would catch it.

The rules are about work, not thread objects. A thread that has finished its
work and is on its way out is nobody's concern here.

It also checks that nothing gets stuck: every close() returns within a fixed
number of its own steps, no thread waits for ever, no thread of the reader
ends with an error, the dashboard is never given an answer it should not get,
and at the end, whatever was made to fail on the way (a thread that would not
start, a start that was interrupted, a busy port, a full disk, a listener that
would not close), a new reader can open the profile.

What it does not model: a socket that cannot be shut and still takes writes,
an exception raised between two arbitrary lines, two processes.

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
from uoink_core.connected import LinkError, Service

ADDRESS = "https://one.private.ts.net:8443"
PEER = "https://two.private.ts.net:8443"
PORT = 5386
MARK = b"lighthouse"
MAIN = object()  # The test's own thread, which sets a world up before anything runs.
READER_THREADS = ("Private library", "Private reader", "Library sync", "Library DNS")
# Only the main thread is ever interrupted, and it starts these two.
INTERRUPTED_STARTS = ("Private library", "Library sync")
CLOSE_BUDGET = 400  # More of its own steps than any close() can need. See World._closing.
SLOW = 0.02  # How likely a slow thread is to be chosen, next to an ordinary one.
# What the dashboard may be told when a request is refused. Anything else is a fault.
REFUSALS = {"unavailable", "disabled", "already_configured", "disconnect_pending", "stale_copies"}
REFUSALS_WHEN_MADE_TO_FAIL = REFUSALS | {"operation_failed", "pairing_unreadable"}


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class Broken(AssertionError):
    pass


class MadeUp(RuntimeError):
    """Made up by the harness: a thread could not be started."""


class Interrupted(KeyboardInterrupt):
    """Made up by the harness: a thread was started, and its starter was interrupted before it knew."""


class Sched:
    """Lets one controlled thread run at a time and chooses the next by seed."""

    def __init__(self, seed):
        self.rng, self.seed = random.Random(seed), seed
        self.cv = threading.Condition()
        self.tasks, self.every, self.active, self.step, self.trace = [], [], None, 0, []
        self.local = threading.local()

    def me(self):
        return getattr(self.local, "task", None)

    def point(self, label, lock=None, idle=False):
        """Stop here until chosen. `lock` is what this thread needs free to go on.
        `idle` says it is only waiting for something another thread will do."""
        task = self.me()
        if task is None:
            return
        with self.cv:
            task.at, task.needs, task.idle, self.active = label, lock, idle, None
            self.cv.notify_all()
            while self.active is not task:
                self.cv.wait()
            task.needs = None

    def thread(self, run, name):
        task = Task(self, run, name)
        # Whose thread this is: the reader that is starting it, or the reader
        # that the thread making it belongs to.
        task.reader = getattr(self.world, "spawning", None) or getattr(self.me(), "reader", None)
        # Now and then a thread is slow: it moves only when little else can.
        # Everything else then happens around it, which is how work that a
        # closing reader forgot about ends up beside the next reader.
        task.weight = SLOW if self.rng.random() < 0.2 else 1.0
        self.tasks.append(task)
        self.every.append(task)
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
                # A slow thread is held back while others have work to do. When
                # the rest are only waiting, it moves like any other, so a
                # wait for it ends.
                working = any(t.weight == 1.0 and not t.idle for t in ready)
                task = self.rng.choices(ready, [t.weight if working else 1.0 for t in ready])[0]
                self.step += 1
                if self.step > limit:
                    raise Broken("no end after %d steps" % limit)
                self.trace.append("%d %s: %s" % (self.step, task.name, task.at))
                task.moves += 1
                self.active = task
                self.cv.notify_all()


class Task:
    """Stands in for a thread object. Stops before its first line."""

    def __init__(self, sched, run, name):
        self.sched, self.run, self.name = sched, run, name
        self.at, self.needs, self.started, self.done, self.error = "start", None, False, False, None
        self.reader, self.moves, self.weight, self.idle, self.given_up = None, 0, 1.0, False, False

    def start(self):
        world = self.sched.world
        if self.name in READER_THREADS and world.fails("thread " + self.name):
            self.sched.tasks.remove(self)
            raise MadeUp("can't start new thread")
        self.started = True
        with self.sched.cv:
            threading.Thread(target=self._body, name=self.name, daemon=True).start()
        if self.name in INTERRUPTED_STARTS and world.fails("interrupted start of " + self.name):
            if self.sched.rng.random() < 0.5:
                # The new thread may get to run before its starter learns of the interruption.
                self.sched.point("the starter is interrupted")
            # If it has not run a line by now, its starter gives it up, and it
            # will do nothing when it runs. If it has, it is at work and counted.
            self.given_up = not self.moves
            world.counts["interrupted start: the thread %s" % ("was given up" if self.given_up else "ran first")] += 1
            raise Interrupted()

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
            self.sched.point("join " + self.name, idle=True)
            steps += 1


class Lock:
    """A lock whose waiting is visible to the scheduler. An RLock unless `again` is False."""

    def __init__(self, sched, name, again=True):
        self.sched, self.name, self.again, self.owner, self.depth = sched, name, again, None, 0

    def held_by_other(self, task):
        return self.owner is not None and self.owner is not task

    def acquire(self, blocking=True, timeout=-1):
        me = self.sched.me() or MAIN
        if self.held_by_other(me) and not blocking:
            return False
        if self.owner is me and not self.again:
            problem = "one thread took the %s twice, which would wait for ever" % self.name
            self.sched.world.errors.append(("lock", problem))
            raise Broken(problem)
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
            self.sched.point("wait", idle=True)
            steps += 1
        return self.flag


class Threads:
    """The threading module as the reader's module sees it. A thread it starts
    by any route is one the scheduler runs, and is known by who started it."""

    def __init__(self, sched):
        self.sched = sched

    def __getattr__(self, name):
        return getattr(threading, name)

    def Thread(self, target=None, name=None, daemon=None):
        return self.sched.thread(target, name)

    def current_thread(self):
        return self.sched.me() or threading.current_thread()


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
        if port in world.bound or world.fails("bind"):
            raise OSError("The port is busy.")
        world.did(service, "bind")
        world.bound[port] = self
        socketserver.BaseServer.__init__(self, ("127.0.0.1", port), connected._Reader)
        self.service, self.world, self.server_port = service, world, port
        self.slots, self.inbox, self.stop, self.finished = threading.BoundedSemaphore(8), [], False, False
        self.served = False

    def serve_forever(self, poll_interval=0.5):
        self.served = True
        while not self.stop:
            self.world.sched.point("serve", idle=not self.inbox)
            if self.inbox:
                request = self.inbox.pop(0)
                try:
                    self.process_request(request, ("device", 0))
                except MadeUp:
                    self.shutdown_request(request)  # No thread for it. The real server closes it too.
                except Exception as error:
                    # The real server would print this and carry on. Here it fails the run.
                    self.world.errors.append(("serve thread", repr(error)))
                    self.shutdown_request(request)
        self.finished = True

    def shutdown(self):
        self.stop = True
        while not self.finished:
            self.world.sched.point("wait for the serve loop", idle=True)

    def server_close(self):
        if self.world.bound.get(self.server_port) is self:
            del self.world.bound[self.server_port]
        for request in self.inbox:
            request.close()
        if not self.served:
            self.world.counts["a listener was bound too late to be used"] += 1
        # More often for a listener that never served: its starter has nobody else to tell.
        if self.world.fails("listener close", 1 if self.served else 10):
            raise OSError("The listener could not be closed.")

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

    def _reads_index(self):
        self.world.sched.point("index: read")
        self.world.did(self.reader, "index read")

    def search(self, *args, **kwargs):
        self._reads_index()
        return {"items": [{"title": MARK.decode()}], "total": 1, "offset": 0, "has_more": False}

    def read(self, key):
        self._reads_index()
        if key == "missing":
            # Whether an item exists is library data too.
            raise LinkError(MARK.decode() + " is not in this library.", "item_missing")
        return {"title": MARK.decode(), "media": [{"device": "b" * 32, "key": "k"}], "notes": []}

    def media(self, key, name, offset):
        self._reads_index()
        return {"data": MARK.decode(), "size": 1}

    def changes(self, cursor, limit=64):
        self._reads_index()
        return [{"seq": 1, "observed": 0, "item_id": "a", "field": "source", "value": MARK.decode()}] if not cursor else []

    def cursor(self, actor):
        self._reads_index()
        return 0

    def refresh(self, cancel=None):
        self._changes_index("scan")
        return {"indexed": 0, "skipped": []}

    def edit(self, key, operation, value):
        self._changes_index("edit")
        return {"item_id": key, "updated": True}

    def forget(self):
        if self.world.fails("index clear", 5):  # Often enough to be seen: few runs disconnect.
            raise OSError("The index is busy.")
        self._changes_index("forget")
        self.world.leftovers = False

    def resend(self):
        self._changes_index("resend")

    def apply(self, sender, changes, *, restored=False):
        self._changes_index("apply")


class Catalogs:
    """What the reader calls to make its catalog."""

    def __init__(self, world):
        self.world = world

    def __call__(self, idx, root, roots, device):
        return Catalog(self.world, self.world.doing("starting"), device)

    def leftovers(self, idx):
        world = self.world
        world.sched.point("index: read")
        world.did(world.doing("managing"), "index read")
        return world.leftovers

    def clear_leftovers(self, idx, root):
        world = self.world
        world.sched.point("index: clear old copies")
        world.did(world.doing("managing"), "index")
        world.leftovers = False


class Storage:
    """The real storage module, with pairing file writes seen by the scheduler."""

    def __init__(self, world, real):
        self.world, self.real = world, real

    def __getattr__(self, name):
        return getattr(self.real, name)

    def read_checked_bytes(self, root, path, **options):
        world = self.world
        if Path(path).name == "device.json":
            # Opening the pairing file is something a reader does to it, even to read.
            world.sched.point("read the pairing file")
            world.did(world.doing("reading"), "file read")
        return self.real.read_checked_bytes(root, path, **options)

    def atomic_output(self, path, **options):
        world = self.world
        world.sched.point("write the pairing file")
        if world.fails("pairing file write"):
            raise OSError("The disk is full.")
        world.did(world.doing("writer"), "file")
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
        self.file_step, self.fail_rate, self.checked, self.spawning = 0, 0.0, 0, None
        self.local = threading.local()  # Which reader each thread is working for, in its own words.
        self.inside = {}  # thread -> the readers it is inside a call of, and how deep
        self.phones, self.computer = ["P" * 43], "C" * 43
        # Sometimes the other computer has not used its key yet, so its first
        # request makes a handler thread write the pairing file. Sometimes
        # copies from an earlier pairing are still in the index.
        self.pending, self.leftovers = self.sched.rng.random() < 0.3, self.sched.rng.random() < 0.3
        self.longest_close = 0
        statefile = root / "connected" / "device.json"
        statefile.parent.mkdir(parents=True, exist_ok=True)
        self.statefile = statefile
        statefile.write_text(json.dumps({
            "device": "a" * 32, "address": ADDRESS, "phone": _digest(self.phones[0]),
            "peer": dict({"address": PEER, "id": "b" * 32, "send": "S" * 43, "receive": _digest(self.computer)},
                         **({"pending": True} if self.pending else {}))}),
            encoding="utf-8")
        self.shown = self._file()
        self.spellings = self._spellings(root)
        patch = monkeypatch.setattr
        patch(socket, "getaddrinfo", self._lookup)
        patch(connected, "_thread", self.sched.thread)
        patch(connected, "threading", Threads(self.sched))  # Any other thread the reader's module starts.
        patch(connected, "_event", lambda: Event(self.sched))
        patch(connected, "_nap", lambda: self.sched.point("give a closing reader time", idle=True))
        patch(connected, "_clock", lambda: self.sched.step * 0.01)
        # How long a close or a claim waits for old threads. With none at all,
        # only the lease stands between an old reader's leftovers and the next reader.
        patch(connected, "_SETTLE", self.sched.rng.choice([0.0, 0.03, 0.4]))
        patch(connected._Lease, "spawn", self._spawning(connected._Lease.spawn))
        patch(connected, "_Listener", Listener)
        patch(connected, "storage", Storage(self, connected.storage))
        patch(connected, "Catalog", Catalogs(self))
        patch(connected, "_HOLDERS", [])
        patch(Service, "_save", self._watched(Service._save, "writer"))
        patch(Service, "_start", self._watched(Service._start, "starting"))
        patch(Service, "_configuration", self._watched(Service._configuration, "reading"))
        patch(Service, "manage", self._watched(Service.manage, "managing"))
        for name in ("_manage", "_boot", "_sync"):  # Where a calling thread is at work for a reader.
            patch(Service, name, self._inside(getattr(Service, name)))
        patch(Service, "_cut", self._stopping(Service._cut))
        patch(Service, "close", self._closing(Service.close))
        patch(workbench, "_lock", Lock(self.sched, "workbench"))
        patch(workbench, "_reader", None)
        patch(workbench, "_pairing_was_missing", False)
        patch(workbench, "_new_reader", lambda backend: self.reader())
        self.backend = SimpleNamespace(DATA_ROOT=root, log=logging.getLogger("test"))

    def _spawning(self, spawn):
        def spawning(lease, target, *args, name):
            self.spawning = next(reader for reader in self.readers if reader._lease is lease)
            try:
                return spawn(lease, target, *args, name=name)
            finally:
                self.spawning = None
        return spawning

    def _watched(self, method, attribute):
        """Note, for the calling thread only, which reader it is in `method` for."""
        def watched(service, *args):
            before = getattr(self.local, attribute, None)
            setattr(self.local, attribute, service)
            try:
                return method(service, *args)
            finally:
                setattr(self.local, attribute, before)
        return watched

    def _inside(self, method):
        """Count the calling thread as at work for this reader while it is in `method`."""
        def inside(service, *args, **kwargs):
            at_work = self.inside.setdefault(self.sched.me(), collections.Counter())
            at_work[service] += 1
            try:
                return method(service, *args, **kwargs)
            finally:
                at_work[service] -= 1
        return inside

    def doing(self, attribute):
        return getattr(self.local, attribute, None)

    def _stopping(self, cut):
        """The step in which a closing reader stops its requests. It holds the gate."""
        def stopping(service):
            cut(service)
            if service._closed:
                self.closed.setdefault(service, self.sched.step)
        return stopping

    def _closing(self, close):
        """close() has to return, and soon. It may have to wait for the serving
        loop to notice (one step of that thread), for the sync worker (20 of
        its own steps), and for old threads (40 steps by the clock). Counted in
        the closing thread's own steps, so a thread that is seldom chosen is
        not blamed for it. A close that never returned would also run into the
        limit on steps in Sched.go, or be seen there waiting for a lock."""
        def closing(service):
            task = self.sched.me()
            began = task.moves if task else 0
            self.counts["close began"] += 1
            try:
                drained = close(service)
            finally:
                self.counts["close ended"] += 1
                took = (task.moves if task else 0) - began
                self.longest_close = max(self.longest_close, took)
                if took > CLOSE_BUDGET:
                    self.errors.append(("close", "close() took %d of its own steps" % took))
            self.counts["closed clean" if drained else "closed with work still running"] += 1
            return drained
        return closing

    def _file(self):
        try:
            return json.loads(self.statefile.read_bytes())
        except (OSError, ValueError):
            return {}

    def fails(self, what, times=1):
        if self.sched.rng.random() < self.fail_rate * times:
            self.counts["made to fail: " + what.split()[0]] += 1
            return True
        return False

    def reader(self):
        # The same profile, by whichever path this reader was given.
        spelled = self.sched.rng.choice(self.spellings)
        self.counts["readers given another spelling of the folder"] += spelled is not self.root
        service = Service(None, spelled, (), port=PORT, send=self.peer)
        service.world, service.number = self, len(self.readers) + 1
        service._lock, service._gate = Lock(self.sched, "lock"), Lock(self.sched, "gate", again=False)
        self.readers.append(service)
        return service

    def peer(self, address, action, body, token):
        self.sched.point("ask the other computer")
        # As the real transport does before it connects. The lookup runs in a
        # thread of its own, and can outlast the four seconds its caller waits.
        connected._resolve("two.private.ts.net", 8443)
        return {"device": "b" * 32, "changes": [], "data": MARK.decode(), "ok": True}

    def _lookup(self, host, port, *args):
        stalled = self.sched.rng.choice([0, 2, 120])
        self.counts["a name lookup outlasted its caller"] += stalled > 40
        for _ in range(stalled):
            self.sched.point("name lookup", idle=True)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.64.0.2", port))]

    def _spellings(self, root):
        """Other paths to the same folder that the reader can work with."""
        found = [root]
        shouted = root.with_name(root.name.upper())
        link = root.with_name(root.name + "-link")
        try:
            if not link.exists():
                link.symlink_to(root, target_is_directory=True)
        except OSError:
            pass  # Not allowed here.
        for other in (shouted, link):
            try:
                if str(other) != str(root) and other.samefile(root):
                    connected.storage.read_checked_bytes(other, other / "connected" / "device.json", limit=8192)
                    found.append(other)
            except (OSError, ValueError):
                pass
        return found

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
        code = reply.get("code")
        self.counts["%s -> %s" % (action, code or status)] += 1
        allowed = REFUSALS_WHEN_MADE_TO_FAIL if self.fail_rate else REFUSALS
        # An invitation asked for just as sharing pauses is refused like a key that no longer stands.
        if status != 200 and code not in allowed and (action, code) != ("invite", "not_paired"):
            self.errors.append(("dashboard", "%s was answered %s: %s" % (action, code, reply.get("error"))))
        return status, reply

    def close(self):
        try:
            workbench.close()
        except OSError:
            if not self.fail_rate:
                raise
            self.counts["close raised, made to fail"] += 1

    def check(self):
        """The two rules, after every step. The clauses are in the module's first lines."""
        now = self._file()
        if now != self.shown:
            before, self.shown = self.shown, now
            keys = lambda cfg: {cfg.get("phone"), (cfg.get("peer") or {}).get("receive")} - {None}
            if (before.get("peer") or {}).get("pending") and now.get("peer") and not now["peer"].get("pending"):
                self.counts["the other computer's key confirmed"] += 1
            everyone = bool(now.get("paused") and not before.get("paused")) or bool(before and not now)
            self.withdrawn.append((self.file_step, keys(before) - keys(now), everyone))
        for conn in self.conns:
            for step, part in conn.sent:
                if MARK not in part:
                    continue
                closed = self.closed.get(conn.reader)
                if closed is not None and step > closed:  # 1b
                    raise Broken("library data was written at step %d, after its reader closed at step %d"
                                 % (step, closed))
                for when, dead, everyone in self.withdrawn:  # 1a
                    if when < step and (_digest(conn.token) in dead or everyone and conn.arrived <= when):
                        raise Broken("library data was written at step %d, after access was withdrawn at step %d"
                                     % (step, when))
        order = []  # 2a
        for step, reader, kind in self.done:
            if not order or order[-1] is not reader:
                if reader in order:
                    raise Broken("reader %d did something (%s, step %d) after reader %d had started"
                                 % (reader.number, kind, step, order[-1].number))
                order.append(reader)
        if len(self.done) > self.checked:  # 2b
            step, reader, kind = self.done[-1]
            for task in self.sched.tasks:
                if not task.is_alive() or task.given_up:
                    continue
                if task.reader not in (None, reader):
                    raise Broken("reader %d did something (%s, step %d) while a thread of reader %d (%s) was alive"
                                 % (reader.number, kind, step, task.reader.number, task.name))
                for other, depth in self.inside.get(task, {}).items():
                    if depth and other is not reader:
                        raise Broken("reader %d did something (%s, step %d) while %s was still inside reader %d"
                                     % (reader.number, kind, step, task.name, other.number))
            self.checked = len(self.done)


def _operations(world, rng):
    """A handful of things an owner, a phone and the other computer might do at once."""
    def phone():
        conn = world.connect(world.phones[-1])
        return conn

    def computer():
        return world.connect(world.computer, "changes", {"cursor": 0})

    def phone_reads(item="a"):
        return world.connect(world.phones[-1], "read", {"item_id": item})

    def media(token, device):
        return world.connect(token, "media", {"item_id": "a", "key": "k", "device": device})

    def new_phone():
        status, reply = world.ask("invite", kind="phone")
        if status == 200:
            conn = world.connect(reply["link"].split("/#")[1], "claim", {"kind": "phone"})
            for _ in range(200):
                if conn is None or conn.closed:
                    break
                world.sched.point("wait for the new key", idle=True)
            status, body = conn.answer() if conn is not None else (None, b"")
            if status == 200 and body.endswith(b"}"):
                world.phones.append(json.loads(body)["token"])
                world.counts["phone replaced"] += 1

    owner = [(lambda: world.ask("revoke_phone"), 2), (lambda: world.ask("pause"), 2), (lambda: world.ask("resume"), 2),
             (lambda: world.ask("status"), 2), (lambda: world.ask("sync"), 1),
             (lambda: world.ask("disable", confirm=True), 1), (lambda: world.ask("enable", address=ADDRESS, confirm=True), 1),
             (lambda: world.ask("enable", address=ADDRESS, confirm=True, clear=True), 1),
             (lambda: world.ask("edit", item_id="a", operation="note", value="n"), 1)]
    devices = [(phone, 6), (computer, 3), (new_phone, 1), (phone_reads, 2), (lambda: phone_reads("missing"), 1),
               (lambda: media(world.phones[-1], "b" * 32), 1), (lambda: media(world.computer, "a" * 32), 1)]

    def some(menu, low, high):
        return rng.choices([op for op, _ in menu], [weight for _, weight in menu], k=rng.randint(low, high))

    def dashboard():
        """A dashboard open on the page: one request after another, whatever the answers."""
        for action in some(owner, 2, 4):
            action()

    if rng.random() < 0.4:
        # A handover. The reader closes with work under way, and dashboards
        # keep asking, so the next reader is opened while the old one may still
        # have threads, has to wait for them, and is then asked to act by more
        # than one caller.
        world.counts["handover worlds"] += 1
        return some(owner, 1, 3) + some(devices, 1, 3) + [world.close] * rng.randint(1, 2) + [dashboard] * rng.randint(2, 3)
    return some(owner + devices + [(world.close, 2), (dashboard, 1)], 4, 9)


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
            sched.point("wait for the others", idle=True)
        world.fail_rate = 0.0
        world.close()
        for _ in range(4000):
            if all(reader._lease.sealed and reader._lease.drained() or not reader._lease.count
                   for reader in world.readers):
                break
            sched.point("wait for old readers", idle=True)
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
        for task in sched.every:  # The reader's own threads too, not only the operations.
            if task.error is not None and not isinstance(task.error, Interrupted):
                raise Broken("%s raised %r" % (task.name, task.error))
        if world.errors:
            raise Broken("something went wrong on the way: %r" % (world.errors[:3],))
        if world.counts["close began"] != world.counts["close ended"]:
            raise Broken("a close() never returned")
    except Broken as problem:
        raise AssertionError("seed %d: %s\nlast steps:\n%s" % (seed, problem, "\n".join(sched.trace[-60:]))) from None
    finally:
        workbench._reader = None
    for conn in world.conns:
        status, body = conn.answer()
        world.counts["answer: %s" % ("library data" if MARK in body and status == 200 else status)] += 1
        if conn.shut is not None and conn.sent and MARK not in body and status == 200:
            world.counts["answer cut part way"] += 1
    world.counts["longest close"] = world.longest_close
    world.counts["steps"] = sched.step
    return world.counts


@pytest.mark.parametrize("fail_rate", [0.0, 0.03])
def test_seeded_interleavings_keep_both_rules(tmp_path, fail_rate):
    count = int(os.environ.get("UOINK_INTERLEAVINGS", "300"))
    first = int(os.environ.get("UOINK_INTERLEAVING_SEED", "1"))
    seen, longest = collections.Counter(), 0
    for seed in range(first, first + count):
        with pytest.MonkeyPatch.context() as monkeypatch:
            counts = _run(seed, tmp_path, monkeypatch, fail_rate)
        longest = max(longest, counts.pop("longest close"))
        seen.update(counts)
    print("\n%d interleavings from seed %d, failures made up at rate %s" % (count, first, fail_rate))
    print("  every close() returned: %d of %d, the longest in %d of its own steps (limit %d)"
          % (seen["close ended"], seen["close began"], longest, CLOSE_BUDGET))
    for what, times in sorted(seen.items()):
        print("  %-44s %d" % (what, times))
    # The runs have to have reached the cases that matter, or passing means nothing.
    needed = ["answer: library data", "answer: 403", "answer: 404", "answer: 503", "answer cut part way",
              "connection shut by the reader", "closed with work still running", "closed clean",
              "revoke_phone -> unavailable", "the other computer's key confirmed", "close ended",
              "a name lookup outlasted its caller"]
    if fail_rate:
        needed += ["made to fail: " + what for what in ("thread", "interrupted", "bind", "pairing", "listener", "index")]
    for what in needed:
        if count >= 300:
            assert seen[what], "no run reached: " + what
