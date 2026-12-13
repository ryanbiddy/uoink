"""Modern automatic JSON3 tracks use alternating spoken lines and newline events."""
import copy
import json

import pytest

import yt_extract


def _track():
    return [
        {"tStartMs": 0, "dDurationMs": 8500, "id": 1, "wpWinPosId": 1, "wsWinStyleId": 1},
        {"tStartMs": 120, "dDurationMs": 2400, "wWinId": 1,
         "segs": [{"utf8": ">> Night", "isSpeakerChange": 1}, {"utf8": " train.", "tOffsetMs": 360}]},
        {"tStartMs": 1490, "dDurationMs": 1000, "wWinId": 1, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 1500, "dDurationMs": 2000, "wWinId": 1,
         "segs": [{"utf8": "Night"}, {"utf8": " train.", "tOffsetMs": 250}]},
        {"tStartMs": 2490, "wWinId": 1, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 2500, "dDurationMs": 1700, "wWinId": 1,
         "segs": [{"utf8": "Night"}, {"utf8": " train.", "tOffsetMs": 200}]},
        {"tStartMs": 4990, "wWinId": 1, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 5000, "dDurationMs": 3500, "wWinId": 1,
         "segs": [{"utf8": "Last"}, {"utf8": " stop.", "tOffsetMs": 1500}]},
    ]


def _read(tmp_path, events, duration=None):
    path = tmp_path / "video.auto.en-orig.json3"
    path.write_text(json.dumps({"events": events}), encoding="utf-8")
    return yt_extract.parse_json3(path, duration)


def test_windowed_track_reads_each_performance_once_and_observes_gaps(tmp_path):
    rows = _read(tmp_path, _track())
    assert rows == [(.12, 1.49, ">> Night train."), (1.5, 2.49, "Night train."),
                    (2.5, 4.2, "Night train."), (5, 8.5, "Last stop.")]
    assert rows[1].words == [{"word": "Night", "start": 1.5, "end": 1.75},
                             {"word": "train.", "start": 1.75, "end": 2.49}]
    # A speaker marker isn't an extra word with a made-up timestamp.
    assert not rows[0].words
    assert _read(tmp_path, _track(), 6.0)[-1] == (5.0, 6.0, "Last")


@pytest.mark.parametrize("variant", ["end_clear", "append_zero", "layout_zero", "layout_style", "layout_window"])
def test_unambiguous_window_variants_keep_all_words_without_another_request(tmp_path, variant):
    events = _track()
    if variant == "end_clear":
        events.append({"tStartMs": 8600, "wWinId": 1, "aAppend": 1, "segs": [{"utf8": "\n"}]})
    elif variant == "append_zero":
        events[1]["aAppend"] = 0
    elif variant == "layout_zero":
        events[0]["dDurationMs"] = 0
    elif variant == "layout_window":
        events[0]["wWinId"] = 1
    else:
        events[0]["pPenId"] = 3
    requests = []
    def fetch(track, prefix, text_only):
        requests.append(text_only)
        (tmp_path / "video.auto.en-orig.json3").write_text(json.dumps({"events": events}), encoding="utf-8")
    track = {"key": "en-orig", "kind": "auto_captions"}
    rows, reason = yt_extract.read_caption_track(tmp_path, "video.auto", track, None, fetch)
    assert requests == [False] and reason is None
    assert rows == _read(tmp_path, _track())


def test_terminal_clear_ends_the_last_line_but_must_not_drop_speech(tmp_path):
    events = _track() + [{"tStartMs": 6900, "wWinId": 1, "aAppend": 1, "segs": [{"utf8": "\n"}]}]
    assert _read(tmp_path, events)[-1] == (5, 6.9, "Last stop.")
    events[-1]["segs"] = [{"utf8": "a spoken line"}]
    assert _read(tmp_path, events) == []


def test_no_extra_request_for_rolling_vtt_when_json3_is_complete(tmp_path):
    requests = []

    def fetch(track, prefix, text_only):
        requests.append(text_only)
        (tmp_path / "video.auto.en-orig.json3").write_text(json.dumps({"events": _track()}), encoding="utf-8")

    track = {"key": "en-orig", "kind": "auto_captions"}
    rows, reason = yt_extract.read_caption_track(tmp_path, "video.auto", track, None, fetch)
    assert requests == [False] and reason is None
    assert len(rows) == 4


@pytest.mark.parametrize("index,change", [
    (0, {"wWinId": 2}), (0, {"wWinId": True}), (1, {"aAppend": False}),
    (0, {"segs": [{"utf8": "never lose this"}]}), (0, {"id": True}), (1, {"wWinId": 2}),
    (1, {"dDurationMs": -2}), (2, {"aAppend": True}), (2, {"segs": [{"utf8": "words"}]}),
    (2, {"tStartMs": 220}), (3, {"segs": [{"utf8": "one"}, {"utf8": " two"}]}),
    (3, {"segs": [{"utf8": "one"}, {"utf8": " two", "tOffsetMs": -1}]}),
    (3, {"segs": [{"utf8": "one"}, {"utf8": " two", "tOffsetMs": 999}]}),
    (3, {"segs": [{"utf8": "misleading display"}]}), (3, {"segs": [{"utf8": "朝"}]}),
    (4, {"wWinId": 2}), (5, {"tStartMs": 2490}), (7, {"segs": [None]}),
])
def test_ambiguous_tracks_still_request_text_fallback(tmp_path, index, change):
    events = copy.deepcopy(_track())
    events[index].update(change)
    assert _read(tmp_path, events) == []


def test_clocked_vtt_history_does_not_become_a_second_quote(tmp_path):
    path = tmp_path / "video.auto.en.vtt"
    path.write_text("WEBVTT\n\n"
        "00:00.000 --> 00:00.990\nBlue<00:00.300> hills\n\n"
        "00:00.990 --> 00:01.000\nBlue hills\n \n\n"
        "00:01.000 --> 00:01.990\nBlue hills\nSlow<00:01.300> train\n\n"
        "00:01.990 --> 00:02.000\nSlow train\n \n\n"
        "00:02.000 --> 00:02.990\nSlow train\nSlow<00:02.300> train\n\n"
        "00:02.990 --> 00:03.000\nSlow train\n \n\n"
        "00:03.000 --> 00:04.000\nSlow train\nLast<00:03.300> stop.\n", encoding="utf-8")
    rows = list(yt_extract.parse_srt(path, automatic=True))
    assert [r[2] for r in rows] == ["Blue hills", "Slow train", "Slow train", "Last stop."]
    assert [r[0] for r in rows] == [0, 1, 2, 3]
    assert len(list(yt_extract.parse_srt(path))) == 7
    assert len(list(yt_extract.parse_srt(path, automatic=None))) == 7


def test_short_utterance_without_confirmed_rolling_history_is_kept(tmp_path):
    path = tmp_path / "video.auto.en.vtt"
    path.write_text("WEBVTT\n\n"
        "00:00.000 --> 00:00.990\nBlue<00:00.300> hills\n\n"
        "00:00.990 --> 00:01.000\nBlue hills\n\n"
        "00:01.000 --> 00:02.000\nRed<00:01.300> birds\n", encoding="utf-8")
    assert len(list(yt_extract.parse_srt(path, automatic=True))) == 3
