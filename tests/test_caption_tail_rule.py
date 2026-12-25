"""When may Uoink call a saved transcript complete?

Never while the media goes on after the last caption and nothing explains why.
Each case here came from the design review or from real saves: short clips, a
length that is missing or belongs to another cut, a live stream, sampled local
transcription, cues that overlap or stretch, and a second download that must
never lose words. Media and captions are fixtures. Nothing reaches the network
and no model runs.
"""
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

import corpus_contract
import library_lookup
import server
import shelf_router
import transcript_review
import yt_extract
import tests.test_transcript_only_capture as fixture_media
from tests.test_caption_truth_followups import call, folder, lab, row, track  # noqa: F401
from tests.test_light_and_complete import video_env, video_fixture  # noqa: F401
from tests.test_light_queue_resume import add, library, sidecar  # noqa: F401
from tests.test_transcript_only_capture import URL

ID, LONG = "showep00001", 1800


def words(end, start=0, step=10):
    return [{"start": t, "end": min(t + step - 1, end), "text": "tide evidence"} for t in range(start, end, step)]


def state(cues, duration=LONG, held=(), **side):
    return transcript_review.coverage_fact({
        "transcript_source": "captions", "duration_seconds": duration, "transcript": cues,
        "held_transcript_lines": [{"line": n, "reason": "non_speech", "segment": cue}
                                  for n, cue in enumerate(held, 1)], **side})["state"]


# --- The rule ----------------------------------------------------------------

@pytest.mark.parametrize("cues, side, expected", [
    # Short clips: a minute is too coarse, so over a quarter of the clip counts.
    (words(30), {"duration": 60}, "ends_early"), (words(50), {"duration": 60}, "whole"),
    # A length that is missing, or that the captions run far past.
    (words(39), {"duration": None}, "no_length"), (words(4920, 3600), {"duration": 1326}, "no_length"),
    (words(1850), {}, "whole"),
    # A track is still being written during a live stream and right after it.
    (words(1790), {"saved_while_live": True}, "live"), (words(1790), {"live_status": "post_live"}, "live"),
    (words(1790), {"live_status": "was_live"}, "whole"),
    # The recording of a stream that just ended may still grow, whoever wrote the words.
    (words(1790), {"transcript_source": "asr", "saved_while_live": True}, "live"),
    # Local transcription heard the end of the file, unless it heard only sections.
    (words(39), {"transcript_source": "asr"}, "whole"),
    (words(1790), {"transcript_source": "asr", "asr_fallback": {"coverage": "sampled_sections"}}, "sampled"),
    # Uoink transcribes a whole podcast episode itself; a long outro is no gap.
    (words(1500), {"source_type": "episode", "transcript_source": None}, "whole"),
    (words(1500), {"source_type": "video", "transcript_source": None}, "ends_early"),
    # Overlapping cues and one short cue stretched over the rest of the video.
    ([*words(39), {"start": 5, "end": 1795, "text": "Subscribe"}], {}, "cut_short"),
    # One merged cue with thousands of words, as an older Uoink saved it.
    ([{"start": 0, "end": 1795, "text": "word " * 3000}], {}, "whole"),
    # A sponsor read or an end card after half an hour without a caption.
    ([*words(39), {"start": 1780, "end": 1790, "text": "Thanks for watching"}], {}, "gap"),
])
def test_what_counts_as_reaching_the_end(cues, side, expected):
    side = dict(side)
    assert state(cues, side.pop("duration", LONG), **side) == expected


def test_labels_explain_a_quiet_tail_but_a_watermark_does_not():
    assert state(words(39), held=[{"start": 40, "end": 1798, "text": "[Music]"}]) == "whole"
    assert state(words(39), held=[{"start": 0, "end": 1798, "text": "[Music]"}]) == "cut_short"


