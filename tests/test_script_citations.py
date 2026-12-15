"""Citation parsing against links and formats Uoink itself generates."""
import json
from pathlib import Path

import pytest

import capture_queue
import index
import moments
import research
import research_verify
import server
from test_research_review import add, cue, dispatch, put, study  # noqa: F401  (fixture)

VID = "talk0000001"
FREEZE = "The harbor began to freeze at noon."


def _one(text):
    data = dispatch("check", text=text)
    assert data["ok"], data
    check, = data["checks"]
    return check


@pytest.mark.parametrize("link", [
    research_verify.deep_link({"item_id": VID, "kind": "youtube"}, 130.6),
    moments.citation_link(f"https://youtube.com/watch?v={VID}", 130.6, youtube=True),
    index._entity_deep_link(VID, 130.6, platform="youtube"),
    f"https://youtu.be/{VID}?t=2m8s",
], ids=["research", "moments", "entity", "short"])
def test_uoink_playback_links_include_the_lead_in(study, link):
    put(study, VID, [cue("Welcome back.", 0, 3), cue(FREEZE, 130.6, 135)])
    assert "t=128" in link or "t=2m8s" in link
    check = _one(f'"{FREEZE}" {link}')
    assert check["status"] == "exact" and check["cited_item_id"] == VID
    assert not {"wrong_time", "wrong_source", "unsupported"} & set(check["flags"])
    assert check["cited_time_kind"] == "link" and check["cited_start"] == 128


def test_typed_time_has_no_lead_in_and_keeps_precision(study):
    put(study, VID, [cue(FREEZE, 130.6, 135)])
    early = _one(f'"{FREEZE}" [{VID} 02:08]')
    assert early["cited_time_kind"] == "typed" and "wrong_time" in early["flags"]
    exact = _one(f'"{FREEZE}" [{VID} 02:10.6]')
    assert exact["cited_start"] == 130.6 and "wrong_time" not in exact["flags"]
    assert exact["matches"][0]["time_label"] == "02:10"


def test_time_inside_a_later_cue_of_the_quote(study):
    put(study, VID, [cue("We didn’t", 9.25, 10), cue("stop, at dawn!", 10, 13)])
    check = _one(f'"We didn\'t stop at dawn" [{VID} 00:11]')
    assert check["status"] == "exact" and "wrong_time" not in check["flags"]
    past = _one(f'"We didn\'t stop at dawn" [{VID} 00:13]')
    assert "wrong_time" in past["flags"]


@pytest.mark.parametrize("tag", ["[VO]", "[B-roll]", "[Music]", "[1]", "**VO:**", "[Intro]"])
def test_stage_directions_never_become_a_source(study, tag):
    put(study, VID, [cue("We dug the canal.", 10, 14)])
    quoted = _one(f'{tag} "We dug the canal" https://youtu.be/{VID}?t=8s {tag}')
    assert quoted["cited_item_id"] == VID and quoted["status"] == "exact"
    assert not {"wrong_source", "wrong_time"} & set(quoted["flags"])
    spoken = _one(f"{tag} We dug the canal. {tag}")
    assert spoken["status"] == "exact" and spoken["cited_item_id"] is None
    assert "uncited" in spoken["flags"] and "wrong_source" not in spoken["flags"]


@pytest.mark.parametrize("label", ["Clip one", "watch", "1", "source"])
def test_markdown_label_does_not_override_the_url(study, label):
    put(study, VID, [cue("We dug the canal.", 10, 14)])
    check = _one(f'"We dug the canal" [{label}](https://www.youtube.com/watch?v={VID}&t=8s)')
    assert check["cited_item_id"] == VID and check["status"] == "exact"
    assert not {"wrong_source", "wrong_time"} & set(check["flags"])


def test_known_bare_reference_with_time_and_unknown_tag(study):
    put(study, VID, [cue("We dug the canal.", 10, 14)])
    put(study, "talk0000002", [cue("Other words.", 10, 14)])
    known = _one(f'"We dug the canal" [{VID} 00:10]')
    assert known["cited_item_id"] == VID and known["cited_start"] == 10
    assert not {"wrong_source", "wrong_time", "uncited"} & set(known["flags"])
    wrong = _one('"We dug the canal" [talk0000002 @ 00:10]')
    assert wrong["cited_item_id"] == "talk0000002" and "wrong_source" in wrong["flags"]


