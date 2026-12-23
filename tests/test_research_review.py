"""Offline review contracts against real migrations, sidecars and capture rows."""
import json
import socket

import pytest

import capture_queue
import index
import library_lookup
import research
import server
import uoink_agent_runtime


@pytest.fixture
def study(tmp_path, monkeypatch):
    root = tmp_path / "profile"
    output = root / "output"
    output.mkdir(parents=True)
    idx = index.Index.open(root / "index.db")
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "_get_existing_index", lambda: idx)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(library_lookup, "sidecar_roots", lambda _: [output])
    monkeypatch.setattr(uoink_agent_runtime, "helper_running", lambda _: False)
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("network"))
    yield idx
    idx.close()


def dispatch(action, **payload):
    from uoink_core.research_review import dispatch as call
    return call(action, payload)


def put(study, item, cues=None, shelf="Talks", **fields):
    path = server.DATA_ROOT / "output" / (item + ".json")
    path.write_text(json.dumps({"video_id": item, "transcript": cues, **fields}), encoding="utf-8")
    study.upsert_yoink({"video_id": item, "title": item, "slug": item, "topic": shelf,
                        "source_type": "video", "platform": "youtube", "yoinked_at": "2026-01-01",
                        "sidecar_path": str(path), "corpus_path": str(path.with_suffix(".md")),
                        "metadata_json": '{"has_transcript_words":true}'}, content="never match corpus words")
    return path


def cue(text, start=5, end=8, **extra):
    return dict(text=text, start=start, end=end, **extra)


def test_digest_is_distinct_from_readiness(study):
    put(study, "one", [cue("Thick ice")])
    put(study, "two", [cue("Red sky")], shelf="Other")
    put(study, "empty", [])
    with study.write_transaction() as db:
        study.add_capture_shelves(db, "one", ["Other"])
    plain = dispatch("coverage", shelf="all")
    assert plain["counts"]["ready"] == 2 and plain["counts"]["omitted"] == 0
    review = dispatch("coverage", shelves=["other", "Talks"], covered_ids="one, one\nempty\nabsent")
    assert review["total"] == 3 and review["outside"] == 1
    assert review["counts"]["represented"] == 2 and review["counts"]["no_timed_text"] == 1
    assert {r["item_id"]: r["status"] for r in review["items"]} == {
        "one": "represented", "two": "omitted", "empty": "no_timed_text"}
    assert dispatch("coverage", shelf="Other", covered_ids=[])["counts"]["omitted"] == 2
    assert dispatch("coverage", shelf="Missing")["total"] == 0


def test_a_video_id_that_resembles_a_key_is_still_counted(study):
    put(study, "sk-Ab3dEf9h", [cue("Thick ice")])
    put(study, "two", [cue("Red sky")])
    assert dispatch("coverage")["total"] == 2
    review = dispatch("coverage", covered_ids="sk-Ab3dEf9h")
    assert review["counts"]["represented"] == 1 and review["outside"] == 0
    assert not dispatch("coverage", covered_ids="sk-Ab3dEf9hAb3dEf9hAb3dEf9h")["ok"]


def test_run_uses_receipts_not_candidates_or_dropped_claims(study):
    run = research.create_run(server.DATA_ROOT, {"question": "What did the team record?"})
    for item in ("a", "b", "c", "d", "e"):
        put(study, item, [cue("An exact passage from the library.")])
        run["candidates"].append({"key": "lib:" + item, "in_library": True})
        if item != "e":
            run["captures"]["lib:" + item] = {"video_id": item}
    run["excerpts"] = {i: {"item_id": i} for i in "abc"}
    research.save_run(server.DATA_ROOT, run)
    scope = {"run_id": run["run_id"]}
    assert dispatch("coverage", **scope)["counts"]["represented"] == 3
    ledger = {"display": {"claims": [{"receipts": [{"item_id": "a"}, {"item_id": "b", "counter": True}]}],
                          "sources": [{"item_id": "e"}]}, "dropped": [{"item_id": "c"}]}
    path = research._report_path(server.DATA_ROOT, run["run_id"], "verification.json")
    path.write_text(json.dumps(ledger), encoding="utf-8")
    result = dispatch("coverage", **scope)
    assert result["basis"] == "report"
    assert {r["item_id"]: r["status"] for r in result["items"]} == {
        "a": "represented", "b": "represented", "c": "unused", "d": "omitted", "e": "unchosen"}
    selection = dict(scope, item_ids=["a", "c", "c", "e"])
    plan = dispatch("preview", **selection)
    assert plan["evidence_count"] == 1 and len(plan["skipped"]) == 2
    done = dispatch("repair", **selection, confirm=True, preview_id=plan["preview_id"])
    assert done["evidence"][0]["item_id"] == "c" and done["evidence"][0]["start"] == 5
    assert json.loads(path.read_text(encoding="utf-8")) == ledger
    assert research.load_run(server.DATA_ROOT, run["run_id"]) == run


