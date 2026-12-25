"""Failures an agent has to act on: which program is missing, a tool name
nobody registered, and why a shelf name was refused. All offline."""
import json
import subprocess

import pytest

import _platform
import server
import shelf_router
import uoink_cli as cli
import uoink_mcp_tools as tools
from uoink_core import connected_store

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.fixture(autouse=True)
def backend(monkeypatch):
    monkeypatch.setattr(tools, "_backend", server)


def _yt_dlp(stderr, code=1):
    return subprocess.CalledProcessError(code, ["python", "-m", "yt_dlp", YT], stderr=stderr)


NO_YTDLP = [
    _yt_dlp("/fixture/bin/python3: No module named yt_dlp"),
    _yt_dlp(b"C:\\fixture\\python.exe: No module named yt_dlp\r\n"),
    _yt_dlp("python: Error while finding module specification for 'yt_dlp' "
            "(ModuleNotFoundError: No module named 'yt_dlp')"),
    FileNotFoundError(2, "missing", "yt-dlp.exe"),
]
NO_FFMPEG = [
    _yt_dlp("ERROR: You have requested merging of multiple formats but ffmpeg is not installed. "
            "Aborting due to --abort-on-error"),
    _yt_dlp("ERROR: Postprocessing: ffprobe and ffmpeg not found. Please install or provide the path "
            "using --ffmpeg-location"),
    FileNotFoundError("ffmpeg"),
]


@pytest.mark.parametrize("error,program,code", [
    *[(e, "yt-dlp", "media_requires_ytdlp") for e in NO_YTDLP],
    *[(e, "ffmpeg", "media_requires_ffmpeg") for e in NO_FFMPEG],
    (FileNotFoundError(2, "missing", "ffprobe"), "ffprobe", "media_requires_ffmpeg"),
    (_yt_dlp("ERROR: Postprocessing: ffprobe not found. Please install or provide the path using "
             "--ffmpeg-location"), "ffprobe", "media_requires_ffmpeg"),
])
def test_a_missing_program_is_named_and_coded(error, program, code):
    message = server.friendly_error(error)
    assert message == (f"Uoink can't find {program} on this machine. "
                       f"Install it from {server.INSTALL_HELP_URL}, then try again.")
    # A job that stored the sentence and reads it back still names the program.
    assert server.friendly_error(RuntimeError(message)) == message
    result = tools._save_exception(message, error)
    assert result["code"] == code and code in tools.SAVE_ERROR_CODES_BY_TOOL["uoink_video"]
    assert code not in tools.RETRYABLE_SAVE_CODES


@pytest.mark.parametrize("error", [
    _yt_dlp("WARNING: ffmpeg not found. The downloaded format may not be the best available.\n"
            "ERROR: [youtube] dQw4w9WgXcQ: Video unavailable"),
    _yt_dlp("ERROR: No module named 'yt_dlp_plugins'"),
    _yt_dlp("WARNING: No module named 'yt_dlp'\nERROR: [youtube] dQw4w9WgXcQ: Video unavailable"),
    _yt_dlp("WARNING: No module named 'yt_dlp'"),
    FileNotFoundError(2, "missing", "/fixture/library/index.db"),
    FileNotFoundError("/fixture/library/index.db"),
    FileNotFoundError("completed capture folder is missing"),
    FileNotFoundError(),
    RuntimeError("ffmpeg returned 1"),
])
def test_other_failures_do_not_blame_a_missing_program(error):
    assert server.missing_media_program(error) is None
    assert "Install" not in server.friendly_error(error)
    assert not str(tools._save_exception("fixture", error).get("code")).startswith("media_requires_")


@pytest.mark.parametrize("error", [NO_YTDLP[0], FileNotFoundError(2, "missing", "yt-dlp.exe")])
def test_capture_and_check_name_a_missing_yt_dlp(monkeypatch, capsys, error):
    def no_module(*args, **kwargs):
        raise error
    monkeypatch.setattr(server, "_run_subprocess", no_module)
    monkeypatch.setattr(cli, "backend", lambda: server)
    assert cli.main(["capture", YT]) == 1
    saved = json.loads(capsys.readouterr().out)
    assert (saved["code"], saved["retryable"]) == ("media_requires_ytdlp", False)
    assert "can't find yt-dlp" in saved["error"]
    facts = cli._youtube_lookup(server, "video", YT)
    assert facts["code"] == "media_requires_ytdlp" and "can't find yt-dlp" in facts["error"]
    assert cli.main(["check", YT]) == 1
    checked = json.loads(capsys.readouterr().out)
    assert checked["ok"] is False and checked["code"] == checked["results"][0]["code"] == "media_requires_ytdlp"


