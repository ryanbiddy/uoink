"""Local onboarding receipts shared by the HTTP helper and stdio clients."""
from __future__ import annotations

import atexit
import json
import logging
import queue
from pathlib import Path
import re
import threading
import time

from uoink_core.storage import read_checked_bytes
from uoink_usage import CLIENTS, SEMVER

log = logging.getLogger(__name__)
FILENAME = "setup-status.json"
COMPLETE = ".setup-complete"
LEGACY_COMPLETE = ".first-run-done"
MAX_CLIENTS = 32
LABELS = {"claude-desktop": "Claude Desktop", "claude-code": "Claude Code",
          "cursor": "Cursor", "cline": "Cline", "continue": "Continue",
          "codex": "Codex", "chatgpt": "ChatGPT", "vscode": "VS Code"}
_queue = queue.SimpleQueue()
_worker = None
_pending = set()
_pending_lock = threading.Condition()


def _drain():
    while True:
        key, args = _queue.get()
        try:
            _remember(*args)
        except Exception:
            log.debug("Could not record setup observation", exc_info=True)
        finally:
            with _pending_lock:
                _pending.discard(key)
                _pending_lock.notify_all()


def flush(timeout=0.5):
    with _pending_lock:
        return _pending_lock.wait_for(lambda: not _pending, timeout=timeout)


atexit.register(flush)


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in ("clients", "previous_clients"):
                clients = data.get(key)
                data[key] = {k: v for k, v in clients.items() if type(v) is int} if isinstance(clients, dict) else {}
            extension = data.get("extension")
            if not isinstance(extension, dict) or type(extension.get("last_seen_at")) is not int:
                data["extension"] = {}
            return data
    except (OSError, ValueError):
        pass
    return {}


def _remember(path, kind, name, stamp, lock_file, atomic_write):
    with lock_file(path.with_suffix(".lock")):
        data = _read(path)
        if kind == "extension":
            previous = data.get("extension", {}).get("last_seen_at", 0)
            if previous and 0 <= stamp - previous < 60:
                return
            data["extension"] = {"last_seen_at": stamp, "browser_family": name}
        else:
            clients = data.setdefault("clients", {})
            previous = clients.get(name, 0)
            if previous and 0 <= stamp - previous < 60:
                return
            clients[name] = stamp
            if len(clients) > MAX_CLIENTS:
                del clients[min(clients, key=clients.get)]
        atomic_write(path, json.dumps(data), root=path.parent)


def record(root, kind, name, lock_file, atomic_write):
    """Queue bounded local I/O. No disk access or lock-file waits on the caller."""
    if not isinstance(name, str):
        return
    name = re.sub(r"[^\w .-]+", " ", name[:64], flags=re.ASCII)
    name = " ".join(name.split())
    if not name or name.lower() == "uoink-doctor":
        return
    path = root / FILENAME
    key = (path, kind, name)
    global _worker
    with _pending_lock:
        if key in _pending or len(_pending) >= 64:
            return
        if _worker is None:
            worker = threading.Thread(target=_drain, name="uoink-setup", daemon=True)
            try:
                worker.start()
            except (OSError, RuntimeError):
                return
            _worker = worker
        _pending.add(key)
        _queue.put((key, (path, kind, name, int(time.time()), lock_file, atomic_write)))


def evidence(root):
    data = _read(root / FILENAME)
    extension = data.get("extension", {})
    stamp = extension.get("last_seen_at") if isinstance(extension, dict) else None
    clients = data.get("clients", {})
    seen = []
    for name, when in clients.items() if isinstance(clients, dict) else ():
        if type(when) is int:
            label = LABELS.get(CLIENTS.get(name.lower()), name)
            seen.append({"name": name, "label": label, "last_seen_at": when})
    return {"seen": type(stamp) is int, "last_seen_at": stamp}, sorted(
        seen, key=lambda item: item["last_seen_at"], reverse=True)


def setup_complete(sentinel: Path) -> bool:
    return sentinel.is_file() or sentinel.with_name(LEGACY_COMPLETE).is_file()


def migrate_legacy_completion(root, atomic_write):
    """Carry the old splash version into the setup marker under the receipt lock."""
    complete = root / COMPLETE
    legacy = root / LEGACY_COMPLETE
    if not legacy.is_file():
        return
    if not complete.is_file():
        try:
            version = read_checked_bytes(root, legacy, limit=1024).decode("utf-8-sig").strip()
        except (OSError, ValueError):
            version = ""
        atomic_write(complete, version + "\n" if SEMVER.fullmatch(version) else "", root=root)
    try:
        legacy.unlink()
    except OSError:
        pass  # Retry cleanup on the next startup.


def reset(root: Path):
    """Called after stopping the helper during uninstall."""
    for name in (FILENAME, "setup-status.lock", COMPLETE, LEGACY_COMPLETE, ".extension-loaded"):
        (root / name).unlink(missing_ok=True)


def agents_payload(agents):
    return {"ok": True, "agents": agents, "any_installed": any(a["installed"] for a in agents)}


class DetectionCache:
    """Client config scans can parse YAML. Share the result across setup polls."""
    def __init__(self):
        self.expires = 0
        self.lock = threading.Lock()
        self.value = None

    def get(self, detect):
        with self.lock:
            if time.monotonic() >= self.expires or self.value is None:
                self.value = agents_payload(detect())
                self.expires = time.monotonic() + 30
            return self.value

    def invalidate(self):
        with self.lock:
            self.expires = 0
