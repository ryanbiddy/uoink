"""Run the real foreground CLI against an isolated profile and an offline page."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

import index
from source_subscriptions import CaptureLock


def until(check, child=None):
    end = time.monotonic() + 12
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        if child and child.poll() is not None:
            pytest.fail(str(child.communicate()))
        time.sleep(.05)
    pytest.fail("Child did not reach its checkpoint")


CHILD = """
import os, sys, threading, time
from pathlib import Path
import server, uoink_cli
from tests.test_shelf_hand_set import page_result
import capture_queue
root = server.DATA_ROOT
def page(idx, url, **kw):
    with (root / "calls").open("a") as out:
        out.write(url + "\\n")
    if (root / "media-child").exists():
        program = "\\n".join([
            "from pathlib import Path",
            "from source_subscriptions import CaptureLock",
            "import sys, time",
            "root = Path(sys.argv[1])",
            "with CaptureLock.acquire(root, 'test-media-child'):",
            "    (root / 'child-started').touch()",
            "    for _ in range(600): time.sleep(.05)",
        ])
        server._run_subprocess([sys.executable, "-c", program, str(root)], timeout=35)
    else:
        while not (root / "release").exists():
            server._raise_if_cancelled(capture_queue.current_cancel_event())
            time.sleep(.02)
    return page_result(url)
server.page_extractor.extract_page = page
if os.name == "nt":
    def send_break():
        import ctypes
        while not (root / "interrupt").exists():
            time.sleep(.02)
        ctypes.windll.kernel32.GenerateConsoleCtrlEvent(1, 0)
    threading.Thread(target=send_break, daemon=True).start()
sys.exit(uoink_cli.main(["queue", "run"]))
"""


def start(root):
    options = {}
    if os.name == "nt":
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = subprocess.SW_HIDE
        options.update(creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=info)
    return subprocess.Popen([sys.executable, "-c", CHILD], env=env(root), text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)


def env(root):
    # Isolated mode needs its own port as well as its own profile (CI has neither preset).
    from tests.mcp_wire import unused_port
    return dict(os.environ, UOINK_ISOLATED_PROFILE=str(root), UOINK_ISOLATED_PORT=str(unused_port()))


def cli(root, *args):
    run = subprocess.run([sys.executable, "uoink_cli.py", *args], env=env(root), capture_output=True,
                         text=True, timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert run.returncode == 0, (run.stdout, run.stderr)
    return json.loads(run.stdout)


@pytest.mark.parametrize("stop", ["row", "runner", "interrupt", "reboot"])
def test_foreground_lifecycle(tmp_path, stop):
    url = "https://example.test/fixture"
    cli(tmp_path, "queue", "add", url)
    if stop != "reboot":
        (tmp_path / "media-child").touch()
    proc = start(tmp_path)
    try:
        until(lambda: (tmp_path / "calls").exists(), proc)
        if stop != "reboot":
            until(lambda: (tmp_path / "child-started").exists(), proc)
        assert cli(tmp_path, "queue")["paused_reason"] is None
        rows = cli(tmp_path, "jobs")["jobs"]
        if stop == "row":
            jid = next(j["id"] for j in rows if j["kind"] == "queue_item")
            assert cli(tmp_path, "jobs", "cancel", jid)["ok"]
        elif stop == "runner":
            jid = next(j["id"] for j in rows if j["kind"] == "queue_run")
            assert cli(tmp_path, "jobs", "cancel", jid)["ok"]
        elif stop == "interrupt":
            if os.name == "nt":
                (tmp_path / "interrupt").touch()
            else:
                proc.send_signal(signal.SIGINT)
        else:
            proc.kill()
        proc.wait(timeout=8)
        if stop != "reboot":
            assert proc.returncode == 0, proc.communicate()
            assert not CaptureLock.in_use(tmp_path, "test-media-child")
        if stop in ("interrupt", "runner", "row"):
            row, = cli(tmp_path, "queue", "--all")["queue"]
            assert row["status"] == ("cancelled" if stop == "row" else "pending")
        if stop == "reboot":
            (tmp_path / "release").touch()
            proc = start(tmp_path)
            assert proc.wait(timeout=12) == 0, proc.communicate()
            cli(tmp_path, "queue", "run")
            row, = cli(tmp_path, "queue", "--all")["queue"]
            assert row["status"] == "succeeded"
            assert (tmp_path / "calls").read_text().splitlines() == [url, url]
            with index.Index.open(tmp_path / "index.db") as db, db.read_snapshot() as conn:
                assert conn.execute("SELECT count(*) FROM yoinks").fetchone()[0] == 1
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)


def test_queue_add_serializes_with_helper(tmp_path, monkeypatch):
    url = "https://www.youtube.com/watch?v=abcdefghijk"
    # The holder takes exactly the BEGIN IMMEDIATE reservation the helper
    # takes in enqueue_pending_once. The CLI must see its committed row.
    code = """
import sys,time
import server, uoink_cli
idx = server._get_index()
root = server.DATA_ROOT
def observe(statement):
    if statement == "BEGIN IMMEDIATE":
        (root / "reserving").touch()
idx._conn.set_trace_callback(observe)
(root / "ready").touch()
while not (root / "go").exists():
    time.sleep(.02)
sys.exit(uoink_cli.main(["queue", "add", sys.argv[1]]))
"""
    with index.Index.open(tmp_path / "index.db") as idx:
        proc = subprocess.Popen([sys.executable, "-c", code, url], env=env(tmp_path),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            until(lambda: (tmp_path / "ready").exists(), proc)
            enqueue = idx.enqueue_pending
            def enqueue_while_cli_contends(*args):
                # enqueue_pending_once has acquired BEGIN IMMEDIATE and selected
                # its row. Release the CLI before the helper inserts/commits.
                (tmp_path / "go").touch()
                until(lambda: (tmp_path / "reserving").exists(), proc)
                assert proc.poll() is None
                return enqueue(*args)
            monkeypatch.setattr(idx, "enqueue_pending", enqueue_while_cli_contends)
            assert idx.enqueue_pending_once("https://youtu.be/abcdefghijk", 30, "2026-01-01") == (1, True)
            out, err = proc.communicate(timeout=12)
            assert proc.returncode == 0, err
            assert json.loads(out)["summary"] == {"already_queued": 1}
            assert idx.pending_counts()["counts"] == {"pending": 1}
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