def test_a_gap_says_where_it_is_and_keeps_the_public_fields():
    cues = [*words(39), {"start": 1780, "end": 1790, "text": "Thanks for watching"}]
    shown = transcript_review.coverage_field(transcript_review.caption_coverage(
        {"transcript_source": "captions", "duration_seconds": LONG, "transcript": cues}))
    assert shown["note"].startswith("There are no captions from 0:39 to 29:40 of 30:00.")
    corpus_contract._validate_caption_coverage(shown)  # no new key reaches an HTTP client


@pytest.mark.parametrize("fact", [{"state": "no_length"}, {"state": "live"}, {"state": "sampled"}])
def test_reasons_without_numbers_read_unknown_and_show_no_note(fact):
    meta = {"has_transcript_words": True, "caption_coverage": fact,
            "transcript_source": "asr" if fact["state"] == "sampled" else "captions"}
    found = library_lookup.item_completeness(
        {"source_type": "video", "health_score_json": None, "metadata_json": json.dumps(meta)})
    assert found == {"completeness": "unknown", "missing": []}


# --- Saves -------------------------------------------------------------------

def answers(env, monkeypatch, *tracks, info=None):
    """yt-dlp answers each caption download with the next of ``tracks`` (an SRT
    text, or "429"). The last one repeats. Returns the download commands."""
    env.unpatched = staticmethod(getattr(env, "unpatched", server._run_subprocess))
    fake, asked = env.unpatched, []

    def run(cmd, **kwargs):
        cmd = [str(part) for part in cmd]
        if "--dump-single-json" in cmd and info:
            done = fake(cmd, **kwargs)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({**json.loads(done.stdout), **info}), "")
        if "--write-subs" in cmd or "--write-auto-subs" in cmd:
            answer = tracks[min(len(asked), len(tracks) - 1)]
            asked.append(cmd)
            env.behaviour["subs"] = answer if answer in ("429", "none", "bot") else "write"
            monkeypatch.setattr(fixture_media, "SRT", answer)
        return fake(cmd, **kwargs)
    monkeypatch.setattr(server, "_run_subprocess", run)
    return asked


def reach(env):
    return max(cue["end"] for cue in sidecar(env)["transcript"])


def completeness(env):
    found, = library_lookup.lookup_library([URL], data_root=env.root)["results"]
    return found["items"][0]["completeness"]


def full(env):
    code, reply = call("capture", URL, "--full")
    assert code == 0, reply


def test_a_cut_download_is_repaired_before_it_is_saved(lab, monkeypatch):
    asked = answers(lab, monkeypatch, track(4), track(179))
    full(lab)
    assert len(asked) == 2 and reach(lab) == 1789 and completeness(lab) == "complete"
    assert not list(folder(lab).rglob("*.again.*"))


def test_a_whole_track_is_downloaded_once(lab, monkeypatch):
    asked = answers(lab, monkeypatch, track(179))
    full(lab)
    assert len(asked) == 1 and completeness(lab) == "complete"


@pytest.mark.parametrize("second", [track(4), track(2), "429", "none"], ids=["same", "shorter", "refused", "empty"])
def test_a_second_download_that_is_no_better_changes_nothing(lab, monkeypatch, second):
    asked = answers(lab, monkeypatch, track(4), second)
    full(lab)
    assert len(asked) == 2 and reach(lab) == 39 and completeness(lab) == "unknown"
    assert not sidecar(lab).get("captions_skipped_reason")
    assert not list(folder(lab).rglob("*.again.*"))


def test_the_second_download_keeps_the_kind_and_the_language(tmp_path):
    """The first answer was the en-GB file of a list of languages. The second
    request names it, and a longer track in another language is not an answer."""
    asked = []

    def fetch(track, prefix, text_only):
        asked.append((track["kind"], track["key"], prefix))
        if len(asked) == 1:
            (tmp_path / f"{prefix}.en-GB.srt").write_text(cues(4), encoding="utf-8")
        else:
            (tmp_path / f"{prefix}.fr.srt").write_text(cues(179), encoding="utf-8")
    cues = track
    entries, kind, reason = yt_extract.capture_captions(tmp_path, {"id": ID}, True, LONG, fetch)
    assert (entries[-1][1], kind, reason) == (39, "captions", None)
    assert asked == [("captions", None, "video.manual"), ("captions", "en-GB", "video.manual.again")]
    assert [p.name for p in tmp_path.iterdir()] == ["video.manual.en-GB.srt"]


