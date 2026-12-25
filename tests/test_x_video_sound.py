"""A kept X video keeps its sound.

X lists each video twice: MP4 files that hold picture and sound, and
video-only streams with the sound in a separate stream. The usual download
rule ("worst*[vcodec!=none][height>=360]") picks the smallest stream that has
a picture, which on X is a video-only one. With keep_media on, the kept clip
was silent, and Zing got a silent file.

Before 2026-12-18 Uoink forced X's old lookup, which listed only the MP4
files, so the rule happened to pick one with sound. The format list below is
what yt-dlp 2026.12.06 reported for a public post on 2026-12-25 (addresses
replaced). No test here goes to the network.

What these tests can and cannot show: they check which of X's listed files
the rule takes and which rule a save passes to yt-dlp. yt-dlp reports the
codecs of X's MP4 files as unknown, so "has sound" here means "is one of the
MP4 files", which is what X's own players use. No test opens a media file.
Joining the split streams is not done; a post that offers only those keeps
the usual rule and its kept clip stays silent.
"""
from __future__ import annotations

import subprocess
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
    """The ids of what yt-dlp's own selector takes for one download."""
    yt_dlp = pytest.importorskip("yt_dlp")
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        picked = list(ydl.build_format_selector(rule)(
            {"formats": formats, "has_merged_format": True, "incomplete_formats": False}))
    assert len(picked) == 1, picked
    return [part["format_id"] for part in picked[0].get("requested_formats") or picked]


# Written out, so a change to the rule has to be made here on purpose.
SOUND_RULE = "worst[height>=360]/worst/" + USUAL_RULE


def test_the_usual_rule_picks_a_video_only_stream_on_x():
    # The failure this file guards: one video-only stream, nothing else.
    assert _chosen(USUAL_RULE, _x_formats()) == ["hls-208"]


def test_the_sound_rule_takes_one_mp4_file():
    # The same file the old lookup led to: the smallest MP4 of 360 lines or more.
    assert _chosen(SOUND_RULE, _x_formats()) == ["http-832"]


def test_below_360_lines_the_sound_rule_still_takes_an_mp4_file():
    low = [f for f in _x_formats() if (f["height"] or 0) <= 270]
    assert _chosen(SOUND_RULE, low) == ["http-256"]


def test_the_sound_rule_never_joins_streams():
    # Split streams alone: one video-only stream, as before. Joining would
    # leave part files beside the video and pass the size cap.
    split = [f for f in _x_formats() if f["protocol"] != "https"]
    assert _chosen(SOUND_RULE, split) == ["hls-208"]
    assert "+" not in SOUND_RULE


def test_the_rule_asks_for_one_file_with_sound_first():
    # Runs without yt-dlp, so every CI lane checks the order.
    assert _platform.video_format(USUAL_RULE, with_sound=True) == SOUND_RULE
    # Other sites and the video-only save are not changed.
    assert _platform.video_format(USUAL_RULE) == USUAL_RULE
    assert _platform.video_format(USUAL_RULE, video_only=True, with_sound=True) == (
        "worstvideo[height>=360]/worstvideo")


X_METADATA = {"id": "2108825189471387648", "title": "Example - Liftoff!", "description": "Liftoff!",
              "uploader": "Example", "duration": 27, "thumbnails": [], "webpage_url": X_URL,
              "extractor": "twitter"}


def _download_rules(monkeypatch, url, metadata, *, keep=True, fail=(), seen=None):
    """The -f value of each media download a full save runs. A rule named in
    ``fail`` ends the way a failed yt-dlp download does."""
    seen = [] if seen is None else seen
    fake = kept._fake_run_subprocess

    def run(cmd, **kwargs):
        parts = [str(part) for part in cmd]
        if "-f" in parts and "-o" in parts and Path(parts[parts.index("-o") + 1]).name.startswith("video."):
            rule = parts[parts.index("-f") + 1]
            seen.append(rule)
            if rule in fail:
                raise subprocess.CalledProcessError(1, parts, stderr=b"ERROR: HTTP Error 404: Not Found")
        return fake(cmd, **kwargs)

    # The shared harness installs this module attribute as server._run_subprocess.
    monkeypatch.setattr(kept, "_fake_run_subprocess", run)
    # An X save looks its post up again for the description. Keep that offline.
    monkeypatch.setattr(server, "_enrich_x_video_metadata", lambda url, metadata: metadata)
    sidecar, files = kept._run_mocked_extraction(
        monkeypatch, settings={"keep_media": keep}, source_type=None, url=url, metadata=dict(metadata))
    return seen, sidecar, files


def test_a_kept_x_video_asks_for_sound(monkeypatch):
    seen, sidecar, files = _download_rules(monkeypatch, X_URL, X_METADATA)
    assert seen == [SOUND_RULE]
    assert sidecar["media_file"] == "video.mp4" and files == ["video.mp4"]


def test_an_x_video_that_is_not_kept_takes_the_usual_rule(monkeypatch):
    seen, sidecar, files = _download_rules(monkeypatch, X_URL, X_METADATA, keep=False)
    assert seen == [USUAL_RULE] and "media_file" not in sidecar and files == []


def test_an_x_video_too_long_to_keep_takes_the_usual_rule(monkeypatch):
    seen, sidecar, _files = _download_rules(monkeypatch, X_URL, dict(X_METADATA, duration=601))
    assert seen == [USUAL_RULE] and "media_file" not in sidecar


def test_a_download_that_fails_is_tried_once_more_the_usual_way(monkeypatch):
    # The MP4 file can fail where the streams still work. The save must not
    # do worse than it did before this rule.
    seen, sidecar, files = _download_rules(monkeypatch, X_URL, X_METADATA, fail={SOUND_RULE})
    assert seen == [SOUND_RULE, USUAL_RULE]
    assert sidecar["media_file"] == "video.mp4" and files == ["video.mp4"]


def test_a_youtube_save_keeps_the_usual_rule(monkeypatch):
    seen, _sidecar, _files = _download_rules(monkeypatch, YOUTUBE_URL, {
        "id": "dQw4w9WgXcQ", "title": "A normal video", "description": "", "channel": "somechannel",
        "duration": 212, "thumbnails": [], "webpage_url": YOUTUBE_URL, "extractor": "youtube"})
    assert seen == [USUAL_RULE]


def test_a_failed_download_from_another_site_is_not_tried_twice(monkeypatch):
    seen = []
    with pytest.raises(subprocess.CalledProcessError):
        _download_rules(monkeypatch, YOUTUBE_URL, {
            "id": "dQw4w9WgXcQ", "title": "A normal video", "description": "", "channel": "somechannel",
            "duration": 212, "thumbnails": [], "webpage_url": YOUTUBE_URL, "extractor": "youtube"},
            fail={USUAL_RULE}, seen=seen)
    assert seen == [USUAL_RULE]


def test_a_link_x_hands_to_another_site_keeps_the_usual_rule(monkeypatch):
    # TwitterIE can follow a post's link to another extractor. That site's
    # formats are not X's, so its rule stays as it was.
    seen, _sidecar, _files = _download_rules(monkeypatch, X_URL, {
        "id": "123", "title": "Linked video", "description": "", "uploader": "Example",
        "duration": 30, "thumbnails": [], "webpage_url": "https://vimeo.com/123", "extractor": "vimeo"})
    assert seen == [USUAL_RULE]
