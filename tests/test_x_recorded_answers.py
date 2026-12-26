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
import subprocess
import sys
import urllib.error
from contextlib import nullcontext
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import capture_queue  # noqa: E402
import library_lookup  # noqa: E402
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
    """Stands in for the download, as ``media`` does, and leaves in the index
    what the real one leaves there: words, and the post's other videos."""
    def save(url, _interval, folder, *, topic, metadata, long_video_mode="full", **_kw):
        idx = server._get_index()
        net["saves"].append(url)
        if "before" in net:
            net["before"](url)
        side = {"transcript": [{"text": "Liftoff"}], "long_video_mode": long_video_mode,
                **x_extractor.post_videos_field(metadata)}
        existing = server._indexed_video_capture(url, metadata) or idx.get_yoink(metadata["id"])
        idx.upsert_yoink({
            "video_id": existing["video_id"] if existing else metadata["id"], "slug": folder.name, "topic": topic,
            # The library files an X video as x_thread, like the post's words, which have an x_ id.
            "title": metadata["title"], "source_type": "x_thread", "yoinked_at": server._now_iso(),
            "metadata_json": json.dumps({"url": url, **library_lookup.video_capture_facts(side)}),
            "corpus_path": str(folder / "clip.md"), "sidecar_path": str(folder / "clip.json")}, content="Offline video")
        if "after" in net:
            net["after"](url)
        return {"ok": True, "title": metadata["title"], "folder": str(folder), "video_slug": folder.name,
                "screenshot_count": 0}
    return save


def items(helper):  # noqa: F811
    return {row_id: helper.get_yoink(row_id) for row_id in helper.all_video_ids()}


def lookup(helper):  # noqa: F811
    with helper.read_snapshot() as db:
        answer = library_lookup.lookup_library([TWO_URL], data_root=server.DATA_ROOT, db=db)
    assert answer["ok"] is True, answer
    return answer["results"][0]


def test_each_video_of_a_post_is_its_own_item_beside_the_words(two_videos, helper, capsys):  # noqa: F811
    assert cli.main(["capture", TWO_URL, "--full", "--shelf", "Rockets"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True and result["partial"] is False, result
    text_id = result["x_text"]["video_id"]
    rows = items(helper)
    # The post's own id is not a video: 3.22.0 saved both under it, as one item.
    assert set(rows) == {text_id, FIRST, SECOND}
    assert {rows[i]["topic"] for i in rows} == {"Rockets"}
    assert result["item_id"] == FIRST
    videos = result["x_videos"]
    assert (videos["in_post"], videos["queued"], videos["failed"]) == (2, [], [])
    assert [(row["video_id"], row["url"]) for row in videos["saved"]] == [
        (FIRST, TWO_URL), (SECOND, TWO_URL + "/video/2")]
    assert "note" not in videos
    # The post's link finds all three.
    found = lookup(helper)
    assert found["saved"] and {row["item_id"] for row in found["items"]} == set(rows)


def test_the_terminal_names_the_second_video(two_videos, helper, capsys):  # noqa: F811
    assert cli.main(["capture", TWO_URL, "--full", "--text"]) == 0
    assert f"Also saved: {TITLE} #2 [{SECOND}]" in capsys.readouterr().out


def test_saving_the_post_again_adds_no_item(two_videos, helper):  # noqa: F811
    for _ in range(2):
        assert tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})["ok"] is True
        assert len(items(helper)) == 3


