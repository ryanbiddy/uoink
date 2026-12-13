"""Queue migrations, source scheduling and multi-process YouTube admission."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

import capture_queue
import index
import library_lookup
import server
import uoink_mcp_tools as registry
from tests.test_capture_queue_lane import command, queue


def test_ready_text_does_not_wait_for_youtube(queue, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    command("add", "https://youtu.be/abcdefghijk", "https://example.test/read")
    def save(name, args):
        if name == "uoink_video":
            entered.set()
            assert release.wait(3)
        return {"ok": True}
    monkeypatch.setattr(registry, "call_tool", save)
    thread = threading.Thread(target=capture_queue.worker_pass, args=(server, "video"))
    thread.start()
    try:
        assert entered.wait(1)
        assert capture_queue.worker_pass(server, "page")
        assert queue.pending_status(2) == "succeeded"
        assert not capture_queue.worker_pass(server, "video")
    finally:
        release.set()
        thread.join(2)


def test_migration_upgrade_rerun_and_older_reader(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    migrations = index._discover_migrations()
    old = [m for m in migrations if m[0] <= 41]
    monkeypatch.setattr(index, "_discover_migrations", lambda: old)
    with index.Index.open(path) as db:
        with db.write_transaction() as conn:
            conn.execute("INSERT INTO pending_yoinks(url,queued_at,retry_after,status,interval_seconds) "
                         "VALUES ('https://example.test/a','2026-01-01','2026-01-01','pending',30)")
    monkeypatch.setattr(index, "_discover_migrations", lambda: migrations)
    with index.Index.open(path) as db:
        row = db.get_pending(1)
        assert db.schema_version() == 44 and row["priority"] == "normal"
        assert row["updated_at"] == row["queued_at"]
        with db.write_transaction() as conn:
            conn.execute("DELETE FROM schema_version WHERE version>=42")
    with index.Index.open(path) as db:
        assert db.get_pending(1)["url"] == "https://example.test/a"
    monkeypatch.setattr(index, "_discover_migrations", lambda: old)
    with index.Index.open(path) as db:
        assert db.schema_version() == 44 and db.get_pending(1)["status"] == "pending"


def test_add_uses_saved_library_spelling(tmp_path, monkeypatch):
    with index.Index.open(tmp_path / "index.db") as db:
        monkeypatch.setattr(server, "_get_index", lambda: db)
        monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
        db.upsert_yoink({"video_id": "abcdefghijk", "slug": "fixture", "title": "Test", "source_type": "video",
                         "yoinked_at": "2026-01-01", "corpus_path": "test.md", "sidecar_path": "test.json",
                         "metadata_json": "{}"}, content="")
        assert command("add", "https://youtube.com/shorts/abcdefghijk", "--shelf", "Other")["summary"] == {"already_saved": 1}


def test_pacer_refuses_clock_outside_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("UOINK_TEST_PACER_CLOCK", str(tmp_path / "test-clock"))
    monkeypatch.setattr(library_lookup.isolation, "current_binding", lambda: None)
    with pytest.raises(ValueError, match="isolated"):
        capture_queue.YoutubePacer(tmp_path)


def test_cancellation_wins_before_library_publication(queue, monkeypatch):
    command("add", "https://example.test/article")
    def save(name, args):
        assert command("cancel", "1")["changed"] == 1
        queue.upsert_yoink({"video_id": "fixture", "slug": "fixture", "title": "Fixture", "yoinked_at": "2026-01-01",
                            "corpus_path": "fixture.md", "sidecar_path": "fixture.json"})
        return {"ok": True}
    monkeypatch.setattr(registry, "call_tool", save)
    capture_queue.worker_pass(server, "page")
    assert queue.pending_status(1) == "cancelled"
    assert queue.get_yoink("fixture") is None


def test_drain_returns_the_saved_item_and_shelf(monkeypatch, tmp_path):
    import socket
    from tests.test_shelf_hand_set import page_result
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("network access"))
    with index.Index.open(tmp_path / "index.db") as db:
        monkeypatch.setattr(server, "_get_index", lambda: db)
        monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
        monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path / "output")
        monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: tmp_path)
        monkeypatch.setattr(server.page_extractor, "extract_page", lambda idx, url, **kw: page_result(url))
        link = "https://example.test/article"
        answer = command("add", link, "--shelf", "Research")
        assert answer["summary"] == {"queued": 1}
        assert capture_queue.worker_pass(server, "page")
        item = command("--all")["queue"][0]
        assert item["status"] == "succeeded", item
        assert db.get_yoink(item["result"]["item_id"])["topic"] == item["result"]["shelf"] == "Research"
        assert command("add", link + "#part")["summary"] == {"already_saved": 1}
        command("clear", "--done")
        assert db.get_yoink(item["result"]["item_id"])


def test_queued_video_half_is_not_marked_done(queue, monkeypatch):
    command("add", "https://x.com/fixture/status/123456789012345678")
    monkeypatch.setattr(registry, "call_tool", lambda *a: {
        "ok": True, "item_id": "fixture", "queued": False, "partial": False,
        "video": {"queued": True, "pending_id": 1, "reason": "capture_busy"}})
    assert server._retry_pending_one()
    row, = command("--all")["queue"]
    assert row["status"] == "pending"
    assert row["last_error_code"] == "busy"
    assert row["result"]["video"]["pending_id"] == 1


def test_failed_retry_clears_old_error(queue, monkeypatch):
    command("add", "https://example.test/page")
    monkeypatch.setattr(registry, "call_tool", lambda *a: {"ok": False, "code": "blocked", "error": "blocked"})
    assert server._retry_pending_one()
    command("retry", "--failed")
    row, = command()["queue"]
    assert row["last_error"] is None


def test_jobs_root_launcher(tmp_path):
    from tests.test_agent_cli import test_root_launcher_sends_agent_subcommands_to_cli
    test_root_launcher_sends_agent_subcommands_to_cli(tmp_path, ["jobs"], "uoink_cli.py")


def test_resident_live_capture_can_be_cancelled_by_its_job_id():
    server._live_extract_begin("https://example.test/item", "fixture")
    try:
        job, = [r for r in server._live_extracts_public() if r["capture_ref"] == "fixture"]
        assert job["id"].startswith("job_live_")
        assert server._cancel_playlist_job(job["id"])[1] is None
        assert server._live_extract_local.cancel_event.is_set()
        assert "_cancel_event" not in job
    finally:
        server._live_extract_end()


def test_metadata_probe_uses_pacer(monkeypatch, tmp_path):
    from unittest.mock import Mock
    from contextlib import nullcontext
    pacer = Mock()
    pacer.request.return_value = nullcontext()
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(server.source_availability, "default_fetch", lambda *a: (429, {}, b""))
    server._availability_fetch("GET", "https://www.youtube.com/oembed", {}, 3, 100)
    pacer.request.assert_called_once_with(wait=False)
    pacer.refused.assert_called_once_with("rate_limited")
    server._availability_fetch("GET", "https://example.test/a", {}, 3, 100)
    assert pacer.request.call_count == 1


def test_retry_does_not_duplicate_a_new_active_row(queue, monkeypatch):
    url = "https://example.test/story"
    first = command("add", url)["results"][0]["pending_id"]
    monkeypatch.setattr(registry, "call_tool", lambda *a, **kw: {"ok": False, "code": "blocked"})
    server._retry_pending_one()
    command("add", url)
    assert command("retry", str(first))["changed"] == 0
    assert command()["state_counts"]["waiting"] == 1


def test_concurrent_cli_capture_reports_wait_and_respects_clock(tmp_path):
    # Each process runs the real CLI, index job, slot and clock. Replace only
    # the capture payload with a fixture held open by its stdin.
    child = """
