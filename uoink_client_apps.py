"""Find desktop app launches and carry out an explicit Open or Restart click."""
from __future__ import annotations

import os
import json
import csv
from pathlib import Path
import plistlib
import subprocess
import sys
import threading
import time

import uoink_setup_status as setup
from uoink_usage import CLIENTS


def rotate_receipts(root, version, atomic_write, *, startup=False):
    """Caller holds the shared receipt lock. Keep just the preceding release."""
    path = root / setup.FILENAME
    data = setup._read(path)
    previous = data.get("helper_version")
    if previous == version:
        return
    if previous and not startup:
        def release_number(value):
            return tuple(map(int, value.split("-", 1)[0].split("+", 1)[0].split(".")))
        if release_number(previous) > release_number(version):
            raise ValueError("The running stdio client belongs to an older release.")
    if not previous and data.get("clients"):
        try:
            previous = (root / setup.COMPLETE).read_text(encoding="utf-8").strip()
        except OSError:
            pass
        if previous == version:
            data["helper_version"] = version
            atomic_write(path, json.dumps(data), root=root)
            return
    data.update(helper_version=version, previous_version=previous,
                previous_clients=data.get("clients", {}) if previous else {}, clients={})
    atomic_write(path, json.dumps(data), root=root)


def reconnect_ids(root):
    data = setup._read(root / setup.FILENAME)
    def ids(key):
        clients = data.get(key, {})
        if not isinstance(clients, dict):
            return set()
        return {client for name in clients if (client := CLIENTS.get(name.lower()))}
    return ids("previous_clients") - ids("clients")


STORE = {
    "claude-desktop": ("Claude_pzs8sxrjxfjjc", "Claude", "Claude.exe"),
    "codex": ("OpenAI.Codex_2p2nqsd0c76g0", "App", "ChatGPT.exe"),
}
MAC = {"claude-desktop": "Claude", "codex": "Codex", "cursor": "Cursor", "vscode": "Visual Studio Code"}
WINDOWS_EXE = {"claude-desktop": "Claude/Claude.exe", "cursor": "cursor/Cursor.exe",
               "vscode": "Microsoft VS Code/Code.exe"}


def launch_target(client):
    """Only trusted, app-specific locations can supply a restart command."""
    home = Path.home()
    if sys.platform == "darwin" and client in MAC:
        for root in (home / "Applications", Path("/Applications")):
            for name in (("ChatGPT", "Codex") if client == "codex" else (MAC[client],)):
                bundle = root / (name + ".app")
                if not bundle.is_dir():
                    continue
                if name == "ChatGPT":
                    try:
                        with (bundle / "Contents/Info.plist").open("rb") as stream:
                            if plistlib.load(stream).get("CFBundleIdentifier") != "com.openai.codex":
                                continue
                    except (OSError, ValueError, plistlib.InvalidFileException):
                        continue
                return ("mac", str(bundle))
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
        if client in STORE:
            family, app, _ = STORE[client]
            if (local / "Packages" / family).is_dir():
                return ("store", family + "!" + app)
        if client in WINDOWS_EXE:
            paths = [local / "Programs" / WINDOWS_EXE[client]]
            if os.environ.get("ProgramFiles"):
                paths.append(Path(os.environ["ProgramFiles"]) / WINDOWS_EXE[client])
            if client == "claude-desktop":
                paths.extend(sorted((local / "AnthropicClaude").glob("app-*/claude.exe"),
                                    key=lambda path: path.stat().st_mtime, reverse=True))
                paths.append(local / "AnthropicClaude/Claude.exe")
            return next((("exe", str(path)) for path in paths if path.is_file()), None)
    return None


def _powershell(script):
    binary = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return [str(binary), "-NoProfile", "-NonInteractive", "-Command", script]


def process_images():
    try:
        if sys.platform == "win32":
            from uoink_install_isolation import _process_executable
            exe = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/tasklist.exe"
            result = subprocess.run([str(exe), "/NH", "/FO", "CSV"], capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=4, check=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            names = {"claude.exe", "chatgpt.exe", "codex.exe", "cursor.exe", "code.exe"}
            return [Path(path) for row in csv.reader(result.stdout.splitlines())
                    if len(row) >= 2 and row[0].lower() in names and row[1].isdigit()
                    if (path := _process_executable(int(row[1])))]
        cmd = ["/bin/ps", "-axo", "comm="]
        result = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=4, check=True)
        return [Path(line.strip()) for line in result.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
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
        return False
    kind, value = target
    if kind == "store":
        return path.name.lower() == STORE[client][2].lower() and _in_store_package(client, path)
    if kind == "mac":
        return path.is_relative_to(Path(value) / "Contents/MacOS")
    return path == Path(value)


# The target comes from our fixed application inventory, never from the HTTP body.
# Get the process handle before checking its image and keep it through WaitForExit.
_WIN_QUIT = """
$ErrorActionPreference='Stop'
$image=$env:UOINK_RESTART_IMAGE
$processes=@(Get-Process -Name ([IO.Path]::GetFileNameWithoutExtension($image)) -ErrorAction SilentlyContinue |
    Where-Object { $_.Handle -and $_.Path -eq $image })
foreach ($p in $processes) { if ($p.MainWindowHandle) { [void]$p.CloseMainWindow() } }
foreach ($p in $processes) {
    if (!$p.HasExited -and !$p.WaitForExit(1500)) {
        if ($env:UOINK_RESTART_CHAT -ne '1') { exit 1 }
        $p.Kill()
        if (!$p.WaitForExit(2500)) { exit 1 }
    }
}
"""


def operate(client, action):
    target = launch_target(client)
    if not target or action not in ("open", "restart"):
        raise ValueError("Open the app yourself to finish.")
    kind, value = target
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    images = [path for path in process_images() if matches_image(client, target, path)]
    if action == "restart" and images:
        if kind == "mac":
            app = Path(value).stem
            subprocess.run(["/usr/bin/osascript", "-e", f'quit app "{app}"'], check=True, timeout=8, **quiet)
            deadline = time.monotonic() + 5
            while any(matches_image(client, target, path) for path in process_images()):
                if time.monotonic() >= deadline:
                    raise ValueError("The app is still open.")
                time.sleep(.15)
        else:
            for image in set(images):
                env = dict(os.environ, UOINK_RESTART_IMAGE=str(image),
                           UOINK_RESTART_CHAT="1" if client in STORE else "0")
                subprocess.run(_powershell(_WIN_QUIT), env=env, check=True, timeout=9, **quiet)
    if kind == "store":
        os.startfile("shell:AppsFolder\\" + value)
    elif kind == "mac":
        subprocess.run(["/usr/bin/open", "-a", value], timeout=5, check=True, **quiet)
    else:
        subprocess.Popen([value], **quiet)


_lock = threading.Lock()
_operations = {}


def operation(client, action=None):
    if client not in MAC or action not in (None, "open", "restart"):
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
                except (ValueError, OSError, subprocess.SubprocessError):
                    state = "failed"
                with _lock:
                    _operations[client] = state

            threading.Thread(target=run, name="uoink-app-open", daemon=True).start()
        return _operations.get(client, "idle")