def test_a_second_video_that_fails_keeps_the_first_and_says_so(two_videos, helper, capsys):  # noqa: F811
    good = two_videos["yt_dlp"][f"{TWO_URL}/video/2"]
    two_videos["yt_dlp"][f"{TWO_URL}/video/2"] = "ERROR: [twitter] HTTP Error 503: Service Unavailable\n"
    code = cli.main(["capture", TWO_URL, "--full"])
    result = json.loads(capsys.readouterr().out)
    assert code in (cli.EXIT_PENDING, cli.EXIT_PARTIAL)
    assert result["ok"] is True and result["partial"] is True and result["code"] == "video_failed"
    assert result["partial_reason"].startswith("Saved 1 of this post's 2 videos")
    assert result["x_videos"]["failed"][0]["url"] == TWO_URL + "/video/2"
    text_id = result["x_text"]["video_id"]
    assert set(items(helper)) == {text_id, FIRST}
    # The library remembers the gap, and saving the post again closes it.
    found = lookup(helper)
    assert {row["item_id"]: row["missing"] for row in found["items"]}[text_id] == ["video"]
    two_videos["yt_dlp"][f"{TWO_URL}/video/2"] = good
    again = tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})
    assert again["partial"] is False and set(items(helper)) == {text_id, FIRST, SECOND}
    found = lookup(helper)
    assert {row["item_id"]: row["missing"] for row in found["items"]}[text_id] == []


def test_a_photo_between_the_videos_is_skipped(two_videos, helper):  # noqa: F811
    # X numbers a post's photos and videos together. yt-dlp's answer for a photo:
    two_videos["yt_dlp"] = {f"{TWO_URL}/video/2": f"ERROR: [twitter] {TWO}: Media #2 is not a video\n",
                            f"{TWO_URL}/video/3": dict(SECOND_ANSWER, webpage_url=TWO_URL + "/video/3")}
    result = tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})
    assert [row["url"] for row in result["x_videos"]["saved"]] == [TWO_URL, TWO_URL + "/video/3"]
    assert result["partial"] is False


def test_a_quoted_posts_video_is_named_and_not_saved(two_videos, helper):  # noqa: F811
    # yt-dlp lists it with the post, but no /video/N of this post reaches it.
    two_videos["yt_dlp"] = {f"{TWO_URL}/video/2": NO_THIRD.replace("#3", "#2"),
                            f"{TWO_URL}/video/3": NO_THIRD}
    two_videos["yt_dlp"][f"{TWO_URL}/video/4"] = NO_THIRD.replace("#3", "#4")
    result = tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})
    assert result["ok"] is True and result["partial"] is False
    assert len(result["x_videos"]["saved"]) == 1 and "save the quoted post" in result["x_videos"]["note"]


def test_the_link_of_the_second_video_saves_the_whole_post(two_videos, helper):  # noqa: F811
    result = tools.call_tool("uoink_url", {"url": TWO_URL + "/video/2", "detail": "full"})
    assert result["ok"] is True and result["item_id"] == FIRST, result
    assert set(items(helper)) == {result["x_text"]["video_id"], FIRST, SECOND}


@pytest.mark.parametrize("link", [
    TWO_URL + "/video/2", TWO_URL.removeprefix("https://"), TWO_URL.replace("x.com", "twitter.com") + "?s=20"])
def test_every_form_of_the_link_sent_to_the_video_route_saves_the_whole_post(two_videos, helper, link):  # noqa: F811
    handler = object.__new__(server.Handler)
    _, reply = server._handler_reply(handler, handler._handle_extract, {"url": link})
    assert reply["ok"] is True and set(items(helper)) == {FIRST, SECOND}
    assert [row["url"] for row in reply["x_videos"]["saved"]] == [TWO_URL, TWO_URL + "/video/2"]
    assert not any(key.startswith("x_post") for key in reply)


@pytest.mark.parametrize("link, number, args", [
    (TWO_URL, None, ["--playlist-items", "1"]),
    (TWO_URL + "/video/1", None, ["--playlist-items", "1"]),
    (TWO_URL + "/video/2", 2, ["--no-playlist"]),
    ("x.com/SpaceX/status/" + TWO + "/video/3?s=20", 3, None),
    (TWO_URL + "/video/5", None, ["--playlist-items", "1"]),
    ("https://example.test/status/1/video/2", None, []),
    ("https://www.youtube.com/watch?v=abcdefghijk", None, []),
])
def test_every_download_of_an_x_link_asks_for_one_video(link, number, args):
    assert x_extractor.later_video_number(link) == number
    if args is not None:
        assert x_extractor.video_args(link) == args


