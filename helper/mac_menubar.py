"""Installed Darwin menu bar. AppKit creation, callbacks and run loop stay on main."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import queue
import shlex
import sys
import threading
import webbrowser

from helper import mac_ui
import uoink_connect
from uoink_tray import UoinkTray

log = logging.getLogger("uoink.menubar")
TEMPLATES = ("menubar-template.png", "menubar-template@2x.png")


def install_cli_link(launcher: Path, search_path: str) -> tuple[str, str]:
    """Return the menu message and the shell command the user can copy."""
    if (not launcher.is_absolute() or launcher.parent.name != "Helpers"
            or launcher.parent.parent.name != "Contents" or launcher.parent.parent.parent.suffix != ".app"
            or launcher.is_symlink() or launcher.parent.is_symlink()
            or not launcher.is_file() or not os.access(launcher, os.X_OK)):
        return "Reinstall Uoink from the DMG to restore the bundled command.", ""
    command = f"{shlex.quote(str(launcher))} connect --list"
    try:
        resolved = launcher.resolve(strict=True)
        bundle_root = resolved.parents[2]
        temporary = "AppTranslocation" in resolved.parts or (
            resolved.is_relative_to("/Volumes") and os.statvfs(resolved).f_flag & os.ST_RDONLY
        )
    except (OSError, RuntimeError, IndexError):
        return "Uoink couldn’t check the app’s location.", command
    if temporary:
        return "Move Uoink to Applications and open it there to install a lasting link.", command
    directories = uoink_connect.command_folders(search_path, for_link_install=True)
    terminal_folders = {Path(entry) for entry in search_path.split(os.pathsep)}
    # /etc/paths puts /usr/local/bin on every Terminal PATH. Homebrew's folder needs its shell setup.
    terminal_folders.update(uoink_connect.SYSTEM_COMMAND_FOLDERS[1:])

    def success(message, directory):
        if directory in terminal_folders:
            return f"{message}. In Terminal, run uoink status.", ""
        export = f'export PATH={shlex.quote(str(directory))}:"$PATH"'
        return f"{message} (add its folder to Terminal's PATH in ~/.zshrc).\n{export}", ""

    # Discovery checks user bins before fallback system bins. New links prefer system bins.
    discovery = uoink_connect.command_folders(search_path)
    for directory in dict.fromkeys([*discovery, *directories]):
        link = directory / "uoink"
        if os.path.lexists(link):
            try:
                if link.samefile(launcher):
                    return success(f"The command is already available at {link}", directory)
            except OSError:
                pass  # A broken link belongs to its owner too.
            return f"There is already an entry at {link}.", command
    for directory in directories:
        try:
            resolved_dir = directory.resolve()
            if not directory.is_dir() or resolved_dir.is_relative_to(bundle_root):
                continue
            mode = directory.stat().st_mode | resolved_dir.stat().st_mode
            if mode & 0o002 or not os.access(directory, os.W_OK | os.X_OK):
                continue
            link = directory / "uoink"
            link.symlink_to(launcher)  # Atomic and refuses an occupied name.
            return success(f"Installed {link}", directory)
        except FileExistsError:
            return f"There is already an entry at {link}.", command
        except (OSError, RuntimeError):
            continue
    return "Uoink couldn’t find a writable folder on PATH or in the usual command folders.", command


def show_install_command(A):
    from _platform import mac_bundle_contents
    contents = mac_bundle_contents()
    message, command = ("Open the installed Uoink app to find its command.", "")
    if contents:
        message, command = install_cli_link(contents / "Helpers/uoink", os.environ.get("PATH", ""))
    alert = A.NSAlert.alloc().init()
    alert.setMessageText_("Install the uoink command")
    if command:
        message += f"\n\nTo list AI clients, run this in Terminal.\n{command}"
        alert.addButtonWithTitle_("Copy command")
    alert.setInformativeText_(message)
    alert.addButtonWithTitle_("Done")
    A.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    if alert.runModal() == A.NSAlertFirstButtonReturn and command:
        pasteboard = A.NSPasteboard.generalPasteboard()
        pasteboard.clearContents()
        pasteboard.setString_forType_(command, A.NSPasteboardTypeString)


def resource_bundles(NSBundle):
    """Python's main bundle may be Python/bin. Find its enclosing app too."""
    candidates = []
    try:
        candidates.append(NSBundle.mainBundle())
    except Exception as exc:
        log.warning("menu bar main bundle unavailable: %s", exc)
    for parent in Path(sys.executable).parents:
        if parent.suffix == ".app":
            candidates.append(NSBundle.bundleWithPath_(str(parent)))
    seen = set()
    for bundle in candidates:
        if bundle is None:
            continue
        path = str(bundle.bundlePath())
        log.info("menu bar resource bundle: %s (id %s)", path, bundle.bundleIdentifier())
        if bundle.bundleIdentifier() == "com.ryanbiddy.uoink" and path not in seen:
            seen.add(path)
            yield bundle


