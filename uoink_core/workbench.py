"""Owner-only operations for the local desktop dashboard.

The private reader has a separate listener with its own much smaller protocol.
It never receives the desktop token or calls this dispatcher.
"""
from __future__ import annotations

import re
import sqlite3
import threading

from uoink_core import connected
from uoink_core.connected_text import LinkError, require

_lock = threading.RLock()
_reader = None
# A reader that has closed and still has a request, an owner call or its sync
# worker running. One profile has one reader at a time, and that includes this
# one: no other is opened until it is idle. A request that arrives before then
# is told to try again.
_retiring = None
_pairing_was_missing = False
_RESTARTING = ("The connected library is restarting. Try again.", "unavailable")
# How long a request waits for a closed reader's threads to finish before it is
# told to try again. Threads whose connections were shut at close end at once.
# Work waiting on the index or the other computer can take longer.
_SETTLE = 2.0
_jobs: dict[str, threading.Event] = {}
_slots = threading.BoundedSemaphore(3)
_CHANNEL = {"snapshot", "report", "timeline", "refresh"}
_DEVICE = {
    "status": set(), "enable": {"address", "confirm", "clear"}, "disable": {"confirm"},
    "pause": set(), "resume": set(),
    "invite": {"kind"}, "join": {"link", "confirm"}, "sync": set(), "revoke_phone": set(),
    "search": {"query", "url", "shelf", "hidden", "limit", "offset"}, "read": {"item_id"},
    "edit": {"item_id", "operation", "value"}, "media": {"item_id", "device", "key", "offset"},
}


def _new_reader(backend):
    import library_lookup
    # Each isolated fixture gets a fresh private loopback listener. Never
    # contact or bind the port on which a real paired reader might be running.
    port = 0 if backend._isolated_binding() is not None else connected.PORT
    return connected.Service(backend._get_index(), backend.DATA_ROOT,
                             tuple(library_lookup.sidecar_roots(backend.DATA_ROOT)), port=port)


def _free():
    """Say whether a reader may be opened. Call with the lock held."""
    global _retiring
    if _retiring is not None:
        if _retiring.port is not None:
            try:
                _retiring.close()  # An earlier close failed part way. It still holds the port.
            except (OSError, RuntimeError):
                return False
        if _retiring.idle(_SETTLE):
            _retiring = None
    return _retiring is None


def _retire(reader):
    """Close a reader and keep hold of it while it still has work running.
    Call with the lock held, and only when no other reader is retiring."""
    global _retiring
    _retiring = reader  # Kept even if closing fails part way. The next close() tries again.
    reader.close()
    if reader.idle():
        _retiring = None


def boot(backend):
    """Default-off. Don't initialize the index or listen until explicitly enabled."""
    global _reader, _pairing_was_missing
    with _lock:
        if _reader is not None or not _free():
            return
        reader = None
        try:
            path = backend.DATA_ROOT / "connected" / "device.json"
            if not path.is_file():
                # A file appearing later in this session is a restore, even if
                # the owner has never tried to enable a new reader.
                _pairing_was_missing = True
                return
            reader = _new_reader(backend)
            reader.boot(restored=_pairing_was_missing)
            _reader = reader
        except (OSError, ValueError, sqlite3.Error, RuntimeError):
            # Never keep a half-started reader, and never leave one listening.
            # The next request retries.
            if reader is not None:
                _retire(reader)
            backend.log.warning("Private library unavailable. Check its settings.")


def close():
    global _reader, _pairing_was_missing
    with _lock:
        _pairing_was_missing = False
        for stop in _jobs.values():
            stop.set()
        if _retiring is not None:
            _retire(_retiring)  # Closing again is harmless, and finishes a close that failed.
        if _reader is not None:
            # Close under the lock. A request that arrives now waits here, then
            # finds either no reader or one that is still retiring. Closing
            # never waits for a request in progress, so this is short.
            reader, _reader = _reader, None
            _retire(reader)