def test_a_full_save_again_never_loses_words(lab, monkeypatch):
    answers(lab, monkeypatch, track(179))
    full(lab)
    kept = sidecar(lab)["transcript"]
    for worse in (track(4), "none", "429"):
        answers(lab, monkeypatch, worse)
        call("capture", URL, "--full")
        assert sidecar(lab)["transcript"] == kept and completeness(lab) == "complete"


OUTRO = "\n9\n00:29:40,000 --> 00:29:50,000\nThanks for watching\n"


def silent(cues, *numbers):
    """``cues`` with some cues turned into a sound label at the same time."""
    blocks = cues.split("\n\n")
    return "\n\n".join("\n".join([*block.split("\n")[:2], "[Music]"]) if n in numbers else block
                       for n, block in enumerate(blocks, 1))


def without(cues, number):
    blocks = cues.split("\n\n")
    return "\n\n".join(blocks[:number - 1] + blocks[number:])


@pytest.mark.parametrize("worse", [
    track(4) + OUTRO, track(175), track(178), without(track(179), 90), silent(track(179), *range(160, 180))],
    ids=["hole-in-the-middle", "last-minute-gone", "last-cue-gone", "one-cue-gone", "words-turned-into-labels"])
def test_a_full_save_again_keeps_words_the_new_track_lost(lab, monkeypatch, worse):
    """The new track passes the tail check, yet it holds less than the saved one."""
    answers(lab, monkeypatch, track(179))
    full(lab)
    answers(lab, monkeypatch, worse)
    full(lab)
    assert len(sidecar(lab)["transcript"]) == 179 and completeness(lab) == "complete"


def test_an_edited_track_of_the_same_length_still_replaces_the_old_one(lab, monkeypatch):
    answers(lab, monkeypatch, track(179))
    full(lab)
    answers(lab, monkeypatch, track(179).replace("evidence", "proof"))
    full(lab)
    assert "proof" in sidecar(lab)["transcript"][0]["text"]


def test_which_track_has_more_of_the_words():
    """Cue by cue, by text and time. Only words count, and a corrected,
    shifted or differently split cue is not a lost one."""
    lines = ["the tide comes in twice a day", "watch the lower pools first", "Yeah.", "crabs hide under the ledge",
             "潮だまりには小さな魚がいます", "that is all for today"]
    base = [(n * 4.0, n * 4.0 + 5, line) for n, line in enumerate(lines)]  # rolling cues overlap
    more = lambda one, other: transcript_review.has_more_words(one, other, 60)  # noqa: E731
    for n in range(len(base)):
        cut = base[:n] + base[n + 1:]
        assert more(base, cut) and not more(cut, base)
        label = base[:n] + [(*base[n][:2], "[Music]")] + base[n + 1:]
        assert more(base, label) and not more(label, base)
    corrected = [*base[:1], (4.0, 9.0, "watch the lowest pools first"), (8.0, 13.0, "Yes."), *base[3:]]
    shifted = [(start + 1.5, end + 1.5, text) for start, end, text in base]
    split = [(0.0, 2.0, "the tide comes in"), (2.0, 5.0, "twice a day"), *base[1:]]
    merged = [(0.0, 25.0, " ".join(lines))]
    for edited in (corrected, shifted, split, merged):
        assert not more(base, edited) and not more(edited, base)
    repeated = [(n * 10.0, n * 10.0 + 9, "same words") for n in range(6)]
    assert more(repeated, repeated[:-1]) and more(repeated, repeated[1:])
    assert not more([(None, None, "no time"), (70, 75, "past the end"), (1, 2, "[Music]"), (3, 4, " ")], [])


