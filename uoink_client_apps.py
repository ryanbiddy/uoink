"""Find desktop app launches and carry out an explicit Open or Restart click."""
from __future__ import annotations

import os
import json
import csv
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading
import time

import uoink_setup_status as setup
from uoink_usage import CLIENTS


def rotate_receipts(root, version, atomic_write, *, startup=False):
    """Start the new release under the shared lock, carrying unresolved receipts."""
    path = root / setup.FILENAME
    data = setup._read(path)
    previous = data.get("helper_version")
    if startup or previous != version:
        setup.migrate_legacy_completion(root, atomic_write)
    if previous == version:
        return
    def release_number(value):
        match = re.fullmatch(r"(\d+\.\d+\.\d+)(?:[-+].*)?", value) if isinstance(value, str) else None
        return tuple(map(int, match[1].split("."))) if match else ()

    if not release_number(previous):
        previous = None
    if previous and not startup and release_number(previous) > release_number(version):
        raise ValueError("The running stdio client belongs to an older release.")
    if not previous and data.get("clients"):
        try:
            previous = (root / setup.COMPLETE).read_text(encoding="utf-8").strip()
        except OSError:
            pass
    if previous != version and release_number(previous):
        earlier = data.get("previous_clients", {})
        clients = data.get("clients", {})
        # Canonical names keep the carry-over bounded and collapse client aliases.
        previous_clients = {client: when for name, when in (earlier | clients).items()
                            if (client := CLIENTS.get(name.lower())) in DESKTOP_IDS}
        data.update(previous_version=previous, previous_clients=previous_clients, clients={})
    data.update(helper_version=version, dismissed=[])
    atomic_write(path, json.dumps(data), root=root)


def reconnect_ids(root):
    data = setup._read(root / setup.FILENAME)
    def ids(key):
        clients = data.get(key, {})
        if not isinstance(clients, dict):
            return set()
        return {client for name in clients if (client := CLIENTS.get(name.lower()))}
    dismissed = data.get("dismissed")
    return ids("previous_clients") - ids("clients") - {k for k in DESKTOP_IDS if isinstance(dismissed, list) and k in dismissed}


DESKTOP_IDS = {"chatgpt", "claude-desktop", "cursor", "vscode"}


def reconnect_key(agent):
    """Match a detected app to its receipt even when it shares the Codex config."""
    return "chatgpt" if agent["name"] == "codex" and agent["label"] == "ChatGPT" else agent["name"]


STORE = {
    "claude-desktop": ("Claude_pzs8sxrjxfjjc", "Claude", "Claude.exe"),
    "codex": ("OpenAI.Codex_2p2nqsd0c76g0", "App", "ChatGPT.exe"),
}
WINDOWS_EXE = {"claude-desktop": "Claude/Claude.exe", "cursor": "cursor/Cursor.exe",
               "vscode": "Microsoft VS Code/Code.exe"}


MAC_IDENTITY = {
    "claude-desktop": ("com.anthropic.claudefordesktop", "Q6L2SF6YDW"),
    "codex": ("com.openai.codex", "2DC432GLL2"),
    "cursor": ("com.todesktop.230313mzl4w4u92", "VDXQ22DGB9"),
    "vscode": ("com.microsoft.VSCode", "UBF8T346G9"),
}


def _bundle_paths(identifier):
    try:
        from AppKit import NSWorkspace
        urls = NSWorkspace.sharedWorkspace().URLsForApplicationsWithBundleIdentifier_(identifier)
        return [Path(str(url.path())) for url in urls or () if url.isFileURL() and Path(str(url.path())).is_dir()]
    except (ImportError, OSError, AttributeError):
        return []


def _plain_path(path):
    """Refuse links and Windows junctions anywhere on the path being launched."""
    try:
        for part in (path, *path.parents):
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
        return True
    except OSError:
        return False


def mac_bundles(client):
    if sys.platform != "darwin" or client not in MAC_IDENTITY:
        return []
    return sorted(set(_bundle_paths(MAC_IDENTITY[client][0])),
                  key=lambda path: (path.parent != Path("/Applications"), str(path)))


def _store_registered(family):
    # The package API checks registrations for the calling user, even when
    # WindowsApps cannot be listed. A Packages profile can survive uninstall.
    import ctypes
    if os.name != "nt":
        return False
    count, length = ctypes.c_uint32(), ctypes.c_uint32()
    rc = ctypes.windll.kernel32.GetPackagesByPackageFamily(
        ctypes.c_wchar_p(family), ctypes.byref(count), None, ctypes.byref(length), None)
    return rc == 122 and count.value > 0  # ERROR_INSUFFICIENT_BUFFER


def _registry_text(key, field):
    import winreg
    try:
        value = winreg.QueryValueEx(key, field)[0]
    except OSError:
        return ""
    return value.strip().strip('"') if isinstance(value, str) else ""


