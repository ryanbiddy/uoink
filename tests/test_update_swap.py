"""An update either finishes or leaves the previous version in place.

Compiles the real installer/uoink.iss over a payload of tiny files and runs the
resulting setup in isolated mode, in a temporary folder. The compiled copy has
its own AppId and writes no shortcuts or uninstall entry. It never contacts port
5179 and never stops a process. The end-to-end cases need Windows and the Inno
Setup compiler (UOINK_TEST_ISCC, or the default install folder).
"""
import ctypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
ISS = (ROOT / 'installer/uoink.iss').read_text(encoding='utf-8')
FILES = ISS.split('\n[Files]', 1)[1].split('\n[Icons]', 1)[0]
# The Windows installer workflow sets UOINK_TEST_ISCC to its pinned compiler. An
# older one that happens to be on a CI image cannot compile this script.
LOCAL = () if os.environ.get('CI') else (r'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
                                         r'C:\Program Files\Inno Setup 6\ISCC.exe')
ISCC = next((p for p in (os.environ.get('UOINK_TEST_ISCC'), *LOCAL) if p and Path(p).is_file()), None)
real_setup = pytest.mark.skipif(os.name != 'nt' or not ISCC, reason='needs Windows and Inno Setup 6')
LOADED = 'python/Lib/site-packages/PIL/_imaging.pyd'


def sources():
    """(path under staging, path under the app or None) for each [Files] line."""
    found = []
    for line in FILES.splitlines():
        if line.startswith('Source:'):
            dest = re.search(r'DestDir: "([^"]*)"', line)
            found.append((re.search(r'Source: "staging\\([^"]+)"', line)[1], dest and dest[1]))
    return found


def test_every_file_goes_through_the_staging_folder_and_the_swap_runs_last():
    *staged, last = sources()
    for source, dest in staged:
        assert dest is None or dest.startswith('{code:ProgramDir}'), source
    # VERSION is already in place then, so the last line only runs the swap.
    assert last == ('VERSION', '{code:SwappedProgramDir}')
    assert ('VERSION', '{code:ProgramDir}') in staged
    assert FILES.strip().splitlines()[-1].endswith('Flags: onlyifdoesntexist')
    # These run before the copy and would take models away from the installed version.
    install_delete = ISS.split('\n[InstallDelete]\n', 1)[1].split('\n[', 1)[0]
    entries = [line for line in install_delete.splitlines() if line.startswith('Type:')]
    assert entries and all(line.endswith('Check: not HasInstalledVersion') for line in entries)


BIG = 'models/embed-bundled/big.bin'


