"""Offline article fixtures, publication compatibility and resource limits."""
import hashlib
from email.message import Message
import io
import json
from pathlib import Path
import socket
import time
import urllib.request
import urllib.response
from unittest.mock import Mock

import pytest

import article_extractor as article
import page_extractor as pages

FIXTURES = Path(__file__).parent / "fixtures" / "articles"
URL = "https://news.example.org/notes/article"


def html(name):
    return (FIXTURES / (name + ".html")).read_bytes()


def response(raw):
    body = io.BytesIO(raw)
    body.status = 200
    return body


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Article tests must not access the network")
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", False)


@pytest.mark.parametrize("name,expected", [
    ("noisy-news", "Willow reservoir reopened"),
    ("technical", "queue can preserve work"),
    ("lists", "station name and the observation date"),
    ("meta", "west window needed a new seal"),
])
def test_readable_fixtures(name, expected):
    result = pages.extract_page(None, URL, enforce_allowlist=False,
                                http_open=lambda *a, **k: response(html(name)))
    assert result["ok"], result
    assert result["extraction_engine"] == article.ENGINE
    assert result["extraction_version"] == article.VERSION
    assert result["fetched_at"].endswith("Z")
    assert expected in result["markdown"]
    assert "](" in result["markdown"]
    for unwanted in ("NAV NOISE", "AD NOISE", "RELATED NOISE", "FOOTER NOISE", "SIDEBAR NOISE"):
        assert unwanted not in result["markdown"]
    assert len(result["extraction_attempts"]) == 1


@pytest.mark.parametrize("name,diagnostic", [
    ("js-shell", "empty JavaScript page"),
    ("paywall", "login or paywall page"),
    ("login", "login or paywall page"),
])
def test_shells_are_not_published(name, diagnostic, tmp_path):
    result = pages.extract_page(None, URL, enforce_allowlist=False,
                                http_open=lambda *a, **k: response(html(name)))
    assert not result["ok"]
    assert result["code"] == "article_body_not_found"
    assert diagnostic in result["diagnostic"]
    assert len(result["diagnostic"]) <= 240 and result["markdown"] == ""
    assert result["extraction_engine"] in {article.ENGINE, "stdlib"}
    assert result["extraction_attempts"][0]["engine"] == article.ENGINE
    idx = Mock()
    assert pages.persist_page_yoink(idx, result, data_root=tmp_path) is None
    idx.upsert_yoink.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_markdown_retains_code_table_quote_and_safe_links():
    result = article.extract(html("technical"), URL)
    md = result["markdown"]
    assert "## Example" in md
    assert "```\ndef next_item(queue):\n    if queue:\n        return queue[0] < 10" in md
    assert "`next_item(queue)`" in md
    assert "| State | Action |\n| --- | --- |" in md
    assert "| Pending | Read \\| retry |" in md
    assert "> Keep the pending record" in md
    assert "[queue guide](https://news.example.org/guide)" in md
    assert "[API reference](https://docs.example.org/api)" in md
    assert "script label" in md and "data label" in md
    assert "javascript:" not in md and "data:" not in md


@pytest.mark.parametrize("newline", ["\r\n", "\r"])
@pytest.mark.parametrize("as_bytes", [False, True])
def test_html_input_newlines_are_normalized(newline, as_bytes):
    document = html("technical").decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    expected = article.extract(document, URL)
    document = document.replace("\n", newline)
    result = article.extract(document.encode("utf-8") if as_bytes else document, URL)
    assert result["ok"] and result == expected
    assert "\r" not in result["markdown"]
    assert "```\ndef next_item(queue):\n    if queue:\n" in result["markdown"]


def test_lists_and_nested_items():
    md = article.extract(html("lists"), URL)["markdown"]
    assert "1. Write the station" in md and "1. Record the instrument" in md
    assert "- A pencil" in md and "   - Keep the bottle sealed" in md


def test_redirect_base_keeps_source_identity():
    body = response(html("noisy-news"))
    body.geturl = lambda: "https://final.example.net/news/story"
    result = pages.extract_page(None, URL, enforce_allowlist=False, http_open=lambda *a, **k: body)
    assert result["ok"] and result["url"] == URL
    assert result["fetched_url"] == "https://final.example.net/news/story"
    assert "[water report](https://final.example.net/water/report?day=2&site=west)" in result["markdown"]


@pytest.fixture
def dns_lookups():
    """Every host name the redirect fixture's DNS was asked for, in order."""
    return []


@pytest.fixture
def redirects(monkeypatch, tmp_path, dns_lookups):
    """Run urllib's real redirect and admission handlers, with fixture DNS and responses."""
    import index

    locations, opened = {}, []
    def dns(host, port):
        dns_lookups.append(host)
        ip = "192.168.1.2" if host in {"internal.example.org", "archive.example.org"} else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]
    monkeypatch.setattr(socket, "getaddrinfo", dns)
    def send(handler, connection, req, **kwargs):
        url = req.full_url
        opened.append(url)
        assert req._uoink_pinned == (req.host, ("93.184.216.34",))
        headers = Message()
        code = 200
        if url in locations:
            headers["Location"] = locations[url]
            code = 301
        body = urllib.response.addinfourl(io.BytesIO(html("meta")), headers, url, code)
        body.msg = "Moved Permanently" if code == 301 else "OK"
        return body
    monkeypatch.setattr(urllib.request.AbstractHTTPHandler, "do_open", send)
    # 3.20: these pin the listed-sites rule, which is now a setting (default: public pages).
    monkeypatch.setattr(pages, "_settings_reader", lambda: {"page_capture_sites": "listed"})
    with index.Index.open(tmp_path / "permissions.db") as idx:
        pages.add_allowed(idx, "example.org")
        pages.add_allowed(idx, "allowed.example.net")
        yield locations, opened, idx