@pytest.mark.parametrize("stderr,stdout", [
    ("ERROR: ffmpeg not found\nERROR: [youtube] dQw4w9WgXcQ: Video unavailable", None),
    ("ERROR: [youtube] dQw4w9WgXcQ: Video unavailable", "ERROR: ffmpeg not found"),
    ("ERROR: [youtube] dQw4w9WgXcQ: Video unavailable\nERROR: ffmpeg not found", None),
])
def test_the_videos_own_reason_beats_a_missing_program(monkeypatch, capsys, stderr, stdout):
    """The code and the sentence come from one answer, on every surface."""
    def refuse(*args, **kwargs):
        raise subprocess.CalledProcessError(1, ["python", "-m", "yt_dlp", YT], output=stdout, stderr=stderr)
    monkeypatch.setattr(server, "_run_subprocess", refuse)
    monkeypatch.setattr(cli, "backend", lambda: server)
    assert cli.main(["capture", YT]) == 1
    saved = json.loads(capsys.readouterr().out)
    assert saved["code"] == "not_found" and saved["error"] == "This video is unavailable."
    assert cli.main(["check", YT]) == 0
    row = json.loads(capsys.readouterr().out)["results"][0]
    assert row["code"] == "not_found" and "ffmpeg" not in row["error"]


@pytest.mark.parametrize("other", [
    "[youtube] dQw4w9WgXcQ: Something new went wrong", "[twitter] 1: No video could be found in this tweet",
    "[generic] Unable to download webpage: HTTP Error 403: Forbidden",
    "[youtube] dQw4w9WgXcQ: This video is available to this channel's members on level Silver or above."])
@pytest.mark.parametrize("last", [True, False])
def test_any_other_error_beats_a_missing_program(other, last):
    lines = ["ERROR: Postprocessing: ffmpeg not found. Please install", "ERROR: " + other]
    error = _yt_dlp("\n".join(lines if last else lines[::-1]))
    assert "ffmpeg" not in str(cli._youtube_refusal(server, error))
    assert server.missing_program_facts(error) == {}
    assert not str(server._save_refusal_facts(error).get("code")).startswith("media_requires_")
    assert "Install" not in server.friendly_error(error)


@pytest.mark.parametrize("error,code,named", [
    (_yt_dlp("ERROR: Postprocessing: ffmpeg not found. Please install"), "media_requires_ffmpeg", "ffmpeg"),
    # A side request's warning is not what stopped the run.
    (_yt_dlp("WARNING: [youtube] HTTP Error 429: Too Many Requests\nERROR: ffmpeg not found."),
     "media_requires_ffmpeg", "ffmpeg"),
    (FileNotFoundError(2, "missing", "ffprobe.exe"), "media_requires_ffmpeg", "ffprobe"),
    (FileNotFoundError(2, "The system cannot find the file specified"), "failed", "yt-dlp or ffmpeg"),
])
def test_check_stops_on_any_missing_program(monkeypatch, capsys, error, code, named):
    def start(*args, **kwargs):
        raise error
    monkeypatch.setattr(server, "_run_subprocess", start)
    monkeypatch.setattr(cli, "backend", lambda: server)
    assert cli.main(["check", YT]) == 1
    checked = json.loads(capsys.readouterr().out)
    assert checked["ok"] is False and checked["code"] == checked["results"][0]["code"] == code
    assert checked["error"] == server.friendly_error(error)
    assert f"can't find {named} on this machine" in checked["error"] and server.INSTALL_HELP_URL in checked["error"]