def install_status_icon(button, A, NSBundle, NSData) -> dict:
    """Use bundle resources and byte decoding, with a usable text fallback."""
    proof = {"pid": os.getpid(), "mode": "text", "module_path": __file__,
             "executable": sys.executable, "templates": [], "attempts": []}
    try:
        image = A.NSImage.alloc().initWithSize_((18, 18))
        bundles = list(resource_bundles(NSBundle))
        for name in TEMPLATES:
            loaded = False
            for bundle in bundles:
                try:
                    located = bundle.pathForResource_ofType_inDirectory_(Path(name).stem, "png", "assets/brand")
                except Exception as exc:
                    located = None
                    log.warning("menu bar resource index failed for %s in %s: %s", name, bundle.bundlePath(), exc)
                # NSBundle can omit an indexed resource; its resource directory
                # still belongs to the running (possibly translocated) bundle.
                paths = [Path(located)] if located else []
                if bundle.resourcePath():
                    paths.append(Path(bundle.resourcePath()) / "assets/brand" / name)
                for path in dict.fromkeys(paths):
                    attempt = {"name": name, "path": str(path)}
                    proof["attempts"].append(attempt)
                    log.info("menu bar template path: %s", path)
                    try:
                        raw = path.read_bytes()
                        attempt.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
                        # Diagnose the previous loader without depending on it.
                        # This separates native filename/type refusal from bad bytes.
                        try:
                            old_rep = A.NSBitmapImageRep.imageRepWithContentsOfFile_(str(path))
                            attempt["filename_decode"] = "decoded" if old_rep is not None else "nil"
                        except Exception as exc:
                            attempt["filename_decode"] = f"{type(exc).__name__}: {exc}"
                        # Decode bytes without asking AppKit to reopen a filename.
                        data = NSData.dataWithBytes_length_(raw, len(raw))
                        representation = A.NSBitmapImageRep.imageRepWithData_(data)
                        if representation is None:
                            raise ValueError("AppKit could not decode PNG bytes")
                        representation.setSize_((18, 18))
                        image.addRepresentation_(representation)
                        proof["templates"].append(dict(attempt))
                        loaded = True
                        break
                    except Exception as exc:
                        attempt["error"] = f"{type(exc).__name__}: {exc}"
                        log.warning("menu bar template failed at %s: %s", path, exc)
                if loaded:
                    break
        if proof["templates"]:
            image.setTemplate_(True)
            button.setImage_(image)
            proof["mode"] = "image"
        else:
            button.setTitle_("Uoink")
    except Exception as exc:
        proof["error"] = f"{type(exc).__name__}: {exc}"
        button.setTitle_("Uoink")
        log.warning("menu bar resource lookup failed: %s", exc)
    # CI binds this evidence to the live menu PID after its event loop connects.
    log.info("menu bar icon: %s", json.dumps(proof, sort_keys=True))
    return proof