def test_cookbook_recap_line(study):
    put(study, VID, [cue("The harbor closed early.", 65.4, 70)])
    link = moments.citation_link(f"https://youtube.com/watch?v={VID}", 65.4, youtube=True)
    check = _one(f"The harbor closed early. [01:05](<{link}>)")
    assert check["status"] == "exact" and check["cited_item_id"] == VID
    assert not {"wrong_time", "wrong_source", "uncited"} & set(check["flags"])


def test_published_research_report_markdown(study):
    path = put(study, VID, [cue("Welcome back.", 0, 3), cue(FREEZE, 130.6, 135)])
    url = f"https://www.youtube.com/watch?v={VID}"
    study.insert_citations(VID, [{"kind": "transcript_chunk", "seq": n, "timestamp_start": a, "timestamp_end": b,
                                  "text": t, "source_url": url, "source_deep_link": f"{url}&t={int(a)}s"}
                                 for n, (t, a, b) in enumerate((("Welcome back.", 0, 3), (FREEZE, 130.6, 135)))])
    run = research.create_run(server.DATA_ROOT, {"question": "When did the harbor freeze?"})
    run["candidates"] = [{"key": "yt:" + VID, "kind": "youtube", "video_id": VID, "in_library": True}]
    research.save_run(server.DATA_ROOT, run)
    found = research.evidence(server.DATA_ROOT, {"run_id": run["run_id"], "query": "harbor freeze"}, index=study)
    assert found.get("excerpts"), found
    excerpt = next(e for e in found["excerpts"] if "freeze" in e["text"])
    report = research.publish(server.DATA_ROOT, {"run_id": run["run_id"], "title": "Ice", "summary_md": "",
        "claims": [{"id": "c1", "text": "The harbor froze at noon.", "section": "Harbor", "excerpt_refs": [
            {"excerpt_id": excerpt["excerpt_id"], "quote": FREEZE}]}]}, index=study)
    assert report["ok"], report
    markdown = Path(report["report_md_path"]).read_text(encoding="utf-8")
    assert f"v={VID}&t=128s" in markdown and "> " in markdown
    data = dispatch("check", text=markdown)
    assert data["ok"]
    quoted = [c for c in data["checks"] if c["kind"] == "quote"]
    assert [c["text"] for c in quoted] == [FREEZE]
    row, = quoted
    assert row["status"] == "exact" and row["cited_item_id"] == VID
    assert not {"wrong_time", "wrong_source", "uncited", "unsupported"} & set(row["flags"])
    assert path.exists()


def test_markdown_escapes_and_prose_clock(study):
    put(study, VID, [cue("Sales rose 2.5 percent.", 4, 8), cue("The store opens at 10:30 every day.", 9, 12)])
    data = dispatch("check", text="> Sales rose 2\\.5 percent\\.\nThe store opens at 10:30 every day.")
    rise, store = data["checks"]
    assert rise["status"] == "exact" and store["status"] == "exact"
    assert store["cited_start"] is None


def test_plain_secret_wording_is_checked_but_credentials_are_redacted(study):
    put(study, VID, [cue("Here is the secret: consistency beats talent.", 4, 8),
                     cue("A basic plan works.", 9, 12)])
    data = dispatch("check", text='"Here is the secret: consistency beats talent."\nA basic plan works.\n'
                                  "password: hunter2\nsecret: Zx9-k4Lp\nAuthorization: Bearer abcdefghijklmnop1234")
    plain, basic, *hidden = data["checks"]
    assert plain["status"] == "exact" and basic["status"] == "exact"
    assert [c["status"] for c in hidden] == ["redacted"] * 3
    assert all(c["flags"] == ["redacted"] and c["matches"] == [] for c in hidden)
    assert data["counts"]["redacted"] == 3 and data["counts"]["missing"] == 0
    assert all(s not in json.dumps(data) for s in ("hunter2", "Zx9-k4Lp", "abcdefghijklmnop1234"))


def test_transcript_source_travels_with_matches_and_evidence(study):
    put(study, VID, [cue(FREEZE, 130, 135)], transcript_source="asr")
    put(study, "talk0000002", [cue("Unrelated passage.", 1, 2)], transcript_source="<b>odd</b>")
    match, = _one(f'"{FREEZE}"')["matches"]
    assert match["transcript_source"] == "asr"
    plan = dispatch("preview", covered_ids=[], item_ids=[VID, "talk0000002"])
    done = dispatch("repair", covered_ids=[], item_ids=[VID, "talk0000002"], confirm=True,
                    preview_id=plan["preview_id"])
    assert {e["item_id"]: e["transcript_source"] for e in done["evidence"]} == {VID: "asr", "talk0000002": None}


