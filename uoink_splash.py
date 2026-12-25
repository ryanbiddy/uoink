"""Host the checked first-run flow in a separate pywebview process."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import quote, unquote

if sys.platform == "darwin":
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

log = logging.getLogger("uoink.splash")

HERE = Path(__file__).parent.resolve()
sys.path.insert(0, str(HERE))
import uoink_install_isolation as _install_isolation  # noqa: E402
_install_isolation.apply_from_process()
from uoink_setup_status import COMPLETE, setup_complete
from uoink_browser import (BROWSER_CATALOG, allow_text_menu, _available_browsers, _browser_by_id, _browser_descriptor,
                           _browser_executable, _browser_from_prog_id, _preferred_browser)

SPLASH_URL = "http://127.0.0.1:5179/splash"
DASHBOARD_SETTINGS_URL = "http://127.0.0.1:5179/dashboard#settings/byo-key"
# Windows gives a frameless pywebview window ~40 px less client height than
# requested, so 490 leaves the setup state's steps and buttons room.
WIDTH, HEIGHT = 640, 490
ANIM_MS = 400         # slide-up duration
ANIM_STEPS = 24


def _read_version() -> str:
    try:
        from helper._version import __version__ as version
    except Exception:
        try:
            version = (HERE / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            return "0.0.0-unknown"
    return version or "0.0.0-unknown"


VERSION = _read_version()


def _data_root() -> Path:
    binding = _install_isolation.current_binding()
    if binding is not None:
        return binding.profile
    try:
        import _platform
        return _platform.user_data_dir()
    except Exception:
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "Uoink"
        return HERE


def _sentinel_path() -> Path:
    """Resolve the first-run sentinel under the active data root."""
    return _data_root() / COMPLETE


def _extension_sentinel_path() -> Path:
    """Resolve .extension-loaded under the active data root."""
    return _data_root() / ".extension-loaded"


def _splash_url() -> str:
    return _install_isolation.helper_url("/splash")


def _dashboard_settings_url() -> str:
    return _install_isolation.helper_url("/dashboard#settings/byo-key")


def _extension_dir() -> Path:
    if sys.platform != "darwin":
        return HERE / "extension"
    import _platform
    return _platform.editable_extension_dir(HERE, _data_root())


def _helper_health_ok() -> bool:
    try:
        with urllib.request.urlopen(_install_isolation.helper_url("/health"), timeout=1.0) as res:
            payload = json.loads(res.read().decode("utf-8"))
            return bool(payload.get("ok", True))
    except Exception:
        return False


def _failed_splash_html(detail: str) -> str:
    try:
        html = (HERE / "assets" / "splash" / "index.html").read_text(encoding="utf-8")
    except OSError:
        html = "<!doctype html><title>Uoink</title><body>Uoink failed to start.</body>"
    injected = (
        "<script>window.UOINK_SPLASH_BOOT_FAILED = "
        + json.dumps(detail)
        + ";</script>"
    )
    if "</head>" in html:
        return html.replace("</head>", f"{injected}\n</head>", 1)
    return injected + html


def _open_extensions_page(browser_id: str | None = None, *, store_url: str | None = None) -> bool:
    browser = _preferred_browser()
    if browser_id and browser_id != browser["id"]:
        selected = _browser_by_id(browser_id)
        if not selected:
            return False
        browser = _browser_descriptor(selected)
    target = store_url or str(browser["url"])
    try:
        if browser.get("executable"):
            creationflags = 0x08000000 if sys.platform == "win32" else 0
            subprocess.Popen([str(browser["executable"]), target],
                             creationflags=creationflags)
            return True
        return bool(browser.get("is_default") and webbrowser.open(target))
    except Exception as e:
        log.debug("open extensions page failed: %s", e)
        return False


def _copy_to_clipboard(text: str) -> bool:
    if not text:
        return False
    if sys.platform == "darwin":
        from helper.mac_ui import copy_text
        return copy_text(text)
    if sys.platform != "win32":
        return False
    creationflags = 0x08000000
    try:
        subprocess.run(
            ["clip.exe"],
            input=text,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
            creationflags=creationflags,
        )
        return True
    except Exception as e:
        log.debug("clip.exe copy failed: %s", e)
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $env:UOINK_CLIPBOARD_TEXT"],
            env={**os.environ, "UOINK_CLIPBOARD_TEXT": text},
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
            creationflags=creationflags,
        )
        return True
    except Exception as e:
        log.debug("copy extension path failed: %s", e)
        return False


def _spawn_dashboard(url: str | None = None) -> None:
    """Launch the dashboard pywebview window in its OWN subprocess so the
    splash can minimize/exit without taking the dashboard with it."""
    if sys.platform == "darwin":
        # The helper owns the new window so dismissing this splash does not
        # close the dashboard's lifeline.
        target = url or _install_isolation.helper_url("/dashboard")
        try:
            import _platform
            token = _platform.app_state_path(HERE, _data_root(), "token.txt").read_text(encoding="utf-8").strip()
            request = urllib.request.Request(_install_isolation.helper_url("/helper/dashboard"),
                data=json.dumps({"settings": "#settings" in target,
                                 "item": unquote(target.partition("#item/")[2]),
                                 "connect_ai": target.endswith("/dashboard#connect-ai")}).encode(),
                headers={"X-Uoink-Token": token, "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as response:
                if json.load(response).get("ok"):
                    return
        except Exception as exc:
            log.warning("dashboard request failed: %s", exc)
        webbrowser.open(target)
        return
    script = str(HERE / "uoink_dashboard.py")
    try:
        creationflags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        cmd = [sys.executable, script, *_install_isolation.child_argv()]
        if url:
            cmd.append(url)
        env = os.environ.copy()
        env.update(_install_isolation.child_environ())
        subprocess.Popen(cmd, creationflags=creationflags, env=env)
    except Exception as e:
        log.warning("spawn dashboard failed: %s", e)


class JsApi:
    """window.pywebview.api.* surface. Names are snake_case to match the
    shipped splash HTML (native.open_dashboard / native.minimize / native.close)."""

    def __init__(self) -> None:
        self._window = None
        self._extension_sentinel = _extension_sentinel_path()
        self._focused = False
        self._dismissed = False

    def attach(self, window) -> None:
        self._window = window

    # ---- IPC methods called from the splash HTML ----
    def open_dashboard(self):
        _spawn_dashboard()
        self._dismiss()
        return True

    def open_item(self, item_id):
        """Show one saved item in the dashboard. Setup stays open behind it."""
        item_id = str(item_id or "")
        fragment = "#item/" + quote(item_id, safe="") if item_id else ""
        _spawn_dashboard(_install_isolation.helper_url("/dashboard" + fragment))
        return True

    def open_settings(self):
        _spawn_dashboard(_dashboard_settings_url())
        self._dismiss()
        return True

    def open_connect_settings(self):
        _spawn_dashboard(_install_isolation.helper_url("/dashboard#connect-ai"))
        self._dismiss()
        return True

    def open_url(self, url):
        try:
            webbrowser.open(str(url))
        except Exception as e:
            log.debug("open_url failed: %s", e)
        return True

    def open_diagnostics(self):
        return webbrowser.open(_install_isolation.helper_url("/diagnose"))

    def retry_setup(self):
        if self._window is None or not _helper_health_ok():
            return False
        self._window.load_url(_splash_url())
        return True

    def set_window_title(self, title):
        try:
            if self._window is not None:
                self._window.title = str(title)
        except Exception as e:
            log.debug("set_window_title failed: %s", e)
        return True

    def extension_status(self):
        try:
            from uoink_store import load_store_config
        except Exception:
            def load_store_config():
                # Without the store module, keep today's sideload guidance.
                return {"chrome_web_store_id": "", "chrome_web_store_url": ""}

        extension_dir = _extension_dir()
        manifest_exists = (extension_dir / "manifest.json").is_file()
        sentinel_exists = self._extension_sentinel.is_file()
        return {
            "store_url": load_store_config()["chrome_web_store_url"],
            "path": str(extension_dir),
            "manifest_exists": manifest_exists,
            "sentinel_exists": sentinel_exists,
            "browser": _preferred_browser(),
            "browsers": _available_browsers(),
        }

    def open_chrome_extensions(self):
        return _open_extensions_page("chrome")

    def open_extensions_page(self, browser_id=None):
        return _open_extensions_page(str(browser_id or "") or None)

    def copy_extensions_url(self, browser_id=None):
        """Copy the browser's extensions address for pasting.

        Browsers refuse to open their internal pages from another app (Comet
        opens a blank tab), so the splash always offers the address too.
        """
        selected = _browser_by_id(str(browser_id or "") or None)
        browser = _browser_descriptor(selected) if selected else _preferred_browser()
        url = str(browser["url"])
        return {"ok": _copy_to_clipboard(url), "url": url}

    def copy_extension_path(self):
        path = str(_extension_dir())
        return {"ok": _copy_to_clipboard(path), "path": path}

    def open_store(self, browser_id=None):
        from uoink_store import load_store_config
        url = load_store_config()["chrome_web_store_url"]
        return bool(url and _open_extensions_page(browser_id, store_url=url))

    def copy_text(self, text):
        return _copy_to_clipboard(str(text))

    def focus_after_extension(self):
        if self._focused or self._window is None:
            return False
        self._focused = True
        for name in ("restore", "show", "focus"):
            try:
                action = getattr(self._window, name, None)
                if callable(action):
                    action()
            except Exception as exc:
                log.debug("Could not %s setup window: %s", name, exc)
        if sys.platform == "win32" and getattr(self._window, "native", None) is not None:
            try:
                import ctypes
                hwnd = self._window.native.Handle.ToInt64()
                ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
            except Exception as exc:
                log.debug("Could not activate setup window: %s", exc)
        if sys.platform == "darwin":
            _activate_mac()
        return True

    def minimize(self):
        self._dismiss()
        return True

    def close(self):
        # The splash is a one-shot subprocess. Closing it should end this
        # webview process while the real helper keeps running in the tray.
        self._dismiss()
        return True

    # ---- internal ----
    def _dismiss(self) -> None:
        if self._dismissed:
            return
        self._dismissed = True
        self._close_window()

    def _close_window(self) -> None:
        """Best-effort close for pywebview variants.

        pywebview's JS bridge may still be returning when this is called from
        the HTML X button. Defer the native destroy by a tick so the bridge can
        finish cleanly, then prefer destroy/close over minimize so the splash
        subprocess exits instead of sitting around as a hidden window.
        """
        window = self._window
        if window is None:
            return

        def _close() -> None:
            time.sleep(0.05)
            for method in ("destroy", "close", "hide", "minimize"):
                fn = getattr(window, method, None)
                if not callable(fn):
                    continue
                try:
                    fn()
                    return
                except Exception as e:
                    log.debug("window.%s failed: %s", method, e)

        threading.Thread(
            target=_close, name="uoink-splash-close", daemon=True).start()


def _round_corners(window) -> None:
    """Ask Windows 11 for native rounded corners on the frameless window.

    Earlier Windows versions reject the attribute and keep square corners.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = 0
        native = getattr(window, "native", None)
        handle = getattr(native, "Handle", None)
        if handle is not None:
            hwnd = int(handle.ToInt64())
        if not hwnd:
            hwnd = ctypes.windll.user32.FindWindowW(None, window.title)
        if hwnd:
            preference = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), 33,  # DWMWA_WINDOW_CORNER_PREFERENCE
                ctypes.byref(preference), ctypes.sizeof(preference))
    except Exception as e:
        log.debug("rounded corners unavailable: %s", e)