def test_a_short_track_is_replaced_by_a_slightly_longer_second_answer(lab, monkeypatch):
    asked = answers(lab, monkeypatch, track(1), track(2), info={"duration": 20})
    full(lab)
    assert len(asked) == 2 and reach(lab) == 19 and completeness(lab) == "complete"


def damage(env, **values):
    """The first saved cue without some of its times, or with odd ones."""
    path = Path(row(env)["sidecar_path"])
    side = json.loads(path.read_text(encoding="utf-8"))
    for key, value in values.items():
        side["transcript"][0].pop(key, None)
        if value != "gone":
            side["transcript"][0][key] = value
    path.write_text(json.dumps(side), encoding="utf-8")


@pytest.mark.parametrize("odd", [{"end": "gone"}, {"start": "gone", "end": "gone"}, {"start": None},
                                 {"start": "0", "end": "9.5"}, {"end": "soon"}, {"end": -4}], ids=str)
@pytest.mark.parametrize("mode", ["agent_light", "full"])
@pytest.mark.parametrize("fresh", [track(4), "none"], ids=["short", "empty"])
def test_a_cue_without_readable_times_keeps_its_words(lab, monkeypatch, odd, mode, fresh):
    answers(lab, monkeypatch, track(179))
    lab.save_video(mode)
    texts = [cue["text"] for cue in sidecar(lab)["transcript"]]
    damage(lab, **odd)
    answers(lab, monkeypatch, fresh)
    full(lab)
    assert [cue["text"] for cue in sidecar(lab)["transcript"]] == texts


def test_sampled_local_transcription_never_replaces_fuller_words(lab, monkeypatch):
    answers(lab, monkeypatch, track(150))
    full(lab)
    answers(lab, monkeypatch, "none")
    heard = [(0.0, 9.0, "opening words"), (900.0, 909.0, "middle words")]
    monkeypatch.setattr(server, "_resolve_video_transcript", lambda entries, *a, **k: (
        entries or heard, "asr", {"status": "ok", "model": "base", "coverage": "sampled_sections"}))
    full(lab)
    assert reach(lab) == 1499 and sidecar(lab)["transcript_source"] == "captions"


def test_local_transcription_of_a_live_save_reads_unknown(lab, monkeypatch):
    answers(lab, monkeypatch, "none", info={"live_status": "post_live"})
    monkeypatch.setattr(server, "_resolve_video_transcript", lambda entries, *a, **k: (
        [(0.0, 1790.0, "every word so far")], "asr", {"status": "ok", "model": "base"}))
    full(lab)
    assert sidecar(lab)["transcript_source"] == "asr" and completeness(lab) == "unknown"


def test_a_full_save_again_takes_a_longer_track(lab, monkeypatch):
    answers(lab, monkeypatch, track(4))
    full(lab)
    assert completeness(lab) == "unknown"
    answers(lab, monkeypatch, track(179))
    full(lab)
    assert reach(lab) == 1789 and completeness(lab) == "complete"


def test_cut_captions_never_replace_a_whole_local_transcript(lab, monkeypatch):
    answers(lab, monkeypatch, track(179))
    full(lab)
    path = Path(row(lab)["sidecar_path"])
    side = dict(json.loads(path.read_text(encoding="utf-8")), transcript_source="asr", caption_kind=None,
                transcript=[{"start": 0, "end": 900, "text": "local words"}, {"start": 900, "end": 1500, "text": "end"}])
    path.write_text(json.dumps(side), encoding="utf-8")
    answers(lab, monkeypatch, track(4))
    full(lab)
    assert [cue["text"] for cue in sidecar(lab)["transcript"]] == ["local words", "end"]


def test_a_video_cut_to_another_length_takes_the_new_track(lab, monkeypatch):
    answers(lab, monkeypatch, track(179))
    full(lab)
    answers(lab, monkeypatch, track(4), info={"duration": 900})
    full(lab)
    assert reach(lab) == 39 and completeness(lab) == "unknown"


