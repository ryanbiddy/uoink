"""An infrastructure problem must not spend a queued capture or a YouTube slot."""
import json
import threading

import pytest

import capture_queue as cq
import server
import uoink_cli as cli
import uoink_mcp_tools as registry
from tests.test_capture_queue_lane import command, queue


@pytest.fixture
def output(tmp_path, monkeypatch):
    folder = tmp_path / "isolated-output"
    folder.mkdir()
    monkeypatch.setattr(server, "DESKTOP_ROOT", folder)
    return folder


def test_status_check_is_opt_in_and_leaves_no_file(queue, output, capsys, monkeypatch):
    real = server._is_writable_dir
    calls = []
    monkeypatch.setattr(server, "_is_writable_dir", lambda path: calls.append(path) or real(path))
    assert cli.main(["status"]) == 0
    baseline = json.loads(capsys.readouterr().out)
    assert not calls and "output_writable" not in baseline
    assert cli.main(["status", "--check-output"]) == 0
    checked = json.loads(capsys.readouterr().out)
    assert checked["output_dir"] == str(output) and checked["output_writable"] is True
    assert checked["helper_running"] == baseline["helper_running"]
    assert calls == [output] and not list(output.iterdir())
    assert cli.main(["status", "--check-output", "--text"]) == 0
    assert "writable" in capsys.readouterr().out


def test_denied_target_status_and_foreground_leave_waiting_rows(queue, output, capsys, monkeypatch):
    # A regular file occupying the directory works even under an admin account.
    output.rmdir()
    output.write_bytes(b"occupied")
    command("add", "https://example.test/saved")
    before = queue.get_pending(1)
    calls = []
    monkeypatch.setattr(registry, "call_tool", lambda *a, **kw: calls.append(a) or {"ok": True})
    assert cli.main(["status", "--check-output"]) == 1
    status = json.loads(capsys.readouterr().out)
    assert status["ok"] is False and status["code"] == "output_unwritable"
    assert status["output_writable"] is False and status["output_dir"] == str(output)
    result = command("run")
    assert result["ok"] is False and result["code"] == "output_unwritable"
    assert not calls and queue.get_pending(1) == before
    assert output.read_bytes() == b"occupied"
    output.unlink()
    assert command("run")["ok"] is True
    assert output.is_dir() and len(calls) == 1 and queue.pending_status(1) == "succeeded"


@pytest.mark.parametrize("source,url", [("video", "https://youtu.be/abcdefghijk"),
                                       ("page", "https://example.test/read")])
def test_resident_waits_before_claim_and_pacer(queue, output, source, url, monkeypatch):
    command("add", url)
    before = queue.get_pending(1)
    touched = []
    monkeypatch.setattr(server, "_is_writable_dir", lambda root: False)
    monkeypatch.setattr(server, "_retry_pending_one", lambda kind: touched.append(kind) or True)
    assert not cq.worker_pass(server, source)
    assert not touched and queue.get_pending(1) == before
    monkeypatch.setattr(server, "_is_writable_dir", lambda root: root == output)
    assert cq.worker_pass(server, source)
    assert touched == [source]


def test_a_stuck_probe_is_bounded_and_shared(queue, output, monkeypatch, capsys):
    release = threading.Event()
    finished = threading.Event()
    calls = []

    def blocked(root):
        calls.append(root)
        release.wait(10)
        finished.set()
        return True

    monkeypatch.setattr(cq, "_OUTPUT_CHECK_SECONDS", .1)
    monkeypatch.setattr(server, "_is_writable_dir", blocked)
    monkeypatch.setattr(server, "_retry_pending_one", lambda *_: pytest.fail("took a row"))
    command("add", "https://youtu.be/abcdefghijk")
    before = queue.get_pending(1)
    try:
        assert cli.main(["status", "--check-output"]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["code"] == "output_check_timeout" and result["output_writable"] is None
        assert command("run")["code"] == "output_check_timeout"
        assert queue.get_pending(1) == before
        assert calls == [output] and not finished.is_set()
    finally:
        release.set()
        assert finished.wait(2)


def test_no_probe_when_idle_or_paused(queue, output, monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_is_writable_dir", lambda root: calls.append(root) or False)
    assert command("run")["ok"]
    command("add", "https://youtu.be/abcdefghijk")
    command("pause")
    assert command("run")["ok"]
    assert not cq.worker_pass(server)
    assert not calls
