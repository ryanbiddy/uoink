"""3.20: an agent saving an X thread gets the whole thread, or is told plainly
what is missing and how to get it.

The agent path (`uoink_x`, and `uoink capture` / `uoink_url` through
/extract/any) saves through the real handlers here, over saved fixtures in
the shapes X's syndication endpoint and FxTwitter's v2 status and thread
lookups answer with. Never contacts the network.
"""
import json
import socket
import urllib.error
import urllib.parse
from dataclasses import replace
from pathlib import Path

import pytest

import server
import uoink_cli as cli
import uoink_mcp_tools as tools
import x_extractor
from tests.test_shelf_hand_set import helper  # noqa: F401  (fixture)

CASES = json.loads((Path(__file__).parent / "fixtures" / "x_thread_cases.json").read_text(encoding="utf-8"))
LONG, SHORT, THREAD = CASES["long_post"], CASES["short_post"], CASES["self_thread"]
FIRST, LAST = THREAD["ids"][0], THREAD["ids"][-1]
FIRST_URL = f"https://x.com/{THREAD['handle']}/status/{FIRST}"
LAST_URL = f"https://x.com/{THREAD['handle']}/status/{LAST}"
FX = "https://api.fxtwitter.com/"


class _Resp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, amount=-1):
        return self._body if amount is None or amount < 0 else self._body[:amount]


@pytest.fixture
def net(monkeypatch, helper):  # noqa: F811
    """Answers X and FxTwitter from the fixtures by URL and records each
    request. ``state["switch"]`` is the FxTwitter setting."""
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("DNS access"))
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("network access"))
    monkeypatch.setattr(tools, "_backend", server)
    for name in ("uoink_x", "uoink_url"):
        monkeypatch.setitem(tools.TOOL_REGISTRY, name, replace(tools.TOOL_REGISTRY[name], rate_limiter=None))
    x_extractor.reset_fxtwitter_state()
    syndication = {LONG["tweet_id"]: LONG["syndication"], SHORT["tweet_id"]: SHORT["syndication"],
                   **THREAD["syndication"]}
    fx = {LONG["tweet_id"]: LONG["fxtwitter_status"], **THREAD["fxtwitter_posts"]}
    state = {"calls": [], "syndication": syndication, "fx": fx, "on_syndication": None,
             "thread_ids": list(THREAD["ids"]), "thread_extra": [], "thread_body": None,
             # X's embed answers by post id, and where each t.co link points.
             "embed": {}, "short": {}}

    def urlopen(request, timeout=None, **_kwargs):
        url = request.full_url
        state["calls"].append(url)
        if url.startswith(x_extractor.SYNDICATION_URL):
            post_id = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["id"][0]
            if state["on_syndication"]:
                state["on_syndication"](post_id)
            answer = state["syndication"].get(post_id)
            if answer is None:
                raise urllib.error.HTTPError(url, 404, "fixture", {}, None)
            if isinstance(answer, BaseException):
                raise answer
            return _Resp(answer)
        if url.startswith(FX):
            kind, post_id = urllib.parse.urlsplit(url).path.split("/")[2:4]
            if kind == "thread" and state["thread_body"] is not None:
                return _Resp(state["thread_body"])
            if post_id not in state["fx"]:
                raise urllib.error.HTTPError(url, 404, "fixture", {}, None)
            body = {"code": 200, "status": state["fx"][post_id]}
            if kind == "thread":
                same = state["thread_ids"] if post_id in THREAD["ids"] else [post_id]
                body["thread"] = [state["fx"][i] for i in same]
                if post_id in THREAD["ids"]:  # another person's reply never joins the save
                    body["thread"].append(state["fx"][THREAD["other_reply_id"]])
                body["thread"] += state["thread_extra"]
                body["author"] = state["fx"][post_id]["author"]
            return _Resp(body)
        if url.startswith(x_extractor.OEMBED_URL):
            link = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["url"][0]
            answer = state["embed"].get(link.rsplit("/", 1)[-1])
            if answer is None:
                raise urllib.error.HTTPError(url, 404, "fixture", {}, None)
            if isinstance(answer, BaseException):
                raise answer
            return _Resp(answer)
        if url.startswith("https://t.co/"):
            target = state["short"].get(url)
            if isinstance(target, BaseException):
                raise target
            raise urllib.error.HTTPError(url, 301 if target else 404, "fixture",
                                         {"Location": target} if target else {}, None)
        pytest.fail(f"unexpected request {url}")
    monkeypatch.setattr(x_extractor, "_urlopen", urlopen)
    switch(state, False)
    yield state
    x_extractor.reset_fxtwitter_state()


