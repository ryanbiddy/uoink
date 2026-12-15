"""Draft checking uses only real saved cues from a disposable library."""
import json

import pytest

from test_research_review import cue, dispatch, put, study


def test_quote_crosses_lines_with_real_cue_times(study):
    put(study, "talk0000001", [cue("Welcome.", 0, 2), cue("We didn’t", 9.25, 10), cue("stop, at dawn!", 10, 13)])
    data = dispatch("check", text='\n“We didn’t stop at dawn.” [00:40]\n"we didn\'t stop at dawn" [00:09]')
    first, second = data["checks"]
    assert first["line"] == 2 and first["status"] == "exact" and first["cited_start"] == 40
    assert "wrong_time" in first["flags"] and "wrong_time" not in second["flags"]
    match, = first["matches"]
    assert (match["line"], match["end_line"], match["start"], match["end"]) == (2, 3, 9.25, 13)
    assert match["context_url"] == "#item/talk0000001?t=9.25" and "t=9s" in match["deep_link"]
    assert "Welcome" in match["context"] and "didn’t" in match["text"]


def test_repeats_and_real_limits(study):
    phrase = "a robin landed on the fence"
    put(study, "one", [cue(phrase + " " + phrase, 0, 5), cue(phrase, 60, 63)])
    put(study, "two", [cue(phrase, 100, 103)])
    found = dispatch("check", text=f'"{phrase}" [01:40]')["checks"][0]
    assert found["status"] == "ambiguous" and len(found["matches"]) <= 3
    assert "wrong_time" not in found["flags"]
    assert any(r["item_id"] == "two" for r in found["matches"])
    long = " ".join(f"word{n}" for n in range(300))
    put(study, "three", [cue(long, 9, 40)])
    assert dispatch("check", text=f'"{long}"')["counts"]["exact"] == 1
    assert dispatch("check", text='"' + long + ' invented ending"')["counts"]["exact"] == 0


def test_no_matching_on_comments_private_lines_or_gaps(study):
    put(study, "one", [cue("before"), cue("private text", private=True), cue("after"),
                       cue("invisible", held_line=4), cue("negative", -1, 0), cue("backwards", 8, 4),
                       cue("bad time", True, 8), cue("bad float", 1, float("nan"))],
        held_transcript_lines=[{"line": 7, "segment": cue("withheld")}], comments=[{"text": "invented"}])
    put(study, "secret", [cue("hidden recording")], private=True)
    text = "\n".join(f'"{q}"' for q in ("before after", "private text", "invisible", "negative", "backwards",
                                        "bad time", "bad float", "withheld", "invented", "never match corpus words",
                                        "hidden recording"))
    result = dispatch("check", text=text)
    assert result["counts"]["missing"] == 11
    shown = dispatch("check", text='"before"')["checks"][0]["matches"][0]
    assert "private" not in shown["context"]


def test_paraphrase_unsupported_and_uncited_claims(study):
    put(study, "one", [cue("The researchers tested four solar panels during winter storms.")])
    result = dispatch("check", text="Researchers tested solar panels in winter storms. Sales climbed 400%.\n"
                      "The researchers tested four solar panels during winter storms.")
    close, missing, exact = result["checks"]
    assert close["status"] == "approximate" and "verify_claim" in close["flags"]
    assert missing["status"] == "missing" and "unsupported" in missing["flags"]
    assert "uncited" in exact["flags"] and "verify_claim" in exact["flags"]
    assert exact["status"] == "exact" and result["counts"]["uncited"] == 3


def test_cited_wrong_source_and_time(study):
    put(study, "talk0000001", [cue("An old cargo ship arrived.", 40, 45)])
    data = dispatch("check", text='"An old cargo ship arrived" https://youtu.be/talk0000002?t=1s')
    check, = data["checks"]
    assert {"wrong_source", "wrong_time"} <= set(check["flags"])
    assert check["matches"][0]["item_id"] == "talk0000001"


