"""3.18.0 full X post text: long posts, quoted posts, gone posts, X Articles
and rate limits, against made-up saved fixtures. No real network.

Sources: X's syndication endpoint for every post; the open X tab through
the extension (dom_post, stays on the computer); FxTwitter only when the
user turned it on."""
import copy
import json
import urllib.error
from pathlib import Path

import pytest

import page_extractor
import x_article_extractor
import x_extractor
import x_fulltext
from uoink_core import x_evidence

CASES = json.loads((Path(__file__).parent / "fixtures" / "x_fulltext_cases.json")
                   .read_text(encoding="utf-8"))["cases"]
FXTWITTER_HOST = "https://api.fxtwitter.com/"
REAL_URLOPEN = x_extractor._urlopen  # before the autouse fixture swaps it out


class _Resp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, amount=-1):
        return self._body if amount is None or amount < 0 else self._body[:amount]


def _http_error(url, code, headers=None):
    return urllib.error.HTTPError(url, code, "fixture", headers or {}, None)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    x_extractor.reset_fxtwitter_state()

    def forbidden(*_args, **_kwargs):
        pytest.fail("tests must not reach the network")
    monkeypatch.setattr(x_extractor.urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(x_extractor, "_urlopen", forbidden)
    # The user's switch as x_extractor reads it: on, unless a test says otherwise.
    switch = {"on": True}
    monkeypatch.setattr(x_extractor, "_fxtwitter_gate", lambda: switch["on"])
    yield switch
    x_extractor.reset_fxtwitter_state()


def route(monkeypatch, *, syndication=None, fxtwitter=None, embed=None):
    """Answer by URL prefix. A value is a payload, an exception to raise, or
    None (the test fails if that host is asked)."""
    calls = []

    def urlopen(request, timeout=None, **_kwargs):
        url = request.full_url
        calls.append(request)
        for prefix, answer in ((x_extractor.SYNDICATION_URL, syndication), (FXTWITTER_HOST, fxtwitter),
                               (x_extractor.OEMBED_URL, embed)):
            if url.startswith(prefix):
                if answer is None:
                    pytest.fail(f"unexpected request to {prefix}")
                if isinstance(answer, BaseException):
                    raise answer
                return _Resp(answer)
        pytest.fail(f"unexpected request {url}")
    monkeypatch.setattr(x_extractor, "_urlopen", urlopen)
    return calls


def hosts(calls):
    return ["fxtwitter" if r.full_url.startswith(FXTWITTER_HOST) else "syndication" for r in calls]


# ---- the cause -------------------------------------------------------------------
def test_long_post_marker_is_the_cause_and_is_detected():
    case = CASES["long_post"]
    evidence = x_evidence.shape(case["syndication"])
    assert evidence["text_completeness"] == "truncated"
    assert evidence["text_completeness_reason"] == "response marks omitted text"
    assert len(case["syndication"]["text"]) < 280 < len(case["full_text"])
    assert x_fulltext.looks_cut_off(case["syndication"]["text"])


# ---- short post ------------------------------------------------------------------
def test_short_post_asks_syndication_only(monkeypatch):
    case = CASES["short_post"]
    calls = route(monkeypatch, syndication=case["syndication"])
    record = x_extractor.post_text_record(case["tweet_id"], fxtwitter=True)
    assert hosts(calls) == ["syndication"]  # whole already: FxTwitter is never asked
    assert record["long_post"] is False and record["complete"] is True
    result = x_extractor.extract_x_thread(f"https://x.com/example_writer/status/{case['tweet_id']}")
    assert result["ok"] and result["metadata"]["text_cut_off"] is None


# ---- long post -------------------------------------------------------------------
def test_long_post_by_default_saves_what_x_gave_and_marks_it_cut_off(monkeypatch):
    case = CASES["long_post"]
    calls = route(monkeypatch, syndication=case["syndication"])
    result = x_extractor.extract_x_thread(f"https://x.com/example_writer/status/{case['tweet_id']}")
    assert result["ok"], result
    assert "fxtwitter" not in hosts(calls)
    assert case["syndication"]["text"] in result["markdown"]
    assert "FULL-TEXT-END" not in result["markdown"]
    assert result["metadata"]["text_cut_off"] == {
        "reason": "long_post", "open_url": f"https://x.com/example_writer/status/{case['tweet_id']}"}
    assert result["text_cut_off"] == result["metadata"]["text_cut_off"]
    assert "Text: truncated" in result["markdown"]


def test_open_tab_text_completes_a_long_post_without_any_third_party(monkeypatch):
    case = CASES["long_post"]
    calls = route(monkeypatch, syndication=case["syndication"])
    result = x_extractor.extract_x_thread(
        f"https://x.com/example_writer/status/{case['tweet_id']}", dom_post=case["dom_post"])
    assert hosts(calls) == ["syndication"]
    post = result["metadata"]["x_capture"]["posts"][-1]
    assert post["text"].endswith("FULL-TEXT-END")
    assert post["capture_provider"] == "X page" and post["text_completeness"] == "complete"
    assert "https://example.com/notes-checker" in result["markdown"]
    assert result["metadata"]["text_cut_off"] is None
    assert result["extraction_engine"] == "x-syndication+x-page"


def test_open_tab_text_that_does_not_match_is_ignored(monkeypatch):
    case = CASES["long_post"]
    route(monkeypatch, syndication=case["syndication"])
    other = dict(case["dom_post"], text="Something else entirely. " * 30)
    result = x_extractor.extract_x_thread(
        f"https://x.com/example_writer/status/{case['tweet_id']}", dom_post=other)
    post = result["metadata"]["x_capture"]["posts"][-1]
    assert post["text"] == case["syndication"]["text"]
    assert post["provider_status"]["X page"].startswith("not used")
    wrong_id = dict(case["dom_post"], id="1900000000000000999")
    result = x_extractor.extract_x_thread(
        f"https://x.com/example_writer/status/{case['tweet_id']}", dom_post=wrong_id)
    assert result["metadata"]["x_capture"]["posts"][-1]["text"] == case["syndication"]["text"]


def test_open_tab_still_showing_show_more_is_not_called_complete(monkeypatch):
    case = CASES["long_post"]
    route(monkeypatch, syndication=case["syndication"])
    partial = dict(case["dom_post"], show_more=True)
    record = x_extractor.post_text_record(case["tweet_id"], dom_post=partial)
    assert record["text"].endswith("FULL-TEXT-END")
    assert record["text_completeness"] == "unknown" and record["complete"] is False


def test_fxtwitter_opt_in_gets_the_full_long_post_with_a_named_agent(monkeypatch):
    case = CASES["long_post"]
    calls = route(monkeypatch, syndication=case["syndication"], fxtwitter=case["fxtwitter"])
    result = x_extractor.extract_x_thread(
        f"https://x.com/example_writer/status/{case['tweet_id']}", fxtwitter=True)
    assert hosts(calls) == ["syndication", "fxtwitter"]
    agent = calls[1].get_header("User-agent")
    assert agent.startswith("Uoink/") and "uoink.app" in agent
    post = result["metadata"]["x_capture"]["posts"][-1]
    assert post["text"].endswith("FULL-TEXT-END") and post["text_completeness"] == "complete"
    assert result["extraction_engine"] == "x-syndication+fxtwitter-v2"
    assert result["metadata"]["text_cut_off"] is None


def test_open_tab_text_means_fxtwitter_is_not_asked(monkeypatch):
    case = CASES["long_post"]
    calls = route(monkeypatch, syndication=case["syndication"])
    x_extractor.post_text_record(case["tweet_id"], fxtwitter=True, dom_post=case["dom_post"])
    assert hosts(calls) == ["syndication"]


def test_fxtwitter_answers_are_cached(monkeypatch):
    case = CASES["long_post"]
    calls = route(monkeypatch, syndication=case["syndication"], fxtwitter=case["fxtwitter"])
    x_extractor.fetch_tweet_json(case["tweet_id"], fxtwitter=True)
    x_extractor.fetch_tweet_json(case["tweet_id"], fxtwitter=True)
    assert hosts(calls).count("fxtwitter") == 1


def test_long_post_with_media_keeps_syndication_media(monkeypatch):
    case = CASES["long_post_media"]
    route(monkeypatch, syndication=case["syndication"], fxtwitter=case["fxtwitter"])
    record = x_extractor.post_text_record(case["tweet_id"], fxtwitter=True)
    assert record["long_post"] and record["complete"]
    assert record["text"].endswith("MEDIA-TEXT-END")
    media = record["evidence"]["media"]
    assert [m["type"] for m in media] == ["photo"]
    assert media[0]["alt_text"].startswith("A wooden desk")


# ---- quoted post -----------------------------------------------------------------
def test_quoted_post_text_is_saved_and_marked_when_cut(monkeypatch):
    case = CASES["quoted_post"]
    route(monkeypatch, syndication=case["syndication"])
    result = x_extractor.extract_x_thread(f"https://x.com/example_reader/status/{case['tweet_id']}")
    # The quoted post's words are saved, even though X cut them short.
    assert case["syndication"]["quoted_tweet"]["text"] in result["markdown"]
    assert result["metadata"]["text_cut_off"]["reason"] == "long_post"
    record = x_extractor.post_text_record(case["tweet_id"])
    assert "Quoting @example_quoter" in record["description"]


def test_quoted_post_is_completed_with_the_opt_in(monkeypatch):
    case = CASES["quoted_post"]
    route(monkeypatch, syndication=case["syndication"], fxtwitter=case["fxtwitter"])
    record = x_extractor.post_text_record(case["tweet_id"], fxtwitter=True)
    quote = record["evidence"]["quote"]
    assert record["long_post"] is False  # the quoting post itself is short
    assert quote["text"].endswith("QUOTE-TEXT-END") and record["quote_complete"]
    assert record["description"].rstrip().endswith("QUOTE-TEXT-END")


# ---- post gone -------------------------------------------------------------------
@pytest.mark.parametrize("embed_status, kind", [(404, "not_found"), (403, "unavailable")])
def test_404_on_syndication_is_settled_by_xs_embed(monkeypatch, embed_status, kind):
    # X's lookup answers 404 for deleted, protected and refused posts alike, so
    # Uoink asks X's embed before it says which one this is.
    route(monkeypatch, syndication=_http_error(x_extractor.SYNDICATION_URL, 404),
          embed=_http_error(x_extractor.OEMBED_URL, embed_status))
    with pytest.raises(x_extractor.XFetchError) as caught:
        x_extractor.post_text_record("1900000000000000008")
    assert caught.value.kind == kind


def test_post_gone_on_fxtwitter_keeps_the_syndication_copy(monkeypatch):
    case = CASES["long_post"]
    route(monkeypatch, syndication=case["syndication"], fxtwitter=_http_error(FXTWITTER_HOST, 404))
    record = x_extractor.post_text_record(case["tweet_id"], fxtwitter=True)
    assert record["long_post"] and not record["complete"]
    assert record["text"] == case["syndication"]["text"]
    assert record["evidence"]["provider_status"]["FxTwitter"] == "post unavailable"


# ---- rate limits and back-off ----------------------------------------------------
def test_syndication_rate_limit_is_typed_with_retry_after(monkeypatch):
    route(monkeypatch, syndication=_http_error(x_extractor.SYNDICATION_URL, 429, {"Retry-After": "30"}))
    with pytest.raises(x_extractor.XFetchError) as caught:
        x_extractor.fetch_syndication_json("1900000000000000009")
    assert caught.value.kind == "rate_limited" and caught.value.retry_after == 30.0
    assert "rate-limiting" in str(caught.value)


def test_fxtwitter_rate_limit_backs_off_instead_of_retrying(monkeypatch):
    case = CASES["long_post"]
    calls = route(monkeypatch, syndication=case["syndication"],
                  fxtwitter=_http_error(FXTWITTER_HOST, 429, {"Retry-After": "90"}))
    record = x_extractor.post_text_record(case["tweet_id"], fxtwitter=True)
    assert record["text"] == case["syndication"]["text"]
    assert record["evidence"]["provider_status"]["FxTwitter"] == "rate limited"
    # The next save during the cool-down does not ask FxTwitter at all.
    x_extractor.post_text_record(case["tweet_id"], fxtwitter=True)
    assert hosts(calls).count("fxtwitter") == 1
    with pytest.raises(x_extractor.XFetchError) as caught:
        x_extractor.fetch_fxtwitter_status(case["tweet_id"])
    assert caught.value.kind == "rate_limited" and caught.value.retry_after > 60


# ---- X Articles ------------------------------------------------------------------
def test_bare_article_link_fails_honestly_with_the_article_one_click_away(monkeypatch):
    url = CASES["article_only"]["article_url"]
    monkeypatch.setattr(page_extractor, "_CRAWL4AI_AVAILABLE", False)
    monkeypatch.setattr(page_extractor, "_extract_article_page", lambda u, **_k: {
        "ok": True, "extraction_engine": "stdlib", "url": u, "title": None,
        "markdown": "# JavaScript is not available.\n\nWe've detected that JavaScript is disabled in this browser.",
        "metadata": {}, "links": [], "images": []})
    result = page_extractor.extract_page(None, url, enforce_allowlist=False, include_screenshot=False)
    assert result["ok"] is False and result["code"] == "x_login_wall"
    assert result["open_url"] == url
    assert "logged-in" in result["error"] and "Uoink this article" in result["error"]
    assert "—" not in result["error"] and ";" not in result["error"]
    assert page_extractor.persist_page_yoink(None, result) is None


def test_post_that_only_links_to_an_article_is_saved_and_marked(monkeypatch):
    case = CASES["article_only"]
    calls = route(monkeypatch, syndication=case["syndication"])
    result = x_extractor.extract_x_thread(f"https://x.com/example_author/status/{case['tweet_id']}")
    assert result["ok"] and "source_type" not in result
    assert result["title"] == "@example_author: How we cut our build time in half"
    assert result["metadata"]["text_cut_off"] == {
        "reason": "article", "open_url": case["article_url"], "title": "How we cut our build time in half"}
    assert "Our builds took eleven minutes" in result["markdown"]  # X's preview is kept
    assert "fxtwitter" not in hosts(calls)


def test_a_post_with_its_own_words_is_not_an_article():
    post = x_evidence.shape(dict(CASES["article_only"]["syndication"],
                                 text="Wrote this up last night: https://t.co/ArticleL1"))
    assert x_extractor.linked_article(post) is None


def test_fxtwitter_opt_in_saves_the_article_body(monkeypatch):
    case = CASES["article_only"]
    calls = route(monkeypatch, syndication=case["syndication"], fxtwitter=case["fxtwitter"])
    result = x_extractor.extract_x_thread(
        f"https://x.com/example_author/status/{case['tweet_id']}", fxtwitter=True)
    assert result["ok"] and result["source_type"] == x_article_extractor.SOURCE_TYPE
    assert result["url"] == case["article_url"]
    assert result["title"] == "How we cut our build time in half"
    md = result["markdown"]
    for piece in ("**Author:** Example Author (@example_author)", "## Measure before you cache",
                  "- Time every step for a week.\n- Sort by total time",
                  "[our notes](https://example.com/build-notes)",
                  "[Image](https://pbs.example.test/media/build-chart.jpg)",
                  "```\nmake build --profile\n```",
                  "> Most of the time went to one test nobody owned. ARTICLE-BODY-END",
                  "Provider: FxTwitter"):
        assert piece in md, piece
    assert "![" not in md  # images are links, never embeds
    assert result["extraction_engine"] == "fxtwitter-article"
    assert result["metadata"]["x_capture"]["posts"][0]["text_completeness"] == "complete"
    assert hosts(calls).count("fxtwitter") == 1


def test_fxtwitter_without_a_body_keeps_the_marked_post(monkeypatch):
    case = CASES["article_only"]
    empty = copy.deepcopy(case["fxtwitter"])
    del empty["status"]["article"]
    route(monkeypatch, syndication=case["syndication"], fxtwitter=empty)
    result = x_extractor.extract_x_thread(
        f"https://x.com/example_author/status/{case['tweet_id']}", fxtwitter=True)
    assert result["ok"] and result["metadata"]["text_cut_off"]["reason"] == "article"


# ---- offline helpers -------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Short post.", False),
    ("word " * 55, True),                         # ~275 weighted, X's cut length
    ("word " * 55 + "https://t.co/Abc123", True),  # media link after the cut
    ("word " * 80, False),                        # longer than any cut copy
    ("A thought that trails off and goes on for a while longer than this…", False),
    ("x" * 120 + "…", True),
])
def test_looks_cut_off(text, expected):
    assert x_fulltext.looks_cut_off(text) is expected