def add(study, num, code=None, **extra):
    url = f"https://youtu.be/talk{num:07d}"
    row = capture_queue.add(server, [url], "Talks", "light", "normal")["results"][0]
    pid = row["pending_id"]
    if code:
        with study.write_transaction() as db:
            db.execute("UPDATE pending_yoinks SET status='failed', last_error_code=?, attempt_count=5,"
                       "last_error='https://test.invalid/?token=do-not-leak',result_json=? WHERE pending_id=?",
                       (code, json.dumps(extra), pid))
    return pid


def test_recheck_queue_and_explicit_retry(study):
    good = add(study, 1, "gave_up", code_from_worker="network")
    bad = add(study, 2, "blocked")
    active = add(study, 3)
    owned = add(study, 4, "network")
    with study.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET session_id='owned' WHERE pending_id=?", (owned,))
        db.execute("UPDATE pending_yoinks SET retry_after='2099-01-01' WHERE pending_id=?", (active,))
    capture_queue.control(study, "pause")
    snapshot = dispatch("coverage", shelf="Talks")
    assert "do-not-leak" not in json.dumps(snapshot)
    assert snapshot["counts"]["failed"] == 3 and snapshot["counts"]["waiting"] == 1
    assert snapshot["counts"]["retryable"] == 1
    selection = dict(shelf="Talks", pending_ids=[good, good, bad, active, owned])
    plan = dispatch("preview", **selection)
    assert plan["retry_count"] == 1 and len(plan["skipped"]) == 3
    assert not dispatch("repair", **selection, preview_id=plan["preview_id"], confirm=1)["ok"]
    assert study.pending_status(good) == "failed"
    result = dispatch("repair", **selection, preview_id=plan["preview_id"], confirm=True)
    assert result["retried"] == [good] and study.get_pending(good)["attempt_count"] == 0
    assert study.pending_status(bad) == study.pending_status(owned) == "failed"
    assert study.next_pending("9999") is None
    assert study.cancel_pending(good)
    repeated = dispatch("repair", **selection, preview_id=plan["preview_id"], confirm=True)
    assert repeated["code"] == "stale_preview" and study.pending_status(good) == "cancelled"


def test_no_retry_when_already_saved_or_now_out_of_scope(study):
    pid = add(study, 5, "network")
    plan = dispatch("preview", pending_ids=[pid], shelf="Talks")
    put(study, "talk0000005", [cue("Saved since preview")], shelf="Elsewhere")
    result = dispatch("repair", pending_ids=[pid], shelf="Talks", confirm=True, preview_id=plan["preview_id"])
    assert result["code"] == "stale_preview" and study.pending_status(pid) == "failed"
    assert dispatch("coverage", shelf="Talks")["counts"]["retryable"] == 0
    assert dispatch("preview", pending_ids=[pid], shelf="Other")["retry_count"] == 0


@pytest.mark.parametrize("payload", [
    {"run_id": "../path"}, {"shelves": []}, {"covered_ids": ["../secret"]},
    {"covered_ids": ["abc"] * 10001}, {"covered_ids": True}, {"path": "unauthorized"},
    {"videos_only": "yes"}, {"shelf": "../secret"}, {"shelf": "Talks", "shelves": ["Other"]},
])
def test_reject_bad_scope_without_echo(study, payload):
    result = dispatch("coverage", **payload)
    assert not result["ok"] and "secret" not in json.dumps(result)


