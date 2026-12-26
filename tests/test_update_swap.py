"""An update either finishes or leaves the previous version in place.

Compiles the real installer/uoink.iss over a payload of tiny files and runs the
resulting setup in isolated mode, in a temporary folder. The compiled copy has
its own AppId, writes no shortcuts and its uninstall entry is removed at the end. It never contacts port
5179 and never stops a process. The end-to-end cases need Windows and the Inno
Setup compiler (UOINK_TEST_ISCC, or the default install folder).
"""
import ctypes
import hashlib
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
sys.path.insert(0, str(ROOT / 'installer'))
import write_payload  # noqa: E402
ISS = (ROOT / 'installer/uoink.iss').read_text(encoding='utf-8')
FILES = ISS.split('\n[Files]', 1)[1].split('\n[Icons]', 1)[0]
# The Windows installer workflow sets UOINK_TEST_ISCC to its pinned compiler. An
# older one that happens to be on a CI image cannot compile this script.
LOCAL = () if os.environ.get('CI') else (r'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
                                         r'C:\Program Files\Inno Setup 6\ISCC.exe')
ISCC = next((p for p in (os.environ.get('UOINK_TEST_ISCC'), *LOCAL) if p and Path(p).is_file()), None)
CSC = Path(os.environ.get('WINDIR', ''), 'Microsoft.NET/Framework64/v4.0.30319/csc.exe')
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
    # First in the solid archive, or setup unpacks everything to reach them.
    assert staged[:2] == [('upgrade_prep.ps1', None), ('payload.txt', None)]
    for source, dest in staged:
        assert dest is None or dest.startswith('{code:ProgramDir}') or source == 'topics.json', source
    # VERSION is already in place then, so the last line only runs the swap.
    assert last == ('VERSION', '{code:SwappedProgramDir}')
    assert ('VERSION', '{code:ProgramDir}') in staged
    assert FILES.strip().splitlines()[-1].endswith('Flags: onlyifdoesntexist')


def test_nothing_deletes_a_folder_that_can_hold_files_of_a_person():
    # Settings edits topics.json. People add packages to Uoink's Python.
    assert 'topics.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall' in FILES
    assert '\n[InstallDelete]' not in ISS
    entries = ISS.split('\n[UninstallDelete]\n', 1)[1].split('\n[', 1)[0].splitlines()
    assert not [line for line in entries if line.startswith('Type:') and ('python' in line or '{app}"' in line)]


BIG = 'models/embed-bundled/big.bin'


APP_ID = str(uuid.uuid4()).upper()


