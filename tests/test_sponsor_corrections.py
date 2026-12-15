"""Review fixes for sponsor tags: dismissed chapters, ad-aware samples, empty replacements."""
import json
import sqlite3

import pytest

import index
import library_pack
import research
import server
from test_shelf_audit import library, save
from test_research_review import study, put, cue, dispatch as review
from uoink_core import sponsor_reads

VID = "abcdefghijk"
FALSE_AD = "Ads - why they work"


@pytest.fixture
def talk(library):
    root, _, idx = library
    corpus, path = save(library, VID)
    data = {
        "source_chapters": [
            {"start_time": 0, "end_time": 10, "title": FALSE_AD},
            {"start_time": 10, "end_time": 20, "title": "Sponsor: Bellflower"},
        ],
        "transcript": [
            {"start": 0, "end": 5, "text": "Persuasion lives in repetition."},
            {"start": 5, "end": 10, "text": "Billboards teach recall."},
            {"start": 10, "end": 20, "text": "Bellflower coupon today."},
            {"start": 20, "end": 25, "text": "Back to the lesson."},
        ],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    text = "Persuasion lives in repetition. Billboards teach recall. Bellflower coupon today. Back to the lesson."
    corpus.write_text(text, encoding="utf-8")
    idx.upsert_yoink(idx.get_yoink(VID), content=text)
    return root, idx, path, data


def act(idx, op, **kwargs):
    return sponsor_reads.dispatch(op, {"item_id": VID, **kwargs}, idx=idx)


def labels(result):
    return [(r["source"], r["label"]) for r in result["ranges"]]


def test_dismiss_survives_reopen_and_reaches_every_filtered_reader(talk, tmp_path):
    root, idx, path, _ = talk
    original = path.read_bytes()
    before = act(idx, "list")
    assert labels(before) == [("chapter", FALSE_AD), ("chapter", "Sponsor: Bellflower")]
    assert before["dismissed_chapters"] == []
    done = act(idx, "dismiss", start=0, end=10)
    assert done["ok"] and labels(done) == [("chapter", "Sponsor: Bellflower")]
    assert done["dismissed_chapters"] == [
        {"start": 0, "end": 10, "source": "chapter", "label": FALSE_AD, "active": True}]
    assert act(idx, "dismiss", start=0, end=10)["ok"]  # repeat is harmless
    with index.Index.open(root / "index.db") as reopened:
        listed = act(reopened, "list")
        assert labels(listed) == [("chapter", "Sponsor: Bellflower")]
        assert act(reopened, "suggest")["dismissed_chapters"][0]["label"] == FALSE_AD
        assert act(reopened, "count", skip_sponsors=True)["cue_count"] == 3
        cues = sponsor_reads.filtered_transcript(reopened, VID, skip_sponsors=True)["cues"]
        assert [c["start"] for c in cues] == [0, 5, 20]
        found = sponsor_reads.filter_search_results(
            reopened, reopened.search_mode("billboards", mode="keyword"), "billboards")
        assert found["results"][0]["passage"]["text"] == "Billboards teach recall."
    out = tmp_path / "pack"
    packed = library_pack.pack_library(shelf="Research", output=out, cues=True, skip_sponsors=True)
    assert packed["ok"] and packed["excluded_cues"] == 1, packed
    text = "".join(p.read_text(encoding="utf-8") for p in out.rglob("*") if p.is_file())
    assert "Billboards teach recall" in text and "Bellflower coupon" not in text
    back = act(idx, "restore", start=0, end=10)
    assert back["ok"] and back["dismissed_chapters"] == []
    assert labels(back)[0] == ("chapter", FALSE_AD) and back["excluded_cues"] == 3
    assert not act(idx, "restore", start=0, end=10)["ok"]
    assert path.read_bytes() == original


def test_manual_tag_on_the_same_interval_is_independent(talk):
    _, idx, _, _ = talk
    assert act(idx, "add", start=0, end=10, label="Real read")["ok"]
    done = act(idx, "dismiss", start=0, end=10)
    assert labels(done) == [("manual", "Real read"), ("chapter", "Sponsor: Bellflower")]
    assert done["excluded_cues"] == 3
    deleted = act(idx, "delete", start=0, end=10)
    assert deleted["ok"] and labels(deleted) == [("chapter", "Sponsor: Bellflower")]
    assert deleted["dismissed_chapters"][0]["label"] == FALSE_AD
    assert act(idx, "delete", start=0, end=10)["code"] == "range_not_found"  # the dismissal is not a manual tag
    assert act(idx, "list")["dismissed_chapters"][0]["active"] is True
    assert act(idx, "add", start=0, end=10)["ok"]
    assert act(idx, "restore", start=0, end=10)["ok"]
    assert labels(act(idx, "list")) == [
        ("chapter", FALSE_AD), ("manual", "Sponsor"), ("chapter", "Sponsor: Bellflower")]


@pytest.mark.parametrize("change", [{"title": "Ad break - Bellflower"}, {"end_time": 9}])
def test_changed_chapter_does_not_inherit_a_stale_dismissal(talk, change):
    _, idx, path, data = talk
    assert act(idx, "dismiss", start=0, end=10)["ok"]
    data["source_chapters"][0].update(change)
    path.write_text(json.dumps(data), encoding="utf-8")
    listed = act(idx, "list")
    assert listed["ranges"][0]["source"] == "chapter" and listed["ranges"][0]["start"] == 0
    assert listed["dismissed_chapters"] == [
        {"start": 0, "end": 10, "source": "chapter", "label": FALSE_AD, "active": False}]
    assert act(idx, "restore", start=0, end=10)["ok"]  # a stale exception can still be cleared
    assert act(idx, "list")["dismissed_chapters"] == []


@pytest.mark.parametrize("payload", [
    {"start": 1, "end": 10}, {"start": 0, "end": 10, "label": "Sponsor: Bellflower"},
    {"start": 0, "end": 10, "extra": 1}, {"start": "0", "end": 10}, {"start": 20, "end": 25},
])
def test_dismiss_needs_a_current_automatic_chapter(talk, payload):
    _, idx, _, _ = talk
    if payload.get("start") == 20:
        assert act(idx, "add", start=20, end=25)["ok"]  # manual only, not a chapter
    result = act(idx, "dismiss", **payload)
    assert result["ok"] is False and result["code"] and result["error"]
    assert act(idx, "list")["dismissed_chapters"] == []


def test_dismiss_with_label_picks_the_exact_chapter(talk):
    _, idx, _, _ = talk
    result = act(idx, "dismiss", start=0, end=10, label=FALSE_AD)
    assert result["ok"] and [d["label"] for d in result["dismissed_chapters"]] == [FALSE_AD]


def test_schema_keeps_migration_45_and_kind_in_the_key(talk):
    root, idx, _, _ = talk
    db = sqlite3.connect(root / "index.db")
    try:
        assert db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == index.latest_schema_version() == 46
        assert db.execute("SELECT COUNT(*) FROM schema_version WHERE version=45").fetchone()[0] == 1
        pk = [r[1] for r in sorted(db.execute("PRAGMA table_info(sponsor_reads)"), key=lambda r: r[5]) if r[5]]
        assert pk == ["video_id", "start_ms", "end_ms", "kind"]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO sponsor_reads(video_id,start_ms,end_ms,label,kind) VALUES(?,?,?,?,?)",
                       (VID, 0, 10, "x", "other"))
    finally:
        db.close()


