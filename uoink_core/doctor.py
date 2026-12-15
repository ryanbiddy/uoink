"""Offline checks for the calling process. Never start the helper or load a model."""
from __future__ import annotations

from concurrent.futures import Future
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import _platform
import uoink_install_isolation as isolation
from uoink_core import storage

_APP = Path(__file__).parent.parent
_PLATFORM = sys.platform
_BUSY = set()
_LOCK = threading.Lock()


def _row(key, label, status, message, fix=""):
    return dict(id=key, label=label, status=status, message=message, fix=fix)


class _Checks:
    """A blocked volume must not hold up CLI exit or accumulate dashboard threads."""

    def __init__(self, timeout, total):
        self.end = time.monotonic() + total
        self.timeout = timeout
        self.rows = []
        self.scope = None

    def start(self, key, label, fix, probe, *, timeout=None):
        duration = self.timeout if timeout is None else timeout
        deadline = min(self.end, time.monotonic() + duration)
        pending = Future()
        identity = (self.scope, key)

        def work():
            try:
                if time.monotonic() >= deadline:
                    raise TimeoutError
                value = probe(deadline)
                if time.monotonic() >= deadline:
                    raise TimeoutError
            except BaseException as exc:
                with _LOCK:
                    _BUSY.discard(identity)
                pending.set_exception(exc)
            else:
                with _LOCK:
                    _BUSY.discard(identity)
                pending.set_result(value)

        def collect():
            try:
                return pending.result(timeout=max(0, deadline - time.monotonic()))
            except (TimeoutError, subprocess.TimeoutExpired):
                message = f"{label} timed out."
            except (Exception, SystemExit):
                # Do not forward paths, child output, settings or exception text.
                message = f"Could not check {label.lower()}."
            self.rows.append(_row(key, label, "error", message, fix))
            return None

        if time.monotonic() >= deadline:
            self.rows.append(_row(key, label, "error", "The doctor reached its time limit.", fix))
            return lambda: None
        with _LOCK:
            if identity in _BUSY:
                pending.set_exception(TimeoutError())
            else:
                _BUSY.add(identity)
                try:
                    threading.Thread(target=work, daemon=True, name="doctor-" + key).start()
                except RuntimeError as exc:
                    _BUSY.discard(identity)
                    pending.set_exception(exc)
        return collect


def _binding():
    return isolation.current_binding() or isolation.resolve_from_process([])