@pytest.mark.parametrize("error,code,named", [
    (NO_YTDLP[0], "media_requires_ytdlp", "yt-dlp"), (NO_YTDLP[1], "media_requires_ytdlp", "yt-dlp"),
    (FileNotFoundError(2, "The system cannot find the file specified"), "failed", "yt-dlp or ffmpeg"),
])
def test_a_playlist_names_a_missing_program(monkeypatch, error, code, named):
    def start(*args, **kwargs):
        raise error
    monkeypatch.setattr(server, "_run_subprocess", start)
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", lambda url: url)
    answer = tools.call_tool("uoink_playlist", {"url": "https://www.youtube.com/playlist?list=PLtide00000001"})
    assert answer["ok"] is False and answer["code"] == code
    assert server.friendly_error(RuntimeError(answer["error"])) == answer["error"]  # stored and read back
    assert f"can't find {named} on this machine" in answer["error"] and server.INSTALL_HELP_URL in answer["error"]


def test_a_stored_failure_keeps_the_install_link():
    message = server.friendly_error(NO_YTDLP[0])
    assert server._sanitize_error(message) == message
    for private in (f"{server.INSTALL_HELP_URL}?key=fixture", f"{server.INSTALL_HELP_URL}/../x",
                    "https://uoink.app.example/install", "https://example.com/a"):
        assert server._sanitize_error(f"Failed at {private}.") == "Failed at <url>."


@pytest.mark.parametrize("missing,start", [
    ({"ffmpeg"}, "ffmpeg is missing"), ({"ffprobe"}, "ffprobe is missing"),
    ({"ffmpeg", "ffprobe"}, "ffmpeg and ffprobe are missing"),
])
def test_linux_names_the_missing_media_program(monkeypatch, missing, start):
    monkeypatch.setattr(_platform.sys, "platform", "linux")
    monkeypatch.setattr(_platform.shutil, "which", lambda name: None if name in missing else "/usr/bin/" + name)
    reason = _platform.media_capability()["reason"]
    assert reason.startswith(start) and server.INSTALL_HELP_URL in reason


@pytest.mark.parametrize("missing", [{"ffprobe"}, {"ffmpeg", "ffprobe"}])
def test_the_mac_app_names_its_missing_program(monkeypatch, tmp_path, missing):
    monkeypatch.setattr(_platform.sys, "platform", "darwin")
    monkeypatch.setattr(_platform, "mac_bundle_contents", lambda: tmp_path)
    (tmp_path / "Helpers").mkdir()
    for name in {"ffmpeg", "ffprobe"} - missing:
        (tmp_path / "Helpers" / name).touch()
    reason = _platform.media_capability()["reason"]
    assert " and ".join(sorted(missing)) + (" are" if len(missing) > 1 else " is") + " missing" in reason


def test_unknown_tool_has_a_code(monkeypatch, capsys):
    monkeypatch.setattr(cli, "backend", lambda: server)
    assert cli.main(["call", "no_such_tool"]) == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "error": "tool not found", "code": "unknown_tool"}


@pytest.mark.parametrize("name", ["x" * 65, "CON", "a/b", "   "])
def test_every_refused_shelf_name_says_the_limit(name, capsys):
    for args in (["capture", YT, "--shelf", name], ["has", YT, "--shelf", name],
                 ["queue", "add", YT, "--shelf", name], ["shelves", "move", name, "dQw4w9WgXcQ"],
                 *([["pack", "--shelf", name, "--output", "unused"], ["audit", "--shelf", name],
                    ["export", "--flat", "--shelf", name, "--output", "unused"]] if not name.strip() else [])):
        try:
            code = cli.main(args)
        except SystemExit as done:
            code = done.code
        out = capsys.readouterr()
        assert code == 2, args
        assert "1 to 64 characters" in out.err + out.out, args
    for tool, arguments in (("uoink_x", {"url": "https://x.com/a/status/20"}), ("uoink_has", {"urls": [YT]})):
        refused = tools.call_tool(tool, dict(arguments, shelf=name))
        assert refused["code"] == "invalid_shelf" and "1 to 64 characters" in refused["error"]
    with pytest.raises(Exception, match="1 to 64 characters"):
        connected_store._shelf(name)


def test_a_64_character_shelf_name_is_taken_whole():
    assert shelf_router.clean_shelf_name("x" * 64) == "x" * 64
