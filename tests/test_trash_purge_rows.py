"""What the 30-day trash purge clears, and what outlives the item. No network."""
from __future__ import annotations

from datetime import datetime, timedelta

import server
import uoink_mcp_tools as tools
from tests.test_agent_saves import PAGE, offline
from tests.test_shelf_hand_set import helper, page_result

OLD = "2020-01-01T00:00:00"


def reply(method, body):
    handler = object.__new__(server.Handler)
    handler.headers = {}
    return server._handler_reply(handler, getattr(handler, method), body)


def remove(video_id):
    status, answer = reply("_handle_memory_delete", {"video_id": video_id})
    assert status == 200, answer


def backdate(idx, video_id, when):
    """Move an item's removal, and its trash folder, to an earlier time."""
    before = server._trash_folder_for(idx.get_yoink(video_id))
    with idx.write_transaction() as db:
        db.execute("UPDATE yoinks SET deleted_at=? WHERE video_id=?", (when, video_id))
    before.rename(server._trash_folder_for(idx.get_yoink(video_id)))


def _derived(idx, video_id):
    with idx.read_snapshot() as db:
        return {table: db.execute(f"SELECT COUNT(*) FROM {table} WHERE video_id=?", (video_id,)).fetchone()[0]
                for table in ("yoinks", "taxonomy", "item_opens", "claims", "entity_mentions", "citations")}


def test_purge_clears_the_rows_derived_from_the_item(helper, monkeypatch):
    monkeypatch.setattr(server.page_extractor, "extract_page", lambda idx, u, **kw: page_result(u))
    items = [tools.call_tool("uoink_page", {"url": PAGE + str(n)})["item_id"] for n in range(2)]
    for item in items:
        helper.upsert_taxonomy({"video_id": item, "hook_type": "demo", "topic": "Bread"})
        assert helper.mark_opened(item)
        helper.insert_citations(item, [{"kind": "transcript_chunk", "seq": 0, "text": "crumb"}])
        helper.record_entities(item, [{"name": "Levain", "type": "other", "mentions": [{"timestamp": 1}]}])
        with helper.write_transaction() as db:
            db.execute("INSERT INTO claims(video_id,claim_text,extracted_at) VALUES (?,'Rye rises faster',?)",
                       (item, OLD))
            db.execute("INSERT INTO engagement_events(video_id,event_type,ts_utc,source) VALUES (?,'opened',?,'dashboard')",
                       (item, OLD))
    gone, kept = items
    remove(gone)
    assert server._purge_trash() == 0 and _derived(helper, gone)["taxonomy"] == 1
    backdate(helper, gone, (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds"))
    trash = server._trash_folder_for(helper.get_yoink(gone))
    assert trash.is_dir()
    assert server._purge_trash() == 1
    assert not trash.exists()
    assert set(_derived(helper, gone).values()) == {0}
    assert set(_derived(helper, kept).values()) == {1}
    assert [row["video_id"] for row in helper.query_taxonomy()] == [kept]
    with helper.read_snapshot() as db:
        assert db.execute("SELECT mention_count FROM entities").fetchone()[0] == 1
        # Reading history outlives the item.
        assert db.execute("SELECT COUNT(*) FROM engagement_events WHERE video_id=?", (gone,)).fetchone()[0] == 1
