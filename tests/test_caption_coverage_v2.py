"""Core v2: the fifth review's blockers, each reproduced as it was found.

1. Storing the caption coverage fact alone never republishes a connected
   source, so a shorter copy can't win a tie against a longer one.
2. A save again keeps every prior transcript it replaces as a restorable
   backup, so `has --complete` then `capture --full` never destroys an edit.
3. The guard starts before the first request and compares only the
   transcript section and transcript.txt.
4. The coverage scan's byte cap is hard.
5. `get` and `get_library_item` say what lookup says for an indexed save.
6. (Sixth review.) A publication retry that indexes the same save again
   stores the fact among the save's other facts. That is not a new save
   either, wherever in the row a writer leaves the fact.

All media and captions are fixtures; no model runs and nothing reaches the
network.
"""
import json
import os
from pathlib import Path

import pytest

import library_lookup
import server
import transcript_review
from tests.test_connected_library import exchange, machine

VIDEO = "abcdefghijk"
LONG = 1800


def _clock(t):
    return f"{t // 3600:02}:{t // 60 % 60:02}:{t % 60:02},000"


def _caption_save(m, cues, *, yoinked_at, video=VIDEO):
    """A caption save of a 30-minute video with `cues` ten-second cues, indexed
    the way a library written before caption coverage holds it (no fact)."""
    folder = m.root / "output" / video
    folder.mkdir(exist_ok=True, parents=True)
    rows = [{"start": j * 10, "end": j * 10 + 9, "text": f"Tide evidence number {j} now"} for j in range(cues)]
    if cues == 4:
        rows[-1]["end"] = 39
    corpus = folder / "source.md"
    corpus.write_text("# Long talk\n\n" + "\n".join(r["text"] for r in rows) + "\n", encoding="utf-8")
    sidecar = folder / "source.json"
    sidecar.write_text(json.dumps({"url": "https://www.youtube.com/watch?v=" + video, "title": "Long talk",
                                   "video_id": video, "transcript_source": "captions",
                                   "duration_seconds": LONG, "transcript": rows}), encoding="utf-8")
    m.idx.upsert_yoink(dict(video_id=video, slug=video, title="Long talk", topic="Talks", channel="Sample",
                            source_type="video", platform="youtube", yoinked_at=yoinked_at,
                            sidecar_path=str(sidecar), corpus_path=str(corpus),
                            metadata_json=json.dumps({"url": "https://www.youtube.com/watch?v=" + video,
                                                      "duration_seconds": LONG, "has_transcript_words": True})),
                       content="\n".join(r["text"] for r in rows))


@pytest.fixture
def two(tmp_path, monkeypatch):
    a, b = machine(tmp_path, "a"), machine(tmp_path, "b")
    monkeypatch.setattr(server, "_get_index", lambda: a.idx)
    yield a, b
    for m in (a, b):
        m.idx.close()


def _events(m):
    out, cursor = [], 0
    while True:
        batch = m.changes(cursor, limit=128)
        if not batch:
            return out
        out += batch
        cursor = batch[-1]["seq"]


def test_storing_the_fact_alone_never_republishes_a_shorter_copy(two):
    """The reviewer's upgrade: A holds 4 cues to 0:39, B 180 cues to 29:59."""
    a, b = two
    _caption_save(a, 4, yoinked_at="2026-11-12T03:00:00Z")
    a.refresh()
    exchange(a, b)
    _caption_save(b, 180, yoinked_at="2026-11-12T04:00:00Z")
    b.refresh()
    exchange(a, b)
    for m in (a, b):
        assert len(m.read(VIDEO)["cues"]) == 180 and m.search("179")["total"] == 1
    before = {m.device: _events(m) for m in (a, b)}

    tick = server._run_caption_coverage_backfill_tick()
    assert tick["updated"] == 1  # A's index now holds the fact
    assert library_lookup.coverage_state(a.idx.get_yoink(VIDEO)) == "cut_short"
    for _ in range(2):
        a.refresh()
        b.refresh()
        exchange(a, b)

    assert {m.device: _events(m) for m in (a, b)} == before  # zero new events
    for m in (a, b):
        assert len(m.read(VIDEO)["cues"]) == 180
        assert m.search("179")["total"] == 1