def test_page_redirect_requires_target_approval(redirects):
    locations, opened, idx = redirects
    target = "https://other.example.net/"
    locations[URL] = target
    result = pages.extract_page(idx, URL)
    assert opened == [URL]
    assert result.get("redirect_url") == target, result
    assert result["error"] == f"This page moved to {target}. Save that link instead, or allow other.example.net first."
    pages.add_allowed(idx, "other.example.net")
    saved = pages.extract_page(idx, URL)
    assert saved["ok"] and saved["url"] == URL and saved["final_url"] == target and opened == [URL, URL, target]


def test_detect_capture_and_text_cli_report_the_move(redirects, monkeypatch, capsys):
    import server
    import uoink_cli

    locations, opened, idx = redirects
    target = "https://other.example.net/" + "a" * 160
    locations[URL] = target + "?access_token=fixture#section"
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    handler = object.__new__(server.Handler)
    handler.path = "/detect?url=" + urllib.parse.quote(URL, safe="")
    handler._send_json = Mock()
    handler._handle_detect()
    status, route = handler._send_json.call_args.args
    assert status == 200 and route["endpoint"] == "/extract/page" and not route["needs_allow"]
    assert not opened
    handler._handle_extract_page({route["payload_key"]: route["canonical"]})
    status, refusal = handler._send_json.call_args.args
    assert status >= 400 and refusal["redirect_url"] == target
    assert uoink_cli.main(["--text", "capture", URL]) == 1
    assert len(refusal["error"]) > 240 and refusal["error"] == capsys.readouterr().out.strip()
    assert uoink_cli.main(["capture", URL]) == 1
    cli = json.loads(capsys.readouterr().out)
    assert (cli["code"], cli["error"], cli["redirect_url"]) == ("page_redirect", refusal["error"], target)
    assert "fixture" not in str(cli) and "section" not in str(cli)
    assert opened == [URL, URL, URL]


def test_redirect_persists_once_under_pasted_link(redirects, tmp_path):
    import server

    locations, _, idx = redirects
    for path in ("/first", "/second"):
        locations[URL] = path
        result = pages.extract_page(idx, URL)
        item = pages.persist_page_yoink(idx, result, data_root=tmp_path)
        saved = server._research_saved_page(idx, URL)
        assert saved and saved["video_id"] == item == "page_" + hashlib.sha1(URL.encode()).hexdigest()[:11]
        final = "https://news.example.org" + path
        sidecar = json.loads(Path(saved["sidecar_path"]).read_text(encoding="utf-8"))
        for metadata in (sidecar, json.loads(saved["metadata_json"])):
            assert metadata["url"] == URL and metadata["final_url"] == final
        note = Path(saved["corpus_path"]).read_text(encoding="utf-8").splitlines()
        assert f"**Source:** {URL}" in note and f"Redirected to: {final}" in note
    assert len(idx.list_capture_sources()) == 1
    assert len(list(tmp_path.rglob("page.md"))) == 1
    locations.clear()
    direct = pages.extract_page(idx, URL)
    pages.persist_page_yoink(idx, direct, data_root=tmp_path)
    assert "final_url" not in json.loads(idx.get_yoink(item)["metadata_json"])
    assert "Redirected to:" not in Path(saved["corpus_path"]).read_text(encoding="utf-8")


def test_redirected_page_fallback_uses_only_fetched_html(redirects, monkeypatch):
    locations, opened, idx = redirects
    locations[URL] = "/new"
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", True)
    browser = Mock()
    monkeypatch.setattr(pages, "_extract_crawl4ai", browser)
    monkeypatch.setattr(article, "extract", Mock(side_effect=ValueError("fixture")))
    result = pages.extract_page(idx, URL)
    assert opened == [URL, "https://news.example.org/new"]
    browser.assert_not_called()
    assert result["extraction_engine"] == "stdlib" and result["url"] == URL and result["final_url"] == opened[-1]


@pytest.mark.parametrize("hops", [5, 6])
def test_page_redirect_hop_limit(redirects, dns_lookups, hops):
    locations, opened, idx = redirects
    chain = [URL] + [f"https://allowed.example.net/hop/{i}" for i in range(hops)]
    for start, target in zip(chain, chain[1:]):
        locations[start] = target if start == URL else target.rsplit("/", 1)[1]
    result = pages.extract_page(idx, URL)
    assert opened == chain[:6]
    # A sixth hop is refused before its host is looked up.
    assert dns_lookups == ["news.example.org"] + ["allowed.example.net"] * 5
    if hops == 5:
        assert result["url"] == URL and result["final_url"] == chain[-1]
    else:
        assert not result["ok"] and "5 redirects" in result["error"]


