"""Only the expected tools and a single media target reach the child launcher."""
import subprocess
import sys
from unittest.mock import Mock

import pytest

import server


URL = "https://example.test/watch?v=abc&lang=fr"


@pytest.fixture
def spawn(monkeypatch):
    # Exercise the real argument boundary without ever starting a process.
    launcher = Mock()
    launcher.return_value.returncode = 0
    launcher.return_value.communicate.return_value = (b"", b"")
    monkeypatch.setattr(subprocess, "Popen", launcher)
    monkeypatch.setattr(server, "SUBPROCESS_KW", {})
    monkeypatch.setattr(server, "_is_youtube_ytdlp_call", lambda _: False)
    return launcher


@pytest.mark.parametrize("command", [
    "ffmpeg -version",
    ["unknown-program", "fixture"],
    [sys.executable, "-m", "other"],
    [*server.YTDLP_CMD, "--dump-single-json", "--", "relative.txt"],
    [*server.YTDLP_CMD, "--dump-single-json", "--", URL, "extra"],
    [*server.YTDLP_CMD, "--dump-single-json", "--", URL + "\n"],
    [*server.YTDLP_CMD, "--dump-single-json", "--", " " + URL],
    [*server.YTDLP_CMD, "--dump-single-json", "--", "https://example.test\\a"],
    [*server.YTDLP_CMD, "--unrecognized-switch", "--", URL],
    [*server.YTDLP_CMD, "--sub-lang", "--ignore-config", "--", URL],
    [*server.YTDLP_CMD, "--flat-playlist", "--", "--version"],
    [*server.YTDLP_CMD, "-o", "relative.%(ext)s", "--", URL],
    ["ffmpeg", "-i", "sample\nvideo.mp4"],
    ["ffprobe", "-unknown", "fixture"],
])
def test_invalid_media_commands_stop_before_launch(spawn, command):
    with pytest.raises(ValueError):
        server._platform.media_command(command, server.YTDLP_CMD)
    with pytest.raises(OSError, match="Invalid media command"):
        server._run_subprocess(command)
    spawn.assert_not_called()


@pytest.mark.parametrize("target", [URL, "ytsearch10:work with agents", "https://example.test/a%20b?q=x=y"])
def test_media_target_and_filename_are_single_arguments(spawn, tmp_path, target):
    name = str(tmp_path / "A & B" / "video.%(ext)s")
    cmd = [*server.YTDLP_CMD, "--dump-single-json", "-o", name, "--", target]
    server._run_subprocess(cmd)
    spawn.assert_called_once()
    assert spawn.call_args.args[0] == cmd
    assert spawn.call_args.kwargs["shell"] is False
    assert spawn.call_args.args[0] is not cmd


@pytest.mark.parametrize("path", [
    "@example/videos", "channel/UC0123456789abcdef/streams", "user/early/shorts",
    "c/Example/videos", "playlist?list=PL1234567890abc",
])
def test_show_channel_or_playlist_reaches_the_real_launcher(spawn, monkeypatch, path):
    url = "https://www.youtube.com/" + path
    spec = server.show_capture.classify(url)
    assert spec["url"] == url
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    checked = Mock(side_effect=lambda address: address)
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", checked)
    spawn.return_value.communicate.return_value = ('{"entries": []}', "")
    assert server._ServerShowBackend().list_youtube(spec["url"], 8, 13) == {"entries": []}
    checked.assert_called_once_with(url)
    assert spawn.call_args.args[0] == [
        *server.YTDLP_CMD, "--dump-single-json", "--flat-playlist",
        "--playlist-items", "8:13", "--", url,
    ]


def test_mobile_listing_and_cli_checks_use_supported_arguments(spawn, monkeypatch):
    import mobile_playlists
    import uoink_cli

    url = "https://www.youtube.com/playlist?list=PL1234567890abc"
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", lambda url: url)
    spawn.return_value.communicate.return_value = ("", "")
    assert not mobile_playlists._fetch_playlist_video_ids(
        url, ytdlp_cmd=server.YTDLP_CMD, run_subprocess=server._run_subprocess)
    assert spawn.call_args.args[0][-2:] == ["--", url]
    for args, target in ((uoink_cli.CHECK_LIST_ARGS, url), (uoink_cli.CHECK_VIDEO_ARGS, URL)):
        cmd = [*server.YTDLP_CMD, *args, "--", target]
        server._run_subprocess(cmd)
        assert spawn.call_args.args[0] == cmd


@pytest.mark.parametrize("light", [False, True])
def test_caption_retry_replaces_a_broken_file_in_both_modes(spawn, tmp_path, monkeypatch, light):
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", lambda url: url)
    assert server._fetch_video_subtitles(
        URL, tmp_path, long_video_mode="agent_light" if light else "full",
        track={"key": "en-orig", "kind": "auto_captions"}, text_only=True,
    ) is None
    cmd = spawn.call_args.args[0]
    assert cmd[-2:] == ["--", URL]
    assert "--force-overwrites" in cmd
    assert cmd[cmd.index("--sub-format") + 1] == "vtt/srt"


def test_invalid_caption_option_skips_the_track_without_losing_the_save(spawn, tmp_path, monkeypatch):
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", lambda url: url)
    assert server._fetch_video_subtitles(
        URL, tmp_path, long_video_mode="full",
        track={"key": "--invalid-language", "kind": "auto_captions"},
    ) == server.CAPTIONS_FAILED
    spawn.assert_not_called()


def test_ffmpeg_and_ffprobe_keep_the_configured_binary(spawn, tmp_path, monkeypatch):
    def binary(program):
        return str(tmp_path / "Media Tools" / program)

    monkeypatch.setattr(server._platform, "media_binary", binary)
    for program, args in [("ffmpeg", ["-loglevel", "error", "-y", "-i", str(tmp_path / "video.mp4"),
                                     "-frames:v", "1", str(tmp_path / "cover.jpg")]),
                          ("ffprobe", ["-v", "error", "-select_streams", "a", "-show_entries",
                                       "stream=index", "-of", "json", str(tmp_path / "video.mp4")])]:
        command = [binary(program), *args]
        server._run_subprocess(command)
        assert spawn.call_args.args[0] == command
        assert spawn.call_args.kwargs["shell"] is False
        assert spawn.call_args.args[0] is not command