@pytest.mark.parametrize("fresh, end", [(track(179), 1789), (track(4), 39), ("none", 39)])
def test_light_to_full_asks_again_when_the_words_fall_short(lab, monkeypatch, fresh, end):
    answers(lab, monkeypatch, track(4))
    lab.save_video("agent_light")
    asked = answers(lab, monkeypatch, fresh)
    full(lab)
    assert asked and reach(lab) == end
    assert completeness(lab) == ("complete" if end == 1789 else "unknown")


def test_light_to_full_asks_again_when_the_video_has_another_length(lab, monkeypatch):
    answers(lab, monkeypatch, track(179))
    lab.save_video("agent_light")
    asked = answers(lab, monkeypatch, track(89), info={"duration": 900})
    full(lab)
    assert asked and reach(lab) == 889 and completeness(lab) == "complete"


@pytest.mark.parametrize("fresh, end, shown", [(track(179), 1789, "complete"), ("none", 39, "unknown")])
def test_light_to_full_asks_again_after_a_live_stream(lab, monkeypatch, fresh, end, shown):
    answers(lab, monkeypatch, track(4), info={"live_status": "post_live"})
    lab.save_video("agent_light")
    assert completeness(lab) == "unknown"
    answers(lab, monkeypatch, fresh, info={"live_status": "was_live"})
    full(lab)
    assert reach(lab) == end and completeness(lab) == shown


def test_words_kept_from_a_live_save_still_say_so(lab, monkeypatch):
    answers(lab, monkeypatch, track(179), info={"live_status": "is_live"})
    full(lab)
    answers(lab, monkeypatch, "none", info={"live_status": "was_live"})
    full(lab)
    assert reach(lab) == 1789 and completeness(lab) == "unknown"


def test_a_refusal_after_a_new_length_keeps_the_saved_words(lab, monkeypatch):
    answers(lab, monkeypatch, track(179))
    lab.save_video("agent_light")
    answers(lab, monkeypatch, "429", info={"duration": 900})
    full(lab)
    assert reach(lab) > 889 and completeness(lab) == "unknown"


def test_local_transcription_still_replaces_short_words_when_captions_are_gone(lab, monkeypatch):
    answers(lab, monkeypatch, track(4))
    full(lab)
    answers(lab, monkeypatch, "none")
    heard = [(0.0, 900.0, "the whole talk"), (900.0, 1790.0, "to the end")]
    monkeypatch.setattr(server, "_resolve_video_transcript",
                        lambda entries, *a, **k: (entries or heard, "asr", {"status": "ok", "model": "base"}))
    full(lab)
    assert sidecar(lab)["transcript_source"] == "asr" and completeness(lab) == "complete"


def test_no_request_follows_a_rate_limit_warning_on_a_converted_file(tmp_path):
    asked = []

    def fetch(track, prefix, text_only):
        asked.append(prefix)
        if not text_only:
            (tmp_path / f"{prefix}.en.ttml").write_text("<tt/>", encoding="utf-8")
            return None
        (tmp_path / f"{prefix}.en.srt").write_text(cues, encoding="utf-8")
        yt_extract.caption_rate_warning("HTTP Error 429: Too Many Requests", tmp_path, prefix, track, text_only)
    cues = track(4)
    entries, _kind, _reason = yt_extract.capture_captions(
        tmp_path, {"subtitles": {"en": [{"ext": "ttml"}]}}, True, LONG, fetch)
    assert entries[-1][1] == 39 and asked == ["video.manual", "video.manual"]


def test_a_live_stream_reads_unknown_until_it_is_saved_again(lab, monkeypatch):
    answers(lab, monkeypatch, track(179), info={"live_status": "post_live"})
    full(lab)
    assert sidecar(lab)["saved_while_live"] is True and completeness(lab) == "unknown"
    answers(lab, monkeypatch, track(179), info={"live_status": "was_live"})
    full(lab)
    assert "saved_while_live" not in sidecar(lab) and completeness(lab) == "complete"