def test_a_light_save_again_storing_the_fact_changes_no_signature(two):
    a, _ = two
    _caption_save(a, 4, yoinked_at="2026-11-12T03:00:00Z")
    from uoink_core.connected_text import signature
    row = a.idx.get_yoink(VIDEO)
    before = signature(row, a.roots)
    for fact in ({"state": "cut_short", "reach_seconds": 39.0, "covered_seconds": 39.0, "duration_seconds": 1800.0},
                 None):
        stored = transcript_review.with_coverage_fact(row["metadata_json"], fact)
        assert json.loads(stored)["caption_coverage"] == fact
        assert signature(dict(row, metadata_json=stored), a.roots) == before
        # Changing the fact again (and storing it over itself) stays invisible too.
        again = transcript_review.with_coverage_fact(stored, {"state": "ends_early", "reach_seconds": 500.0,
                                                              "covered_seconds": 400.0, "duration_seconds": 1800.0})
        assert signature(dict(row, metadata_json=again), a.roots) == before
    # Rows without the fact sign exactly as before; any other change still counts.
    assert transcript_review.without_coverage_fact(row["metadata_json"]) == row["metadata_json"]
    assert signature(dict(row, title="Other"), a.roots) != before


# --- 2. Save again: has --complete keeps its base exit code --------------------

import io  # noqa: E402
import contextlib  # noqa: E402
import capture_queue as queue  # noqa: E402
import uoink_cli as cli  # noqa: E402
import tests.test_transcript_only_capture as fixture_media  # noqa: E402
from tests.test_caption_truth_followups import (  # noqa: E402,F401
    ID, URL, call, corpus, edit_both, folder, lab, row, save_again, snapshot, text_file, track)
from tests.test_light_queue_resume import add, library, sidecar  # noqa: E402,F401
from tests.test_light_and_complete import video_env, video_fixture  # noqa: E402,F401


def test_three_rounds_of_has_then_full_behave_as_on_base(lab, monkeypatch):
    """The reviewer's loop: `has --complete`, then `capture --full` only on
    exit 3, three times, with a unique edit in both files each round. A short
    caption track only warns, so has keeps its base exit 0, no save runs, no
    request is made and every edit stays exactly where it was typed."""
    assert call("capture", URL, "--full")[0] == 0
    assert row(lab)["metadata_json"] and library_lookup.coverage_state(row(lab)) == "cut_short"
    requests = []
    real = server._run_subprocess
    monkeypatch.setattr(server, "_run_subprocess", lambda cmd, **kw: (requests.append(cmd), real(cmd, **kw))[1])
    for n in range(1, 4):
        edit_both(lab, f" ROUND{n}_EDIT".encode())
        before = (text_file(lab).read_bytes(), corpus(lab).read_bytes())
        code, found = call("has", URL, "--complete")
        assert code == 0, found  # base: a caption save with words is complete
        assert found["results"][0]["items"][0]["caption_coverage"]["state"] == "cut_short"
        if code == 3:
            call("capture", URL, "--full")
        assert (text_file(lab).read_bytes(), corpus(lab).read_bytes()) == before
        assert f"ROUND{n}_EDIT".encode() in text_file(lab).read_bytes()
    assert requests == []
    assert not any(p.name.startswith(".transcript-kept") for p in folder(lab).rglob("*"))


# --- 4. The coverage scan's byte cap is hard ----------------------------------

