"""3.20 review fixes for agent X thread saves: the third-party thread answer
is untrusted, the time limit never reaches the cut-text fixes, re-saves keep
one item and never lose text, and retryable X failures say so.

Saved fixtures only. Never contacts the network.
"""
import copy
import json
import shutil
import subprocess
import urllib.error
from pathlib import Path

import pytest

import server
import source_subscriptions
import uoink_mcp_tools as tools
import x_extractor
import x_fulltext
from tests.test_shelf_hand_set import helper  # noqa: F401  (fixture)
from tests.test_x_agent_threads import (  # noqa: F401  (net is a fixture)
    FIRST, FIRST_URL, LAST, LAST_URL, LONG, SHORT, THREAD, fx_calls, net, saved_posts, switch, x_items)

SECOND, THIRD = THREAD["ids"][1], THREAD["ids"][2]


def fx_entry(post_id, *, parent=FIRST, text="Forged words.", **extra):
    entry = copy.deepcopy(THREAD["fxtwitter_posts"][SECOND])
    entry.update(id=post_id, url=f"https://x.com/example_thread/status/{post_id}", text=text,
                 raw_text={"text": text, "facets": []},
                 replying_to={"screen_name": "example_thread", "status": parent})
    entry.update(extra)
    return entry


def short_on_fx(state):
    """FxTwitter's copy of the short post, by the same account X names."""
    state["fx"][SHORT["tweet_id"]] = fx_entry(
        SHORT["tweet_id"], text=SHORT["syndication"]["text"], replying_to=None, replies=0,
        url=SHORT["url"], author={"screen_name": "example_brief", "name": "Example Brief",
                                  "id": "1900000000000000903"})


def syndication_calls(state):
    return [u for u in state["calls"] if u.startswith(x_extractor.SYNDICATION_URL)]


def everything_saved(helper, item_id):  # noqa: F811
    sidecar, _posts, corpus = saved_posts(helper, item_id)
    return json.dumps(sidecar) + corpus


# ---- decision 1: the thread answer is untrusted --------------------------------
def test_malformed_thread_entries_are_skipped_and_never_cached(net, helper):  # noqa: F811
    switch(net, True)
    evil = fx_entry("1900000000000032099", parent=LAST, text="EVIL-ID-STR")
    evil["id_str"] = "../../evil"
    net["thread_extra"] = [
        "not a post",
        fx_entry("1900000000000032090", parent=LAST, text="STRING-REPLYING-TO", replying_to="example_thread"),
        fx_entry("1900000000000032091", parent=LAST, text="LIST-REPLYING-TO", replying_to=[]),
        evil,
        fx_entry("01900000000000032002", parent=FIRST, text="LEADING-ZERO-COPY"),
        fx_entry("1900000000000032092", parent=LAST, text={"not": "a string"}),
        fx_entry("1900000000000032093", parent=LAST, text="HUGE " * 30000),
        fx_entry("abc", parent=LAST, text="LETTERS-ID"),
        fx_entry("1900000000000032094", parent=LAST, text="CASE-HANDLE",
                 author={"screen_name": "Example_Thread", "name": "Example Thread", "id": "1900000000000000902"}),
        fx_entry("1900000000000032095", parent=LAST, text="OTHER-ACCOUNT-ID",
                 author={"screen_name": "example_thread", "name": "Example Thread", "id": "1900000000000000999"}),
        fx_entry("1900000000000032096", parent="../../x", text="BAD-PARENT"),
    ]
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["ok"], saved
    assert saved["posts_saved"] == 4
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert [p["id"] for p in posts] == THREAD["ids"]
    text = everything_saved(helper, saved["item_id"])
    for marker in ("EVIL-ID-STR", "../../evil", "STRING-REPLYING-TO", "LIST-REPLYING-TO", "LEADING-ZERO-COPY",
                   "LETTERS-ID", "CASE-HANDLE", "OTHER-ACCOUNT-ID", "BAD-PARENT", "HUGE HUGE"):
        assert marker not in text, marker
    cached = set(x_extractor._fx_state["cache"])
    assert cached <= set(THREAD["ids"]) | {f"thread:{FIRST}"}, cached


