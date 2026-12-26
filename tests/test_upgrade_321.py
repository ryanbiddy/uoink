"""A populated 3.20 library (schema 44) upgrades to 3.21 (schema 46) intact.

Offline, isolated fixtures only. The 3.20 library is built with the real
migration files 0001-0044 and the same product calls 3.20 used (saves,
shelf choices, the capture queue, pins, settings). Set
UOINK_UPGRADE_FROM_SOURCE to an unpacked 3.20 source tree to also build the
library with that release's own code in a child process.
"""
import inspect
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

OLD_SCHEMA = 44
NEW_SCHEMA = 46
NEW_TABLES = {"sponsor_reads", "connected_events", "connected_scans", "connected_items", "connected_edits"}
NEW_INDEXES = {"connected_by_item", "connected_order", "connected_urls"}
VIDEO = "abcdefghijk"
QUEUED = "https://example.test/queued"
CANCELLED = "https://example.test/cancelled"
WORDS = "Zebrafish café naïve 東京 lighthouse notes."
SETTINGS = {"agent_default_detail": "full", "youtube_pace_seconds": 120, "comment_intelligence_enabled": True}


# --------------------------------------------------------------------------
# Building the 3.20 library. Imports stay inside functions so a child process
# can run this with the 3.20 source first on sys.path.
# --------------------------------------------------------------------------
def _patch(target, name, value, undo):
    undo.append((target, name, getattr(target, name)))
    setattr(target, name, value)


def _save(idx, output, item_id, *, title, shelf, url, kind="video", words=WORDS, sidecar=None):
    folder = output / item_id
    folder.mkdir(parents=True, exist_ok=True)
    corpus, side = folder / f"{item_id}.md", folder / f"{item_id}.json"
    corpus.write_text(words + "\n", encoding="utf-8", newline="\n")
    side.write_text(json.dumps(sidecar or {"url": url}), encoding="utf-8")
    idx.upsert_yoink({
        "video_id": item_id, "slug": item_id, "title": title, "topic": shelf, "channel": "Sample",
        "source_type": kind, "platform": "youtube" if kind == "video" else "web",
        "yoinked_at": "2026-12-01T12:00:00Z", "corpus_path": str(corpus), "sidecar_path": str(side),
        "metadata_json": json.dumps({"url": url, "has_transcript_words": True, "has_body": True}),
    }, content=words)


def populate(root):
    """Build a used library at whatever schema the importable code ships."""
    import capture_queue
    import index
    import library_lookup
    import moments
    import server
    import uoink_agent_runtime

    root = Path(root)
    output = root / "output"
    output.mkdir(parents=True, exist_ok=True)
    undo = []
    idx = index.Index.open(root / "index.db")
    try:
        _patch(server, "DATA_ROOT", root, undo)
        _patch(server, "_get_index", lambda: idx, undo)
        _patch(server, "_settings_path", lambda: root / "settings.json", undo)
        _patch(library_lookup.isolation, "data_root", lambda _=None: root, undo)
        _patch(library_lookup, "sidecar_roots", lambda _: [output], undo)
        _patch(uoink_agent_runtime, "helper_running", lambda _: False, undo)

        # 3.20 stored the owner's choices from any settings save. 3.21 stores the
        # video default only on an explicit owner choice.
        choice = ({"agent_choice": SETTINGS["agent_default_detail"]}
                  if "agent_choice" in inspect.signature(server._write_settings).parameters else {})
        server._write_settings(dict(SETTINGS), **choice)
        _save(idx, output, VIDEO, title="Café — 東京 lighthouse", shelf="Research",
              url="https://www.youtube.com/watch?v=" + VIDEO, sidecar={
                  "url": "https://www.youtube.com/watch?v=" + VIDEO,
                  "transcript": [{"start": 0, "end": 4, "text": "Our first garden."},
                                 {"start": 4, "end": 9, "text": "This episode is sponsored by Iris."},
                                 {"start": 9, "end": 12, "text": "Garden after rain."}]})
        _save(idx, output, "page_garden", title="Garden page", shelf="Garden",
              url="https://example.test/garden", kind="page")
        _save(idx, output, "page_water", title="Harbor page", shelf="Water",
              url="https://example.org/harbor", kind="page")
        _save(idx, output, "page_gone", title="Deleted page", shelf="Water",
              url="https://example.org/gone", kind="page")
        with idx.write_transaction() as db:
            assert sorted(idx.add_capture_shelves(db, VIDEO, ["Clocks"])) == ["Clocks", "Research"]
            db.execute("UPDATE yoinks SET deleted_at='2026-12-02T00:00:00Z' WHERE video_id='page_gone'")
        assert idx.sync_capture_shelves(VIDEO)
        assert moments.add(idx, VIDEO, 34) == {"pinned_seconds": 34}

        for shelf in ("Research", "Clocks"):
            assert capture_queue.add(server, [QUEUED], shelf, "full", "normal")["ok"]
        cancelled = capture_queue.add(server, [CANCELLED], "Garden", "full", "normal")
        assert cancelled["ok"]
        assert capture_queue.control(idx, "cancel", [str(cancelled["results"][0]["pending_id"])])["changed"] == 1
        assert capture_queue.control(idx, "pause")["ok"]
        return {"schema": idx.schema_version(), "index_file": index.__file__}
    finally:
        idx.close()
        for target, name, value in reversed(undo):
            setattr(target, name, value)