def _centered(sw: int, sh: int) -> tuple[int, int]:
    """Top-left corner that centers the window. In a corner it read as a
    notification, and its footer sat behind the taskbar."""
    return max(0, (sw - WIDTH) // 2), max(0, (sh - HEIGHT) // 2)


def _slide_up(window, final_x: int, final_y: int, start_y: int) -> None:
    """Animate the window from below-screen up to its final y over ANIM_MS."""
    step_delay = (ANIM_MS / 1000.0) / ANIM_STEPS
    try:
        for i in range(1, ANIM_STEPS + 1):
            t = i / ANIM_STEPS
            # ease-out cubic: 1 - (1-t)^3
            eased = 1 - (1 - t) ** 3
            window.move(final_x, int(start_y + (final_y - start_y) * eased))
            time.sleep(step_delay)
        window.move(final_x, final_y)
    except Exception as e:
        log.debug("slide animation failed: %s", e)


def main() -> int:
    if sys.platform == "darwin":
        return _main_mac()
    sentinel = _sentinel_path()
    if setup_complete(sentinel):
        return 0
    try:
        import webview  # pywebview
    except Exception as e:
        log.debug("pywebview unavailable; no splash: %s", e)
        return 0

    # Best-effort screen size; pywebview.screens may be empty before start().
    sw, sh = 1920, 1080
    try:
        screens = list(getattr(webview, "screens", []) or [])
        if screens:
            sw, sh = int(screens[0].width), int(screens[0].height)
    except Exception:
        pass
    final_x, final_y = _centered(sw, sh)

    allow_text_menu()
    api = JsApi()
    window_kwargs = {"url": _splash_url()}
    if not _helper_health_ok():
        window_kwargs = {
            "html": _failed_splash_html("Uoink could not start. Open it again from the Start menu. If this keeps happening, Open diagnostics shows why."),
        }
    window = webview.create_window(
        "Uoink",
        frameless=True,
        on_top=False,
        resizable=False,
        width=WIDTH,
        height=HEIGHT,
        x=final_x,
        y=sh,            # start off-screen so frame-1 doesn't flash at final position
        js_api=api,
        background_color="#0A0A0A",
        **window_kwargs,
    )
    api.attach(window)

    def _after_loaded():
        _round_corners(window)
        _slide_up(window, final_x, final_y, sh)

    threading.Thread(target=_after_loaded, name="uoink-splash-anim", daemon=True).start()
    try:
        webview.start()
    finally:
        log.debug("splash webview exited")
    return 0


def setup_options() -> dict:
    """One-time recipes and install paths stay out of the two-second poll."""
    from uoink_connect import deeplink, python_command, render
    suffix = "-macos" if sys.platform == "darwin" else ""
    return {"extension": JsApi().extension_status(),
            "install_links": {client: deeplink(client, HERE, python_command(HERE), _install_isolation.child_argv())
                              for client in ("cursor", "vscode")},
            "claude_command": render("claude-code", HERE, python_command(HERE), _install_isolation.child_argv()),
            "mcpb_url": (f"https://github.com/ryanbiddy/uoink/releases/download/v{VERSION}/"
                         f"uoink-{VERSION}{suffix}.mcpb") if sys.platform in ("win32", "darwin") else None}


def _activate_mac():
    # The bundle is LSUIElement for the menu bar. Only the splash subprocess
    # adopts regular application policy while it owns an interactive window.
    try:
        from AppKit import NSApplication, NSApplicationActivationPolicyRegular
        from Foundation import NSOperationQueue

        def activate():
            app = NSApplication.sharedApplication()
            app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
            app.activateIgnoringOtherApps_(True)

        NSOperationQueue.mainQueue().addOperationWithBlock_(activate)
    except ImportError as exc:
        log.debug("AppKit activation unavailable: %s", exc)


def _main_mac() -> int:
    from helper.mac_ui import watch_parent
    watch_parent()
    sentinel = _sentinel_path()
    if setup_complete(sentinel):
        return 0
    # HTTP serving starts after the subprocess is admitted. Wait briefly for
    # it instead of showing a startup error during that ordinary race.
    for _ in range(60):
        if _helper_health_ok():
            break
        time.sleep(0.25)
    try:
        import webview
        import webview.platforms.cocoa  # noqa: F401
        api = JsApi()
        from helper.mac_ui import cursor_screen
        window = webview.create_window("Welcome to Uoink", _splash_url(),
                                      width=WIDTH, height=HEIGHT, resizable=False,
                                      js_api=api, screen=cursor_screen())
        api.attach(window)

        window.events.loaded += _activate_mac
        webview.start(gui="cocoa")
    except Exception as exc:
        log.warning("Cocoa splash unavailable; opening browser: %s", exc)
        webbrowser.open(_splash_url())
    return 0


if __name__ == "__main__":
    sys.exit(main())