def single_instance(data_root: Path):
    import fcntl
    data_root.mkdir(parents=True, exist_ok=True)
    # Keep the inode in place. Unlinking a flock file permits two live locks.
    stream = (data_root / "menubar.lock").open("a+b")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        return None
    return stream


class MenuClient(UoinkTray):
    def dashboard(self, settings=False):
        url = self.dashboard_url + ("#settings" if settings else "")
        result = self.post("/helper/dashboard", {"settings": settings})
        if not result or not result.get("ok"):
            webbrowser.open(url)

    def folder(self):
        # Settings may have changed since this process started.
        data, _ = self._get("/settings", auth=True)
        path = (data or {}).get("settings", {}).get("output_dir") or self.output_dir
        self._open_path(Path(path))


_reopen_class = None


def reopen_delegate(client: MenuClient):
    """LaunchServices checks this process in as Uoink.app, so opening the app
    again from Finder, the Dock or Spotlight arrives here as a reopen event."""
    global _reopen_class
    from Foundation import NSObject

    if _reopen_class is None:
        class UoinkReopenDelegate(NSObject):
            def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
                threading.Thread(target=self.client.dashboard, daemon=True).start()
                return False  # Handled: AppKit has no window of its own to restore.

        _reopen_class = UoinkReopenDelegate
    delegate = _reopen_class.alloc().init()
    delegate.client = client
    return delegate