import sys
from pathlib import Path
import uoink_agent_runtime as runtime, uoink_cli as cli
def save(name, args, server):
    with server._youtube_network_slot(None):
        (server.DATA_ROOT / sys.argv[1]).touch()
        sys.stdin.readline()
    return {"ok": True}
runtime.call_tool = save
raise SystemExit(cli.main(["capture", "https://youtu.be/" + sys.argv[2]]))
"""
    clock = tmp_path / "test-clock"
    clock.write_text("1000", encoding="ascii")
    from tests.mcp_wire import unused_port
    env = dict(os.environ, UOINK_ISOLATED_PROFILE=str(tmp_path), UOINK_ISOLATED_PORT=str(unused_port()),
               UOINK_TEST_PACER_CLOCK=str(clock))
    children = []
    def start(marker, video):
        p = subprocess.Popen([sys.executable, "-c", child, marker, video], env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        children.append(p)
        return p
    def until(check):
        deadline = time.monotonic()+12
        while not check():
            assert time.monotonic() < deadline, "fixture did not reach its checkpoint"
            time.sleep(.02)
    try:
        first = start("entered-first", "abcdefghijk")
        until(lambda: (tmp_path / "entered-first").exists() or first.poll() is not None)
        assert first.poll() is None, first.stderr.read() if first.poll() is not None else ""
        second = start("entered-second", "bbcdefghijk")
        lines = []
        t = threading.Thread(target=lambda: lines.extend(second.stderr), daemon=True)
        t.start()
        until(lambda: any("Waiting" in line for line in lines) or second.poll() is not None)
        assert any("Waiting" in line for line in lines), lines
        assert not (tmp_path / "entered-second").exists()
        first.communicate("\n", timeout=8)
        assert first.returncode == 0
        staged = clock.with_suffix(".tmp")
        staged.write_text("1073", encoding="ascii")
        staged.replace(clock)
        until(lambda: (tmp_path / "entered-second").exists())
        second.stdin.write("\n")
        second.stdin.flush()
        assert second.wait(timeout=8) == 0
        assert json.loads(second.stdout.read())["waited_seconds"] == 73
    finally:
        for p in children:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=5)