def test_a_wholly_bad_thread_answer_saves_as_with_the_switch_off(net, helper):  # noqa: F811
    switch(net, True)
    net["thread_body"] = {"code": 200, "status": {"type": "status", "id": FIRST, "text": 7}, "thread": "junk"}
    net["fx"].pop(FIRST)  # and no good status answer to fall back on either
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["ok"], saved
    assert saved["posts_saved"] == 1 and saved["later_posts_checked"] is False
    assert saved["cut_off_reason"] == "long_post"  # X's own copy of the first post stays
    assert saved["notice"] and "FxTwitter" in saved["notice"]
    assert set(x_extractor._fx_state["cache"]) == set()


def test_an_entry_never_shadows_the_focal_status_or_poisons_another_post(net, helper):  # noqa: F811
    switch(net, True)
    hostile = fx_entry(FIRST, text="Twelve numbers HOSTILE-REPLACEMENT " * 20, replying_to=None)
    unrelated = fx_entry("1900000000000039999", parent=FIRST, text="UNRELATED",
                         author={"screen_name": "example_reader", "name": "R", "id": "1900000000000000904"})
    genuine = [THREAD["fxtwitter_posts"][i] for i in THREAD["ids"]]
    net["thread_body"] = {"code": 200, "status": THREAD["fxtwitter_posts"][FIRST],
                          "thread": [hostile, *genuine, unrelated], "author": genuine[0]["author"]}
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"].endswith("ROOT-FULL-END")
    assert "HOSTILE-REPLACEMENT" not in everything_saved(helper, saved["item_id"])
    assert "1900000000000039999" not in x_extractor._fx_state["cache"]


# ---- decision 3: assembly boundaries --------------------------------------------
def test_thread_fill_stops_at_another_authors_post_without_a_time_limit(net, helper, monkeypatch):  # noqa: F811
    clock = {"now": 0.0}
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock["now"])
    root = copy.deepcopy(THREAD["fxtwitter_posts"][FIRST])
    root["replying_to"] = {"screen_name": "example_reader", "status": "1900000000000031999"}
    net["fx"][FIRST] = root
    net["syndication"][LAST] = {k: v for k, v in THREAD["syndication"][LAST].items() if k != "parent"}
    switch(net, True)

    def slow(post_id):
        if post_id != LAST:
            clock["now"] += 61
    net["on_syndication"] = slow
    saved = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert saved["posts_saved"] == 4
    assert saved["cut_off_reason"] is None and saved["text_cut_off"] is None
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert posts[0]["missing_parent"]["reason"] == "outside same-author scope"


def test_thread_fill_reports_the_hop_cap_as_a_boundary(net, helper, monkeypatch):  # noqa: F811
    clock = {"now": 0.0}
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock["now"])
    monkeypatch.setattr(x_extractor, "MAX_THREAD_HOPS", 2)
    net["syndication"][LAST] = {k: v for k, v in THREAD["syndication"][LAST].items() if k != "parent"}
    switch(net, True)

    def slow(post_id):
        if post_id != LAST:
            clock["now"] += 61
    net["on_syndication"] = slow
    saved = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert saved["posts_saved"] == 3
    assert saved["cut_off_reason"] is None
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert posts[0]["missing_parent"]["reason"] == "ancestor limit reached"


def test_a_cycle_in_the_thread_answer_ends(net, helper):  # noqa: F811
    switch(net, True)
    looped = copy.deepcopy(THREAD["fxtwitter_posts"][FIRST])
    looped["replying_to"] = {"screen_name": "example_thread", "status": LAST}
    net["fx"][FIRST] = looped
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["ok"] and saved["posts_saved"] == 4