def test_the_two_titles_differ(two_videos):
    first, second = (server._fetch_metadata(link) for link in (TWO_URL, TWO_URL + "/video/2"))
    assert (first["id"], first["duration"], first["title"]) == (FIRST, 65.44, TITLE + " #1")
    assert first["x_post_videos"] == [{"id": FIRST, "number": 1}, {"id": SECOND, "number": 2}]
    assert (second["id"], second["duration"], second["title"]) == (SECOND, 27.193, TITLE + " #2")


def test_a_session_keeps_the_first_video_and_says_so(two_videos, helper, monkeypatch):  # noqa: F811
    session = {"session_id": "s1", "slug": "s1", "status": "open", "videos": []}
    monkeypatch.setattr(server, "_read_session", lambda _id: session)
    monkeypatch.setattr(server, "_write_session", lambda *_a: None)
    monkeypatch.setattr(server, "_session_folder", lambda slug: server.DESKTOP_ROOT / slug)
    monkeypatch.setattr(server.Handler, "_validate_session_id", lambda _self, _body: ("s1", None))
    handler = object.__new__(server.Handler)
    _, reply = server._handler_reply(handler, handler._handle_session_add, {"url": TWO_URL, "session_id": "s1"})
    assert reply["ok"] is True and len(session["videos"]) == 1, reply
    assert "2 videos and the session holds the first" in reply["notice"]


@pytest.mark.parametrize("held, allowed", [
    ({"id": TWO}, True),       # 3.22.0 saved both videos as one item, under the post's id
    ({"id": FIRST}, True),
    ({"id": SECOND}, False),   # another video of the post keeps its own folder
    ({"id": "1900000000000020001"}, False),
])
def test_a_new_save_repairs_the_old_item_and_touches_no_other(two_videos, tmp_path, held, allowed):
    folder = tmp_path / "clip"
    folder.mkdir()
    link = TWO_URL if held["id"] != SECOND else TWO_URL + "/video/2"
    (folder / "metadata.json").write_text(json.dumps(dict(held, webpage_url=link)), encoding="utf-8")
    metadata = server._fetch_metadata(TWO_URL)
    if allowed:
        server._verify_video_capture_folder(folder, TWO_URL, metadata, video_id=FIRST)
    else:
        with pytest.raises(FileExistsError):
            server._verify_video_capture_folder(folder, TWO_URL, metadata, video_id=FIRST)


# ---- a post with three videos, interrupted -----------------------------------

THIRD = "2135778490000000003"  # made up: X's answer for a third video, in the recorded shape
ALL = {FIRST, SECOND, THIRD}


@pytest.fixture
def three_videos(two_videos, helper, monkeypatch):  # noqa: F811
    third = dict(VIDEO, id=THIRD, title=TITLE + " #3", duration=9.0, webpage_url=TWO_URL, playlist_index=3)
    monkeypatch.setitem(POST_ANSWER, "entries", [*POST_ANSWER["entries"], third])
    two_videos["yt_dlp"][f"{TWO_URL}/video/3"] = dict(SECOND_ANSWER, id=THIRD, duration=9.0)
    monkeypatch.setattr(capture_queue, "check_output", lambda _server: {"ok": True})
    monkeypatch.setattr(server, "DATA_ROOT", helper._path.parent)  # the queue opens index.db there itself
    return two_videos


def videos(helper):  # noqa: F811
    return {item for item in items(helper) if not item.startswith("x_")}


def shelves(helper, item_id):  # noqa: F811
    with helper.read_snapshot() as db:
        row = db.execute("SELECT * FROM yoinks WHERE video_id=?", (item_id,)).fetchone()
    return set(library_lookup.row_shelves(dict(row, shelf=row["topic"])))


def queue_row(helper):  # noqa: F811
    with helper.read_snapshot() as db:
        (row,) = db.execute("SELECT * FROM capture_queue_rows").fetchall()
    return dict(row, result=json.loads(row["result_json"] or "{}"))


def due_now(helper):  # noqa: F811
    with helper.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET retry_after='2020-01-01T00:00:00'")