def switch(state, on, *, thread=True):
    settings = {"x_text_capture_enabled": True, "fxtwitter_enrichment_enabled": on,
                "fxtwitter_thread_lookup": on and thread}
    server.SETTINGS_PATH.write_text(json.dumps(settings), encoding="utf-8")
    state["calls"].clear()
    x_extractor.reset_fxtwitter_state()


def fx_calls(state):
    return [url for url in state["calls"] if url.startswith(FX)]


def saved_posts(helper, item_id):  # noqa: F811
    row = helper.get_yoink(item_id)
    sidecar = json.loads(Path(row["sidecar_path"]).read_text(encoding="utf-8"))
    return sidecar, sidecar["metadata"]["x_capture"]["posts"], Path(row["corpus_path"]).read_text(encoding="utf-8")


def x_items(helper):  # noqa: F811
    return [vid for vid in helper.all_video_ids() if vid.startswith("x_")]


# ---- (a) a single long post ---------------------------------------------------
def test_long_post_saves_its_full_text_with_the_opt_in(net, helper):  # noqa: F811
    switch(net, True)
    saved = tools.call_tool("uoink_x", {"url": LONG["url"]})
    assert saved["ok"], saved
    assert saved["posts_saved"] == 1
    assert saved["text_cut_off"] is None and saved["cut_off_reason"] is None and saved["notice"] is None
    _sidecar, posts, corpus = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"].endswith("LONG-POST-END") and posts[0]["text_completeness"] == "complete"
    assert "LONG-POST-END" in corpus
    assert len(fx_calls(net)) == 1, "one FxTwitter request per save"


def test_long_post_without_the_opt_in_says_it_is_cut_off_and_how_to_fix_it(net, helper):  # noqa: F811
    saved = tools.call_tool("uoink_x", {"url": LONG["url"]})
    assert saved["ok"], saved
    assert fx_calls(net) == [], "FxTwitter stays off by default"
    assert saved["posts_saved"] == 1
    assert saved["cut_off_reason"] == "long_post"
    assert saved["text_cut_off"] == {"reason": "long_post", "open_url": LONG["url"]}
    assert "Uoink this post" in saved["notice"] and "FxTwitter" in saved["notice"]
    assert "—" not in saved["notice"] and ";" not in saved["notice"]
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"] == LONG["syndication"]["text"]


# ---- (b) a self-thread saved from its first post ---------------------------------
def test_first_post_link_saves_every_later_post_by_the_author(net, helper):  # noqa: F811
    switch(net, True)
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["ok"], saved
    assert saved["posts_saved"] == 4 and saved["later_posts_checked"] is True
    assert saved["cut_off_reason"] is None and saved["notice"] is None
    _sidecar, posts, corpus = saved_posts(helper, saved["item_id"])
    assert [p["id"] for p in posts] == THREAD["ids"]
    assert posts[0]["text"].endswith("ROOT-FULL-END")
    assert "THREAD-END" in corpus and "OTHER-AUTHOR" not in corpus
    assert "earlier and later posts in this thread" in corpus
    assert len(fx_calls(net)) == 1 and sum(u.startswith(x_extractor.SYNDICATION_URL) for u in net["calls"]) == 1


def test_first_post_link_without_the_opt_in_says_later_posts_were_not_checked(net, helper):  # noqa: F811
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["ok"], saved
    assert fx_calls(net) == []
    assert saved["posts_saved"] == 1 and saved["later_posts_checked"] is False
    assert saved["cut_off_reason"] == "long_post"  # the first post itself is a long post
    assert "Uoink this post" in saved["notice"]


