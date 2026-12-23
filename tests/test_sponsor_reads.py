"""Sponsor filters run against a real migrated fixture library, offline."""
import json

import pytest

import index
import library_pack
from test_shelf_audit import library, save


@pytest.fixture
def media(library):
    root, _, idx = library
    corpus, path = save(library, "abcdefghijk")
    data = {
        "source_chapters": [
            {"start_time": 0, "end_time": 4, "title": "How to find sponsors"},
            {"start_time": 4, "end_time": 10, "title": "Sponsor: Bellflower"},
            {"start_time": 10, "end_time": 20, "title": "Ad targeting explained"},
        ],
        "transcript": [
            [0, 4, "Our first garden."],
            {"start": 4, "end": 7, "text": "Bellflower coupon."},
            {"start": 7, "end": 10, "text": "Secretword near garden."},
            {"start": 10, "end": 12, "text": "Garden after rain."},
            {"start": 12, "end": 15, "text": "This episode is sponsored by Iris."},
            {"start": 15, "end": 20, "text": "Last garden."},
            {"start": 19, "end": 20, "text": "Thanks to our sponsor Heldword", "held_line": 1},
        ],
        "held_transcript_lines": [{"segment": {"start": 2, "end": 3, "text": "Hiddenword"}}],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    text = "Garden Bellflower coupon. Secretword near garden. Garden after rain. Last garden."
    corpus.write_text(text, encoding="utf-8")
    idx.upsert_yoink(idx.get_yoink("abcdefghijk"), content=text)
    return root, idx, path


def action(idx, op, **kwargs):
    from uoink_core.sponsor_reads import dispatch
    return dispatch(op, {"item_id": "abcdefghijk", **kwargs}, idx=idx)


def test_persistent_ranges_count_union_and_delete(media):
    root, idx, path = media
    original = path.read_bytes()
    assert action(idx, "add", start=9.25, end=12, label="Read")["ok"]
    assert action(idx, "add", start=9.25, end=12, label="Read")["ok"]
    with index.Index.open(root / "index.db") as reopened:
        tags = action(reopened, "list")
        assert [r["source"] for r in tags["ranges"]] == ["chapter", "manual"]
        assert tags["excluded_seconds"] == 8 and tags["excluded_cues"] == 3
        assert tags["cue_count"] == 3 and tags["word_count"] == 11
        assert action(reopened, "count")["cue_count"] == 6
        assert action(reopened, "count", skip_sponsors=True)["cue_count"] == 3
        assert action(reopened, "delete", start=9.25, end=12)["excluded_seconds"] == 6
        assert not action(reopened, "delete", start=4, end=10)["ok"]
    assert path.read_bytes() == original


def test_precision_disclosures_and_held_text(media):
    from uoink_core.sponsor_reads import filtered_transcript
    _, idx, _ = media
    result = action(idx, "suggest")
    assert [r["label"] for r in result["ranges"]] == ["Sponsor: Bellflower"]
    assert [(s["start"], s["end"], s["source"]) for s in result["suggestions"]] == [(12, 15, "disclosure")]
    filtered = filtered_transcript(idx, "abcdefghijk", skip_sponsors=True)
    assert [c["start"] for c in filtered["cues"]] == [0, 10, 12, 15]
    assert filtered["excluded_cues"] == 2
    assert "Heldword" not in str((filtered, result)) and "Hiddenword" not in str((filtered, result))
    assert action(idx, "add", start=12, end=15)["excluded_cues"] == 3
    assert not action(idx, "suggest")["suggestions"]


@pytest.mark.parametrize("start,end", [
    (-1, 1), (True, 10), (1, False), ("1", 2), (1, None), (5, 4), (2, 2),
    (1, float("inf")), (float("nan"), 1), (1, 21), (1, 10**400), (1, 1.00001),
])
def test_invalid_ranges_do_not_write(media, start, end):
    _, idx, _ = media
    result = action(idx, "add", start=start, end=end)
    assert result["ok"] is False and result["code"] and result["error"]
    assert len(action(idx, "list")["ranges"]) == 1


def test_a_timed_line_past_the_stated_length_can_be_tagged(media):
    # Ads inserted into a podcast download make it longer than the feed says.
    _, idx, path = media
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(dict(data, duration_seconds=11)), encoding="utf-8")
    ad = action(idx, "suggest")["suggestions"][0]
    assert (ad["start"], ad["end"]) == (12, 15)
    assert action(idx, "add", start=12, end=15)["excluded_cues"] == 3
    assert action(idx, "add", start=15, end=20.5)["code"] == "invalid_range"
    path.write_text(json.dumps(dict(data, duration_seconds=30)), encoding="utf-8")
    assert action(idx, "add", start=20, end=30)["ok"]
    assert action(idx, "add", start=20, end=30.1)["code"] == "invalid_range"