@pytest.mark.parametrize("target,reason", [
    (URL, "loop"), (URL.replace("https:", "http:"), "HTTPS"),
    ("https://internal.example.org/", "private"),
    ("https://127.0.0.1/", "Private"), ("https://169.254.1.1/", "Private"),
])
def test_page_redirect_stops_before_unsafe_or_repeated_target(redirects, target, reason):
    locations, opened, idx = redirects
    locations[URL] = target
    result = pages.extract_page(idx, URL)
    assert not result["ok"] and opened == [URL], result
    assert reason.lower() in result["error"].lower(), result


@pytest.mark.parametrize("host", ["archive.example.org", "archive.internal", "intranet", "2130706433", "localhost.", "127.0.0.1", "169.254.1.1"])
def test_redirect_to_nonpublic_address_has_no_save_advice(redirects, dns_lookups, host):
    # archive.example.org is on an approved site but resolves to a private
    # address: only an approved host is looked up. The rest are refused by
    # name alone, before any lookup.
    locations, opened, idx = redirects
    locations[URL] = f"https://{host}/private"
    result = pages.extract_page(idx, URL)
    assert opened == [URL] and not result["ok"] and "redirect_url" not in result
    assert "refused" in result["error"].lower() and "allow " not in result["error"].lower()
    expected = ["news.example.org", host] if host == "archive.example.org" else ["news.example.org"]
    assert dns_lookups == expected


@pytest.mark.parametrize("target", [
    "https://tracker.example.com/x",           # not approved
    "https://id123.tracker.example/x",         # not approved
    URL.replace("https:", "http:"),             # downgrade, same host
    "http://plain.example.org/x",              # downgrade to an approved host
    URL,                                        # loop
])
def test_refused_redirect_target_is_never_looked_up(redirects, dns_lookups, target):
    locations, opened, idx = redirects
    locations[URL] = target
    result = pages.extract_page(idx, URL)
    assert not result["ok"] and opened == [URL], result
    assert dns_lookups == ["news.example.org"]
    if "tracker" in target:
        assert result["redirect_url"] == target
        assert result["error"].endswith(f"Save that link instead, or allow {target.split('/')[2]} first.")


def test_redirect_to_host_the_allowlist_cannot_name_is_refused_plainly(redirects, dns_lookups):
    # A trailing-dot host would pass the address checks, but the allowlist
    # cannot match or store it, so "allow it" advice could never work.
    locations, opened, idx = redirects
    locations[URL] = "https://news.example.org./new"
    result = pages.extract_page(idx, URL)
    assert not result["ok"] and opened == [URL]
    assert result["error"] == "This page redirects to an address Uoink cannot open."
    assert "redirect_url" not in result and dns_lookups == ["news.example.org"]


@pytest.mark.parametrize("target", ["https://news.example.org./new", "https://bücher.example/new"])
def test_redirect_policy_refuses_unnormalisable_hosts_without_advice(target):
    def transport(url, *, check_public_redirect, **kwargs):
        check_public_redirect(target)
        pytest.fail("a target the allowlist cannot name was accepted")
    idx = Mock()
    idx._conn.execute.return_value = [{"url_pattern": "example.org"}]
    result = pages._fetch_page_html(URL, transport, lambda target: pages.host_is_allowed(idx, target))[2]
    assert result == {"code": "page_redirect", "error": "This page redirects to an address Uoink cannot open."}


def test_redirect_note_escapes_the_final_address(redirects, tmp_path):
    locations, opened, idx = redirects
    locations[URL] = "/new?a=<img src=https://tracker.example/p>&b=![x](https://tracker.example/b)"
    result = pages.extract_page(idx, URL)
    assert result["ok"] and len(opened) == 2, result
    item = pages.persist_page_yoink(idx, result, data_root=tmp_path)
    note = Path(idx.get_yoink(item)["corpus_path"]).read_text(encoding="utf-8")
    line, = [line for line in note.splitlines() if line.startswith("Redirected to: ")]
    assert line.startswith("Redirected to: https://news.example.org/new?a=")
    for raw in ("<", ">", "[", "](", "![", " src"):
        assert raw not in line, line
    assert "<img" not in note and "](https://tracker.example" not in note


@pytest.mark.parametrize("path", ["/new", "/" + "a" * 300])
def test_redirect_shows_only_bounded_public_address(redirects, path):
    locations, opened, idx = redirects
    public = "https://other.example.net" + path
    locations[URL] = public + "?access_token=fixture"
    result = pages.extract_page(idx, URL)
    assert opened == [URL] and result["code"] == "page_redirect"
    shown = result["redirect_url"]
    assert shown == public[:200] and shown in result["error"]
    assert "access_token" not in str(result)
    if len(public) > 200:
        assert public not in result["error"] and "copy the full address" in result["error"]


def test_redirect_with_unsupported_scheme_never_echoes_location(redirects):
    locations, opened, idx = redirects
    locations[URL] = "custom://other.example.net/path?access_token=fixture"
    result = pages.extract_page(idx, URL)
    assert opened == [URL] and not result["ok"] and "redirect_url" not in result
    assert "fixture" not in str(result)