@pytest.mark.parametrize("stop_after", [1, 2, 3])
@pytest.mark.parametrize("asked", ["queue add", "retry queue"])
def test_an_interrupted_queued_save_ends_with_every_video_on_every_shelf(
        three_videos, helper, monkeypatch, stop_after, asked):  # noqa: F811
    class Killed(BaseException):
        """The process ends here: no handler may turn it into an answer."""
    blocked = server._is_youtube_block

    def not_caught(exc):
        if isinstance(exc, Killed):
            raise exc
        return blocked(exc)
    monkeypatch.setattr(server, "_is_youtube_block", not_caught)

    def kill(_url):
        if len(three_videos["saves"]) == stop_after:
            raise Killed
    if asked == "queue add":
        assert capture_queue.add(server, [TWO_URL], "Rockets", "full", "normal")["ok"] is True
        source_class = "x"
    else:
        assert tools.call_tool("uoink_x", {"url": TWO_URL})["ok"] is True
        pending_id = helper.enqueue_pending(TWO_URL, 30, "2020-01-01T00:00:00")
        with helper.write_transaction() as db:
            helper.remember_pending_shelf(db, pending_id, "Rockets")
        source_class = "video"
    pending_id = queue_row(helper)["pending_id"]
    with helper.write_transaction() as db:
        helper.remember_pending_shelf(db, pending_id, "Landings")
    three_videos["after"] = kill
    with pytest.raises(Killed):
        capture_queue.worker_pass(server, source_class)
    assert len(videos(helper)) == stop_after
    if stop_after < 3:  # the library says so before anything runs again
        assert lookup(helper)["complete"] is False
    del three_videos["after"]
    capture_queue.worker_pass(server, source_class)
    if queue_row(helper)["status"] == "failed":
        # A retry-queue row stopped while saving is reported, and Retry finishes it.
        assert asked == "retry queue" and "interrupted" in queue_row(helper)["last_error"]
        assert helper.retry_pending_now(queue_row(helper)["pending_id"])
        due_now(helper)
        capture_queue.worker_pass(server, source_class)
    assert videos(helper) == ALL
    row = queue_row(helper)
    assert row["status"] == "succeeded", row
    assert {video["video_id"] for video in row["result"]["x_videos"]["saved"]} == ALL
    assert row["result"]["x_videos"]["failed"] == row["result"]["x_videos"]["queued"] == []
    # The retry queue was asked for the videos, "queue add" for the whole post.
    for item in items(helper) if asked == "queue add" else ALL:
        assert {"Rockets", "Landings"} <= shelves(helper, item), item
    assert lookup(helper)["complete"] is True
    # Nothing that was already saved is fetched twice.
    assert sorted(three_videos["saves"]) == [TWO_URL, TWO_URL + "/video/2", TWO_URL + "/video/3"]


@pytest.mark.parametrize("again", ["capture", "queue add"])
def test_another_shelf_does_not_hide_a_missing_video(three_videos, helper, again):  # noqa: F811
    third = three_videos["yt_dlp"].pop(f"{TWO_URL}/video/3")
    three_videos["yt_dlp"][f"{TWO_URL}/video/3"] = "ERROR: [twitter] HTTP Error 503: Service Unavailable\n"
    first = tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full", "shelf": "Rockets"})
    assert first["partial"] is True and videos(helper) == {FIRST, SECOND}
    # Saving only the words again must not hide it either.
    assert tools.call_tool("uoink_x", {"url": TWO_URL})["ok"] is True
    assert all("video" in item["missing"] for item in lookup(helper)["items"])
    three_videos["yt_dlp"][f"{TWO_URL}/video/3"] = third
    if again == "capture":
        assert tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full", "shelf": "Landings"})["partial"] is False
    else:
        assert capture_queue.add(server, [TWO_URL], "Landings", "full", "normal")["results"][0]["status"] == "queued"
        capture_queue.worker_pass(server, "x")
        assert three_videos["saves"].count(TWO_URL) == 1
    assert videos(helper) == ALL and lookup(helper)["complete"] is True
    assert all("Landings" in shelves(helper, item) for item in videos(helper))
    # Whole now, so another shelf is only another shelf.
    assert capture_queue.add(server, [TWO_URL], "Third", "full", "normal")["results"][0]["status"] == "already_saved"