def test_secret_and_path_redaction(study):
    put(study, "one", [cue("Bright blue lake."), cue("token=DoNotDisclose"), cue("C:\\Hidden\\secret.txt")])
    result = dispatch("check", text='"Bright blue lake."\ntoken=DoNotDisclose')
    assert result["ok"] and "DoNotDisclose" not in json.dumps(result)
    assert "Hidden" not in json.dumps(result)


@pytest.mark.parametrize("text", ["", " ", None, ["danger"], pytest.param("x" * 100001, id="oversize")])
def test_invalid_draft(study, text):
    assert not dispatch("check", text=text)["ok"]


def test_each_citation_belongs_to_its_passage(study):
    put(study, "talk0000001", [cue("We dug the canal.", 10, 14), cue("Then we sailed home.", 70, 72)])
    data = dispatch("check", text='"We dug the canal" [00:10] and "Then we sailed home" [01:10]. Sales doubled.')
    a, b, claim = data["checks"]
    assert a["cited_start"] == 10 and b["cited_start"] == 70
    assert claim["status"] == "missing" and "uncited" in claim["flags"]


@pytest.mark.parametrize("stored, draft", [("10.00", "10/00"), ("-10", "10"), ("5%", "5")])
def test_distinct_numbers_do_not_match_exactly(study, stored, draft):
    put(study, "one", [cue(f"The expected yield is {stored} today.")])
    check, = dispatch("check", text=f'"The expected yield is {draft} today"')["checks"]
    assert check["status"] != "exact" and "unsupported" in check["flags"]


def test_long_cue_shows_actual_matching_words(study):
    put(study, "one", [cue("some words " * 500 + "exceptional bright blue meadows")])
    check, = dispatch("check", text='"exceptional bright blue meadows"')["checks"]
    assert check["status"] == "exact" and "exceptional bright blue meadows" in check["matches"][0]["text"]


def test_private_context_and_quoted_credentials(study):
    put(study, "one", [cue("Morning fog"), cue('"api key": "NotForDisplay"')])
    result = dispatch("check", text='"Morning fog"\npassword="PrivateDraft"')
    assert result["ok"] and all(s not in json.dumps(result) for s in ("NotForDisplay", "PrivateDraft"))


def test_changed_number_or_negation_in_paraphrase(study):
    put(study, "one", [cue("The committee did not approve 12 bridges this year.")])
    check, = dispatch("check", text="The committee approved 20 bridges this year.")["checks"]
    assert check["status"] == "approximate" and "check_numbers_or_negation" in check["flags"]
    assert "unsupported" in check["flags"]


def test_repeated_phrase_shows_different_sources(study):
    put(study, "one", [cue("red sky " * 100)])
    put(study, "two", [cue("red sky")])
    row, = dispatch("check", text='"red sky"')["checks"]
    assert row["status"] == "ambiguous"
    assert {m["item_id"] for m in row["matches"]} == {"one", "two"}


def test_citation_minutes_and_uncited_claim_with_only_timestamp(study):
    put(study, "talk0000001", [cue("The harbor closed early.", 62, 65)])
    # 3.21: a playback link may start up to 2 s before the cue, as Uoink's own links do,
    # so 1m1s (61 s) is now right for a cue at 62 s. 1m5s is the cue's end and still wrong.
    a, b = dispatch("check", text='"The harbor closed early" https://youtu.be/talk0000001?t=1m5s\n'
                    'The harbor closed early [01:02].')["checks"]
    assert a["cited_start"] == 65 and "wrong_time" in a["flags"]
    assert "uncited" in b["flags"]


def test_sensitive_text_placeholder_is_not_searched(study):
    put(study, "one", [cue("Some private text in this synthetic example.")])
    check, = dispatch("check", text="api_key=NotForDisplay")["checks"]
    # 3.21: a redacted line has its own status, so it is not reported as missing wording.
    assert check["status"] == "redacted" and "redacted" in check["flags"]
    assert check["matches"] == []