# --------------------------------------------------------------------------
# Reading a database without product code, so comparisons cannot be fooled
# by the code under test.
# --------------------------------------------------------------------------
def _connect(path):
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = None
    return conn


def _schema(conn):
    return {(t, n): " ".join((s or "").split()) for t, n, s in conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_autoindex%'")}


def _tables(conn):
    return sorted(n for t, n in _schema(conn) if t == "table")


def dump(path):
    """Every row of every table, order independent."""
    with _connect(path) as conn:
        return {name: sorted(map(repr, conn.execute(f'SELECT * FROM "{name}"'))) for name in _tables(conn)}


def _versions(path):
    with _connect(path) as conn:
        return [v for (v,) in conn.execute("SELECT version FROM schema_version ORDER BY version")]


def _shipped(upto):
    """Shipped migration numbers (some numbers were never used)."""
    import index
    return [v for v, _ in index._discover_migrations() if v <= upto]


def _old_migrations(tmp_path, real):
    folder = tmp_path / f"migrations-through-{OLD_SCHEMA}"
    folder.mkdir()
    for source in real.glob("*.sql"):
        if int(source.name.split("_", 1)[0]) <= OLD_SCHEMA:
            shutil.copy2(source, folder / source.name)
    return folder


@pytest.fixture
def product(monkeypatch):
    import index
    import library_lookup
    import server
    import uoink_agent_runtime
    return index, library_lookup, server, uoink_agent_runtime


@pytest.fixture
def library_320(tmp_path, monkeypatch, product):
    index = product[0]
    real = index._MIGRATIONS_DIR
    assert index.latest_schema_version() == NEW_SCHEMA
    root = tmp_path / "profile"
    monkeypatch.setattr(index, "_MIGRATIONS_DIR", _old_migrations(tmp_path, real))
    assert populate(root)["schema"] == OLD_SCHEMA
    monkeypatch.setattr(index, "_MIGRATIONS_DIR", real)
    return root


def _bind(monkeypatch, product, root, idx):
    _, library_lookup, server, runtime = product
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "_settings_path", lambda: root / "settings.json")
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _=None: root)
    monkeypatch.setattr(library_lookup, "sidecar_roots", lambda _: [root / "output"])
    monkeypatch.setattr(runtime, "helper_running", lambda _: False)


