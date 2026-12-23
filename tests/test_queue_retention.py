"""Finished queue rows are dropped by age. Offline fixtures only."""
from __future__ import annotations

from datetime import datetime, timedelta

import capture_queue
import server
from tests.test_light_and_complete import video_env, video_fixture
from tests.test_light_queue_resume import library
from tests.test_transcript_only_capture import URL

VIDEO = "showep00001"


def test_dropping_a_finished_queue_row_keeps_the_pin_it_carried(library):
    import moments
    pid = library.idx.enqueue_pending(URL, 30, "2000")
    moments.add(library.idx, VIDEO, 42, pending_id=pid)
    assert capture_queue.worker_pass(server)
    assert library.idx.get_pending(pid)["status"] == "succeeded"
    assert library.idx.prune_pending(datetime.now() + timedelta(days=31)) == 1
    assert [pin["seconds"] for pin in moments.for_item(library.idx, VIDEO)] == [42]


def test_finished_queue_rows_are_dropped_after_30_days(library):
    idx = library.idx
    old = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
    recent = (datetime.now() - timedelta(days=29)).isoformat(timespec="seconds")
    ids = {}
    for source in (None, "youtube_video"):
        for status in ("succeeded", "cancelled", "failed", "pending", "running"):
            for when in (old, recent):
                pid = idx.enqueue_pending(f"https://www.youtube.com/watch?v={len(ids):011d}", 30, "2999")
                with idx.write_transaction() as db:
                    db.execute("UPDATE pending_yoinks SET source=? WHERE pending_id=?", (source, pid))
                    db.execute("UPDATE pending_yoinks SET status=? WHERE pending_id=?", (status, pid))
                    db.execute("UPDATE pending_yoinks SET queued_at=?,updated_at=? WHERE pending_id=?",
                               (old, when, pid))
                ids[source, status, when] = pid
    assert idx.prune_pending(datetime.now()) == 4
    left = {key for key, pid in ids.items() if idx.get_pending(pid)}
    # Failed rows stay: Activity still offers to retry them.
    assert set(ids) - left == {(s, status, old) for s in (None, "youtube_video")
                              for status in ("succeeded", "cancelled")}
