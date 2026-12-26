"""Update a real, ordinary Windows install while an AI app is connected to it.

    python scripts/check_windows_update.py OLD_SETUP NEW_SETUP STAGED_FILES_SHA256

For a disposable machine only, such as a GitHub runner. It installs Uoink in the
default folder, uses port 5179 and stops Uoink processes, so it refuses to start
anywhere else. tests/test_update_swap.py covers the same swap in isolation.
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.request

APP = Path(os.environ.get('LOCALAPPDATA', '.')) / 'Uoink'
OUR_FILES = ('.new-version', '.old-version', '.update-journal', '.update-lock')
LOAD_LIBRARY = '''import ctypes, sys, time
load = ctypes.WinDLL('kernel32').LoadLibraryExW
load.restype = ctypes.c_void_p
print('ready' if load(sys.argv[1], None, 1) else 'failed', flush=True)
time.sleep(3600)'''
OPEN_FILE = '''import sys, time
f = open(sys.argv[1])
print('ready', flush=True)
time.sleep(3600)'''


def say(*words):
    print(time.strftime('%H:%M:%S'), *words, flush=True)


def check(condition, message):
    if not condition:
        raise SystemExit(f'FAILED: {message}')
    say('ok:', message)


def start_setup(path, mode, label):
    log = Path(os.environ['RUNNER_TEMP']) / f'{label}.log'
    return subprocess.Popen(f'"{path}" {mode} /SUPPRESSMSGBOXES /NORESTART /LOG="{log}"'), log


def setup(path, mode, label):
    started = time.monotonic()
    process, log = start_setup(path, mode, label)
    code = process.wait(timeout=1200)
    say(f'{label}: exit {code} after {time.monotonic() - started:.0f} s')
    for line in log.read_text('utf-8-sig', 'replace').splitlines():
        if any(word in line for word in ('Update:', 'PrepareToInstall:', 'was not updated', 'Close ', 'verification', 'Rolling')):
            print('   ', line[:240], flush=True)
    return code


def health(seconds, version):
    """The helper's answer, once it is this version."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen('http://127.0.0.1:5179/health', timeout=2) as answer:
                found = json.load(answer)
                if found.get('version') == version:
                    return found
        except (OSError, ValueError):
            pass
        time.sleep(1)
    return None


def digest(path):
    with path.open('rb') as data:
        return hashlib.file_digest(data, 'sha256').hexdigest()


def program_files(names):
    return {name: digest(APP / name) if (APP / name).is_file() else None for name in names}


def hold(code, path):
    process = subprocess.Popen([sys.executable, '-c', code, str(path)], stdout=subprocess.PIPE, cwd=os.environ['RUNNER_TEMP'])
    check(process.stdout.readline().strip() == b'ready', f'another program holds {path.name}')
    return process


