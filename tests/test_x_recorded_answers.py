"""What X's services answered for one public video post on 2026-12-25,
recorded as they came, and what Uoink must make of them.

Uoink reads an X post from three services it does not control: X's post
lookup (closed to apps since 2026-12-18, HTTP 403), X's embed service
(publish.x.com/oembed) and t.co. The other X tests build their answers by
hand. These are the real ones, so a change in how Uoink reads them shows up
here. No test goes to the network: when X changes an answer again, record the
new one below and see what breaks.

Recorded for https://x.com/SpaceX/status/2108825295310475381 ("Liftoff!",
one 27-second video).
"""
from __future__ import annotations

import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import uoink_mcp_tools as tools  # noqa: E402
import x_extractor  # noqa: E402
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
