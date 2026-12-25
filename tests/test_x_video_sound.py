"""An X video is saved with its sound.

X lists each video twice: MP4 files that hold picture and sound, and
video-only streams with the sound in a separate stream. The usual download
rule ("worst*[vcodec!=none][height>=360]") picks the smallest stream that has
a picture, which on X is a video-only one. The saved clip was silent: kept
media handed a silent file to Zing, and the words needed a second download.

Before 2026-12-18 Uoink forced X's old lookup, which listed only the MP4
files, so the rule happened to pick one with sound. The format list below is
what yt-dlp 2026.12.06 reported for a public post on 2026-12-25 (addresses
replaced). No test here goes to the network.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _platform  # noqa: E402
import server  # noqa: E402
from tests import test_keep_media as kept  # noqa: E402

USUAL_RULE = "worst*[vcodec!=none][height>=360]/worst*[vcodec!=none]/worst"
X_URL = "https://x.com/example/status/2108825295310475381"
YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def _stream(format_id, *, vcodec, acodec, height=None, tbr=None, protocol="m3u8_native"):
    return {"format_id": format_id, "ext": "mp4", "vcodec": vcodec, "acodec": acodec,
            "height": height, "width": height and height * 16 // 9, "tbr": tbr,
            "protocol": protocol, "url": f"https://invalid.test/{format_id}"}


def _x_formats():
    """yt-dlp's list for one X video. X does not name the codecs of its MP4
    files, so yt-dlp reports them as unknown (None), not as missing."""
    out = [_stream(f"hls-audio-{rate}000-Audio", vcodec="none", acodec=None, tbr=rate)
           for rate in (32, 64, 128)]
    for height, mp4_rate, hls_rate, codec in ((270, 256, 81.656, "avc1.4D4015"),
                                              (360, 832, 208.545, "avc1.4D401E"),
                                              (720, 2176, 628.063, "avc1.64001F"),
                                              (1080, 10368, 2772.903, "avc1.640032")):
        out.append(_stream(f"http-{mp4_rate}", vcodec=None, acodec=None, height=height,
                           tbr=mp4_rate, protocol="https"))
        out.append(_stream(f"hls-{int(hls_rate)}", vcodec=codec, acodec="none", height=height,
                           tbr=hls_rate))
    return out


def _chosen(rule, formats):
    """What yt-dlp's own selector takes: the parts of the one chosen download."""
    yt_dlp = pytest.importorskip("yt_dlp")
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        picked = list(ydl.build_format_selector(rule)(
            {"formats": formats, "has_merged_format": True, "incomplete_formats": False}))
    assert len(picked) == 1, picked
    return picked[0].get("requested_formats") or picked


def _has_sound(parts):
    return any(part.get("acodec") != "none" for part in parts)


def _has_picture(parts):
    return any(part.get("vcodec") != "none" for part in parts)


def test_the_usual_rule_picks_a_silent_stream_on_x():
    # The failure this file guards: one video-only stream, nothing else.
    parts = _chosen(USUAL_RULE, _x_formats())
    assert [part["format_id"] for part in parts] == ["hls-208"]
    assert not _has_sound(parts)


def test_an_x_video_downloads_one_file_with_sound():
    parts = _chosen(_platform.video_format(USUAL_RULE, with_sound=True), _x_formats())
    # The same file the old lookup led to: the smallest MP4 of 360 lines or more.
    assert [part["format_id"] for part in parts] == ["http-832"]
    assert _has_sound(parts) and _has_picture(parts)


def test_an_x_video_below_360_lines_still_keeps_its_sound():
    low = [f for f in _x_formats() if (f["height"] or 0) <= 270]
    parts = _chosen(_platform.video_format(USUAL_RULE, with_sound=True), low)
    assert [part["format_id"] for part in parts] == ["http-256"]


def test_split_streams_alone_are_joined_instead_of_going_silent():
    split = [f for f in _x_formats() if f["protocol"] != "https"]
    parts = _chosen(_platform.video_format(USUAL_RULE, with_sound=True), split)
    assert sorted(part["format_id"] for part in parts) == ["hls-208", "hls-audio-32000-Audio"]
    assert _has_sound(parts) and _has_picture(parts)


def test_a_video_with_no_sound_at_all_still_saves():
    # A GIF, or a clip posted without sound: the usual rule is the last resort.
    mute = [f for f in _x_formats() if f["vcodec"] not in (None, "none")]
    parts = _chosen(_platform.video_format(USUAL_RULE, with_sound=True), mute)
    assert [part["format_id"] for part in parts] == ["hls-208"]


def test_the_rule_asks_for_sound_before_anything_else():
    # Runs without yt-dlp, so every CI lane checks the order.
    rule = _platform.video_format(USUAL_RULE, with_sound=True)
    assert rule.endswith("/" + USUAL_RULE)
    wants = rule[:-len(USUAL_RULE)].strip("/").split("/")
    assert wants == ["worst[height>=360]", "worst",
                     "worstvideo[height>=360]+worstaudio", "worstvideo+worstaudio"]
    # Other sites and the video-only save are not changed.
    assert _platform.video_format(USUAL_RULE) == USUAL_RULE
    assert _platform.video_format(USUAL_RULE, video_only=True, with_sound=True) == (
        "worstvideo[height>=360]/worstvideo")


def _download_rule(monkeypatch, url, metadata):
    """The -f value of the media download a full save runs."""
    seen = []
    fake = kept._fake_run_subprocess

    def run(cmd, **kwargs):
        parts = [str(part) for part in cmd]
        if "-f" in parts and "-o" in parts and Path(parts[parts.index("-o") + 1]).name.startswith("video."):
            seen.append(parts[parts.index("-f") + 1])
        return fake(cmd, **kwargs)

    # The shared harness installs this module attribute as server._run_subprocess.
    monkeypatch.setattr(kept, "_fake_run_subprocess", run)
    kept._run_mocked_extraction(monkeypatch, settings={"keep_media": True}, source_type=None,
                                url=url, metadata=metadata)
    assert len(seen) == 1, seen
    return seen[0]


def test_a_full_x_video_save_asks_for_sound(monkeypatch):
    rule = _download_rule(monkeypatch, X_URL, {
        "id": "2108825189471387648", "title": "Example - Liftoff!", "description": "Liftoff!",
        "uploader": "Example", "duration": 27, "thumbnails": [], "webpage_url": X_URL,
        "extractor": "twitter"})
    assert rule == _platform.SOUND_FIRST + USUAL_RULE


def test_a_youtube_save_keeps_the_usual_rule(monkeypatch):
    rule = _download_rule(monkeypatch, YOUTUBE_URL, {
        "id": "dQw4w9WgXcQ", "title": "A normal video", "description": "", "channel": "somechannel",
        "duration": 212, "thumbnails": [], "webpage_url": YOUTUBE_URL, "extractor": "youtube"})
    assert rule == USUAL_RULE


def test_a_link_x_hands_to_another_site_keeps_the_usual_rule(monkeypatch):
    # TwitterIE can follow a post's link to another extractor. That site's
    # formats are not X's, so its rule stays as it was.
    rule = _download_rule(monkeypatch, X_URL, {
        "id": "123", "title": "Linked video", "description": "", "uploader": "Example",
        "duration": 30, "thumbnails": [], "webpage_url": "https://vimeo.com/123", "extractor": "vimeo"})
    assert rule == USUAL_RULE