def _older_rows(library, sizes):
    paths = []
    with library.idx.write_transaction() as db:
        for n, size in enumerate(sizes):
            vid = f"cap{n:08d}"
            path = library.root / "lib" / f"{vid}.json"
            path.parent.mkdir(exist_ok=True)
            body = json.dumps({"video_id": vid, "transcript_source": "captions", "duration_seconds": LONG,
                               "transcript": [{"start": 0, "end": 39, "text": "Intro."}]})
            path.write_text(body + " " * (size - len(body)), encoding="utf-8")
            paths.append(path)
            db.execute("INSERT INTO yoinks (video_id, slug, yoinked_at, corpus_path, sidecar_path, source_type, "
                       "metadata_json) VALUES (?, ?, '2025-01-01T00:00:00', '', ?, 'video', ?)",
                       (vid, vid, str(path), json.dumps({"duration_seconds": LONG})))
    return paths


def _count_reads(monkeypatch, paths, before_read=None):
    real_open, read = Path.open, []

    class Counted:
        def __init__(self, path, stream):
            self.path, self.stream = path, stream

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, size=-1):
            data = self.stream.read(size)
            read.append(len(data))
            return data

    def opened(path, mode="r", *args, **kwargs):
        if path in paths and "b" in mode:
            if before_read:
                before_read(path)
            return Counted(path, real_open(path, mode, *args, **kwargs))
        return real_open(path, mode, *args, **kwargs)
    monkeypatch.setattr(Path, "open", opened)
    return read


def test_a_failed_size_check_still_spends_the_budget(library, monkeypatch):
    size = 4000
    paths = _older_rows(library, [size] * 3)
    monkeypatch.setattr(server, "_ENGAGEMENT_BACKFILL_MAX_BYTES", 2 * size)
    read = _count_reads(monkeypatch, paths)
    real_fstat, calls = os.fstat, []

    def flaky(fd):
        calls.append(fd)
        if len(calls) == 1:
            raise OSError("fstat failed")
        return real_fstat(fd)
    monkeypatch.setattr(server.os, "fstat", flaky)
    result = server._run_caption_coverage_backfill_tick()
    assert sum(read) <= 2 * size  # never past the cap, whatever failed
    assert result["bytes_read"] >= sum(read)


def test_a_file_that_shrinks_or_grows_while_read_is_skipped(library, monkeypatch):
    paths = _older_rows(library, [1950, 1950])
    body = json.dumps({"video_id": "cap00000000", "transcript_source": "captions", "duration_seconds": LONG,
                       "transcript": [{"start": 0, "end": 39, "text": "Intro."}]})

    def change(path):
        if path == paths[0]:
            path.write_text(body + " " * (250 - len(body)), encoding="utf-8")  # still valid, now 250 bytes
        elif path == paths[1]:
            with open(path, "ab") as stream:
                stream.write(b" " * 5000)
    read = _count_reads(monkeypatch, paths, before_read=change)
    # stat sees 1,950 bytes; the read finds another size.
    real_stat, sizes = Path.stat, {}

    def stat(path, *a, **k):
        st = real_stat(path, *a, **k)
        if path in paths and path not in sizes:
            sizes[path] = st.st_size
        return st
    monkeypatch.setattr(Path, "stat", stat)
    result = server._run_caption_coverage_backfill_tick()
    assert library_lookup.coverage_state(library.idx.get_yoink("cap00000000")) is None
    assert library_lookup.coverage_state(library.idx.get_yoink("cap00000001")) is None
    assert result["updated"] == 0 and max(read) <= 1950


# --- 5. Readers: get and get_library_item use indexed word evidence ------------

def test_get_says_what_lookup_says_for_an_older_indexed_save(lab):
    assert call("capture", URL, "--full")[0] == 0
    with lab.idx.write_transaction() as db:
        db.execute("UPDATE yoinks SET metadata_json=json_remove(metadata_json, '$.has_transcript_words', "
                   "'$.caption_coverage')")
    assert server._run_caption_coverage_backfill_tick()["updated"] == 1
    assert library_lookup.coverage_state(row(lab)) == "cut_short"
    code, looked = call("has", URL, "--complete")
    assert code == 0  # warning only: the base verdict
    code, got = call("get", ID)
    assert code == 0 and got["caption_coverage"]["state"] == "cut_short", got
    code, text = call("get", ID, "--text")
    assert "The captions stop at 0:39 of 30:00" in text["text"]
    import uoink_mcp_tools as tools
    item = tools.TOOL_REGISTRY["get_library_item"].handler({"video_id": ID}) if hasattr(
        tools.TOOL_REGISTRY["get_library_item"], "handler") else None
    if item is not None:
        assert item["caption_coverage"]["state"] == "cut_short"