def _device(backend, action, params):
    global _reader
    require(action in _DEVICE and params.keys() <= _DEVICE[action])
    with _lock:
        if _reader is None:
            require(_free(), *_RESTARTING)
        if _reader is None and (action != "enable" or _pairing_was_missing):
            boot(backend)  # Retry a reader whose start failed, e.g. a busy index.
        if _reader is None:
            if (backend.DATA_ROOT / "connected" / "device.json").is_file():
                require(action == "status", "The connected library could not start. Restart Uoink.", "unavailable")
                return {"enabled": False, "paired": False, "phone": False, "port": None,
                        "warning": "The connected library could not start. Restart Uoink.",
                        "warning_code": "unavailable"}
            if action == "status":
                return {"enabled": False, "paired": False, "phone": False, "port": None}
            require(action == "enable", "Turn on the connected library first.", "disabled")
            _reader = _new_reader(backend)
        service = _reader
        # Counted before the lock is released, so close() cannot miss this call.
        service.begin()
    try:
        return service.manage(action, params)
    finally:
        service.end()


def _channels(backend, action, data):
    from uoink_core import channel_history
    params = dict(data)
    key = params.pop("request_id", None)
    require(action in _CHANNEL)
    if key is not None:
        require(isinstance(key, str) and re.fullmatch("[0-9a-f]{32}", key))
    stop = threading.Event()
    if key:
        with _lock:
            require(key not in _jobs, "This check is already running.", "busy")
            _jobs[key] = stop
    try:
        return channel_history.dispatch(action, params, backend=backend, cancelled=stop.is_set)
    finally:
        if key:
            with _lock:
                _jobs.pop(key, None)


def _dispatch(backend, body):
    require(isinstance(body, dict) and set(body) == {"group", "action", "params"})
    group, action, params = body["group"], body["action"], body["params"]
    require(isinstance(group, str) and isinstance(action, str) and isinstance(params, dict))
    if group == "connected":
        return dict(_device(backend, action, params), ok=True)
    if group == "channels" and action == "cancel":
        with _lock:
            key = params.get("request_id")
            require(set(params) == {"request_id"} and isinstance(key, str) and key in _jobs,
                    "This check has already stopped.")
            _jobs[key].set()
        return {"ok": True}
    require(_slots.acquire(blocking=False), "Other checks are running. Try again shortly.", "busy")
    try:
        if group == "review" and action == "note":
            from notes import saved_text
            require(set(params) == {"item_id"} and isinstance(params["item_id"], str)
                    and 0 < len(params["item_id"]) <= 200, "Choose one saved note.")
            text = saved_text(backend._get_existing_index(), params["item_id"], storage_root=backend.DESKTOP_ROOT)
            require(text is not None, "This note is unavailable.", "note_unavailable")
            return {"ok": True, "text": text}
        if group == "review":
            from uoink_core import research_review
            return research_review.dispatch(action, params)
        if group == "channels":
            return _channels(backend, action, params)
        if group == "sponsors":
            from uoink_core import sponsor_reads
            return sponsor_reads.dispatch(action, params, idx=backend._get_index())
        if group == "system" and action == "doctor" and not params:
            from uoink_core import doctor
            return doctor.run(backend)
        raise LinkError("Choose a supported dashboard action.")
    finally:
        _slots.release()


def dispatch(backend, body):
    try:
        result = _dispatch(backend, body)
    except LinkError as exc:
        result = {"ok": False, "code": exc.code, "error": str(exc)}
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, RecursionError,
            AttributeError, OverflowError, RuntimeError):
        result = {"ok": False, "code": "operation_failed",
                  "error": "Could not complete this request. Check the library and try again."}
    if result.get("ok") or result.get("code") == "doctor_failed":
        return 200, result
    return (409 if result.get("code") in ("busy", "stale_preview") else 400), result