def _uninstall_exes(key, client, exe):
    icon = _registry_text(key, "DisplayIcon")
    if icon:
        yield Path(re.sub(r",\s*-?\d+$", "", icon).strip('"'))
    location = _registry_text(key, "InstallLocation")
    if location:
        root = Path(location)
        yield root / exe
        if client == "claude-desktop":
            version = _registry_text(key, "DisplayVersion")
            if re.fullmatch(r"[0-9][\w.+-]*", version):
                yield root / ("app-" + version) / exe


def _registered_exe(client):
    if os.name != "nt":
        return
    import winreg
    exe = Path(WINDOWS_EXE[client]).name
    labels = {"claude-desktop": {"claude", "claude desktop"}, "cursor": {"cursor", "cursor (user)"},
              "vscode": {"microsoft visual studio code", "microsoft visual studio code (user)"}}
    base = r"Software\Microsoft\Windows\CurrentVersion"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, base + "\\App Paths\\" + exe) as key:
                value = _registry_text(key, "")
                if value:
                    yield Path(value)
        except OSError:
            pass
        try:
            with winreg.OpenKey(hive, base + "\\Uninstall") as parent:
                for index in range(winreg.QueryInfoKey(parent)[0]):
                    try:
                        with winreg.OpenKey(parent, winreg.EnumKey(parent, index)) as key:
                            if _registry_text(key, "DisplayName").lower() in labels[client]:
                                yield from _uninstall_exes(key, client, exe)
                    except OSError:
                        continue
        except OSError:
            pass


def _squirrel_image(path):
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    return (path.name.lower() == "claude.exe" and path.parent.name.lower().startswith("app-")
            and path.parent.parent == local / "AnthropicClaude")


def launch_target(client, *, bundles=None):
    if sys.platform == "darwin" and client in MAC_IDENTITY:
        bundles = mac_bundles(client) if bundles is None else bundles
        if len(bundles) == 1:
            bundle = bundles[0]
            if bundle.parent in (Path("/Applications"), Path.home() / "Applications") and _plain_path(bundle):
                return "mac", str(bundle)
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        if client in STORE:
            family, app, _ = STORE[client]
            if _store_registered(family):
                return "store", family + "!" + app
        if client in WINDOWS_EXE:
            allowed = {local / "Programs" / WINDOWS_EXE[client]}
            if os.environ.get("ProgramFiles"):
                allowed.add(Path(os.environ["ProgramFiles"]) / WINDOWS_EXE[client])
            if client == "claude-desktop":
                allowed.add(local / "AnthropicClaude/Claude.exe")
            if not any(path.parent.is_dir() for path in allowed):
                return None
            for path in _registered_exe(client):
                known = path in allowed or client == "claude-desktop" and _squirrel_image(path)
                if known and path.is_file() and _plain_path(path):
                    return "exe", str(path)
    return None


def _powershell(script):
    binary = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return [str(binary), "-NoProfile", "-NonInteractive", "-Command", script]


def process_images():
    try:
        if sys.platform == "win32":
            from uoink_install_isolation import _process_executable
            import ctypes
            session = ctypes.c_uint32()
            if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
                return []
            exe = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/tasklist.exe"
            result = subprocess.run([str(exe), "/NH", "/FO", "CSV", "/FI", f"SESSION eq {session.value}"], capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=4, check=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            names = {"claude.exe", "chatgpt.exe", "codex.exe", "cursor.exe", "code.exe"}
            return [Path(path) for row in csv.reader(result.stdout.splitlines())
                    if len(row) >= 2 and row[0].lower() in names and row[1].isdigit()
                    if (path := _process_executable(int(row[1])))]
        cmd = ["/bin/ps", "-U", str(os.getuid()), "-o", "comm="]
        result = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=4, check=True)
        return [Path(line.strip()) for line in result.stdout.splitlines() if line.strip()]
    except (OSError, AttributeError, subprocess.SubprocessError):
        return []


def stdio_receipt_name(name, title=None):
    """Distinguish the shared Codex engine when its desktop host can be identified."""
    if not isinstance(name, str) or CLIENTS.get(name.lower()) != "codex":
        return name
    if isinstance(title, str) and title.strip().lower() == "chatgpt":
        return "ChatGPT"
    from uoink_install_isolation import _process_executable
    executable = _process_executable(os.getppid())
    if executable:
        image = Path(executable)
        if sys.platform == "win32" and image.name.lower() in ("chatgpt.exe", "codex.exe"):
            if _in_store_package("codex", image):
                return "ChatGPT"
        if sys.platform == "darwin" and any(parent.name in ("ChatGPT.app", "Codex.app")
                                             for parent in image.parents):
            return "ChatGPT"
    return name


def _in_store_package(client, path):
    family = STORE[client][0]
    name, publisher = family.split("_")
    roots = {Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "WindowsApps",
             Path(path.anchor) / "WindowsApps"}
    return any(part.parent in roots and part.name.lower().startswith(name.lower() + "_")
               and part.name.lower().endswith("_" + publisher) for part in path.parents)