def check_upgrade(root, monkeypatch, product):
    """Open a schema 44 library with 3.21 and prove nothing was lost."""
    import capture_queue
    import moments
    from uoink_core.connected_store import Catalog
    from uoink_core.sponsor_reads import dispatch

    index, library_lookup, server, _ = product
    db_path = root / "index.db"
    assert _versions(db_path) == _shipped(OLD_SCHEMA)
    assert index.schema_migration_status(db_path) == {
        "database_exists": True, "current": OLD_SCHEMA, "latest": NEW_SCHEMA, "pending": True}
    before = dump(db_path)
    assert not NEW_TABLES & set(before)
    stored_settings = json.loads((root / "settings.json").read_text("utf-8"))
    files_before = {p.name for p in root.iterdir()}

    idx = index.Index.open(db_path)
    try:
        assert idx.schema_version() == NEW_SCHEMA
    finally:
        idx.close()
    after = dump(db_path)
    assert _versions(db_path) == _shipped(NEW_SCHEMA)
    for table, rows in before.items():
        if table != "schema_version":
            assert after[table] == rows, f"{table} changed during the upgrade"
    assert NEW_TABLES <= set(after) and all(not after[t] for t in NEW_TABLES)
    assert not [n for n in {p.name for p in root.iterdir()} - files_before if ".bak" in n]

    # Restarting is a no-op: same rows, same schema, one version row each.
    idx = index.Index.open(db_path)
    idx.close()
    assert dump(db_path) == after
    with _connect(db_path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        upgraded_schema = _schema(conn)
    assert index.schema_migration_status(db_path)["pending"] is False

    idx = index.Index.open(db_path)
    _bind(monkeypatch, product, root, idx)
    try:
        # Saved text, ids, shelves and deletions read the same through the product.
        assert idx.get_yoink(VIDEO)["title"] == "Café — 東京 lighthouse"
        assert [r["video_id"] for r in idx.search("Zebrafish")] and {
            r["video_id"] for r in idx.search("東京 lighthouse")} >= {VIDEO}
        counts = library_lookup.lookup_library()
        assert counts["total"] == 3
        assert {r["shelf"]: r["count"] for r in counts["shelves"]} == {
            "Research": 1, "Clocks": 1, "Garden": 1, "Water": 1}
        for shelf in ("research", "CLOCKS"):
            found = library_lookup.lookup_library(["https://youtu.be/" + VIDEO], shelf=shelf)
            assert [i["item_id"] for i in found["results"][0]["items"]] == [VIDEO]
        assert idx.get_yoink("page_gone")["deleted_at"]
        assert [m["seconds"] for m in moments.for_item(idx, VIDEO)] == [34]

        # Settings saved by 3.20 keep the owner's choices, even after a stale writer.
        assert json.loads((root / "settings.json").read_text("utf-8")) == stored_settings
        current = server._read_settings()
        assert {k: current[k] for k in SETTINGS} == SETTINGS
        server._write_settings(server._read_settings())
        assert server._public_settings()["agent_default_detail"] == "full"

        # The paused queue stays paused; the waiting save keeps both shelves.
        rows = {r["url"]: r for r in idx.list_pending(include_terminal=True)}
        assert rows[QUEUED]["status"] == "pending" and rows[CANCELLED]["status"] == "cancelled"
        with idx.read_snapshot() as db:
            assert db.execute("SELECT paused FROM capture_queue_control").fetchone()[0] == 1
            assert idx.pending_capture_shelves(db, rows[QUEUED]["pending_id"]) == ["Research", "Clocks"]
        assert capture_queue.control(idx, "resume")["changed"] == 1
        output = root / "output"
        _save(idx, output, "page_queued", title="Queued page", shelf="Uncategorized", url=QUEUED, kind="page")
        row = idx.next_pending("9999")
        assert row["pending_id"] == rows[QUEUED]["pending_id"]
        assert idx.mark_pending_running(row["pending_id"])
        assert capture_queue.settle(server, idx, row)
        assert idx.pending_status(row["pending_id"]) == "succeeded"
        for shelf in ("Research", "Clocks"):
            assert library_lookup.lookup_library([QUEUED], shelf=shelf)["results"][0]["saved"]

        # The new tables work on the upgraded library and survive a restart.
        assert dispatch("add", {"item_id": VIDEO, "start": 4, "end": 9, "label": "Iris"}, idx=idx)["ok"]
        catalog = Catalog(idx, root, (output,), "a" * 32)
        assert catalog.refresh()["indexed"] == 4
        assert {r["item_id"] for r in catalog.search()["items"]} == {
            VIDEO, "page_garden", "page_water", "page_queued"}
    finally:
        idx.close()
    with index.Index.open(db_path) as reopened:
        listed = dispatch("list", {"item_id": VIDEO}, idx=reopened)
        assert [(r["start"], r["end"], r["source"]) for r in listed["ranges"]] == [(4, 9, "manual")]
        assert dispatch("count", {"item_id": VIDEO, "skip_sponsors": True}, idx=reopened)["cue_count"] == 2
        assert reopened._conn.execute("SELECT count(*) FROM connected_items").fetchone()[0] == 4
    return upgraded_schema


def test_populated_320_library_upgrades_intact_and_restarts_cleanly(library_320, monkeypatch, product, tmp_path):
    upgraded = check_upgrade(library_320, monkeypatch, product)
    index = product[0]
    fresh_path = tmp_path / "fresh" / "index.db"
    fresh_path.parent.mkdir()
    with index.Index.open(fresh_path) as fresh:
        assert fresh.schema_version() == NEW_SCHEMA
    assert _versions(fresh_path) == _shipped(NEW_SCHEMA)
    with _connect(fresh_path) as conn:
        fresh_schema = _schema(conn)
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert {n for t, n in fresh_schema if t == "index"} >= NEW_INDEXES
    # A new install and an upgraded library end with the same tables, indexes,
    # triggers and views.
    assert fresh_schema == upgraded


def test_interrupted_upgrade_keeps_the_library_and_finishes_next_start(library_320, tmp_path, monkeypatch, product):
    index = product[0]
    real = index._MIGRATIONS_DIR
    broken = tmp_path / "migrations-broken"
    shutil.copytree(real, broken)
    last = broken / "0046_connected_library.sql"
    last.write_text(last.read_text("utf-8") + "\nINSERT INTO no_such_table VALUES (1);\n", encoding="utf-8")
    db_path = library_320 / "index.db"
    before = dump(db_path)

    monkeypatch.setattr(index, "_MIGRATIONS_DIR", broken)
    with pytest.raises(sqlite3.OperationalError):
        index.Index.open(db_path)
    assert _versions(db_path) == _shipped(OLD_SCHEMA + 1)
    partial = dump(db_path)
    assert "connected_events" not in partial and "sponsor_reads" in partial
    assert {t: r for t, r in partial.items() if t in before and t != "schema_version"} == {
        t: r for t, r in before.items() if t != "schema_version"}

    monkeypatch.setattr(index, "_MIGRATIONS_DIR", real)
    check_upgrade_from = _versions(db_path)
    assert check_upgrade_from[-1] == OLD_SCHEMA + 1
    with index.Index.open(db_path) as idx:
        assert idx.schema_version() == NEW_SCHEMA
    assert _versions(db_path) == _shipped(NEW_SCHEMA)


@pytest.mark.skipif(not os.environ.get("UOINK_UPGRADE_FROM_SOURCE"),
                    reason="set UOINK_UPGRADE_FROM_SOURCE to an unpacked 3.20 source tree")
def test_library_built_by_the_320_release_upgrades_intact(tmp_path, monkeypatch, product):
    source = Path(os.environ["UOINK_UPGRADE_FROM_SOURCE"]).resolve()
    assert (source / "migrations" / "0044_capture_shelves.sql").is_file()
    assert not (source / "migrations" / "0045_sponsor_reads.sql").exists()
    root = tmp_path / "profile"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    code = ("import json, sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]; import test_upgrade_321 as t; "
            "print(json.dumps(t.populate(sys.argv[3])))")
    done = subprocess.run([sys.executable, "-c", code, str(source), str(Path(__file__).parent), str(root)],
                          cwd=source, env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-4000:]
    built = json.loads(done.stdout.strip().splitlines()[-1])
    assert built["schema"] == OLD_SCHEMA
    assert Path(built["index_file"]).resolve().parent == source
    check_upgrade(root, monkeypatch, product)


@pytest.mark.parametrize("tool", ["search_library", "search_uoinks", "search_clips", "cli_text"])
@pytest.mark.parametrize("filtered,helper", [(False, None), (True, "refuses"), (True, "late"), (True, "paused")],
                         ids=["keyword", "old_helper_refused_filter", "helper_late", "semantic_paused"])
def test_saved_search_leaves_an_open_320_library_at_44(
        tool, filtered, helper, tmp_path, monkeypatch, product, capsys):
    """Neither a local search nor a fallback after a refused filter should migrate the DB."""
    import uoink_cli

    index, lookup, server, runtime = product
    root = tmp_path / "profile"
    output = root / "output"
    path = root / "index.db"
    url = "https://www.youtube.com/watch?v=" + VIDEO
    ad = "Tidal voucher for this week."
    clean = "Tidal pools at low water."
    text = ad + " " + clean
    with monkeypatch.context() as old:
        old.setattr(index, "_MIGRATIONS_DIR", _old_migrations(tmp_path, index._MIGRATIONS_DIR))
        resident = index.Index.open(path)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", output)
    monkeypatch.setattr(server, "INDEX_PATH", path)
    monkeypatch.setattr(server, "_index_singleton", None)
    monkeypatch.setattr(lookup, "sidecar_roots", lambda _: [output])
    monkeypatch.setattr(lookup.isolation, "data_root", lambda _=None: root)
    monkeypatch.setattr(runtime.registry, "_backend", server)
    monkeypatch.setattr(runtime, "helper_running", lambda _: True)
    calls = []

    def old_search(name, args, *, timeout):
        calls.append((name, args.get("skip_sponsors")))
        if helper == "late":
            raise TimeoutError()
        return {"ok": False, "status": 400, "error": "unexpected field: skip_sponsors"}

    monkeypatch.setattr(server, "_call_http_registry_tool", old_search)
    try:
        _save(resident, output, VIDEO, title="At the shore", url=url, shelf="Research", words=text,
              sidecar={"video_id": VIDEO, "url": url,
                       "source_chapters": [{"title": "Sponsor", "start_time": 0, "end_time": 5}],
                       "transcript": [{"start": 0, "end": 5, "text": ad},
                                      {"start": 5, "end": 9, "text": clean}]})
        resident.insert_citations(VIDEO, [{"kind": "transcript_chunk", "seq": 0,
                                           "timestamp_start": 0, "timestamp_end": 9, "text": text}])
        if filtered:
            (root / "search-settings.json").write_text(
                json.dumps({"enabled": True, "paused": helper == "paused"}), encoding="utf-8")
        assert resident.schema_version() == OLD_SCHEMA
        before = dump(path)
        settings = root / "search-settings.json"
        choice = settings.read_bytes() if filtered else None
        if tool == "cli_text":
            args = ["search", "tidal", "--text"]
            if filtered:
                args.append("--skip-sponsors")
            assert uoink_cli.main(args) == 0
            result = capsys.readouterr().out
            if filtered:
                assert clean in result and ad not in result
            else:
                assert "voucher" in result
        else:
            options = {"skip_sponsors": True} if filtered else {"mode": "keyword"}
            result = runtime.call_tool(tool, {"query": "tidal", **options}, server)
            assert result["ok"]
            hit, = result["hits" if tool == "search_library" else "results"]
            if filtered:
                assert result["skip_sponsors"] and "voucher" not in str(result)
                assert hit["timestamp_seconds"] == 5 and hit["passage"]["text"] == clean
            else:
                assert "voucher" in str(hit)
        expected = "search_library" if tool == "cli_text" else tool
        # A paused helper would run this same keyword search, so it is not asked.
        assert calls == ([(expected, True)] if helper in ("refuses", "late") else [])
        assert resident.schema_version() == OLD_SCHEMA
        assert dump(path) == before
        assert (settings.read_bytes() if settings.exists() else None) == choice
    finally:
        if server._index_singleton is not None:
            server._index_singleton.close()
        resident.close()


def test_first_write_after_a_reader_upgrades_and_joins_a_pending_capture(
        library_320, monkeypatch, product):
    """One stdio process can search first and then queue the next save."""
    index, _, server, _ = product
    path = library_320 / "index.db"
    monkeypatch.setattr(server, "DATA_ROOT", library_320)
    monkeypatch.setattr(server, "DESKTOP_ROOT", library_320 / "output")
    monkeypatch.setattr(server, "INDEX_PATH", path)
    monkeypatch.setattr(server, "_index_singleton", None)
    watch = "https://www.youtube.com/watch?v=tidal000001"
    short = "https://www.youtube.com/shorts/tidal000001"
    retry = "2026-12-03T00:00:00Z"
    reader = server._get_existing_index()
    try:
        assert reader.schema_version() == OLD_SCHEMA
        assert reader.get_yoink(VIDEO)["channel"] == "Sample"
        writer = server._get_index()
        assert writer.schema_version() == NEW_SCHEMA
        pending, added = writer.enqueue_pending_once(watch, 30, retry, "save_captions")
        assert added
        assert writer.enqueue_pending_once(short, 30, retry, "save_captions") == (pending, False)
    finally:
        reader.close()
    with index.Index.open(path) as reopened:
        assert reopened.schema_version() == NEW_SCHEMA
        assert reopened.enqueue_pending_once(short, 30, retry, "save_captions") == (pending, False)
        assert reopened.get_yoink(VIDEO)["channel"] == "Sample"


@pytest.mark.parametrize(("tool", "args"), [
    ("get_uoink_corpus", {"slug": VIDEO}),
    ("get_citation_map", {"slug": VIDEO}),
    ("get_uoink_corpus", {"slug": VIDEO, "full": True}),
    ("get_citation_map", {"slug": VIDEO, "full": True}),
    ("list_recent_uoinks", {}),
    ("query_by_facets", {}),
    ("find_mentions", {"entity": "Harbor"}),
    ("get_evidence_card", {"slug": VIDEO}),
    ("get_uoink_health", {"slug": VIDEO}),
])
def test_saved_reads_preserve_the_open_320_library(tool, args, tmp_path, monkeypatch, product):
    """Even a rejected whole-item read must leave an older helper's library alone."""
    index, lookup, server, runtime = product
    root = tmp_path / "profile"
    output = root / "output"
    path = root / "index.db"
    url = "https://www.youtube.com/watch?v=" + VIDEO
    text = "Tidal dunes. " * 5100
    with monkeypatch.context() as old:
        old.setattr(index, "_MIGRATIONS_DIR", _old_migrations(tmp_path, index._MIGRATIONS_DIR))
        resident = index.Index.open(path)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", output)
    monkeypatch.setattr(server, "INDEX_PATH", path)
    monkeypatch.setattr(server, "_index_singleton", None)
    monkeypatch.setattr(lookup, "sidecar_roots", lambda _: [output])
    monkeypatch.setattr(lookup.isolation, "data_root", lambda _=None: root)
    monkeypatch.setattr(runtime.registry, "_backend", server)
    try:
        _save(resident, output, VIDEO, title="At the shore", url=url, shelf="Research", words=text,
              sidecar={"video_id": VIDEO, "url": url, "health": {"check": "verified"},
                       "transcript": [{"start": 1, "end": 4, "text": text}]})
        resident.insert_citations(VIDEO, [{"kind": "transcript_chunk", "seq": 0,
                                           "timestamp_start": 1, "timestamp_end": 4, "text": text}])
        assert resident.schema_version() == OLD_SCHEMA
        before = dump(path)
        result = runtime.registry.call_tool(tool, args)
        if tool in ("get_uoink_corpus", "get_citation_map"):
            if args.get("full"):
                assert result["ok"] and text in str(result)
            else:
                assert not result["ok"] and result["code"] == "full_required"
                assert result["size_bytes"] > 49152 and "Tidal dunes" not in str(result)
        else:
            assert result["ok"]
            if tool in ("list_recent_uoinks", "query_by_facets"):
                row, = result["yoinks"]
                assert row["slug"] == VIDEO
            elif tool == "get_uoink_health":
                assert result["health"]["check"] == "verified"
            elif tool == "get_evidence_card":
                assert "At the shore" in str(result)
            else:
                assert result["mentions"] == []
        assert resident.schema_version() == OLD_SCHEMA
        assert dump(path) == before
    finally:
        if server._index_singleton is not None:
            server._index_singleton.close()
        resident.close()


@pytest.mark.parametrize("tool", ["search_uoinks", "search_clips"])
def test_initial_empty_search_creates_a_library(tool, tmp_path, monkeypatch, product):
    _, _, server, runtime = product
    path = tmp_path / "index.db"
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path / "output")
    monkeypatch.setattr(server, "INDEX_PATH", path)
    monkeypatch.setattr(server, "_index_singleton", None)
    monkeypatch.setattr(runtime.registry, "_backend", server)
    assert not path.exists()
    try:
        result = runtime.registry.call_tool(tool, {"query": "tidal", "mode": "keyword"})
        assert result["ok"] and result["results"] == []
        assert path.is_file() and server._index_singleton.schema_version() == NEW_SCHEMA
    finally:
        if server._index_singleton is not None:
            server._index_singleton.close()