def test_sidecar_binding_and_changed_selection(study, tmp_path):
    path = put(study, "one", [cue("First passage")])
    outside = tmp_path / "outside.json"
    outside.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    plan = dispatch("preview", covered_ids=[], item_ids=["one"])
    with study.write_transaction() as db:
        db.execute("UPDATE yoinks SET sidecar_path=?", (str(outside),))
    result = dispatch("repair", covered_ids=[], item_ids=["one"], confirm=True, preview_id=plan["preview_id"])
    assert result["code"] == "stale_preview"
    assert dispatch("coverage")["counts"]["no_timed_text"] == 1
    assert dispatch("check", text='"First passage"')["counts"]["missing"] == 1


def test_large_scope_counts_and_finds_last(study):
    for number in range(821):
        put(study, f"talk{number:07d}", [cue(f"Saved from the last island {number}.")])
    result = dispatch("coverage", covered_ids=[f"talk{n:07d}" for n in range(820)])
    assert result["total"] == 821 and result["counts"]["omitted"] == 1
    assert dispatch("check", text='"Saved from the last island 820."')["counts"]["exact"] == 1


def test_actual_publish_and_old_index_only_data(study):
    item = "talk0000003"
    path = put(study, item)
    path.write_text(json.dumps({"title": "Test", "transcript_source": "captions"}), encoding="utf-8")
    url = f"https://www.youtube.com/watch?v={item}"
    words = "The last sail reached the western harbor."
    study.insert_citations(item, [{"kind": "transcript_chunk", "seq": 0, "timestamp_start": 12,
                                  "timestamp_end": 19, "text": words, "source_url": url,
                                  "source_deep_link": url + "&t=12s"}])
    run = research.create_run(server.DATA_ROOT, {"question": "What reached the harbor?"})
    run["candidates"] = [{"key": "yt:" + item, "kind": "youtube", "video_id": item, "in_library": True}]
    research.save_run(server.DATA_ROOT, run)
    excerpt, = research.evidence(server.DATA_ROOT, {"run_id": run["run_id"], "query": "harbor"},
                                 index=study)["excerpts"]
    report = research.publish(server.DATA_ROOT, {"run_id": run["run_id"], "title": "The harbor", "summary_md": "",
        "claims": [{"id": "c1", "text": words, "section": "Harbor", "excerpt_refs": [
            {"excerpt_id": excerpt["excerpt_id"], "quote": words}]}]}, index=study)
    assert report["ok"]
    result = dispatch("coverage", run_id=run["run_id"])
    assert result["basis"] == "report" and result["counts"]["represented"] == 1
    assert result["counts"]["timed"] == 1
    assert dispatch("check", text=words)["counts"]["exact"] == 1
    path.write_text('{"transcript":[]}', encoding="utf-8")
    assert dispatch("check", text=words)["counts"]["missing"] == 1


def test_queue_deduplicates_and_preserves_pacer(study, monkeypatch):
    first = add(study, 12, "gave_up")
    other = add(study, 12)
    pacer = capture_queue.YoutubePacer(server.DATA_ROOT)
    pacer.refused("bot_check")
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    before = pacer.status()["next_allowed_at"]
    view = dispatch("coverage", shelf="Talks")
    assert view["counts"]["waiting"] == 1 and view["counts"]["retryable"] == 0
    assert dispatch("preview", pending_ids=[first])["retry_count"] == 0
    assert study.cancel_pending(other)
    assert dispatch("preview", pending_ids=[first])["retry_count"] == 0
    assert pacer.status()["next_allowed_at"] == before


def test_permanent_error_and_private_url_are_never_retried(study):
    a = add(study, 23, "network", retryable=False)
    b = add(study, 24, "network")
    with study.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET url=url || '&token=sensitive' WHERE pending_id=?", (b,))
    assert dispatch("preview", pending_ids=[a, b])["retry_count"] == 0


