"""Unified queue and active jobs, without changing legacy status output."""
import json

import server
import uoink_cli as cli

from test_capture_queue_lane import queue, command


def test_queue_status_and_cancel_job(queue, capsys):
    command("add", "https://youtu.be/abcdefghijk", "https://youtu.be/bbcdefghijk", "--shelf", "Water")
    queue.mark_pending_running(1)
    before = command()
    assert "jobs" not in before
    assert cli.main(["queue", "status", "--shelf", "Water", "--limit", "1"]) == 0
    combined = json.loads(capsys.readouterr().out)
    assert len(combined["queue"]) == 1 and combined["state_counts"] == before["state_counts"]
    assert combined["running"]["pending_id"] == 1 and combined["next"]["pending_id"] == 2
    assert combined["jobs"][0]["id"] == "queue-1"
    assert isinstance(combined["eta_seconds"], int)
    assert cli.main(["queue", "status", "--text"]) == 0
    text = capsys.readouterr().out
    assert "queue-1" in text and "#2" in text and "last start" in text
    assert cli.main(["queue", "cancel", "--job", "queue-1", "--all"]) == 2
    assert cli.main(["queue", "cancel", "--job", "queue-1", "2"]) == 2
    assert cli.main(["queue", "cancel", "--job", "queue-1"]) == 0
    assert command("status", "--all")["state_counts"]["cancelled"] == 1
    assert queue.next_pending("9999")["pending_id"] == 2


def test_queue_status_rejects_malformed_save_without_blocking_other_rows(queue):
    command("add", "https://youtu.be/abcdefghijk", "https://youtu.be/bbcdefghijk", "--light")
    with queue.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET long_video_mode='save_full_original' WHERE pending_id=1")
    listing = command("status")
    assert len(listing["queue"]) == 2
    row = next(r for r in listing["queue"] if r["pending_id"] == 1)
    assert row["option_error"] == "invalid_capture_options"
    assert server._pending_with_long_video_mode(row)["option_error"] == "invalid_capture_options"
    assert server._retry_pending_one()
    assert command("--failed")["queue"][0]["last_error_code"] == "invalid_capture_options"
    assert queue.next_pending("9999")["pending_id"] == 2


def test_queue_status_does_not_offer_cancellation_during_publication(queue):
    command("add", "https://youtu.be/abcdefghijk")
    queue.mark_pending_running(1)
    with queue.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET status='publishing' WHERE pending_id=1")
    row = command("status")["jobs"][0]
    assert row["id"] == "queue-1" and row["phase"] == "publishing" and row["can_cancel"] is False
    assert not command("cancel", "--job", row["id"])["ok"]
    assert command("status")["running"]["status"] == "publishing"
