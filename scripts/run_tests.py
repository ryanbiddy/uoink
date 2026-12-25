"""Run Uoink's tests in a clean environment that never touches a real library.

    python scripts/run_tests.py                      the fast lane, before every push
    python scripts/run_tests.py --full               every test, as CI runs them
    python scripts/run_tests.py tests/test_clips.py  one file, or any pytest arguments

The first run builds a private Python 3.11 with the packages CI uses, so
packages installed on this computer cannot change the result. Every run gets
its own library folder and port.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "3.11"  # CI's version.
NPM_FOLDER = ROOT / "tests" / "js" / "reader"


def cache_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME")
    return Path(base or Path.home() / ".cache") / "uoink-tests"


def environment_key() -> str:
    names = ("requirements-test.txt", "requirements-mcp.txt")
    text = b"".join((ROOT / name).read_bytes().replace(b"\r\n", b"\n") for name in names)
    return f"py{VERSION}-{hashlib.sha256(text).hexdigest()[:10]}"


def interpreter(folder: Path) -> Path | None:
    # uv also leaves a cpython-3.11-... link beside the real cpython-3.11.x folder.
    patterns = (("cpython-*.*.*/python.exe",) if os.name == "nt"
                else ("cpython-*.*.*/bin/python3", "bin/python3"))
    found = [path for pattern in patterns for path in sorted(folder.glob(pattern))]
    return found[0] if found else None


def build(folder: Path) -> None:
    uv = shutil.which("uv")
    requirements = str(ROOT / "requirements-test.txt")
    if uv:
        # A real interpreter, not a venv. On Windows a venv's python.exe starts
        # the real one as a child, which breaks the process and port tests.
        subprocess.run([uv, "python", "install", VERSION, "--install-dir", str(folder), "--no-bin"], check=True)
        subprocess.run([uv, "pip", "install", "--python", str(interpreter(folder)),
                        "--break-system-packages", "-r", requirements], check=True)
    elif os.name == "nt":
        raise SystemExit("Install uv first (winget install astral-sh.uv), or pass --python with a "
                         "Python 3.11 that has requirements-test.txt installed.")
    else:
        subprocess.run([sys.executable, "-m", "venv", str(folder)], check=True)
        subprocess.run([str(interpreter(folder)), "-m", "pip", "install", "-r", requirements], check=True)


def test_python() -> Path:
    folder = cache_folder() / environment_key()
    if not folder.exists():
        folder.parent.mkdir(parents=True, exist_ok=True)
        print(f"Building the test environment in {folder}", flush=True)
        if os.name == "nt" or shutil.which("uv"):
            # Build beside the final name, so two runs cannot share a half-built one.
            partial = Path(tempfile.mkdtemp(prefix="new-", dir=folder.parent))
            build(partial)
            try:
                partial.rename(folder)
            except OSError:
                if not folder.exists():
                    raise
                shutil.rmtree(partial, ignore_errors=True)
        else:
            build(folder)  # A venv cannot be moved.
    python = interpreter(folder)
    if python is None:
        raise SystemExit(f"{folder} has no Python. Delete that folder and run this again.")
    return python


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", action="store_true", help="run every test, including the slow ones")
    parser.add_argument("--workers", type=int, default=min(8, max(2, (os.cpu_count() or 2) // 2)),
                        help="parallel test processes (default: %(default)s; 0 runs them one after another)")
    parser.add_argument("--python", type=Path, help="use this Python instead of building one")
    options, extra = parser.parse_known_args(argv)

    python = options.python or test_python()
    environment = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONNOUSERSITE="1", PYTHONOPTIMIZE="0",
                       UOINK_USAGE_SHARING="0", UOINK_DISABLE_AVAILABILITY_CHECK="1")
    npm = shutil.which("npm")
    if npm and not (NPM_FOLDER / "node_modules").is_dir():
        subprocess.run([npm, "ci", "--prefix", str(NPM_FOLDER), "--ignore-scripts", "--no-audit", "--no-fund"],
                       check=True)
    if npm:
        environment["UOINK_READER_BENCH_REQUIRED"] = "1"
    else:
        print("Node is missing, so the reader page tests will be skipped. CI runs them.", flush=True)

    # Short names: some tests build paths close to the Windows length limit.
    run = Path(tempfile.mkdtemp(prefix="uo"))
    profile = run / "p"
    profile.mkdir()
    environment.update(UOINK_ISOLATED_PROFILE=str(profile), UOINK_ISOLATED_PORT=str(free_port()))
    # Hundreds of tests start a Python process. Sharing compiled modules between
    # them saves each one from compiling server.py, and keeps the checkout clean.
    environment.pop("PYTHONDONTWRITEBYTECODE", None)
    environment["PYTHONPYCACHEPREFIX"] = str(run / "c")

    command = [str(python), "-m", "pytest", f"--basetemp={run / 't'}"]
    if options.workers:
        command += ["-n", str(options.workers), "--dist", "loadfile"]
    # Naming a file or test runs all of it, slow tests included.
    chosen = any(arg.replace("\\", "/").startswith("tests/") for arg in extra)
    if not chosen:
        command.append("tests/")
        if not options.full:
            command += ["-m", "not slow"]
    code = subprocess.run(command + extra, cwd=ROOT, env=environment).returncode
    if code:
        print(f"Test files kept in {run}", flush=True)
    else:
        shutil.rmtree(run, ignore_errors=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