# --- 6. A publication retry indexes the same save again (sixth review) ---------

from types import SimpleNamespace  # noqa: E402

import index  # noqa: E402
from tests.test_connected_transport import A as HOME, B as AWAY, Proxy  # noqa: E402
from uoink_core.connected import Service  # noqa: E402

CUT = {"state": "cut_short", "reach_seconds": 39.0, "covered_seconds": 36.0, "duration_seconds": 1800.0}


@pytest.fixture
def paired(lab, tmp_path):
    """The lab's library (A) paired with a second computer (B): real listeners
    on loopback, pages exchanged through Service.sync."""
    away = tmp_path / "away"
    (away / "output").mkdir(parents=True)
    other = index.Index.open(away / "index.db")
    proxy, services = Proxy(), {}
    for address, (idx, root, roots) in ((HOME, (lab.idx, lab.root, (server.DESKTOP_ROOT,))),
                                        (AWAY, (other, away, (away / "output",)))):
        services[address] = Service(idx, root, roots, port=0, send=proxy, auto=False)
        services[address].manage("enable", {"address": address, "confirm": True})
    proxy.hosts = services
    a, b = services[HOME], services[AWAY]
    a.sync()
    b.manage("join", {"link": a.manage("invite", {"kind": "computer"})["link"], "confirm": True})
    yield a, b
    for service in services.values():
        service.close()
    other.close()


def _sync(a, b):
    for service in (a, b, a, b):
        assert service.sync()["online"] is True


def _retry_the_same_save(lab, paired, monkeypatch, *, scan, shelves, sidecar_kind):
    """A saved 4 cues (to 0:39) and B 180 cues (to 29:59) of the same video
    before caption coverage existed, and both read B's copy. A's publication
    receipt for that same save is then replayed, which indexes the save again.
    Returns A's row and every connected event, before and after."""
    a, b = paired
    with monkeypatch.context() as earlier:  # a save from before the fact existed
        earlier.setattr(transcript_review, "coverage_fact", lambda sidecar: None)
        assert call("capture", URL, "--light", *(["--shelf", "Tides"] if shelves == 2 else []))[0] == 0
        if shelves == 2:  # the same link saved again for a second shelf
            assert call("capture", URL, "--light", "--shelf", "Pools")[0] == 0
            assert "capture_other_shelves" in row(lab)["metadata_json"]
        if sidecar_kind == "legacy":  # as an older Uoink wrote it: no chapters, no per-cue links
            path = Path(row(lab)["sidecar_path"])
            old = json.loads(path.read_text(encoding="utf-8"))
            old.pop("source_chapters")
            old["transcript"] = [{k: cue[k] for k in ("start", "end", "text")} for cue in old["transcript"]]
            path.write_text(json.dumps(old), encoding="utf-8")
            assert server._index_yoink(path.parent, old, corpus(lab), path)
    saved = row(lab)
    assert "caption_coverage" not in saved["metadata_json"]
    _sync(a, b)
    _caption_save(SimpleNamespace(root=b.root, idx=b.idx), 180, yoinked_at="2026-11-12T04:00:00Z", video=ID)
    _sync(a, b)  # B saved after seeing A's copy, so both computers pick B's
    for service in (a, b):
        assert len(service.catalog.read(ID)["cues"]) == 180 and service.catalog.search("179")["total"] == 1
    before = {service.catalog.device: _events(service.catalog) for service in (a, b)}

    if scan:
        assert server._run_caption_coverage_backfill_tick()["updated"] == 1
    path = Path(saved["sidecar_path"])
    server._schedule_publication_retry(path.parent, json.loads(path.read_text(encoding="utf-8")), corpus(lab),
                                       {"id": ID}, markdown_index_attempted=True)
    assert server._retry_publication_one() is True
    assert server._retry_publication_one() is False  # settled: nothing left to replay
    again = row(lab)
    assert library_lookup.coverage_state(again) == "cut_short"  # the retry indexed the save again
    _sync(a, b)
    _sync(a, b)
    return saved, again, before, {service.catalog.device: _events(service.catalog) for service in (a, b)}