def test_bad_input_and_missing_or_deleted_item(media):
    _, idx, _ = media
    for kwargs in ({"label": "x"*121}, {"label": "\x00"}, {"item_id": "../outside"},
                   {"item_id": "unknown"}, {"video_id": "another"}):
        assert not action(idx, "add", start=1, end=2, **kwargs)["ok"]
    assert not action(idx, "count", skip_sponsors="false")["ok"]
    with idx.write_transaction() as db:
        db.execute("UPDATE yoinks SET deleted_at='2026-12-02'")
    assert not action(idx, "add", start=1, end=2)["ok"]


@pytest.mark.parametrize("mode", ["outside", "hardlink", "size", "malformed"])
def test_unreadable_source_never_falls_back_to_stale_text(media, tmp_path, monkeypatch, mode):
    from uoink_core import sponsor_reads
    _, idx, path = media
    if mode == "outside":
        outside = tmp_path / "private.json"
        outside.write_bytes(path.read_bytes())
        with idx.write_transaction() as db:
            db.execute("UPDATE yoinks SET sidecar_path=?", (str(outside),))
    elif mode == "hardlink":
        (tmp_path / "link.json").hardlink_to(path)
    elif mode == "size":
        monkeypatch.setattr(sponsor_reads, "MAX_BYTES", 10)
    else:
        path.write_text("[[]]", encoding="utf-8")
    assert not action(idx, "suggest")["ok"]
    result = sponsor_reads.filter_search_results(idx, idx.search_mode("garden", mode="keyword"), "garden")
    assert not result["results"] and result["skipped_items"] == 1


