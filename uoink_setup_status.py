"""Local onboarding receipts shared by the HTTP helper and stdio clients."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import threading
import time

from uoink_usage import CLIENTS

log = logging.getLogger(__name__)
FILENAME = "setup-status.json"
COMPLETE = ".setup-complete"
MAX_CLIENTS = 32
LABELS = {"claude-desktop": "Claude Desktop", "claude-code": "Claude Code",
          "cursor": "Cursor", "cline": "Cline", "continue": "Continue",
          "codex": "Codex", "vscode": "VS Code"}
_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="uoink-setup")
_pending = set()
_pending_lock = threading.Lock()


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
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
    with _pending_lock:
        if key in _pending or len(_pending) >= 64:
            return
        _pending.add(key)

    def save():
        try:
            _remember(path, kind, name, int(time.time()), lock_file, atomic_write)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            log.debug("Could not record setup observation: %s", exc)
        finally:
            with _pending_lock:
                _pending.discard(key)

    try:
        _writer.submit(save)
    except (OSError, RuntimeError):  # A worker may be unavailable during shutdown.
        with _pending_lock:
            _pending.discard(key)


def evidence(root):
    data = _read(root / FILENAME)
    extension = data.get("extension", {})
    stamp = extension.get("last_seen_at") if isinstance(extension, dict) else None
    clients = data.get("clients", {})
    seen = []
    for name, when in clients.items() if isinstance(clients, dict) else ():
        if isinstance(when, int):
            label = LABELS.get(CLIENTS.get(name.lower()), name)
            seen.append({"name": name, "label": label, "last_seen_at": when})
    return {"seen": isinstance(stamp, int), "last_seen_at": stamp}, sorted(
        seen, key=lambda item: item["last_seen_at"], reverse=True)


def reset(root: Path):
    """Called after stopping the helper during uninstall."""
    for name in (FILENAME, "setup-status.lock", COMPLETE, ".extension-loaded"):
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