def test_branches_and_the_later_post_cap_are_named(net, helper, monkeypatch):  # noqa: F811
    switch(net, True)
    net["thread_extra"] = [fx_entry("1900000000000032010", parent=SECOND, text="A second reply to post two.")]
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["posts_saved"] == 4 and saved["cut_off_reason"] == "later_posts"
    assert saved["text_cut_off"] is None and "later posts" in saved["notice"]
    monkeypatch.setattr(x_extractor, "MAX_LATER_POSTS", 2)
    net["thread_extra"] = []
    switch(net, True)
    capped = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert capped["cut_off_reason"] == "later_posts"


def test_a_checked_single_post_keeps_a_true_scope_line(net, helper):  # noqa: F811
    short_on_fx(net)
    switch(net, True)
    saved = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    _sidecar, _posts, corpus = saved_posts(helper, saved["item_id"])
    assert "earlier and later posts in this thread" not in corpus
    assert "no later posts" in corpus


# ---- decision 2: time_limit stays out of the cut-text keys (budget test in test_x_agent_threads)

# ---- decision 4: keep_fuller ----------------------------------------------------
def test_handle_case_drift_keeps_the_same_item(net, helper):  # noqa: F811
    first = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    drifted = copy.deepcopy(SHORT["syndication"])
    drifted["user"]["screen_name"] = "Example_Brief"
    net["syndication"][SHORT["tweet_id"]] = drifted
    again = tools.call_tool("uoink_x", {"url": SHORT["url"].replace("example_brief", "Example_Brief")})
    assert again["ok"] and again["item_id"] == first["item_id"]
    assert len(x_items(helper)) == 1


def test_a_malformed_saved_sidecar_never_breaks_a_resave(net, helper):  # noqa: F811
    first = tools.call_tool("uoink_x", {"url": FIRST_URL})
    row = helper.get_yoink(first["item_id"])
    sidecar = json.loads(Path(row["sidecar_path"]).read_text(encoding="utf-8"))
    post = sidecar["metadata"]["x_capture"]["posts"][0]
    post.update(author={}, media=[{}], id=int(post["id"]))
    sidecar["metadata"]["x_capture"]["posts"].append({"id": "1900000000000032003", "text": None})
    Path(row["sidecar_path"]).write_text(json.dumps(sidecar), encoding="utf-8")
    again = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert again["ok"], again
    assert again["item_id"] == first["item_id"] and again["posts_saved"] == 1


def test_an_edited_post_takes_the_newer_text(net, helper):  # noqa: F811
    tools.call_tool("uoink_x", {"url": SHORT["url"]})
    edited = copy.deepcopy(SHORT["syndication"])
    edited["text"] = "Shipped it."
    net["syndication"][SHORT["tweet_id"]] = edited
    again = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    _sidecar, posts, _corpus = saved_posts(helper, again["item_id"])
    assert posts[0]["text"] == "Shipped it."


def test_a_later_post_the_thread_no_longer_lists_is_not_brought_back(net, helper):  # noqa: F811
    switch(net, True)
    tools.call_tool("uoink_x", {"url": FIRST_URL})
    net["thread_ids"] = THREAD["ids"][:3]  # the author deleted the last post
    switch(net, True)
    again = tools.call_tool("uoink_x", {"url": FIRST_URL})
    _sidecar, posts, corpus = saved_posts(helper, again["item_id"])
    assert [p["id"] for p in posts] == THREAD["ids"][:3]
    assert "THREAD-END" not in corpus


def test_an_equal_resave_never_lowers_later_posts_checked(net, helper):  # noqa: F811
    short_on_fx(net)
    switch(net, True)
    first = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    assert first["later_posts_checked"] is True
    switch(net, False)
    again = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    assert again["later_posts_checked"] is True
    sidecar, _posts, _corpus = saved_posts(helper, again["item_id"])
    assert sidecar["metadata"]["later_posts_checked"] is True


