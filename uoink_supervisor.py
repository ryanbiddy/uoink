"""Per-user helper recovery. No server imports, services or third-party modules."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid

HERE = Path(__file__).resolve().parent
# The Windows embedded interpreter does not add the script directory.
sys.path.insert(0, str(HERE))
STATE_FILE = "helper-recovery.json"
STOP_FILE = "helper-stop.json"
# installer/upgrade_prep.ps1 writes this reason after it stops a helper itself.
UPGRADE_STOP = "upgrade"
# A Darwin open asks the resident supervisor, the only consumer, through this file.
DASHBOARD_REQUEST = "dashboard-request.json"
REQUEST_WINDOW = 300
CLAIM_WAIT = 1.0  # Seconds to wait while another caller's rename is landing.
WINDOW = 600
BACKOFF = (5, 15, 45)
ACTION = "Run uoink doctor, check helper-output.log and server.log, then open Uoink to try again."


def data_root() -> Path:
    import _platform
    import uoink_install_isolation as isolation
    # Readers may be imported before server.py has applied the binding.
    if os.environ.get("UOINK_ISOLATED_PROFILE"):
        return Path(os.environ["UOINK_ISOLATED_PROFILE"]).resolve()
    return isolation.data_root(_platform.user_data_dir())


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path: Path) -> dict:
    try:
        if path.stat().st_size > 32768:
            raise ValueError("state file too large")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("state must be an object")
        return value
    except FileNotFoundError:
        return {}


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".recovery-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def status(root: Path | None = None) -> dict:
    """Safe for public health: no paths, tokens, command lines or raw exceptions."""
    try:
        state = read_json(Path(root or data_root()) / STATE_FILE)
    except (OSError, ValueError):
        return {"available": False, "status": "unreadable",
                "reason": "Helper recovery state could not be read.", "action": ACTION}
    fields = ("schema_version", "status", "last_exit_code", "restart_count",
              "last_start_at", "last_stop_at", "ready_at", "reason", "action")
    return {"available": bool(state), **{k: state.get(k) for k in fields}}


def request_stop(root: Path | None = None, reason: str = "quit") -> None:
    write_json((root or data_root()) / STOP_FILE, {"requested_at": stamp(), "reason": reason})


def stop_reason(root: Path) -> str | None:
    """The reason in a stop file, or "quit" for one that cannot be read."""
    try:
        reason = read_json(root / STOP_FILE).get("reason") if (root / STOP_FILE).exists() else None
    except (OSError, ValueError):
        return "quit"
    return reason if isinstance(reason, str) else "quit"


def login_session() -> str:
    """Stable across supervisor retries, different after a new OS login."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                              wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = wintypes.HANDLE()
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            # TOKEN_STATISTICS starts with TokenId then AuthenticationId (LUIDs).
            buffer = ctypes.create_string_buffer(128)
            needed = wintypes.DWORD()
            if not advapi.GetTokenInformation(handle, 10, buffer, len(buffer), ctypes.byref(needed)):
                raise ctypes.WinError(ctypes.get_last_error())
            logon = buffer.raw[8:16].hex()
            session_id = wintypes.DWORD()
            if not advapi.GetTokenInformation(handle, 12, ctypes.byref(session_id),
                                              ctypes.sizeof(session_id), ctypes.byref(needed)):
                raise ctypes.WinError(ctypes.get_last_error())
            return f"windows:{session_id.value}:{logon}"
        finally:
            kernel.CloseHandle(handle)
    if sys.platform == "darwin":
        result = subprocess.run(["/bin/launchctl", "print", f"gui/{os.getuid()}"],
                                capture_output=True, text=True, check=True, timeout=5)
        match = re.search(r"(?m)^\s*asid = (\d+)\s*$", result.stdout)
        if not match:
            raise OSError("Cannot identify the login session")
        boot = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"],
                              capture_output=True, text=True, check=True, timeout=5)
        return "macos:" + match[1] + ":" + boot.stdout.strip()
    return "posix:" + str(os.getsid(0))