def compile_setup(work, version, *, big=False):
    """The real script, with a stub payload. Every stub names its version."""
    build = work / f'build-{version}-{big}'
    staging = build / 'installer/staging'
    (staging / 'python').mkdir(parents=True)
    for name in ('python.exe', 'pythonw.exe'):
        (staging / 'python' / name).write_text(f'{version} {name}')
    for source, _ in sources():
        names = [source] if '*' not in source else [source.replace('*', 'one.txt'), source.replace('*', 'sub\\two.txt')]
        for name in names:
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'{version} {name}')
    dll = next(Path(sys.base_prefix, 'DLLs').glob('*.pyd'))
    (staging / LOADED).parent.mkdir(parents=True)
    # Trailing bytes keep a DLL loadable and make the two versions differ.
    (staging / LOADED).write_bytes(dll.read_bytes() + version.encode())
    (staging / f'python/Lib/only-in-{version}.txt').write_text(version)
    (staging / 'upgrade_prep.ps1').write_bytes((ROOT / 'installer/upgrade_prep.ps1').read_bytes())
    (staging / 'verify_install.ps1').write_text(
        "param($ExpectedVersion) if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'server.py')) { exit 0 }; exit 1")
    if big:
        # Something for a test to interrupt, after python and before the launchers.
        (staging / BIG).write_bytes(os.urandom(1024 * 1024) * 300)
    text = ISS
    text = re.sub(r'(?m)^(Wizard(Small)?Image\w*|SetupIconFile|SignTool|SignedUninstaller\w*|SignToolRetryCount)=.*\n', '', text)
    text = re.sub(r'(?s)\n\[Icons\].*?(?=\n\[Run\])', '\n', text)
    text = text.replace('Compression=lzma2/max', 'Compression=none').replace('SolidCompression=yes', 'SolidCompression=no')
    text = text.replace('[Setup]\n', '[Setup]\nCreateUninstallRegKey=no\n', 1)
    text = re.sub(r'#define AppVersion .*', f'#define AppVersion "{version}"', text)
    text = text.replace('8F3E1B27-9C6A-4E5D-A2B8-7D4C1E0F93A5', str(uuid.uuid4()).upper())
    script = build / 'installer/uoink.iss'
    script.write_text(text, encoding='utf-8')
    result = subprocess.run([ISCC, '/Q', str(script)], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    return build / f'build/Uoink-Setup-{version}.exe'


@pytest.fixture(scope='module')
def setups(tmp_path_factory):
    work = tmp_path_factory.mktemp('setups')
    return {'1.0.0': compile_setup(work, '1.0.0'), '2.0.0': compile_setup(work, '2.0.0'),
            'slow 2.0.0': compile_setup(work, '2.0.0', big=True)}


class Install:
    def __init__(self, tmp_path, setups):
        self.setups, self.root, self.app = setups, tmp_path, tmp_path / 'app with space'
        (tmp_path / 'profile').mkdir(parents=True)
        self.runs = 0

    def start(self, version, mode='/VERYSILENT'):
        self.runs += 1
        self.log = self.root / f'setup-{self.runs}.log'
        return subprocess.Popen(
            f'"{self.setups[version]}" {mode} /SUPPRESSMSGBOXES /NORESTART /ISOLATED=1 /DIR="{self.app}" '
            f'/PROFILE="{self.root / "profile"}" /PORT=18099 /NOCLOSEAPPLICATIONS /NORESTARTAPPLICATIONS '
            f'/TASKS="" /LOG="{self.log}"')

    def run(self, version, mode='/VERYSILENT'):
        return self.start(version, mode).wait(timeout=120)

    def log_text(self):
        return self.log.read_text(encoding='utf-8-sig', errors='replace')

    def tree(self):
        """Every program file and its bytes. Uninstaller and data files are not the version."""
        return {path.relative_to(self.app).as_posix(): path.read_bytes()
                for path in self.app.rglob('*') if path.is_file()
                and not path.name.startswith('unins') and path.name not in ('isolated-install.json', 'index.db', '.updated-files', '.update-lock')}

    def previous(self):
        """The tree while a copy is running beside it."""
        return {k: v for k, v in self.tree().items() if not k.startswith('.new-version/')}

    def leftovers(self):
        return sorted(path.name for path in self.app.iterdir()
                      if path.name.startswith(('.old-', '.new-', '.update-')))


@pytest.fixture
def installed(tmp_path, setups):
    install = Install(tmp_path, setups)
    assert install.run('1.0.0') == 0, install.log_text()[-2000:]
    (install.app / 'index.db').write_text('library')
    assert install.leftovers() == []
    return install


@pytest.fixture(scope='module')
def clean_2(tmp_path_factory, setups):
    install = Install(tmp_path_factory.mktemp('clean'), setups)
    assert install.run('2.0.0') == 0, install.log_text()[-2000:]
    return install.tree()


def hold(code, *args, cwd=None):
    """A separate process that owns the handle until it is killed."""
    process = subprocess.Popen([sys.executable, '-c', code + '\nprint("ready", flush=True)\nimport time; time.sleep(300)',
                                *map(str, args)], stdout=subprocess.PIPE, cwd=cwd)
    assert process.stdout.readline().strip() == b'ready'
    return process


def close(process):
    process.kill()
    process.wait()


LOAD = '''import ctypes, sys
load = ctypes.WinDLL('kernel32').LoadLibraryExW
load.restype = ctypes.c_void_p
assert load(sys.argv[1], None, 1)'''


@real_setup
def test_update_with_nothing_open_matches_a_clean_install(installed, clean_2):
    assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
    assert installed.tree() == clean_2
    assert installed.leftovers() == []
    assert (installed.app / 'index.db').read_text() == 'library'


@real_setup
def test_update_completes_while_a_program_has_our_library_loaded(installed, clean_2):
    # Before the fix: "DeleteFile failed; code 5", exit 5 and a mix of versions.
    holder = hold(LOAD, installed.app / LOADED)
    try:
        assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
        assert {k: v for k, v in installed.tree().items() if not k.startswith('.old-version/')} == clean_2
        assert holder.poll() is None
        assert installed.leftovers() == ['.old-version']
    finally:
        close(holder)
    # The next setup run removes what the program still had loaded.
    assert installed.run('2.0.0') == 0
    assert installed.tree() == clean_2 and installed.leftovers() == []


@real_setup
def test_update_completes_while_a_program_works_in_the_python_folder(installed, clean_2):
    holder = hold('pass', cwd=installed.app / 'python')
    try:
        assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
        assert installed.tree() == clean_2 and installed.leftovers() == []
    finally:
        close(holder)


@real_setup
def test_python_exe_leaves_first_so_a_stopped_server_stays_stopped(installed, clean_2):
    # uoink_mcp.py keeps a file in the python folder open, and AI apps restart it at
    # once. An ordinary setup stops it after python.exe is gone. An isolated one never
    # stops a process, so this one ends by itself at that moment.
    holder = hold('''import os, sys, threading, time
f = open(sys.argv[2])
def leave():
    while os.path.exists(sys.argv[1]): time.sleep(0.05)
    os._exit(0)
threading.Thread(target=leave).start()''', installed.app / 'python/python.exe', installed.app / 'python/one.txt')
    try:
        assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
        assert holder.wait(timeout=5) == 0
        assert installed.tree() == clean_2 and installed.leftovers() == []
    finally:
        close(holder)
    body = ISS.split('procedure SwapInNewVersion();', 1)[1].split('\nend;', 1)[0]
    assert body.index("MoveItem('python\\pythonw.exe'") < body.index('StopInstalledPython();') < body.index('MoveItem(Names[I]')


@real_setup
def test_file_that_cannot_move_leaves_the_old_version_and_names_the_program(installed):
    before = installed.tree()
    # Python's open() does not share delete access, so Windows refuses the rename.
    holder = hold('import sys; f = open(sys.argv[1])', installed.app / 'uoink_core/one.txt')
    try:
        assert installed.run('2.0.0') != 0
    finally:
        close(holder)
    assert installed.tree() == before
    assert installed.leftovers() == []
    log = installed.log_text()
    assert 'Uoink was not updated. Your current version is still installed.' in log
    assert re.search(r'Close .*[Pp]ython.*, then run the update again\.', log)


def wait_for(process, condition):
    deadline = time.monotonic() + 60
    while not condition():
        assert time.monotonic() < deadline and process.poll() is None
        time.sleep(0.001)


@real_setup
def test_stopped_copy_never_touches_the_old_version(installed):
    before = installed.tree()
    process = installed.start('slow 2.0.0')
    # A folder where setup must write a file stops the copy after most of it.
    wait_for(process, (installed.app / '.new-version/server.py').exists)
    assert installed.previous() == before
    (installed.app / '.new-version/stop-server.ps1').mkdir()
    assert process.wait(timeout=120) != 0
    assert 'Rolling back changes' in installed.log_text()
    assert installed.tree() == before
    assert installed.leftovers() == []


@real_setup
def test_setup_killed_during_the_copy_leaves_the_old_version(installed, clean_2):
    before = installed.tree()
    process = installed.start('slow 2.0.0')
    wait_for(process, (installed.app / '.new-version/server.py').exists)
    kill_setup(process, installed.log)
    assert installed.previous() == before
    assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
    assert installed.tree() == clean_2 and installed.leftovers() == []


def kill_setup(process, log):
    # Setup runs a second copy of itself. End those two and nothing else.
    subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                    'Get-CimInstance Win32_Process -Filter "ParentProcessId=$env:SETUP" | '
                    "Where-Object { $_.Name -like 'Uoink-Setup-*.tmp' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                   env={**os.environ, 'SETUP': str(process.pid)}, capture_output=True, timeout=60)
    process.kill()
    process.wait()
    deadline = time.monotonic() + 20
    while True:  # the inner setup process holds its log until it is gone
        try:
            os.rename(log, log)
            return
        except OSError:
            assert time.monotonic() < deadline
            time.sleep(0.1)


@real_setup
@pytest.mark.parametrize('steps', [1, 9, 60, 10**6])
def test_update_cut_off_during_the_swap_is_undone_exactly(installed, clean_2, steps):
    """The state a power cut leaves after the first N renames."""
    before = installed.tree()
    new = Install(installed.root / 'other', installed.setups)
    assert new.run('2.0.0') == 0
    staged = installed.app / '.new-version'
    shutil.copytree(new.app, staged, ignore=shutil.ignore_patterns('unins*', 'isolated-*'))
    names = ['python', *(n for n in os.listdir(staged) if n not in ('python', 'models')),
             *('models\\' + n for n in os.listdir(staged / 'models'))]
    journal = [('python\\' + n, '.old-version\\1\\.started\\' + n) for n in ('python.exe', 'pythonw.exe')]
    journal += [(n, '.old-version\\1\\' + n) for n in names]
    journal += [('.new-version\\' + n, n) for n in reversed(names)]
    journal = journal[:steps]
    for source, dest in journal:
        if (installed.app / source).exists():
            (installed.app / dest).parent.mkdir(parents=True, exist_ok=True)
            os.rename(installed.app / source, installed.app / dest)
    (installed.app / '.update-journal').write_text(''.join(f'{a}|{b}\n' for a, b in journal))
    assert installed.tree() != before
    # An open file in the staging folder stops this run right after the repair.
    (staged / 'held.txt').write_text('')
    holder = hold('import sys; f = open(sys.argv[1])', staged / 'held.txt')
    try:
        assert installed.run('2.0.0') != 0
        assert 'the previous version is back in place' in installed.log_text()
        assert installed.previous() == before
    finally:
        close(holder)
    assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
    assert installed.tree() == clean_2 and installed.leftovers() == []
    assert (installed.app / 'index.db').read_text() == 'library'


@real_setup
def test_second_setup_at_the_same_time_stops_and_changes_nothing(installed, clean_2):
    first = installed.start('slow 2.0.0')
    wait_for(first, (installed.app / '.new-version/server.py').exists)
    first_log = installed.log
    assert installed.run('2.0.0') != 0
    assert 'Another Uoink setup is already updating this folder' in installed.log_text()
    assert first.wait(timeout=120) == 0, first_log.read_text(encoding='utf-8-sig')[-2000:]
    (installed.app / BIG).unlink()
    assert installed.tree() == clean_2 and installed.leftovers() == []