def _invoke(argv, deadline):
    # Keep user config, secrets, FFREPORT and Python startup hooks out of probes.
    keys = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
            "LOCALAPPDATA", "APPDATA", "PYTHONUSERBASE", "PYTHONNOUSERSITE")
    env = {k: os.environ[k] for k in keys if k in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", HF_HUB_OFFLINE="1")
    if argv[0] == sys.executable:
        env.update(isolation.child_environ(_binding()))
        env.update(UOINK_USAGE_SHARING="0", UOINK_DISABLE_AVAILABILITY_CHECK="1")
    if time.monotonic() >= deadline:
        raise TimeoutError
    proc = subprocess.Popen(argv, cwd=_APP, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        output, _ = proc.communicate(timeout=max(0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=1)
        raise
    if proc.returncode:
        raise ValueError
    return output


def _profile(server):
    binding = _binding()
    root = binding.profile if binding else _platform.user_data_dir()
    if binding and (not root.is_dir() or root.resolve() != root or binding.port == isolation.PRODUCTION_PORT):
        raise ValueError
    if server is not None:
        if Path(server.DATA_ROOT) != root or server.PORT != (binding.port if binding else isolation.PRODUCTION_PORT):
            raise ValueError
        if binding and Path(server.DESKTOP_ROOT) != binding.output_dir:
            raise ValueError
    return binding, root


def _cli(binding, server, deadline):
    version = (_APP / "VERSION").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}", version):
        raise ValueError
    try:
        from helper._version import __version__
    except ImportError:
        __version__ = version
    if version != __version__ or version != getattr(server, "VERSION", version):
        raise ValueError
    script = _APP / "uoink_cli.py"
    args = [sys.executable, "-B", str(script), *isolation.child_argv(binding), "--help"]
    # argparse localizes the text before the program name.
    if not re.search(rb"\buoink\b", _invoke(args, deadline)):
        raise ValueError
    return version


def _python_location():
    executable = Path(sys.executable)
    if executable.is_relative_to(_APP / "Python") or executable.is_relative_to(_APP / "python"):
        return "bundled interpreter"
    if sys.prefix != sys.base_prefix:
        return "virtual environment interpreter"
    return "external interpreter"


def _interactive():
    try:
        return bool(sys.stdin and sys.stdin.isatty())
    except (ValueError, OSError):
        return False


_LAUNCH_FIX = ("Choose Install the uoink command in the Uoink menu bar. "
               "For scheduled jobs use the full path to Uoink.app/Contents/Helpers/uoink.")


def _launcher():
    contents = _platform.mac_bundle_contents()
    if contents is None:
        return None
    path = contents / "Helpers" / "uoink"
    if path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError
    return path


def _path_check():
    command = shutil.which("uoink")
    if not command:
        return _row("path", "PATH", "warning", "This process can't find uoink on PATH.", _LAUNCH_FIX)
    contents = _platform.mac_bundle_contents()
    expected = contents / "Helpers" / "uoink" if contents else _APP / "uoink"
    if Path(command).resolve() != expected.resolve():
        return _row("path", "PATH", "warning", "PATH points to a different command.", _LAUNCH_FIX)
    return _row("path", "PATH", "ok", "PATH points to this copy of Uoink.")


def _media(name):
    binary = _platform.media_binary(name)
    if os.path.isabs(binary):
        return binary
    bundled = _APP / "bin" / (name + (".exe" if os.name == "nt" else ""))
    if bundled.is_file():
        return str(bundled)
    # Do not let Windows search the working directory or start a batch script.
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        path = Path(directory) / bundled.name
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise FileNotFoundError


def _tool(name, deadline):
    if name == "yt-dlp":
        cmd = [sys.executable, "-B", "-P", "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs", "--version"]
        prefix = b""
    else:
        cmd = [_media(name), "-version"]
        prefix = name.encode() + b" version "
    # Ignore build paths, distributor names and trailing diagnostics.
    raw = _invoke(cmd, deadline)
    match = re.match(prefix + rb"[nN]?([0-9]{1,5}(?:\.[0-9]{1,5}){0,3})(?=[\s+-]|$)", raw)
    if not match:
        raise ValueError
    return match[1].decode("ascii")


def _json(root, name, limit=32768):
    try:
        raw = storage.read_checked_bytes(root, root / name, limit=limit)
    except FileNotFoundError:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError
    return data


def _consent(settings):
    fix = "Open Settings > Research network sources. Choose where Uoink may send search words."
    if settings is None:
        return [_row("research", "Research", "unknown", "Could not read the saved permissions.", fix)]
    names = {"youtube": "YouTube", "podcast": "Podcasts", "hn": "HN", "hackertube": "HackerTube"}
    allowed = settings.get("research_network_sources", [])
    sources = [name for kind, name in names.items() if isinstance(allowed, list) and kind in allowed]
    research = "Search can use " + ", ".join(sources) + "." if sources else "Online search is off."
    enrich = settings.get("fxtwitter_enrichment_enabled") is True
    threads = enrich and settings.get("fxtwitter_thread_lookup") is True
    agent = settings.get("scrapecreators_agent_calls_enabled") is True
    enabled = settings.get("scrapecreators_enabled") is True
    sharing = settings.get("usage_sharing") is True and os.getenv("UOINK_USAGE_SHARING", "").strip() != "0"

    def on(flag):
        return "on" if flag else "off"

    return [
        _row("research", "Research", "ok", research, fix),
        _row("usage", "Anonymous usage counts", "ok", f"Sharing is {on(sharing)} in this process.",
             "Review usage sharing in Settings."),
        _row("x_threads", "X threads", "ok", f"FxTwitter is {on(enrich)}. Thread lookup is {on(threads)}.",
             "For later posts, review both FxTwitter switches in Settings."),
        _row("scrapecreators", "ScrapeCreators", "ok",
             f"Service {on(enabled)}. Agent calls {on(enabled and agent)}.",
             "Review access and credit limits in Settings > Connected services."),
        _row("asr", "Local transcription", "ok",
             f"Fallback for missing captions is {on(settings.get('asr_fallback_enabled', True))}.",
             "Review transcription in Settings. This check doesn't load a model."),
    ]


def _agent_saves(settings):
    from capture_queue import requested_detail

    detail = requested_detail(SimpleNamespace(_read_settings=lambda: settings), None)
    if detail not in ("light", "full", "captions"):
        raise ValueError
    public = (settings.get("page_capture_sites", "public") == "public"
              and settings.get("agent_page_capture") in ("public", "same"))
    sites = "public" if public else "listed"
    return _row("agent_saves", "Agent saves", "ok",
                f"Default video detail is {detail}. Page settings select {sites} sites. Blocked sites stay blocked.",
                "Check agent_default_detail and agent_page_capture in settings.json.")


def _output(root, binding, server, settings, deadline):
    if binding:
        path, source = binding.output_dir, "isolated profile"
        storage.checked_path(root, path)
    elif server is not None:
        path, source = Path(server.DESKTOP_ROOT), "running helper"
    else:
        override = (os.getenv("UOINK_OUTPUT_DIR") or os.getenv("YOINK_OUTPUT_DIR") or "").strip()
        if not override and settings is None:
            raise ValueError
        chosen = override or (settings.get("output_dir") or "").strip()
        if chosen:
            path = storage.request_path(Path(chosen).expanduser())
            source = "environment" if override else "Settings"
        else:
            desktop = _platform.desktop_dir()
            path, source = desktop / "Uoink", "Desktop"
            if _PLATFORM.startswith("linux") and not desktop.is_dir():
                path, source = root / "output", "data folder"
            elif not path.exists() and (desktop / "Yoink").exists():
                path, source = desktop / "Yoink", "legacy Desktop"
    if time.monotonic() >= deadline:
        raise TimeoutError
    return path, source, storage._is_writable_dir(path)


def _library(root):
    import index
    import library_lookup

    path = storage.checked_path(root, root / "index.db")
    if not path.exists():
        return None
    for suffix in ("-wal", "-shm", "-journal"):
        storage.checked_path(root, root / ("index.db" + suffix))
    select = library_lookup._lookup_rows
    latest = index.latest_schema_version()
    version = select(path, "SELECT MAX(version) FROM schema_version", ())[0][0]
    if not latest or version != latest:
        raise ValueError
    rows = select(path, "SELECT corpus_path FROM yoinks WHERE deleted_at IS NULL AND "
                  "corpus_path IS NOT NULL AND corpus_path != '' LIMIT 501", ())
    return [row[0] for row in rows]


def _integrity(paths, output, root, deadline):
    # Index rows can be stale or untrusted. Never follow them out of the library.
    if not paths:
        return _row("integrity", "Saved files", "skipped", "No indexed files to check.",
                    "Run doctor again after saving a file.")
    missing = outside = 0
    for value in paths[:500]:
        if time.monotonic() >= deadline:
            raise TimeoutError
        path = Path(value)
        if path.is_relative_to(output):
            base = output
        elif path.is_relative_to(root / "Podcasts"):
            base = root
        else:
            outside += 1
            continue
        if not storage.checked_path(base, path).is_file():
            missing += 1
    count = min(len(paths), 500)
    if missing or outside:
        return _row("integrity", "Saved files", "error",
                    f"{missing} of {count} files missing. {outside} paths outside the active folders.",
                    "Check the drive and output folder. Reconnect the original library before saving.")
    if len(paths) > count:
        return _row("integrity", "Saved files", "warning", f"Checked the first {count} files only.",
                    "Run uoink serve doctor for a full path check.")
    return _row("integrity", "Saved files", "ok", f"Found all {count} indexed files.")


_HELPER_FIX = "Open Uoink for background work. Local commands can run without the helper."


def _helper(root, binding, server):
    if server is not None:
        return _row("helper", "Helper", "ok", "This check is running inside the helper.")
    if binding:
        identity = _json(root, isolation.IDENTITY_FILENAME)
        if identity:
            if (identity.get("mode") != isolation.ISOLATION_MODE or identity.get("port") != binding.port
                    or identity.get("host") != binding.host or identity.get("profile") != str(root)
                    or Path(identity.get("script", "")) != _APP / "server.py"):
                raise ValueError
            status = isolation._identity_liveness(identity)
            if status == "unknown":
                raise ValueError
            running = status == "alive"
        else:
            running = False
    else:
        import uoink_agent_runtime
        running = uoink_agent_runtime.helper_running(SimpleNamespace(HERE=_APP, DATA_ROOT=root, _platform=_platform))
    if running:
        return _row("helper", "Helper", "ok", "Found a matching local helper process.")
    return _row("helper", "Helper", "warning", "No matching helper process found.", _HELPER_FIX)


def _heartbeat(server):
    fix = "Run the check from the dashboard to inspect the helper's scheduler."
    if server is None:
        return _row("heartbeat", "Scheduler", "skipped", "The CLI doesn't contact the helper.", fix)
    state = server._heartbeat_payload()["freshness"]["state"]
    if state == "fresh":
        return _row("heartbeat", "Scheduler", "ok", "The helper completed a recent check.")
    if state == "stale":
        return _row("heartbeat", "Scheduler", "error", "The helper's scheduled checks are overdue.",
                    "Check Activity and server.log before restarting Uoink.")
    return _row("heartbeat", "Scheduler", "unknown", "No completed check yet.", "Check again after the first poll.")


def _recovery(root):
    state = _json(root, "helper-recovery.json")
    if state.get("status") in ("crash_loop", "supervisor_error", "unreadable"):
        return _row("recovery", "Helper recovery", "error", "The last helper recovery failed.",
                    "Check helper-output.log and server.log before reopening Uoink.")
    if not state:
        return _row("recovery", "Helper recovery", "skipped", "No recovery record.", _HELPER_FIX)
    if state.get("status") == "backoff":
        return _row("recovery", "Helper recovery", "warning", "The helper last reported a restart delay.",
                    "Wait for the next restart and check the helper log if it stops again.")
    if state.get("status") not in ("starting", "stopped", "running"):
        return _row("recovery", "Helper recovery", "unknown", "Unrecognized recovery record.",
                    "Check helper-output.log for the latest restart.")
    return _row("recovery", "Helper recovery", "ok", "No crash loop recorded.")


def _cooldown(root, settings):
    from capture_queue import YoutubePacer

    gap = (settings or {}).get("youtube_pace_seconds", 60)
    gap = min(900, max(0, gap)) if type(gap) is int else 60
    pacer = YoutubePacer(root, gap)
    raw = _json(root, pacer.path.name, 16384)
    if raw:
        # The queue deliberately treats a discarded snapshot as an empty one.
        # Doctor must distinguish that case from an observed zero delay.
        with pacer.state() as state:
            if not state:
                return _row("cooldown", "YouTube", "unknown", "The queue ignored a pacing record.",
                            "Check the system clock and queue before retrying.")
    status = pacer.status()
    wait = max(0, math.ceil(status["next_allowed_at"] - pacer.clock()))
    reason = {"bot_check": "bot check", "rate_limited": "rate limit"}.get(status["reason"])
    if wait:
        return _row("cooldown", "YouTube", "warning", f"Waiting {wait} seconds for {reason or 'pacing'}.",
                    "Let the queue wait. Starting another job won't shorten the delay.")
    return _row("cooldown", "YouTube", "ok", f"No active delay. Request gap {status['gap_seconds']} seconds.")


def run(server=None, *, timeout=None, total_timeout=None):
    """Check a CLI or an existing dashboard process, without importing server."""
    # Background launchd jobs can take over seven seconds to import yt-dlp.
    # This includes the login helper that runs Setup checks. Only the two
    # Python children need extra time. Keep explicit and filesystem limits.
    detached = _PLATFORM == "darwin" and not _interactive()
    python_timeout = 15.0 if detached and timeout is None else None
    if total_timeout is None:
        total_timeout = 20.0 if python_timeout is not None else 8.0
    checks = _Checks(3.0 if timeout is None else timeout, total_timeout)
    rows = checks.rows
    version = None
    isolated = bool(isolation.current_binding() or os.environ.get(isolation.ENV_PROFILE))

    def report():
        ok = not any(row["status"] == "error" for row in rows)
        result = dict(ok=ok, version=version, platform=_PLATFORM, isolated=isolated, checks=rows)
        if not ok:
            result.update(code="doctor_failed", error="Uoink couldn't complete all required checks.")
        return result

    context = checks.start("isolation", "Profile", "Check the profile folder and isolated port.",
                           lambda _: _profile(server))()
    if not context:
        return report()
    binding, root = context
    isolated = binding is not None
    checks.scope = root
    rows.append(_row("isolation", "Profile", "ok", f"Isolated profile on port {binding.port}."
                     if binding else "Using the standard profile."))

    cli = checks.start("cli", "CLI", "Check the Python executable, uoink_cli.py and VERSION in the same install.",
                       lambda end: _cli(binding, server, end), timeout=python_timeout)
    settings = checks.start("settings", "Settings", "Check settings.json in the active profile.",
                            lambda _: _json(root, "settings.json", 1024 * 1024))()
    if settings is not None:
        rows.append(_row("settings", "Settings", "ok", "Read saved settings." if settings else "Using defaults."))
    rows.extend(_consent(settings))
    key = bool(os.environ.get("UOINK_YOUTUBE_API_KEY", "").strip())
    rows.append(_row("youtube_api", "YouTube Data API", "ok",
                     "Optional key present. Not tested." if key else "No optional key in this process.",
                     "For API metadata, set UOINK_YOUTUBE_API_KEY in the process that runs the job."))
    rows.append(_row("credentials", "Saved keys", "skipped", "Setup checks don’t open the credential store.",
                     "Check saved key status in Settings > Connected services."))

    output_fix = "Check the drive, free space and folder permissions. Choose an existing folder in Settings."
    output = checks.start("output", "Output folder", output_fix, lambda end: _output(root, binding, server, settings, end))
    library = checks.start("library", "Library index", "Check the index and app version. Open Uoink to finish updates.",
                           lambda _: _library(root))
    pending = [
        checks.start("helper", "Helper identity", "Check that the helper and CLI use the same install and profile.",
                     lambda _: _helper(root, binding, server)),
        checks.start("heartbeat", "Scheduler", "Check the helper log.", lambda _: _heartbeat(server)),
        checks.start("recovery", "Helper recovery", "Check the helper recovery record.", lambda _: _recovery(root)),
        checks.start("cooldown", "YouTube pacing", "Check the system clock and queue.",
                     lambda _: _cooldown(root, settings)),
    ]
    if settings is not None:
        pending.append(checks.start("agent_saves", "Agent saves", "Check the saved capture settings.",
                                    lambda _: _agent_saves(settings)))
    if _PLATFORM == "darwin":
        mode = "Terminal attached." if _interactive() else "No terminal attached. This process may be detached."
        rows.append(_row("launchd", "Mac scheduled jobs", "unknown", mode + " launchd access is unverified.",
                         "Run doctor from the same job with the full launcher path. Check Privacy & Security > "
                         "Files and Folders for the app running it. Terminal permissions may differ."))
        launcher = checks.start("launcher", "Mac launcher", _LAUNCH_FIX, lambda _: _launcher())
        pending.append(checks.start("path", "PATH", _LAUNCH_FIX, lambda _: _path_check()))
        path = launcher()
        if path:
            rows.append(_row("launcher", "Mac launcher", "ok", "Contents/Helpers/uoink is executable."))
        elif not any(r["id"] == "launcher" for r in rows):
            rows.append(_row("launcher", "Mac launcher", "skipped", "This Python is outside a Mac app.", _LAUNCH_FIX))

    tools = []
    for name in ("yt-dlp", "ffmpeg", "ffprobe"):
        fix = ("Check that yt-dlp is installed for this Python." if name == "yt-dlp"
               else f"Check the bundled {name} or the version on this process's PATH.")
        tools.append((name, checks.start(name.replace("-", "_"), name, fix, lambda end, n=name: _tool(n, end),
                                         timeout=python_timeout if name == "yt-dlp" else None)))

    version = cli()
    if version:
        runtime = ".".join(map(str, sys.version_info[:3]))
        rows.append(_row("cli", "CLI", "ok",
                         f"Uoink {version}. Python {runtime} ({_python_location()}) ran uoink_cli.py --help."))
    target = output()
    if target:
        path, source, writable = target
        rows.append(_row("output", "Output folder", "ok" if writable else "error",
                         f"Writable by this process ({source})." if writable else
                         f"This process couldn't write to the selected folder ({source}).", "" if writable else output_fix))
    paths = library()
    if paths is not None:
        rows.append(_row("library", "Library index", "ok", "The current index opened read-only."))
    elif not any(r["id"] == "library" for r in rows):
        rows.append(_row("library", "Library index", "skipped", "No index yet.", "Open Uoink to create the library."))
    if paths is not None and target:
        pending.append(checks.start("integrity", "Saved files", output_fix,
                                    lambda end: _integrity(paths, target[0], root, end)))
    else:
        rows.append(_row("integrity", "Saved files", "skipped", "The index or output folder was unavailable.",
                         "Check the library and output folder first."))
    for collect in pending:
        row = collect()
        if row:
            rows.append(row)
    for name, collect in tools:
        number = collect()
        if number:
            rows.append(_row(name.replace("-", "_"), name, "ok", f"Version {number}."))
    return report()


def format_text(payload):
    lines = ["Uoink doctor"]
    if not payload["ok"]:
        lines.append("Check the errors below.")
    for check in payload["checks"]:
        lines.append(f"[{check['status']}] {check['label']} - {check['message']}")
        if check["fix"]:
            lines.append("  " + check["fix"])
    return "\n".join(lines)


def exit_code(payload):
    return 0 if payload["ok"] else 1
