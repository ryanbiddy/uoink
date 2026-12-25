"""X stopped answering its public post lookup for apps on 2026-12-18 (HTTP 403
for every post). Saves then read X's documented embed service instead. Offline:
every answer here is made up, in the shapes X's services gave on 2026-12-24."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import server  # noqa: E402
import uoink_cli  # noqa: E402
import uoink_mcp_tools as tools  # noqa: E402
import x_extractor  # noqa: E402
from uoink_core import x_embed, x_evidence  # noqa: E402
from test_x_agent_threads import (  # noqa: E402,F401
    FIRST, LAST, LAST_URL, THREAD, helper, net, saved_posts, switch, x_items)

ID = "2131393448515105075"
QUOTED = "2131300000000000001"
URL = f"https://x.com/harbor_notes/status/{ID}"


def forbidden():
    return urllib.error.HTTPError(x_extractor.SYNDICATION_URL, 403, "Forbidden", {}, None)


def embed(post_id, words, *, handle="harbor_notes", name="Harbor Notes", day="December 11, 2026"):
    return {"url": f"https://x.com/{handle}/status/{post_id}", "author_name": name,
            "author_url": f"https://x.com/{handle}", "type": "rich", "version": "1.0",
            "html": f'<blockquote class="twitter-tweet" data-dnt="true"><p lang="en" dir="ltr">{words}</p>'
                    f'&mdash; {name} (@{handle}) <a href="https://x.com/{handle}/status/{post_id}?ref_src=twsrc">'
                    f'{day}</a></blockquote>\n\n'}


def tco(name, shown=None):
    return f'<a href="https://t.co/{name}">{shown or "https://t.co/" + name}</a>'


@pytest.fixture
def refused(net):  # noqa: F811
    """X refuses the lookup for every post, as it does now."""
    class Refuse(dict):
        def get(self, key, default=None):
            return dict.get(self, key, forbidden())
    net["syndication"] = Refuse()
    return net


def test_text_post_saves_from_the_embed(refused, helper):  # noqa: F811
    refused["embed"][ID] = embed(ID, 'Tides &amp; <a href="https://x.com/hashtag/boats">#boats</a> for '
                                     '<a href="https://x.com/sam?ref_src=x">@sam</a>:<br><br>* It&#39;s high at six')
    saved = tools.call_tool("uoink_x", {"url": URL, "shelf": "Harbor"})
    assert saved["ok"] and saved["completeness"] == "complete" and saved["missing"] == [], saved
    assert saved["shelf"] == "Harbor" and saved["posts_saved"] == 1 and saved["later_posts_checked"] is False
    assert "X's own embed" in saved["notice"] and "other posts were not saved" in saved["notice"]
    sidecar, posts, markdown = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"] == "Tides & #boats for @sam:\n\n* It's high at six"
    assert posts[0]["author"] == {"name": "Harbor Notes", "handle": "harbor_notes"}
    assert posts[0]["created_at"] == "2026-12-11T14:19:32.158Z"  # exact, from the post's id
    assert sidecar["url"] == URL and sidecar["extraction_engine"] == "x-embed"
    assert "It's high at six" in markdown and "from X's own embed" in markdown


def test_a_second_shelf_repeats_what_the_save_is_missing(refused, helper, capsys):  # noqa: F811
    """`capture` answers from the library here, without asking X again."""
    refused["embed"][ID] = embed(ID, "Tide tables")
    notices = []
    for shelf in ("Harbor", "Tides"):
        assert uoink_cli.main(["capture", URL, "--shelf", shelf]) == 0
        notices.append(json.loads(capsys.readouterr().out)["notice"])
        refused["embed"].clear()
    assert notices[0] == notices[1] and "X's own embed" in notices[0]


def test_the_item_id_is_the_one_xs_lookup_gave(net, helper):  # noqa: F811
    post = {"id_str": ID, "text": "Same words", "user": {"screen_name": "harbor_notes", "name": "Harbor Notes"}}
    net["syndication"][ID] = post
    before = tools.call_tool("uoink_x", {"url": URL})
    net["syndication"][ID] = forbidden()
    net["embed"][ID] = embed(ID, "Same words")
    after = tools.call_tool("uoink_x", {"url": URL})
    assert before["ok"] and after["item_id"] == before["item_id"] and len(x_items(helper)) == 1
    assert "kept the fuller copy" in after["notice"]


def test_a_video_post_is_named_by_its_media_link(refused, helper):  # noqa: F811
    refused["embed"][ID] = embed(ID, "Watch the tide " + tco("vid", "pic.twitter.com/vid"))
    refused["short"]["https://t.co/vid"] = f"https://twitter.com/harbor_notes/status/{ID}/video/1"
    result = x_extractor.extract_x_thread(URL)
    assert result["ok"] and result["metadata"]["has_video"] is True and result["images"] == []
    assert x_extractor.video_post_url(result["metadata"], URL) == URL


def test_a_photo_post_starts_no_video(refused):
    refused["embed"][ID] = embed(ID, tco("pic", "pic.twitter.com/pic"))
    refused["short"]["https://t.co/pic"] = f"https://twitter.com/harbor_notes/status/{ID}/photo/1"
    result = x_extractor.extract_x_thread(URL)
    assert result["ok"] and result["metadata"]["photo_count"] == 1 and not result["metadata"]["has_video"]
    assert x_extractor.video_post_url(result["metadata"], URL) == ""
    assert "gives no file address" in result["markdown"]


def test_a_media_link_that_does_not_answer_is_disclosed(refused):
    refused["embed"][ID] = embed(ID, "Watch " + tco("vid", "pic.twitter.com/vid"))
    refused["short"]["https://t.co/vid"] = urllib.error.URLError("timed out")
    result = x_extractor.extract_x_thread(URL)
    assert result["ok"] and "can't say whether the post has a video" in result["notice"]


def test_a_quoted_post_is_read_too(refused):
    refused["embed"][ID] = embed(ID, "This is right " + tco("quote"))
    refused["embed"][QUOTED] = embed(QUOTED, "The tide clock " + tco("qv"), handle="tide_clock", name="Tide Clock")
    refused["short"].update({"https://t.co/quote": f"https://twitter.com/31190770/status/{QUOTED}",
                             "https://t.co/qv": f"https://twitter.com/tide_clock/status/{QUOTED}/video/1"})
    result = x_extractor.extract_x_thread(URL)
    quote = result["metadata"]["x_capture"]["posts"][0]["quote"]
    assert quote["text"].startswith("The tide clock") and quote["author"]["handle"] == "tide_clock"
    assert x_extractor.video_post_url(result["metadata"], URL) == URL  # the quoted post's video


def test_a_quoted_post_that_is_gone_never_fails_the_save(refused):
    refused["embed"][ID] = embed(ID, "This is right " + tco("quote"))
    refused["short"]["https://t.co/quote"] = f"https://twitter.com/i/status/{QUOTED}"
    result = x_extractor.extract_x_thread(URL)
    assert result["ok"] and result["metadata"]["x_capture"]["posts"][0]["quote"]["id"] == QUOTED


def test_a_long_post_is_marked_cut_off(refused, helper):  # noqa: F811
    refused["embed"][ID] = embed(ID, "A long story about the harbor. " * 8 + "And then…" + tco("vid", "pic.twitter.com/vid"))
    refused["short"]["https://t.co/vid"] = f"https://twitter.com/harbor_notes/status/{ID}/photo/1"
    saved = tools.call_tool("uoink_x", {"url": URL})
    assert saved["cut_off_reason"] == "long_post" and saved["completeness"] == "partial", saved
    assert saved["missing"] == ["thread"]


def test_the_open_tab_still_completes_a_long_post(refused):
    start = "A long story about the harbor and its many boats. " * 5
    refused["embed"][ID] = embed(ID, start + "And…")
    whole = start + "And that is how the lighthouse got its second lamp."
    result = x_extractor.extract_x_thread(URL, dom_post={"id": ID, "text": whole})
    assert result["cut_off_reason"] is None and whole in result["markdown"]


def test_an_article_link_is_recognised(refused):
    refused["embed"][ID] = embed(ID, tco("art"))
    refused["short"]["https://t.co/art"] = "http://x.com/i/article/2131000000000000009"
    result = x_extractor.extract_x_thread(URL)
    assert result["cut_off_reason"] == "article"
    assert result["text_cut_off"]["open_url"] == "https://x.com/i/article/2131000000000000009"


def test_saving_again_keeps_the_richer_earlier_copy(net, helper):  # noqa: F811
    """A thread saved while X still answered keeps every post, photo and count."""
    first = tools.call_tool("uoink_x", {"url": LAST_URL})
    _side, before, _md = saved_posts(helper, first["item_id"])
    assert first["posts_saved"] == len(THREAD["ids"]) > 1
    last = THREAD["syndication"][LAST]
    net["syndication"] = {i: forbidden() for i in net["syndication"]}
    net["embed"][LAST] = embed(LAST, last["text"], handle=last["user"]["screen_name"], name=last["user"]["name"])
    again = tools.call_tool("uoink_x", {"url": LAST_URL})
    _side, after, _md = saved_posts(helper, again["item_id"])
    assert again["item_id"] == first["item_id"] and again["posts_saved"] == first["posts_saved"]
    volatile = {"providers", "provider_status", "disclosures"}
    assert [{k: v for k, v in post.items() if k not in volatile} for post in after] == [
        {k: v for k, v in post.items() if k not in volatile} for post in before]
    assert again["cut_off_reason"] == first["cut_off_reason"]


def test_fxtwitter_opt_in_still_walks_the_thread(net, helper):  # noqa: F811
    net["syndication"] = {i: forbidden() for i in net["syndication"]}
    for post_id in THREAD["ids"]:
        post = THREAD["syndication"].get(post_id) or net["fx"][post_id]
        user = post.get("user") or post["author"]
        net["embed"][post_id] = embed(post_id, post["text"], handle=user["screen_name"], name=user["name"])
    switch(net, True)
    saved = tools.call_tool("uoink_x", {"url": LAST_URL})
    _side, posts, _md = saved_posts(helper, saved["item_id"])
    assert [post["id"] for post in posts] == THREAD["ids"], saved


@pytest.mark.parametrize("status, code, retryable", [
    (404, "not_found", False), (403, "fetch_failed", False), (429, "rate_limited", True), (503, "busy", True)])
def test_embed_refusals_are_typed(refused, helper, status, code, retryable):  # noqa: F811
    refused["embed"][ID] = urllib.error.HTTPError(x_extractor.OEMBED_URL, status, "x", {"Retry-After": "40"}, None)
    for tool in ("uoink_x", "uoink_url"):
        result = tools.call_tool(tool, {"url": URL})
        assert (result["ok"], result["code"], result["retryable"]) == (False, code, retryable), result
        assert result["code"] in tools.SAVE_ERROR_CODES_BY_TOOL[tool]
        if status == 429:
            assert result["retry_after_seconds"] == 40


@pytest.mark.parametrize("kind", [429, 503, "network"])
def test_a_busy_lookup_is_retried_not_replaced(net, kind):  # noqa: F811
    """The lookup holds more than the embed, so a short outage waits for it."""
    net["syndication"][ID] = (urllib.error.URLError("timed out") if kind == "network" else
                              urllib.error.HTTPError(x_extractor.SYNDICATION_URL, kind, "x", {}, None))
    net["embed"][ID] = embed(ID, "words")
    with pytest.raises(x_extractor.XFetchError) as caught:
        x_extractor.fetch_post_json(ID)
    assert caught.value.kind in {"rate_limited", "busy", "network"}
    assert not any(url.startswith(x_extractor.OEMBED_URL) for url in net["calls"])


@pytest.mark.parametrize("answer", [
    {}, {"html": "<p>x</p>"}, embed("2131393448515105076", "another post"),
    dict(embed(ID, "x"), html="<blockquote>No paragraph</blockquote>"), ["list"]])
def test_an_odd_embed_answer_saves_nothing(refused, helper, answer):  # noqa: F811
    refused["embed"][ID] = answer
    result = tools.call_tool("uoink_x", {"url": URL})
    assert result["ok"] is False and result["code"] == "fetch_failed" and x_items(helper) == []


def test_links_are_followed_one_hop_and_capped(refused):
    names = [f"l{n}" for n in range(12)]
    refused["embed"][ID] = embed(ID, " ".join(tco(n) for n in names))
    refused["short"].update({f"https://t.co/{n}": "javascript:alert(1)" if n == "l0" else f"https://example.org/{n}"
                             for n in names})
    payload = x_extractor.fetch_embed_json(ID)
    asked = [url for url in refused["calls"] if url.startswith("https://t.co/")]
    assert len(set(asked)) == x_extractor.EMBED_LINKS_MAX
    hosts = {urllib.parse.urlsplit(url).hostname for url in refused["calls"]}
    assert hosts == {"publish.x.com", "t.co"}
    assert "javascript" not in json.dumps(payload["entities"])


def test_the_post_day_is_used_when_the_id_has_no_time():
    assert x_embed.parse(embed("20", "just setting up", day="March 21, 2006"), "20")["created_at"] == "2006-03-21"


def test_check_reads_the_words_without_following_links(refused):
    refused["embed"][ID] = embed(ID, "Watch the tide " + tco("vid"))
    facts = uoink_cli._check_x(ID)
    assert facts["alive"] is True and facts["author"] == "@harbor_notes"
    assert not any(url.startswith("https://t.co/") for url in refused["calls"])
    assert uoink_cli._check_x("2131393448515105099") == {
        "code": "not_found", "alive": False, "retryable": False,
        "error": "X has no public post at this link. It may be deleted, or its account may be protected or "
                 "suspended. Nothing was saved."}


def test_x_video_downloads_do_not_force_the_closed_lookup():
    assert not any("syndication" in part for part in server.YTDLP_CMD)


# ---- found in review: what a second, thinner answer must not undo ------------

def test_a_second_embed_whose_links_fail_keeps_the_first(refused, helper):  # noqa: F811
    refused["embed"][ID] = embed(ID, "Watch " + tco("quote") + " " + tco("vid", "pic.twitter.com/vid"))
    refused["embed"][QUOTED] = embed(QUOTED, "The tide clock", handle="tide_clock")
    refused["short"].update({"https://t.co/quote": f"https://twitter.com/i/status/{QUOTED}",
                             "https://t.co/vid": f"https://twitter.com/harbor_notes/status/{ID}/video/1"})
    first = tools.call_tool("uoink_x", {"url": URL, "shelf": "One"})
    before = saved_posts(helper, first["item_id"])[1][0]
    assert before["media"] and before["quote"] and len(before["expanded_links"]) == 2
    refused["short"].clear()
    again = tools.call_tool("uoink_x", {"url": URL})  # a shelf would reuse the copy without asking X
    after = saved_posts(helper, again["item_id"])[1][0]
    for key in ("media", "quote", "expanded_links", "text"):
        assert after[key] == before[key], key
    assert again["shelves"] == ["One"]


def test_a_thin_fxtwitter_answer_keeps_posts_and_counts(net, helper):  # noqa: F811
    first = tools.call_tool("uoink_x", {"url": LAST_URL})
    before = saved_posts(helper, first["item_id"])[1]
    likes = before[-1]["engagement"]["likes"]
    assert first["posts_saved"] > 1 and likes
    last = THREAD["syndication"][LAST]
    net["syndication"] = {i: forbidden() for i in net["syndication"]}
    net["embed"][LAST] = embed(LAST, last["text"], handle=last["user"]["screen_name"], name=last["user"]["name"])
    net["fx"] = {LAST: {"id": LAST, "text": last["text"],
                        "author": {"screen_name": last["user"]["screen_name"], "name": last["user"]["name"]}}}
    net["thread_ids"], net["thread_body"] = [LAST], {"code": 404}
    switch(net, True)
    again = tools.call_tool("uoink_x", {"url": LAST_URL})
    after = saved_posts(helper, again["item_id"])[1]
    assert [p["id"] for p in after] == [p["id"] for p in before]
    assert after[-1]["engagement"]["likes"] == likes and after[-1]["media"] == before[-1]["media"]


@pytest.mark.parametrize("old, new", [
    ("The last train leaves the city at 10:00", "The last train leaves the city at 9:30"),
    ("The last train leaves the city at 10:00 from the old harbor station", "The last train leaves the city at 9:30")])
def test_an_edit_to_the_last_words_takes_the_new_words(refused, helper, old, new):  # noqa: F811
    refused["embed"][ID] = embed(ID, old)
    tools.call_tool("uoink_x", {"url": URL})
    refused["embed"][ID] = embed(ID, new)
    again = tools.call_tool("uoink_x", {"url": URL})
    assert saved_posts(helper, again["item_id"])[1][0]["text"] == new


def test_a_cut_off_post_before_several_links_is_not_complete(refused, helper):  # noqa: F811
    refused["embed"][ID] = embed(ID, "A long story about the harbor. " * 8 + "And then… " + tco("quote") + " "
                                 + tco("vid", "pic.twitter.com/vid"))
    refused["short"].update({"https://t.co/quote": f"https://twitter.com/i/status/{QUOTED}",
                             "https://t.co/vid": f"https://twitter.com/harbor_notes/status/{ID}/photo/1"})
    saved = tools.call_tool("uoink_x", {"url": URL})
    assert (saved["completeness"], saved["cut_off_reason"]) == ("partial", "long_post")


def test_the_first_switch_sends_only_cut_off_posts(refused, helper):  # noqa: F811
    """Settings says the first FxTwitter switch asks about cut-off posts and Articles."""
    refused["embed"][ID] = embed(ID, "Hello")
    switch(refused, True, thread=False)
    assert tools.call_tool("uoink_x", {"url": URL})["ok"]
    assert not [url for url in refused["calls"] if "fxtwitter" in url]


@pytest.mark.parametrize("handle", ["bad\n# Injected", "a b"])
def test_an_answer_with_a_broken_address_is_refused(refused, handle):
    refused["embed"][ID] = dict(embed(ID, "words"), url=f"https://x.com/{handle}/status/{ID}")
    result = x_extractor.extract_x_thread(URL)
    assert result["ok"] is False and result["code"] == "fetch_failed"


@pytest.mark.parametrize("handle", ["x" * 60, "", "caf\u00e9"])
def test_an_odd_author_reaches_neither_the_link_nor_the_note(refused, handle):
    answer = dict(embed(ID, "words", name="Harbor\n# Injected"), author_url="not a link",
                  url=f"https://x.com/{handle or 'i'}/status/{ID}")
    refused["embed"][ID] = answer
    result = x_extractor.extract_x_thread(URL)
    post = result["metadata"]["x_capture"]["posts"][0]
    assert post["author"]["handle"] is None and post["url"] == f"https://x.com/i/status/{ID}"
    assert "\n# Injected" not in result["markdown"] and "\n" not in result["title"]


def test_a_link_to_someone_elses_video_is_just_a_link(refused):
    refused["embed"][ID] = embed(ID, "Look at " + tco("other"))
    refused["short"]["https://t.co/other"] = f"https://twitter.com/tide_clock/status/{QUOTED}/video/2"
    result = x_extractor.extract_x_thread(URL)
    assert result["metadata"]["has_video"] is False
    assert x_extractor.video_post_url(result["metadata"], URL) == ""
    assert result["links"][0]["href"] == f"https://x.com/tide_clock/status/{QUOTED}/video/2"


def test_a_video_attached_from_another_account_is_media(refused):
    """X shows its own media as pic.twitter.com/..., whoever posted it first."""
    refused["embed"][ID] = embed(ID, "Look at " + tco("other", "pic.twitter.com/other"))
    refused["short"]["https://t.co/other"] = f"https://twitter.com/tide_clock/status/{QUOTED}/video/1"
    assert x_extractor.extract_x_thread(URL)["metadata"]["has_video"] is True


@pytest.mark.parametrize("status", [500, 520, 521, 530, 599])
def test_every_server_error_is_busy(net, helper, status):  # noqa: F811
    net["embed"][ID] = embed(ID, "words")
    down = urllib.error.HTTPError(x_extractor.SYNDICATION_URL, status, "x", {}, None)
    net["syndication"][ID] = down
    result = tools.call_tool("uoink_x", {"url": URL})
    assert (result["ok"], result["code"], result["retryable"]) == (False, "busy", True)
    net["syndication"][ID] = forbidden()
    net["embed"][ID] = urllib.error.HTTPError(x_extractor.OEMBED_URL, status, "x", {}, None)
    result = tools.call_tool("uoink_x", {"url": URL})
    assert (result["ok"], result["code"], result["retryable"]) == (False, "busy", True)


@pytest.mark.parametrize("answer", [{}, {"id_str": "20", "text": "another post"}])
def test_an_answer_without_this_post_is_a_refusal(net, answer):  # noqa: F811
    net["syndication"][ID] = answer
    net["embed"][ID] = embed(ID, "the words")
    assert x_extractor.fetch_post_json(ID)["text"] == "the words"


def test_a_slow_link_never_outlasts_the_budget(refused, monkeypatch):
    clock = [0.0]
    asked = []
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock[0])

    def slow(link, *, timeout):
        asked.append(timeout)
        clock[0] += timeout
    monkeypatch.setattr(x_extractor, "_short_link_target", slow)
    refused["embed"][ID] = embed(ID, " ".join(tco(f"l{n}") for n in range(6)))
    x_extractor.fetch_embed_json(ID, timeout=9)
    assert clock[0] <= 9 and asked


def lose_the_lookup(net, *, fx=None):
    """X refuses every lookup; the last post of the fixture thread has an embed."""
    last = THREAD["syndication"][LAST]
    net["syndication"] = {i: forbidden() for i in net["syndication"]}
    net["embed"][LAST] = embed(LAST, last["text"], handle=last["user"]["screen_name"], name=last["user"]["name"])
    author = {"screen_name": last["user"]["screen_name"], "name": last["user"]["name"]}
    net["fx"] = {LAST: {"id": LAST, "text": last["text"], "author": author, **(fx or {})}}


def test_a_parent_without_an_author_keeps_the_earlier_posts(net, helper):  # noqa: F811
    first = tools.call_tool("uoink_x", {"url": LAST_URL})
    lose_the_lookup(net, fx={"replying_to": {"status": THREAD["ids"][-2]}})
    net["thread_body"] = {"code": 404}
    switch(net, True)
    again = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert again["posts_saved"] == first["posts_saved"] > 1


def test_a_thread_answer_without_its_list_checked_nothing(net, helper):  # noqa: F811
    first = tools.call_tool("uoink_x", {"url": LAST_URL})
    lose_the_lookup(net)
    net["thread_body"] = {"code": 200, "status": net["fx"][LAST], "author": net["fx"][LAST]["author"]}
    switch(net, True)
    again = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert again["posts_saved"] == first["posts_saved"] and again["later_posts_checked"] is False


def test_an_edit_beats_a_cached_fxtwitter_copy(refused, helper):  # noqa: F811
    old, new = ("The last train leaves the city at " + time for time in ("10:00", "9:30"))
    refused["embed"][ID] = embed(ID, old)
    refused["fx"][ID] = {"id": ID, "text": old, "likes": 5,
                         "author": {"screen_name": "harbor_notes", "name": "Harbor Notes"}}
    refused["thread_body"] = {"code": 200, "status": refused["fx"][ID], "thread": [refused["fx"][ID]],
                              "author": refused["fx"][ID]["author"]}
    switch(refused, True)
    first = tools.call_tool("uoink_x", {"url": URL})
    assert saved_posts(helper, first["item_id"])[1][0]["text_completeness"] == "complete"
    refused["embed"][ID] = embed(ID, new)
    # The embed has no counts, so the saved record stays whole and the answer says why.
    again = tools.call_tool("uoink_x", {"url": URL})
    post = saved_posts(helper, again["item_id"])[1][0]
    assert post["text"] == old and post["engagement"]["likes"] == 5
    assert "different words now" in again["notice"] and "remove this item" in again["notice"]


@pytest.mark.parametrize("old, new, gone", [
    ("Read " + tco("a"), "Read " + tco("b"), "example.org/a"),
    ("The tide tables for the whole year are here", tco("b"), "tide tables")])
def test_an_edited_link_replaces_the_old_one(refused, helper, old, new, gone):  # noqa: F811
    refused["short"].update({"https://t.co/a": "https://example.org/a", "https://t.co/b": "https://example.org/b"})
    refused["embed"][ID] = embed(ID, old)
    tools.call_tool("uoink_x", {"url": URL})
    refused["embed"][ID] = embed(ID, new)
    saved = tools.call_tool("uoink_x", {"url": URL})
    _side, posts, markdown = saved_posts(helper, saved["item_id"])
    assert [link["expanded_url"] for link in posts[0]["expanded_links"]] == ["https://example.org/b"]
    assert "example.org/b" in markdown and gone not in markdown


def test_a_video_the_embed_names_survives_a_photo_only_supplement(refused):
    refused["embed"][ID] = embed(ID, "Watch " + tco("vid", "pic.twitter.com/vid"))
    refused["short"]["https://t.co/vid"] = f"https://twitter.com/harbor_notes/status/{ID}/video/1"
    refused["fx"][ID] = {"id": ID, "text": "Watch", "author": {"screen_name": "harbor_notes"},
                         "media": {"photos": [{"type": "photo", "url": "https://pbs.twimg.com/media/a.jpg"}]}}
    refused["thread_body"] = {"code": 404}
    switch(refused, True)
    result = x_extractor.extract_x_thread(URL)
    assert x_extractor.video_post_url(result["metadata"], URL) == URL


def test_an_unread_last_link_never_makes_an_earlier_one_the_quote(refused):
    refused["embed"][ID] = embed(ID, "See " + tco("post") + " and " + tco("story"))
    refused["embed"][QUOTED] = embed(QUOTED, "A long story about the harbor. " * 8 + "And then…", handle="tide_clock")
    refused["short"]["https://t.co/post"] = f"https://twitter.com/tide_clock/status/{QUOTED}"
    refused["short"]["https://t.co/story"] = urllib.error.URLError("timed out")
    switch(refused, True, thread=False)
    result = x_extractor.extract_x_thread(URL)
    assert result["metadata"]["x_capture"]["posts"][0]["quote"] is None
    assert not [url for url in refused["calls"] if "fxtwitter" in url]


def test_a_lookup_answer_with_only_an_id_is_a_refusal(net):  # noqa: F811
    net["syndication"][ID] = {"id_str": ID}
    net["embed"][ID] = embed(ID, "the words")
    assert x_extractor.fetch_post_json(ID)["text"] == "the words"


def test_an_old_save_with_missing_fields_never_breaks_a_new_one(refused):
    refused["embed"][ID] = embed(ID, "Read this")
    fresh = x_extractor.extract_x_thread(URL)["metadata"]["x_capture"]["posts"][0]
    for odd in ({"id": ID, "text": "Read this"}, {"id": ID, "text": "Read this", "media": None, "quote": {"id": QUOTED}},
                {"id": ID, "text": "Read this", "expanded_links": [None, {"url": 5}], "engagement": None}):
        assert x_extractor._pick(fresh, odd) is odd


# ---- one record, whole: what #497's field-by-field merge got wrong ------------

def test_an_empty_thread_list_checked_nothing(net, helper):  # noqa: F811
    first = tools.call_tool("uoink_x", {"url": LAST_URL})
    lose_the_lookup(net)
    for listed in ([], [{"id": "5"}], None):
        x_extractor.reset_fxtwitter_state()
        net["thread_body"] = {"code": 200, "status": net["fx"][LAST], "thread": listed,
                              "author": net["fx"][LAST]["author"]}
        switch(net, True)
        again = tools.call_tool("uoink_x", {"url": LAST_URL})
        assert again["posts_saved"] == first["posts_saved"] > 1 and again["later_posts_checked"] is False


@pytest.mark.parametrize("words", ["Wait...", "Wait\u2026", "Wait\u2026 " + tco("a") + " " + tco("pic", "pic.twitter.com/pic")])
def test_a_short_post_that_ends_on_dots_stays_on_this_computer(refused, helper, words):  # noqa: F811
    refused["embed"][ID] = embed(ID, words)
    refused["short"].update({"https://t.co/a": "https://example.org/a",
                             "https://t.co/pic": f"https://twitter.com/harbor_notes/status/{ID}/photo/1"})
    switch(refused, True, thread=False)
    saved = tools.call_tool("uoink_x", {"url": URL})
    assert saved["ok"] and saved["cut_off_reason"] is None
    assert not [url for url in refused["calls"] if "fxtwitter" in url]


@pytest.mark.parametrize("old, new", [
    ("@old Thanks for the tip!", "@new Thanks for the tip!"),
    ("Read " + tco("a"), "Read " + tco("b"))])
def test_an_edit_seen_by_two_embeds_takes_the_new_copy_whole(refused, helper, old, new):  # noqa: F811
    refused["short"].update({"https://t.co/a": "https://example.org/status/123",
                             "https://t.co/b": "https://example.org/status/124"})
    refused["embed"][ID] = embed(ID, old)
    tools.call_tool("uoink_x", {"url": URL})
    refused["embed"][ID] = embed(ID, new)
    expected = x_extractor.extract_x_thread(URL)
    saved = tools.call_tool("uoink_x", {"url": URL})
    _side, posts, markdown = saved_posts(helper, saved["item_id"])
    assert posts == expected["metadata"]["x_capture"]["posts"]
    assert "@old" not in markdown and "status/123" not in markdown


RICH = {"id_str": ID, "text": "The pier at dusk", "user": {"screen_name": "harbor_notes", "name": "Harbor Notes"},
        "favorite_count": 9, "mediaDetails": [{"type": "photo", "ext_alt_text": "A pier",
                                               "media_url_https": "https://pbs.twimg.com/media/Abc123.jpg"}]}


@pytest.mark.parametrize("fx", [None, {"media": {"photos": [
    {"type": "photo", "url": "https://pbs.twimg.com/media/Abc123?format=jpg&name=large"}]}, "likes": 12}])
@pytest.mark.parametrize("words", ["The pier at dusk", "The pier at dawn", "The pier at dusk and the boats"])
def test_a_save_from_the_full_lookup_is_never_thinned(net, helper, fx, words):  # noqa: F811
    net["syndication"][ID] = RICH
    first = tools.call_tool("uoink_x", {"url": URL})
    _side, before, markdown = saved_posts(helper, first["item_id"])
    assert "A pier" in markdown and before[0]["engagement"]["likes"] == 9
    net["syndication"][ID] = forbidden()
    net["embed"][ID] = embed(ID, words)
    if fx:
        net["fx"][ID] = {"id": ID, "text": words, "author": {"screen_name": "harbor_notes", "name": "Harbor Notes"}, **fx}
        net["thread_ids"] = [ID]
        switch(net, True)
    again = tools.call_tool("uoink_x", {"url": URL})
    assert again["item_id"] == first["item_id"]
    assert saved_posts(helper, again["item_id"])[1] == before


def test_a_cut_off_save_takes_a_full_copy_that_holds_all_of_it(net, helper):  # noqa: F811
    start = "A long story about the harbor and its many boats. " * 5
    whole = start + "And that is how the lighthouse got its second lamp."
    refuse = embed(ID, start + "And\u2026")
    net["syndication"][ID] = forbidden()
    net["embed"][ID] = refuse
    first = tools.call_tool("uoink_x", {"url": URL})
    assert first["cut_off_reason"] == "long_post"
    net["fx"][ID] = {"id": ID, "text": whole, "likes": 4,
                     "author": {"screen_name": "harbor_notes", "name": "Harbor Notes"}}
    switch(net, True, thread=False)
    again = tools.call_tool("uoink_x", {"url": URL})
    post = saved_posts(helper, again["item_id"])[1][0]
    assert again["cut_off_reason"] is None and post["text"] == whole and post["engagement"]["likes"] == 4
    switch(net, False)
    third = tools.call_tool("uoink_x", {"url": URL})  # cut short again: the whole text stays
    assert saved_posts(helper, third["item_id"])[1][0] == post


# ---- one record, whole: the sequences found in review ------------------------

LONG = "A long story about the harbor and its many boats. " * 5


def resave(saved, **options):
    """What a second save of the link keeps, as the save route joins them."""
    merged = x_extractor.keep_fuller(x_extractor.extract_x_thread(URL, **options), saved)
    return merged, merged["metadata"]["x_capture"]["posts"][0]


def post_of(result):
    return result["metadata"]["x_capture"]["posts"][0]


def test_words_from_the_open_tab_survive_a_later_embed(refused):
    refused["embed"][ID] = embed(ID, LONG + "And\u2026")
    first = x_extractor.extract_x_thread(URL, dom_post={"id": ID, "text": LONG + "And the lamp was lit."})
    refused["embed"][ID] = embed(ID, "New words")
    again, post = resave(first)
    assert post == post_of(first) and "different words now" in again["notice"]


def test_a_link_that_does_not_answer_keeps_its_saved_address(refused):
    """The photo link still resolves, so only the website link is unread."""
    refused["embed"][ID] = embed(ID, "Tide tables " + tco("site") + " " + tco("pic", "pic.twitter.com/pic"))
    refused["short"].update({"https://t.co/site": "https://example.org/tides",
                             "https://t.co/pic": f"https://twitter.com/harbor_notes/status/{ID}/photo/1"})
    first = x_extractor.extract_x_thread(URL)
    del refused["short"]["https://t.co/site"]
    assert post_of(x_extractor.extract_x_thread(URL))["media"]
    assert resave(first)[1] == post_of(first)


@pytest.mark.parametrize("lost", ["site", "pic", "clip", "quoted", "deep", "deeppic"])
def test_any_one_link_that_does_not_answer_keeps_the_saved_record(refused, lost):
    """Each link in the post and in its quoted post fails alone."""
    refused["embed"][ID] = embed(ID, "Tides " + tco("site") + " " + tco("quoted") + " " + tco(
        "pic", "pic.twitter.com/pic") + " " + tco("clip", "pic.twitter.com/clip"))
    refused["embed"][QUOTED] = embed(QUOTED, "Clock " + tco("deep") + " " + tco("deeppic", "pic.twitter.com/deeppic"),
                                     handle="tide_clock")
    refused["short"].update({
        "https://t.co/site": "https://example.org/tides", "https://t.co/deep": "https://example.org/clock",
        "https://t.co/quoted": f"https://twitter.com/tide_clock/status/{QUOTED}",
        "https://t.co/pic": f"https://twitter.com/harbor_notes/status/{ID}/photo/1",
        "https://t.co/clip": f"https://twitter.com/harbor_notes/status/{ID}/video/1",
        "https://t.co/deeppic": f"https://twitter.com/tide_clock/status/{QUOTED}/photo/1"})
    first = x_extractor.extract_x_thread(URL)
    before = post_of(first)
    assert len(before["expanded_links"]) == 4 and len(before["quote"]["expanded_links"]) == 2
    del refused["short"][f"https://t.co/{lost}"]
    assert resave(first)[1] == before


def test_an_edit_that_only_removes_the_photo_takes_the_new_copy(refused):
    refused["embed"][ID] = embed(ID, "Tides " + tco("pic", "pic.twitter.com/pic"))
    refused["short"]["https://t.co/pic"] = f"https://twitter.com/harbor_notes/status/{ID}/photo/1"
    first = x_extractor.extract_x_thread(URL)
    assert post_of(first)["media"]
    refused["embed"][ID] = embed(ID, "Tides")
    assert resave(first)[1]["media"] == []


@pytest.mark.parametrize("start", [LONG, "Other words. " + LONG])
def test_a_cut_lookup_never_mixes_with_a_whole_embed(net, start):  # noqa: F811
    net["syndication"][ID] = forbidden()
    net["embed"][ID] = embed(ID, LONG + "And the lamp was lit.")
    first = x_extractor.extract_x_thread(URL)
    net["syndication"][ID] = dict(RICH, text=start + "And", truncated=True)
    again, post = resave(first)
    assert post == post_of(first)
    assert ("different words now" in again["notice"]) == (start != LONG)
    # A whole answer from the lookup that has the same words replaces it whole.
    net["syndication"][ID] = dict(RICH, text=LONG + "And the lamp was lit.")
    assert resave(first)[1] == post_of(x_extractor.extract_x_thread(URL))


def test_a_cut_edit_never_replaces_a_whole_copy(refused):
    refused["embed"][ID] = embed(ID, "Original complete words")
    first = x_extractor.extract_x_thread(URL)
    refused["embed"][ID] = embed(ID, LONG + "And\u2026")
    again, post = resave(first)
    assert post == post_of(first) and "different words now" in again["notice"]


def test_a_second_shelf_repeats_the_edit_warning(net, helper, capsys):  # noqa: F811
    net["syndication"][ID] = RICH
    tools.call_tool("uoink_x", {"url": URL, "shelf": "One"})
    net["syndication"][ID] = forbidden()
    net["embed"][ID] = embed(ID, "The pier at dawn")
    warned = tools.call_tool("uoink_x", {"url": URL, "shelf": "One"})["notice"]
    assert "different words now" in warned
    assert uoink_cli.main(["capture", URL, "--shelf", "Two"]) == 0
    assert json.loads(capsys.readouterr().out)["notice"] == warned


def test_an_ordinary_link_to_another_posts_video_keeps_its_address(refused):
    refused["embed"][ID] = embed(ID, "Watch this " + tco("other"))
    refused["short"]["https://t.co/other"] = f"https://twitter.com/tide_clock/status/{QUOTED}/video/1"
    first = x_extractor.extract_x_thread(URL)
    assert post_of(first)["expanded_links"] and not post_of(first)["media"]
    del refused["short"]["https://t.co/other"]
    assert resave(first)[1] == post_of(first)