def test_one_video_that_fails_stops_no_other(three_videos, helper):  # noqa: F811
    def broken(url):
        if url == TWO_URL:
            raise RuntimeError("the download stopped")
    three_videos["before"] = broken
    result = tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})
    assert result["ok"] is True and result["partial"] is True and result["item_id"] == SECOND, result
    assert videos(helper) == {SECOND, THIRD}
    assert [row["url"] for row in result["x_videos"]["failed"]] == [TWO_URL]
    assert result["partial_reason"] == "Saved 2 of this post's 3 videos. Did not save: video 1."
    assert lookup(helper)["complete"] is False


def test_a_number_x_does_not_answer_for_is_listed_and_the_next_is_saved(three_videos, helper):  # noqa: F811
    three_videos["yt_dlp"][f"{TWO_URL}/video/2"] = "ERROR: [twitter] HTTP Error 503: Service Unavailable\n"
    result = tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})
    assert videos(helper) == {FIRST, THIRD} and result["partial"] is True
    assert [row["url"] for row in result["x_videos"]["failed"]] == [TWO_URL + "/video/2"]


def test_when_no_video_saves_the_words_say_so(three_videos, helper):  # noqa: F811
    three_videos["before"] = lambda _url: (_ for _ in ()).throw(RuntimeError("the download stopped"))
    result = tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})
    assert result["ok"] is True and result["partial"] is True and result["code"] == "video_failed"
    assert videos(helper) == set() and lookup(helper)["items"][0]["missing"] == ["video"]


def test_a_later_video_that_has_to_wait_queues_the_whole_post_once(
        three_videos, helper, media, monkeypatch, capsys):  # noqa: F811
    def ownership(url):
        busy = "Another save is running." if "/video/" in url else None
        return nullcontext(type(media)(**{**vars(media), "busy": busy}))
    free = server._manual_extraction_ownership
    monkeypatch.setattr(server, "_manual_extraction_ownership", ownership)
    assert cli.main(["capture", TWO_URL, "--full", "--shelf", "Rockets"]) == cli.EXIT_PENDING
    result = json.loads(capsys.readouterr().out)
    assert result["item_id"] == FIRST and result["partial"] is True, result
    row = queue_row(helper)  # one row, for the post
    assert row["url"] == TWO_URL
    assert [(v["url"], v["pending_id"]) for v in result["x_videos"]["queued"]] == [
        (TWO_URL + "/video/2", row["pending_id"]), (TWO_URL + "/video/3", row["pending_id"])]
    assert result["partial_reason"].endswith("Waiting in the retry queue: video 2, video 3.")
    monkeypatch.setattr(server, "_manual_extraction_ownership", free)
    due_now(helper)
    capture_queue.worker_pass(server, "video")
    assert queue_row(helper)["status"] == "succeeded"
    assert videos(helper) == ALL and three_videos["saves"].count(TWO_URL) == 1
    assert all("Rockets" in shelves(helper, item) for item in videos(helper))


def test_a_queued_failure_names_the_video(three_videos, helper):  # noqa: F811
    three_videos["yt_dlp"][f"{TWO_URL}/video/3"] = "ERROR: [twitter] HTTP Error 503: Service Unavailable\n"
    capture_queue.add(server, [TWO_URL], None, "full", "normal")
    capture_queue.worker_pass(server, "x")
    row = queue_row(helper)
    assert row["status"] in ("pending", "failed"), row
    assert "x_videos" in row["result"], row
    assert [video["url"] for video in row["result"]["x_videos"]["failed"]] == [TWO_URL + "/video/3"]
    assert "Did not save: video 3." in row["last_error"]
    assert "folder" not in json.dumps(row["result"])