@pytest.mark.parametrize("reply", ["no reply", "helper gave up", "refused"])
@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize("tool", ["search_library", "search_uoinks", "search_clips"])
@pytest.mark.parametrize("gone", ["never there", "before the open", "during the open"])
def test_a_late_helper_does_not_create_a_library(gone, tool, paused, reply, tmp_path, monkeypatch, product):
    """Only the helper knows why there is no library. Report the delay and leave the folder alone."""
    index, _, server, runtime = product
    path, moved = tmp_path / "index.db", tmp_path / "moved.db"
    if gone != "never there":
        # Somebody moves a real library between any check for it and the open.
        index.Index.open(path).close()
        real_get, real_open = server._get_existing_index, index.Index.open_existing

        def move():
            if path.exists():
                path.rename(moved)

        def get(timeout_s=None):
            if gone == "before the open":
                move()
            return real_get(timeout_s)

        def open_existing(where):
            move()
            return real_open(where)
        monkeypatch.setattr(server, "_get_existing_index", get)
        monkeypatch.setattr(index.Index, "open_existing", open_existing)
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path / "output")
    monkeypatch.setattr(server, "INDEX_PATH", tmp_path / "index.db")
    monkeypatch.setattr(server, "_index_singleton", None)
    monkeypatch.setattr(runtime.registry, "_backend", server)
    (tmp_path / "search-settings.json").write_text(
        json.dumps({"enabled": True, "paused": paused}), encoding="utf-8")
    error = {"ok": False, "error": {"code": "deadline_exceeded", "retryable": True}}

    def late(*args, **kwargs):
        if reply == "no reply":
            raise TimeoutError()
        return {"ok": True, "result": error} if reply == "helper gave up" else error
    monkeypatch.setattr(server, "_call_http_registry_tool", late)
    before = sorted(p.name.replace("index.db", "moved.db") for p in tmp_path.iterdir())
    saved = path.read_bytes() if path.exists() else None
    result = runtime.call_tool(tool, {"query": "tidal"}, server, running=lambda: True)
    assert result["error"]["code"] == "deadline_exceeded"
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert (moved.read_bytes() if moved.exists() else None) == saved