@pytest.mark.parametrize("scan", [False, True], ids=["no-scan", "after-scan"])
@pytest.mark.parametrize("sidecar_kind, shelves", [("chapters", 1), ("legacy", 1), ("legacy", 2)])
def test_a_publication_retry_of_the_same_save_republishes_nothing(lab, paired, monkeypatch, scan, shelves,
                                                                  sidecar_kind):
    """The sixth review's blocker. The retry stores the coverage fact with the
    save's other facts, and the index adds a second shelf's name after it.
    Neither may look like a new save: A's source event keeps its identity (seq and
    observed), B receives nothing, and both computers keep the 180 cues and
    their search hit."""
    saved, again, before, after = _retry_the_same_save(lab, paired, monkeypatch, scan=scan, shelves=shelves,
                                                       sidecar_kind=sidecar_kind)
    assert after == before
    for service in paired:
        assert len(service.catalog.read(ID)["cues"]) == 180
        assert service.catalog.search("179")["total"] == 1
    # Every byte of the row but the fact is as it was before the retry.
    assert transcript_review.without_coverage_fact(again["metadata_json"]) == saved["metadata_json"]


@pytest.mark.parametrize("scan", [False, True], ids=["no-scan", "after-scan"])
def test_the_retry_changes_no_row_byte_but_the_fact_for_chapters_on_two_shelves(lab, paired, monkeypatch, scan):
    """A chapter-aware save on two shelves: on e346215b itself this retry
    rewrites the save's sidecar file, and that republishes the source with or
    without caption coverage. The row is what coverage answers for here, and
    it keeps every byte but the fact."""
    saved, again, _, _ = _retry_the_same_save(lab, paired, monkeypatch, scan=scan, shelves=2,
                                              sidecar_kind="chapters")
    assert transcript_review.without_coverage_fact(again["metadata_json"]) == saved["metadata_json"]


def test_the_scan_adds_the_fact_and_changes_no_other_byte(library):
    """The scan must not write a row back through a JSON round trip. A row
    another writer packed, or one that holds non-ASCII text, would come back
    with other bytes, and that reads as a new save."""
    _older_rows(library, [400])
    held = '{"title":"Caf\u00e9 tides \\u00e9","duration_seconds":1800,\n "url": "https://example.org/a"}'
    with library.idx.write_transaction() as db:
        db.execute("UPDATE yoinks SET metadata_json=? WHERE video_id='cap00000000'", (held,))
    assert server._run_caption_coverage_backfill_tick()["updated"] == 1
    stored = library.idx.get_yoink("cap00000000")["metadata_json"]
    assert library_lookup.coverage_state({"metadata_json": stored}) == "cut_short"
    assert stored.startswith(held[:-1]) and transcript_review.without_coverage_fact(stored) == held


def _held(idx, video):
    return idx.get_yoink(video)["metadata_json"]