# --- Saves from before the rule ----------------------------------------------

def forget(env, fact="absent"):
    """The row as an older Uoink left it: no fact, or null."""
    with env.idx.write_transaction() as db:
        change = "json_remove(metadata_json, '$.caption_coverage')" if fact == "absent" else (
            "json_set(metadata_json, '$.caption_coverage', NULL)")
        db.execute(f"UPDATE yoinks SET metadata_json={change}")


@pytest.mark.parametrize("fact", ["absent", "null"])
@pytest.mark.parametrize("cues, expected", [(track(4), "unknown"), (track(179), "complete"),
                                            (track(4) + OUTRO, "unknown")], ids=["cut", "whole", "hole"])
def test_an_older_row_is_judged_at_once_and_then_scanned(lab, monkeypatch, fact, cues, expected):
    answers(lab, monkeypatch, cues)
    full(lab)
    forget(lab, fact)
    assert completeness(lab) == expected  # from the indexed cues, before any scan
    page = [{"video_id": ID}]
    library_lookup.add_search_completeness(lab.idx, page)
    assert page[0]["completeness"] == expected
    audited, = library_lookup.audit_library()["items"]
    assert audited["completeness"] == expected
    assert server._run_caption_coverage_backfill_tick()["updated"] == 1
    assert server._run_caption_coverage_backfill_tick()["scanned"] == 0
    assert completeness(lab) == expected


def test_an_older_row_that_says_it_was_live_is_unknown(lab, monkeypatch):
    answers(lab, monkeypatch, track(179))
    full(lab)
    forget(lab)
    with lab.idx.write_transaction() as db:
        db.execute("UPDATE yoinks SET metadata_json=json_set(metadata_json, '$.live_status', 'is_live')")
    assert completeness(lab) == "unknown"


def test_a_short_clip_from_before_the_rule_is_scanned_too(lab, monkeypatch):
    answers(lab, monkeypatch, track(4), info={"duration": 120})
    full(lab)
    forget(lab)
    assert completeness(lab) == "unknown"
    assert server._run_caption_coverage_backfill_tick()["updated"] == 1
    assert json.loads(row(lab)["metadata_json"])["caption_coverage"]["state"] == "ends_early"


# --- Shelves and connected copies --------------------------------------------

def test_another_shelf_never_downloads_an_unknown_save_again(lab, monkeypatch):
    asked = answers(lab, monkeypatch, track(4))
    assert call("capture", URL, "--full", "--shelf", "Tides")[0] == 0
    before = len(asked)
    assert server._reuse_capture_shelf({"url": URL, "shelf": "Pools"}, ("video",)) is not None
    assert len(asked) == before and {"Tides", "Pools"} <= set(sidecar(lab)["shelves"])


def test_a_connected_copy_does_not_overrule_a_local_unknown(tmp_path):
    """The shared copy of a local save says nothing about its captions' reach."""
    (tmp_path / "connected").mkdir()
    (tmp_path / "connected" / "device.json").write_text(json.dumps({"device": "a" * 32}), encoding="utf-8")
    key = shelf_router.lookup_key(URL)
    shared = {"item_id": ID, "title": "Tides", "url": URL, "kind": "video", "saved": "2026-01-01", "shelves": ["Tides"],
              "completeness": "complete", "missing": []}
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE connected_items (item_id TEXT, saved TEXT, hidden INTEGER, summary TEXT)")
        db.execute("INSERT INTO connected_items VALUES (?, '2026-01-01', 0, ?)", (ID, json.dumps(shared)))
        for mine, shown in (("unknown", "unknown"), ("complete", "complete")):
            matches = {key: [{"item_id": ID, "completeness": mine, "missing": []}]}
            library_lookup._add_connected(tmp_path, db, matches, None)
            found, = matches[key]
            assert found["connected"] and found["completeness"] == shown
    db.close()