@pytest.fixture
def saved_reader(tmp_path, monkeypatch, product):
    """Keep the live output binding distinct from paths discovered on disk."""
    _, lookup, server, runtime = product
    root = tmp_path / "profile"
    root.mkdir()
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path / "custom-output")
    monkeypatch.setattr(server, "INDEX_PATH", root / "index.db")
    monkeypatch.setattr(server, "_index_singleton", None)
    monkeypatch.setattr(lookup, "sidecar_roots", lambda _: [root / "output", root / "Podcasts"])
    monkeypatch.setattr(lookup.isolation, "data_root", lambda _=None: root)
    monkeypatch.setattr(runtime.registry, "_backend", server)
    try:
        yield server, runtime.registry.call_tool
    finally:
        if server._index_singleton is not None:
            server._index_singleton.close()


@pytest.mark.parametrize(("tool", "full"), [
    ("get_uoink_corpus", False), ("get_uoink_corpus", True),
    ("get_citation_map", False), ("get_citation_map", True),
    ("get_uoink_health", False),
])
def test_saved_episode_reads_use_the_same_320_handle(
        tool, full, tmp_path, monkeypatch, product, saved_reader):
    import podcasts
    from test_podcast_corpus_bridge import _seed_episode

    index = product[0]
    server, call = saved_reader
    with monkeypatch.context() as old:
        old.setattr(index, "_MIGRATIONS_DIR", _old_migrations(tmp_path, index._MIGRATIONS_DIR))
        resident, episode_id, _, _ = _seed_episode(server.DATA_ROOT)
    with resident:
        path = Path(podcasts.get_episode_with_feed(resident, episode_id)["transcript_local_path"])
        transcript = json.loads(path.read_bytes())
        transcript["segments"].extend(
            {"start": 71 + i * 5, "end": 76 + i * 5, "speaker": "HOST",
             "text": f"Harbor fog. The view from buoy {i} stays clear until the afternoon tide."}
            for i in range(750))
        path.write_text(json.dumps(transcript), encoding="utf-8")
        item = podcasts.episode_to_corpus(resident, episode_id, data_root=server.DATA_ROOT)
        with resident.write_transaction() as db:
            db.execute("UPDATE yoinks SET health_score_json=? WHERE video_id=?",
                       (json.dumps({"check": "indexed"}), item["video_id"]))
        assert resident.schema_version() == OLD_SCHEMA
        before = dump(server.INDEX_PATH)
        result = call(tool, {"slug": item["slug"], **({"full": True} if full else {})})
        if tool == "get_uoink_health":
            assert result["ok"] and result["health"] == {"check": "indexed"}
        elif full:
            assert result["ok"] and "Harbor fog" in str(result)
            assert "https://show.example/episodes/42#t=62" in str(result)
        else:
            assert not result["ok"] and result["code"] == "full_required"
            assert result["size_bytes"] > 49152 and "Harbor fog" not in str(result)
        assert resident.schema_version() == OLD_SCHEMA
        assert dump(server.INDEX_PATH) == before