def test_a_full_save_replaces_each_light_copy_once(three_videos, helper):  # noqa: F811
    assert tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "light"})["ok"] is True
    assert all(library_lookup.is_light_capture(helper.get_yoink(video)) for video in ALL)
    three_videos["saves"].clear()
    assert capture_queue.add(server, [TWO_URL], None, "full", "normal")["results"][0]["status"] == "queued"
    capture_queue.worker_pass(server, "x")
    assert queue_row(helper)["status"] == "succeeded", queue_row(helper)
    assert not any(library_lookup.is_light_capture(helper.get_yoink(video)) for video in ALL)
    assert len(three_videos["saves"]) == 3


def test_a_shelf_lookup_still_knows_the_videos_on_other_shelves(three_videos, helper):  # noqa: F811
    assert tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full", "shelf": "Rockets"})["ok"] is True
    server._reshelve([(SECOND, "Elsewhere")])
    with helper.read_snapshot() as db:
        found = library_lookup.lookup_library([TWO_URL], shelf="Rockets", data_root=server.DATA_ROOT, db=db)
    assert SECOND not in {item["item_id"] for item in found["results"][0]["items"]}
    assert found["results"][0]["complete"] is True


def test_the_videos_of_one_post_are_not_duplicates(three_videos, helper):  # noqa: F811
    assert tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})["ok"] is True
    with helper.read_snapshot() as db:
        rows = [dict(row, item_id=row["video_id"]) for row in db.execute("SELECT * FROM yoinks")]
    assert library_lookup._audit_duplicates(rows) == []


def old_one_item_save(helper, handle="SpaceX"):  # noqa: F811
    """What 3.22.0 made of the post: one item under the post's id, without a length."""
    folder = server.DESKTOP_ROOT / "old"
    folder.mkdir(parents=True)
    old = f"https://x.com/{handle}/status/{TWO}"
    (folder / "old.json").write_text(json.dumps({"video_id": TWO, "url": old}), encoding="utf-8")
    (folder / "metadata.json").write_text(json.dumps({"id": TWO, "webpage_url": old}), encoding="utf-8")
    (folder / "old.md").write_text("old", encoding="utf-8")
    helper.upsert_yoink({"video_id": TWO, "slug": "old", "topic": "X", "title": TITLE, "source_type": "x_thread",
                         "metadata_json": json.dumps({"url": old, "duration_seconds": 0.0}), "yoinked_at": "2026-12-25",
                         "corpus_path": str(folder / "old.md"), "sidecar_path": str(folder / "old.json")}, content="old")


def test_a_queued_save_repairs_the_old_one_item_save_once(three_videos, helper):  # noqa: F811
    assert tools.call_tool("uoink_x", {"url": TWO_URL, "video": False})["ok"] is True
    old_one_item_save(helper)
    for _again in range(2):
        assert capture_queue.add(server, [TWO_URL], None, "full", "normal")["ok"] is True
        capture_queue.worker_pass(server, "x")
        assert videos(helper) == {TWO, SECOND, THIRD} and lookup(helper)["complete"] is True
    assert sorted(three_videos["saves"]) == [TWO_URL, TWO_URL + "/video/2", TWO_URL + "/video/3"]


@pytest.mark.parametrize("handle", ["SpaceX", "i", "elonmusk"])
def test_the_old_one_item_save_is_found_under_any_handle(two_videos, helper, handle):  # noqa: F811
    old_one_item_save(helper, handle)
    metadata = server._fetch_metadata(TWO_URL)
    assert server._indexed_video_capture(TWO_URL, metadata)["video_id"] == TWO
    second = server._fetch_metadata(TWO_URL + "/video/2")
    assert server._indexed_video_capture(TWO_URL + "/video/2", second) is None
    # A failed repair leaves it as it was, so the first video is still missing.
    two_videos["before"] = lambda url: (_ for _ in ()).throw(RuntimeError("no")) if url == TWO_URL else None
    assert tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})["partial"] is True
    assert videos(helper) == {TWO, SECOND} and lookup(helper)["complete"] is False
    del two_videos["before"]
    # Repaired in place, it is the first video of the two.
    assert tools.call_tool("uoink_url", {"url": TWO_URL, "detail": "full"})["partial"] is False
    assert videos(helper) == {TWO, SECOND} and lookup(helper)["complete"] is True
