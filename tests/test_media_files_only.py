"""ffmpeg reads downloaded media as media, never as a list of addresses to open.

A site or feed chooses what it serves under a video or audio name. Local
fixtures only: the manifest here names a clip in the test's own folder.
"""
import ast
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

import _platform
import podcasts
import server

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = """<?xml version="1.0"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" profiles="urn:mpeg:dash:profile:isoff-on-demand:2011"
 type="static" mediaPresentationDuration="PT2S" minBufferTime="PT1S"><Period><AdaptationSet
 mimeType="{kind}/mp4" contentType="{kind}"><Representation id="1" bandwidth="1000"><BaseURL>{name}</BaseURL>
</Representation></AdaptationSet></Period></MPD>"""


def has_dash():
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return False
    return " dash " in subprocess.run(["ffmpeg", "-v", "error", "-demuxers"], capture_output=True, text=True).stdout


needs_dash = pytest.mark.skipif(not has_dash(), reason="needs an ffmpeg that reads DASH manifests")


def make(path, *options):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", *options, str(path)], check=True)
    return path


def disguise(path, clip, kind):
    path.write_text(MANIFEST.format(name=clip.name, kind=kind), encoding="utf-8")
    return path


def shots(video, folder):
    folder.mkdir()
    subprocess.run(server._screenshot_ffmpeg_command(video, 1, folder / "shot_%04d.jpg"), capture_output=True)
    return len(list(folder.iterdir()))


@needs_dash
def test_screenshots_read_the_video_and_not_what_a_manifest_names(tmp_path):
    clip = make(tmp_path / "clip.mp4", "testsrc=size=64x36:rate=2:duration=2", "-movflags", "+dash")
    assert shots(clip, tmp_path / "clip") > 0
    assert shots(disguise(tmp_path / "video.mp4", clip, "video"), tmp_path / "manifest") == 0


@pytest.fixture
def episode(tmp_path, monkeypatch):
    """Download one episode; `serve` is the file yt-dlp would have fetched."""
    row = {"id": 1, "title": "Episode", "feed_id": 1, "audio_url": "https://cast.example/one",
           "status": podcasts.EPISODE_STATUS_QUEUED}
    monkeypatch.setattr(podcasts, "get_episode", lambda *a: row)
    monkeypatch.setattr(podcasts, "get_feed", lambda *a: {"id": 1, "title": "Show"})
    recorded = []
    monkeypatch.setattr(podcasts, "_record_audio_result", lambda *a, **k: recorded.append(k))
    monkeypatch.setattr(_platform, "media_capability", lambda: {"available": True})
    downloader = tmp_path / "downloader.py"
    downloader.write_text("import shutil, sys\n"
                          "out = sys.argv[sys.argv.index('-o') + 1]\n"
                          "shutil.copy(sys.argv[1], out.replace('%(ext)s', sys.argv[1].rsplit('.', 1)[1]))\n"
                          "for left in ('mp3.part', 'webm.part-Frag1', 'mp3.ytdl'):  # an interrupted try\n"
                          "    open(out.replace('%(ext)s', left), 'w').write('partial')\n")

    def serve(path, **options):
        return podcasts.download_episode_audio(None, 1, **options, data_root=tmp_path / "library", resolve_url=lambda url, **_: url,
                                               ytdlp_cmd=[sys.executable, str(downloader), str(path)])
    serve.recorded = recorded
    return serve


@needs_dash
def test_a_feed_cannot_serve_a_manifest_as_an_episode(episode, tmp_path):
    clip = make(tmp_path / "clip.m4a", "sine=duration=2", "-movflags", "+dash")
    refused = episode(disguise(tmp_path / "episode.mp3", clip, "audio"))
    assert refused["ok"] is False and "isn't an audio file" in refused["error"]


COVER = ("-f", "lavfi", "-i", "color=size=32x32:duration=1:rate=1", "-map", "0", "-map", "1",
         "-c:v", "mjpeg", "-disposition:v", "attached_pic")
# The second track is the default one, and the only one in stereo.
TWO_TRACKS = ("-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:duration=1", "-map", "0", "-map", "1", "-t", "1",
              "-disposition:a:0", "0", "-disposition:a:1", "default")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs ffmpeg")
@pytest.mark.parametrize("library", ["mp3", "wav"])
@pytest.mark.parametrize("name,options", [
    ("episode.mp3", ()), ("episode.wav", ()), ("episode.m4a", ()), ("episode.ogg", ()),
    ("cover.mp3", COVER), ("cover.m4a", COVER), ("tracks.m4a", TWO_TRACKS),
    ("aac_named.mp3", ("-f", "adts")), ("wav_named.mp3", ("-c:a", "libmp3lame", "-f", "wav"))])