@contextmanager
def admission(root: Path):
    """Kernel-owned lock, automatically released after a supervisor crash."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / "helper-supervisor.lock").open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
            if os.fstat(stream.fileno()).st_size == 0:
                stream.write(b"0")
                stream.flush()
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
        try:
            yield True
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def ready(url: str, run_id: str | None = None, pid: int | None = None) -> bool:
    try:
        # Never use an HTTP proxy for loopback readiness.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=0.5) as reply:
            body = json.loads(reply.read(32768))
            if reply.status != 200 or body.get("ok") is not True:
                return False
            if pid is None:  # A shortcut may open an already-running, unsupervised helper.
                return type(body.get("pid")) is int and "transcription_worker" in body
            return body.get("supervisor_run_id") == run_id and body.get("pid") == pid
    except (OSError, ValueError, AttributeError):
        return False


def request_dashboard(root: Path) -> bool:
    """Ask the resident Darwin helper to open its own dashboard window.

    Reads the token the running helper persisted; never creates or rotates it.
    """
    import uoink_install_isolation as isolation
    try:
        token = (root / "token.txt").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        token = ""
    if not token:
        return False
    request = urllib.request.Request(
        isolation.helper_url("/helper/dashboard"),
        data=b'{"settings": false}', method="POST",
        headers={"X-Uoink-Token": token, "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as reply:
            return reply.status == 200 and json.loads(reply.read(32768)).get("ok") is True
    except (OSError, ValueError, AttributeError):
        return False


def show_running_dashboard(root: Path) -> bool:
    if sys.platform.startswith("linux"):
        import uoink_install_isolation as isolation
        logging.getLogger(__name__).info("dashboard: %s", isolation.helper_url("/dashboard"))
        return True
    if sys.platform == "darwin":
        # The helper owns the window; a duplicate launch spawns nothing itself.
        if request_dashboard(root):
            return True
        import webbrowser
        import uoink_install_isolation as isolation
        return bool(webbrowser.open(isolation.helper_url("/dashboard")))
    import uoink_install_isolation as isolation
    subprocess.Popen([sys.executable, str(HERE / "uoink_dashboard.py"), *isolation.child_argv()],
                     creationflags=0x08000000 if os.name == "nt" else 0)
    return True


def request_dashboard_later(root: Path, opened_at: float | None = None,
                            session: str | None = None) -> None:
    # Keep the time of the user's open, not of a late handoff, so it coalesces.
    # time.monotonic is system-wide on Darwin and immune to clock corrections.
    requested = opened_at or time.monotonic()
    try:
        pending = read_json(root / DASHBOARD_REQUEST).get("requested_at")
    except (OSError, ValueError):
        pending = None
    if isinstance(pending, (int, float)) and pending > requested:
        return  # A newer open is already waiting.
    # The login session lets a supervisor starting in this same login keep it.
    write_json(root / DASHBOARD_REQUEST,
               {"requested_at": requested, **({"session": session} if session else {})})


def take_dashboard_request(root: Path, *, session: str | None = None) -> float | None:
    """Claim a pending open atomically and return when it was made.

    Stale requests never pop a window later.
    """
    claimed = root / f".{DASHBOARD_REQUEST}.{os.getpid()}.{uuid.uuid4().hex}"
    try:
        os.replace(root / DASHBOARD_REQUEST, claimed)
    except OSError:
        return None
    try:
        # Two callers can both rename the file on Windows. Whoever opened it first
        # still holds it, so the read is refused until that rename lands: then the
        # file is gone from here and theirs, or free to read and ours.
        deadline = time.monotonic() + CLAIM_WAIT
        while True:
            try:
                request = read_json(claimed)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.005)
        if session is not None and request.get("session") != session:
            return None
        requested = request.get("requested_at")
    except (OSError, ValueError):
        requested = None
    finally:
        with suppress(PermissionError):  # A held file must not lose the open or stop recovery.
            claimed.unlink(missing_ok=True)
    if isinstance(requested, (int, float)) and 0 <= time.monotonic() - requested < REQUEST_WINDOW:
        return float(requested)
    return None


def open_windows_app(root: Path, quiet: bool) -> int:
    """The shortcut process keeps the click, including while a cold helper starts."""
    import uoink_dashboard
    import uoink_install_isolation as isolation
    health = isolation.helper_url("/health")
    if ready(health):
        return uoink_dashboard.main()

    # The resident owns helper recovery. Keep the deferred open in this process
    # so another Windows login sharing the data directory cannot consume it.
    expires = time.monotonic() + REQUEST_WINDOW
    try:
        with admission(root) as free:
            start_resident = free  # Release admission before the child tries to take it.
        if start_resident:
            command = [sys.executable, "-B", "-s", str(HERE / "uoink_supervisor.py"), "--resident"]
            if quiet:
                command.append("--quiet")
            subprocess.Popen([*command, *isolation.child_argv()], cwd=HERE,
                             creationflags=0x08000000, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        session = login_session()
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("Dashboard startup failed: %s", exc)
        return uoink_dashboard.main()
    if uoink_dashboard.has_window_candidate():
        return uoink_dashboard.main()
    while time.monotonic() < expires:
        if ready(health):
            try:
                same_session = login_session() == session
            except OSError:
                return 0
            if same_session and time.monotonic() < expires:
                return uoink_dashboard.main()
            break
        time.sleep(0.25)
    return 0


def open_app(root: Path) -> int:
    """A Finder, Dock or Spotlight open of Uoink.app on Darwin.

    LaunchServices records this launched process as the app and turns a later open
    into a reopen Apple Event for it, which a process without AppKit never gets.
    So never stay resident here: ask a running helper for its dashboard, or start
    a detached resident supervisor, then exit. Every later open is a new launch.
    """
    import uoink_install_isolation as isolation
    opened_at = time.monotonic()
    with admission(root) as free:
        # A helper that outlived its supervisor still owns the window. Ask it
        # under admission so no resident can open a launch window meanwhile.
        if free and request_dashboard(root):
            return 0
    if not free:
        # The resident shows it now, or as soon as its helper is ready.
        request_dashboard_later(root, opened_at)
        return 0
    subprocess.Popen([sys.executable, "-B", "-s", str(Path(__file__).resolve()),
                      "--resident", "--show-dashboard", "--opened-at", repr(opened_at),
                      *isolation.child_argv()],
                     cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return 0


def notify_failure(state: dict) -> None:
    import _platform
    # This runs in the surviving supervisor, never in the dead helper/tray.
    _platform.show_toast("Uoink stopped after repeated failures", state["reason"] + " " + ACTION)


def capture_output(pipe, root: Path, tail: list) -> None:
    handler = RotatingFileHandler(root / "helper-output.log", maxBytes=1024 * 1024,
                                  backupCount=3, encoding="utf-8")
    try:
        # Fixed chunks bound memory even if a child prints no newlines. read1
        # returns what has arrived; read(4096) would hold short output until
        # 4 KiB accumulated or the helper exited.
        while chunk := pipe.read1(4096):
            tail[0] = (tail[0] + chunk)[-8192:]
            handler.emit(logging.LogRecord("helper", logging.INFO, "", 0,
                                          chunk.decode("utf-8", errors="replace"), (), None))
    finally:
        pipe.close()
        handler.close()


class Supervisor:
    def __init__(self, root: Path, command: list[str], url: str, *, session: str,
                 startup: bool = False, first_args=(), on_ready=None, readiness_timeout: float = 120,
                 poll: float = 0.5, backoff=BACKOFF, window: float = WINDOW,
                 probe=ready, notify=notify_failure, clock=time.time, sleep=time.sleep):
        self.root, self.command, self.url = root, command, url
        self.session, self.startup = session, startup
        # Extra arguments for the first helper start only, never for restarts.
        self.first_args = list(first_args)
        self.on_ready, self.owned = on_ready, False
        self.readiness_timeout, self.poll = readiness_timeout, poll
        self.backoff, self.window = backoff, window
        self.probe, self.notify, self.clock, self.sleep = probe, notify, clock, sleep
        self.state = {}

    def save(self, **changes):
        self.state.update(changes)
        write_json(self.root / STATE_FILE, self.state)

    def stopped(self):
        return (self.root / STOP_FILE).exists()

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.stopped():
                return False
            self.sleep(max(0, min(self.poll, deadline - time.monotonic())))
        return not self.stopped()

    def run(self) -> int:
        with admission(self.root) as owned:
            if not owned:
                return 0
            self.owned = True
            try:
                old = read_json(self.root / STATE_FILE)
            except ValueError:
                old = {}
            if sys.platform == "win32" and self.session.startswith("windows:"):
                # 3.18.0 saved only the authentication LUID. It still identifies
                # this logon for Quit and crash history. Opens require the full tag.
                previous_tag = "windows:" + self.session.rsplit(":", 1)[-1]
                if old.get("session") == previous_tag:
                    old["session"] = self.session
            fresh = not self.startup or old.get("session") != self.session
            # Setup stops the helper only to replace its files. That stop is not
            # a user's Quit, so it never holds back a later login start.
            if fresh or stop_reason(self.root) == UPGRADE_STOP:
                (self.root / STOP_FILE).unlink(missing_ok=True)
            if old.get("session") != self.session:
                # Open times are per boot; a new login never honors older ones.
                # A click from this login that lost the lock to this supervisor
                # a moment ago is tagged with it and kept.
                try:
                    pending_session = read_json(self.root / DASHBOARD_REQUEST).get("session")
                except (OSError, ValueError):
                    pending_session = None
                if pending_session != self.session:
                    (self.root / DASHBOARD_REQUEST).unlink(missing_ok=True)
            self.state = {"schema_version": 1, "status": "starting", "last_exit_code": None,
                          "restart_count": 0, "last_start_at": None, "last_stop_at": None,
                          "ready_at": None, "reason": "Starting helper.", "action": "",
                          **old, "session": self.session, "supervisor_pid": os.getpid()}
            if fresh:
                self.state.update(restart_times=[], restart_count=0)
            if self.stopped() or (not fresh and old.get("status") == "crash_loop"):
                return 0
            if sys.platform == "darwin":
                import _platform
                observation = _platform.darwin_observe(os.getpid(), with_executable=True)
                if observation.status != "alive" or observation.created_ms is None:
                    raise OSError("Cannot identify the supervisor process")
                write_json(self.root / "supervisor-identity.json", {
                    "pid": os.getpid(), "created_ms": observation.created_ms,
                    "executable": observation.executable, "script": str(Path(__file__).resolve())})
            try:
                return self.loop()
            except Exception:
                self.save(status="supervisor_error", reason="Helper supervision failed.", action=ACTION)
                self.notify(self.state)
                return 0  # No unbounded outer OS retry loop.

    def loop(self) -> int:
        first = True
        while not self.stopped():
            run_id = uuid.uuid4().hex
            command = self.command + self.first_args if first else self.command
            shown = first and "--show-dashboard" in self.first_args
            first = False
            self.save(status="starting", last_start_at=stamp(), ready_at=None,
                      supervisor_run_id=run_id, helper_pid=None,
                      reason="Waiting for helper readiness.", action="")
            env = dict(os.environ, UOINK_SUPERVISOR_RUN_ID=run_id, PYTHONUNBUFFERED="1")
            child = None
            reader = None
            is_ready = False
            reason = "Helper could not be started. Check the installed Python files."
            code = None
            tail = [b""]
            try:
                child = subprocess.Popen(command, cwd=HERE, env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         creationflags=0x08000000 if os.name == "nt" else 0)
                reader = threading.Thread(target=capture_output, args=(child.stdout, self.root, tail), daemon=True)
                reader.start()
                self.save(helper_pid=child.pid)
                deadline = time.monotonic() + self.readiness_timeout
                successes = 0
                is_ready = False
                while child.poll() is None:
                    # A Quit is written before the helper shuts down. Allow it
                    # to finish gracefully; do not kill a slow job on health timeouts.
                    if self.stopped():
                        try:
                            child.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            child.terminate()
                        break
                    if not is_ready:
                        successes = successes + 1 if self.probe(self.url, run_id, child.pid) else 0
                        if successes >= 2:
                            is_ready = True
                            self.save(status="running", ready_at=stamp(), reason="Helper is ready.")
                            if self.on_ready is not None:
                                self.on_ready(shown)
                        elif time.monotonic() >= deadline:
                            reason = "Helper did not become ready before the startup deadline. Check for a port conflict or startup error."
                            child.terminate()
                            break
                    elif self.on_ready is not None:
                        self.on_ready(False)
                    self.sleep(self.poll)
                code = child.wait(timeout=10)
                if not reason.startswith("Helper did not"):
                    reason = f"Helper exited with code {code}. Check for a startup error or port conflict."
            except (OSError, subprocess.TimeoutExpired):
                pass
            finally:
                if child is not None and child.poll() is None:
                    child.kill()
                    code = child.wait(timeout=10)
                if reader is not None:
                    reader.join(timeout=2)
            bind_failure = code != 0 and re.search(
                rb"failed[- ]to[- ]bind|address already in use|WinError 10048", tail[0], re.IGNORECASE)
            already_running = code == 0 and re.search(
                rb"Uoink server already running", tail[0], re.IGNORECASE)
            self.save(last_exit_code=code, last_stop_at=stamp(), helper_pid=None, reason=reason)
            if not self.stopped() and (bind_failure or already_running):
                reason = ("Another Uoink helper is already running on the local port."
                          if already_running else "Helper could not bind its local port. Another helper or app is using it.")
                self.save(status="stopped", reason=reason,
                          action="Use the running Uoink helper, or close the app holding the port and open Uoink again.")
                return 0
            if self.stopped() or code == 0:
                self.save(status="stopped", reason="Helper was stopped. Open Uoink to start it again.", action="")
                return 0
            now = self.clock()
            times = [t for t in self.state.get("restart_times", []) if 0 <= now - t < self.window]
            if len(times) >= len(self.backoff):
                self.save(status="crash_loop", restart_count=len(times), restart_times=times,
                          reason=reason + f" Recovery stopped after {len(times)} restarts in ten minutes.", action=ACTION)
                self.notify(self.state)
                return 0
            delay = self.backoff[len(times)]
            if shown and not is_ready and self.on_ready is not None:
                # The launch flag's start died before its window could open.
                # Restarts never repeat the flag; the restarted helper's first
                # ready tick answers the user's open instead.
                request_dashboard_later(self.root, session=self.session)
            self.save(status="backoff", reason=reason + f" Retrying in {delay} seconds.", action="")
            if not self.wait(delay):
                break
            times.append(self.clock())
            self.save(restart_times=times, restart_count=len(times))
        self.save(status="stopped", reason="Helper was stopped. Open Uoink to start it again.", action="")
        return 0


def main(argv=None) -> int:
    import uoink_install_isolation as isolation
    isolation.apply_from_process()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--startup", action="store_true")
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--show-dashboard", action="store_true")
    # A silent install starts the helper with no splash window and no toast.
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--resident", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--opened-at", type=float, help=argparse.SUPPRESS)
    args = parser.parse_args(isolation.strip_cli(sys.argv[1:] if argv is None else argv))
    # When the user asked, so a helper that became ready meanwhile absorbs it.
    opened_at = time.monotonic()
    if args.stop:
        request_stop()
        return 0
    command = [sys.executable, "-B", "-s", str(HERE / "server.py")]
    if args.quiet:
        # Every start, so a crash restart cannot pop the splash either.
        command.append("--quiet")
    first_args = []
    if args.show_dashboard:
        # A restart after a crash must not pop the dashboard again (Darwin
        # since 3.11.2, Windows since 3.18.0, which passed it on every start).
        first_args.append("--show-dashboard")
    root = data_root()
    on_ready = None
    if sys.platform == "darwin" and args.show_dashboard and not args.resident:
        return open_app(root)
    if sys.platform == "win32" and args.show_dashboard and not args.resident:
        return open_windows_app(root, args.quiet)
    if sys.platform in ("darwin", "win32"):
        # Answer queued Darwin opens and same-session Windows recovery opens. A quiet
        # (silent upgrade) start never answers an open made before it began:
        # that one was meant for a supervisor that has since exited.
        shown_at = [opened_at if args.quiet else 0.0]

        def on_ready(shown):
            # Runs every poll while the helper is ready. Opens made before the
            # launch flag's window appeared are already answered by it.
            if shown:
                shown_at[0] = time.monotonic()
            requested = take_dashboard_request(root, session=session if sys.platform == "win32" else None)
            if requested is not None and requested > shown_at[0]:
                threading.Thread(target=show_running_dashboard, args=(root,), daemon=True).start()
    try:
        session = login_session()
        supervisor = Supervisor(root, command, isolation.helper_url("/health"),
                                session=session, startup=args.startup,
                                first_args=first_args, on_ready=on_ready)
        result = supervisor.run()
        # A user open holds admission briefly while it asks an orphaned helper.
        # Only login startup retries: a resident must never outlast a Quit.
        for _ in range(25 if sys.platform == "darwin" and args.startup else 0):
            if supervisor.owned:
                break
            time.sleep(0.2)
            result = supervisor.run()
    except (OSError, ValueError, subprocess.SubprocessError):
        failure = {"status": "supervisor_error", "reason": "Helper recovery could not start. Check access to the Uoink data folder.",
                   "action": ACTION}
        try:
            write_json(root / STATE_FILE, {"schema_version": 1, **failure})
        finally:
            notify_failure(failure)
        return 0
    if sys.platform == "darwin":
        if args.show_dashboard and not supervisor.owned:
            # Another supervisor won admission; it consumes the request.
            request_dashboard_later(root, args.opened_at)
    elif sys.platform != "win32" and args.show_dashboard and status(root).get("status") == "running":
        show_running_dashboard(root)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
