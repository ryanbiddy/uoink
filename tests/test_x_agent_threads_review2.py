"""3.20 second review of agent X thread saves: the thread answer is cleaned
by allowlist (nothing it sends reaches the library or the shared cache
unchecked), a 404 is not proof a post is gone, the account check needs the
account id, older saves merge, a short edit wins, and the save lock never
waits behind a video or lets the repair job write at the same time.

Saved fixtures only. Never contacts the network.
"""
import copy
import json
import urllib.error
from pathlib import Path

import pytest

import server
import source_subscriptions
import uoink_mcp_tools as tools
import x_extractor
import x_text_repair
from tests.test_shelf_hand_set import helper  # noqa: F401  (fixture)
from tests.test_x_agent_threads import (  # noqa: F401  (net is a fixture)
    FIRST, FIRST_URL, LAST, LAST_URL, SHORT, THREAD, fx_calls, net, saved_posts, switch, x_items)
from tests.test_x_agent_threads_review import fx_entry

THIRD = THREAD["ids"][2]
LATER = "1900000000000032050"


def everything_saved(helper, item_id):  # noqa: F811
    sidecar, _posts, corpus = saved_posts(helper, item_id)
    return json.dumps(sidecar, ensure_ascii=False) + corpus


def opens_through_the_helper(item_id, monkeypatch):
    """The helper's open-markdown action: refuses a file holding NUL."""
    opened, replies = [], []
    monkeypatch.setattr(server._platform, "open_in_os", lambda path: opened.append(path))
    handler = server.Handler.__new__(server.Handler)
    handler._send_json = lambda status, payload: replies.append((status, payload))
    handler._handle_yoink_open_markdown(f"/yoinks/{item_id}/open-markdown")
    return opened, replies


# ---- decision 1: the cleaner allowlists ------------------------------------------
def test_a_note_field_with_nul_and_html_never_reaches_the_library_or_cache(net, helper, monkeypatch):  # noqa: F811
    switch(net, True)
    entry = fx_entry(LATER, parent=LAST, text="hi")
    entry["note_tweet"] = {"text": "hi\x00<script>alert(1)</script>" + "A" * 100000}
    net["thread_extra"] = [entry]
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["ok"] and saved["posts_saved"] == 5, saved
    _sidecar, posts, corpus = saved_posts(helper, saved["item_id"])
    assert posts[-1]["id"] == LATER and posts[-1]["text"] == "hi"
    text = everything_saved(helper, saved["item_id"])
    assert "\x00" not in text and "<script>" not in text and "AAAAAAAAAA" not in text
    cached = x_extractor._fx_state["cache"][LATER][1]
    assert "note_tweet" not in cached and "\\u0000" not in json.dumps(cached)
    opened, replies = opens_through_the_helper(saved["item_id"], monkeypatch)
    assert len(opened) == 1 and replies == [(200, {"ok": True, "path": str(opened[0])})]


def test_the_reply_link_comes_only_from_the_cleaned_replying_to(net, helper):  # noqa: F811
    switch(net, True)
    entry = fx_entry(LATER, parent=LAST, text="Fifth post.")
    entry["in_reply_to_status_id_str"] = "../../evil"
    net["thread_extra"] = [entry]
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert posts[-1]["in_reply_to_id"] == LAST
    assert "../../evil" not in everything_saved(helper, saved["item_id"])


def test_a_quote_goes_through_the_same_cleaner(net, helper):  # noqa: F811
    switch(net, True)
    bad = fx_entry(LATER, parent=LAST, text="Bad quote.")
    bad["quote"] = {"id": "../../evil", "text": "quoted\x00" + "B" * 50000}
    good = fx_entry("1900000000000032051", parent=LATER, text="Good quote.")
    good["quote"] = fx_entry("1900000000000034002", text="A quoted\x07 post.", replying_to=None,
                             author={"screen_name": "example_quoted", "name": "Q", "id": "1900000000000000905"})
    net["thread_extra"] = [bad, good]
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    text = everything_saved(helper, saved["item_id"])
    assert "../../evil" not in text and "BBBBBBBBBB" not in text and "\x00" not in text
    assert posts[-2].get("quote") is None
    assert posts[-1]["quote"]["text"] == "A quoted post."


def test_names_are_one_line_and_text_loses_control_characters(net, helper):  # noqa: F811
    switch(net, True)
    entry = fx_entry(LATER, parent=LAST, text="line one\x07\nline two\x00 end\tok")
    entry["author"] = dict(entry["author"], name="Alice\n\n## injected " + "x" * 500)
    net["thread_extra"] = [entry]
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert posts[-1]["text"] == "line one\nline two end\tok"
    name = posts[-1]["author"]["name"]
    assert "\n" not in name and len(name) <= 200 and name.startswith("Alice ## injected")


