"""What X's services answered for public video posts on 2026-12-25,
recorded as they came, and what Uoink must make of them.

Uoink reads an X post from three services it does not control: X's post
lookup (closed to apps since 2026-12-18, HTTP 403), X's embed service
(publish.x.com/oembed) and t.co. The other X tests build their answers by
hand. These are the real ones, so a change in how Uoink reads them shows up
here. No test goes to the network: when X changes an answer again, record the
new one below and see what breaks.

Recorded for https://x.com/SpaceX/status/2108825295310475381 ("Liftoff!",
one 27-second video) and, at the end of the file, for a post with two videos.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import capture_queue  # noqa: E402
import server  # noqa: E402
import uoink_cli as cli  # noqa: E402
import uoink_mcp_tools as tools  # noqa: E402
import x_extractor  # noqa: E402
from test_agent_saves import media  # noqa: E402,F401
from test_x_agent_threads import helper, net, saved_posts, x_items  # noqa: E402,F401

ID = "2108825295310475381"
URL = f"https://x.com/SpaceX/status/{ID}"
# GET publish.x.com/oembed?url=...&omit_script=1&dnt=1 -> 200 application/json
EMBED = {
    "url": "https://x.com/SpaceX/status/2108825295310475381",
    "author_name": "SpaceX",
    "author_url": "https://x.com/SpaceX",
    "html": ("<blockquote class=\"twitter-tweet\" data-dnt=\"true\"><p lang=\"en\" dir=\"ltr\">Liftoff! "
             "<a href=\"https://t.co/U1JgK60VXM\">pic.twitter.com/U1JgK60VXM</a></p>&mdash; SpaceX (@SpaceX) "
             "<a href=\"https://x.com/SpaceX/status/2108825295310475381?ref_src=twsrc%5Etfw\">October 10, 2026</a>"
             "</blockquote>\n\n"),
    "width": 550, "height": None, "type": "rich", "cache_age": "3153600000",
    "provider_name": "X", "provider_url": "https://x.com", "version": "1.0",
}
# GET https://t.co/U1JgK60VXM -> 301, Location:
MEDIA_LINK = "https://t.co/U1JgK60VXM"
MEDIA_TARGET = "https://twitter.com/SpaceX/status/2108825295310475381/video/1"


def lookup_closed():
    # GET cdn.syndication.twimg.com/tweet-result?id=... -> 403 for every post
    return urllib.error.HTTPError(x_extractor.SYNDICATION_URL, 403, "Forbidden", {}, None)


@pytest.fixture
def recorded(net):  # noqa: F811
    net["syndication"][ID] = lookup_closed()
    net["embed"][ID] = dict(EMBED)
    net["short"][MEDIA_LINK] = MEDIA_TARGET
    return net


def test_the_recorded_post_saves_with_its_words_and_names_its_video(recorded, helper):  # noqa: F811
    saved = tools.call_tool("uoink_x", {"url": URL})
    assert saved["ok"] is True and saved["posts_saved"] == 1, saved
    # One post from the embed: the save says the rest of a thread was not checked.
    assert "X's own embed" in saved["notice"] and saved["later_posts_checked"] is False
    sidecar, posts, markdown = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"].startswith("Liftoff!")
    assert posts[0]["author"] == {"name": "SpaceX", "handle": "SpaceX"}
    assert posts[0]["created_at"] == "2026-10-10T07:41:45.138Z"  # from the post's id, not the embed's day
    assert sidecar["metadata"]["has_video"] is True
    # The video is fetched from this same post.
    assert x_extractor.video_post_url(sidecar["metadata"], URL) == URL
    assert "Liftoff!" in markdown


def test_the_closed_lookup_alone_never_fails_the_save(recorded):
    # The December 18 change: the lookup answers 403. The save must go on to the embed.
    result = x_extractor.extract_x_thread(URL)
    assert result["ok"] is True
    asked = [url for url in recorded["calls"]]
    assert any(url.startswith(x_extractor.SYNDICATION_URL) for url in asked)
    assert any(url.startswith(x_extractor.OEMBED_URL) for url in asked)


@pytest.mark.parametrize("embed_answer, code, retryable", [
    (urllib.error.HTTPError(x_extractor.OEMBED_URL, 403, "Forbidden", {}, None), "fetch_failed", False),
    (urllib.error.HTTPError(x_extractor.OEMBED_URL, 503, "Unavailable", {}, None), "busy", True),
    ({"errors": [{"message": "Sorry, you are not authorized to see this status."}]}, "fetch_failed", False),
    (dict(EMBED, html="<div>a new shape</div>"), "fetch_failed", False),
])
def test_when_the_embed_closes_or_changes_shape_nothing_is_saved_and_the_save_says_so(
        recorded, helper, embed_answer, code, retryable):  # noqa: F811
    recorded["embed"][ID] = embed_answer
    for tool in ("uoink_x", "uoink_url"):
        result = tools.call_tool(tool, {"url": URL})
        assert (result["ok"], result["code"], result["retryable"]) == (False, code, retryable), result
        assert result.get("error")
    assert x_items(helper) == []


def test_when_the_short_link_does_not_answer_the_words_are_saved_and_the_gap_is_named(recorded, helper):  # noqa: F811
    recorded["short"][MEDIA_LINK] = urllib.error.URLError("timed out")
    saved = tools.call_tool("uoink_x", {"url": URL})
    assert saved["ok"] is True, saved
    assert "can't say whether the post has a video" in saved["notice"]
    _sidecar, posts, _markdown = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"].startswith("Liftoff!")


# ---- a post with two videos -------------------------------------------------
# https://x.com/SpaceX/status/2135780179980992920: "Starship 43 landing burn
# and catch on Flight 16", videos of 65 and 27 seconds. The embed shows one
# media link for both. yt-dlp 2026.12.06 is what names them.

TWO = "2135780179980992920"
TWO_URL = f"https://x.com/SpaceX/status/{TWO}"
FIRST, SECOND = "2135778443207835648", "2135778482311340032"
TWO_EMBED = {
    "url": TWO_URL, "author_name": "SpaceX", "author_url": "https://x.com/SpaceX",
    "html": ("<blockquote class=\"twitter-tweet\" data-dnt=\"true\"><p lang=\"en\" dir=\"ltr\">Starship 43 landing "
             "burn and catch on Flight 16 <a href=\"https://t.co/zOn1p9yTOx\">pic.twitter.com/zOn1p9yTOx</a></p>"
             "&mdash; SpaceX (@SpaceX) <a href=\"https://x.com/SpaceX/status/2135780179980992920?ref_src="
             "twsrc%5Etfw\">December 23, 2026</a></blockquote>\n\n"),
    "width": 550, "height": None, "type": "rich", "cache_age": "3153600000",
    "provider_name": "X", "provider_url": "https://x.com", "version": "1.0",
}
TITLE = "SpaceX - Starship 43 landing burn and catch on Flight 16"
SAME = {"description": "Starship 43 landing burn and catch on Flight 16 https://t.co/zOn1p9yTOx",
        "uploader": "SpaceX", "uploader_id": "SpaceX", "uploader_url": "https://twitter.com/SpaceX",
        "channel_id": "34743251", "timestamp": 1798044650, "upload_date": "20261223", "view_count": 4831081,
        "like_count": 34556, "repost_count": 5616, "comment_count": 1003, "age_limit": 0, "tags": [],
        "extractor": "twitter", "extractor_key": "Twitter"}
VIDEO = dict(SAME, title=TITLE + " #1", display_id=TWO, subtitles={})
# yt-dlp --dump-single-json <post>, without the format lists: a playlist.
POST_ANSWER = dict(SAME, _type="playlist", id=TWO, title=TITLE, webpage_url=TWO_URL, original_url=TWO_URL,
                   playlist_count=2, entries=[
                       dict(VIDEO, id=FIRST, duration=65.44, webpage_url=TWO_URL, playlist_index=1, n_entries=2),
                       dict(VIDEO, id=SECOND, title=TITLE + " #2", duration=27.193, webpage_url=TWO_URL,
                            playlist_index=2, n_entries=2)])
# yt-dlp --no-playlist --dump-single-json <post>/video/2: one video, also titled "#1".
SECOND_ANSWER = dict(VIDEO, _type="video", id=SECOND, duration=27.193, webpage_url=TWO_URL + "/video/2",
                     original_url=TWO_URL + "/video/2")
NO_THIRD = f"ERROR: [twitter] {TWO}: Video #3 is unavailable\n"
_real_fetch_metadata = server._fetch_metadata


@pytest.fixture
def two_videos(net, media, monkeypatch):  # noqa: F811
    """The recorded post through the real metadata step. ``media`` stands in
    for the download. ``state["yt_dlp"]`` maps a link to what yt-dlp answers."""
    net["syndication"][TWO] = lookup_closed()
    net["embed"][TWO] = dict(TWO_EMBED)
    net["short"]["https://t.co/zOn1p9yTOx"] = f"https://twitter.com/SpaceX/status/{TWO}/video/1"
    net["yt_dlp"] = {f"{TWO_URL}/video/2": SECOND_ANSWER, f"{TWO_URL}/video/3": NO_THIRD}
    net["asked"] = []

    def run(cmd, **_kwargs):
        link = cmd[-1]
        net["asked"].append(link)
        # Without --no-playlist yt-dlp answers any link to this post with the playlist.
        answer = net["yt_dlp"].get(link) if "--no-playlist" in cmd else POST_ANSWER
        if isinstance(answer, str):
            raise subprocess.CalledProcessError(1, cmd, output="", stderr=answer)
        return subprocess.CompletedProcess(cmd, 0, json.dumps(answer), "")
    monkeypatch.setattr(server, "_run_subprocess", run)
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", lambda url, **_k: url)
    monkeypatch.setattr(server, "_fetch_metadata", _real_fetch_metadata)
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(server, "_run_extraction", stub_extraction(net))
    # CI has no ffmpeg, and the queue asks the real machine.
    monkeypatch.setattr(server._platform, "require_media", lambda: None)
    net["saves"] = []
    return net


def stub_extraction(net):
    """Stands in for the download, as ``media`` does, and leaves in the index what the real one leaves there."""
    def save(url, _interval, folder, *, topic, metadata, long_video_mode="full", **_kw):
        idx = server._get_index()
        net["saves"].append((url, metadata["id"], metadata["duration"]))
        existing = server._indexed_video_capture(url, metadata) or idx.get_yoink(metadata["id"])
        idx.upsert_yoink({
            "video_id": existing["video_id"] if existing else metadata["id"], "slug": folder.name, "topic": topic,
            # The library files an X video as x_thread, like the post's words, which have an x_ id.
            "title": metadata["title"], "source_type": "x_thread", "yoinked_at": server._now_iso(),
            "metadata_json": json.dumps({"url": url, "has_transcript_words": True,
                                         "duration_seconds": metadata["duration"]}),
            "corpus_path": str(folder / "clip.md"), "sidecar_path": str(folder / "clip.json")}, content="Offline video")
        return {"ok": True, "title": metadata["title"], "folder": str(folder), "video_slug": folder.name,
                "screenshot_count": 0}
    return save


def videos(helper):  # noqa: F811
    return {row_id for row_id in helper.all_video_ids() if not row_id.startswith("x_")}


NOTICE = "This post has 2 videos. Uoink saved the first one."


def test_the_first_of_two_videos_is_saved_whole_and_the_answer_says_so(two_videos, helper, capsys):  # noqa: F811
    assert cli.main(["capture", TWO_URL, "--full"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True and result["video_notice"] == NOTICE, result
    # 3.22.0 saved one item under the post's id, with no length.
    assert two_videos["saves"] == [(TWO_URL, FIRST, 65.44)]
    assert videos(helper) == {FIRST}
    assert result["x_text"]["video_id"].startswith("x_")


@pytest.mark.parametrize("words", [["capture", TWO_URL, "--full", "--text"], ["capture", TWO_URL + "/video/2", "--text"]])
def test_the_terminal_says_it(two_videos, helper, capsys, words):  # noqa: F811
    assert cli.main(words) == 0
    assert NOTICE in capsys.readouterr().out
    assert videos(helper) == {FIRST}


@pytest.mark.parametrize("detail", ["full", "light"])
def test_an_agent_is_told_and_saving_again_adds_no_item(two_videos, helper, detail):  # noqa: F811
    for _again in range(2):
        result = tools.call_tool("uoink_url", {"url": TWO_URL, "detail": detail})
        assert result["ok"] is True and result["partial"] is False
        assert videos(helper) == {FIRST}
    assert two_videos["saves"][0][1:] == (FIRST, 65.44)


def test_a_queued_save_says_it_in_its_result(two_videos, helper, monkeypatch):  # noqa: F811
    monkeypatch.setattr(capture_queue, "check_output", lambda _server: {"ok": True})
    monkeypatch.setattr(server, "DATA_ROOT", helper._path.parent)  # the queue opens index.db there itself
    assert capture_queue.add(server, [TWO_URL], None, "full", "normal")["ok"] is True
    capture_queue.worker_pass(server, "x")
    with helper.read_snapshot() as db:
        status, result = db.execute("SELECT status, result_json FROM pending_yoinks").fetchone()
    assert status == "queue:succeeded" and json.loads(result)["video_notice"] == NOTICE
    assert videos(helper) == {FIRST}


UNREAD = "ERROR: [twitter] HTTP Error 503: Service Unavailable\n"


@pytest.mark.parametrize("answers, notice", [
    ({2: SECOND_ANSWER}, NOTICE),
    ({2: "ERROR: [twitter] 1: Media #2 is not a video\n", 3: SECOND_ANSWER}, NOTICE),  # a photo between them
    ({}, None),  # the other one belongs to the post this one quotes
    ({2: UNREAD}, "X lists 2 videos with this post. Uoink saved the first one."),  # can't tell whose it is
])
def test_the_line_counts_only_what_is_known(two_videos, answers, notice):  # noqa: F811
    two_videos["yt_dlp"] = {f"{TWO_URL}/video/{n}": answers.get(n, NO_THIRD) for n in (2, 3, 4)}
    metadata = server._fetch_metadata(TWO_URL)
    assert (metadata["id"], metadata["duration"]) == (FIRST, 65.44)
    assert x_extractor.video_notice(metadata) == ({"video_notice": notice} if notice else {})


def test_a_gif_is_called_a_gif(two_videos):  # noqa: F811
    gif = dict(POST_ANSWER["entries"][1], formats=[{"url": "https://video.twimg.com/tweet_video/a.mp4"}])
    answer = dict(POST_ANSWER, entries=[POST_ANSWER["entries"][0], gif])
    metadata = x_extractor.first_video(answer, TWO_URL, lambda _link: SECOND_ANSWER)
    assert x_extractor.video_notice(metadata)["video_notice"].startswith("This post has 2 videos and GIFs. ")


def test_a_post_with_one_video_and_other_sites_are_left_alone():
    def no_look(_link):
        pytest.fail("looked again")
    one = dict(VIDEO, id=FIRST)
    assert x_extractor.first_video(one, TWO_URL, no_look) is one
    other = {"_type": "playlist", "extractor": "youtube:tab", "entries": [{"id": "a"}, {"id": "b"}]}
    assert x_extractor.first_video(other, "https://www.youtube.com/playlist?list=a", no_look) is other


@pytest.mark.parametrize("link, args", [
    (TWO_URL, ["--playlist-items", "1"]),
    (TWO_URL + "/video/2", ["--no-playlist"]),
    (TWO_URL + "/video/1", ["--playlist-items", "1"]),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", []),
])
def test_every_download_of_an_x_link_asks_for_one_video(link, args):
    assert x_extractor.video_args(link) == args


@pytest.mark.parametrize("handle", ["SpaceX", "i"])
def test_a_full_save_repairs_the_old_one_item_save_in_place(two_videos, helper, handle):  # noqa: F811
    old = f"https://x.com/{handle}/status/{TWO}"
    folder = server.DESKTOP_ROOT / "old"
    folder.mkdir(parents=True)
    (folder / "old.json").write_text(json.dumps({"video_id": TWO, "url": old}), encoding="utf-8")
    (folder / "metadata.json").write_text(json.dumps({"id": TWO, "webpage_url": old}), encoding="utf-8")
    (folder / "old.md").write_text("old", encoding="utf-8")
    helper.upsert_yoink({"video_id": TWO, "slug": "old", "topic": "X", "title": TITLE, "source_type": "x_thread",
                         "metadata_json": json.dumps({"url": old, "duration_seconds": 0.0}), "yoinked_at": "2026-12-25",
                         "corpus_path": str(folder / "old.md"), "sidecar_path": str(folder / "old.json")}, content="old")
    assert tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})["ok"] is True
    assert videos(helper) == {TWO}
    assert json.loads(helper.get_yoink(TWO)["metadata_json"])["duration_seconds"] == 65.44


@pytest.mark.parametrize("held, allowed", [
    ({"id": TWO}, True), ({"id": FIRST}, True), ({"id": SECOND}, False), ({"id": "1900000000000020001"}, False)])
def test_only_the_post_and_its_first_video_share_a_folder(two_videos, tmp_path, held, allowed):  # noqa: F811
    folder = tmp_path / "clip"
    folder.mkdir()
    (folder / "metadata.json").write_text(json.dumps(dict(held, webpage_url=TWO_URL)), encoding="utf-8")
    metadata = server._fetch_metadata(TWO_URL)
    if allowed:
        server._verify_video_capture_folder(folder, TWO_URL, metadata, video_id=FIRST)
    else:
        with pytest.raises(FileExistsError):
            server._verify_video_capture_folder(folder, TWO_URL, metadata, video_id=FIRST)


@pytest.mark.parametrize("path, name, call, plain", [
    ("extension/lib/extract.js", "pinnedMessage", "pinnedMessage(data, 'Saved to your library.')", "Saved to your library."),
    ("extension/lib/extract.js", "pinnedMessage", "pinnedMessage(data)", ""),
    ("assets/dashboard/index.html", "withVideoNotice", "withVideoNotice('Saved it.', data)", "Saved it."),
])
def test_the_extension_and_the_dashboard_pass_the_line_on(path, name, call, plain):
    source = (ROOT / path).read_text(encoding="utf-8")
    function = re.search(rf"^( +)function {name}\(.*?^\1}}$", source, re.DOTALL | re.MULTILINE)[0]
    for data, expected in (({"video_notice": NOTICE}, f"{plain} {NOTICE}".strip()), ({}, plain)):
        script = f"const data = {json.dumps(data)};\n{function}\nconsole.log({call});"
        done = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert done.stdout.rstrip("\n") == expected, done.stderr