def test_saves_of_one_post_hold_the_cross_process_identity_lock(net, helper):  # noqa: F811
    held = source_subscriptions.CaptureLock.try_acquire(server.DATA_ROOT, server._x_save_lock_key(SHORT["tweet_id"]))
    assert held is not None
    try:
        busy = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    finally:
        held.release()
    assert busy["ok"] is False and busy["code"] == "busy" and busy["retryable"] is True
    assert x_items(helper) == []
    assert tools.call_tool("uoink_x", {"url": SHORT["url"]})["ok"]


# ---- decision 5: the Article case carries the keys everywhere ---------------------
def test_an_article_saved_through_capture_answers_the_completeness_keys(net, helper):  # noqa: F811
    case = json.loads((Path(__file__).parent / "fixtures" / "x_fulltext_cases.json")
                      .read_text(encoding="utf-8"))["cases"]["article_only"]
    net["syndication"][case["tweet_id"]] = case["syndication"]
    net["fx"][case["tweet_id"]] = case["fxtwitter"]["status"]
    switch(net, True)
    saved = tools.call_tool("uoink_url", {"url": f"https://x.com/example_author/status/{case['tweet_id']}"})
    assert saved["ok"], saved
    for key, value in (("text_cut_off", None), ("cut_off_reason", None), ("posts_saved", 1),
                       ("later_posts_checked", False), ("notice", None)):
        assert saved[key] == value, key


# ---- decision 6: the "looks cut" check ------------------------------------------------
def test_looks_cut_off_reads_entities_and_keeps_a_posts_own_mentions():
    cut = ("Tom &amp; Jerry &lt;3 " * 18).strip()  # 269 characters once unescaped, 395 as entities
    assert x_fulltext.looks_cut_off(cut)
    lead = "@alice_handle @bob_handle @carol_handle " + "word " * 47
    assert not x_fulltext.looks_cut_off(lead)  # a reply's leading handles do not count
    assert x_fulltext.looks_cut_off(lead, reply=False)  # a post's own handles do


def test_a_finished_embedded_parent_is_kept_without_a_request(net, helper):  # noqa: F811
    parent = dict(THREAD["syndication"][SECOND]["parent"], text=("A finished thought. " * 13).strip())
    net["syndication"][SECOND] = dict(THREAD["syndication"][SECOND], parent=parent)
    tools.call_tool("uoink_x", {"url": f"https://x.com/example_thread/status/{SECOND}"})
    assert [u for u in syndication_calls(net) if FIRST in u] == []


def test_a_cut_looking_parent_is_kept_when_its_refetch_fails(net, helper):  # noqa: F811
    net["syndication"][FIRST] = urllib.error.URLError("timed out")
    saved = tools.call_tool("uoink_x", {"url": f"https://x.com/example_thread/status/{SECOND}"})
    assert saved["ok"] and saved["posts_saved"] == 2


def test_an_embedded_parent_quoting_a_cut_post_is_asked_for(net, helper):  # noqa: F811
    quoted = {"id_str": "1900000000000034001", "text": "word " * 55,
              "user": {"name": "Q", "screen_name": "example_quoted"}}
    parent = dict(THREAD["syndication"][SECOND]["parent"], text="Read this one.", quoted_tweet=quoted)
    net["syndication"][SECOND] = dict(THREAD["syndication"][SECOND], parent=parent)
    tools.call_tool("uoink_x", {"url": f"https://x.com/example_thread/status/{SECOND}"})
    assert [u for u in syndication_calls(net) if f"id={FIRST}" in u]


# ---- decision 7: one constant limits the thread lookup ---------------------------------
def test_a_short_post_with_the_switch_on_makes_one_thread_request(net, helper):  # noqa: F811
    short_on_fx(net)
    switch(net, True)
    tools.call_tool("uoink_x", {"url": SHORT["url"]})
    assert [u.split("/2/")[1].split("/")[0] for u in fx_calls(net)] == ["thread"]