# --- (2) coverage repair samples ---------------------------------------------------------

LONG_AD = "Acme widgets ship free to every kitchen garage workshop and cabin across the country this week."


def _repair(**basis):
    params = dict(item_ids=["tide"], **basis)
    plan = review("preview", **params)
    result = review("repair", **params, preview_id=plan["preview_id"], confirm=True)
    assert result["ok"] is not False, result
    return result["evidence"][0]


@pytest.mark.parametrize("tagging", ["chapter", "manual"])
def test_sample_prefers_discussion_over_a_longer_tagged_ad(study, tagging):
    chapters = [{"start_time": 15, "end_time": 25, "title": "Sponsor: Acme"}] if tagging == "chapter" else []
    put(study, "tide", [cue("Tides rise slowly."), cue(LONG_AD, 15, 25)], source_chapters=chapters)
    if tagging == "manual":
        assert sponsor_reads.dispatch("add", {"item_id": "tide", "start": 15, "end": 25}, idx=study)["ok"]
    sample = _repair(covered_ids=[])
    assert (sample["text"], sample["start"], sample["end"], sample["selection"]) == (
        "Tides rise slowly.", 5, 8, "sample")
    run = research.create_run(server.DATA_ROOT, {"question": "Do Acme widgets ship free?"})
    run["captures"] = {"lib:tide": {"video_id": "tide"}}
    research.save_run(server.DATA_ROOT, run)
    asked = _repair(run_id=run["run_id"])
    assert (asked["text"], asked["start"], asked["selection"]) == (LONG_AD, 15, "question_terms")


