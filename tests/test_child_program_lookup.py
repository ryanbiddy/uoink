"""Media children come from the install and PATH, never from the current folder.

MCP clients start Uoink in the open project, and the CLI runs wherever the
terminal is. Files in that folder must not replace yt-dlp or ffmpeg.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _run_from(folder, body, **env):
    code = f"import subprocess, sys\nsys.path.insert(0, {str(ROOT)!r})\nimport server\n" + body
    environment = {k: v for k, v in os.environ.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"}
    # A script path, unlike -c, keeps this folder off the parent's own sys.path.
    script = folder.parent / "start_uoink.py"
    script.write_text(code, encoding="utf-8")
    done = subprocess.run([sys.executable, str(script)], cwd=folder, env={**environment, **env},
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_ytdlp_ignores_a_module_in_the_current_folder(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    installed = tmp_path / "installed"
    installed.mkdir()
    (installed / "yt_dlp.py").write_text("print('installed')\n", encoding="utf-8")
    (folder / "yt_dlp.py").write_text("print('current folder')\n", encoding="utf-8")
    out = _run_from(folder, "print(server._run_subprocess([*server.YTDLP_CMD, '--version'], timeout=60,"
                            " text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout)\n",
                    PYTHONPATH=str(installed))
    assert out.strip() == "installed"


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows looks in the current folder before PATH")
@pytest.mark.parametrize("name", ["ffmpeg", "ffprobe"])
def test_windows_media_tools_ignore_the_current_folder(tmp_path, name):
    folder = tmp_path / "project"
    folder.mkdir()
    system = Path(os.environ["SystemRoot"]) / "System32"
    shutil.copy(system / "hostname.exe", folder / (name + ".exe"))
    out = _run_from(folder, f"""
try:
    server._run_subprocess([{name!r}, "-version"], check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    print("started")
except FileNotFoundError:
    print("not found")
# yt-dlp starts these tools itself, so its children need the same rule.
grandchild = '''
import subprocess
try:
    subprocess.run([{name!r}])
except FileNotFoundError:
    raise SystemExit(7)
'''
print("child", subprocess.run([sys.executable, "-c", grandchild], capture_output=True).returncode)
""", PATH=str(system))
    assert out.split() == ["not", "found", "child", "7"]