def test_the_lookup_can_be_limited_to_saves_that_already_needed_fxtwitter(net, helper, monkeypatch):  # noqa: F811
    monkeypatch.setattr(x_extractor, "THREAD_LOOKUP_ON_EVERY_SAVE", False)
    switch(net, True)
    tools.call_tool("uoink_x", {"url": SHORT["url"]})
    assert fx_calls(net) == []
    saved = tools.call_tool("uoink_x", {"url": LONG["url"]})
    assert len(fx_calls(net)) == 1 and saved["cut_off_reason"] is None


# ---- decision 8: retryable X failures ---------------------------------------------
@pytest.mark.parametrize("failure,code", [
    (urllib.error.HTTPError(x_extractor.SYNDICATION_URL, 429, "slow", {"Retry-After": "30"}, None), "rate_limited"),
    (urllib.error.URLError("timed out"), "network"),
])
def test_retryable_x_failures_say_so(net, helper, failure, code):  # noqa: F811
    net["syndication"][SHORT["tweet_id"]] = failure
    for tool in ("uoink_x", "uoink_url"):
        result = tools.call_tool(tool, {"url": SHORT["url"]})
        assert result["ok"] is False and result["code"] == code and result["retryable"] is True, (tool, result)


def test_a_deleted_post_stays_a_permanent_failure(net, helper):  # noqa: F811
    result = tools.call_tool("uoink_x", {"url": "https://x.com/example_brief/status/1900000000000033999"})
    # X's lookup answers 404 for refused posts too. X's embed also has no such
    # post, so the answer is certain.
    assert result["ok"] is False and result["code"] == "not_found" and result["retryable"] is False


# ---- decision 10: small review items -------------------------------------------------
def test_only_one_function_names_the_thread_lookup():
    import ast
    tree = ast.parse((Path(x_extractor.__file__)).read_text(encoding="utf-8"))
    users = {fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
             for node in ast.walk(fn) if isinstance(node, ast.Name) and node.id == "FXTWITTER_THREAD_URL"}
    assert users == {"fetch_fxtwitter_status"}


def test_js_video_rule_reads_statuses_and_any_case():
    if shutil.which("node") is None:
        pytest.skip("node not available")
    meta = {"has_video": True, "x_capture": {"posts": [
        {"id": "11", "url": "https://x.com/e/status/11", "media": []},
        {"id": "12", "url": "https://x.com/e/status/12", "media": [{"type": "video"}]}]}}
    urls = ["https://x.com/e/statuses/11", "https://x.com/e/STATUS/11", "https://x.com/e/status/10"]
    expected = ["" for _ in urls]
    assert [x_extractor.video_post_url(meta, u) for u in urls] == expected
    root = Path(__file__).resolve().parent.parent
    script = r"""
        const fs = require('node:fs'); const vm = require('node:vm');
        const cases = JSON.parse(process.argv[1]);
        const ui = {console}; vm.createContext(ui);
        vm.runInContext(fs.readFileSync('extension/lib/ui.js', 'utf8'), ui);
        const html = fs.readFileSync('assets/dashboard/index.html', 'utf8');
        const start = html.indexOf('    function xPostVideoUrl(data, url) {');
        const dash = {}; vm.createContext(dash);
        vm.runInContext(html.slice(start, html.indexOf('    function xSavedLabel', start)), dash);
        process.stdout.write(JSON.stringify(cases.map(([meta, url]) => [
          ui.UoinkUI.xVideoPostUrl(meta, url), dash.xPostVideoUrl({metadata: meta}, url)])));"""
    done = subprocess.run(["node", "-e", script, json.dumps([[meta, u] for u in urls])], cwd=root,
                          text=True, capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [["", ""] for _ in urls]


def test_cli_docs_name_time_limit_only_under_cut_off_reason():
    doc = (Path(__file__).resolve().parent.parent / "docs" / "cli.md").read_text(encoding="utf-8")
    section = doc.split("## X post saves", 1)[1].split("\n## ", 1)[0]
    row = next(line for line in section.splitlines() if line.startswith("| `text_cut_off`"))
    assert "time_limit" not in row and "long_post" in row
    assert "`later_posts`" in section