# ---- decision 2: a 404 is not proof a post is gone --------------------------------
def test_a_404_on_a_parent_keeps_the_earlier_saved_posts(net, helper):  # noqa: F811
    net["syndication"][LAST] = {k: v for k, v in THREAD["syndication"][LAST].items() if k != "parent"}
    first = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert first["posts_saved"] == 4
    net["syndication"].pop(THIRD)  # X answers 404 for the parent now
    again = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert again["item_id"] == first["item_id"] and again["posts_saved"] == 4
    _sidecar, posts, _corpus = saved_posts(helper, again["item_id"])
    assert [p["id"] for p in posts] == THREAD["ids"]


def test_a_tombstone_parent_drops_the_earlier_saved_posts(net, helper):  # noqa: F811
    net["syndication"][LAST] = {k: v for k, v in THREAD["syndication"][LAST].items() if k != "parent"}
    tools.call_tool("uoink_x", {"url": LAST_URL})
    net["syndication"][THIRD] = {"__typename": "TweetTombstone"}
    again = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert again["posts_saved"] == 1


# ---- decision 3: same account needs the account id ---------------------------------
def test_a_matching_handle_without_the_account_id_is_skipped(net, helper):  # noqa: F811
    switch(net, True)
    no_id = fx_entry(LATER, parent=LAST, text="NO-ACCOUNT-ID")
    no_id["author"] = {"screen_name": "example_thread", "name": "Example Thread"}
    net["thread_extra"] = [no_id]
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["posts_saved"] == 4
    assert "NO-ACCOUNT-ID" not in everything_saved(helper, saved["item_id"])


def test_xs_account_id_is_read_from_id_when_id_str_is_missing(net, helper):  # noqa: F811
    root = copy.deepcopy(THREAD["syndication"][FIRST])
    root["user"] = {k: v for k, v in root["user"].items() if k != "id_str"}
    root["user"]["id"] = 1900000000000000902
    net["syndication"][FIRST] = root
    switch(net, True)
    other = fx_entry(LATER, parent=LAST, text="OTHER-ACCOUNT")
    other["author"] = dict(other["author"], id="1900000000000000999")
    net["thread_extra"] = [other]
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["posts_saved"] == 4
    assert "OTHER-ACCOUNT" not in everything_saved(helper, saved["item_id"])


# ---- decision 4: older saves merge -----------------------------------------------
def test_an_older_saved_post_without_optional_fields_still_merges(net, helper):  # noqa: F811
    switch(net, True)
    first = tools.call_tool("uoink_x", {"url": FIRST_URL})
    row = helper.get_yoink(first["item_id"])
    sidecar = json.loads(Path(row["sidecar_path"]).read_text(encoding="utf-8"))
    root = sidecar["metadata"]["x_capture"]["posts"][0]
    for key in ("expanded_links", "provider_status", "providers", "entities", "raw_text", "attachments",
                "media_extra", "quote_status", "media_status", "text_completeness_reason", "url"):
        root.pop(key, None)
    Path(row["sidecar_path"]).write_text(json.dumps(sidecar), encoding="utf-8")
    switch(net, False)
    again = tools.call_tool("uoink_x", {"url": FIRST_URL})
    _sidecar, posts, _corpus = saved_posts(helper, again["item_id"])
    assert posts[0]["text"].endswith("ROOT-FULL-END")


# ---- decision 5: a short fresh text wins ----------------------------------------
def test_a_short_complete_edit_replaces_a_long_stale_text(net, helper):  # noqa: F811
    old = copy.deepcopy(SHORT["syndication"])
    old["text"] = "Ok, the old announcement that was replaced."
    net["syndication"][SHORT["tweet_id"]] = old
    tools.call_tool("uoink_x", {"url": SHORT["url"]})
    new = copy.deepcopy(SHORT["syndication"])
    new["text"] = "Ok"
    net["syndication"][SHORT["tweet_id"]] = new
    again = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    _sidecar, posts, _corpus = saved_posts(helper, again["item_id"])
    assert posts[0]["text"] == "Ok"


# ---- review item: the save lock -------------------------------------------------
def test_a_video_download_of_the_bare_status_link_never_blocks_the_text_save(net, helper):  # noqa: F811
    video = source_subscriptions.CaptureLock.try_acquire(
        server.DATA_ROOT, server._manual_capture_key(f"https://x.com/i/status/{SHORT['tweet_id']}"))
    try:
        saved = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    finally:
        video.release()
    assert saved["ok"], saved


def test_a_busy_text_save_answers_before_any_request(net, helper):  # noqa: F811
    held = source_subscriptions.CaptureLock.try_acquire(server.DATA_ROOT, server._x_save_lock_key(SHORT["tweet_id"]))
    try:
        busy = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    finally:
        held.release()
    assert busy["ok"] is False and busy["code"] == "busy" and busy["retryable"] is True
    assert net["calls"] == [], "nothing was fetched only to be thrown away"