def test_dismissed_chapter_is_no_longer_treated_as_an_ad(study):
    put(study, "tide", [cue("Tides rise slowly."), cue(LONG_AD, 15, 25)],
        source_chapters=[{"start_time": 15, "end_time": 25, "title": "Ads - why they work"}])
    assert _repair(covered_ids=[])["start"] == 5
    assert sponsor_reads.dispatch("dismiss", {"item_id": "tide", "start": 15, "end": 25}, idx=study)["ok"]
    assert _repair(covered_ids=[])["start"] == 15


# --- (3) empty replacement transcripts in filtered search ---------------------------------

def test_empty_replacement_transcript_counts_as_skipped(library):
    _, _, idx = library
    corpus, path = save(library, "gone")
    corpus.write_text("Lantern harbor stories.", encoding="utf-8")
    idx.upsert_yoink(idx.get_yoink("gone"), content="Lantern harbor stories.")
    path.write_text(json.dumps({"video_id": "gone", "transcript": []}), encoding="utf-8")
    raw = idx.search_mode("lantern", mode="keyword")
    assert raw["total"] == 1
    raw["results"].append(dict(raw["results"][0]))  # a second row for the same item counts once
    clean = sponsor_reads.filter_search_results(idx, raw, "lantern")
    assert clean["results"] == [] and clean["skipped_items"] == 1 and clean["total"] == 0


def test_empty_replacement_with_several_clip_rows_counts_once(library):
    _, _, idx = library
    corpus, path = save(library, "gone")
    path.write_text(json.dumps({"video_id": "gone", "transcript": [
        {"start": 0, "end": 4, "text": "Lantern one."}, {"start": 15, "end": 20, "text": "Lantern two."}]}),
        encoding="utf-8")
    with idx.write_transaction() as db:
        for seq, (start, end, text) in enumerate(((0, 4, "Lantern one."), (15, 20, "Lantern two."))):
            db.execute("INSERT INTO clips(video_id,seq,start,end,text,cue_count) VALUES(?,?,?,?,?,1)",
                       ("gone", seq, start, end, text))
    raw = idx.search_mode("lantern", mode="keyword", clips_only=True)
    assert len(raw["results"]) == 2
    clean = sponsor_reads.filter_search_results(idx, raw, "lantern")
    assert len({r["passage_id"] for r in clean["results"]}) == 2 and clean["skipped_items"] == 0
    path.write_text(json.dumps({"video_id": "gone", "transcript": []}), encoding="utf-8")
    clean = sponsor_reads.filter_search_results(idx, idx.search_mode("lantern", mode="keyword", clips_only=True),
                                                "lantern")
    assert clean["results"] == [] and clean["skipped_items"] == 1


def test_semantic_check_of_an_empty_replacement_is_counted(library):
    _, _, idx = library
    _, path = save(library, "gone")
    path.write_text(json.dumps({"video_id": "gone", "transcript": []}), encoding="utf-8")
    views = sponsor_reads.SearchViews(idx)
    assert not views.allows("gone", {"start": 0, "end": 4})
    assert not views.allows("gone", {"start": 5, "end": 9})
    result = sponsor_reads.filter_search_results(idx, {"results": [], "total": 0}, "x", views=views)
    assert result["skipped_items"] == 1
