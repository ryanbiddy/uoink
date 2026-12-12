"""Studio and Activity can open simultaneously during a dashboard refresh."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading

import pytest

from index import Index
import channels
import library_analysis
import mobile_playlists
import page_extractor
import writing_studio as studio


@pytest.mark.parametrize("read", [
    studio.active_style_anchor_count, studio.style_anchor_count,
    studio.list_style_anchors, studio.list_default_anchors, studio.list_pieces,
    lambda idx: studio.get_piece(idx, 1), lambda idx: studio.get_style_anchor(idx, 1),
    lambda idx: studio._next_version(idx, "abc", None), lambda idx: studio._next_version(idx, None, 1),
    # Settings and Sources open alongside the Activity summary as well.
    channels.list_channels, channels.self_yoink_rows, channels.recognize_now,
    lambda idx: channels.get_channel(idx, "@example"),
    lambda idx: channels.is_self_channel(idx, "Example"),
    mobile_playlists.list_playlists, mobile_playlists.list_events,
    mobile_playlists.list_taste_captures, lambda idx: mobile_playlists.get_playlist(idx, 1),
    page_extractor.list_allowed, lambda idx: page_extractor._get_allowed(idx, 1),
    lambda idx: page_extractor.host_is_allowed(idx, "https://example.org/articles/"),
])
def test_dashboard_shared_reads_take_index_lock(tmp_path, read):
    with Index.open(tmp_path / "index.db") as idx:
        queries = []
        idx._conn.set_trace_callback(lambda sql: queries.append((sql, idx._lock._is_owned())))
        try:
            read(idx)
        finally:
            idx._conn.set_trace_callback(None)
        assert queries
        assert not [sql for sql, locked in queries if not locked]


def test_studio_waits_for_activity_snapshot_before_using_connection(tmp_path, monkeypatch):
    # Stop Activity between SQL statements, with its SQLite progress handler
    # installed. Observe which boundary Studio reaches first, without asking
    # two native threads to contend inside SQLite and risk a real deadlock.
    with Index.open(tmp_path / "index.db") as idx:
        lock = idx._lock
        entered = threading.Event()
        events = []
        arrival = threading.Event()
        release = threading.Event()
        thread = threading.local()
        verify = library_analysis._verify_tables

        def observe(label):
            if getattr(thread, "studio", False):
                events.append(label)
                arrival.set()

        class ObservedLock:
            def acquire(self, *args, **kwargs):
                observe("lock")
                return lock.acquire(*args, **kwargs)

            def release(self):
                lock.release()

            def __enter__(self):
                self.acquire()
                return self

            def __exit__(self, *exc):
                self.release()

        def pause(conn):
            assert conn is idx._conn and conn.in_transaction
            entered.set()
            assert release.wait(3)
            return verify(conn)

        def load_styles():
            thread.studio = True
            return studio.active_style_anchor_count(idx)

        with monkeypatch.context() as patch:
            patch.setattr(library_analysis, "_verify_tables", pause)
            patch.setattr(idx, "_lock", ObservedLock())
            idx._conn.set_trace_callback(lambda sql: observe("sql"))
            try:
                with ThreadPoolExecutor(max_workers=2) as workers:
                    report = workers.submit(library_analysis.get_library_activity, {
                        "interval": {"start": "2026-09-05T00:00:00.000Z", "end": "2026-09-07T00:00:00.000Z"},
                    }, db=idx, clock=datetime(2026, 9, 8, 12, tzinfo=timezone.utc))
                    try:
                        assert entered.wait(2)
                        anchors = workers.submit(load_styles)
                        assert arrival.wait(2)
                        assert events == ["lock"]
                    finally:
                        release.set()
                    answer = report.result(timeout=3)
                    assert answer.get("ok"), answer.get("error")
                    assert anchors.result(timeout=3) == 0
                    assert events == ["lock", "sql"]
            finally:
                idx._conn.set_trace_callback(None)
        assert not idx._conn.in_transaction