def test_the_repair_writer_takes_the_same_lock(net, helper):  # noqa: F811
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    row = helper.get_yoink(saved["item_id"])
    taken = []
    job = x_text_repair.RepairJob(data_root=server.DATA_ROOT, index_getter=lambda: helper,
                                  identity_lock=lambda r: taken.append(r["video_id"]) or server._x_repair_identity_lock(r))
    outcome = job._apply({"video_id": row["video_id"]}, {"kind": "thread", "records": {}})
    assert taken == [row["video_id"]] and outcome["outcome"] == "already_full"
    held = source_subscriptions.CaptureLock.try_acquire(server.DATA_ROOT, server._x_save_lock_key(FIRST))
    try:
        server._X_REPAIR_LOCK_WAIT_SEC, wait = 0.2, server._X_REPAIR_LOCK_WAIT_SEC
        blocked = job._apply({"video_id": row["video_id"]}, {"kind": "thread", "records": {}})
    finally:
        server._X_REPAIR_LOCK_WAIT_SEC = wait
        held.release()
    assert blocked["outcome"] == "failed"
    assert job_wired_with_the_lock()


def job_wired_with_the_lock():
    return server._get_x_text_repair_job()._identity_lock is not None


# ---- review item (e): transient X failures ----------------------------------------
@pytest.mark.parametrize("status,code", [(503, "busy"), (500, "busy"), (408, "network")])
def test_transient_x_http_errors_are_retryable(net, helper, status, code):  # noqa: F811
    net["syndication"][SHORT["tweet_id"]] = urllib.error.HTTPError(x_extractor.SYNDICATION_URL, status, "x", {}, None)
    result = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    assert result["code"] == code and result["retryable"] is True, result


def test_a_rate_limit_answers_its_wait_on_every_path(net, helper):  # noqa: F811
    net["syndication"][SHORT["tweet_id"]] = urllib.error.HTTPError(
        x_extractor.SYNDICATION_URL, 429, "slow", {"Retry-After": "30"}, None)
    for tool in ("uoink_x", "uoink_url"):
        result = tools.call_tool(tool, {"url": SHORT["url"]})
        assert result["code"] == "rate_limited" and result["retry_after_seconds"] == 30, (tool, result)


@pytest.mark.parametrize("field", ["raw_text", "note_tweet"])
def test_optional_text_is_bounded_and_contains_only_body_text(field):
    entry = fx_entry(LATER, text="base")
    entry[field] = {"text": "body\x00\nand\ttail", "unexpected": "discard me"}
    entry["other"] = "discard me"
    clean = x_extractor._clean_thread_entry(entry)
    assert clean[field] == {"text": "body\nand\ttail"}
    assert "other" not in clean
    for bad in ([], "x" * (x_extractor.MAX_POST_TEXT_CHARS + 1)):
        entry[field] = {"text": bad}
        clean = x_extractor._clean_thread_entry(entry)
        assert clean is None or field not in clean


def test_an_exact_handle_is_required_when_x_has_no_id(net, helper):
    root = copy.deepcopy(THREAD["syndication"][FIRST])
    root["user"].pop("id_str", None)
    net["syndication"][FIRST] = root
    switch(net, True)
    entry = fx_entry(LATER, parent=LAST)
    entry["author"].pop("id")
    net["thread_extra"] = [entry]
    assert tools.call_tool("uoink_x", {"url": FIRST_URL})["posts_saved"] == 5
    switch(net, True)
    entry["author"]["screen_name"] = entry["author"]["screen_name"].upper()
    assert tools.call_tool("uoink_x", {"url": FIRST_URL})["posts_saved"] == 4


@pytest.mark.parametrize("embedded", [False, True])
def test_a_tombstone_beats_third_party_and_embedded_copies(net, helper, embedded):
    second = THREAD["ids"][1]
    payload = copy.deepcopy(THREAD["syndication"][second])
    if not embedded:
        payload.pop("parent", None)
    net["syndication"][second] = payload
    net["syndication"][FIRST] = {"__typename": "TweetTombstone"}
    switch(net, not embedded)
    saved = tools.call_tool("uoink_x", {"url": f"https://x.com/example_thread/status/{second}"})
    _, posts, _ = saved_posts(helper, saved["item_id"])
    assert FIRST not in [post["id"] for post in posts]
    assert posts[0]["missing_parent"]["gone"] is True


