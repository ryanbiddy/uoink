"""`uoink queue` lists the retry queue straight from the index."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import index  # noqa: E402
import uoink_cli  # noqa: E402


@pytest.fixture
def idx(tmp_path):
    db = index.Index.open(tmp_path / "index.db")
    try:
        yield db
    finally:
        db.close()


def _server(db):
    import server
    return SimpleNamespace(_get_index=lambda: db, _sanitize_error=server._sanitize_error)


def test_queue_lists_waiting_rows_with_next_try_and_reason(idx):
    waiting = idx.enqueue_pending("https://x.com/a/status/1", 30, "2026-11-29T21:06:44")
    idx.set_pending_error(waiting, "youtube_rate_limit")
    done = idx.enqueue_pending("https://youtu.be/abcdefghijk", 30, "2026-11-29T20:00:00")
    idx._conn.execute("UPDATE pending_yoinks SET status='succeeded' WHERE pending_id=?", (done,))
    idx._conn.commit()

    out = uoink_cli.queue_command(SimpleNamespace(limit=50, all=False), _server(idx))
    assert out["ok"] is True
    assert [r["pending_id"] for r in out["queue"]] == [waiting]
    row = out["queue"][0]
    assert row["url"] == "https://x.com/a/status/1"
    assert row["status"] == "pending"
    assert row["retry_after"] == "2026-11-29T21:06:44"
    assert row["last_error"] == "youtube_rate_limit"
    assert out["counts"] == {"pending": 1, "succeeded": 1}

    everything = uoink_cli.queue_command(SimpleNamespace(limit=50, all=True), _server(idx))
    assert {r["pending_id"] for r in everything["queue"]} == {waiting, done}


def test_queue_limit_is_checked(idx):
    with pytest.raises(uoink_cli.UsageError):
        uoink_cli.queue_command(SimpleNamespace(limit=0, all=False), _server(idx))


def test_queue_is_a_cli_command():
    ns = uoink_cli.parser().parse_args(["queue", "--limit", "5", "--all"])
    assert (ns.command, ns.limit, ns.all) == ("queue", 5, True)


def test_queue_scrubs_credentials_from_old_errors(idx):
    row = idx.enqueue_pending("https://youtu.be/abcdefghijk", 30, "2026-11-29T21:00:00")
    idx.set_pending_error(row, "youtube_rate_limit: ERROR: HTTP Error 429 from "
                               "https://fixture-user:fixture-secret@media.example/v")
    out = uoink_cli.queue_command(SimpleNamespace(limit=50, all=True), _server(idx))
    assert "fixture-secret" not in out["queue"][0]["last_error"]