def test_extends_only_accepts_a_longer_version_of_the_same_text():
    full = CASES["long_post"]["full_text"]
    saved = CASES["long_post"]["syndication"]["text"]
    assert x_fulltext.extends(saved, full)
    assert x_fulltext.extends(saved + " https://t.co/Abc123", full)
    assert not x_fulltext.extends(full, full)
    assert not x_fulltext.extends(saved, "Something else entirely, and long enough to pass. " * 9)
    assert x_fulltext.extends("@someone " + saved, "@someone " + full)


# ---- server wiring ---------------------------------------------------------------
def test_fxtwitter_is_off_by_default_in_settings():
    import server
    assert server._normalize_settings({})["fxtwitter_enrichment_enabled"] is False
    assert server._normalize_settings({"fxtwitter_enrichment_enabled": "yes"})["fxtwitter_enrichment_enabled"] is False
    assert server._normalize_settings({"fxtwitter_enrichment_enabled": True})["fxtwitter_enrichment_enabled"] is True
    assert server._x_fxtwitter_kwargs({}) == {}
    assert server._x_fxtwitter_kwargs({"fxtwitter_enrichment_enabled": True}) == {"fxtwitter": True}


def test_dom_post_from_the_extension_is_cleaned():
    import server
    assert server._clean_dom_post({"id": "12", "text": "hi", "show_more": "yes", "html": "<b>"}) == {
        "id": "12", "text": "hi", "show_more": False}
    assert server._clean_dom_post({"id": "abc", "text": "hi"}) is None
    assert server._clean_dom_post("text") is None