def run_menu(client: MenuClient) -> None:
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("AppKit must run on the process main thread")
    import AppKit as A
    from Foundation import NSObject, NSTimer, NSRunLoop, NSRunLoopCommonModes, NSBundle, NSData

    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
    reopen = reopen_delegate(client)
    app.setDelegate_(reopen)
    updates = queue.Queue()
    running = threading.Event()
    stopping = threading.Event()
    paths = []

    class Actions(NSObject):
        def dashboard_(self, sender):
            threading.Thread(target=client.dashboard, daemon=True).start()

        def settings_(self, sender):
            threading.Thread(target=lambda: client.dashboard(settings=True), daemon=True).start()

        def folder_(self, sender):
            threading.Thread(target=client.folder, daemon=True).start()

        def installCommand_(self, sender):
            show_install_command(A)

        def update_(self, sender):
            threading.Thread(target=lambda: client.dashboard(settings=True), daemon=True).start()

        def reconnect_(self, sender):
            agent = next((a for a in client._reconnect if a["name"] == sender.representedObject()), None)
            if agent:
                client.reconnect(agent)

        def dismissReminder_(self, sender):
            agent = next((a for a in client._reconnect if a["name"] == sender.representedObject()), None)
            if agent:
                client.dismiss_reconnect(agent)

        def recent_(self, sender):
            index = sender.tag()
            if 0 <= index < len(paths) and paths[index]:
                client._open_path(Path(paths[index]))

        def quit_(self, sender):
            # Do not remove the icon on a failed request: the user can retry.
            def quit_helper():
                result = client.post("/helper/quit", {})
                if not result or not result.get("ok"):
                    updates.put(("Uoink: Quit failed. Try again.", None))
            threading.Thread(target=quit_helper, daemon=True).start()

        def tick_(self, timer):
            running.set()  # Connection is reported only after the event loop runs.
            title = client.update_title()  # Read from the helper's saved check.
            update_item.setHidden_(title is None)
            if title:
                update_item.setTitle_(title)
            agents = {a["name"]: a for a in client._reconnect}
            for name, item in reconnect_items.items():
                agent = agents.get(name)
                item.setHidden_(agent is None)
                dismiss_items[name].setHidden_(agent is None)
                if agent:
                    item.setTitle_(client.reconnect_title(agent))
                    dismiss_items[name].setTitle_("Dismiss " + agent["label"] + " reminder")
                    item.setEnabled_(bool(agent.get("can_restart") and name not in client._manual_reconnect))
            try:
                while True:
                    title, recent = updates.get_nowait()
                    status.setTitle_(title)
                    if recent is not None:
                        recent_menu.removeAllItems()
                        paths[:] = [row.get("folder") or row.get("path") for row in recent]
                        for index, row in enumerate(recent):
                            item = add(recent_menu, (row.get("title") or row.get("slug") or "Untitled")[:48], "recent:")
                            item.setTag_(index)
                        if not recent:
                            add(recent_menu, "No recent items yet", None)
            except queue.Empty:
                pass

    actions = Actions.alloc().init()

    def add(menu, title, selector):
        item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, selector, "")
        item.setTarget_(actions)
        item.setEnabled_(selector is not None)
        menu.addItem_(item)
        return item

    status_item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
    install_status_icon(status_item.button(), A, NSBundle, NSData)
    status_item.button().setToolTip_("Uoink " + client.version)
    menu = A.NSMenu.alloc().init()
    menu.setAutoenablesItems_(False)
    status = add(menu, "Uoink: Connecting...", None)
    menu.addItem_(A.NSMenuItem.separatorItem())
    add(menu, "Open dashboard", "dashboard:")
    add(menu, "Open folder", "folder:")
    add(menu, "Settings", "settings:")
    add(menu, "Install the uoink command…", "installCommand:")
    update_item = add(menu, "Update available", "update:")
    update_item.setHidden_(True)
    reconnect_items = {}
    dismiss_items = {}
    for name in ("claude-desktop", "codex", "cursor", "vscode"):
        item = add(menu, "Reconnect Uoink", "reconnect:")
        item.setRepresentedObject_(name)
        item.setHidden_(True)
        reconnect_items[name] = item
        dismiss = add(menu, "Dismiss reminder", "dismissReminder:")
        dismiss.setRepresentedObject_(name)
        dismiss.setHidden_(True)
        dismiss_items[name] = dismiss
    recent_menu = A.NSMenu.alloc().init()
    recent_menu.setAutoenablesItems_(False)
    recent_item = add(menu, "Recent items", None)
    recent_item.setEnabled_(True)
    recent_item.setSubmenu_(recent_menu)
    menu.addItem_(A.NSMenuItem.separatorItem())
    add(menu, "Quit Uoink", "quit:")
    status_item.setMenu_(menu)
    timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.25, actions, "tick:", None, True)
    NSRunLoop.mainRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)

    def poll():
        running.wait()
        connected = False
        while not stopping.is_set():
            if not connected:
                response = client.post("/helper/ui", {"pid": os.getpid()})
                connected = bool(response and response.get("ok"))
                if connected:
                    log.info("menu bar connected (pid %s)", os.getpid())
            client._refresh_status()
            client._refresh_recent()
            client._refresh_update()
            updates.put((client._status_text(), list(client._recent)))
            stopping.wait(5)

    threading.Thread(target=poll, name="uoink-menu-http", daemon=True).start()
    try:
        app.run()
    finally:
        stopping.set()
        timer.invalidate()
        A.NSStatusBar.systemStatusBar().removeStatusItem_(status_item)


def main() -> int:
    if sys.platform != "darwin":
        return 1
    mac_ui.watch_parent()
    import uoink_install_isolation as isolation
    isolation.apply_from_process()
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True, choices=["127.0.0.1"])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--token-path", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    lock = single_instance(args.data_root)
    if lock is None:
        return 0
    logging.basicConfig(level=logging.INFO)
    client = MenuClient(host=args.host, port=args.port, version=args.version,
                        token_path=args.token_path, output_dir=args.output_dir,
                        dashboard_url=f"http://{args.host}:{args.port}/dashboard", stop_callback=lambda: None)
    try:
        run_menu(client)
    finally:
        mac_ui.close_children()
        lock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