def test_short_root_without_the_opt_in_names_the_later_posts_gap(net, helper):  # noqa: F811
    net["syndication"][FIRST] = dict(THREAD["syndication"][FIRST], text="A short opener with replies below.")
    net["syndication"][FIRST].pop("note_tweet")
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["text_cut_off"] is None and saved["cut_off_reason"] is None
    assert "later posts" in saved["notice"] and "last post" in saved["notice"]


# ---- (c) a self-thread saved from its last post ----------------------------------
def test_last_post_link_saves_the_whole_chain_without_the_opt_in(net, helper):  # noqa: F811
    saved = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert saved["ok"], saved
    assert fx_calls(net) == []
    assert saved["posts_saved"] == 4
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert [p["id"] for p in posts] == THREAD["ids"]
    assert saved["cut_off_reason"] == "long_post"  # X cut the first post short


def test_last_post_link_with_the_opt_in_completes_every_post_in_one_request(net, helper):  # noqa: F811
    switch(net, True)
    saved = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert saved["posts_saved"] == 4 and saved["cut_off_reason"] is None
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"].endswith("ROOT-FULL-END")
    assert len(fx_calls(net)) == 1, "the thread answer completes the earlier posts too"


# ---- (d) an X Article link -------------------------------------------------------
def test_article_link_says_it_needs_the_browser(net, helper):  # noqa: F811
    switch(net, True)
    result = tools.call_tool("uoink_x", {"url": CASES["article_link"]["url"]})
    assert result["ok"] is False and result["code"] == "x_login_wall"
    assert "Uoink this article" in result["error"]
    assert result["open_url"] == CASES["article_link"]["canonical"]
    direct = tools.call_tool("uoink_url", {"url": CASES["article_link"]["url"]})
    assert direct["ok"] is False and direct["code"] == "x_login_wall"
    assert "Uoink this article" in direct["error"] and direct["open_url"] == CASES["article_link"]["canonical"]
    assert "x_login_wall" in tools.SAVE_ERROR_CODES_BY_TOOL["uoink_url"]
    assert net["calls"] == [], "an Article page is never fetched for this"
    route = cli.friendly_call(cli.parser().parse_args(["capture", CASES["article_link"]["url"]]), server)
    assert route[0] == "uoink_page"  # capture keeps its honest login-wall answer
    assert "x_login_wall" in tools.SAVE_ERROR_CODES_BY_TOOL["uoink_x"]


# ---- re-saving -------------------------------------------------------------------
def test_resaving_a_cut_off_save_upgrades_the_same_item(net, helper):  # noqa: F811
    first = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert first["posts_saved"] == 1 and first["cut_off_reason"] == "long_post"
    switch(net, True)
    again = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert again["item_id"] == first["item_id"]
    assert len(x_items(helper)) == 1
    assert again["posts_saved"] == 4 and again["cut_off_reason"] is None
    sidecar, posts, corpus = saved_posts(helper, again["item_id"])
    assert posts[0]["text"].endswith("ROOT-FULL-END") and "THREAD-END" in corpus
    assert sidecar["metadata"]["text_cut_off"] is None


def test_resaving_never_replaces_fuller_text_with_shorter_text(net, helper):  # noqa: F811
    switch(net, True)
    first = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert first["posts_saved"] == 4
    switch(net, False)
    again = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert again["item_id"] == first["item_id"] and len(x_items(helper)) == 1
    assert again["posts_saved"] == 4 and again["cut_off_reason"] is None
    assert again["text_cut_off"] is None and again["later_posts_checked"] is True
    sidecar, posts, corpus = saved_posts(helper, again["item_id"])
    assert [p["id"] for p in posts] == THREAD["ids"]
    assert posts[0]["text"].endswith("ROOT-FULL-END") and posts[0]["text_completeness"] == "complete"
    assert "ROOT-FULL-END" in corpus and "THREAD-END" in corpus
    assert sidecar["metadata"]["posts_saved"] == 4