def test_redirect_with_credentials_is_refused_without_echo(redirects):
    locations, opened, idx = redirects
    locations[URL] = "https://user:fixture@other.example.net/new"
    result = pages.extract_page(idx, URL)
    assert opened == [URL] and not result["ok"] and "redirect_url" not in result
    assert "fixture" not in str(result)


def test_approved_redirect_drops_fragment(redirects):
    locations, opened, idx = redirects
    locations[URL] = "/notes/new?view=full#reading"
    final = "https://news.example.org/notes/new?view=full"
    result = pages.extract_page(idx, URL)
    assert result["ok"] and opened == [URL, final]
    assert result["fetched_url"] == final


def test_nav_login_link_does_not_make_an_article_a_wall():
    document = html("meta").replace(b"NAV NOISE", b"Sign in to continue")
    assert article.extract(document, URL)["ok"]


def prose(length):
    """Synthetic reporting with an exact length for the reviewed regressions."""
    text = ("The council opened the river path after workers repaired the bridge. "
            "Residents can reach the station again, and the eastern gate stays open. "
            "Inspectors checked the railings and recorded the repairs in the public log. "
            "The next inspection will cover the footbridge beside the school. ")
    return (text * (length // len(text) + 1))[:length - 1] + "."


@pytest.mark.parametrize("chrome", [
    '<header><a href="/login">Sign in to continue</a></header>',
    '<noscript>Please enable JavaScript</noscript>',
])
def test_short_article_survives_header_login_and_noscript(chrome):
    body = prose(364)
    result = article.extract(f"<title>River path opens</title>{chrome}<article><p>{body}</p></article>", URL)
    assert result["ok"] and result["extraction_engine"] == article.ENGINE
    assert body in result["markdown"]
    assert "Sign in to continue" not in result["markdown"]
    assert "enable JavaScript" not in result["markdown"]


def test_short_article_can_discuss_subscriptions():
    body = "The library lets residents subscribe to read its weekly reports. "
    body += prose(283 - len(body))
    assert len(body) == 283
    result = article.extract(f"<title>Library reports</title><article><p>{body}</p></article>", URL)
    assert result["ok"] and body in result["markdown"]


@pytest.mark.parametrize("sentence,length", [
    ("Please enable JavaScript to continue.", 1519),
    ("Loading the reader.", 399),
    ("Please enable JavaScript to continue.", 3039),
    ("Please enable JavaScript to continue", 1519),
    ("The reader will appear in a moment.", 399),
])
def test_repeated_javascript_shell_is_not_an_article(sentence, length):
    body = ((sentence + " ") * (length // (len(sentence) + 1) + 1))[:length]
    document = f'<title>Reading app</title><body><div id="root">{body}</div><script src="/app.js"></script></body>'
    result = pages.extract_page(None, URL, enforce_allowlist=False,
                                http_open=lambda *a, **k: response(document.encode()))
    assert not result["ok"] and "empty JavaScript page" in result["diagnostic"]
    assert result["markdown"] == ""


def test_single_loader_and_javascript_prompt_without_script():
    loader = article.extract('<body><div>Loading the reader.</div><script src="app.js"></script></body>', URL)
    assert not loader["ok"] and "empty JavaScript page" in loader["diagnostic"]
    prompt = "Please enable JavaScript to continue. " * 80
    result = article.extract(f"<body><div>{prompt}</div></body>", URL)
    assert not result["ok"] and "empty JavaScript page" in result["diagnostic"]


def test_root_skin_flags_do_not_hide_a_server_rendered_article():
    # Wiki skins put feature flags such as "main-menu-pinned-disabled" on <html>.
    result = pages.extract_page(None, URL, enforce_allowlist=False,
                                http_open=lambda *a, **k: response(html("wiki-skin")))
    assert result["ok"] and result["extraction_engine"] == article.ENGINE
    assert result["article_status"] == "found"
    # The JSON-LD headline is the wiki's short description; the name is the title.
    assert result["title"] == result["metadata"]["title"] == "Harbor lanterns"
    assert "dissolves in salt water" in result["markdown"] and "## History" in result["markdown"]
    for unwanted in ("NAV NOISE", "MENU NOISE", "FOOTER NOISE"):
        assert unwanted not in result["markdown"]


@pytest.mark.parametrize("title,ld,expected", [
    ("Harbor lanterns - Example Wiki", {"name": "Harbor lanterns", "headline": "paper lights floated on the tide"},
     "Harbor lanterns"),
    ("River path opens after repairs | Example Daily", {"name": "Example Daily", "headline": "River path opens after repairs"},
     "River path opens after repairs"),
    ("Example Daily | River path opens after repairs", {"name": "Example Daily", "headline": "River path opens after repairs"},
     "River path opens after repairs"),
    ("River path opens after repairs", {"name": "River path opens after repairs today", "headline": "River path opens after repairs"},
     "River path opens after repairs today"),
    ("Example Daily", {"name": "River path opens", "headline": "Repairs finished on the bridge"}, "River path opens"),
    ("Example Daily", {"headline": "River path opens"}, "River path opens"),
    ("Example Daily", {"name": "River path opens"}, "River path opens"),
])
def test_jsonld_headline_wins_only_when_it_matches_the_page_title(title, ld, expected):
    data = json.dumps({"@context": "https://schema.org", "@type": "NewsArticle", **ld})
    # JSON-LD ahead of <title>: the choice waits for the whole document.
    document = (f'<head><script type="application/ld+json">{data}</script><title>{title}</title></head>'
                f"<article><p>{prose(364)}</p></article>")
    assert article.extract(document, URL)["metadata"]["title"] == expected


@pytest.mark.parametrize("root", ['<html class="client-nojs main-menu-pinned">',
                                  '<html><body class="has-sidebar comments-open">'])
def test_root_class_hints_keep_articles_and_shells_apart(root):
    body = prose(364)
    result = article.extract(f'{root}<div class="menu">MENU NOISE</div>'
                             f'<article><p>{body}</p></article><script src="/app.js"></script>', URL)
    assert result["ok"] and body in result["markdown"] and "MENU NOISE" not in result["markdown"]
    shell = article.extract(f'{root}<div id="root"></div><noscript>Please enable JavaScript.</noscript>'
                            '<script src="/app.js"></script>', URL)
    assert not shell["ok"] and "empty JavaScript page" in shell["diagnostic"]


@pytest.mark.parametrize("base,expected", [
    ("https://cdn.example.org/blog/post/", "https://cdn.example.org/blog/post/photo.html"),
    ("/images/", "https://news.example.org/images/photo.html"),
    ("javascript:alert(1)", "https://news.example.org/notes/photo.html"),
    ("data:text/html,x", "https://news.example.org/notes/photo.html"),
    ("https://user:pass@cdn.example.org/", "https://news.example.org/notes/photo.html"),
    ("https://@cdn.example.org/", "https://news.example.org/notes/photo.html"),
])
def test_document_base_controls_safe_relative_links(base, expected):
    document = (f'<head><base href="{base}"></head><article><p>{prose(364)} '
                '<a href="photo.html">Photo</a><a href="javascript:alert(1)">Script</a>'
                '<a href="data:text/html,x">Data</a></p></article>')
    result = article.extract(document, URL)
    assert result["ok"] and f"[Photo]({expected})" in result["markdown"]
    assert result["links"] == [{"href": expected}]


@pytest.mark.parametrize("container,byline", [
    ('<body class="author-jane">', '<span class="byline">Jane Doe</span>'),
    ('<body><div class="authority">City Desk</div>', '<span class="author">Jane Doe</span>'),
    ('<body><div class="author-box">Report by Jane Doe</div>', '<span id="article-author">Jane Doe</span>'),
])
def test_visible_byline_uses_shortest_matching_token(container, byline):
    document = f"{container}<article>{byline}<p>{prose(364)}</p></article></body>"
    assert article.extract(document, URL)["metadata"]["author"] == "Jane Doe"


@pytest.mark.parametrize("tag", ["header", "nav"])
def test_header_login_form_does_not_veto_div_article(tag):
    body = prose(2404)
    document = (f'<{tag}><form class="login-wall"><input type="password">'
                f'<h2>Sign in to continue</h2></form></{tag}>'
                f'<div class="content"><h1>River path opens</h1><p>{body}</p></div>')
    result = article.extract(document, URL)
    assert result["ok"] and body in result["markdown"]
    assert "Sign in" not in result["markdown"]


@pytest.mark.parametrize("length", [93, 125, 199])
def test_one_paragraph_brief_is_labeled_short_article(length):
    body = prose(length)
    document = f'<title>River path opens</title><article><p>{body}</p></article><script src="analytics.js"></script>'
    result = pages.extract_page(None, URL, enforce_allowlist=False,
                                http_open=lambda *a, **k: response(document.encode()))
    assert result["ok"] and body in result["markdown"]
    assert result["extraction_engine"] == article.ENGINE
    assert result["article_status"] == "short_article" and result["diagnostic"] == "short article"


def test_short_heading_or_untitled_snippet_is_not_a_brief():
    for document in (f"<article><p>{prose(125)}</p></article>",
                     f"<title>Menu</title><article><h1>{prose(125)}</h1></article>"):
        assert not article.extract(document, URL)["ok"]


@pytest.mark.parametrize("browser", [False, True])
@pytest.mark.parametrize("limit", ["depth", "size"])
def test_extractor_limits_try_fallbacks(monkeypatch, browser, limit):
    body = prose(364)
    document = f"<title>River path opens</title><p>{body}</p>"
    if limit == "depth":
        document = "<div>" * 90 + document + "</div>" * 90
    else:
        monkeypatch.setattr(article, "MAX_INPUT", 100)
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", browser)
    monkeypatch.setattr(pages, "_settings_reader", lambda: {"agent_page_capture": "public"})  # 3.20 review: renderer needs open pages
    crawler = Mock(return_value={"ok": True, "markdown": body})
    monkeypatch.setattr(pages, "_extract_crawl4ai", crawler)
    result = pages.extract_page(None, URL, enforce_allowlist=False, check_url=lambda u: u,
                                http_open=lambda *a, **k: response(document.encode()))
    assert result["ok"] and body in result["markdown"]
    assert result["extraction_engine"] == "stdlib"
    crawler.assert_not_called()
    assert "limit" in result["extraction_attempts"][0]["diagnostic"]
    assert len(result["extraction_attempts"]) == 2


@pytest.mark.parametrize("browser", [False, True])
def test_deep_brief_is_recovered_and_labeled(monkeypatch, browser):
    body = prose(125)
    document = "<div>" * 90 + f"<title>River path opens</title><p>{body}</p>" + "</div>" * 90
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", browser)
    monkeypatch.setattr(pages, "_extract_crawl4ai", Mock(return_value={"ok": True, "title": "River path opens", "markdown": body}))
    result = pages.extract_page(None, URL, enforce_allowlist=False, check_url=lambda u: u,
                                http_open=lambda *a, **k: response(document.encode()))
    assert result["ok"] and result["article_status"] == "short_article"
    assert result["diagnostic"] == result["extraction_attempts"][-1]["diagnostic"] == "short article"


def test_fetch_byte_cap_is_terminal(monkeypatch):
    primary, crawler = Mock(), Mock()
    monkeypatch.setattr(article, "extract", primary)
    monkeypatch.setattr(pages, "_extract_crawl4ai", crawler)
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", True)
    result = pages.extract_page(None, URL, enforce_allowlist=False,
                                http_open=lambda *a, **k: response(b"x" * (pages._PAGE_MAX_BYTES + 1)))
    assert not result["ok"] and result["code"] == "page_fetch_too_large"
    primary.assert_not_called()
    crawler.assert_not_called()


@pytest.mark.parametrize("name", ["login", "paywall"])
def test_long_account_boilerplate_does_not_make_a_wall_an_article(name):
    boilerplate = b"<p>Members can manage their account preferences and billing details here. </p>" * 80
    document = html(name).replace(b"</main>", boilerplate + b"</main>")
    result = article.extract(document, URL)
    assert not result["ok"] and "login or paywall" in result["diagnostic"]


@pytest.mark.parametrize("target", ["javascript:alert(1)", "data:text/html,x", "file:///tmp/x",
                                    "ftp://example.org/x", "java\nscript:alert(1)", "//user:pass@example.org/x"])
def test_non_http_or_credential_links_are_dropped(target):
    assert article.safe_link(target, URL) is None


@pytest.mark.parametrize("name,expected", [
    ("noisy-news", {"title": "A reservoir returns", "author": "Mira Vale",
                    "published_date": "2026-10-20", "site_name": "Test Gazette"}),
    ("meta", {"title": "Repairing the west window", "author": "Rowan Moss",
              "published_date": "2026-10-21T08:30:00Z", "site_name": "Workshop Notes"}),
])
def test_jsonld_and_meta_attribution(name, expected):
    assert article.extract(html(name), URL)["metadata"] == expected


def test_sibling_joining_link_density_and_class_hints():
    paragraph = "The researchers measured the channel, recorded the current and checked the banks. " * 3
    document = (f'<body><div class="sidebar"><p>{paragraph * 4}</p></div>'
                f'<div class="entry"><p>{paragraph}</p></div><div class="ads">AD NOISE</div>'
                f'<div class="entry"><p>SECOND SECTION {paragraph}</p></div>'
                f'<div><p><a href="/catalog">LINK FARM {paragraph * 5}</a></p></div></body>')
    result = article.extract(document, URL)
    assert result["ok"] and "SECOND SECTION" in result["markdown"]
    assert "LINK FARM" not in result["markdown"] and "AD NOISE" not in result["markdown"]


def test_missing_body_and_short_candidate_cannot_be_rescued_by_regex():
    result = pages.extract_page(None, URL, enforce_allowlist=False,
                               http_open=lambda *a, **k: response(b"<article><p>Short teaser.</p></article>"))
    assert not result["ok"] and "too little main text" in result["diagnostic"]
    assert [a["engine"] for a in result["extraction_attempts"]] == [article.ENGINE, "stdlib"]


def test_fallback_order_and_single_static_fetch(monkeypatch):
    fetched = Mock(side_effect=lambda *a, **k: response(html("noisy-news")))
    monkeypatch.setattr(article, "extract", Mock(side_effect=ValueError("private details")))
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", True)
    monkeypatch.setattr(pages, "_settings_reader", lambda: {"agent_page_capture": "public"})  # 3.20 review: renderer needs open pages
    crawler = Mock(side_effect=RuntimeError("private browser details"))
    monkeypatch.setattr(pages, "_extract_crawl4ai", crawler)
    result = pages.extract_page(None, URL, enforce_allowlist=False, http_open=fetched, check_url=lambda u: u)
    assert result["ok"] and result["extraction_engine"] == "stdlib"
    assert [a["engine"] for a in result["extraction_attempts"]] == [article.ENGINE, "stdlib"]
    crawler.assert_not_called()
    assert all(a["version"] for a in result["extraction_attempts"])
    assert "private" not in json.dumps(result)
    fetched.assert_called_once()


def test_js_shell_requires_a_browser_tab_capture(monkeypatch):
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", True)
    monkeypatch.setattr(pages, "_settings_reader", lambda: {"agent_page_capture": "public"})  # 3.20 review: renderer needs open pages
    crawler = Mock(return_value={"ok": True, "url": URL, "markdown": prose(364)})
    monkeypatch.setattr(pages, "_extract_crawl4ai", crawler)
    def run():
        return pages.extract_page(None, URL, enforce_allowlist=False, check_url=lambda u: u,
                                  http_open=lambda *a, **k: response(html("js-shell")))
    result = run()
    assert not result["ok"] and result["code"] == "article_body_not_found"
    assert result["page_state"] == "shell"
    crawler.assert_not_called()
    crawler.return_value = {"ok": True, "markdown": "Sign in to continue"}
    assert not run()["ok"]
    crawler.return_value = {"ok": True, "markdown": "Loading the reader. " * 21}
    assert not run()["ok"]


def test_fetch_refusal_never_runs_extractors(monkeypatch):
    primary = Mock()
    monkeypatch.setattr(article, "extract", primary)
    crawler = Mock()
    monkeypatch.setattr(pages, "_extract_crawl4ai", crawler)
    def refuse(*args, **kwargs):
        raise pages.source_subscriptions.ServiceError("unsupported_source", "Blocked target")
    monkeypatch.setattr(pages.source_subscriptions, "public_http_open", refuse)
    result = pages.extract_page(None, URL, enforce_allowlist=False)
    assert not result["ok"]
    primary.assert_not_called()
    crawler.assert_not_called()


@pytest.mark.parametrize("browser", [False, True])
def test_private_target_refusal_has_no_fetch_or_extraction_provenance(monkeypatch, browser):
    url = "http://192.168.1.2/private-page"
    clock = Mock(return_value="2026-10-24T01:00:00Z")
    monkeypatch.setattr(pages, "_now_iso", clock)
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", browser)
    expected = {"ok": False, "url": url, "code": "unsupported_source",
                "error": "fetch failed: Loopback, link-local and private targets are refused"}
    assert pages.extract_page(None, url, enforce_allowlist=False) == expected
    clock.return_value = "2026-10-24T02:00:00Z"
    assert pages.extract_page(None, url, enforce_allowlist=False) == expected
    assert pages._extract_stdlib(url, include_screenshot=False) == expected
    clock.assert_not_called()


def test_publication_preserves_identity_and_adds_provenance(tmp_path):
    import index
    idx = index.Index.open(tmp_path / "index.db")
    try:
        result = pages.extract_page(None, URL, enforce_allowlist=False,
                                    http_open=lambda *a, **k: response(html("meta")))
        identifier = pages.persist_page_yoink(idx, result, data_root=tmp_path / "corpus")
        assert identifier == "page_" + hashlib.sha1(URL.encode()).hexdigest()[:11]
        row = idx.get_yoink(identifier)
        assert row["author"] == row["channel"] == "Rowan Moss"
        sidecar = json.loads(Path(row["sidecar_path"]).read_text(encoding="utf-8"))
        metadata = json.loads(row["metadata_json"])
        assert sidecar["schema_version"] == 2
        for key in ("extraction_engine", "extraction_version", "fetched_at", "article_status"):
            assert sidecar[key] == metadata[key] == result[key]
        saved = Path(row["corpus_path"]).read_text(encoding="utf-8")
        assert "**Published:** 2026-10-21T08:30:00Z" in saved
        assert saved.count("# Repairing the west window") == 1
        assert pages.persist_page_yoink(idx, result, data_root=tmp_path / "corpus") == identifier
    finally:
        idx.close()


def png():
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (40, 90, 160)).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.parametrize("head,expected", [
    ('<meta property="og:image" content="/media/lead.png"><meta name="twitter:image" content="https://cdn.example.org/t.png">',
     "https://news.example.org/media/lead.png"),
    ('<meta property="og:image" content="data:image/png;base64,AAAA"><meta name="twitter:image" content="t.png">',
     "https://news.example.org/notes/t.png"),
    ('<link rel="image_src" href="//cdn.example.org/src.png">', "https://cdn.example.org/src.png"),
    ('<base href="https://cdn.example.org/a/"><meta property="og:image" content="lead.png">',
     "https://cdn.example.org/a/lead.png"),
    ('<meta property="og:image" content="  ">', None),
])
def test_lead_image_prefers_og_then_twitter_then_image_src(head, expected):
    result = article.extract(f"<head><title>River path opens</title>{head}</head>"
                             f"<article><p>{prose(364)}</p></article>", URL)
    assert result["ok"] and result["metadata"].get("image") == expected


def capture(tmp_path, http_open, document=None):
    import index
    idx = index.Index.open(tmp_path / "index.db")
    try:
        result = pages.extract_page(None, URL, enforce_allowlist=False,
                                    http_open=lambda *a, **k: response(document or html("wiki-skin")))
        # 3.20 review: saved as the dashboard user would, so the lead image follows open-page rules.
        identifier = pages.persist_page_yoink(idx, result, data_root=tmp_path / "corpus", http_open=http_open,
                                              actor="user")
        return idx.get_yoink(identifier)
    finally:
        idx.close()


@pytest.mark.parametrize("host", ["news.example.org", "images.other.test"])
def test_page_lead_image_becomes_the_library_thumbnail(tmp_path, host):
    opened = []
    def http_open(url, **kwargs):
        opened.append((url, kwargs))
        return response(png())
    path = "/media/thumb/harbor-lanterns-960.jpg"
    url = f"https://{host}{path}"
    document = html("wiki-skin")
    if host != "news.example.org":
        document = document.replace(path.encode(), url.encode())
    row = capture(tmp_path, http_open, document)
    # The Library row and reader look for thumbnail.jpg beside the corpus file.
    folder = Path(row["corpus_path"]).parent
    assert (folder / "thumbnail.jpg").read_bytes().startswith(b"\xff\xd8\xff")
    assert [image_url for image_url, _ in opened] == [url]
    assert opened[0][1]["timeout"] == pages._PAGE_FETCH_TIMEOUT_SEC
    assert json.loads(row["metadata_json"])["image"] == opened[0][0]
    assert sorted(p.name for p in folder.iterdir()) == ["page.json", "page.md", "thumbnail.jpg"]


def failing_image(kind):
    def http_open(url, **kwargs):
        if kind == "error":
            raise OSError("image host unavailable")
        if kind == "status":
            body = response(png())
            body.status = 404
            return body
        if kind == "html":
            return response(b"<!doctype html><title>Not an image</title>")
        if kind == "large":
            import images
            return response(png() + b"\0" * images.MAX_IMAGE_BYTES)
        return response(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)  # right magic, no image
    return http_open


@pytest.mark.parametrize("kind", ["error", "status", "html", "large", "corrupt"])
def test_failed_lead_image_never_fails_the_capture(tmp_path, kind):
    row = capture(tmp_path, failing_image(kind))
    assert row and Path(row["corpus_path"]).is_file()
    assert sorted(p.name for p in Path(row["corpus_path"]).parent.iterdir()) == ["page.json", "page.md"]


def test_lead_image_uses_the_public_network_policy(tmp_path, monkeypatch):
    refused = []
    public_open = pages.source_subscriptions.public_http_open
    def spy(url, **kwargs):
        try:
            return public_open(url, **kwargs)
        except pages.source_subscriptions.ServiceError as exc:
            refused.append(exc.code)
            raise
    monkeypatch.setattr(pages.source_subscriptions, "public_http_open", spy)
    document = html("wiki-skin").replace(b"/media/thumb/harbor-lanterns-960.jpg", b"http://192.168.1.2/lead.jpg")
    row = capture(tmp_path, None, document)
    assert refused == ["unsupported_source"]
    assert not (Path(row["corpus_path"]).parent / "thumbnail.jpg").exists()


def test_page_without_lead_image_or_other_sources_fetch_nothing(tmp_path):
    http_open = Mock(side_effect=AssertionError("no image fetch expected"))
    assert capture(tmp_path, http_open, html("meta"))
    result = {"ok": True, "url": "https://www.reddit.com/r/example/comments/1", "title": "Thread",
              "markdown": prose(364), "metadata": {"image": "https://cdn.example.org/t.png"}}
    import index
    idx = index.Index.open(tmp_path / "reddit.db")
    try:
        assert pages.persist_page_yoink(idx, result, data_root=tmp_path / "corpus", source_type="reddit_thread",
                                        subfolder="Reddit", slug_prefix="reddit", http_open=http_open)
    finally:
        idx.close()
    http_open.assert_not_called()


def test_bounds_and_malformed_html(monkeypatch):
    assert article.extract("<div>" * 100 + "x", URL)["code"] == "article_extraction_limit"
    assert article.extract(b"x" * (article.MAX_INPUT + 1), URL)["code"] == "article_extraction_limit"
    monkeypatch.setattr(article, "MAX_NODES", 10)
    assert article.extract("<p>words</p>" * 11, URL)["code"] == "article_extraction_limit"
    monkeypatch.setattr(article, "MAX_NODES", 40000)
    monkeypatch.setattr(article, "MAX_SECONDS", -1)
    assert "time limit" in article.extract(html("meta"), URL)["diagnostic"]


def test_two_megabyte_page_has_bounded_time_and_output():
    paragraph = b"<p>A synthetic field report describes the water, the bank and the instrument readings in detail. </p>"
    start, end = b'<article class="content">', b"</article>"
    count = (2 * 1024 * 1024 - len(start) - len(end)) // len(paragraph)
    raw = start + paragraph * count
    raw += b" " * (2 * 1024 * 1024 - len(raw) - len(end)) + end
    before = time.perf_counter()
    result = article.extract(raw, URL)
    elapsed = time.perf_counter() - before
    print(f"2 MiB article: {elapsed:.3f}s, {len(result['markdown'])} Markdown characters")
    assert result["ok"], result
    assert elapsed < 3.0
    assert len(result["markdown"]) <= article.MAX_MARKDOWN
    assert result["output_truncated"]


def test_packaging_and_adapted_notices():
    root = Path(__file__).resolve().parents[1]
    assert "article_extractor.py" in (root / "build.ps1").read_text(encoding="utf-8")
    assert 'Source: "staging\\article_extractor.py"' in (root / "installer/uoink.iss").read_text(encoding="utf-8")
    assert "article_extractor.py" in json.loads((root / "scripts/mac/payload.json").read_text())["paths"]
    import importlib.util
    spec = importlib.util.spec_from_file_location("article_notices", root / "scripts/gen_third_party_notices.py")
    notices = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(notices)
    assert notices.ADAPTED_TEXT_BLOCK in (root / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    assert (root / "third-party-notices/mozilla-readability-APACHE-2.0.txt").is_file()