def test_x_video_description_gets_text_links_and_quote(monkeypatch):
    import server
    case = CASES["quoted_post"]
    route(monkeypatch, syndication=case["syndication"])
    monkeypatch.setattr(server, "_read_settings", lambda: {})
    metadata = {"extractor": "twitter", "id": case["tweet_id"], "description": "yt-dlp copy"}
    enriched = server._enrich_x_video_metadata(f"https://x.com/example_reader/status/{case['tweet_id']}", metadata)
    assert enriched is not metadata and metadata["description"] == "yt-dlp copy"
    assert "Quoting @example_quoter" in enriched["description"]
    assert enriched["x_text"]["long_post"] is False


def test_x_video_description_uses_the_open_tab_text_from_the_same_save(monkeypatch):
    import server
    case = CASES["long_post"]
    calls = route(monkeypatch, syndication=case["syndication"])
    monkeypatch.setattr(server, "_read_settings", lambda: {})
    monkeypatch.setattr(server, "_X_DOM_POSTS", {})
    # "Uoink this post" saved the text first; the video half follows.
    server._remember_dom_post(server._clean_dom_post(case["dom_post"]))
    metadata = {"extractor": "twitter", "id": case["tweet_id"], "description": case["syndication"]["text"]}
    enriched = server._enrich_x_video_metadata(
        f"https://x.com/example_writer/status/{case['tweet_id']}", metadata)
    assert enriched["description"].endswith("FULL-TEXT-END")
    assert enriched["x_text"]["text_completeness"] == "complete" and enriched["x_text"]["provider"] == "X page"
    assert hosts(calls) == ["syndication"]


