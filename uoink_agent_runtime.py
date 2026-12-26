"""Shared agent dispatch and resident-helper identity check.

Semantic search uses the resident helper after its process identity is checked.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import _platform
import uoink_install_isolation as isolation
import uoink_mcp_tools as registry


# Commands have no fixed budget. A slow answer is better than none.
COMMAND_SEARCH_SECONDS = 30.0
LATE_HELPER = ("Uoink took too long to run semantic search, so these are keyword results. "
               "Try again when this computer is less busy.")


def helper_running(backend) -> bool:
    """Read process identity only; never probe an HTTP port."""
    binding = isolation.current_binding()
    if binding is not None:
        return isolation.owned_process_status(binding) == "alive"
    if sys.platform == "darwin":
        # macOS keeps the helper's identity record in the data dir, not beside
        # the (read-only) app files; see _platform.darwin_helper_running.
        return backend._platform.darwin_helper_running(backend.HERE, backend.DATA_ROOT)
    try:
        pid_path = (_platform.app_state_path(backend.HERE, backend.DATA_ROOT, "server.pid")
                    if sys.platform.startswith("linux") else backend.HERE / "server.pid")
        pid = int(pid_path.read_text(encoding="utf-8").strip())
        if pid <= 0 or pid == os.getpid():
            return False
        image = isolation._process_executable(pid)
        own_image = isolation.current_process_executable()
        if not image or not own_image:
            return False
        allowed_images = {Path(own_image).resolve()}
        if os.name == "nt":
            allowed_images.add(Path(own_image).with_name("pythonw.exe").resolve())
            allowed_images.add(Path(own_image).with_name("python.exe").resolve())
        if Path(image).resolve() not in allowed_images:
            return False
        if os.name == "nt":
            handle, _ = isolation._windows_open_process(
                pid, isolation._PROCESS_QUERY_LIMITED_INFORMATION)
            if not handle:
                return False
            try:
                created_ms = isolation._windows_process_created_ms(handle)
            finally:
                isolation._windows_close_handle(handle)
        else:
            created_ms = isolation._posix_process_created_ms(pid)
        if created_ms is None or created_ms > pid_path.stat().st_mtime_ns // 1_000_000:
            return False
        return isolation._pid_liveness(pid, created_ms) == "alive"
    except (OSError, ValueError, UnicodeError):
        return False


def dispatch_search(name, arguments, backend, local, *, running=None):
    """Keep the model in the resident helper, including for stdio clients."""
    if name not in ("search_library", "search_uoinks", "search_clips"):
        return local()
    args = arguments if isinstance(arguments, dict) else {}
    if args.get("mode", "auto") not in ("auto", "semantic", "hybrid"):
        return local()
    from uoink_core.local_search import LocalSearch
    settings = LocalSearch.settings_at(backend.DATA_ROOT)
    if settings.get("enabled") is not True:
        return local()

    def keyword(reason):
        result = local()
        if result.get("ok") is True:
            result.update(search_mode="keyword", requested_mode=args.get("mode", "auto"),
                          fallback_reason=reason)
        return result

    def stand_in(reason):
        """Search here instead of in the helper, or return None if that isn't possible."""
        # An MCP search_library request has two seconds in all, too few for a second
        # search. It keeps asking the helper, and reports a deadline when that is late.
        from library_resources import current_transport_scope
        if current_transport_scope() is not None:
            return None
        with registry.existing_library_only():
            try:
                # Open it instead of checking for it. The file can move after a check,
                # and this open is read-only, so it can't create an empty library.
                backend._get_existing_index()
            except (OSError, sqlite3.Error):
                return None
            return keyword(reason)

    def late(error):
        # The helper counts a search when it starts. One it never got to start
        # goes uncounted, which is better than counting the others twice.
        try:
            with registry.uoink_usage.search_already_counted():
                result = stand_in(LATE_HELPER)
        except Exception:
            result = None
        return result if result is not None and result.get("ok") is True else error

    if settings.get("paused") is True:
        # The helper would run this same keyword search.
        result = stand_in("Semantic search is paused. Resume it in Settings.")
        if result is not None:
            return result
    too_late = None
    try:
        if running() if running is not None else helper_running(backend):
            # The HTTP transport wraps the registry result. Allow the tool's
            # two-second deadline plus a small local transport margin.
            # 3.20 rejects unknown fields, even when the option is off.
            request = args
            if args.get("skip_sponsors") is False:
                request = {k: v for k, v in args.items() if k != "skip_sponsors"}
            envelope = backend._call_http_registry_tool(name, request, timeout=2.5)
            result = envelope.get("result") if envelope.get("ok") is True else None
            for response in (result, envelope):
                if (isinstance(response, dict) and isinstance(response.get("error"), dict)
                        and response["error"].get("code") == "deadline_exceeded"):
                    too_late = response
                    break
            if (too_late is None and isinstance(result, dict) and result.get("ok") is True
                    and (not args.get("skip_sponsors") or result.get("skip_sponsors") is True)
                    and result.get("search_mode") in ("keyword", "semantic", "hybrid")):
                # A 3.20 helper has no completeness fields. Preserve the ranked
                # hits and say what is unknown, without reading the index again.
                field = "hits" if name == "search_library" else "results"
                rows = result.get(field)
                if isinstance(rows, list):
                    def legacy(hit):
                        return isinstance(hit, dict) and ("completeness" not in hit or "missing" not in hit)

                    if any(map(legacy, rows)):
                        return {**result, field: [
                            {**hit, "completeness": "unknown", "missing": []} if legacy(hit) else hit
                            for hit in rows
                        ]}
                return result
    except TimeoutError:
        from library_resources import ResourceError
        too_late = ResourceError("deadline_exceeded").envelope()
    except Exception:
        pass
    if too_late is not None:
        return late(too_late)
    return keyword("The semantic search helper is unavailable. Open Uoink and retry. Keyword search still works.")