@pytest.mark.parametrize("links", [None, {}, "absent"])
def test_original_sidecar_shape_keeps_its_saved_body(links):
    post = {"id": "300", "text": "real words", "author": {"name": "A", "handle": "example"},
            "media": [], "engagement": {}, "text_completeness": "complete",
            "capture_provider": "syndication"}
    if links != "absent":
        post["expanded_links"] = links
    restored = x_extractor._saved_post(post)
    assert restored and restored["text"] == "real words"


@pytest.mark.parametrize("complete,expected", [("complete", None), ("truncated", "Ok, an older full copy")])
def test_short_quoted_edits_and_known_short_truncations(complete, expected):
    fresh = {"text": "same", "quote": {"id": "2", "text": "Ok", "text_completeness": complete}}
    saved = {"text": "same", "quote": {"id": "2", "text": "Ok, an older full copy"}}
    merged = x_extractor._with_saved_text(fresh, saved)
    assert (merged["quote"]["text"] if merged else None) == expected


def test_thread_article_retains_its_body_without_unrecognized_fields():
    case = json.loads((Path(__file__).parent / "fixtures" / "x_fulltext_cases.json").read_text(encoding="utf-8"))
    entry = case["cases"]["article_only"]["fxtwitter"]["status"]
    entry["article"]["content"]["blocks"][0].update(text="An article\x00 paragraph", unused="discard me")
    clean = x_extractor._clean_thread_entry(entry)
    article = clean["article"]
    assert "discard me" not in json.dumps(article)
    markdown, images = x_extractor.x_fulltext.article_markdown(article)
    assert "An article paragraph" in markdown and "\x00" not in markdown
    assert "ARTICLE-BODY-END" in markdown and images


def test_invalid_focal_status_cannot_be_replaced_by_a_list_entry():
    candidate = fx_entry(FIRST)
    for invalid in (dict(candidate, id=LAST), dict(candidate, text=None)):
        assert x_extractor._thread_posts({"status": invalid, "thread": [candidate]}, FIRST) == []


def test_a_legacy_quote_without_expanded_links_still_merges():
    quote = x_extractor.x_evidence.shape(THREAD["syndication"][FIRST])
    quote.pop("expanded_links")
    outer = dict(x_extractor.x_evidence.shape(THREAD["syndication"][LAST]), quote=quote)
    restored = x_extractor._saved_post(outer)
    assert restored and restored["quote"]["text"] == quote["text"]


def test_status_fallback_also_requires_the_account_x_named(net, helper):
    switch(net, True)
    net["thread_body"] = {"code": 404}
    status = copy.deepcopy(net["fx"][FIRST])
    del status["author"]["id"]
    net["fx"][FIRST] = status
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    _, posts, _ = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"] == THREAD["syndication"][FIRST]["text"]


def test_direct_status_cache_stores_only_cleaned_records(net):
    switch(net, True)
    net["fx"][LATER] = fx_entry(LATER, text="one\x00two", extra="discard me")
    status = x_extractor.fetch_fxtwitter_status(LATER)
    assert status["text"] == "onetwo" and "extra" not in status
    assert x_extractor._fx_state["cache"][LATER][1] == status


def test_article_fallback_uses_the_same_account_check(net, helper):
    case = json.loads((Path(__file__).parent / "fixtures" / "x_fulltext_cases.json").read_text(encoding="utf-8"))
    article = case["cases"]["article_only"]
    switch(net, True)
    net["syndication"][article["tweet_id"]] = article["syndication"]
    status = article["fxtwitter"]["status"]
    status["author"].pop("id", None)
    net["fx"][article["tweet_id"]] = status
    saved = tools.call_tool("uoink_x", {"url": "https://x.com/example_author/status/" + article["tweet_id"]})
    assert saved["text_cut_off"]["reason"] == "article"
    assert helper.get_yoink(saved["item_id"])["source_type"] == "x_thread"


def test_resaving_300_after_a_404_for_200_keeps_100_without_refetching_it(net, helper):
    url = "https://x.com/example_thread/status/300"
    for post_id, parent in (("100", ""), ("200", "100"), ("300", "200")):
        net["syndication"][post_id] = {
            "id_str": post_id, "text": "Saved post " + post_id,
            "user": {"screen_name": "example_thread", "name": "Example Thread"},
            "in_reply_to_status_id_str": parent, "in_reply_to_screen_name": "example_thread" if parent else "",
        }
    first = tools.call_tool("uoink_x", {"url": url})
    assert first["posts_saved"] == 3
    del net["syndication"]["200"]
    asked = []
    net["on_syndication"] = asked.append
    again = tools.call_tool("uoink_x", {"url": url})
    assert again["item_id"] == first["item_id"] and asked == ["300", "200"]
    _, posts, markdown = saved_posts(helper, again["item_id"])
    assert [p["id"] for p in posts] == ["100", "200", "300"]
    assert all(p["text"] in markdown for p in posts)