def test_open_post_reader_js():
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = Path(__file__).parent / "js" / "x_post_reader_test.mjs"
    proc = subprocess.run([node, str(script)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_non_x_video_and_failures_keep_the_description(monkeypatch):
    import server
    monkeypatch.setattr(server, "_read_settings", lambda: {})
    youtube = {"extractor": "youtube", "description": "keep"}
    assert server._enrich_x_video_metadata("https://www.youtube.com/watch?v=abc", youtube) is youtube
    route(monkeypatch, syndication=_http_error(x_extractor.SYNDICATION_URL, 404),
          embed=_http_error(x_extractor.OEMBED_URL, 404))
    x_meta = {"extractor_key": "Twitter", "description": "keep"}
    assert server._enrich_x_video_metadata("https://x.com/a/status/1900000000000000001", x_meta) is x_meta


# ---- review fixes: fetch limits --------------------------------------------------
def test_a_redirect_is_refused_and_never_followed():
    """Answers come from X or FxTwitter in place. A 3xx is an error, so a
    request never lands on another host (here, a loopback stand-in)."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_args):
            pass
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}/start"
        with pytest.raises(urllib.error.HTTPError) as caught:
            REAL_URLOPEN(x_extractor.urllib.request.Request(url), 5)
        assert caught.value.code == 302
        assert hits == ["/start"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_redirects_become_typed_failures(monkeypatch):
    case = CASES["long_post"]
    route(monkeypatch, syndication=_http_error(x_extractor.SYNDICATION_URL, 302))
    with pytest.raises(x_extractor.XFetchError) as caught:
        x_extractor.fetch_syndication_json(case["tweet_id"])
    assert caught.value.kind == "unavailable"
    route(monkeypatch, syndication=case["syndication"], fxtwitter=_http_error(FXTWITTER_HOST, 301))
    record = x_extractor.post_text_record(case["tweet_id"], fxtwitter=True)
    assert record["text"] == case["syndication"]["text"] and not record["complete"]


class _Endless:
    """A body that never ends: only a capped read gets an answer."""
    def __init__(self):
        self.asked = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, amount=-1):
        self.asked.append(amount)
        if amount is None or amount < 0:
            pytest.fail("an uncapped read")
        return b" " * amount


@pytest.mark.parametrize("service", ["syndication", "fxtwitter"])
def test_an_oversized_answer_is_refused_without_reading_it_all(monkeypatch, service):
    case = CASES["long_post"]
    body = _Endless()

    def urlopen(request, timeout=None):
        assert timeout  # every request has a time limit
        if service == "fxtwitter" and request.full_url.startswith(x_extractor.SYNDICATION_URL):
            return _Resp(case["syndication"])
        return body
    monkeypatch.setattr(x_extractor, "_urlopen", urlopen)
    with pytest.raises(x_extractor.XFetchError) as caught:
        if service == "syndication":
            x_extractor.fetch_syndication_json(case["tweet_id"])
        else:
            x_extractor.fetch_fxtwitter_status(case["tweet_id"])
    assert caught.value.kind == "unavailable"
    limit = x_extractor.SYNDICATION_MAX_BYTES if service == "syndication" else x_extractor.FXTWITTER_MAX_BYTES
    assert body.asked == [limit + 1]


def test_post_ids_are_ascii_digits_and_never_empty(monkeypatch):
    for bad in ("", "²", "١٢٣", "12a", "1" * 26, None):
        assert not x_extractor.is_post_id(bad)
    assert x_extractor.is_post_id("1900000000000000002")
    calls = route(monkeypatch)
    with pytest.raises(x_extractor.XFetchError):
        x_extractor.fetch_syndication_json("²")
    with pytest.raises(x_extractor.XFetchError):
        x_extractor.fetch_fxtwitter_status("")
    assert calls == []
    case = CASES["long_post"]
    data = dict(case["syndication"], id_str="", id="")
    evidence = x_evidence.shape(data)
    assert str(evidence.get("id") or "") == ""
    # The open tab's text is a longer copy, but two missing ids are not a match.
    merged = x_extractor.merge_dom_post(dict(data, _uoink_x_evidence=evidence),
                                        {"id": "", "text": case["dom_post"]["text"]})
    assert merged["_uoink_x_evidence"]["text"] == evidence["text"]


def test_the_open_tab_text_needs_a_real_post_id():
    import server
    assert server._clean_dom_post({"id": "²", "text": "hi"}) is None
    assert server._clean_dom_post({"id": "", "text": "hi"}) is None


# ---- review fixes: X Article Markdown --------------------------------------------
def _article(blocks, entities=None, media=None):
    return {"content": {"blocks": blocks, "entityMap": [
        {"key": str(k), "value": v} for k, v in enumerate(entities or [])]},
            "media_entities": media or []}


def _link(url):
    return {"type": "LINK", "data": {"url": url}}


def _live_links(md):
    """Markdown links that would render: "](" not escaped by a backslash."""
    import re
    return re.findall(r"(?<!\\)\]\(([^)\s]*)\)", md)


def test_article_text_cannot_make_links_embeds_html_or_headings():
    md, images = x_fulltext.article_markdown(_article([
        {"type": "unstyled", "text": "See ![x](https://evil.test/p.png) and [click](javascript:alert(1))",
         "entityRanges": []},
        {"type": "unstyled", "text": "<img src=x onerror=alert(1)> and <script>alert(1)</script>",
         "entityRanges": []},
        {"type": "unstyled", "text": "# Not a heading\n> not a quote\n1. not a list", "entityRanges": []},
        {"type": "unstyled", "text": "`code span` and **not bold**", "entityRanges": []},
    ]))
    import re
    assert "![" not in md and _live_links(md) == []
    assert re.search(r"(?<!\\)<", md) is None  # no tag can open: every < is escaped
    assert "\\# Not a heading" in md and "\\> not a quote" in md and "1\\. not a list" in md
    assert "\\`code span\\`" in md and "\\*\\*not bold\\*\\*" in md
    assert images == []


def test_article_links_cannot_break_out_of_their_brackets():
    md, _ = x_fulltext.article_markdown(_article([
        {"type": "unstyled", "text": "read our notes and the [other] page and this one",
         "entityRanges": [{"key": 0, "offset": 5, "length": 9},
                          {"key": 1, "offset": 23, "length": 12},
                          {"key": 2, "offset": 40, "length": 8},
                          {"key": 3, "offset": 15, "length": 3}]},
    ], [_link("https://a.test/x)![px](https://evil.test/t.png"),
        _link("https://a.test/y[1]"),
        _link("javascript:alert(1)"),
        _link("https://a.test/z) [z](javascript:alert(1)")]))
    assert "![" not in md and "javascript:" not in md
    assert _live_links(md) == ["https://a.test/x%29!%5Bpx%5D%28https://evil.test/t.png",
                               "https://a.test/y%5B1%5D"]
    assert "[\\[other\\] page](https://a.test/y%5B1%5D)" in md
    assert md.endswith(" and this one")  # the unsafe links' words stay, unlinked


def test_article_images_are_links_and_only_https():
    md, images = x_fulltext.article_markdown(_article(
        [{"type": "atomic", "text": " ", "entityRanges": [{"key": 0, "offset": 0, "length": 1}]}],
        [{"type": "MEDIA", "data": {"mediaItems": [{"mediaId": "1"}, {"mediaId": "2"}]}}],
        [{"media_id": "1", "media_info": {"__typename": "ApiImage",
                                          "original_img_url": "https://pbs.example.test/a).png"}},
         {"media_id": "2", "media_info": {"__typename": "ApiImage",
                                          "original_img_url": "http://pbs.example.test/b.png"}}]))
    assert md == "[Image](https://pbs.example.test/a%29.png)"
    assert images == [{"src": "https://pbs.example.test/a%29.png", "alt": ""}]


def test_article_link_ranges_count_utf16_like_draft_js():
    text = "🎉🎉 read our notes now"
    md, _ = x_fulltext.article_markdown(_article([
        {"type": "unstyled", "text": text,
         # Draft.js counts each emoji as two units: "our notes" starts at 10.
         "entityRanges": [{"key": 0, "offset": 10, "length": 9}]}], [_link("https://example.com/notes")]))
    assert md == "🎉🎉 read [our notes](https://example.com/notes) now"


@pytest.mark.parametrize("ranges", [
    [{"key": 0, "offset": -1, "length": 4}],
    [{"key": 0, "offset": 0, "length": 0}],
    [{"key": 0, "offset": 50, "length": 4}],
    [{"key": 0, "offset": 1, "length": 1}],   # half an emoji
    [{"key": 0, "offset": "x", "length": 3}],
    [{"key": 0, "offset": 10, "length": 50}],  # runs past the end
])
def test_bad_link_ranges_keep_the_text_unlinked(ranges):
    md, _ = x_fulltext.article_markdown(_article(
        [{"type": "unstyled", "text": "🎉 keep every word", "entityRanges": ranges}],
        [_link("https://example.com/notes")]))
    assert md == "🎉 keep every word"


def test_overlapping_link_ranges_keep_the_first():
    md, _ = x_fulltext.article_markdown(_article(
        [{"type": "unstyled", "text": "one two three",
          "entityRanges": [{"key": 0, "offset": 0, "length": 7}, {"key": 1, "offset": 4, "length": 9}]}],
        [_link("https://example.com/a"), _link("https://example.com/b")]))
    assert md == "[one two](https://example.com/a) three"


def test_code_blocks_with_backticks_stay_inside_their_fence():
    code = "echo ```\nnot markdown [x](https://evil.test)"
    md, _ = x_fulltext.article_markdown(_article([{"type": "code-block", "text": code, "entityRanges": []}]))
    assert md == "````\n" + code + "\n````"


def test_embedded_post_needs_an_ascii_id():
    md, _ = x_fulltext.article_markdown(_article(
        [{"type": "atomic", "text": " ", "entityRanges": [{"key": 0, "offset": 0, "length": 1},
                                                          {"key": 1, "offset": 0, "length": 1}]}],
        [{"type": "TWEET", "data": {"tweetId": "²"}}, {"type": "TWEET", "data": {"tweetId": "190000"}}]))
    assert md == "[Embedded post](https://x.com/i/status/190000)"


def test_article_header_skips_a_blank_date_and_escapes_names():
    result = x_article_extractor.build_full_text_result({
        "url": "https://x.com/i/article/1900000000000000777", "title": "T",
        "markdown": "Body words long enough to count as an article body here.",
        "author_name": "[Example](javascript:alert(1))", "author_handle": "example_author",
        "published": "   "}, provider="FxTwitter")
    assert "**Published:**" not in result["markdown"]
    assert _live_links(result["markdown"]) == [] and "\\[Example\\]" in result["markdown"]


# ---- review fixes: the cut-off screen --------------------------------------------
def test_a_whole_post_ending_in_an_ellipsis_is_not_cut_off():
    assert not x_fulltext.looks_cut_off("I kept going and going. " * 25 + "and then...")
    assert not x_fulltext.looks_cut_off("word " * 2000 + "…")


def test_a_cut_reply_with_leading_handles_is_caught():
    handles = "@example_one @example_two @example_three @example_four "
    body = ("word " * 55).strip()
    assert x_fulltext.weighted_length(handles + body) > x_fulltext.CUT_OFF_MAX_WEIGHT
    assert x_fulltext.looks_cut_off(handles + body)


def test_no_guest_web_client_ships():
    """3.18.0 decision: no X internal web API, no forged client headers."""
    source = (Path(__file__).resolve().parent.parent / "x_fulltext.py").read_text(encoding="utf-8")
    source += (Path(__file__).resolve().parent.parent / "x_extractor.py").read_text(encoding="utf-8")
    for banned in ("guest/activate", "TweetResultByRestId", "x-guest-token", "X-Client-Transaction-Id"):
        assert banned not in source