def compile_setup(work, version, *, big=False, broken=False, old=False):
    """The real script, with a stub payload. Every stub names its version.

    old: what the uninstaller of 3.22.0 and earlier deletes, whoever put it there."""
    build = work / f'build-{version}-{big}-{broken}-{old}'
    staging = build / 'installer/staging'
    (staging / 'python').mkdir(parents=True)
    # Setup runs these: a program that ends at once and reports success. Two compiles differ.
    if not (work / 'ok.exe').exists():
        (work / 'ok.cs').write_text('class P { static int Main() { return 0; } }')
        subprocess.run([CSC, '/nologo', f'/out:{work / "ok.exe"}', str(work / 'ok.cs')], check=True, capture_output=True, timeout=60)
    for name in ('python.exe', 'pythonw.exe'):
        (staging / 'python' / name).write_bytes(b'' if broken else (work / 'ok.exe').read_bytes() + version.encode())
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
    (staging / 'python/python313.dll').write_text(version)
    model = staging / f'models/whisper-bundled/revision-{version}/model.bin'
    model.parent.mkdir(parents=True)
    model.write_text(version)
    if big:
        # Something for a test to interrupt, after python and before the launchers.
        (staging / BIG).write_bytes(os.urandom(1024 * 1024) * 300)
    write_payload.write(staging)
    text = ISS
    if old:
        text = text.replace('Flags: onlyifdoesntexist uninsneveruninstall', 'Flags: ignoreversion')
        text = text.replace('UninstallLogMode=overwrite', 'UninstallLogMode=append')
        text = text.replace('\n[UninstallDelete]\n', '\n[UninstallDelete]\nType: filesandordirs; Name: "{app}\\python\\Lib\\site-packages"\n')
    text = re.sub(r'(?m)^(Wizard(Small)?Image\w*|SetupIconFile|SignTool|SignedUninstaller\w*|SignToolRetryCount)=.*\n', '', text)
    text = re.sub(r'(?s)\n\[Icons\].*?(?=\n\[Run\])', '\n', text)
    text = text.replace('Compression=lzma2/max', 'Compression=none').replace('SolidCompression=yes', 'SolidCompression=no')
    text = re.sub(r'#define AppVersion .*', f'#define AppVersion "{version}"', text)
    text = text.replace('8F3E1B27-9C6A-4E5D-A2B8-7D4C1E0F93A5', APP_ID)
    script = build / 'installer/uoink.iss'
    script.write_text(text, encoding='utf-8')
    result = subprocess.run([ISCC, '/Q', str(script)], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    return build / f'build/Uoink-Setup-{version}.exe'


@pytest.fixture(scope='module')
def setups(tmp_path_factory):
    work = tmp_path_factory.mktemp('setups')
    yield {'1.0.0': compile_setup(work, '1.0.0'), '2.0.0': compile_setup(work, '2.0.0'),
            'slow 2.0.0': compile_setup(work, '2.0.0', big=True),
            'old 1.0.0': compile_setup(work, '1.0.0', old=True),
            'build 1.0.0': work / 'build-1.0.0-False-False-False/installer/staging',
            'build 2.0.0': work / 'build-2.0.0-False-False-False/installer/staging',
            'broken 2.0.0': compile_setup(work, '2.0.0', broken=True)}
    import winreg
    key = 'Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{' + APP_ID + '}_is1'
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
    except FileNotFoundError:
        pass


class Install:
    def __init__(self, tmp_path, setups):
        self.setups, self.root, self.app = setups, tmp_path, tmp_path / 'app with space'
        (tmp_path / 'profile').mkdir(parents=True)
        self.runs = 0

    def command(self, version, mode):
        self.runs += 1
        self.log = self.root / f'setup-{self.runs}.log'
        return (
            f'"{self.setups[version]}" {mode} /SUPPRESSMSGBOXES /NORESTART /ISOLATED=1 /DIR="{self.app}" '
            f'/PROFILE="{self.root / "profile"}" /PORT=18099 /NOCLOSEAPPLICATIONS /NORESTARTAPPLICATIONS '
            f'/TASKS="" /LOG="{self.log}"')

    def start(self, version, mode='/VERYSILENT'):
        return subprocess.Popen(self.command(version, mode))

    def run(self, version, mode='/VERYSILENT'):
        return self.start(version, mode).wait(timeout=120)

    def log_text(self):
        return self.log.read_text(encoding='utf-8-sig', errors='replace')

    def tree(self, *skip):
        """Every program file and its bytes. Uninstaller and data files are not the version.

        Inno keeps the next uninstaller as is-*.tmp beside the old one until setup succeeds."""
        return {path.relative_to(self.app).as_posix(): path.read_bytes()
                for path in self.app.rglob('*') if path.is_file()
                and path.relative_to(self.app).parts[0] not in skip
                and not re.fullmatch(r'unins.*|is-\w+\.tmp', path.name) and path.name not in (
                    'isolated-install.json', 'index.db', 'topics.json', '.installed-files', '.update-lock', '.made-by-setup')}

    def previous(self):
        """The tree while a copy is running beside it."""
        return self.tree('.new-version')

    def uninstall(self):
        subprocess.run(f'"{self.app / "unins000.exe"}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART', timeout=120, check=True)
        deadline = time.monotonic() + 30
        # It reports success before its last step. The lock is released after that.
        while any((self.app / name).exists() for name in ('unins000.exe', '.update-lock')) and time.monotonic() < deadline:
            time.sleep(0.2)
        return {p.relative_to(self.app).as_posix(): p.read_text() for p in self.app.rglob('*') if p.is_file()}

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
def updated(tmp_path_factory, setups):
    install = Install(tmp_path_factory.mktemp('clean'), setups)
    assert install.run('2.0.0') == 0, install.log_text()[-2000:]
    setups['clean 2.0.0'] = install.app
    # An update leaves modules that only the old version had, but never two models.
    return {**install.tree(), 'python/Lib/only-in-1.0.0.txt': b'1.0.0'}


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
def test_update_with_nothing_open_matches_a_clean_install(installed, updated):
    (installed.app / 'topics.json').write_text('edited in Settings')
    assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
    assert installed.tree() == updated
    assert installed.leftovers() == []
    assert (installed.app / 'index.db').read_text() == 'library'
    assert (installed.app / 'topics.json').read_text() == 'edited in Settings'


@real_setup
def test_update_completes_while_a_program_has_our_library_loaded(installed, updated):
    # Before the fix: "DeleteFile failed; code 5", exit 5 and a mix of versions.
    holder = hold(LOAD, installed.app / LOADED)
    try:
        assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
        assert installed.tree('.old-version') == updated
        assert holder.poll() is None
        assert installed.leftovers() == ['.old-version']
    finally:
        close(holder)
    # The next setup run removes what the program still had loaded.
    assert installed.run('2.0.0') == 0
    assert installed.tree() == updated and installed.leftovers() == []


@real_setup
def test_update_completes_while_a_program_works_in_the_python_folder(installed, updated):
    holder = hold('pass', cwd=installed.app / 'python')
    try:
        assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
        assert installed.tree() == updated and installed.leftovers() == []
    finally:
        close(holder)


SERVER = """class P { static void Main(string[] a) {
    using (new System.IO.FileStream(a[0], System.IO.FileMode.Open, System.IO.FileAccess.Read, System.IO.FileShare.ReadWrite)) {
        System.Console.WriteLine("ready");
        while (System.IO.File.Exists(a[1])) System.Threading.Thread.Sleep(50); } } }"""


@real_setup
def test_python_exe_leaves_first_so_a_stopped_server_stays_stopped(installed, updated):
    # uoink_mcp.py keeps a file in the python folder open, and AI apps restart it at
    # once. An ordinary setup stops it after python.exe is gone. An isolated one never
    # stops a process, so this one ends by itself at that moment.
    python = installed.app / 'python/python.exe'
    (installed.root / 'server.cs').write_text(SERVER)
    subprocess.run([CSC, '/nologo', f'/out:{python}', str(installed.root / 'server.cs')], check=True, capture_output=True, timeout=60)
    server = subprocess.Popen([python, installed.app / 'python/one.txt', python], stdout=subprocess.PIPE)
    try:
        assert server.stdout.readline().strip() == b'ready'
        assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
        assert server.wait(timeout=5) == 0
        assert installed.tree() == updated and installed.leftovers() == []
    finally:
        close(server)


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
    # Setup looked before it stopped or moved anything.
    assert 'could not move' not in log and 'is back in place' not in log


class PrivateDesktop:
    """Runs a program where its windows never show on the screen of whoever runs the tests."""

    def __init__(self):
        from ctypes import wintypes as w
        self.w, self.user, self.kernel = w, ctypes.WinDLL('user32'), ctypes.WinDLL('kernel32')
        self.name = f'uoink-test-{os.getpid()}'
        self.user.CreateDesktopW.restype = w.HANDLE
        self.user.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPVOID, w.DWORD, w.DWORD, w.LPVOID]
        self.handle = self.user.CreateDesktopW(self.name, None, None, 0, 0x10000000, None)
        assert self.handle, 'no private desktop'

    def start(self, command):
        w = self.w

        class StartupInfo(ctypes.Structure):
            _fields_ = [('cb', w.DWORD), ('reserved', w.LPWSTR), ('desktop', w.LPWSTR), ('title', w.LPWSTR),
                        ('numbers', w.DWORD * 8), ('words', w.WORD * 2), ('handles', w.HANDLE * 4)]

        class ProcessInfo(ctypes.Structure):
            _fields_ = [('process', w.HANDLE), ('thread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]

        info, self.info = StartupInfo(desktop=self.name), ProcessInfo()
        info.cb = ctypes.sizeof(info)
        assert self.kernel.CreateProcessW(None, ctypes.create_unicode_buffer(command), None, None, False, 0,
                                          None, None, ctypes.byref(info), ctypes.byref(self.info))

    def exit_code(self, milliseconds):
        """None while it runs."""
        self.kernel.WaitForSingleObject.argtypes = [self.w.HANDLE, self.w.DWORD]
        if self.kernel.WaitForSingleObject(self.info.process, milliseconds):
            return None
        code = self.w.DWORD()
        self.kernel.GetExitCodeProcess(self.w.HANDLE(self.info.process), ctypes.byref(code))
        return code.value

    def boxes(self):
        """{window: its text} for each message box."""
        w, found = self.w, {}
        callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        text = ctypes.create_unicode_buffer(2000)

        def child(window, box):
            self.user.GetWindowTextW(w.HWND(window), text, 2000)
            self.words.append(text.value)
            return True

        def top(window, _):
            self.user.GetClassNameW(w.HWND(window), text, 2000)
            if text.value == '#32770' and self.user.IsWindowVisible(w.HWND(window)):
                self.words = []
                self.user.EnumChildWindows(w.HWND(window), callback(child), 0)
                found[window] = '\n'.join(self.words)
            return True

        self.user.EnumDesktopWindows(w.HANDLE(self.handle), callback(top), 0)
        return found

    def close_box(self, window):
        self.user.PostMessageW(self.w.HWND(window), 0x10, self.w.WPARAM(0), self.w.LPARAM(0))


@real_setup
@pytest.mark.parametrize('held,message', [
    ('uoink_core/one.txt', 'Uoink was not updated. Your current version is still installed.'),  # after the copy
    ('.update-lock', 'Another Uoink setup is already updating this folder'),  # before it
])
def test_update_now_keeps_the_message_open_until_someone_reads_it(installed, held, message):
    # Update now runs /SILENT. Inno's own message box closed itself in 0.1 s here.
    desktop = PrivateDesktop()
    (installed.app / held).touch()
    holder = hold('import sys; f = open(sys.argv[1])', installed.app / held)
    try:
        desktop.start(installed.command('2.0.0', '/SILENT'))
        deadline = time.monotonic() + 90
        while not (boxes := desktop.boxes()):
            assert time.monotonic() < deadline and desktop.exit_code(100) is None, installed.log_text()[-1500:]
        assert desktop.exit_code(3000) is None
        assert desktop.boxes() == boxes
        (window, words), = boxes.items()
        assert message in words
        desktop.close_box(window)
        assert desktop.exit_code(30000)
    finally:
        close(holder)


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
def test_setup_killed_during_the_copy_leaves_the_old_version(installed, updated):
    before = installed.tree()
    process = installed.start('slow 2.0.0')
    wait_for(process, (installed.app / '.new-version/server.py').exists)
    kill_setup(process, installed.log)
    assert installed.previous() == before
    assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
    assert installed.tree() == updated and installed.leftovers() == []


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


def identity(path):
    time_100ns = path.stat().st_mtime_ns // 100 + 116444736000000000
    return f'{path.stat().st_size},{time_100ns >> 32},{time_100ns & 0xffffffff}'


ENTRIES = ('python\\python.exe', 'python\\pythonw.exe', 'uoink', 'uoink.cmd', 'cli\\uoink', 'cli\\uoink.cmd')


def write_record(app, name, lines):
    body = '\r\n'.join(['uoink-update 1', 'id=1', 'number=1', 'files', *lines, '']).encode()
    (app / name).write_bytes(body + b'end ' + hashlib.sha256(body).hexdigest().encode() + b'\r\n')


def staged_swap(installed, mine=(), log=True):
    """A checked copy of 2.0.0 in the staging folder, the record, and its renames."""
    clean = installed.setups['clean 2.0.0']
    app, staged = installed.app, installed.app / '.new-version'
    for folder in ('.new-version', '.old-version'):
        (app / folder).mkdir(exist_ok=True)
        (app / folder / '.made-by-setup').write_text('uoink')
    names = [line.split('|')[0] for line in (clean / '.installed-files').read_text().splitlines()[:-1]]
    for name in names:
        (staged / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(clean / name, staged / name)
    kinds = {name: 'K' if name in mine else '=' if (app / name).exists() else '+' for name in names}
    gone = 'models\\whisper-bundled\\revision-1.0.0\\model.bin'
    lines = ['-' + gone, *(f'{kinds[name]}{name}|{identity(staged / name)}' for name in names)]
    names.sort(key=lambda name: name not in ENTRIES)
    out = [name for name in names if kinds[name] != '+']
    out.insert(len(ENTRIES), gone)
    if log:  # Inno's log leaves before anything else
        lines.insert(0, '-unins000.dat')
        out.insert(0, 'unins000.dat')
    return lines, [
        *((name, ('kept-files\\1\\' if name in mine else '.old-version\\1\\') + name) for name in out),
        *(('.new-version\\' + name, name + '.new' * (name in ENTRIES)) for name in names)]


def rename(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source, dest)


def stop_after_repair(installed):
    # Setup removes its staging folder right after the repair. An open file there stops it.
    held = installed.app / '.new-version/held.txt'
    held.parent.mkdir(exist_ok=True)
    (held.parent / '.made-by-setup').write_text('uoink')
    held.write_text('')
    holder = hold('import sys; f = open(sys.argv[1])', held)
    try:
        assert installed.run('2.0.0') != 0
    finally:
        close(holder)


@real_setup
@pytest.mark.parametrize('done,undone,record', [
    (0, 0, '.update-journal'), (1, 0, '.update-journal'), (4, 0, '.update-journal'), (9, 0, '.update-journal'),
    (60, 0, '.update-journal'), (10**6, 0, '.update-journal'),
    (10**6, 1, '.update-undo'), (10**6, 100, '.update-undo'), (60, 30, '.update-undo'),
])
def test_update_cut_off_during_the_swap_is_undone_exactly(installed, updated, done, undone, record):
    """The files a power cut leaves after N renames, and after part of an earlier undo."""
    app = installed.app
    mine = app / 'python/Lib/only-in-2.0.0.txt'  # has the name of a new file, but is somebody's
    mine.write_text('mine')
    before = installed.tree()
    lines, steps = staged_swap(installed, mine=[str(mine.relative_to(app))])
    steps = steps[:done]
    assert undone < len(steps) or not undone
    for source, dest in steps:
        rename(app / source, app / dest)
    for source, dest in steps[::-1][:undone]:
        rename(app / dest, app / ('.old-version/1/.undone/' + dest if source.startswith('.new-version') else source))
    if undone or done % 2:
        shutil.rmtree(app / '.new-version')  # Inno's rollback does this before the undo
    write_record(app, record, lines)
    log = next(p for p in (app / 'unins000.dat', app / '.old-version/1/unins000.dat') if p.exists()).read_bytes()
    (app / '.update-restart').write_text('restart')
    stop_after_repair(installed)
    assert 'the previous version is back in place' in installed.log_text()
    assert (app / 'unins000.dat').read_bytes() == log
    assert installed.previous() == before
    assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
    assert installed.tree() == {**updated, 'kept-files/1/python/Lib/only-in-2.0.0.txt': b'mine'}
    assert installed.leftovers() == []
    assert (app / 'index.db').read_text() == 'library'


@real_setup
def test_an_undo_that_is_stopped_twice_loses_nothing(installed, updated):
    before, app = installed.tree(), installed.app
    lines, steps = staged_swap(installed)
    for source, dest in steps:
        rename(app / source, app / dest)
    write_record(app, '.update-journal', lines)
    holder = hold('import sys; f = open(sys.argv[1])', app / 'server.py')
    try:
        for _ in range(2):
            assert installed.run('2.0.0') != 0
            assert 'cannot complete the repair while a program uses' in installed.log_text()
            # Nothing can start a mix of versions.
            assert not [name for name in ENTRIES if (app / name).exists()]
            shutil.rmtree(app / '.new-version', ignore_errors=True)
    finally:
        close(holder)
    stop_after_repair(installed)
    assert installed.previous() == before


@real_setup
def test_update_cut_off_after_the_commit_is_completed(installed, updated):
    app = installed.app
    lines, steps = staged_swap(installed)
    for source, dest in steps:
        rename(app / source, app / dest)
    os.rename(app / 'uoink.cmd.new', app / 'uoink.cmd')
    write_record(app, '.update-finished', lines)
    stop_after_repair(installed)
    assert installed.previous() == updated
    assert installed.leftovers() == ['.new-version']


@real_setup
def test_file_that_disappears_after_the_commit_comes_back_with_the_next_run(installed, updated):
    app = installed.app
    lines, steps = staged_swap(installed)
    for source, dest in steps:
        rename(app / source, app / dest)
    (app / 'python/python.exe.new').unlink()  # what a security program does
    shutil.copy2(installed.setups['clean 2.0.0'] / '.installed-files', app / '.installed-files.new')
    write_record(app, '.update-finished', lines)
    assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
    assert 'the new python\\python.exe is gone' in installed.log_text()
    assert installed.tree() == updated and installed.leftovers() == []


@real_setup
def test_old_record_that_cannot_be_removed_stops_the_next_update(installed):
    # Read beside a new record, it would make setup delete the wrong backup.
    before = installed.tree()
    write_record(installed.app, '.update-finished', [])
    holder = hold('import sys; f = open(sys.argv[1])', installed.app / '.update-finished')
    try:
        assert installed.run('2.0.0') != 0
    finally:
        close(holder)
    assert installed.tree('.update-finished') == before
    assert installed.run('2.0.0') == 0 and installed.leftovers() == []


@real_setup
def test_held_list_of_files_stops_the_update_early_and_never_undoes_a_finished_one(installed, updated):
    app = installed.app
    before = installed.tree()
    (app / '.installed-files.new').write_text('of an update that never began')
    holder = hold('import sys; f = open(sys.argv[1])', app / '.installed-files')
    try:
        assert installed.run('2.0.0') != 0
        assert 'Your current version is still installed.' in installed.log_text()
        assert installed.tree() == before and installed.leftovers() == []
        # Held only after the commit: the new version stays, and so does the record.
        lines, steps = staged_swap(installed, log=False)
        for source, dest in steps:
            rename(app / source, app / dest)
        shutil.copy2(installed.setups['clean 2.0.0'] / '.installed-files', app / '.installed-files.new')
        write_record(app, '.update-finished', lines)
        assert installed.run('2.0.0') != 0
        assert installed.tree('.installed-files.new', '.update-finished') == updated
    finally:
        close(holder)
    assert installed.run('2.0.0') == 0
    assert installed.tree() == updated and installed.leftovers() == []


@real_setup
def test_names_in_innos_log_are_the_installed_files(installed):
    def names():
        out = installed.root / 'names.txt'
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
                        str(ROOT / 'installer/upgrade_prep.ps1'), '-InstallDir', str(installed.app), '-OutFile', str(out),
                        '-InstalledNames', '{' + APP_ID + '}'], check=True, capture_output=True, timeout=60,
                       env={**os.environ, 'TEMP': str(installed.root)})
        return out.read_text().splitlines()[:-1]

    def listed(version):
        return {line.split('|')[0] for line in (installed.setups[f'build {version}'] / 'payload.txt').read_text().splitlines()[:-1]}

    for version in ('1.0.0', '2.0.0'):  # the second log names the staging folder
        assert installed.run(version) == 0
        assert set(names()) >= {'*unins000.dat'} | listed(version)
    log = installed.app / 'unins000.dat'
    log.write_bytes(log.read_bytes()[:-100])
    assert names() == ['*unins000.dat']


@real_setup
def test_damaged_record_changes_nothing(installed, updated):
    app = installed.app
    lines, steps = staged_swap(installed)
    for source, dest in steps[:60]:
        rename(app / source, app / dest)
    write_record(app, '.update-journal', lines)
    record = (app / '.update-journal').read_bytes()
    (app / '.update-journal').write_bytes(record[:len(record) // 2])
    before = installed.tree('.update-journal')
    assert installed.run('2.0.0') != 0
    assert 'is damaged. Setup changed nothing.' in installed.log_text()
    assert installed.tree('.update-undo') == before


@real_setup
def test_files_someone_keeps_in_a_program_folder_survive(installed, updated):
    app = installed.app
    mine = {'assets/my clips/clip.txt': b'mine', 'python/Lib/site-packages/added/tool.py': b'mine'}
    for name, content in {**mine, 'python/Lib/only-in-2.0.0.txt': b'my own'}.items():
        (app / name).parent.mkdir(exist_ok=True)
        (app / name).write_bytes(content)
    # Their own backup, under the name setup uses for its own.
    (app / '.old-version').mkdir()
    (app / '.old-version/backup.txt').write_text('mine')
    assert installed.run('2.0.0') == 0
    # It moved aside, and so did the last file, which has the name of a new one.
    kept = {**mine, 'kept-files/1/.old-version/backup.txt': b'mine', 'kept-files/2/python/Lib/only-in-2.0.0.txt': b'my own'}
    assert installed.tree() == {**updated, **kept}
    assert installed.leftovers() == []
    assert installed.run('2.0.0') == 0
    assert installed.tree() == {**updated, **kept}


@real_setup
def test_python_that_cannot_start_stops_the_update(installed):
    before = installed.tree()
    assert installed.run('broken 2.0.0') == 5
    assert installed.tree() == before and installed.leftovers() == []
    assert "The new version's Python did not start." in installed.log_text()


MINE = {'models/whisper/model.bin': 'downloaded', 'assets/my clips/clip.txt': 'mine',
        'python/Lib/site-packages/added/tool.py': 'mine', 'python/Lib/only-in-2.0.0.txt': 'my own', 'index.db': 'library'}


def add_files_of_a_person(app):
    for name, content in MINE.items():
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        (app / name).write_text(content)
    (app / 'topics.json').write_text('edited in Settings')


@real_setup
@pytest.mark.parametrize('first', ['1.0.0', 'old 1.0.0'])
def test_uninstall_after_updates_removes_only_what_setup_installed(tmp_path, setups, first):
    installed = Install(tmp_path, setups)
    assert installed.run(first) == 0
    app = installed.app
    if first.startswith('old'):
        (app / '.installed-files').unlink()  # only Inno's log knows
    add_files_of_a_person(app)
    for _ in range(2):
        assert installed.run('2.0.0') == 0, installed.log_text()[-2000:]
    # Python writes these, and only those of our modules go.
    for name in ('server.cpython-313.pyc', 'mine.cpython-313.pyc'):
        (app / '__pycache__').mkdir(exist_ok=True)
        (app / '__pycache__' / name).write_text('cache')
    expected = {**MINE, 'topics.json': 'edited in Settings', '__pycache__/mine.cpython-313.pyc': 'cache'}
    expected['kept-files/1/python/Lib/only-in-2.0.0.txt'] = expected.pop('python/Lib/only-in-2.0.0.txt')
    assert installed.uninstall() == expected
    assert not (app / 'python/Lib/site-packages/PIL').exists() and not (app / 'uoink_core').exists()


@real_setup
def test_uninstall_of_a_first_install_keeps_files_of_a_person(installed):
    add_files_of_a_person(installed.app)
    assert installed.uninstall() == {**MINE, 'topics.json': 'edited in Settings'}


@real_setup
def test_uninstall_of_a_cut_off_update_removes_both_versions(installed, updated):
    app = installed.app
    add_files_of_a_person(app)
    lines, steps = staged_swap(installed, mine=['python\\Lib\\only-in-2.0.0.txt'], log=False)
    for source, dest in steps[:-40]:
        rename(app / source, app / dest)
    write_record(app, '.update-journal', lines)
    # The restored log and list are the old version's.
    assert installed.uninstall() == {**MINE, 'topics.json': 'edited in Settings'}


@real_setup
def test_second_setup_at_the_same_time_stops_and_changes_nothing(installed, updated):
    first = installed.start('slow 2.0.0')
    wait_for(first, (installed.app / '.new-version/server.py').exists)
    first_log = installed.log
    assert installed.run('2.0.0') != 0
    assert 'Another Uoink setup is already updating this folder' in installed.log_text()
    assert first.wait(timeout=120) == 0, first_log.read_text(encoding='utf-8-sig')[-2000:]
    (installed.app / BIG).unlink()
    assert installed.tree() == updated and installed.leftovers() == []
