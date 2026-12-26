"""Run upgrade prep control flow with every OS boundary mocked."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell control flow')
@pytest.mark.parametrize('scenario,exit_code,events', [
    ('stop-fails', 1, ['stop-intent']),
    ('still-bound', 1, ['stop-intent', 'process-query', 'kill-owned']),
    ('kill-frees', 0, ['stop-intent', 'process-query', 'kill-owned']),
    ('free', 0, ['stop-intent', 'process-query', 'kill-owned']),
])
def test_upgrade_prep_blocks_setup_when_stop_or_port_release_fails(tmp_path, scenario, exit_code, events):
    app = tmp_path / 'Install with spaces'
    app.mkdir()
    (app / 'uoink_supervisor.py').touch()
    appdata = tmp_path / 'appdata'
    (appdata / 'Uoink').mkdir(parents=True)
    first_run_done = appdata / 'Uoink/.first-run-done'
    first_run_done.touch()
    events_path = tmp_path / 'events.txt'
    result = subprocess.run([
        shutil.which('powershell.exe'), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
        '-File', str(ROOT / 'tests/upgrade_prep_fixture.ps1'), '-Script', str(ROOT / 'installer/upgrade_prep.ps1'),
        '-InstallDir', str(app), '-Scenario', scenario, '-EventsPath', str(events_path)],
        env={**os.environ, 'LOCALAPPDATA': str(appdata), 'TEMP': str(tmp_path)},
        capture_output=True, text=True, timeout=20)
    assert result.returncode == exit_code, result.stdout + result.stderr
    assert first_run_done.is_file()
    actual = events_path.read_text().splitlines()
    assert [event for event in actual if event != 'port-probe'] == events
    if scenario == 'stop-fails':
        assert 'port-probe' not in actual
    if exit_code:
        assert 'Upgrade stopped:' in (tmp_path / 'uoink-upgrade-prep.log').read_text(encoding='utf-8-sig')


@pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell control flow')
def test_sweep_during_the_swap_stops_only_our_python(tmp_path):
    # An AI app starts the old uoink_mcp.py again while setup copies the new files.
    events_path = tmp_path / 'events.txt'
    result = subprocess.run([
        shutil.which('powershell.exe'), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
        '-File', str(ROOT / 'tests/upgrade_prep_fixture.ps1'), '-Script', str(ROOT / 'installer/upgrade_prep.ps1'),
        '-InstallDir', str(tmp_path / 'app with space'), '-Scenario', 'free', '-EventsPath', str(events_path),
        '-SweepOnly'],
        env={**os.environ, 'LOCALAPPDATA': str(tmp_path / 'local'), 'TEMP': str(tmp_path)},
        capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    # No stop file, no port check: the helper may already be the new one.
    assert events_path.read_text().splitlines() == ['process-query', 'kill-owned']


@pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell control flow')
def test_holders_of_a_file_are_named_and_not_stopped(tmp_path):
    held = tmp_path / 'held file.txt'
    held.write_text('')
    output = tmp_path / 'holders.txt'
    holder = subprocess.Popen([sys.executable, '-c',
                               'import sys; f = open(sys.argv[1]); print("ready", flush=True); sys.stdin.read()', str(held)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert holder.stdout.readline().strip() == b'ready'
        result = subprocess.run([
            shutil.which('powershell.exe'), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(ROOT / 'installer/upgrade_prep.ps1'), '-HoldersOf', str(held), '-OutFile', str(output)],
            env={**os.environ, 'LOCALAPPDATA': str(tmp_path / 'local'), 'TEMP': str(tmp_path)},
            capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        assert output.read_text(encoding='utf-8')
        assert holder.poll() is None
    finally:
        holder.communicate()