def test_keep_fuller_leaves_a_fresh_result_alone_when_the_old_save_adds_nothing():
    fresh = {"ok": True, "url": SHORT["url"], "metadata": {"x_capture": {"posts": [
        {"id": SHORT["tweet_id"], "text": "Same words."}]}}}
    assert x_extractor.keep_fuller(fresh, None) is fresh
    assert x_extractor.keep_fuller(fresh, {"metadata": {"x_capture": {"posts": []}}}) is fresh


# ---- the time budget ----------------------------------------------------------
def test_budget_cut_off_is_named_in_the_answer(net, helper, monkeypatch):  # noqa: F811
    clock = {"now": 0.0}
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock["now"])
    net["syndication"].pop(LAST)  # no embedded parent: every earlier post is its own request
    net["syndication"][LAST] = {k: v for k, v in THREAD["syndication"][LAST].items() if k != "parent"}

    def slow(_post_id):
        clock["now"] += 35  # X answers each post after 35 seconds
    net["on_syndication"] = slow
    saved = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert saved["ok"], saved
    assert 1 <= saved["posts_saved"] < 4
    assert saved["cut_off_reason"] == "time_limit"
    # Review fix: the reader and the extension read text_cut_off, and their
    # fixes (FxTwitter, the open tab) are for cut text, not for missing posts.
    assert saved["text_cut_off"] is None
    assert "60 seconds" in saved["notice"] and "again" in saved["notice"]
    assert "Uoink this post" not in saved["notice"]
    sidecar, _posts, _corpus = saved_posts(helper, saved["item_id"])
    assert server._x_cut_off_detail(sidecar) is None
    assert sidecar["metadata"]["cut_off_reason"] == "time_limit"
    import x_text_repair
    assert x_text_repair.find_candidates([helper.get_yoink(saved["item_id"])]) == []


def test_the_thread_answer_fills_what_the_budget_cut(net, helper, monkeypatch):  # noqa: F811
    clock = {"now": 0.0}
    monkeypatch.setattr(x_extractor, "_chain_clock", lambda: clock["now"])
    net["syndication"][LAST] = {k: v for k, v in THREAD["syndication"][LAST].items() if k != "parent"}
    switch(net, True)

    def slow(post_id):
        if post_id != LAST:
            clock["now"] += 61  # the first earlier post already takes the whole budget
    net["on_syndication"] = slow
    saved = tools.call_tool("uoink_x", {"url": LAST_URL})
    assert saved["posts_saved"] == 4 and saved["cut_off_reason"] is None
    _sidecar, posts, _corpus = saved_posts(helper, saved["item_id"])
    assert [p["id"] for p in posts] == THREAD["ids"]
    assert all(not p.get("missing_parent") for p in posts)


