"""Local study commands operate on the same evidence as the dashboard."""
import io
import json

import notes
import pytest

import server
import uoink_cli as cli
from tests.test_connected_library import VIDEO, capture, machines
from tests.test_connected_transport import A, B, linked
from tests.test_sponsor_reads import media, library


@pytest.fixture
def saved(machines, monkeypatch):
    a, b = machines
    capture(a)
    import library_lookup
    monkeypatch.setattr(server, "DATA_ROOT", a.root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", a.root / "output")
    monkeypatch.setattr(server, "_get_index", lambda: a.idx)
    monkeypatch.setattr(server, "_get_existing_index", lambda: a.idx)
    monkeypatch.setattr(library_lookup, "sidecar_roots", lambda root: [a.root / "output"])
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda default: a.root)
    return a


def test_coverage_files_preview_and_recheck_do_not_spend_attempts(saved, capsys, tmp_path):
    digest = tmp_path / "ids.txt"
    digest.write_text("abcdef12345\n", encoding="utf-8")
    base = ["coverage","--shelf","Water","--covered-by",str(digest)]
    assert cli.main(base) == 3
    check = json.loads(capsys.readouterr().out)
    assert check["outside"] == 1 and check["counts"]["omitted"] == 1
    choice = [*base, "--include", VIDEO]
    assert cli.main(choice) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["evidence_count"] == 1 and "evidence" not in preview
    assert cli.main([*choice,"--confirm", preview["preview_id"]]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["evidence"][0]["item_id"] == VIDEO and not result["retried"]
    digest.write_text(VIDEO+"\n",encoding="utf-8")
    assert cli.main([*choice,"--confirm", preview["preview_id"]]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "stale_preview"
    assert cli.main([*base,"--text"]) == 0
    assert "1 represented" in capsys.readouterr().out


def test_check_a_piped_script_and_saved_note(saved, monkeypatch, capsys):
    draft = '“The river passed the old lighthouse.” [1:29]'
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(draft))
    assert cli.main(["verify-script","-","--shelf","Water"]) == 3
    answer = json.loads(capsys.readouterr().out)
    assert answer["counts"]["wrong_time"] == 1 and answer["checks"][0]["matches"][0]["item_id"] == VIDEO
    note_id = notes.persist_note(saved.idx,notes.build_note(draft),data_root=server.DESKTOP_ROOT)
    assert cli.main(["verify-script","--note",note_id,"--text"]) == 3
    output = capsys.readouterr().out
    assert "0:34" in output and "wrong time" in output and "river" in output
    assert cli.main(["verify-script","--note",VIDEO]) == 1
    assert "lighthouse" not in capsys.readouterr().out


def test_channel_cli_never_refreshes_on_report(saved, capsys, monkeypatch):
    assert cli.main(["channels","snapshot","--shelf","Water"]) == 0
    assert json.loads(capsys.readouterr().out)["lookups"] == 0
    assert cli.main(["channels","report","--text"]) == 0
    assert "On the water" in capsys.readouterr().out
    assert cli.main(["channels","timeline","--video",VIDEO]) == 0
    timeline = json.loads(capsys.readouterr().out)
    assert timeline["video_id"] == VIDEO
    assert timeline["observations"][0]["observed_at"].startswith("2026-11-12T03:00:00")
    assert cli.main(["channels","report","--thumbnails"]) == 2
    assert cli.main(["channels","timeline"]) == 2


def test_connected_reads_survive_peer_shutdown(saved, machines, linked, capsys):
    first, other, _ = linked
    remote = "xyz01234567"
    capture(machines[1], remote, words="The full tide is at noon.",shelf="Coast")
    link = first.manage("invite", {"kind":"computer"})["link"]
    other.manage("join",{"confirm":True, "link":link})
    other.sync()
    first.sync()
    other.close()
    assert cli.main(["search","noon","--connected"]) == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply["connected"] and reply["items"][0]["item_id"] == remote
    assert cli.main(["get",remote,"--connected","--text"]) == 0
    assert "The full tide" in capsys.readouterr().out
    link = "https://youtu.be/" + remote
    assert cli.main(["has", link,"--connected","--strict"]) == 0
    match = json.loads(capsys.readouterr().out)["results"][0]
    assert match["items"][0]["item_id"] == remote and match["items"][0]["shelves"] == ["Coast"]
    assert cli.main(["has",link]) == 3
    capsys.readouterr()
    assert cli.main(["check",link,"--max","0","--connected"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["results"][0]["saved"] and status["summary"]["youtube_lookups"] == 0
    first.manage("disable",{"confirm":True})
    assert cli.main(["search","noon","--connected"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "disabled"


def test_sponsor_cli_filters_before_paging_and_exports(media, monkeypatch, tmp_path, capsys):
    root, idx, path = media
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", path.parent.parent)
    source = path.read_bytes()
    assert cli.main(["sponsors","add",VIDEO,"--start","12","--end","15"]) == 0
    assert json.loads(capsys.readouterr().out)["excluded_cues"] == 3
    assert cli.main(["cues",VIDEO,"--limit","2","--skip-sponsors"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert [c["start"] for c in data["cues"]] == [0,10]
    assert data["page"]["total"] == 3
    assert data["held_count"] == 1 and "incomplete" in data["review_note"]
    assert cli.main(["cues",VIDEO,"--include-held"]) == 1
    assert "Hiddenword" not in capsys.readouterr().out
    assert cli.main(["sponsors","count",VIDEO,"--skip-sponsors","--text"]) == 0
    assert "3 timed lines" in capsys.readouterr().out
    out = tmp_path / "pack"
    shelf = idx.get_yoink(VIDEO)["topic"]
    assert cli.main(["pack","--shelf",shelf,"--output",str(out),"--cues","--skip-sponsors"]) == 0
    content = (out / "cues.jsonl").read_text(encoding="utf-8")
    assert "Garden after rain" in content and "Iris" not in content and "Bellflower" not in content
    assert path.read_bytes() == source
    assert cli.main(["sponsors","delete",VIDEO,"--start","12","--end","15"]) == 0



def test_partial_coverage_cannot_look_like_a_clean_check(saved, capsys, monkeypatch):
    from uoink_core import research_review
    monkeypatch.setattr(research_review, "_SCAN_BYTES", 1)
    assert cli.main(["coverage", "--shelf", "Water"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["partial"] and report["counts"]["unchecked"] == 1
    assert report["items"][0]["action"] is None
    assert cli.main(["coverage", "--shelf", "Water", "--text"]) == 3
    text = capsys.readouterr().out
    assert "Partial" in text and "smaller" in text and "unchecked" in text


def test_coverage_pacer_and_script_provenance_in_text(saved, monkeypatch, capsys):
    from types import SimpleNamespace
    monkeypatch.setattr(server, "_get_youtube_pacer",
                        lambda: SimpleNamespace(status=lambda: {"reason": "bot_check",
                                                               "next_allowed_at": 4102444800}))
    assert cli.main(["coverage", "--shelf", "Water", "--text"]) == 0
    text = capsys.readouterr().out
    assert "bot check" in text and "2100" in text
    path = saved.root / "output" / VIDEO / "source.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["transcript_source"] = "captions"
    path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO(f'"The river passed the old lighthouse." https://youtu.be/{VIDEO}?t=32s'))
    assert cli.main(["verify-script", "-", "--text"]) == 0
    text = capsys.readouterr().out
    assert "captions" in text and "0:34" in text and "0:32" in text and "link" in text


def test_channel_text_distinguishes_estimates_historical_titles_and_latest_counts():
    from uoink_core import study_cli
    item = {"video_id": VIDEO, "title": "First title", "ratio": 2.5, "outlier_suppressed": True,
            "suppression_reasons": ["rough_age", "channel_unconfirmed"], "estimate": True,
            "comparison_is_historical": True, "observed_at": "2026-01-01", "age_days": 3,
            "latest_title": "Revised title", "latest_views": 25000, "latest_observed_at": "2026-02-02",
            "local_title": "My notes"}
    report = dict(ok=True, action="report", analyzed=1, total=1, comparable=1, outlier_count=0,
                  videos=[item], questions=[], changes=[], caveats=[])
    text = "\n".join(study_cli.describe(report, str))
    assert all(label in text for label in ("First title", "2.50x", "estimate", "day 3", "rough age",
                                            "channel unconfirmed", "2026-01-01", "Revised title",
                                            "2026-02-02", "25000", "My notes"))
    assert "0 outliers" in text
    assert not study_cli.check_needed(report)
    assert study_cli.check_needed(dict(report, comparison_limited=True))


def test_mistaken_sponsor_chapter_cli_roundtrip(media, monkeypatch, capsys):
    root, idx, path = media
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", path.parent.parent)
    source = path.read_bytes()
    span = [VIDEO, "--start", "4", "--end", "10"]
    assert cli.main(["sponsors", "dismiss", *span, "--label", "Sponsor: Bellflower"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ranges"] == [] and data["dismissed_chapters"][0]["active"]
    assert cli.main(["sponsors", "list", VIDEO, "--text"]) == 0
    assert "Kept chapter" in capsys.readouterr().out
    assert cli.main(["cues", VIDEO, "--skip-sponsors"]) == 0
    saved = json.loads(capsys.readouterr().out)["data"]["cues"]
    assert [cue["start"] for cue in saved] == [0, 4, 7, 10, 12, 15]
    assert cli.main(["sponsors", "restore", *span]) == 0
    data = json.loads(capsys.readouterr().out)
    assert not data["dismissed_chapters"] and data["ranges"][0]["source"] == "chapter"
    assert cli.main(["cues", VIDEO, "--skip-sponsors"]) == 0
    filtered = json.loads(capsys.readouterr().out)["data"]["cues"]
    assert [cue["start"] for cue in filtered] == [0, 10, 12, 15]
    assert path.read_bytes() == source


@pytest.mark.parametrize("args", [
    ["dismiss", VIDEO], ["restore", VIDEO, "--start", "4"],
    ["restore", VIDEO, "--start", "4", "--end", "10", "--label", "Sponsor"],
])
def test_sponsor_chapter_actions_reject_incomplete_or_stray_arguments(args, capsys):
    assert cli.main(["sponsors", *args]) == 2
    assert "--" in capsys.readouterr().err
