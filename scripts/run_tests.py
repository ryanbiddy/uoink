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
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time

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
    found = sorted(folder.glob("cpython-*.*.*/" + ("python.exe" if os.name == "nt" else "bin/python3")))
    return found[0] if found else None


@contextmanager
def only_one_run_at_a_time():
    """Other runs wait here while one installs. The lock ends with the process."""
    cache_folder().mkdir(parents=True, exist_ok=True)
    with open(cache_folder() / "install.lock", "a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.5)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def install_once(stamp: Path, version: str, install) -> None:
    """Run install unless this version finished before. Half of one never counts."""
    def finished() -> bool:
        return stamp.is_file() and stamp.read_text() == version

    if finished():
        return
    with only_one_run_at_a_time():
        if not finished():
            install()
            stamp.write_text(version)


def need(tool: str, link: str) -> str:
    found = shutil.which(tool)
    if not found:
        raise SystemExit(f"The tests need {tool}. Install it from {link} and run this again.")
    return found


def test_python() -> Path:
    key = environment_key()
    folder = cache_folder() / key

    def install() -> None:
        # A real interpreter, not a venv. On Windows a venv's python.exe starts
        # the real one as a child, which breaks the process and port tests.
        uv = need("uv", "https://docs.astral.sh/uv/")
        print(f"Building the test environment in {folder}", flush=True)
        subprocess.run([uv, "python", "install", VERSION, "--install-dir", str(folder), "--no-bin"], check=True)
        subprocess.run([uv, "pip", "install", "--python", str(interpreter(folder)),
                        "--break-system-packages", "-r", str(ROOT / "requirements-test.txt")], check=True)

    install_once(folder / "finished.txt", key, install)
    python = interpreter(folder)
    if python is None:
        raise SystemExit(f"{folder} has no Python. Delete that folder and run this again.")
    return python


def install_reader_dom() -> None:
    npm = need("npm", "https://nodejs.org/")
    lock = hashlib.sha256((NPM_FOLDER / "package-lock.json").read_bytes()).hexdigest()
    install_once(NPM_FOLDER / "node_modules" / ".uoink-tests-lock", lock, lambda: subprocess.run(
        [npm, "ci", "--prefix", str(NPM_FOLDER), "--ignore-scripts", "--no-audit", "--no-fund"], check=True))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", action="store_true", help="run every test, including the slow ones")
    parser.add_argument("--workers", type=int, default=min(8, max(2, (os.cpu_count() or 2) // 2)),
                        help="parallel test processes (default: %(default)s; 0 runs them one after another)")
    parser.add_argument("--python", type=Path, help="use this Python instead of building one")
    options, extra = parser.parse_known_args(argv)

    python = options.python or test_python()
    environment = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONNOUSERSITE="1", PYTHONOPTIMIZE="0",
                       UOINK_DISABLE_AVAILABILITY_CHECK="1")
    # Turning usage counts off here, which CI does not do, once hid a failure from every local run.
    for name in ("UOINK_USAGE_SHARING", "UOINK_TEST_PASS"):
        environment.pop(name, None)
    install_reader_dom()
    environment["UOINK_READER_BENCH_REQUIRED"] = "1"

    # Short names: some tests build paths close to the Windows length limit.
    run = Path(tempfile.mkdtemp(prefix="uo"))
    profile = run / "p"
    profile.mkdir()
    environment.update(UOINK_ISOLATED_PROFILE=str(profile), UOINK_ISOLATED_PORT=str(free_port()))
    # Hundreds of tests start a Python process. Sharing compiled modules between
    # them saves each one from compiling server.py, and keeps the checkout clean.
    environment.pop("PYTHONDONTWRITEBYTECODE", None)
    environment["PYTHONPYCACHEPREFIX"] = str(run / "c")

    command = [str(python), "-m", "pytest", "-o", "testpaths=tests"]
    # tests/conftest.py decides what a fast run leaves out, once pytest knows what was asked for.
    environment.update(UOINK_FAST_LANE="0" if options.full else "1",
                       UOINK_TEST_COPY_INDEX="0" if options.full else "1")
    # Keep pytest's order. xdist would run the files with the fewest tests
    # last, and those hold the slowest ones, so one worker ends far behind.
    parallel = ["-n", str(options.workers), "--dist", "loadfile", "--no-loadscope-reorder"]
    if options.full and options.workers:
        # pytest empties its folder first, so one folder each keeps the first pass's failures.
        codes = [subprocess.run(command + [f"--basetemp={run / part[0]}"]
                                + (parallel if part == "together" else []) + extra, cwd=ROOT,
                                env=dict(environment, UOINK_TEST_PASS=part)).returncode
                 for part in ("together", "alone")]
        # 5 means that pass had no tests, which only matters when both had none.
        code = next((c for c in codes if c not in (0, 5)), min(codes))
    else:
        code = subprocess.run(command + [f"--basetemp={run / 't'}"] + (parallel if options.workers else [])
                              + extra, cwd=ROOT, env=environment).returncode
    if code:
        print(f"Test files kept in {run}", flush=True)
    else:
        shutil.rmtree(run, ignore_errors=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