# ---- a normal short post is unchanged ---------------------------------------------
def test_cli_capture_text_only_x(net, helper, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(server.Handler, "_handle_extract", lambda *a: pytest.fail("unexpected video"))
    assert cli.main(["capture", SHORT["url"]]) == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply["ok"] and reply["posts_saved"] == 1
    _, posts, corpus = saved_posts(helper, reply["video_id"])
    assert posts[0]["text"] == SHORT["syndication"]["text"]
    assert posts[0]["text"] in corpus


def test_a_short_post_saves_as_before(net, helper):  # noqa: F811
    saved = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    assert saved["ok"], saved
    assert fx_calls(net) == []
    assert saved["tweets_captured"] == saved["posts_saved"] == 1
    assert saved["text_cut_off"] is None and saved["cut_off_reason"] is None
    assert saved["notice"] is None  # X counted no replies: nothing below it
    sidecar, posts, corpus = saved_posts(helper, saved["item_id"])
    assert posts[0]["text"] == SHORT["syndication"]["text"]
    assert sidecar["metadata"]["capture_scope"] == "shared post + earlier same-author chain"
    assert "Replies below the shared post aren't served by X's public endpoint." in corpus


# ---- uoink_x stays text-only; capture carries the same keys -----------------------
def test_cli_text_renders_slim_x_reply(net, helper, capsys):  # noqa: F811
    args = ["uoink_x", "url=" + SHORT["url"]]
    assert cli.main(["call", *args]) == 0
    reply = json.loads(capsys.readouterr().out)
    post = reply["metadata"]["x_capture"]["posts"][0]
    assert "capture_provider" not in post
    assert cli.main(["call", "--text", *args]) == 0
    output = capsys.readouterr().out
    assert f"[{reply['video_id']}]" in output
    assert f"Post {post['id']}: Text: {post['text_completeness']}." in output


def test_uoink_x_never_starts_a_video_download(net, helper, monkeypatch):  # noqa: F811
    video = dict(THREAD["fxtwitter_posts"][LAST], media={"videos": [
        {"type": "video", "url": "https://video.example.test/clip.mp4", "thumbnail_url": "https://video.example.test/c.jpg"}]})
    net["fx"][LAST] = video
    monkeypatch.setattr(server.Handler, "_handle_extract", lambda *a, **k: pytest.fail("video pipeline"))
    monkeypatch.setattr(server, "_run_extraction", lambda *a, **k: pytest.fail("video pipeline"), raising=False)
    switch(net, True)
    saved = tools.call_tool("uoink_x", {"url": FIRST_URL})
    assert saved["ok"] and saved["posts_saved"] == 4


def test_capture_answers_with_the_same_completeness_keys(net, helper, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server.Handler, "_handle_extract", lambda *a, **k: pytest.fail("no video here"))
    tool, args = cli.friendly_call(cli.parser().parse_args(["capture", LONG["url"]]), server)
    saved = tools.call_tool(tool, args)
    assert saved["ok"], saved
    assert saved["posts_saved"] == 1 and saved["cut_off_reason"] == "long_post"
    assert saved["text_cut_off"]["reason"] == "long_post" and "Uoink this post" in saved["notice"]


def test_a_later_post_with_a_video_never_picks_the_video(net):
    meta = {"has_video": True, "x_capture": {"posts": [
        {"id": "11", "url": "https://x.com/e/status/11", "media": []},
        {"id": "12", "url": "https://x.com/e/status/12", "media": [{"type": "video"}]}]}}
    assert x_extractor.video_post_url(meta, "https://x.com/e/status/11") == ""
    quoted = {"has_video": True, "x_capture": {"posts": [
        {"id": "11", "media": [], "quote": {"id": "9", "media": [{"type": "video"}]}},
        {"id": "12", "media": [{"type": "video"}]}]}}
    assert x_extractor.video_post_url(quoted, "https://x.com/e/status/11") == "https://x.com/e/status/11"
    import shutil
    import subprocess
    if shutil.which("node") is None:
        pytest.skip("node not available")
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
    cases = [[meta, "https://x.com/e/status/11"], [quoted, "https://x.com/e/status/11"]]
    done = subprocess.run(["node", "-e", script, json.dumps(cases)], cwd=root, text=True,
                          capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [["", ""], ["https://x.com/e/status/11"] * 2]


def test_a_post_that_only_links_an_article_saves_the_article_with_the_opt_in(net, helper):  # noqa: F811
    case = json.loads((Path(__file__).parent / "fixtures" / "x_fulltext_cases.json")
                      .read_text(encoding="utf-8"))["cases"]["article_only"]
    net["syndication"][case["tweet_id"]] = case["syndication"]
    net["fx"][case["tweet_id"]] = case["fxtwitter"]["status"]
    switch(net, True)
    saved = tools.call_tool("uoink_x", {"url": f"https://x.com/example_author/status/{case['tweet_id']}"})
    assert saved["ok"], saved
    assert helper.get_yoink(saved["item_id"])["source_type"] == "x_article"
    assert saved["posts_saved"] == 1 and saved["cut_off_reason"] is None and saved["notice"] is None
    assert len(fx_calls(net)) == 1