def matches_image(client, target, path):
    if target is None:
        return sys.platform == "win32" and client == "claude-desktop" and _squirrel_image(path) and _plain_path(path)
    kind, value = target
    if kind == "store":
        return path.name.lower() == STORE[client][2].lower() and _in_store_package(client, path)
    if kind == "mac":
        return path.is_relative_to(Path(value) / "Contents/MacOS")
    if client == "claude-desktop" and _squirrel_image(path):
        return _plain_path(path)
    return path == Path(value)


# The target comes from our fixed application inventory, never from the HTTP body.
# Get the process handle before checking its image and keep it through WaitForExit.
_WIN_QUIT = """
$ErrorActionPreference='Stop'
$clock=[Diagnostics.Stopwatch]::StartNew()
$session=(Get-Process -Id $PID).SessionId
$images=ConvertFrom-Json $env:UOINK_RESTART_IMAGES
$name=[IO.Path]::GetFileNameWithoutExtension(@($images)[0])
$processes=@(Get-Process -Name $name -ErrorAction SilentlyContinue | Where-Object {
    try { $_.SessionId -eq $session -and $_.Handle -and $images -contains $_.Path } catch { $false }
})
foreach ($p in $processes) {
    try { if ($p.MainWindowHandle) { [void]$p.CloseMainWindow() } } catch { if (!$p.HasExited) { exit 1 } }
}
$forced=$false
while ($true) {
    $remaining=@($processes | Where-Object { !$_.WaitForExit(0) })
    if (!$remaining.Count) { exit 0 }
    if ($clock.ElapsedMilliseconds -ge 5500) { exit 1 }
    if (!$forced -and $clock.ElapsedMilliseconds -ge 3000 -and $env:UOINK_RESTART_CHAT -eq '1') {
        foreach ($p in $remaining) {
            try { $p.Kill() } catch { if (!$p.HasExited) { exit 1 } }
        }
        $forced=$true
    }
    Start-Sleep -Milliseconds 60
}
"""


def _quit_mac(bundle):
    from AppKit import NSWorkspace
    # NSRunningApplication retains process identity through exit. Compare both
    # the current user's pids and the exact URL before requesting a normal quit.
    deadline = time.monotonic() + 6
    users = subprocess.run(["/bin/ps", "-U", str(os.getuid()), "-o", "pid="],
                           capture_output=True, text=True, check=True, timeout=4)
    pids = {int(value) for value in users.stdout.split() if value.isdecimal()}
    targets = [app for app in NSWorkspace.sharedWorkspace().runningApplications()
               if app.processIdentifier() in pids and app.bundleURL() and str(app.bundleURL().path()) == bundle]
    for app in targets:
        if not app.terminate() and not app.isTerminated():
            raise ValueError("Quit the app fully, then reopen it.")
    while any(not app.isTerminated() for app in targets):
        if time.monotonic() >= deadline:
            raise ValueError("The app is still open.")
        time.sleep(.1)


def operate(client, action):
    target = launch_target(client)
    if not target or action not in ("open", "restart"):
        raise ValueError("Open the app yourself to finish.")
    kind, value = target
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if kind == "mac":
        identifier, team = MAC_IDENTITY[client]
        requirement = f'identifier "{identifier}" and anchor apple generic and certificate leaf[subject.OU] = "{team}"'
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "-R", requirement, value],
                       timeout=10, check=True, **quiet)
        if action == "restart":
            _quit_mac(value)
    elif action == "restart":
        images = sorted({str(path) for path in process_images() if matches_image(client, target, path)})
        if images:
            env = dict(os.environ, UOINK_RESTART_IMAGES=json.dumps(images),
                       UOINK_RESTART_CHAT="1" if client in STORE else "0")
            subprocess.run(_powershell(_WIN_QUIT), env=env, check=True, timeout=8, **quiet)
    if kind == "store":
        os.startfile("shell:AppsFolder\\" + value)
    elif kind == "mac":
        subprocess.run(["/usr/bin/open", "-a", value], timeout=5, check=True, **quiet)
    else:
        subprocess.Popen([value], **quiet)


_lock = threading.Lock()
_operations = {}


def operation(client, action=None):
    if client not in MAC_IDENTITY or action not in (None, "open", "restart"):
        raise ValueError("Unknown app action.")
    with _lock:
        if action is not None and _operations.get(client) != "pending":
            if not launch_target(client):
                raise ValueError("Please open the app yourself.")
            _operations[client] = "pending"

            def run():
                try:
                    operate(client, action)
                    state = "opened"
                except Exception:
                    state = "failed"
                with _lock:
                    _operations[client] = state

            try:
                threading.Thread(target=run, name="uoink-app-open", daemon=True).start()
            except Exception:
                _operations[client] = "failed"
        return _operations.get(client, "idle")
