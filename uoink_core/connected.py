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


def endpoint(address):
    require(isinstance(address, str) and len(address) < 180 and _ROOT.fullmatch(address),
            "Use your private https://computer.network.ts.net:8443 address.", "invalid_address")
    return urlsplit(address)


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _resolve(host, port):
    # Limit the caller's wait even if the OS resolver is stalled.
    require(_DNS.acquire(blocking=False), "Name lookup is busy. Try again.", "peer_offline")
    addresses = []
    def lookup():
        try:
            for answer in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
                ip = ipaddress.ip_address(answer[4][0])
                if any(ip in network for network in _PRIVATE):
                    addresses.append(str(ip))
        except (OSError, ValueError):
            pass
        finally:
            _DNS.release()
    worker = threading.Thread(target=lookup, name="Library DNS", daemon=True)
    worker.start()
    worker.join(4)
    require(not worker.is_alive() and addresses, "The computer has no private address.", "peer_offline")
    return addresses[0]


_DNS = threading.BoundedSemaphore(3)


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
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        # Counted inside the thread that does the work, so a thread that never
        # starts is never counted.
        self.service.begin(request)
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.service.end(request)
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
            standing()
            self.wfile.write(data)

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
            require(0 < length <= 16384)
            body = json.loads(self.rfile.read(length))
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
        self._wake = threading.Event()
        self._cfg = {}
        self._invitation = None
        # The gate. It guards who may read (_access), the requests whose key was
        # accepted (_turns), the listener, and whether this reader has stopped
        # (_stop) or closed for good (_closed). Unlike _lock it is never held
        # during index, file, socket or thread work, so removing a reader,
        # pausing and closing never wait behind a slow request.
        self._gate = threading.Lock()
        self._access = _Access()
        self._turns = {}  # connection -> _Turn
        self._stop = threading.Event()
        self._closed = False
        self._listener = self._worker = None
        # Work in progress: handler threads with their connections, owner calls
        # and sync workers. The workbench opens no other reader on this profile
        # until a closed one has none left (idle()).
        self._busy = 0
        self._accepted = set()
        self._quiet = threading.Condition(self._gate)
        # Once closed, this reader must leave alone everything the next reader
        # on the same profile uses. Each of those is changed only while its own
        # lock is held and only after checking, under that lock, that the reader
        # is still open: the port (_port_use), the pairing file (_file) and the
        # index (the catalog checks inside its write transaction). close()
        # passes through _port_use and _file, so a bind or a write it overlaps has
        # finished when it returns. The index lock does the same for a change
        # already in its transaction.
        self._port_use = threading.Lock()
        self._file = threading.Lock()
        self.catalog = None
        self._last, self._error, self._code = {}, None, None

    @property
    def port(self):
        return self._listener.server_port if self._listener else None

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
        before = self._grant(_Access.of(config))
        try:
            with self._file:
                # Once this reader has closed, another may open the same profile. A
                # late write from this one would undo what the owner changed there.
                require(not self._closed, *_CLOSED)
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
            cut = self._cut()
        self._shut(cut)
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
        with self._lock:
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
                self._start(dict(cfg, paused=True) if restored else cfg)
                if cfg.get("disconnecting"):
                    self._error = "Disconnecting was interrupted. Choose Disconnect again to finish."
                    self._code = "disconnect_pending"
            elif self._code == "pairing_unreadable":
                # An absent or cleared file returns to setup. Enabling still
                # requires explicit approval to archive any leftover edits.
                self._error = self._code = None

    def _listen(self):
        with self._port_use:
            if self._stop.is_set() or self._listener is not None:
                return False
            try:
                listener = _Listener(self, self._port)
            except OSError:
                self._error = "The private reader port is busy. Your pairing is safe. Retry after the port is free."
                self._code = "port_busy"
                return False
            installed, ready = threading.Event(), False

            def serve():
                installed.wait()
                if listener.fileno() != -1:
                    listener.serve_forever(0.1)

            try:
                # The thread exists before the listener is on record, so whoever
                # takes the listener can always shut it down.
                threading.Thread(target=serve, name="Private library", daemon=True).start()
                with self._gate:
                    # close() may have set this since the check above. It is now
                    # waiting for _port_use, and the port is free again before
                    # it gets it. (Pausing cannot run here: it needs the lock
                    # that every caller of this method holds.)
                    ready = not self._stop.is_set()
                    if ready:
                        self._listener = listener
            finally:
                if not ready:
                    listener.server_close()
                installed.set()
            if not ready:
                return False
        self._error = self._code = None
        return True

    def _start(self, cfg):
        require(self._listener is None, "The reader is already active.")
        self._cfg = cfg
        self.catalog = Catalog(self.idx, self.root, self.roots, cfg["device"], live=self._open_for_writes)
        self._error = self._code = None
        self._grant(_Access.of(cfg))
        if cfg.get("paused"):
            return
        with self._gate:
            require(not self._closed, *_CLOSED)
            self._stop = threading.Event()
            stop = self._stop
        self._wake.clear()
        try:
            self._listen()
            if self._auto:
                worker = threading.Thread(target=self._run, args=(stop,), name="Library sync", daemon=True)
                worker.start()  # Before it is on record, so that nobody joins a thread that has not started.
                self._worker = worker
        except BaseException:
            # A reader that is only half started must not keep listening.
            self._halt()
            raise

    def _open_for_writes(self):
        return not self._closed

    def _halt(self, *, closing=False):
        """Stop answering and listening. Sharing can start again unless `closing`.

        This never takes the lock, so it does not wait behind a search, a
        disconnect or a sync page. Answers stop first, at once. The listener
        goes second, under the port lock, so that when this returns nobody else
        is still part way through shutting it down or binding it.
        """
        with self._gate:
            self._closed = self._closed or closing
            self._stop.set()
            cut = self._cut()
            # A reader that closes also ends the requests whose key it has not
            # looked at yet, so their threads finish and the profile is free.
            accepted = list(self._accepted) if closing else []
        self._shut(cut + accepted)
        self._wake.set()
        with self._port_use:
            with self._gate:
                listener, self._listener = self._listener, None
            if listener:
                try:
                    listener.shutdown()
                finally:
                    listener.server_close()
        if closing:
            with self._file:
                pass  # A pairing file write that began before closing has finished. No other can begin.
        worker = self._worker
        if worker and worker is not threading.current_thread():
            worker.join(2)

    def close(self):
        """Stop for good.

        When this returns: every connection this reader had accepted has been
        shut, so no further answer leaves; its listener is closed and it binds
        none later; no pairing file write of its own is under way and none
        starts; it starts no further change to the index. Threads that were
        already running here may still be finishing. Until idle() says they
        are done, nothing else should open this profile.
        """
        self._halt(closing=True)

    def begin(self, connection=None):
        """Count one piece of work in progress: a handler thread with its
        connection, an owner call, a sync worker."""
        with self._gate:
            self._busy += 1
            if connection is not None:
                self._accepted.add(connection)
            late = connection is not None and self._closed
        if late:
            self._shut([connection])  # Accepted just before the reader closed.

    def end(self, connection=None):
        with self._gate:
            self._busy -= 1
            self._accepted.discard(connection)
            self._turns.pop(connection, None)
            if not self._busy:
                self._quiet.notify_all()

    def idle(self, wait=0):
        """Say whether no handler thread, owner call or sync worker of this
        reader is running, after giving them up to `wait` seconds to finish."""
        with self._gate:
            self._quiet.wait_for(lambda: not self._busy, wait)
            worker = self._worker
            return not self._busy and not (worker and worker.is_alive())

    def _run(self, stop):
        self.begin()
        try:
            self._sync_until(stop)
        finally:
            self.end()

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
                self.sync()
            except Exception:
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
        # A request that was already on its way here when the reader closed.
        # _save, _start and _listen refuse too, whenever closing happens.
        require(not self._closed, *_CLOSED)
        if action == "status":
            with self._lock:
                if not self._cfg and not self._listener:
                    # A failed enable can leave an empty reader in the workbench.
                    # The owner can restore device.json without restarting.
                    self.boot(restored=True)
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
                    archive = Catalog.clear_leftovers(self.idx, self.root, live=self._open_for_writes)
                cfg = {"device": secrets.token_hex(16), "address": address}
                self._save(cfg)
                self._start(cfg)
            return dict(self.status(), archive=archive) if archive else self.status()
        if action in ("disable", "pause", "resume"):
            with self._lock:
                if not self._cfg and self._code == "pairing_unreadable" and not self._listener:
                    self.boot(restored=True)  # The owner may have restored the settings file.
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
            reply = self._send(address, "claim", {"kind": "computer", "address": self.address,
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
        return self._send(peer["address"], "media", data, peer["send"])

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
        require(not access.paused and self._listener is not None and not self._stop.is_set(), *_PAUSED)
        return computer

    def _cut(self):
        """Mark every request whose key no longer stands. Call with the gate
        held, then pass the result to _shut() without it.

        A marked request stays on record until its handler is done, so that
        everyone who cuts later, close() included, sees it and shuts its socket
        too. sending() refuses a marked request, and an answer that is being
        written stops before its next part.
        """
        writing = []
        for connection, turn in self._turns.items():
            if not turn.cut:
                try:
                    self._holder(turn.digest)
                except LinkError:
                    turn.cut = True
            if turn.cut and turn.writing:
                writing.append(connection)
        return writing

    @staticmethod
    def _shut(connections):
        """Shut the sockets of answers that must end. That fails a write in
        progress, so nothing more is handed to the network. Shutting a socket
        twice does no harm. If one cannot be shut, its answer still stops at
        the check before its next part."""
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # Already gone. The descriptor stays with the handler thread that owns it.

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
            yield lambda: None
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
        except _Cut:
            pass
        except OSError:
            with self._gate:
                if not turn.cut:
                    raise  # The reader went away by itself.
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

    def sync(self):
        require(self.port, "The private reader is off.", "disabled")
        if not self._scan.acquire(blocking=False):
            return {"refreshing": True}
        try:
            catalog, stop, peer = self.catalog, self._stop, self._cfg.get("peer")
            result = catalog.refresh(stop)
            result.update(online=False, received=0, at=int(time.time()))
            if peer and not stop.is_set():
                try:
                    for _ in range(256):
                        if stop.is_set():
                            return {"cancelled": True}
                        cursor = catalog.cursor(peer["id"])
                        page = self._send(peer["address"], "changes", {"cursor": cursor}, peer["send"])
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