class ConnectedApp(threading.Thread):
    """Keeps uoink_mcp.py running and starts it again when it ends, like Claude or Codex."""

    def __init__(self):
        super().__init__(daemon=True)
        self.process, self.going, self.answered = None, True, None

    def run(self):
        hello = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'check', 'version': '1'}}}
        while self.going:
            try:
                process = self.process = subprocess.Popen([str(APP / 'python/python.exe'), str(APP / 'uoink_mcp.py')],
                                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                process.stdin.write(json.dumps(hello).encode() + b'\n')
                process.stdin.flush()
                line = process.stdout.readline()
                if line:
                    self.answered = process, json.loads(line)['result']['serverInfo']['version']
                process.wait()
            except OSError:
                pass
            time.sleep(0.5)

    def connected(self, version, seconds=60):
        """The process that is running now is the one that gave this version."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.answered:
                process, answer = self.answered
                if process is self.process and process.poll() is None and answer == version:
                    return True
            time.sleep(0.5)
        return False

    def stop(self):
        self.going = False
        self.process.kill()


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.name != 'nt':
        raise SystemExit('Only for a disposable GitHub Windows runner: this replaces the installed Uoink.')
    old_setup, new_setup, inventory = map(Path, sys.argv[1:])
    new = Path(__file__).resolve().parents[1].joinpath('VERSION').read_text().strip()
    new_files = {}
    for line in inventory.read_text(encoding='utf-8').splitlines():
        value, name = line.split('  ', 1)
        new_files[name] = value

    check(not APP.exists(), 'Uoink is not installed yet')
    check(setup(old_setup, '/VERYSILENT', 'install-published') == 0, 'the published version installed')
    old = (APP / 'VERSION').read_text().strip()
    check(old != new, f'the update is from {old} to {new}')
    first = health(120, old)
    check(first, 'its helper answers')
    check((APP / 'token.txt').is_file() and (APP / 'index.db').is_file(), 'the library exists')
    token = (APP / 'token.txt').read_bytes()
    user_model = APP / 'models/downloaded-by-user/model.bin'
    user_model.parent.mkdir(parents=True)
    user_model.write_bytes(b'model')
    before = program_files(new_files)

    app = ConnectedApp()
    app.start()
    check(app.connected(old), 'an AI app is connected')

    # Someone ends setup, or the computer turns off, during the long copy.
    process, _ = start_setup(new_setup, '/VERYSILENT', 'ended-update')
    deadline = time.monotonic() + 300
    while not (APP / '.new-version/server.py').exists():
        if process.poll() is not None or time.monotonic() > deadline:
            raise SystemExit('FAILED: the copy never started')
        time.sleep(0.05)
    subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
    process.wait()
    check(program_files(new_files) == before, 'ending setup during the copy changes no installed file')
    now = health(5, old)
    check(now and now['pid'] == first['pid'], 'the same helper never stopped')
    check(app.connected(old, 5), 'the AI app is still connected')

    # A program that keeps one file open without sharing it stops the update.
    holder = hold(OPEN_FILE, APP / 'server.py')
    check(setup(new_setup, '/VERYSILENT', 'blocked-update') != 0, 'a blocked update reports failure')
    holder.kill()
    check(program_files(new_files) == before, 'every file of the installed version is unchanged')
    check(not [name for name in OUR_FILES if (APP / name).exists()], 'no update files are left')
    now = health(120, old)
    check(now and now['pid'] != first['pid'], 'the installed helper was started again')
    check(app.connected(old), 'the AI app is connected again')

    # What Update now runs, with the AI app connected and a library loaded elsewhere.
    library = next((APP / 'python/Lib/site-packages/PIL').glob('_imaging.cp*.pyd'))
    holder = hold(LOAD_LIBRARY, library)
    check(setup(new_setup, '/SILENT', 'update') == 0, 'the update finished')
    check(holder.poll() is None, 'the other program kept running')
    installed = program_files(new_files)
    # Setup leaves these two out on purpose.
    wrong = [name for name in new_files if installed[name] != new_files[name]
             and name != 'upgrade_prep.ps1' and not name.startswith('installer-assets/')]
    check(not wrong, f'all {len(new_files)} files are the new ones {wrong[:5]}')
    check(health(120, new), 'the new helper answers')
    check(app.connected(new), 'the AI app is connected to the new version')
    check((APP / 'token.txt').read_bytes() == token and user_model.is_file(), 'the token and a downloaded model are kept')
    holder.kill()

    # A second run removes what the other program still had loaded.
    check(setup(new_setup, '/SILENT', 'second-run') == 0, 'running setup again finished')
    check(not [name for name in OUR_FILES if (APP / name).exists()], 'no update files are left')
    check(health(120, new), 'the helper answers')

    app.stop()
    code = subprocess.run(f'"{APP / "unins000.exe"}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART', timeout=600).returncode
    deadline = time.monotonic() + 60
    while (APP / 'python').exists() and time.monotonic() < deadline:
        time.sleep(1)
    check(code == 0, 'uninstall finished')
    left = [name for name in new_files if (APP / name).exists()]
    check(not left, f'uninstall removed every program file {left[:5]}')
    check((APP / 'index.db').is_file() and user_model.is_file(), 'uninstall kept the library')


if __name__ == '__main__':
    main()