def test_pacer_bot_check_reason_is_exposed(study, monkeypatch):
    add(study, 41)
    pacer = capture_queue.YoutubePacer(server.DATA_ROOT)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    pacer.refused("bot_check")
    view = dispatch("coverage", shelf="Talks")
    assert view["queue"][0]["reason"] == "after_bot_check" and view["pacer"]["reason"] == "after_bot_check"
    pacer.refused("bot_check")
    pacer.refused("bot_check")
    view = dispatch("coverage", shelf="Talks")
    assert view["queue"][0]["status"] == "waiting" and view["queue"][0]["reason"] == "bot_check"
    assert view["pacer"]["waiting"] is True and view["reasons"]["bot_check"] == 1


def test_caption_bot_check_code_keeps_its_reason(study):
    pid = add(study, 42)
    with study.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET last_error_code='captions_bot_check', retry_after='2099-01-01' "
                   "WHERE pending_id=?", (pid,))
    row, = dispatch("coverage", shelf="Talks")["queue"]
    assert row["status"] == "waiting" and row["reason"] == "bot_check"


def test_large_scan_reports_unchecked_instead_of_failing(study, monkeypatch):
    from uoink_core import research_review
    for n in range(6):
        put(study, f"talk{n:07d}", [cue(f"Saved line number {n}.", 1, 2)])
    size = (server.DATA_ROOT / "output" / "talk0000000.json").stat().st_size
    monkeypatch.setattr(research_review, "_SCAN_BYTES", size * 3, raising=False)
    view = dispatch("coverage")
    assert view["ok"] and view["partial"] is True
    assert view["counts"]["ready"] == 3 and view["counts"]["unchecked"] == 3
    assert view["counts"]["no_timed_text"] == 0
    assert {r["reason"] for r in view["items"] if r["status"] == "unchecked"} == {"scan_limit"}
    assert all(r["timed"] is None for r in view["items"] if r["status"] == "unchecked")
    check = dispatch("check", text='"Saved line number 5."')
    assert check["ok"] and check["partial"] is True and check["skipped"]["scan_limit"] == 3
    assert "incomplete_scan" in check["checks"][0]["flags"]


@pytest.mark.parametrize("text, hidden", [
    ("Here is the secret: consistency beats talent.", False), ("The secret: YouTube", False),
    ("the token: well-known trick", False), ("A basic plan works.", False), ("bearer of bad news", False),
    ("risk-adjusted returns and task-management", False),
    ("password: hunter2", True), ("secret: Zx9-k4Lp", True), ("secret: SuperSecretValue", True),
    ("token=abc", True), ("Authorization: Bearer abcdefghijklmnop1234", True), ("sk-abcdefgh12345678", True),
    ("cookie: sessionid=abc123", True), ('"api key": "NotForDisplay"', True),
])
def test_credential_wording(text, hidden):
    from uoink_core import script_check
    assert script_check.credential(text) is hidden


def test_older_tag_forms_and_dashboard_links(study):
    put(study, VID, [cue("We dug the canal.", 10, 14)])
    for draft in (f'"We dug the canal" [{VID} t=10]', f'"We dug the canal" [source: {VID}, 00:12]',
                  f'"We dug the canal" http://127.0.0.1:5179/#item/{VID}?t=10.5', f'"We dug the canal" #item/{VID}?t=9'):
        check = _one(draft)
        assert check["cited_item_id"] == VID and check["status"] == "exact", draft
        assert not {"wrong_time", "wrong_source", "uncited"} & set(check["flags"]), draft


@pytest.mark.parametrize("line", ["'a " * 33000, "secret: " + "a" * 99000, "[a](" * 25000, "[x " * 33000],
                         ids=["single_quotes", "weak_key", "md_links", "open_tags"])
def test_adversarial_lines_stay_fast(line):
    import time
    from uoink_core import script_check
    started = time.perf_counter()
    result = script_check.Checker(line[:99000] + "\nReal words here.", lambda text, max_len: text[:max_len]).result()
    assert result["ok"] and time.perf_counter() - started < 5