def _remote_job_status(arguments, backend):
    full = arguments.get("full", False)
    if not isinstance(full, bool):
        return {"ok": False, "code": "invalid_arguments", "error": "full must be a boolean."}
    # An older /tools route rejects "full" before it reads the job. Retry
    # just that read once, keeping the caller's choice for the local limit.
    basic = {k: v for k, v in arguments.items() if k != "full"}
    envelope = backend._call_http_registry_tool("get_job_status", arguments if full else basic)
    if (full and envelope.get("ok") is False and envelope.get("status") == 400
            and envelope.get("error") == "unexpected field: full"):
        envelope = backend._call_http_registry_tool("get_job_status", basic)
    payload = envelope.get("result", envelope)
    if isinstance(payload, dict):
        return registry.bounded_job_status(arguments, payload, backend=backend)
    return payload


def call_tool(name, arguments, backend, *, running=None):
    # CLI and stdio processes can exit immediately after this call. Only the
    # resident helper owns the speech worker and its live cancellation event.
    # Other jobs can belong to this stdio session (e.g. a playlist).
    job_id = arguments.get("job_id") if isinstance(arguments, dict) else None
    remote_job = (name in ("get_job_status", "cancel_job") and isinstance(job_id, str)
                  and job_id not in backend._jobs)
    if (remote_job or name in ("transcribe_podcast_episode", "add_podcast_feed")) and (
            running() if running is not None else helper_running(backend)):
        if name == "get_job_status":
            return _remote_job_status(arguments, backend)
        envelope = backend._call_http_registry_tool(name, arguments)
        # An older helper sends its titles without the notice.
        return registry._label_untrusted(name, envelope.get("result", envelope))
    if name == "poll_monitored_playlist" and not (
            running() if running is not None else helper_running(backend)):
        return {"ok": False, "error": "Open Uoink first, then retry polling the monitored playlist. "
                "Its scheduled captures need the running Uoink helper."}
    from library_resources import read_deadline
    with read_deadline(COMMAND_SEARCH_SECONDS if name == "search_library" else None):
        result = registry._label_untrusted(name, dispatch_search(
            name, arguments, backend, lambda: registry.call_tool(name, arguments), running=running))
    if remote_job and result.get("ok") is False:
        result["message"] = "If you started this job in Uoink, open Uoink and try again."
    start_helper = (name == "transcribe_podcast_episode"
                    and result.get("job", {}).get("state") in ("running", "queued")
                    and not backend._TOKEN_OWNED)
    if name == "add_podcast_feed":
        start_helper = result.get("title_pending") or result.get("episode_id")
    if result.get("ok") and start_helper:
        # The requested work is durable. The supervisor's admission lock also
        # covers two clients submitting during startup. Keep all model output
        # and the lifetime of the helper independent of this tool's pipes.
        cmd = [sys.executable, "-B", "-s", str(backend.HERE / "uoink_supervisor.py"),
               "--quiet", *isolation.child_argv()]
        try:
            subprocess.Popen(cmd, cwd=backend.HERE, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                             start_new_session=os.name != "nt")
        except OSError:
            result["message"] = "Your request is saved. Open Uoink to finish it."
    if name == "research_capture" and result.get("ok") is True and result.get("queued") and not (
            running() if running is not None else helper_running(backend)):
        result["warnings"] = ["helper_not_running"]
        result["message"] = "Your captures are queued. Open Uoink to start them."
    return result
