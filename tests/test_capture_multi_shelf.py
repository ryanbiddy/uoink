"""A later explicitly named shelf must not erase an earlier capture membership."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import index
import library_lookup as lookup
import library_pack
from test_shelf_audit import library, save


def save_to_two_shelves(library):
    _, _, db = library
    save(library, "page_multi", kind="page", shelf="Research", metadata={
        "url": "https://example.test/research", "has_body": True})
    row = db.get_yoink("page_multi")
    db.upsert_yoink(dict(row, topic="Research", shelf_by_hand=True), content="Saved fixture words.")
    db.upsert_yoink(dict(row, topic="Clocks", shelf_by_hand=True), content="Saved fixture words.")
    db.close()


def test_has_finds_the_same_item_on_both_requested_shelves(library):
    save_to_two_shelves(library)
    for shelf in ("research", "CLOCKS"):
        result = lookup.lookup_library(["https://example.test/research?utm_source=fixture"], shelf=shelf)
        assert result["ok"] and result["results"][0]["saved"]
        assert [item["item_id"] for item in result["results"][0]["items"]] == ["page_multi"]


def test_shelf_counts_and_audit_overlap_without_duplicating_global_bytes(library):
    save_to_two_shelves(library)
    counts = lookup.lookup_library()
    assert counts["total"] == 1
    assert {row["shelf"]: row["count"] for row in counts["shelves"]} == {"Research": 1, "Clocks": 1}
    total = lookup.audit_library()
    first = lookup.audit_library(shelf="Research")
    second = lookup.audit_library(shelf="Clocks")
    assert total["total"] == first["total"] == second["total"] == 1
    assert total["size_bytes"] == first["size_bytes"] == second["size_bytes"]


def test_each_shelf_export_contains_the_same_single_saved_item(library, tmp_path):
    save_to_two_shelves(library)
    for shelf in ("Research", "Clocks"):
        result = library_pack.pack_library(shelf=shelf, output=tmp_path / shelf, flat=True)
        assert result["ok"] and result["exported_count"] == 1
        assert [item["item_id"] for item in result["items"]] == ["page_multi"]


def test_cli_and_http_attach_without_refetch_and_refresh_on_same_shelf(library, monkeypatch, capsys):
    import server
    import uoink_cli as cli
    import uoink_mcp_tools as tools
    from tests.test_shelf_hand_set import page_result

    root, output, db = library
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", output)
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(tools, "_backend", server)
    calls = []
    def capture(idx, url, **kwargs):
        calls.append(url)
        return page_result(url)
    monkeypatch.setattr(server.page_extractor, "extract_page", capture)
    url = "https://example.test/coverage"
    assert cli.main(["capture", url, "--shelf", "Research"]) == 0
    first = json.loads(capsys.readouterr().out)
    handler = object.__new__(server.Handler)
    handler._send_json = lambda status, payload: payload
    second = handler._handle_extract_page({"url": url, "shelf": "Clocks"})
    assert calls == [url]
    assert second["video_id"] == first["item_id"] and second["shelves"] == ["Clocks", "Research"]
    added = tools.call_tool("uoink_page", {"url": url, "shelf": "Science"})
    assert calls == [url]
    assert added["shelves"] == ["Science", "Clocks", "Research"]
    assert tools.call_tool("uoink_page", {"url": url, "shelf": "Science"})["ok"]
    assert calls == [url, url]
    rebuilt_path = root / "new.db"
    with index.Index.open(rebuilt_path) as rebuilt:
        monkeypatch.setattr(server, "_get_index", lambda: rebuilt)
        server._run_backfill(root=output)
        row = rebuilt.get_yoink(first["item_id"])
        assert row and row["topic"] == "Science"
        assert rebuilt.search_yoinks_for_memory(topic="Research")["total"] == 1


def test_refresh_rebuild_and_exclusive_move(library):
    root, _, db = library
    _, path = save(library, "page_multi", kind="page")
    row = db.get_yoink("page_multi")
    for topic in ("Research", "Clocks"):
        db.upsert_yoink(dict(row, topic=topic, shelf_by_hand=True))
    db.upsert_yoink(dict(row, topic="Auto"))
    side = json.loads(path.read_text(encoding="utf-8"))
    assert side["topic"] == "Clocks" and side["shelves"] == ["Clocks", "Research"]
    with index.Index.open(root / "rebuilt.db") as rebuilt:
        rebuilt.upsert_yoink(dict(row, topic=side["topic"], shelves=side["shelves"], shelf_by_hand=True))
        assert rebuilt.search_yoinks_for_memory(topic=" research ")["total"] == 1
        rebuilt.set_shelf("page_multi", "Only", hand_seq=4)
        assert rebuilt.search_yoinks_for_memory(topic="Research")["total"] == 0


def test_concurrent_capture_shelves_union(library):
    root, _, db = library
    save(library, "page_multi", kind="page", shelf="Original")
    row = db.get_yoink("page_multi")
    db.upsert_yoink(dict(row, shelf_by_hand=True))
    barrier = threading.Barrier(2)
    def capture(name):
        with index.Index.open(root / "index.db") as writer:
            barrier.wait(timeout=10)
            writer.upsert_yoink(dict(row, topic=name, shelf_by_hand=True))
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(capture, ("Research", "Clocks")))
    counts = lookup.lookup_library()
    assert {s["shelf"] for s in counts["shelves"]} == {"Clocks", "Research", "Original"}
    side = json.loads(open(row["sidecar_path"], encoding="utf-8").read())
    assert side["topic"] == db.get_yoink("page_multi")["topic"]
    assert set(side["shelves"]) == {"Clocks", "Research", "Original"}


def test_overlapping_hints_keep_each_call_and_retire_individually(tmp_path):
    import shelf_router
    url = "https://example.test/together"
    first = threading.Event()
    second = threading.Event()
    def a():
        with shelf_router.capture_hints(tmp_path, url):
            shelf_router.remember_hints(tmp_path, [(url, "Research")], by_hand=True)
            first.set()
            assert second.wait(5)
            assert shelf_router.hint_for(tmp_path, url) == "Research"
    def b():
        assert first.wait(5)
        with shelf_router.capture_hints(tmp_path, url):
            shelf_router.remember_hints(tmp_path, [(url, "Clocks")], by_hand=True)
            assert shelf_router.hint_for(tmp_path, url) == "Clocks"
        second.set()
    with ThreadPoolExecutor(2) as pool:
        one = pool.submit(a)
        pool.submit(b).result()
        one.result()
    assert shelf_router.hint_entry(tmp_path, url) is None


def test_legacy_busy_queue_retains_both_requested_shelves(library):
    import shelf_router
    root, _, db = library
    url = "https://youtu.be/abcdefghijk"
    for shelf in ("Research", "Clocks"):
        with shelf_router.capture_hints(root, url):
            shelf_router.remember_hints(root, [(url, shelf)], by_hand=True)
            pid, _ = db.enqueue_pending_once(url, 30, "2000")
    with index.Index.open(root / "index.db") as worker:
        assert worker.mark_pending_running(pid)
        with worker.capture_writer(pid):
            save((root, root / "output", worker), "abcdefghijk", shelf="Clocks",
                 metadata={"url": url, "has_transcript_words": True})
    assert lookup.lookup_library([url], shelf="Research")["results"][0]["saved"]


def test_legacy_completion_applies_choices_after_publication(library):
    import shelf_router

    root, _, db = library
    url = "https://youtu.be/abcdefghijk"
    for shelf in ("Research", "Clocks"):
        with shelf_router.capture_hints(root, url):
            shelf_router.remember_hints(root, [(url, shelf)], by_hand=True)
            pid, _ = db.enqueue_pending_once(url, 30, "2000")
    assert db.mark_pending_running(pid)
    _, side = save(library, "abcdefghijk", metadata={"url": url, "has_transcript_words": True})
    assert db.mark_pending_succeeded(pid, "fixture", expected_status="running")
    assert json.loads(side.read_text())["shelves"] == ["Clocks", "Research"]


def test_metadata_repair_preserves_newer_choices(library):
    import shelf_router

    _, _, db = library
    save(library, "page_multi", kind="page")
    row = db.get_yoink("page_multi")
    db.upsert_yoink(dict(row, topic="Clocks", shelf_by_hand=True))
    db.update_corpus_text("page_multi", content="Repaired text.", metadata_json=row["metadata_json"])
    latest = db.get_yoink("page_multi")
    assert shelf_router.capture_shelves(latest["topic"], latest["metadata_json"]) == ["Clocks", "Research"]


def test_normal_library_filters_and_move_undo(library, monkeypatch):
    import server
    from uoink_core.local_search import IndexSources

    root, output, db = library
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", output)
    _, side = save(library, "page_multi", kind="page")
    row = db.get_yoink("page_multi")
    for shelf in ("Research Notes", "Clocks"):
        db.upsert_yoink(dict(row, topic=shelf, shelf_by_hand=True))
    facets = db.corpus_facets()["topic"]
    assert {"value": "Research Notes", "count": 1} in facets
    filters = {"topic": "  RESEARCH   notes "}
    reply = server._library_search(db, q="", kind=None, sort="newest", limit=20, offset=0, filters=filters)
    assert [r["video_id"] for r in reply["results"]] == ["page_multi"]
    assert len(IndexSources(db).snapshot(filters=filters)) == 1
    move = server._reshelve([("page_multi", "Only")])
    assert move["moved"] == 1
    assert json.loads(side.read_text())["shelves"] == ["Only"]
    assert server._shelf_undo(move["batch_id"])["restored"] == 1
    names = json.loads(side.read_text())["shelves"]
    assert names == ["Clocks", "Research Notes", "Research"]


def test_sync_failure_keeps_choice_and_reports_id(library, monkeypatch):
    import shelf_router
    from library_lookup import reuse_for_shelf

    root, output, db = library
    url = "https://example.test/research"
    save(library, "page_multi", kind="page", metadata={"url": url, "has_body": True})
    def locked(*args, **kwargs):
        raise PermissionError("fixture sidecar is locked")
    monkeypatch.setattr(shelf_router, "sync_files", locked)
    result = reuse_for_shelf(db, root, output, url, "Clocks", ("page",))
    assert result["files_not_updated"] == ["page_multi"]
    assert result["shelves"] == ["Clocks", "Research"]
    assert lookup.lookup_library([url], shelf="Clocks")["results"][0]["saved"]
    import server
    import uoink_mcp_tools as tools
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(server, "DESKTOP_ROOT", output)
    monkeypatch.setattr(tools, "_backend", server)
    refresh = tools._single_save_result("uoink_page", {"url": url}, {"ok": True, "video_id": "page_multi"})
    assert refresh["files_not_updated"] == ["page_multi"] and refresh["shelves"] == result["shelves"]


def test_full_request_does_not_reuse_a_light_video(library):
    from library_lookup import reuse_for_shelf

    root, output, db = library
    url = "https://youtu.be/abcdefghijk"
    save(library, "abcdefghijk", metadata={"url": url, "has_transcript_words": True, "long_video_mode": "agent_light"})
    assert reuse_for_shelf(db, root, output, url, "Clocks", ("video",)) is None
    assert reuse_for_shelf(db, root, output, url, "Clocks", ("video",), light=True)["already_saved"]


def test_x_saved_text_queues_only_its_missing_video(library, monkeypatch):
    import capture_queue
    import server
    import uoink_agent_runtime as runtime

    root, _, db = library
    url = "https://x.com/fixture/status/123456789012345678"
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(runtime, "helper_running", lambda _: False)
    save(library, "x_fixture", kind="x_thread", metadata={"url": url, "has_body": True, "has_video": True})
    result = capture_queue.add(server, [url], "Clocks", "full", "normal")
    assert result["results"][0]["status"] == "queued"
    entry = db.next_pending("9999")
    assert json.loads(entry["result_json"])["remaining_video_url"] == url
    assert db.get_yoink("x_fixture")["topic"] == "Clocks"
    called = []
    def video(handler, body, source):
        called.append(source)
        save(library, "media_fixture", kind="video", metadata={"url": source, "has_transcript_words": True})
        return 200, {"ok": True, "video_id": "media_fixture"}
    monkeypatch.setattr(server, "_capture_x_video", video)
    assert db.mark_pending_running(entry["pending_id"])
    assert capture_queue.settle(server, db, entry)
    assert called == [url]
    assert db.pending_status(entry["pending_id"]) == "succeeded"
    assert db.get_yoink("media_fixture")["topic"] == "Clocks"


def test_simultaneous_new_shelves_reuse_the_same_complete_files(library, monkeypatch):
    from uoink_core import storage
    root, output, db = library
    url = "https://example.test/research"
    save(library, "page_multi", kind="page", metadata={"url": url, "has_body": True})
    ready = threading.Barrier(2)
    read = storage.read_checked_json

    def read_together(*args):
        value = read(*args)
        ready.wait(timeout=5)
        return value

    monkeypatch.setattr(storage, "read_checked_json", read_together)
    def attach(shelf):
        with index.Index.open(root / "index.db") as writer:
            return lookup.reuse_for_shelf(writer, root, output, url, shelf, ("page",))
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(attach, ("Clocks", "Science")))
    assert all(reply and reply["already_saved"] for reply in replies)
    assert {row["shelf"] for row in lookup.lookup_library()["shelves"]} == {"Research", "Clocks", "Science"}


def test_x_legacy_video_and_text_share_url_but_reuse_independently(library):
    root, output, db = library
    url = "https://x.com/fixture/status/123456789012345678"
    save(library, "x_fixture", kind="x_thread", metadata={"url": url, "has_body": True})
    save(library, "fixture-video", kind="x_thread", metadata={"url": url, "has_transcript_words": True})
    text = lookup.reuse_for_shelf(db, root, output, url, "Clocks", ("x_thread", "x_article"))
    video = lookup.reuse_for_shelf(db, root, output, url, "Clocks", ("video", "short_video"))
    assert text["video_id"] == "x_fixture" and video["video_id"] == "fixture-video"
    assert text["shelves"] == video["shelves"] == ["Clocks", "Research"]


def test_repeated_queue_choice_sets_latest_primary_and_cancel_is_scoped(library, monkeypatch):
    import capture_queue
    import server
    import uoink_agent_runtime as runtime

    root, _, db = library
    url = "https://example.test/research"
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(runtime, "helper_running", lambda _: False)
    cancelled = capture_queue.add(server, [url], "Cancelled", "full", "normal")["results"][0]["pending_id"]
    db.cancel_pending(cancelled)
    for shelf in ("Research", "Clocks", "Research"):
        result = capture_queue.add(server, [url], shelf, "full", "normal")["results"][0]
    assert result["pending_id"] != cancelled
    save(library, "page_multi", kind="page", metadata={"url": url, "has_body": True})
    entry = db.next_pending("9999")
    assert db.mark_pending_running(entry["pending_id"])
    assert capture_queue.settle(server, db, entry)
    latest = json.loads(db.get_pending(entry["pending_id"])["result_json"])
    assert latest["shelves"] == ["Research", "Clocks"]
    assert lookup.lookup_library([url], shelf="Cancelled")["results"][0]["saved"] is False


def test_queue_remembers_default_light_across_restart(library, monkeypatch):
    import capture_queue
    import server
    import uoink_agent_runtime as runtime

    root, _, db = library
    url = "https://youtu.be/abcdefghijk"
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(server, "_read_settings", lambda: {"agent_default_detail": "light"})
    monkeypatch.setattr(runtime, "helper_running", lambda _: False)
    assert capture_queue.add(server, [url], "Clocks", None, "normal")["ok"]
    save(library, "abcdefghijk", metadata={"url": url, "has_transcript_words": True, "long_video_mode": "agent_light"})
    with index.Index.open(root / "index.db") as worker:
        row = worker.next_pending("9999")
        assert row["detail"] == "light"
        assert worker.mark_pending_running(row["pending_id"])
        assert capture_queue.settle(server, worker, row)
        assert worker.pending_status(row["pending_id"]) == "succeeded"


def test_legacy_whitespace_primary_and_deleted_filter(library):
    _, _, db = library
    save(library, "old", shelf="\u00a0\t")
    save(library, "gone", shelf="Uncategorized")
    with db.write_transaction() as conn:
        conn.execute("UPDATE yoinks SET deleted_at='2026-12-01' WHERE video_id='gone'")
    counts = lookup.lookup_library()
    assert counts["shelves"] == [{"shelf": "Uncategorized", "count": 1}]
    assert [r["video_id"] for r in db.query_by_facets(topic="Uncategorized")] == ["old"]


def test_queued_second_shelf_survives_restart(library, monkeypatch):
    import capture_queue
    import server
    import uoink_agent_runtime as runtime

    root, _, db = library
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(runtime, "helper_running", lambda _: False)
    url = "https://example.test/research"
    for name in ("Research", "Clocks"):
        assert capture_queue.add(server, [url], name, "full", "normal")["ok"]
    save(library, "page_multi", kind="page", metadata={"url": url, "has_body": True})
    with index.Index.open(root / "index.db") as worker:
        row = worker.next_pending("9999")
        assert worker.mark_pending_running(row["pending_id"])
        assert capture_queue.settle(server, worker, row)
        assert worker.pending_status(row["pending_id"]) == "succeeded"
    assert lookup.lookup_library([url], shelf="Clocks")["results"][0]["saved"]
    assert lookup.lookup_library([url], shelf="Research")["results"][0]["saved"]



def test_full_request_on_a_light_capture_is_requeued_not_succeeded(tmp_path):
    """A full request that finds only a light capture is not a finished save."""
    import json as _json
    import index
    now = "2026-12-11T03:10:00"
    with index.Index.open(tmp_path / "index.db") as db:
        db.upsert_yoink({
            "video_id": "light1", "slug": "light1", "title": "Light", "source_type": "video",
            "yoinked_at": now, "corpus_path": "light.md", "sidecar_path": "light.json",
            "metadata_json": _json.dumps({"url": "https://youtu.be/abcdefghijk", "long_video_mode": "agent_light",
                                          "has_transcript_words": True}),
        }, content="words")
        full_id, _ = db.enqueue_pending_once("https://youtu.be/abcdefghijk", 30, now, "full")
        with db.write_transaction() as conn:
            conn.execute("UPDATE pending_yoinks SET shelf=?, detail=?, status='running' WHERE pending_id=?",
                         ("Clocks", "full", full_id))
            db.remember_pending_shelf(conn, full_id, "Clocks")
        returned = db.mark_pending_succeeded(full_id, "job", expected_status="running")
        assert returned == "requeued"
        assert db.pending_status(full_id) == "pending"
        with db.read_snapshot() as conn:
            detail = conn.execute("SELECT detail FROM pending_yoinks WHERE pending_id=?", (full_id,)).fetchone()[0]
            assert detail == "full"
            assert "Clocks" in db.pending_capture_shelves(conn, full_id)
        assert db.get_yoink("light1")["topic"] in (None, "")


def test_legacy_worker_does_not_record_a_requeued_row_as_saved():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "server.py").read_text(encoding="utf-8")
    settle = source.index("settled = idx.mark_pending_succeeded(")
    body = source[settle:settle + 1500]
    assert body.index('isinstance(settled, str)') < body.index("_record_single_extract_job(")


def test_full_request_without_shelves_on_a_light_capture_is_requeued(tmp_path):
    import json as _json
    import index
    now = "2026-12-11T03:10:00"
    with index.Index.open(tmp_path / "index.db") as db:
        db.upsert_yoink({
            "video_id": "light2", "slug": "light2", "title": "Light", "source_type": "video",
            "yoinked_at": now, "corpus_path": "light.md", "sidecar_path": "light.json",
            "metadata_json": _json.dumps({"url": "https://youtu.be/bbbbbbbbbbb", "long_video_mode": "agent_light",
                                          "has_transcript_words": True}),
        }, content="words")
        full_id, _ = db.enqueue_pending_once("https://youtu.be/bbbbbbbbbbb", 30, now, "full")
        with db.write_transaction() as conn:
            conn.execute("UPDATE pending_yoinks SET status='running' WHERE pending_id=?", (full_id,))
        assert db.mark_pending_succeeded(full_id, "job", expected_status="running") == "requeued"
        assert db.pending_status(full_id) == "pending"
        # A full capture already in the library settles normally.
        db.upsert_yoink({
            "video_id": "full1", "slug": "full1", "title": "Full", "source_type": "video",
            "yoinked_at": now, "corpus_path": "f.md", "sidecar_path": "f.json",
            "metadata_json": _json.dumps({"url": "https://youtu.be/ccccccccccc", "has_transcript_words": True}),
        }, content="words")
        other, _ = db.enqueue_pending_once("https://youtu.be/ccccccccccc", 30, now, "full")
        with db.write_transaction() as conn:
            conn.execute("UPDATE pending_yoinks SET status='running' WHERE pending_id=?", (other,))
        assert db.mark_pending_succeeded(other, "job", expected_status="running") is True
        assert db.pending_status(other) == "succeeded"


def test_publication_retry_does_not_record_a_requeued_row_as_saved():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "server.py").read_text(encoding="utf-8")
    assert 'requeued = isinstance(settled, str)' in source
    assert "if superseded or requeued:" in source
    start = source.index("def _retry_publication_one(")
    body = source[start:source.index("\ndef ", start + 10)]
    assert body.index("if superseded or requeued:") < body.index("recorded = _record_single_extract_job(")


def _light_and_full_rows(db, now):
    import json as _json
    for vid, mode in (("aaa_light", "agent_light"), ("zzz_full", None)):
        meta = {"url": "https://youtu.be/ddddddddddd", "has_transcript_words": True}
        if mode:
            meta["long_video_mode"] = mode
        db.upsert_yoink({"video_id": vid, "slug": vid, "title": vid, "source_type": "video",
                         "yoinked_at": now, "corpus_path": vid + ".md", "sidecar_path": vid + ".json",
                         "metadata_json": _json.dumps(meta)}, content="words")


def test_the_published_capture_decides_not_another_row_for_the_link(tmp_path):
    """An older light row for the same link must not requeue a real full save."""
    import index
    now = "2026-12-11T03:10:00"
    with index.Index.open(tmp_path / "index.db") as db:
        _light_and_full_rows(db, now)
        pid, _ = db.enqueue_pending_once("https://youtu.be/ddddddddddd", 30, now, "full")
        with db.write_transaction() as conn:
            conn.execute("UPDATE pending_yoinks SET status='running' WHERE pending_id=?", (pid,))
        assert db.mark_pending_succeeded(pid, "job", expected_status="running",
                                         published={"item_id": "zzz_full", "light": False}) is True
        assert db.pending_status(pid) == "succeeded"


def test_a_capture_that_stays_light_cannot_requeue_forever(tmp_path):
    import index
    now = "2026-12-11T03:10:00"
    with index.Index.open(tmp_path / "index.db") as db:
        _light_and_full_rows(db, now)
        pid, _ = db.enqueue_pending_once("https://youtu.be/ddddddddddd", 30, now, "full")
        outcomes = []
        for _ in range(6):
            with db.write_transaction() as conn:
                conn.execute("UPDATE pending_yoinks SET status='running' WHERE pending_id=?", (pid,))
            outcomes.append(db.mark_pending_succeeded(pid, "job", expected_status="running",
                                                      published={"item_id": "aaa_light", "light": True}))
            if outcomes[-1] != "requeued":
                break
        assert outcomes == ["requeued"] * 3 + ["light_only"]
        assert db.pending_status(pid) == "failed"
        with db.read_snapshot() as conn:
            code = conn.execute("SELECT last_error_code FROM pending_yoinks WHERE pending_id=?", (pid,)).fetchone()[0]
        assert code == "light_only"


def test_upsert_joins_a_caller_transaction_like_before(tmp_path):
    """3.19 callers that write first and then upsert in one transaction keep working."""
    import json as _json
    import index
    with index.Index.open(tmp_path / "index.db") as db:
        db._conn.execute("INSERT INTO yoinks (video_id, slug, title, yoinked_at, corpus_path, sidecar_path) "
                         "VALUES ('first', 'first', 'First', '2026-01-01', 'a.md', 'a.json')")
        assert db._conn.in_transaction
        db.upsert_yoink({"video_id": "second", "slug": "second", "title": "Second", "source_type": "video",
                         "yoinked_at": "2026-01-01", "corpus_path": "b.md", "sidecar_path": "b.json",
                         "metadata_json": _json.dumps({"url": "https://example.test/b"})}, content="words")
        assert not db._conn.in_transaction
        assert db.get_yoink("first") and db.get_yoink("second")


def test_local_search_topic_filter_works_on_a_plain_connection():
    import sqlite3
    from index import facet_filter, _register_shelf_filter
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE yoinks (video_id TEXT, topic TEXT, metadata_json TEXT)")
    conn.execute("INSERT INTO yoinks VALUES ('a', 'Food', '{}')")
    _register_shelf_filter(conn)
    rows = conn.execute(f"SELECT video_id FROM yoinks y WHERE {facet_filter('topic')}", ("Food",)).fetchall()
    assert rows == [("a",)]