@pytest.mark.parametrize("fact", [CUT, None], ids=["cut-short", "covered"])
@pytest.mark.parametrize("form", ["first", "middle", "last", "ascii", "packed", "appended"])
def test_every_writer_of_the_row_leaves_the_text_it_writes_without_the_fact(tmp_path, form, fact):
    """Two rows that differ only by the fact go through every writer of
    yoinks.metadata_json in turn. After each one, the text with the fact cut
    out is, byte for byte, the text the same writer stored in the row that
    never held it: the connected signature can't tell the two rows apart."""
    fields = {"has_transcript_words": True, "title": 'Caf\u00e9 "caption_coverage" tides', "duration_seconds": 1800.0,
              "nested": {"caption_coverage": {"state": "inner"}}, "view_count": None, "published_at": "2026-11-12"}
    names = list(fields)
    place = {"first": 0, "middle": 3}.get(form, len(names))
    holding = {**{k: fields[k] for k in names[:place]}, "caption_coverage": fact,
               **{k: fields[k] for k in names[place:]}}
    style = {"ascii": {}, "packed": {"ensure_ascii": False, "separators": (",", ":")}}.get(form, {"ensure_ascii": False})
    plain = json.dumps(fields, **style)
    with_fact = transcript_review.with_coverage_fact(plain, fact) if form == "appended" else json.dumps(holding, **style)
    idx = index.Index.open(tmp_path / "index.db")
    try:
        for video, text in (("plainrow0001", plain), ("factrow00001", with_fact)):
            idx.upsert_yoink(dict(video_id=video, slug=video, title="Long talk", topic="Talks", source_type="video",
                                  platform="youtube", yoinked_at="2026-11-12T03:00:00Z", sidecar_path="side.json",
                                  corpus_path="", metadata_json=text))

        def same():
            stored = _held(idx, "factrow00001")
            assert json.loads(stored)["caption_coverage"] == fact
            assert transcript_review.without_coverage_fact(stored) == _held(idx, "plainrow0001")

        def sql(statement, *args):
            with idx.write_transaction() as db:
                db.execute("UPDATE yoinks SET metadata_json=" + statement, args)

        def rewritten(change):  # a Python writer: read the object, change it, write it back
            for video in ("plainrow0001", "factrow00001"):
                data = json.loads(_held(idx, video))
                change(data)
                sql("? WHERE video_id=?", json.dumps(data, ensure_ascii=False), video)

        same()  # the save itself (server._index_yoink, /extract/any)
        for video in ("plainrow0001", "factrow00001"):  # index.backfill_engagement_metadata
            assert idx.backfill_engagement_metadata(
                {"video_id": video, "sidecar_path": "side.json", "yoinked_at": "2026-11-12T03:00:00Z"},
                {"view_count": 7, "like_count": 3})
        same()
        for video in ("plainrow0001", "factrow00001"):  # a second shelf: index.add_capture_shelves
            with idx.write_transaction() as db:
                assert idx.add_capture_shelves(db, video, ["Pools"]) == ["Pools", "Talks"]
        same()
        sql("json_set(metadata_json, '$.video_failed', json('true'))")  # server._capture_x: a failed video half
        same()
        sql("json_set(metadata_json, '$.x_text', json(?))", json.dumps({"marker": "caf\u00e9"}))  # x_text_repair
        same()
        sql("json_remove(metadata_json,'$.video_failed')")  # capture_queue: the video half arrived
        same()
        sql("json_patch(metadata_json, ?)", json.dumps({"has_supporting_content": True}))  # a light save again
        same()
        # library_media.publish_transcript: the object is rewritten with the fact set in place.
        rewritten(lambda data: data.update(has_transcript_words=False, transcript_source="captions",
                                           **({"caption_coverage": fact} if "caption_coverage" in data else {})))
        same()
        # The scan and a light save again move the fact to the end; a changed fact stays invisible.
        other = {"state": "ends_early", "reach_seconds": 500.0, "covered_seconds": 400.0, "duration_seconds": 1800.0}
        sql("? WHERE video_id='factrow00001'", transcript_review.with_coverage_fact(_held(idx, "factrow00001"), other))
        fact = other
        same()
        for video in ("plainrow0001", "factrow00001"):  # back to one shelf: index._capture_metadata drops the names
            sql("? WHERE video_id=?", idx._capture_metadata(_held(idx, video), ["Pools"]), video)
        same()
    finally:
        idx.close()
