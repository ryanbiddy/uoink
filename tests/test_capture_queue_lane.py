"""Capture list contracts. All captures and all waits use fixtures."""
import json

import pytest

import index
import library_lookup
import server
import uoink_agent_runtime as runtime
import uoink_cli as cli
import uoink_mcp_tools as registry


@pytest.fixture
def queue(tmp_path, monkeypatch):
    db = index.Index.open(tmp_path / "index.db")
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(runtime, "helper_running", lambda _: False)
    monkeypatch.setattr(library_lookup, "lookup_library", lambda urls, **kw: {
        "ok": True, "results": [{"url": u, "saved": "saved.test" in u} for u in urls]})
    yield db
    db.close()


def command(*args):
    return cli.queue_command(cli.parser().parse_args(["queue", *args]), server)


def test_add_offline_aliases_priority_and_restart(queue, tmp_path):
    first = "https://youtu.be/abcdefghijk"
    path = tmp_path / "links.txt"
    path.write_text("# chosen\n\nhttps://www.youtube.com/watch?v=abcdefghijk\nhttps://saved.test/a\nbad\n",
                    encoding="utf-8-sig")
    answer = command("add", first, "--file", str(path), "--shelf", "Research", "--light", "--priority", "high")
    assert [r["status"] for r in answer["results"]] == ["queued", "already_queued", "already_saved", "rejected"]
    assert answer["ok"] is False and answer["code"] == "rejected"
    assert answer["helper_running"] is False
    row = queue.next_pending("9999")
    assert (row["shelf"], row["detail"], row["priority"]) == ("Research", "light", "high")
    queue.mark_pending_running(row["pending_id"])
    other = index.Index.open(tmp_path / "index.db")
    try:
        assert other.reset_running_pending() == 1
        assert other.next_pending("9999")["pending_id"] == row["pending_id"]
    finally:
        other.close()


def test_drain_controls_and_counts(queue, monkeypatch):
    slow, fast = "https://example.test/slow", "https://example.test/fast"
    command("add", slow, "--priority", "low")
    command("add", fast, "--priority", "high", "--shelf", "Picks")
    command("pause")
    assert command()["paused_reason"] == "paused_by_user"
    assert not server._retry_pending_one()
    command("resume")
    calls = []
    def save(name, args, **kwargs):
        calls.append((name, args))
        return {"ok": True, "item_id": "page_1"}
    monkeypatch.setattr(registry, "call_tool", save)
    assert server._retry_pending_one()
    assert calls == [("uoink_page", {"url": fast, "shelf": "Picks"})]
    command("cancel", slow)
    assert command("--all")["state_counts"] == dict(waiting=0, running=0, done=1, failed=0, cancelled=1)
    command("clear", "--done")
    assert command("--all")["state_counts"]["done"] == 0


@pytest.mark.parametrize("code,retries", [(c, 5) for c in ("busy", "network", "rate_limited", "bot_check")]
                         + [(c, 1) for c in ("blocked", "not_found", "unsupported", "invalid")])
def test_failures_and_manual_retry(queue, monkeypatch, code, retries):
    command("add", "https://example.test/item")
    monkeypatch.setattr(registry, "call_tool", lambda *a, **kw: {"ok": False, "code": code, "error": "fixture"})
    for attempt in range(retries):
        assert server._retry_pending_one()
        row = queue.get_pending(1)
        assert row["attempt_count"] == attempt + 1
        if attempt + 1 < retries:
            assert row["status"] == "pending" and row["retry_after"] > server._now_iso()
            queue.retry_pending_now(1)
    failed, = command("--failed")["queue"]
    assert failed["last_error_code"] == ("gave_up" if retries == 5 else code)
    command("retry", "--failed")
    assert queue.get_pending(1)["status"] == "pending"
    assert queue.get_pending(1)["attempt_count"] == 0


def test_a_queued_save_keeps_the_whole_linux_install_help(queue, monkeypatch):
    """The refusal is a dictionary; the row keeps its sentence, not a cut-off copy of the dictionary."""
    monkeypatch.setattr(server._platform.sys, "platform", "linux")
    monkeypatch.setattr(server._platform.shutil, "which", lambda name: None)
    refusal = server._platform.capability_refusal(server._platform.media_capability())
    command("add", "https://example.test/item")
    monkeypatch.setattr(registry, "call_tool", lambda *a, **kw: refusal)
    assert server._retry_pending_one()
    failed, = command("--failed")["queue"]
    assert failed["last_error_code"] == "media_requires_ffmpeg"
    stored = queue.get_pending(1)["last_error"]
    assert stored == refusal["reason"] and server.INSTALL_HELP_URL in stored and "apk add ffmpeg" in stored


def test_status_eta_and_jobs(queue):
    command("add", "https://youtu.be/abcdefghijk", "https://youtu.be/bbcdefghijk")
    status = command()
    assert status["paused_reason"] == "helper_not_running"
    assert status["eta_seconds"] == 60
    assert status["next"]["pending_id"] == 1
    queue.mark_pending_running(1)
    jobs = cli.jobs_command(cli.parser().parse_args(["jobs"]), server)["jobs"]
    job, = [j for j in jobs if j["kind"] == "queue_item"]
    assert job["elapsed_seconds"] >= 0
    assert cli.jobs_command(cli.parser().parse_args(["jobs", "cancel", job["id"]]), server)["ok"]
    assert queue.pending_status(1) == "cancelled"


def test_shared_pacing_clock_and_recovery(tmp_path):
    from capture_queue import YoutubePacer
    now = [1000.]
    pacer = YoutubePacer(tmp_path, 60, clock=lambda: now[0], jitter=lambda: .2)
    with pacer.request(interactive=True):
        pass
    assert pacer.status()["next_allowed_at"] == 1072
    other = YoutubePacer(tmp_path, 60, clock=lambda: now[0])
    assert other.status()["next_allowed_at"] == 1072
    pacer.refused("bot_check")
    assert other.status()["gap_seconds"] == 120
    for _ in range(10):
        pacer.clean_save()
    assert other.status()["gap_seconds"] == 60