def test_evidence_finds_question_terms_and_rechecks_passage(study):
    run = research.create_run(server.DATA_ROOT, {"question": "Why did the harbor freeze?"})
    run["captures"] = {"lib:boat": {"video_id": "boat"}}
    research.save_run(server.DATA_ROOT, run)
    path = put(study, "boat", [cue("Welcome back."), cue("The harbor began to freeze at noon.", 130, 135)])
    selection = {"run_id": run["run_id"], "item_ids": ["boat"]}
    plan = dispatch("preview", **selection)
    result = dispatch("repair", **selection, confirm=True, preview_id=plan["preview_id"])
    assert result["evidence"][0]["start"] == 130
    path.write_text(json.dumps({"transcript": [cue("Welcome back."), cue("The harbor froze.", 130, 135)]}),
                    encoding="utf-8")
    assert dispatch("repair", **selection, confirm=True, preview_id=plan["preview_id"])["code"] == "stale_preview"


def test_no_processing_inferred_from_just_a_shortlist(study):
    put(study, "one", [cue("Clouds over the island.")])
    run = research.create_run(server.DATA_ROOT, {"question": "What was the weather?"})
    run["candidates"] = [{"key": "lib:one", "in_library": True}]
    research.save_run(server.DATA_ROOT, run)
    row, = dispatch("coverage", run_id=run["run_id"])["items"]
    assert row["status"] == "unchosen" and row["action"] is None


def test_shelves_and_titles_cannot_return_credentials(study):
    put(study, "one", [cue("Marginal evidence.")], shelf="token=SecretShelf")
    with study.write_transaction() as db:
        db.execute("UPDATE yoinks SET title='secret=SecretTitle'")
    result = dispatch("coverage")
    assert result["total"] == 1
    assert "SecretShelf" not in json.dumps(result) and "SecretTitle" not in json.dumps(result)


def test_run_owned_failure_keeps_its_owner(study):
    pid = add(study, 73, "network")
    run = research.create_run(server.DATA_ROOT, {"question": "What is a frost line?"})
    run["captures"] = {"yt:talk0000073": {"video_id": "talk0000073", "pending_id": pid}}
    research.save_run(server.DATA_ROOT, run)
    assert dispatch("preview", run_id=run["run_id"], pending_ids=[pid])["retry_count"] == 0
    assert dispatch("preview", pending_ids=[pid])["retry_count"] == 0


def test_run_cannot_retry_unrelated_unselected_saves(study):
    pid = add(study, 47, "network")
    run = research.create_run(server.DATA_ROOT, {"question": "When did the harbor freeze?"})
    plan = dispatch("preview", run_id=run["run_id"], pending_ids=[pid])
    assert plan["retry_count"] == 0 and plan["skipped"][0]["reason"] == "unchosen"
    assert dispatch("preview", pending_ids=[pid])["retry_count"] == 1


def test_retry_cannot_reopen_failed_nonrecoverable_receipt(study):
    pid = add(study, 33, "gave_up")
    with study.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET result_json=? WHERE pending_id=?", ('{"code":"blocked"}', pid))
    assert dispatch("preview", pending_ids=[pid])["retry_count"] == 0


def test_generic_passage_prefers_discussion_but_keeps_requested_disclosure(study):
    announcement = "This video is sponsored by Sample Voucher for the upcoming summer season."
    saved = put(study, "light", [cue("A lighthouse blinks."), cue(announcement, 15, 20)])
    original = saved.read_bytes()

    def selection(**basis):
        params = dict(item_ids=["light"], **basis)
        plan = dispatch("preview", **params)
        result = dispatch("repair", **params, preview_id=plan["preview_id"], confirm=True)
        assert result["retried"] == []
        return result["evidence"][0]

    sample = selection(covered_ids=[])
    assert (sample["text"], sample["start"], sample["selection"]) == ("A lighthouse blinks.", 5, "sample")
    run = research.create_run(server.DATA_ROOT, {"question": "Which video is sponsored by Sample Voucher?"})
    run["captures"] = {"lib:light": {"video_id": "light"}}
    research.save_run(server.DATA_ROOT, run)
    requested = selection(run_id=run["run_id"])
    assert (requested["text"], requested["start"], requested["selection"]) == (announcement, 15, "question_terms")
    assert saved.read_bytes() == original
