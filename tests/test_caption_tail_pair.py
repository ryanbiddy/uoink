"""Captions that end at 0:39 of 30:00 have two honest causes.

* CUT_OFF: the talk goes on, and the caption file stopped early.
* SILENT_TAIL: the speaker says hello, then 29 minutes pass with no speech.

Nothing a save holds tells them apart, so both read "unknown" and neither reads
"complete". This saves both through the CLI, pins that answer, and pins what a
save holds about the part without captions.
Media and captions are fixtures. Nothing reaches the network and no model runs.
"""
import json
import subprocess
from pathlib import Path

import pytest

import server
import transcript_review
import yt_extract
import tests.test_transcript_only_capture as fixture_media
from tests.test_caption_truth_followups import call, lab, row, track  # noqa: F401
from tests.test_light_and_complete import video_env, video_fixture  # noqa: F401
from tests.test_light_queue_resume import library, sidecar  # noqa: F401
from tests.test_transcript_only_capture import URL

REACH, LONG = 39.0, 1800
PEAK = {"start_time": 900.0, "end_time": 918.0, "value": 1.0}
CUT_OFF = {
    "description": "How tide pools recover.\n0:00 Hello\n5:00 The survey\n15:00 Results\n25:00 Questions",
    "chapters": [{"start_time": s, "end_time": e, "title": t} for s, e, t in
                 ((0, 300, "Hello"), (300, 900, "The survey"), (900, 1500, "Results"), (1500, LONG, "Questions"))],
    "heatmap": [PEAK],
    "comments": [{"id": "1", "text": "The chart at 15:12 changed my mind."}],
}
SILENT_TAIL = {
    "description": "Half an hour of waves for sleep.\n0:00 Hello\n0:39 Waves, no talking",
    "chapters": [{"start_time": s, "end_time": e, "title": t} for s, e, t in
                 ((0, 39, "Hello"), (39, LONG, "Waves, no talking"))],
    "heatmap": [PEAK],
    "comments": [{"id": "1", "text": "Asleep by 15:12 every night."}],
}


def save(env, monkeypatch, source, srt):
    """One full save whose yt-dlp answers describe ``source``."""
    fake = server._run_subprocess
    env.behaviour["full_comments"] = source["comments"]
    monkeypatch.setattr(fixture_media, "SRT", srt)

    def described(cmd, **kwargs):
        done = fake(cmd, **kwargs)
        if "--dump-single-json" not in cmd:
            return done
        info = {**json.loads(done.stdout), **{k: v for k, v in source.items() if k != "comments"}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(info), "")
    monkeypatch.setattr(server, "_run_subprocess", described)
    code, reply = call("capture", URL, "--full")
    assert code == 0, reply
    has_code, found = call("has", URL, "--complete")
    return json.loads(Path(row(env)["sidecar_path"]).read_text(encoding="utf-8")), has_code, found["results"][0]["items"][0]


@pytest.mark.parametrize("source", [CUT_OFF, SILENT_TAIL], ids=["cut-off", "silent-tail"])
def test_duration_and_last_cue_cannot_tell_them_apart(lab, monkeypatch, source):
    """Both get the same honest answer: unknown, with where the captions stop.
    ``--complete`` still exits 0, so no script saves a library again over it.
    ``--strict`` exits 3 for whoever needs every word."""
    saved, code, item = save(lab, monkeypatch, source, track(4))
    assert (code, item["completeness"], item["missing"]) == (0, "unknown", [])
    _, found = call("has", URL, "--complete")
    assert found["results"][0]["complete"] is None
    assert call("has", URL, "--strict")[0] == 3
    assert {k: item["caption_coverage"][k] for k in ("state", "reach_seconds", "duration_seconds")} == {
        "state": "cut_short", "reach_seconds": REACH, "duration_seconds": LONG}
    assert saved["duration_seconds"] == LONG and max(c["end"] for c in saved["transcript"]) == REACH


@pytest.mark.parametrize("source, titles", [
    (CUT_OFF, ["The survey", "Results", "Questions"]), (SILENT_TAIL, ["Waves, no talking"])],
    ids=["cut-off", "silent-tail"])
def test_what_a_save_holds_about_the_part_without_captions(lab, monkeypatch, source, titles):
    """Only the words of the chapters and description differ. A replay peak
    or a comment that names a later time turns up on both, so neither proves
    speech. No save holds a measure of the sound."""
    saved, _, _ = save(lab, monkeypatch, source, track(4))
    later = [c["title"] for c in saved["source_chapters"] if c["start_time"] >= REACH]
    assert later == titles
    assert saved["description"] == source["description"]
    assert [p["start_seconds"] for p in saved["replay_peaks"]] == [900.0]
    assert "15:12" in json.dumps(saved["comments"])
    assert not [key for key in saved if any(word in key for word in ("audio", "loud", "silen", "energy", "volume"))]
    # Nor does the save say which caption format it read, or whether the file ended properly.
    assert saved["caption_kind"] == "captions" and "caption_format" not in saved


def test_a_labelled_silent_tail_reads_whole(lab, monkeypatch):
    """A track that labels the tail, such as [Music], reaches the end."""
    tail = "5\n00:00:40,000 --> 00:29:58,000\n[Music]\n"
    saved, code, item = save(lab, monkeypatch, SILENT_TAIL, track(4) + tail)
    assert code == 0 and item["completeness"] == "complete" and "caption_coverage" not in item
    assert transcript_review.caption_coverage(saved) is None


def test_only_json3_shows_that_a_caption_file_was_cut(tmp_path):
    """A WebVTT file cut after four cues is a valid short track. The same cut
    leaves JSON that does not parse, and the reader rejects it. Uploaded
    captions are requested as VTT only."""
    def clock(t):
        return f"{t // 3600:02}:{t // 60 % 60:02}:{t % 60:02}.000"
    starts = range(0, LONG - 10, 10)
    vtt = "WEBVTT\n\n" + "".join(f"{clock(t)} --> {clock(t + 9)}\nline {t}\n\n" for t in starts)
    json3 = json.dumps({"events": [json3_event(t) for t in starts]})
    auto = {"kind": "auto_captions", "key": "en"}
    reads = {}
    for name, text in (("whole.vtt", vtt), ("cut.vtt", vtt[:vtt.index(clock(40))]),
                       ("whole.json3", json3), ("cut.json3", json3[:json3.index('"tStartMs": 40000')])):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        cues = yt_extract._read_caption_file(path, auto, LONG)
        reads[name] = max((end for _start, end, _text in cues), default=None)
    assert reads["whole.vtt"] == 1789.0 and reads["cut.vtt"] == REACH
    assert reads["whole.json3"] > 1700 and reads["cut.json3"] is None
    asked = yt_extract.caption_args({"kind": "captions", "key": "en"})
    assert asked[asked.index("--sub-format") + 1] == "vtt/srt"


def json3_event(t):
    return {"tStartMs": t * 1000, "dDurationMs": 9000, "wWinId": 1,
            "segs": [{"utf8": "line", "tOffsetMs": 0}, {"utf8": f" {t}", "tOffsetMs": 400}]}