@pytest.mark.parametrize("options", [{}, {"flat": True}, {"batches": True}])
def test_pack_filters_body_cues_and_batch_index(media, tmp_path, options):
    _, idx, path = media
    original = path.read_bytes()
    assert action(idx, "add", start=11, end=12)["ok"]
    raw = tmp_path / "raw"
    assert library_pack.pack_library(shelf="Research", output=raw, cues=True)["cue_count"] == 6
    assert "Secretword" in (raw / "cues.jsonl").read_text(encoding="utf-8")
    output = tmp_path / "clean"
    result = library_pack.pack_library(shelf="Research", output=output, cues=True, skip_sponsors=True, **options)
    assert result["ok"] and result["excluded_cues"] == 3 and result["excluded_seconds"] == 7
    assert result["cue_count"] == 3 and result["items"][0]["excluded_cues"] == 3
    all_text = "".join(p.read_text(encoding="utf-8") for p in output.rglob("*") if p.is_file())
    for excluded in ("Secretword", "Bellflower", "Garden after rain", "Heldword", "Hiddenword"):
        assert excluded not in all_text
    cues = [json.loads(line) for line in next(output.rglob("cues.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [c["key"] for c in cues] == ["cue:abcdefghijk:0", "cue:abcdefghijk:4", "cue:abcdefghijk:5"]
    assert cues[-1]["start"] == 15 and "t=15" in cues[-1]["deep_link"]
    assert original == path.read_bytes()


def test_search_rechecks_clean_cues_replaces_context_and_preserves_coordinates(media):
    from uoink_core.sponsor_reads import filter_search_results
    _, idx, _ = media
    raw = idx.search_mode("secretword", mode="keyword")
    assert raw["total"] == 1
    clean = filter_search_results(idx, raw, "secretword")
    assert clean["results"] == [] and clean["total"] == 0 and clean["excluded_cues"] == 2
    raw = idx.search_mode("garden", mode="keyword")
    raw["results"][0].update(context=["Secretword"], citations=[{"text": "Secretword"}])
    clean = filter_search_results(idx, raw, "garden")
    assert "Secretword" not in str(clean) and "Secretword" in str(raw)
    assert clean["results"][0]["passage"]["text"] == "Our first garden."
    assert clean["results"][0]["timestamp_seconds"] == 0
    assert clean["results"][0]["passage_verified"]
    assert not filter_search_results(idx, raw, "garden secretword", match="strict")["results"]
    assert not filter_search_results(idx, raw, "garden garden", match="exact")["results"]


def test_pack_chapter_tags_without_manual_edits(media, tmp_path):
    output = tmp_path / "chapters"
    result = library_pack.pack_library(shelf="Research", output=output, skip_sponsors=True)
    assert result["excluded_cues"] == 2 and result["excluded_seconds"] == 6
    assert "Secretword" not in next(output.glob("part-*.md")).read_text(encoding="utf-8")


def test_migration_from_populated_44(tmp_path, monkeypatch):
    discover = index._discover_migrations
    path = tmp_path / "index.db"
    with monkeypatch.context() as m:
        m.setattr(index, "_discover_migrations", lambda: [r for r in discover() if r[0] <= 44])
        with index.Index.open(path) as idx:
            assert idx.schema_version() == 44
            save((tmp_path, tmp_path, idx), "older")
    with index.Index.open(path) as idx, idx.write_transaction() as db:
        assert idx.schema_version() >= 45
        db.execute("INSERT INTO sponsor_reads(video_id,start_ms,end_ms,label) "
                   "VALUES ('older', 0, 1000, 'Test')")
        assert db.execute("SELECT kind FROM sponsor_reads WHERE video_id='older'").fetchone()[0] == "manual"
        db.execute("DELETE FROM yoinks WHERE video_id='older'")
        assert db.execute("SELECT COUNT(*) FROM sponsor_reads").fetchone()[0] == 0
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_semantic_selects_clean_runner_up_before_limit(media, tiny_files):
    from test_local_search import FakeModel, install, ready
    from uoink_core.local_search import LocalSearch
    root, idx, _ = media
    idx.insert_citations("abcdefghijk", [
        {"kind": "transcript_chunk", "seq": 0, "timestamp_start": 4, "timestamp_end": 7,
         "text": "Mars Bellflower coupon."},
        {"kind": "transcript_chunk", "seq": 1, "timestamp_start": 15, "timestamp_end": 20,
         "text": "Last garden."},
    ])
    with idx.write_transaction() as db:
        db.execute("DELETE FROM clips")
    engine = LocalSearch(root, idx, model_factory=FakeModel)
    install(engine.manager, tiny_files)
    try:
        ready(engine)
        assert engine.embedding_search("mars", limit=1)[0].timestamp_seconds == 4
        assert engine.embedding_search("mars", limit=1, skip_sponsors=True)[0].timestamp_seconds == 15
    finally:
        engine.close()


@pytest.fixture
def tiny_files(monkeypatch):
    import hashlib
    from uoink_core import local_search
    data = b"Offline test"
    monkeypatch.setattr(local_search, "MODEL_FILES", (("fake", len(data), hashlib.sha256(data).hexdigest()),))
    return data


def test_real_episode_and_clip_citations_keep_original_time(tmp_path):
    import podcasts
    from test_podcast_corpus_bridge import _seed_episode
    from uoink_core.sponsor_reads import filter_search_results, filtered_transcript
    idx, episode, _, _ = _seed_episode(tmp_path)
    with idx:
        item_id = podcasts.episode_to_corpus(idx, episode, data_root=tmp_path)["video_id"]
        assert action(idx, "add", item_id=item_id, start=0, end=4.5)["ok"]
        clean = filtered_transcript(idx, item_id, skip_sponsors=True)
        assert clean["cues"][0]["start"] == 64.2 and clean["word_count"] == 3
        for term, count in (("opening", 0), ("durable", 1)):
            raw = idx.search_mode(term, mode="keyword", clips_only=True)
            assert raw["results"]
            result = filter_search_results(idx, raw, term)
            assert result["total"] == count
            assert "grounded opening" not in str(result)
        assert result["results"][0]["start"] == 64.2
        assert result["results"][0]["passage_id"] == f"cue:{item_id}:1"


def test_empty_replacement_cannot_restore_old_index_text(media):
    from uoink_core.sponsor_reads import filter_search_results
    _, idx, path = media
    path.write_text('{"transcript":[]}', encoding="utf-8")
    raw = idx.search_mode("secretword", mode="keyword")
    assert raw["results"]
    assert not filter_search_results(idx, raw, "secretword")["results"]


def test_editorial_chapter_names_and_invalid_times_are_not_ads(media):
    _, idx, path = media
    data = json.loads(path.read_text(encoding="utf-8"))
    data["source_chapters"] = [
        {"start_time": 0, "end_time": 4, "title": "Ad-free subscriptions"},
        {"start_time": 4, "end_time": 6, "title": "How sponsorships work"},
        {"start_time": 6, "end_time": 7, "title": "Sponsor negotiations"},
        {"start_time": 7, "end_time": 4, "title": "Advertisement"},
        {"start_time": False, "end_time": 5, "title": "Ad"},
        {"start_time": 12, "end_time": 15, "title": "Sponsored by Iris"},
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert [r["start"] for r in action(idx, "list")["ranges"]] == [12]


def test_range_cap_and_boundary_cues(media, monkeypatch):
    from uoink_core import sponsor_reads
    _, idx, _ = media
    monkeypatch.setattr(sponsor_reads, "MAX_RANGES", 1)
    assert action(idx, "add", start=3, end=4)["ok"]
    assert action(idx, "add", start=3, end=4)["ok"]
    assert action(idx, "add", start=4, end=5)["code"] == "range_limit"
    assert len(action(idx, "list")["ranges"]) == 2
    cues = [{"start": t, "end": t, "text": "one"} for t in (2, 3, 4)]
    report = sponsor_reads.filter_cues(cues, [{"start": 3, "end": 4}])
    assert report["cues"] == [cues[0], cues[2]]


def test_all_sponsor_pack_has_counts_and_no_fallback(media, tmp_path):
    _, idx, _ = media
    assert action(idx, "add", start=0, end=20)["ok"]
    output = tmp_path / "empty"
    result = library_pack.pack_library(shelf="Research", output=output, batches=True, skip_sponsors=True)
    assert result["code"] == "no_text" and result["excluded_seconds"] == 20
    assert result["excluded_cues"] == 6 and not output.exists()


def test_pack_rejects_wrong_item_and_excessive_cues(media, tmp_path, monkeypatch):
    from uoink_core import sponsor_reads
    _, idx, path = media
    data = json.loads(path.read_text(encoding="utf-8"))
    for case in ("mismatch", "size"):
        if case == "mismatch":
            data["video_id"] = "different"
        else:
            data.pop("video_id")
            monkeypatch.setattr(sponsor_reads, "MAX_CUES", 1)
        path.write_text(json.dumps(data), encoding="utf-8")
        assert not action(idx, "list")["ok"]
        result = library_pack.pack_library(shelf="Research", output=tmp_path / case, skip_sponsors=True)
        assert not result["ok"] and not (tmp_path / case).exists()


def test_chapter_only_pack_before_first_helper_upgrade(library, monkeypatch, tmp_path):
    import library_lookup
    root, output, idx = library
    idx.close()
    legacy = root / "legacy"
    legacy.mkdir()
    discover = index._discover_migrations
    with monkeypatch.context() as m:
        m.setattr(index, "_discover_migrations", lambda: [r for r in discover() if r[0] <= 44])
        with index.Index.open(legacy / "index.db") as old:
            _, path = save((legacy, output, old), "old")
            path.write_text(json.dumps({
                "source_chapters": [{"title": "Ad break", "start_time": 0, "end_time": 5}],
                "transcript": [[0, 5, "Hidden"], [5, 10, "Keep me."]],
            }), encoding="utf-8")
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: legacy)
    before = (legacy / "index.db").read_bytes()
    result = library_pack.pack_library(shelf="Research", output=tmp_path / "oldpack", skip_sponsors=True)
    assert result["ok"] and result["excluded_cues"] == 1
    assert before == (legacy / "index.db").read_bytes()


def test_workbench_and_invalid_fields(media):
    from types import SimpleNamespace
    from uoink_core import workbench
    _, idx, _ = media
    body = {"group": "sponsors", "action": "add", "params": {"video_id": "abcdefghijk", "start": 1, "end": 4}}
    backend = SimpleNamespace(_get_index=lambda: idx)
    status, result = workbench.dispatch(backend, body)
    assert status == 200 and result["excluded_seconds"] == 9
    body["params"]["path"] = "ignored.json"
    assert workbench.dispatch(backend, body)[0] == 400


def test_semantic_rejects_clip_crossing_hidden_lines(media):
    from uoink_core.sponsor_reads import semantic_filter
    _, idx, _ = media
    allowed = semantic_filter(idx)
    assert not allowed("abcdefghijk", {"start": 0, "end": 4})
    assert allowed("abcdefghijk", {"start": 10, "end": 12})
    assert not allowed("abcdefghijk", {"start": 0, "end": 15})
    assert not allowed("abcdefghijk", {"kind": "text"})