def test_saved_reads_share_the_bound_320_output_and_evidence(
        tmp_path, monkeypatch, product, saved_reader):
    import moments

    index = product[0]
    server, call = saved_reader
    with monkeypatch.context() as old:
        old.setattr(index, "_MIGRATIONS_DIR", _old_migrations(tmp_path, index._MIGRATIONS_DIR))
        resident = index.Index.open(server.INDEX_PATH)
    with resident:
        url = "https://www.youtube.com/watch?v=" + VIDEO
        ad, clean = "Harbor voucher.", "Harbor fog lifts."
        cues = [{"start": 0, "end": 5, "text": ad}, {"start": 5, "end": 10, "text": clean}]
        _save(resident, server.DESKTOP_ROOT, VIDEO, title="At the shore", url=url, shelf="Research",
              words=ad + " " + clean, sidecar={"video_id": VIDEO, "url": url, "transcript": cues,
                  "source_chapters": [{"title": "Sponsor", "start_time": 0, "end_time": 5}]})
        resident.insert_citations(VIDEO, [
            {"kind": "transcript_chunk", "seq": i, "timestamp_start": c["start"],
             "timestamp_end": c["end"], "text": c["text"]} for i, c in enumerate(cues)])
        assert resident.record_entities(VIDEO, [{"name": "Harbor", "type": "other",
                "mentions": [{"timestamp": 5, "context": clean}]}]) == 1
        assert moments.add(resident, VIDEO, 5) == {"pinned_seconds": 5}
        before = dump(server.INDEX_PATH)
        card = call("get_evidence_card", {"slug": VIDEO})
        assert card["ok"] and [pin["seconds"] for pin in card["pins"]] == [5]
        assert any(clean in clip["text"] for clip in card["clips"])
        hit, = call("find_mentions", {"entity": "Harbor"})["mentions"]
        assert hit["video_id"] == VIDEO and hit["context"] == clean and hit["completeness"] == "complete"
        row, = call("query_by_facets", {"topic": "Research"})["yoinks"]
        assert row["slug"] == VIDEO
        assert call("query_by_facets", {"topic": "Elsewhere"})["count"] == 0
        for tool in ("search_uoinks", "search_clips"):
            result = call(tool, {"query": "Harbor", "mode": "keyword", "skip_sponsors": True})
            assert result["ok"] and result["skipped_items"] == 0
            found, = result["results"]
            assert found["passage"]["text"] == clean and "voucher" not in str(result)
        assert resident.schema_version() == OLD_SCHEMA
        assert dump(server.INDEX_PATH) == before


