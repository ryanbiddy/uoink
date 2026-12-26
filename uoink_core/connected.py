"""Opt-in reader transport, separate from the privileged desktop helper.

One computer and one read-only phone can pair with each host. HTTPS is
terminated by private Tailscale Serve. No application token is shared.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from uoink_core import storage
from uoink_core.connected_store import Catalog
from uoink_core.connected_text import LinkError, device_id, encode, require

PORT = 5386
_MAX_RESPONSE = 10 * 1024 * 1024
_MAX_REQUEST = 16384
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ROOT = re.compile(rf"https://({_LABEL})\.({_LABEL})\.ts\.net(?::8443)?")
_PRIVATE = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
_FILES = {"/": ("phone.html", "text/html; charset=utf-8"),
          "/phone.js": ("phone.js", "text/javascript; charset=utf-8"),
          "/phone.css": ("phone.css", "text/css; charset=utf-8"),
          "/offline.js": ("offline.js", "text/javascript; charset=utf-8")}
_STATIC = Path(__file__).resolve().parents[1] / "assets" / "dashboard"
_DENIED = ("This connection needs a valid invitation or device key.", "not_paired")
_PRIVATE_ONLY = ("Check the private Tailscale Serve connection.", "private_only")
# Transient. Readers keep their device key and retry later.
_PAUSED = ("This library is paused. Try again soon.", "paused")
_CLOSED = ("The connected library is restarting. Try again.", "unavailable")
_PIECE = 64 * 1024  # An answer leaves in pieces of this size, with a check before each.
_POLL = 0.1  # How often the listener looks up from waiting for a connection.
_SETTLE = 2.0  # How long to wait for a closing reader's threads before giving up for now.


def endpoint(address):
    require(isinstance(address, str) and len(address) < 180 and _ROOT.fullmatch(address),
            "Use your private https://computer.network.ts.net:8443 address.", "invalid_address")
    return urlsplit(address)


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _resolve(host, port):
    # Limit the caller's wait even if the OS resolver is stalled.
    require(_DNS.acquire(blocking=False), "Name lookup is busy. Try again.", "peer_offline")
    addresses, slot = [], ["taken"]

    def free():
        # Once, whether the lookup ran or its thread never started.
        with _PROFILES_LOCK:
            taken, slot[0] = slot[0] == "taken", "free"
        if taken:
            _DNS.release()

    def lookup():
        try:
            for answer in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
                ip = ipaddress.ip_address(answer[4][0])
                if any(ip in network for network in _PRIVATE):
                    addresses.append(str(ip))
        except (OSError, ValueError):
            pass
        finally:
            free()

    # A lookup can outlast its caller's four seconds. When a reader asked for
    # it, it is one of that reader's threads: counted until the resolver
    # returns, so no other reader has the profile while it is alive.
    lease = getattr(_ASKING, "lease", None)
    try:
        if lease is None:
            worker = _thread(lookup, "Library DNS")
            worker.start()
        else:
            worker = lease.spawn(lookup, name="Library DNS")
    except RuntimeError:
        free()  # No thread for it. The caller is told like any other lookup that could not be made.
        raise LinkError("Name lookup is busy. Try again.", "peer_offline") from None
    except BaseException:
        free()
        raise
    if worker is None:
        free()
        raise LinkError(*_CLOSED)  # The reader closed before the lookup could start.
    worker.join(4)
    require(not worker.is_alive() and addresses, "The computer has no private address.", "peer_offline")
    return addresses[0]


_DNS = threading.BoundedSemaphore(3)
_ASKING = threading.local()  # The lease of the reader that the calling thread is asking another computer for.

# One reader at work for a profile. Nothing a reader does to its shared things
# (the pairing file, the index, the port, an answer) happens after another
# reader of the same profile has started on them. Each Service has a lease
# that counts the threads which can still do such work. _HOLDERS lists the
# leases that have a profile now, oldest first, at most one for each profile.
_HOLDERS = []
_PROFILES_LOCK = threading.Lock()
_event, _clock, _nap = threading.Event, time.monotonic, lambda: time.sleep(0.01)


def _thread(run, name):
    return threading.Thread(target=run, name=name, daemon=True)


class _Lease:
    """Counts the threads at work for one reader.

    A thread enters before it does anything for the reader and leaves when it
    is done. A thread the reader starts is counted by the thread that starts
    it, before it exists (spawn). close() seals the lease: after that nobody
    enters, so the count only falls. The profile belongs to a lease until it
    is sealed and its count is zero, and no other reader's thread can enter
    before then. So nothing a reader does can land beside another reader.

    The count is of work, not of thread objects. A thread that has left is on
    its way out and does nothing more. A thread whose start was interrupted
    is given up by its starter and does nothing if it runs.

    Limits. This is one process: two Uoink processes on one folder are not
    kept apart. An exception raised between two arbitrary lines here (only an
    interrupt of the main thread can do that) can leave a place or a listener
    behind until Uoink restarts. Two readers built by hand under different
    spellings of a folder that does not exist yet, with different indexes,
    are not seen as one profile.

    A reader that does not have the profile does nothing to the shared
    things. It does not open the pairing file, even to read it.
    """

    def __init__(self, root, index=None):
        self.root, self.index, self.count, self.sealed = root, index, 0, False
        self.path = os.path.normcase(os.path.realpath(root))

    def _same(self, other):
        """Both are for one profile: the same index, or the same folder.

        Asked each time and never kept. A folder that could not be looked at
        a moment ago may be there now, and a path can be spelled many ways.
        If the folders cannot be told apart just now, they count as the same,
        so the newcomer waits. A folder that does not exist is not another
        one that does."""
        if self.index is not None and self.index is other.index or self.path == other.path:
            return True
        try:
            return os.path.samefile(self.root, other.root)
        except FileNotFoundError:
            return False
        except OSError:
            return True

    def _holder(self):
        """The lease that has this profile now, if any. Call with _PROFILES_LOCK held."""
        for lease in _HOLDERS:
            if lease is self or self._same(lease):
                return lease
        return None

    def _taking(self):
        """Take the profile if it is free, and say who has it now. Call with _PROFILES_LOCK held."""
        holder = self._holder()
        if holder is not self and (holder is None or holder.sealed and not holder.count):
            for gone in (holder, self):
                if gone in _HOLDERS:
                    _HOLDERS.remove(gone)
            _HOLDERS.append(self)
            holder = self
        return holder

    def _holds(self):
        return self._taking() is self

    def enter(self, wait=None):
        """Count the calling thread in. False if this reader has closed, or if
        another reader has the profile. One that is closing gets `wait`
        seconds for its threads to finish. One that is open is not waited for."""
        until = None
        while True:
            with _PROFILES_LOCK:
                if self.sealed:
                    return False
                holder = self._taking()  # Asked once, so one answer decides both lines below.
                if holder is self:
                    self.count += 1
                    return True
                if not holder.sealed:
                    return False
            until = _clock() + (_SETTLE if wait is None else wait) if until is None else until
            if _clock() >= until:
                return False
            _nap()

    def leave(self):
        with _PROFILES_LOCK:
            self.count -= 1
            if self.sealed and not self.count and self in _HOLDERS:
                _HOLDERS.remove(self)

    def spawn(self, target, *args, name):
        """Start a thread that is already counted. Call from a thread that has
        entered. Returns the thread, or None once the reader has closed."""
        with _PROFILES_LOCK:
            if self.sealed:
                return None
            self.count += 1
        # The new thread's place in the count is given back once: by the thread
        # when it ends, or here if it never runs. A start can fail before the
        # thread exists, or be interrupted after it does, so each side asks
        # who has the place before it acts.
        place = ["starter"]

        def run():
            with _PROFILES_LOCK:
                mine = place[0] == "starter"
                if mine:
                    place[0] = "thread"
            if not mine:
                return  # Its start failed as far as the caller knows. It does nothing.
            try:
                target(*args)
            finally:
                self.leave()

        try:
            thread = _thread(run, name)
            thread.start()
        except BaseException:
            with _PROFILES_LOCK:
                unused = place[0] == "starter"
                if unused:
                    place[0] = "nobody"
            if unused:
                self.leave()  # It never ran, and now it never will.
            raise
        return thread

    def close(self):
        """Seal, and count the closing thread in until it calls leave()."""
        with _PROFILES_LOCK:
            self.sealed = True
            self.count += 1

    def drained(self, wait=0):
        """Every thread of this closed reader has finished."""
        until = _clock() + wait
        while True:
            with _PROFILES_LOCK:
                if self.sealed and not self.count:
                    return True
            if _clock() >= until:
                return False
            _nap()


class _PrivateTLS(http.client.HTTPSConnection):
    """Use the numeric address we checked but verify TLS for the Serve name."""
    def connect(self):
        addr = _resolve(self.host, self.port)
        raw = socket.create_connection((addr, self.port), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def post(address, action, body, token):
    parsed = endpoint(address)
    require(action in ("claim", "changes", "media", "search", "read") and _TOKEN.fullmatch(token))
    conn = _PrivateTLS(parsed.hostname, parsed.port or 443, timeout=12, context=ssl.create_default_context())
    try:
        conn.request("POST", "/api/" + action, encode(body).encode(),
                     {"Content-Type": "application/json", "Authorization": "Bearer " + token})
        reply = conn.getresponse()
        is_json = reply.getheader("Content-Type", "").partition(";")[0].strip().lower() == "application/json"
        if reply.status in (403, 503) and is_json:
            # A proxy can send its own 403. Only an explicit key refusal from
            # the reader means that this computer needs a new invitation.
            body = reply.read(8193)
            failure = json.loads(body) if len(body) <= 8192 else None
            if isinstance(failure, dict) and failure.get("ok") is False:
                if reply.status == 403:
                    require(failure.get("code") != "private_only", *_PRIVATE_ONLY)
                    require(failure.get("code") != "not_paired", *_DENIED)
                elif failure.get("code") == "paused":
                    raise LinkError(*_PAUSED)
        require(reply.status == 200 and is_json,
                "The other computer did not return a library response.", "peer_offline")
        raw = reply.read(_MAX_RESPONSE + 1)
        require(len(raw) <= _MAX_RESPONSE)
        data = json.loads(raw)
        require(isinstance(data, dict) and data.get("ok") is True)
        return data
    except (http.client.HTTPException, OSError, json.JSONDecodeError, UnicodeError, RecursionError):
        raise LinkError("Cannot reach the other computer.", "peer_offline") from None
    finally:
        conn.close()


class _Listener(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, service, port):
        self.service = service
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(("127.0.0.1", port), _Reader)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        service, started = self.service, None
        try:
            # On record and counted here, in the thread that accepted it,
            # before its handler thread exists. close() cannot miss it.
            started = service._accept(request) and service._lease.spawn(
                self.process_request_thread, request, client_address, name="Private reader")
        finally:
            if not started:
                service._gone(request)  # Off the record before the socket is closed.
                self.shutdown_request(request)
                self.slots.release()

    def process_request_thread(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.service._gone(request)  # Off the record before the socket is closed.
            self.shutdown_request(request)
            self.slots.release()


class _Cut(Exception):
    """The request stopped standing while its answer was being written."""


class _Turn:
    """One request whose key was accepted, until its handler is done with it."""
    __slots__ = ("digest", "writing", "cut")

    def __init__(self, digest):
        self.digest, self.writing, self.cut = digest, False, False


def _refusal(error):
    status = {"not_paired": 403, "private_only": 403, "unknown_route": 404, "item_missing": 404,
              "paused": 503}.get(error.code, 400)
    return status, {"ok": False, "error": str(error), "code": error.code}


class _Reader(BaseHTTPRequestHandler):
    timeout = 12

    def log_message(self, *args):
        pass  # No URLs, identities, pairing data or library queries in logs.

    def _body(self, length):
        self._body_taken = True
        return self.rfile.read(length)

    def finish(self):
        # A request can be refused before its body is read, and the body can
        # still be on its way. If it arrives after this socket has closed, the
        # connection is reset and the reader loses the answer it was just sent.
        # Take the body in first, for two seconds in all, however slowly it
        # comes. Nothing here needs a key, so a slow sender must not be able
        # to hold one of the listener's places for longer than that.
        try:
            lengths = self.headers.get_all("Content-Length", []) if self.command == "POST" else []
            if not getattr(self, "_body_taken", False) and len(lengths) == 1 and lengths[0].isdecimal():
                left, until = min(int(lengths[0]), _MAX_REQUEST), time.monotonic() + 2
                while left > 0 and (wait := until - time.monotonic()) > 0:
                    self.connection.settimeout(wait)
                    piece = self.rfile.read1(left)
                    if not piece:
                        break
                    left -= len(piece)
        except (AttributeError, OSError, ValueError):
            pass
        super().finish()

    def _authorized_transport(self):
        address = self.server.service.address
        if not address or not self.headers.get("Tailscale-User-Login"):
            return False
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        return (len(hosts) == 1 and hosts[0].lower() in
                (endpoint(address).netloc, "127.0.0.1:" + str(self.server.server_port))
                and (self.command == "GET" or
                     ((not origins or origins == [address]) and
                      self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))))

    def _send(self, code, response, mime="application/json; charset=utf-8", *, reader=None):
        data = response if isinstance(response, bytes) else encode(response).encode()
        # Nothing is written before this point. An answer for a reader starts
        # only while its key still stands, and is cut if the key is withdrawn.
        with self.server.service.sending(reader, self.connection) as standing:
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; base-uri 'none'; "
                             "object-src 'none'; form-action 'none'; frame-ancestors 'none'; "
                             "img-src 'self' blob:; media-src blob:")
            standing()
            self.end_headers()
            # In pieces, so that an answer which is stopped part way has at
            # most a piece or two waiting in the system's buffers, not all of it.
            for start in range(0, len(data), _PIECE):
                standing()
                self.wfile.write(data[start:start + _PIECE])

    def _reply(self, code, response, reader):
        """Answer a reader, or say why its key no longer gets an answer."""
        try:
            return self._send(code, response, reader=reader)
        except LinkError as error:
            return self._send(*_refusal(error))

    def do_GET(self):
        if not self._authorized_transport():
            return self._send(403, {"ok": False, "code": "private_only", "error": "Use private Serve."})
        if self.path not in _FILES:
            return self._send(404, {"ok": False})
        name, mime = _FILES[self.path]
        try:
            content = storage.read_checked_bytes(_STATIC, _STATIC / name, limit=1024 * 1024)
        except OSError:
            return self._send(404, {"ok": False})
        return self._send(200, content, mime)

    def do_POST(self):
        service, reader = self.server.service, None
        try:
            require(self._authorized_transport(), *_PRIVATE_ONLY)
            require(self.path in ("/api/claim", "/api/search", "/api/read", "/api/media", "/api/changes"),
                    "Unknown library request.", "unknown_route")
            auth = self.headers.get_all("Authorization", [])
            require(len(auth) == 1 and auth[0].startswith("Bearer ") and _TOKEN.fullmatch(auth[0][7:]), *_PRIVATE_ONLY)
            require(not self.headers.get("Transfer-Encoding") and
                    len(self.headers.get_all("Content-Length", [])) == 1 and
                    self.headers.get_content_type() == "application/json")
            length = int(self.headers["Content-Length"])
            require(0 < length <= _MAX_REQUEST)
            body = json.loads(self._body(length))
            require(isinstance(body, dict))
            action, token = self.path[5:], auth[0][7:]
            # An invitation is not a reader's key. Every other answer from here
            # on, an error included, goes out only while that key still stands.
            reader = None if action == "claim" else token
            value = service.receive(action, body, token, self.connection, self.server)
            return self._reply(200, dict(value, ok=True), reader)
        except LinkError as error:
            return self._reply(*_refusal(error), reader)
        except (OSError, TypeError, ValueError, RecursionError, OverflowError):
            return self._reply(400, {"ok": False, "error": "Invalid library request.", "code": "invalid_request"},
                               reader)
        finally:
            service.finished(self.connection)


class _Access(NamedTuple):
    """Who may read. Built from one saved configuration and replaced whole."""
    address: str | None = None
    phone: str = ""
    computer: str = ""
    paused: bool = False

    @classmethod
    def of(cls, cfg):
        return cls(cfg.get("address"), cfg.get("phone") or "", (cfg.get("peer") or {}).get("receive", ""),
                   bool(cfg.get("paused")))


class Service:
    def __init__(self, idx, root, roots, *, port=PORT, send=post, auto=True):
        self.idx, self.root, self.roots = idx, root, roots
        self._port, self._send, self._auto = port, send, auto
        self._statefile = root / "connected" / "device.json"
        self._lock = threading.RLock()
        self._scan = threading.Lock()
        self._wake = _event()
        self._cfg = {}
        self._invitation = None
        # The gate. It guards who may read (_access), the connections accepted
        # (_accepted), the requests whose key was accepted (_turns), the
        # listener on record, and whether this reader has stopped (_stop) or
        # closed for good (_closed). It is never held during index or file
        # work. The one system call made while holding it is shutting a socket,
        # which does not wait: marking a request as stopped and shutting its
        # socket have to be one step, or close() can miss a socket that another
        # thread was about to shut.
        self._gate = threading.Lock()
        self._access = _Access()
        self._accepted = set()
        self._turns = {}  # connection -> _Turn
        self._stop = _event()
        self._closed = False
        self._listener = self._worker = None
        self._lease = _Lease(root, idx)
        # A reader that could not get the profile only says so. The pairing
        # file is one of the things readers share, so it is not opened, not
        # even to read, until this reader has the profile.
        self._passive, self._restored = False, False
        self.catalog = None
        self._last, self._error, self._code = {}, None, None

    @property
    def port(self):
        listener = self._listener  # Read once. A stop can take it away between two looks.
        return listener.server_port if listener else None

    @property
    def address(self):
        return self._cfg.get("address")

    def _save(self, config):
        """Record who may read. Call with the lock held.

        Requests are checked against the new access before the file or status()
        shows it, so nothing is answered under access that has just been
        withdrawn. If the write fails the old access comes back. Requests that
        were stopped meanwhile stay stopped, and the reader asks again.
        """
        require(not self._closed, *_CLOSED)  # An owner action on a closed reader changes nothing.
        before = self._grant(_Access.of(config))
        try:
            with storage.atomic_output(self._statefile, root=self.root, encoding="utf-8", mode=0o600) as dst:
                dst.write(encode(config))
        except BaseException:
            self._grant(before)
            raise
        self._cfg = config

    def _grant(self, access):
        """Make `access` what requests are checked against, and stop every
        request whose key it no longer holds. Returns the access it replaced."""
        with self._gate:
            before, self._access = self._access, access
            self._cut()
        return before

    def _configuration(self):
        try:
            cfg = json.loads(storage.read_checked_bytes(self.root, self._statefile, limit=8192))
        except FileNotFoundError:
            return {}
        require(isinstance(cfg, dict))
        if cfg:
            require(device_id(cfg["device"]) and type(cfg.get("paused", False)) is bool)
            if "disconnecting" in cfg:
                require(cfg["disconnecting"] is True and cfg.get("paused") is True)
            endpoint(cfg["address"])
            if cfg.get("phone") is not None:
                require(re.fullmatch("[0-9a-f]{64}", cfg["phone"]))
            if cfg.get("peer"):
                peer = cfg["peer"]
                self._same_network(peer["address"], cfg["address"])
                require(device_id(peer["id"]) and peer["id"] != cfg["device"] and
                        _TOKEN.fullmatch(peer["send"]) and re.fullmatch("[0-9a-f]{64}", peer["receive"]) and
                        peer.get("pending", True) is True)
        return cfg

    def boot(self, *, restored=False):
        if not self._lease.enter():
            with self._lock:
                if self._lease.sealed or self.catalog is not None:
                    return  # This reader has closed, or has started since. It stays as it is.
                # Asked again under the lock, where a waiting reader is
                # started. The answer cannot change before the lines below.
                if not self._lease.enter(0):
                    # Another reader has this profile. This one waits, and
                    # knows nothing of the pairing until it has the profile.
                    self._passive, self._restored, self._cfg = True, restored, {}
                    self._error = "This library is still open elsewhere in Uoink. Try again shortly."
                    self._code = "unavailable"
                    return
        try:
            with self._lock:
                if self.catalog is None and not self._listener:  # Not started already.
                    self._restored = restored
                    self._boot()
        finally:
            self._lease.leave()

    def _boot(self):
        """Read the pairing file and start. Call from a thread that has entered."""
        with self._lock:
            try:
                if self._passive:
                    self._cfg, self._error, self._code = {}, None, None
                try:
                    cfg = self._configuration()
                except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                    self._error = ("Could not read the private pairing settings in connected/device.json. "
                                   "Restore that file from a backup, then choose Resume sharing.")
                    self._code = "pairing_unreadable"
                    return
                if cfg:
                    # Seeing a restored identity while the helper is running is
                    # not permission to start a listener or modify the backup.
                    self._start(dict(cfg, paused=True) if self._restored else cfg)
                    if cfg.get("disconnecting"):
                        self._error = "Disconnecting was interrupted. Choose Disconnect again to finish."
                        self._code = "disconnect_pending"
                elif self._code == "pairing_unreadable":
                    # An absent or cleared file returns to setup. Enabling still
                    # requires explicit approval to archive any leftover edits.
                    self._error = self._code = None
            finally:
                # Last. A call that arrives while this one is starting the
                # reader still finds it waiting, and waits for the lock.
                self._passive = False

    def _listen(self):
        try:
            listener = _Listener(self, self._port)
        except OSError:
            self._error = "The private reader port is busy. Your pairing is safe. Retry after the port is free."
            self._code = "port_busy"
            return False
        go, ready = _event(), False

        def serve():
            go.wait()
            if ready:
                listener.serve_forever(_POLL)

        try:
            # The serving thread exists, and is counted, before the listener is
            # on record. Whoever takes the listener can always shut it down.
            if self._lease.spawn(serve, name="Private library"):
                with self._gate:
                    # The reader may have stopped while the port was being
                    # bound. A listener installed now would outlive it.
                    ready = not self._stop.is_set() and not self._closed and self._listener is None
                    if ready:
                        self._listener = listener
                        # Told to serve in the same step. Whoever takes the
                        # listener off the record never waits for this thread.
                        go.set()
        except RuntimeError:
            # No thread to serve it. Like a busy port, it is tried again later.
            self._error = "The private reader could not start. Your pairing is safe. Choose Resume sharing to try again."
            self._code = "start_failed"
        finally:
            go.set()  # Before anything else here, so the serving thread ends whatever happens next.
            if not ready:
                try:
                    listener.server_close()
                except OSError:
                    pass  # It never served anything, and nothing more can be done with it.
        if ready:
            self._error = self._code = None
        return ready

    def _start(self, cfg):
        require(self._listener is None, "The reader is already active.")
        self._cfg = cfg
        self.catalog = Catalog(self.idx, self.root, self.roots, cfg["device"])
        self._error = self._code = None
        self._grant(_Access.of(cfg))
        if cfg.get("paused"):
            return
        with self._gate:
            # A call that got in just before the reader closed must not make
            # it look open again.
            require(not self._closed, *_CLOSED)
            self._stop = stop = _event()
        self._wake.clear()
        try:
            self._listen()
            if self._auto:
                self._worker = self._lease.spawn(self._sync_until, stop, name="Library sync") or self._worker
        except BaseException:
            self._halt()  # A reader that is only half started must not keep listening.
            raise

    def _halt(self, *, closing=False):
        """Stop answering and listening. Sharing can start again unless `closing`.

        This never takes the lock, so it does not wait behind a search, a
        disconnect or a sync page. In one step under the gate it stops every
        request whose key no longer stands, and when closing every connection
        this reader has accepted.
        """
        with self._gate:
            self._closed = self._closed or closing
            self._stop.set()
            self._cut()
            if closing:
                for connection in self._accepted:
                    self._shut(connection)
            listener, self._listener = self._listener, None
        self._wake.set()
        if listener:
            listener.shutdown()
            listener.server_close()
        worker = self._worker
        if worker and worker is not threading.current_thread():
            worker.join(2)

    def close(self):
        """Stop for good.

        From the first step no further library data leaves this reader, and
        nothing new can start working for it. Threads that were already
        working for it may still be finishing when this returns. It waits up
        to two seconds for them, and no other reader can have the profile
        until the last one is done.
        """
        self._lease.close()
        try:
            self._halt(closing=True)
        finally:
            self._lease.leave()
        return self._lease.drained(_SETTLE)

    def _accept(self, connection):
        """Put a connection on record. False if the reader has closed."""
        with self._gate:
            if self._closed:
                return False
            self._accepted.add(connection)
            return True

    def _gone(self, connection):
        """A connection's thread is done with it. Call before closing its socket."""
        with self._gate:
            self._accepted.discard(connection)
            self._turns.pop(connection, None)

    def _sync_until(self, stop):
        while not stop.is_set():
            if not self.port:
                with self._lock:
                    if stop.is_set() or self._stop is not stop:
                        return
                    if not self.port:
                        self._listen()
                if not self.port:
                    self._wake.wait(15)
                    self._wake.clear()
                    continue
            try:
                self.sync(stop)
            except Exception:
                if self._lease.sealed or stop.is_set():
                    return  # The reader closed or paused meanwhile. That is not a failed update.
                self._error = "Could not update the connected library. Check the devices and retry."
                self._code = "sync_failed"
            if stop.is_set():
                return
            self._wake.wait(90)
            self._wake.clear()

    def status(self):
        peer = self._cfg.get("peer")
        return {"enabled": bool(self.port), "address": self.address, "port": self.port,
                "configured": bool(self._cfg), "paused": bool(self._cfg.get("paused")),
                "device": self._cfg.get("device"), "paired": bool(peer),
                "computer": peer["address"] if peer else None, "phone": bool(self._cfg.get("phone")),
                "refreshing": self._scan.locked(), "last": self._last, "warning": self._error,
                "warning_code": self._code, "pending_computer": bool(peer and peer.get("pending")),
                "disconnecting": bool(self._cfg.get("disconnecting"))}

    @staticmethod
    def _same_network(address, local):
        endpoint(address)
        endpoint(local)
        require(address != local and _ROOT.fullmatch(address)[2] == _ROOT.fullmatch(local)[2],
                "Choose a different device on this private network.", "invalid_address")

    def _open(self):
        # Only a computer that never used its key may be replaced, so an
        # interrupted join can be retried. A confirmed pairing never is.
        peer = self._cfg.get("peer")
        return not peer or peer.get("pending") is True

    def _record(self, peer_address, peer_id, send, receive, *, pending=False):
        self._same_network(peer_address, self.address)
        require(self._open(), "A computer is already paired.", "already_paired")
        require(device_id(peer_id) and peer_id != self.catalog.device)
        require(isinstance(send, str) and _TOKEN.fullmatch(send))
        peer = {"address": peer_address, "id": peer_id, "send": send, "receive": _digest(receive)}
        if pending:
            peer["pending"] = True
        self._save(dict(self._cfg, peer=peer))
        self._wake.set()

    def _confirm(self, peer):
        """The peer proved it holds its key. Call with the lock held."""
        if peer.get("pending") and self._cfg.get("peer") == peer and not self._cfg.get("paused"):
            self._save(dict(self._cfg, peer={k: v for k, v in peer.items() if k != "pending"}))
            if self._invitation and self._invitation[0] == "computer":
                self._invitation = None

    def manage(self, action, data):
        """Owner-only controls. The reader and MCP cannot access this method."""
        if not self._lease.enter():
            # This reader has closed, or another one has the profile.
            require(action == "status", *_CLOSED)
            return self.status()
        try:
            if self._passive:
                with self._lock:
                    if self._passive:  # Two calls can arrive together. One of them starts it.
                        self._boot()  # It has the profile now. Start from what the file says today.
            return self._manage(action, data)
        finally:
            self._lease.leave()

    def _manage(self, action, data):
        if action == "status":
            with self._lock:
                if not self._cfg and not self._listener:
                    # A failed enable can leave an empty reader in the workbench.
                    # The owner can restore device.json without restarting.
                    self._restored = True
                    self._boot()
                return self.status()
        if action == "enable":
            address = data.get("address")
            endpoint(address)
            require(data.get("confirm") is True)
            with self._lock:
                try:
                    existing = self._configuration()
                except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                    raise LinkError("Check the existing pairing file first.", "pairing_unreadable") from None
                require(not existing and not self._cfg and not self._listener,
                        "Resume the existing private reader instead.", "already_configured")
                archive = None
                if Catalog.leftovers(self.idx):
                    require(data.get("clear") is True,
                            "Connected copies from an earlier pairing are still here. Clear them first. "
                            "Your own edits are saved to a file before anything is removed.", "stale_copies")
                    archive = Catalog.clear_leftovers(self.idx, self.root)
                cfg = {"device": secrets.token_hex(16), "address": address}
                self._save(cfg)
                self._start(cfg)
            return dict(self.status(), archive=archive) if archive else self.status()
        if action in ("disable", "pause", "resume"):
            with self._lock:
                if not self._cfg and self._code == "pairing_unreadable" and not self._listener:
                    self._restored = True
                    self._boot()  # The owner may have restored the settings file.
                    require(self._code != "pairing_unreadable", self._error, "pairing_unreadable")
                require(self._cfg, "Connect this library first.", "disabled")
                recovering = self._cfg.get("disconnecting")
                require(not recovering or action == "disable",
                        "Disconnecting was interrupted. Choose Disconnect again to finish.", "disconnect_pending")
                if action == "resume":
                    if self._cfg.get("paused"):
                        self._save({k: v for k, v in self._cfg.items() if k != "paused"})
                        self._start(self._cfg)
                    elif self._stop.is_set():
                        self._start(self._cfg)  # An earlier start failed part way and was undone.
                    elif not self.port:
                        self._listen()
                        self._wake.set()
                    return self.status()
                if action == "disable":
                    require(data.get("confirm") is True, "Confirm disconnecting and removing the connected copies.")
                kept = dict(self._cfg, paused=True)
                kept.pop("disconnecting", None)
                # The marker keeps an interrupted disconnect from resuming under
                # the old device key after its sequence history was cleared.
                self._save(dict(kept, disconnecting=True) if action == "disable" else kept)
                self._invitation = None
                self._halt()
                self._error = self._code = None
                if action == "pause":
                    return self.status()
                self._error = "Disconnecting was interrupted. Choose Disconnect again to finish."
                self._code = "disconnect_pending"
                try:
                    archive = self.catalog.forget()
                except BaseException:
                    # Only the first attempt can prove that no clear has committed.
                    # An earlier interrupted attempt might have lost its cursors.
                    if not recovering:
                        try:
                            self._save(kept)
                            self._error = self._code = None
                        except (OSError, LinkError):
                            pass
                    raise
                self._save({})
                self._error = self._code = None
                self._last = {}
                return dict(self.status(), archive=archive)
        if action in ("search", "read", "edit"):
            with self._lock:
                require(self._cfg, "Connect this library first.", "disabled")
                if action == "search":
                    return self._query(data)
                if action == "read":
                    return self.catalog.read(data.get("item_id"))
                require(not self._cfg.get("disconnecting"),
                        "Finish disconnecting before making changes.", "disconnect_pending")
                return self.catalog.edit(data.get("item_id"), data.get("operation"), data.get("value"))
        if action == "revoke_phone":
            # A lost phone must be removable without turning sharing back on.
            with self._lock:
                require(self._cfg, "Connect this library first.", "disabled")
                self._invitation = None
                self._save(dict(self._cfg, phone=None))
            return self.status()
        require(self.port, "Enable the connected library first.", "disabled")
        if action == "invite":
            kind = data.get("kind")
            require(kind in ("computer", "phone"))
            with self._lock:
                require(self.port and self.address, *_DENIED)
                require(kind == "phone" or self._open(), "A computer is already paired.", "already_paired")
                code = secrets.token_urlsafe(32)
                self._invitation = kind, _digest(code), time.time() + 300
                return {"link": self.address + "/#" + code, "expires_in": 300, "kind": kind}
        if action == "join":
            require(data.get("confirm") is True)
            link = data.get("link")
            require(isinstance(link, str) and len(link) <= 280 and "/#" in link)
            address, code = link.split("/#", 1)
            self._same_network(address, self.address)
            require(_TOKEN.fullmatch(code))
            require(self._open(), "A computer is already paired.", "already_paired")
            own = self.catalog.device
            secret = secrets.token_urlsafe(32)
            reply = self._ask(address, "claim", {"kind": "computer", "address": self.address,
                                                 "device": own, "send": secret}, code)
            with self._lock:
                require(self.port and self._cfg.get("device") == own)
                self._record(address, reply.get("device"), reply.get("token"), secret)
            return self.status()
        if action == "sync":
            self._wake.set()
            return {"requested": True}
        if action == "media":
            return self._medium(data)
        raise LinkError()

    def _ask(self, address, action, body, token):
        """Ask the other computer. A name lookup started on the way is counted
        as this reader's thread. Call from a thread that has entered."""
        before = getattr(_ASKING, "lease", None)
        _ASKING.lease = self._lease
        try:
            return self._send(address, action, body, token)
        finally:
            _ASKING.lease = before

    def _query(self, data, *, allow_hidden=True):
        require(allow_hidden or not data.get("hidden"), *_DENIED)
        return self.catalog.search(data.get("query", ""), url=data.get("url"), shelf=data.get("shelf"),
                                   hidden=data.get("hidden", False), limit=data.get("limit", 40),
                                   offset=data.get("offset", 0))

    def _medium(self, data, *, local_only=False):
        item, key, device = data.get("item_id"), data.get("key"), data.get("device")
        offset = data.get("offset", 0)
        if device == self.catalog.device:
            return self.catalog.media(item, key, offset)
        peer = self._cfg.get("peer")
        require(not local_only and peer and device == peer["id"] and
                any(m["device"] == device and m["key"] == key for m in self.catalog.read(item)["media"]),
                "Open media on its source computer.", "media_unavailable")
        return self._ask(peer["address"], "media", data, peer["send"])

    def _holder(self, digest):
        """Say whether the paired computer holds this key. Refuse a key that
        nobody holds now, and every key while sharing is off.

        Call with the gate held.
        """
        access = self._access
        require(access.address, *_DENIED)
        computer = secrets.compare_digest(access.computer, digest)
        phone = secrets.compare_digest(access.phone, digest)
        require(phone or computer, *_DENIED)
        # Pausing or closing is temporary. Never tell a paired reader to forget its key.
        require(not access.paused and self._listener is not None and not self._stop.is_set()
                and not self._closed, *_PAUSED)
        return computer

    def _cut(self):
        """Stop every request whose key no longer stands. Call with the gate held.

        A stopped request is marked, and if its answer is being written its
        socket is shut here, in the same step. That fails a write in progress.
        sending() refuses a marked request, and the writer checks the mark
        before each piece of an answer. So if a socket could not be shut and
        still took writes, which no supported system has been seen to do, the
        piece being written at that moment is the last.
        """
        for connection, turn in self._turns.items():
            if not turn.cut:
                try:
                    self._holder(turn.digest)
                except LinkError:
                    turn.cut = True
                    if turn.writing:
                        self._shut(connection)

    @staticmethod
    def _shut(connection):
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # Already gone. The descriptor stays with the thread that owns it.

    @contextmanager
    def sending(self, token, connection):
        """Write one answer to a reader. `token` is None when nobody's key is needed.

        receive() reads the library without any lock, so the owner can remove
        or pause the reader, or Uoink can close, while a request waits. This is
        the last step before the first byte: the answer leaves only if the
        request is on record and unmarked, which means its key has stood since
        it was accepted. A refusal raises LinkError and nothing has been written.

        Yields a check for the writer to call before each part of the answer.
        Once _cut() has marked the request, the check stops the answer there.
        """
        if token is None:
            try:
                yield lambda: None
            except OSError:
                pass  # The device went away, or this reader closed. There is nobody to tell.
            return
        digest = _digest(token)
        with self._gate:
            turn = self._turns.get(connection)
            if turn is None or turn.digest != digest or turn.cut:
                self._holder(digest)  # Say why, if the key does not stand now.
                # It stands again, after a pause. What this request read while
                # sharing was off is not sent. The reader keeps its key and retries.
                raise LinkError(*_PAUSED)
            turn.writing = True

        def standing():
            with self._gate:
                if turn.cut:
                    raise _Cut()

        try:
            yield standing
        except (_Cut, OSError):
            pass  # Stopped here, or the device went away by itself. Either way nothing more is sent.
        finally:
            self.finished(connection)

    def finished(self, connection):
        with self._gate:
            self._turns.pop(connection, None)

    def receive(self, action, data, token, connection=None, listener=None):
        """Answer one reader request. The handler passes its connection and the
        listener the request arrived on."""
        digest = _digest(token)
        with self._lock:
            require(self.address, *_DENIED)
            if action == "claim":
                # Pausing or closing is temporary. Never tell a paired reader to forget its key.
                paused = bool(self._cfg.get("paused") or not self.port)
                require(not paused, *_PAUSED)
                require(self._invitation, *_DENIED)
                kind, secret, deadline = self._invitation
                require(data.get("kind") == kind and time.time() < deadline
                        and secrets.compare_digest(digest, secret), *_DENIED)
                self._invitation = None
                require(kind == "phone" or self._open(), *_DENIED)
                issued = secrets.token_urlsafe(32)
                if kind == "phone":
                    self._save(dict(self._cfg, phone=_digest(issued)))
                else:
                    self._record(data.get("address"), data.get("device"), data.get("send"), issued, pending=True)
                return {"device": self.catalog.device, "token": issued}
            with self._gate:
                computer = self._holder(digest)
                # A request that arrived on a listener which has since stopped
                # was sent before a pause, even if sharing is on again by now.
                require(listener is None or listener is self._listener, *_PAUSED)
                if connection is not None:
                    self._turns[connection] = _Turn(digest)
            if computer:
                self._confirm(self._cfg["peer"])
        # No lock is held from here on. The caller passes the answer through
        # sending(), which lets it leave only if the key has stood throughout.
        if action == "search":
            return self._query(data, allow_hidden=False)
        if action == "read":
            return self.catalog.read(data.get("item_id"))
        if action == "media":
            try:
                return self._medium(data, local_only=computer)
            except LinkError as error:
                # These describe this computer's link to its peer. The reader's own
                # key was accepted above, and a phone erases its copies on not_paired.
                if error.code in ("not_paired", "private_only", "paused"):
                    raise LinkError("Cannot reach the other computer.", "peer_offline") from None
                raise
        require(computer and action == "changes", *_DENIED)
        return {"changes": self.catalog.changes(data.get("cursor")), "device": self.catalog.device}

    def sync(self, stop=None):
        require(self._lease.enter(), *_CLOSED)
        try:
            return self._sync(stop or self._stop)
        finally:
            self._lease.leave()

    def _sync(self, stop):
        require(self.port, "The private reader is off.", "disabled")
        if not self._scan.acquire(blocking=False):
            return {"refreshing": True}
        try:
            catalog, peer = self.catalog, self._cfg.get("peer")
            result = catalog.refresh(stop)
            result.update(online=False, received=0, at=int(time.time()))
            if peer and not stop.is_set():
                try:
                    for _ in range(256):
                        if stop.is_set():
                            return {"cancelled": True}
                        cursor = catalog.cursor(peer["id"])
                        page = self._ask(peer["address"], "changes", {"cursor": cursor}, peer["send"])
                        require(page.get("device") == peer["id"] and isinstance(page.get("changes"), list))
                        with self._lock:
                            if stop.is_set() or self._cfg.get("peer") != peer:
                                return {"cancelled": True}
                            self._confirm(peer)
                            peer = self._cfg["peer"]
                        if not page["changes"]:
                            result["online"] = True
                            with self._lock:
                                if stop.is_set() or self._cfg.get("peer") != peer:
                                    return {"cancelled": True}
                                catalog.resend()
                            break
                        with self._lock:
                            if stop.is_set() or self._cfg.get("peer") != peer:
                                return {"cancelled": True}
                            try:
                                catalog.apply(peer["id"], page["changes"])
                            except LinkError as exc:
                                if exc.code != "sync_reset":
                                    raise
                                # This index went back to a backup. The peer
                                # had seen changes that are no longer in it.
                                catalog.apply(peer["id"], page["changes"], restored=True)
                        require(catalog.cursor(peer["id"]) > cursor)
                        result["received"] += len(page["changes"])
                    else:
                        self._wake.set()
                        result["more"] = True
                except (LinkError, OSError, http.client.HTTPException, TypeError, KeyError, ValueError) as exc:
                    result["reason"] = exc.code if isinstance(exc, LinkError) else "peer_offline"
            if not stop.is_set():
                self._last, self._error, self._code = result, None, None
            return result
        finally:
            self._scan.release()