def test_episodes_are_saved_in_the_library_format(episode, tmp_path, monkeypatch, name, options, library):
    place = podcasts._episode_audio_path
    monkeypatch.setattr(podcasts, "_episode_audio_path", lambda *a: place(*a).with_suffix(f".{library}"))
    source = make(tmp_path / name, "sine=duration=1", *options)
    saved = episode(source)
    assert saved["ok"], saved
    path = Path(saved["local_path"])
    found = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                            "stream=codec_name,channels:format=format_name", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True).stdout.split()
    channels = 2 if options is TWO_TRACKS else 1
    assert (path.suffix, found) == {"mp3": (".mp3", [f"mp3,{channels}", "mp3"]),
                                    "wav": (".wav", [f"pcm_s16le,{channels}", "wav"])}[library]
    if name in ("cover.mp3", "episode.mp3", "episode.wav") and name.endswith(library):
        assert path.read_bytes() == source.read_bytes()  # already right, so not encoded again


def fake_tools(monkeypatch, *, seconds, download=b"audio", converted=b"audio"):
    """Commands that write what a tool would and move the clock. Returns the time limit of each."""
    clock, limits = [1000.0], []

    def run(command, *, timeout, **_):
        limits.append(timeout)
        clock[0] += seconds
        if timeout < seconds:
            raise subprocess.TimeoutExpired(command, timeout)
        if "-o" in command:
            if download is not None:
                Path(command[command.index("-o") + 1].replace("%(ext)s", "m4a")).write_bytes(download)
        elif "-i" in command:
            Path(command[-1]).write_bytes(converted)
        return subprocess.CompletedProcess(
            command, 0, '{"streams": [{"codec_name": "aac"}], "format": {"format_name": "mov"}}', "")
    monkeypatch.setattr(podcasts.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(podcasts.subprocess, "run", run)
    monkeypatch.setattr("uoink_processes.run_owned", run)
    return limits


@pytest.mark.parametrize("seconds,limits", [(40, [100, 60, 20]), (50, [100, 50])])
def test_the_download_and_the_conversion_share_one_time_limit(episode, monkeypatch, seconds, limits):
    started = fake_tools(monkeypatch, seconds=seconds)
    assert episode("unused.m4a", timeout_sec=100)["error"] == "timeout"
    assert started == limits  # nothing starts once the time is used up
    assert episode.recorded[-1]["status"] == podcasts.EPISODE_STATUS_NEW


@pytest.mark.parametrize("files", [{"download": None}, {"download": b""}, {"converted": b""}])
def test_a_missing_or_empty_recording_can_be_retried(episode, monkeypatch, files):
    fake_tools(monkeypatch, seconds=1, **files)
    assert episode("unused.m4a")["error"] == "output file missing"
    assert {key: episode.recorded[-1][key] for key in ("error", "status", "local_path")} == {
        "error": "output file missing post-download", "status": podcasts.EPISODE_STATUS_NEW, "local_path": None}


def test_every_command_that_reads_downloaded_media_sets_the_limit():
    """New ffmpeg and ffprobe commands need MEDIA_FILES_ONLY or a fixed input format."""
    found = 0
    for path in ("server.py", "podcasts.py", "whisper_runner.py", "yt_extract.py", "uoink_core/capture_options.py"):
        for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8"))):
            if isinstance(node, ast.List):
                text = ast.unparse(node)
                if "'-i'" in text or "'-show_entries'" in text:
                    found += 1
                    assert "MEDIA_FILES_ONLY" in text or "'-protocol_whitelist', 'file', '-f'" in text, f"{path}: {text}"
    assert found >= 8


def test_yt_dlp_does_not_open_downloads_from_outside_sites(monkeypatch, tmp_path):
    commands = []
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", lambda url: url)
    monkeypatch.setattr(server._platform, "require_media", lambda: None)
    monkeypatch.setattr(server, "_run_subprocess", lambda cmd, **_: commands.append(cmd))
    for url in ("https://videos.example/one", "https://www.youtube.com/watch?v=aaaaaaaaaaa"):
        with pytest.raises(RuntimeError, match="no audio file"):
            server._download_reliability_audio(url, tmp_path)
    outside, youtube = commands
    assert outside[outside.index("--fixup") + 1] == "never" and "--fixup" not in youtube