@pytest.mark.parametrize("original", [b"", b"This is not an SQLite database."])
def test_saved_item_file_fallback_leaves_damaged_index_in_place(original, saved_reader):
    """Markdown can come from disk. Index-only results must not be invented."""
    server, call = saved_reader
    server.INDEX_PATH.write_bytes(original)
    folder = server.DESKTOP_ROOT / VIDEO
    folder.mkdir(parents=True)
    (folder / f"{VIDEO}.md").write_text("Saved words.", encoding="utf-8")
    (folder / f"{VIDEO}.json").write_text(json.dumps({"video_id": VIDEO}), encoding="utf-8")
    assert not call("list_recent_uoinks", {})["ok"]
    assert not call("get_citation_map", {"slug": VIDEO})["ok"]
    corpus = call("get_uoink_corpus", {"slug": VIDEO})
    assert corpus["ok"] and corpus["corpus_md"] == "Saved words." and corpus["citations"] == []
    assert server.INDEX_PATH.read_bytes() == original
    assert list(server.DATA_ROOT.glob("index.db*")) == [server.INDEX_PATH]


@pytest.mark.parametrize("tool", ["search_uoinks", "search_clips"])
@pytest.mark.parametrize("skip", [False, True])
@pytest.mark.parametrize("damage", ["zero_bytes", "unrelated", "corrupt"])
def test_saved_search_rejects_a_file_without_a_library(tool, skip, damage, saved_reader):
    """Only a missing file is a first run. A failed read leaves no cached handle."""
    server, call = saved_reader
    path = server.INDEX_PATH
    if damage == "unrelated":
        db = sqlite3.connect(path)
        try:
            db.execute("CREATE TABLE unrelated(value TEXT)")
        finally:
            db.close()
    else:
        path.write_bytes(b"" if damage == "zero_bytes" else b"This is not an SQLite database.")
    original = path.read_bytes()
    result = call(tool, {"query": "Saved", "mode": "keyword", "skip_sponsors": skip})
    assert result["ok"] is False, result
    assert server._index_singleton is None
    assert path.read_bytes() == original
    assert list(path.parent.glob("index.db*")) == [path]
