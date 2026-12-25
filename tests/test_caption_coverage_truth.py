"""Captions that stop early are reported honestly everywhere, and nothing is
rewritten to report them.

A caption download can parse and still stop far short of the media: four cues
ending at 39 s of a 30-minute video. The talk may go on, or the rest may be
silent, and nothing a save holds tells the two apart. So such a save reads
``unknown`` with ``missing: []`` and a ``caption_coverage`` note on every
reader, never ``complete``. All media and captions are fixtures; no model runs and nothing reaches
the network.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import capture_queue as queue
import corpus_contract
import library_lookup
import research
import server
import timed_cues
import transcript_review
import uoink_cli as cli
import uoink_mcp_tools as tools
import tests.test_transcript_only_capture as fixture_media
from tests.test_light_and_complete import video_env, video_fixture  # noqa: F401
from tests.test_light_queue_resume import add, library, sidecar  # noqa: F401
from tests.test_research_capture import candidate, run_with
from tests.test_transcript_only_capture import URL

ID = "showep00001"
LONG = 1800
# The shared track ends at 6 s. Two later cues make a track that ends at 21:00.
LATE_SRT = fixture_media.SRT + "\n3\n00:20:00,000 --> 00:21:00,000\nand that is the demo\n"


def facts(env):
    row = env.idx.get_yoink(ID)
    return row, json.loads(row["metadata_json"])


def files(env):
    folder = Path(facts(env)[0]["sidecar_path"]).parent
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def caption_fetches(env):
    return [cmd for cmd in env.calls if "--skip-download" in cmd and "-o" in cmd]


def talk(end, start=0):
    """Speech with a cue every nine seconds up to ``end``."""
    return [(t, min(t + 9, end), "talk") for t in range(int(start), int(end), 9)]


def cov(rows, held=(), duration=LONG, source="captions"):
    return transcript_review.caption_coverage({
        "transcript_source": source, "duration_seconds": duration,
        "transcript": [dict(start=s, end=e, text=t) for s, e, t in rows],
        "held_transcript_lines": [{"line": n, "reason": "non_speech", "segment": dict(start=s, end=e, text=t)}
                                  for n, (s, e, t) in enumerate(held, 1)]})


# --- The rule ----------------------------------------------------------------

@pytest.mark.parametrize("rows,duration,state", [
    ([(0, 39, "Intro.")], LONG, "cut_short"),                       # the reported save
    (talk(449), LONG, "cut_short"), (talk(450), LONG, "ends_early"),
    (talk(1740), LONG, "ends_early"), (talk(1741), LONG, None),       # a tail of a minute, and one second less
    (talk(45), 60, None), (talk(44), 60, "ends_early"),               # a short clip: over a quarter of it
    (talk(4), 8, None), (talk(3), 8, "ends_early"),                   # and never under five seconds
    ([(0, 6, "talk")], 599, "cut_short"),
    ([(0, 6, "talk")], None, None), ([(0, 6, "talk")], "1800", "cut_short"), ([(0, 6, "talk")], "x", None),
    ([(0, 10, "Hi."), (1750, 1760, "Bye.")], LONG, "gap"),            # 29 minutes without a caption
    ([(1500, 1509, "Hi."), *talk(1790, 1500)], LONG, "gap"),          # the same hole before the first word
    ([*talk(700), *talk(1790, 1150)], LONG, None),                    # a quarter of it: music, a demo
    ([(0, 1790, "Subscribe")], LONG, "cut_short"),                    # one short text stretched over it all
    ([(0, 1790, "word " * 2000)], LONG, None),                        # an old save merged into one cue
    ([(0, 5, "Hello."), (39, None, "and then")], LONG, "cut_short"),  # no end: reaches its start
    ([(0, 39, "  "), (0, 5, "")], LONG, None),                        # no spoken words: missing, not short
])
def test_coverage_rule(rows, duration, state):
    assert (cov(rows, duration=duration) or {}).get("state") == state


def test_held_labels_count_and_local_transcripts_are_not_judged():
    assert cov([(0, 30, "Hello everyone.")], held=[(30, 1790, "[Music]")]) is None
    assert cov([(0, 39, "Intro.")], source="asr") is None
    fact = cov([(0, 5, "Hello."), (39, None, "and then")])
    assert (fact["reach_seconds"], fact["covered_seconds"], fact["duration_seconds"]) == (39.0, 5.0, 1800.0)
    note = transcript_review.coverage_field(fact)["note"]
    assert note.startswith("The captions stop at 0:39 of 30:00")


@pytest.mark.parametrize("bad", [{"held_transcript_lines": 7}, {"transcript": "words"},
                                 {"transcript": [7, None, {"start": "x", "text": "hi"}]},
                                 {"duration_seconds": True}])
def test_malformed_sidecars_never_raise(bad):
    side = {"transcript_source": "captions", "duration_seconds": LONG,
            "transcript": [{"start": 0, "end": 39, "text": "Intro."}], **bad}
    transcript_review.caption_coverage(side)
    library_lookup.video_capture_facts(side)


# --- One cut-short save, every reader ----------------------------------------

@pytest.fixture
def short(library, monkeypatch):
    """A 30-minute episode whose captions stop at 0:06, saved light."""
    library.behaviour["duration"] = LONG
    monkeypatch.setattr(server, "_get_existing_index", lambda *a, **k: library.idx, raising=False)
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: library.root)
    monkeypatch.setattr(tools, "_backend", server)
    library.result = server._run_extraction(URL, 30, library.root / "lib" / "episode", topic="Shows",
                                            notify=False, generate_paste=False, long_video_mode="agent_light")
    return library


# Nothing proves that words are missing, and nothing proves that they are all there.
PARTIAL = {"completeness": "unknown", "missing": []}


def coverage_ok(shown, state="cut_short"):
    assert shown["state"] == state and shown["reach_seconds"] == 6.0 and shown["duration_seconds"] == LONG
    assert shown["note"].startswith("The captions stop at 0:06 of 30:00")
    return True


def test_the_save_result_and_index_say_so(short):
    assert coverage_ok(short.result["caption_coverage"])
    row, meta = facts(short)
    assert meta["caption_coverage"]["state"] == "cut_short" and meta["has_transcript_words"] is True
    assert {k: v for k, v in library_lookup.saved_item_completeness(row, lambda: short.idx).items()
            if k != "caption_coverage"} == PARTIAL
    # A direct light save of the same link reuses the words and says so too,
    # and records the fact again on a row an older version indexed.
    with short.idx.write_transaction() as db:
        db.execute("UPDATE yoinks SET metadata_json=json_remove(metadata_json, '$.caption_coverage')")
    again = server._run_extraction(URL, 30, short.root / "lib" / "episode", topic="Shows", notify=False,
                                   generate_paste=False, long_video_mode="agent_light")
    assert facts(short)[1]["caption_coverage"]["state"] == again["caption_coverage"]["state"]
    assert again.get("reused") and coverage_ok(again["caption_coverage"])


def test_lookup_has_search_and_recent(short, capsys):
    link, = library_lookup.lookup_library([URL], data_root=short.root)["results"]
    match, = link["items"]
    assert link["saved"] and link["complete"] is None
    assert {k: match[k] for k in PARTIAL} == PARTIAL and coverage_ok(match["caption_coverage"])
    page = [{"video_id": ID}]
    library_lookup.add_search_completeness(short.idx, page)
    assert coverage_ok(page[0]["caption_coverage"])
    assert cli.main(["has", URL, "--complete"]) == 0  # unknown never asks a script to save it all again
    found = json.loads(capsys.readouterr().out)
    assert coverage_ok(found["results"][0]["items"][0]["caption_coverage"])
    assert found["results"][0]["complete"] is None
    assert cli.main(["has", URL, "--strict"]) == 3  # the check for "every word is there"
    capsys.readouterr()
    assert cli.main(["has", URL, "--text"]) == 0
    shown = capsys.readouterr().out
    assert "completeness unknown" in shown and "The captions stop at 0:06 of 30:00" in shown
    recent, = tools.list_recent_uoinks({})["yoinks"]
    assert recent["completeness"] == "unknown" and coverage_ok(recent["caption_coverage"])
    assert coverage_ok(library_lookup.link_completeness(URL, lambda: short.idx)["caption_coverage"])


def test_detailed_http_search_keeps_its_contract(short):
    import corpus_provider
    provider = corpus_provider.UoinkCorpusProvider(short.idx, short.root)
    detailed = provider.search(corpus_contract.SearchRequest(q="tide", search_details=True))
    item = next(i for i in detailed["items"] if i["id"] == ID)
    assert {k: item[k] for k in PARTIAL} == PARTIAL and coverage_ok(item["caption_coverage"])
    assert corpus_contract.success("search", detailed, search_details=True)["ok"]
    legacy = provider.search(corpus_contract.SearchRequest(q="tide"))
    assert all("caption_coverage" not in i and "completeness" not in i for i in legacy["items"])
    assert corpus_contract.success("search", legacy)["ok"]
    with pytest.raises(corpus_contract.ContractError):
        corpus_contract.success("search", dict(detailed, items=[dict(item, caption_coverage={"state": "odd"})]),
                                search_details=True)


def test_agent_transcript_and_timed_cues_warn(short):
    out = tools.call_tool("get_transcript", {"url": URL})
    assert out["source"] == "library" and out["next_cursor"] is None
    assert coverage_ok(out["caption_coverage"])
    assert "The captions stop at 0:06 of 30:00" in out["why"]
    item = timed_cues.get_item(short.idx, ID)
    assert coverage_ok(item["caption_coverage"])
    listed = timed_cues.search(short.idx, {})["items"]
    assert coverage_ok(next(i for i in listed if i["id"] == ID)["caption_coverage"])


def test_research_counts_the_track_with_a_warning(short):
    item = candidate(1, key="yt:" + ID, url=URL, captions=True, duration=LONG)
    run = run_with(short, [item])
    result = server._research_capture({"run_id": run["run_id"], "top": 1, "transcript_only": True})
    already, = result["already"]
    assert not result["queued"] and coverage_ok(already["caption_coverage"])
    status = server._research_status({"run_id": run["run_id"]})
    # Saved, but partial: counted apart from ready sources (review of v3).
    assert (status["ready_count"], status["partial_count"]) == (0, 1)
    assert coverage_ok(status["items"][0]["caption_coverage"])


def test_queue_receipts_and_queued_replies_carry_the_note(library, monkeypatch):
    library.behaviour["duration"] = LONG
    pid = add(shelf="Tides")["pending_id"]
    assert queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    # No retry change: the save succeeds as before, and its receipt is honest.
    assert (row["status"], row["attempt_count"]) == ("succeeded", 0)
    receipt = json.loads(row["result_json"])
    assert {k: receipt[k] for k in PARTIAL} == PARTIAL and coverage_ok(receipt["caption_coverage"])
    monkeypatch.setattr(server, "_get_existing_index", lambda *a, **k: library.idx, raising=False)
    monkeypatch.setattr(tools, "_backend", server)
    queued = tools._single_save_result("uoink_video", {"url": URL}, {"ok": True, "queued": True})
    assert queued["completeness"] == "unknown" and coverage_ok(queued["caption_coverage"])


# --- Connected Library: unchanged ---------------------------------------------

def test_connected_library_documents_are_unchanged(short):
    """The connected library keeps its old documents and verdicts (left for a
    later change): no new key reaches a peer, and a peer still reads complete."""
    from uoink_core.connected_store import Catalog
    catalog = Catalog(short.idx, short.root, (server.DESKTOP_ROOT,), "a" * 32)
    assert catalog.refresh() == {"indexed": 1, "skipped": []}
    copy = catalog.read(ID)
    assert (copy["completeness"], copy["missing"]) == ("complete", []) and "caption_coverage" not in copy
    source, = [e for e in catalog.changes(0) if e["field"] == "source"]
    assert set(source["value"]) == {"title", "channel", "kind", "saved", "url", "completeness", "missing",
                                    "body", "cues", "comments", "media"}


def test_a_legacy_row_is_judged_in_the_background(short):
    with short.idx.write_transaction() as db:  # an index written before this check
        db.execute("UPDATE yoinks SET metadata_json=json_remove(metadata_json, '$.caption_coverage')")
    # Until the scan reads it, the last indexed cue already says "unknown".
    link, = library_lookup.lookup_library([URL], data_root=short.root)["results"]
    assert link["complete"] is None and link["items"][0]["completeness"] == "unknown"
    before, calls = files(short), list(short.calls)
    assert server._run_caption_coverage_backfill_tick()["updated"] == 1
    assert files(short) == before and short.calls == calls  # nothing written or fetched
    shown = library_lookup.item_completeness(short.idx.get_yoink(ID))
    assert {k: shown[k] for k in PARTIAL} == PARTIAL and coverage_ok(shown["caption_coverage"])


# --- The background tick for existing libraries ------------------------------

def test_the_tick_is_bounded_and_one_bad_sidecar_never_stops_it(library):
    with library.idx.write_transaction() as db:
        for n in range(30):
            vid = f"older{n:06d}"
            path = library.root / "lib" / f"{vid}.json"
            path.parent.mkdir(exist_ok=True)
            side = {"video_id": vid, "transcript_source": "captions", "duration_seconds": LONG,
                    "transcript": [{"start": 0, "end": 39, "text": "Intro."}]}
            if n == 3:
                side["held_transcript_lines"] = 7  # malformed
            if n == 4:
                side = ["not", "an", "object"]
            if n == 5:
                side["transcript"] = 7  # raises in the word check
            path.write_text(json.dumps(side), encoding="utf-8")
            db.execute("INSERT INTO yoinks (video_id, slug, yoinked_at, corpus_path, sidecar_path, source_type, "
                       "metadata_json) VALUES (?, ?, '2025-01-01T00:00:00', '', ?, 'video', ?)",
                       (vid, vid, str(path), json.dumps({"duration_seconds": LONG})))
    first = server._run_caption_coverage_backfill_tick()
    assert (first["scanned"], first["updated"]) == (25, 23)
    second = server._run_caption_coverage_backfill_tick(first["after_video_id"])
    assert (second["scanned"], second["updated"]) == (5, 5)
    states = {r["video_id"]: library_lookup.coverage_state(r) for r in
              (library.idx.get_yoink(f"older{n:06d}") for n in range(30))}
    assert states["older000003"] == "cut_short" and states["older000004"] is states["older000005"] is None
    assert sum(state == "cut_short" for state in states.values()) == 28
    assert server._run_caption_coverage_backfill_tick()["scanned"] == 2  # only the unreadable ones are left


def test_the_startup_runner_reaches_the_coverage_tick_after_a_crash(monkeypatch):
    ran = []
    monkeypatch.setattr(server, "_run_backfill", lambda: None)
    monkeypatch.setattr(server, "_run_phase2_author_backfill_once", lambda: None)
    monkeypatch.setattr(server, "_run_engagement_backfill_tick", lambda after: 1 / 0)
    monkeypatch.setattr(server, "_run_caption_coverage_backfill_tick",
                        lambda after: ran.append(after) or {"complete": True})
    started = []
    monkeypatch.setattr(server.threading, "Thread", lambda target, **kw: SimpleNamespace(
        start=lambda: started.append(target)))
    monkeypatch.setattr(server, "_backfill_cancel", server.threading.Event())
    server._start_backfill_thread()
    runner, = started
    runner()
    assert ran == [""]


# --- Truth only: nothing about the saved words changes -----------------------

def test_saving_again_never_touches_the_words(short, monkeypatch):
    monkeypatch.setattr(server, "_read_settings", lambda: {"asr_fallback_enabled": True})
    monkeypatch.setattr(server, "_reliability_model_status", lambda *a, **k: {"cached": True})
    monkeypatch.setattr(server, "_download_reliability_audio", lambda *a, **k: pytest.fail("no audio download"))
    before, fetched = files(short), len(caption_fetches(short))
    server._run_extraction(URL, 30, short.root / "lib" / "episode", topic="Shows", notify=False,
                           generate_paste=False, long_video_mode="agent_light")
    # A new shelf on an item that is partial only because its captions stop
    # early is added in place, as for a complete item: no new capture.
    assert add(shelf="Pools")["status"] == "already_saved"
    assert not queue.worker_pass(server)
    after = files(short)
    assert {k: v for k, v in after.items() if k not in ("episode.json", "episode.md")} == {
        k: v for k, v in before.items() if k not in ("episode.json", "episode.md")}
    assert json.loads(after["episode.json"])["transcript"] == json.loads(before["episode.json"])["transcript"]
    assert len(caption_fetches(short)) == fetched
    assert "Pools" in sidecar(short)["shelves"]


def test_a_full_save_with_short_captions_is_not_captured_again_for_a_shelf(library, monkeypatch):
    library.behaviour["duration"] = LONG
    library.save_video("full")
    assert library_lookup.coverage_state(facts(library)[0]) == "cut_short"
    monkeypatch.setattr(server, "_read_settings", lambda: {"asr_fallback_enabled": True})
    monkeypatch.setattr(server, "_download_reliability_audio", lambda *a, **k: pytest.fail("no audio download"))
    library.behaviour["subs"] = "none"
    fetched = len(caption_fetches(library))
    assert add("full", shelf="Pools")["status"] == "already_saved"
    assert not queue.worker_pass(server)
    assert len(caption_fetches(library)) == fetched and len(sidecar(library)["transcript"]) == 2
    assert server._reuse_capture_shelf({"url": URL, "shelf": "Rocks"}, ("video",)) is not None


# --- Other states and other transcripts ---------------------------------------

def test_a_late_ending_reads_unknown_with_its_reach(library, monkeypatch):
    library.behaviour["duration"] = LONG
    monkeypatch.setattr(fixture_media, "SRT", LATE_SRT)
    library.save_video("agent_light")
    shown = library_lookup.saved_item_completeness(facts(library)[0], lambda: library.idx)
    assert (shown["completeness"], shown["missing"]) == ("unknown", [])
    assert shown["caption_coverage"]["state"] == "ends_early"
    assert shown["caption_coverage"]["note"] == (
        "The captions stop at 21:00 of 30:00. Uoink can't tell whether words are missing.")


def test_short_media_with_the_same_track_is_judged_too(library):
    """The same cut track on nine-minute media, then on media it fits (the
    shared fixture keeps its base 30-minute length, so the sidecar is edited)."""
    library.save_video("agent_light")
    row, _meta = facts(library)
    side = json.loads(Path(row["sidecar_path"]).read_text(encoding="utf-8"))
    assert library_lookup.caption_coverage_of(side)  # 30 minutes: warned
    side["duration_seconds"] = 540
    assert library_lookup.video_capture_facts(side)["caption_coverage"]["state"] == "cut_short"
    side["duration_seconds"] = 8
    assert library_lookup.video_capture_facts(side)["caption_coverage"] == {"state": "whole"}
    assert library_lookup.caption_coverage_of(side) == {}


def test_a_stale_fact_never_makes_a_local_transcript_partial():
    row = {"source_type": "video", "health_score_json": None, "metadata_json": json.dumps({
        "has_transcript_words": True, "transcript_source": "asr",
        "caption_coverage": {"state": "cut_short", "reach_seconds": 39, "covered_seconds": 39,
                             "duration_seconds": LONG}})}
    assert library_lookup.item_completeness(row) == {"completeness": "complete", "missing": []}


def test_transcribe_again_replaces_the_fact(library, monkeypatch):
    library.behaviour["duration"] = LONG
    library.save_video("agent_light")
    folder = Path(facts(library)[0]["sidecar_path"]).parent
    audio = folder.parent / "audio.m4a"
    audio.write_bytes(b"audio")
    monkeypatch.setattr(server, "_download_reliability_audio", lambda *a, **k: audio)
    monkeypatch.setattr(server, "_resolve_video_transcript", lambda *a, **k: (
        [(0.0, 900.0, "the whole talk, first half"), (900.0, 1790.0, "and the second half")],
        "asr", {"status": "ok", "model": "base"}))
    server._replace_transcript(ID, "base", folder, facts(library)[0], None, None, None)
    row, meta = facts(library)
    assert meta["transcript_source"] == "asr" and meta["caption_coverage"] == {"state": "whole"}
    assert library_lookup.saved_item_completeness(row, lambda: library.idx) == {
        "completeness": "complete", "missing": []}
