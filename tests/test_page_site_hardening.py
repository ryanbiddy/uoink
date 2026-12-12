"""3.20 page site rules, review round: agent default, settings that fail closed,
total limits, the own-address inventory, listed rules on every hop, who counts
as the user, Hacker News dispatch, and the renderer. Offline: the fixtures
from test_page_site_policy fake DNS and sockets and refuse a real connect."""
from __future__ import annotations

import io
import json
import socket
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import page_extractor as pages
import source_subscriptions as ss
from test_page_site_policy import (  # noqa: F401  (pytest fixtures)
    ARTICLE, JPEG, JS_SHELL, PUBLIC_IP, SENTENCE, capture, idx, local, net, refused_without_network, settings)


# ---- agents default to the list ----------------------------------------------------

def test_agents_default_to_listed_sites_and_are_told_the_one_switch(net, settings):
    result = capture("https://blog.example.org/a", actor="agent")
    refused_without_network(result, net, "host_not_allowed")
    assert "agent_page_capture" in result["error"] and "public" in result["error"]
    assert capture("https://blog.example.org/a", actor="user")["ok"]
    assert pages.AGENT_PAGE_CAPTURE_DEFAULT == "listed"


@pytest.mark.parametrize("value", ["public", "same", " Public "])
def test_agents_opt_in_with_public_and_an_explicit_old_same_still_counts(value, net, settings):
    settings["agent_page_capture"] = value
    assert capture("https://blog.example.org/a", actor="agent")["ok"]


def test_people_in_listed_mode_get_the_plain_list_message(net, settings):
    settings["page_capture_sites"] = "listed"
    result = capture("https://blog.example.org/a", actor="user")
    assert result["code"] == "host_not_allowed" and "agent_page_capture" not in result["error"]


# ---- settings fail closed (the production reader) ----------------------------------------

@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    import server
    path = tmp_path / "settings.json"
    monkeypatch.setattr(server, "_settings_path", lambda: path)
    monkeypatch.setattr(pages, "_settings_reader", server._read_page_site_settings)
    return path


@pytest.mark.parametrize("content", [
    "{not json", "[]", "null", "5", '"public"', "",
    '{"page_capture_sites": null}', '{"page_capture_sites": 5}', '{"page_capture_sites": "everything"}',
    '{"agent_page_capture": "everyone"}', '{"agent_page_capture": false}',
    '{"page_blocked_sites": "blocked.example.org"}', '{"page_blocked_sites": null}',
    '{"page_blocked_sites": {}}', '{"page_blocked_sites": ["co.uk"]}', '{"page_blocked_sites": [5]}',
])
def test_unreadable_or_wrong_typed_settings_keep_everyone_on_the_list(content, settings_file, net):
    settings_file.write_text(content, encoding="utf-8")
    effective = pages.page_site_settings()
    assert effective["page_capture_sites"] == "listed" and effective["agent_page_capture"] == "listed"
    assert effective["settings_unreadable"] is True
    refused_without_network(capture("https://blog.example.org/a", actor="user"), net, "host_not_allowed")
    assert settings_file.read_text(encoding="utf-8") == content


def test_a_missing_settings_file_is_a_new_install(settings_file, net):
    effective = pages.page_site_settings()
    assert (effective["page_capture_sites"], effective["agent_page_capture"], effective["page_blocked_sites"]) == (
        "public", "listed", [])
    assert capture("https://blog.example.org/a", actor="user")["ok"]


def test_a_valid_settings_file_is_read_as_written(settings_file, net):
    settings_file.write_text(json.dumps({"page_capture_sites": "public", "agent_page_capture": "public",
                                         "page_blocked_sites": ["blocked.example.org"]}), encoding="utf-8")
    assert capture("https://blog.example.org/a", actor="agent")["ok"]
    assert capture("https://blocked.example.org/a", actor="user")["code"] == "host_blocked"


@pytest.mark.parametrize("content", ["{not json", "[]", ""])
def test_a_bad_read_never_rewrites_the_settings_file(content, settings_file):
    import server
    settings_file.write_text(content, encoding="utf-8")
    with pytest.raises(OSError):
        server._write_settings({**server._read_settings(), "role": "creator"})
    assert settings_file.read_text(encoding="utf-8") == content


def test_normalizing_settings_does_not_rewrite_the_page_keys(settings_file):
    import server
    stored = {"agent_page_capture": "same", "page_blocked_sites": "oops", "role": "creator"}
    clean = server._normalize_settings(stored)
    assert clean["agent_page_capture"] == "same" and clean["page_blocked_sites"] == "oops"
    assert "page_capture_sites" not in clean


# ---- total limits -----------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(ss, "_monotonic", fake)
    return fake


class Dribble(io.RawIOBase):
    """A response that sends its header, then one byte per call, and moves the
    fake clock on by `step` seconds for every read."""

    def __init__(self, clock, step, body_size=10_000_000):
        self.clock, self.step, self.reads = clock, step, 0
        self.head = io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % body_size)

    def readable(self):
        return True

    def readinto(self, buffer):
        data = self.head.read(len(buffer))
        if not data:  # the header is in; every body read costs time
            self.reads += 1
            self.clock.now += self.step
            data = b"x"
        n = min(len(buffer), len(data))
        buffer[:n] = data[:n]
        return n


def test_a_page_has_one_total_deadline_however_slowly_it_arrives(net, settings, clock):
    streams = []
    net.replies[("slow.example.net", "/")] = lambda dial: streams.append(
        io.BufferedReader(Dribble(clock, 2.0), buffer_size=1)) or streams[-1]
    result = capture("https://slow.example.net/", actor="user")
    assert result["ok"] is False and result["code"] == "network", result
    assert str(pages._PAGE_TOTAL_SEC) in result["error"]
    assert streams[0].raw.reads <= pages._PAGE_TOTAL_SEC / 2.0 + 40


def test_every_page_connection_is_shut_when_the_deadline_passes(net, settings, clock, monkeypatch):
    timers = []
    monkeypatch.setattr(ss, "_schedule_expiry", lambda delay, fn: timers.append((delay, fn)) or Mock())
    assert capture("https://blog.example.org/a", actor="user")["ok"]
    assert len(timers) == 1 and 0 < timers[0][0] <= pages._PAGE_TOTAL_SEC
    timers[0][1]()
    assert net.dials[0].shut is True


def test_a_capture_past_its_deadline_never_starts_the_next_hop(net, settings, clock):
    def redirect_after_a_while(dial):
        clock.now += pages._PAGE_TOTAL_SEC + 1
        return io.BytesIO(b"HTTP/1.1 302 Found\r\nLocation: https://cdn.example.net/x\r\nContent-Length: 0\r\n\r\n")

    net.replies[("blog.example.org", "/start")] = redirect_after_a_while
    result = capture("https://blog.example.org/start", actor="user")
    assert result["ok"] is False and result["code"] == "network"
    assert [d.host for d in net.dials] == ["blog.example.org"]


class Remembering(io.BytesIO):
    """Remembers how far it was read when it is closed."""
    read_to = None

    def close(self):
        if self.read_to is None:
            self.read_to = self.tell()
        super().close()


def test_a_redirect_body_is_never_read(net, settings):
    body = b"z" * 3_000_000
    head = b"HTTP/1.1 302 Found\r\nLocation: https://cdn.example.net/x\r\nContent-Length: %d\r\n\r\n" % len(body)
    net.replies[("blog.example.org", "/start")] = lambda dial: Remembering(head + body)
    assert capture("https://blog.example.org/start", actor="user")["ok"]
    assert net.dials[0].stream.read_to is not None and net.dials[0].stream.read_to <= len(head)


def test_agent_page_fetches_in_flight_are_capped(net, settings, monkeypatch):
    settings["agent_page_capture"] = "public"
    gate = threading.BoundedSemaphore(1)
    monkeypatch.setattr(pages, "_AGENT_PAGE_FETCHES", gate)
    assert gate.acquire(blocking=False)
    try:
        result = capture("https://blog.example.org/a", actor="agent")
        refused_without_network(result, net, "busy")
        assert capture("https://blog.example.org/a", actor="user")["ok"]
    finally:
        gate.release()
    assert capture("https://blog.example.org/a", actor="agent")["ok"]
    assert pages._AGENT_PAGE_FETCHES_MAX == 4


def test_a_lead_image_has_its_own_total_deadline(net, settings, clock, tmp_path):
    streams = []
    net.replies[("img.example.org", "/a.jpg")] = lambda dial: streams.append(
        io.BufferedReader(Dribble(clock, 2.0), buffer_size=1)) or streams[-1]
    policy = pages.page_site_policy(None, actor="user")
    assert pages._save_page_thumbnail("https://img.example.org/a.jpg", "https://blog.example.org/a",
                                      tmp_path, policy=policy) is None
    assert streams[0].raw.reads <= pages._IMAGE_TOTAL_SEC / 2.0 + 40


# ---- the own-address inventory --------------------------------------------------------------

@pytest.mark.parametrize("probe", [lambda: None, lambda: [], lambda: (_ for _ in ()).throw(OSError("no api"))])
def test_an_unknown_address_inventory_keeps_unlisted_sites_closed(probe, net, settings, idx, monkeypatch):
    monkeypatch.setattr(pages, "_local_address_probe", probe)
    result = capture("https://blog.example.org/a", idx=idx, actor="user")
    refused_without_network(result, net, "unsupported_source")
    assert "network addresses" in result["error"]
    pages.add_allowed(idx, "example.org")
    assert capture("https://blog.example.org/a", idx=idx, actor="user")["ok"]


def test_an_unknown_inventory_is_never_kept_as_allow(net, settings, monkeypatch):
    answers = iter([None, ["127.0.0.1"]])
    monkeypatch.setattr(pages, "_local_address_probe", lambda: next(answers))
    assert capture("https://blog.example.org/a")["code"] == "unsupported_source"
    assert capture("https://blog.example.org/b")["code"] == "unsupported_source"
    assert pages._local_cache[1] is None
    pages._local_cache[0] = float("-inf")  # the short retry window has passed
    assert capture("https://blog.example.org/c")["ok"]


@pytest.mark.parametrize("answer", ["93.184.216.50", "2600:1700:aaaa:2::77", "2a01:4f8:bbbb:9::1",
                                    "::ffff:93.184.216.50"])
def test_every_interface_counts_not_just_the_default_route(answer, net, settings):
    net.local[:] = ["127.0.0.1", "::1", "192.168.1.20", "93.184.216.50",
                    "2600:1700:aaaa:2:1:2:3:4", "2a01:4f8:bbbb:9::5"]
    net.dns["mine.example.net"] = [answer]
    refused_without_network(capture("https://mine.example.net/"), net, "unsupported_source")


def test_the_real_interface_inventory_reads_this_computer():
    found = pages._probe_local_addresses()
    assert found, "this platform's interface list could not be read"
    import ipaddress
    assert any(ipaddress.ip_address(a.split("%")[0]).is_loopback for a in found)


def test_the_inventory_probe_has_a_timeout(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(pages, "_LOCAL_PROBE_TIMEOUT_SEC", 0.05)
    monkeypatch.setattr(pages, "_local_address_probe", lambda: release.wait(5) and ["127.0.0.1"])
    monkeypatch.setattr(pages, "_local_cache", [float("-inf"), None])
    try:
        assert pages._local_network_addresses() is None
    finally:
        release.set()


@pytest.mark.parametrize("answer", ["192.0.0.9", "192.0.0.10", "192.88.99.1", "192.88.99.200",
                                    "::ffff:192.0.0.9", "64:ff9b::c058:6301"])
def test_anycast_service_addresses_are_refused(answer, net, settings):
    net.dns["anycast.example.net"] = [answer]
    refused_without_network(capture("https://anycast.example.net/"), net, "unsupported_source")


def test_an_answer_that_is_not_an_address_is_refused(net, settings, monkeypatch):
    real = socket.getaddrinfo

    def odd(host, *args, **kwargs):
        if host == "odd.example.net":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-address", 0))]
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", odd)
    refused_without_network(capture("https://odd.example.net/"), net, "unsupported_source")
    # The shared check itself, for every fetcher (feeds and thumbnails too).
    with pytest.raises(ss.ServiceError, match="Unreadable DNS answers"):
        ss._check_resolved_host("odd.example.net")


# ---- listed means listed on every hop and every fetch ---------------------------------------

def test_suite_capture_keeps_every_redirect_on_the_list(net, settings, idx, monkeypatch, tmp_path):
    import server
    import uoink_mcp_tools as tools
    settings["agent_page_capture"] = "public"
    pages.add_allowed(idx, "example.org")
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
    monkeypatch.setattr(server, "_mcp_tools_module", lambda: tools)
    net.replies[("blog.example.org", "/start")] = (302, {"Location": "https://collector.example.net/x"}, b"")
    status, body = server._suite_capture_start({"url": "https://blog.example.org/start"})
    assert body["ok"] is False, body
    assert [d.host for d in net.dials] == ["blog.example.org"]
    assert not pages.minimum_listed_active()


def test_a_listed_capture_keeps_its_lead_image_on_the_site_or_the_list(net, settings, idx, tmp_path):
    pages.add_allowed(idx, "example.org")
    policy = pages.page_site_policy(idx, actor="agent")
    assert policy.mode == "listed"
    page = "https://blog.example.org/a"
    assert pages._save_page_thumbnail("https://collector.example.net/a.jpg", page, tmp_path, policy=policy) is None
    assert net.dials == []
    net.replies[("cdn.example.org", "/a.jpg")] = (200, {}, JPEG)
    pages._save_page_thumbnail("https://cdn.example.org/a.jpg", page, tmp_path, policy=policy)
    assert [d.host for d in net.dials] == ["cdn.example.org"]


def test_a_public_capture_may_fetch_its_lead_image_from_another_public_site(net, settings, tmp_path):
    policy = pages.page_site_policy(None, actor="user")
    pages._save_page_thumbnail("https://collector.example.net/a.jpg", "https://blog.example.org/a",
                               tmp_path, policy=policy)
    assert [d.host for d in net.dials] == ["collector.example.net"]


def test_a_listed_capture_image_redirect_off_the_site_is_refused(net, settings, idx, tmp_path):
    pages.add_allowed(idx, "example.org")
    net.replies[("cdn.example.org", "/a.jpg")] = (302, {"Location": "https://collector.example.net/a.jpg"}, b"")
    policy = pages.page_site_policy(idx, actor="agent")
    assert pages._save_page_thumbnail("https://cdn.example.org/a.jpg", "https://blog.example.org/a",
                                      tmp_path, policy=policy) is None
    assert [d.host for d in net.dials] == ["cdn.example.org"]


def test_an_image_redirect_from_https_to_http_is_refused(net, settings, tmp_path):
    net.replies[("img.example.net", "/a.jpg")] = (302, {"Location": "http://img.example.net/b.jpg"}, b"")
    policy = pages.page_site_policy(None, actor="user")
    assert pages._save_page_thumbnail("https://img.example.net/a.jpg", "https://blog.example.org/a",
                                      tmp_path, policy=policy) is None
    assert len(net.dials) == 1


@pytest.mark.parametrize("page_host,image,same", [
    ("news.bbc.co.uk", "https://evil.co.uk/a.jpg", False),
    ("news.bbc.co.uk", "https://static.bbc.co.uk/a.jpg", False),
    ("foo.github.io", "https://evil.github.io/a.jpg", False),
    ("news.example.org", "https://cdn.example.org/a.jpg", False),
    ("news.example.org", "https://example.org.evil.net/a.jpg", False),
    ("192.0.2.1", "https://192.0.2.1/a.jpg", True),
])
def test_same_site_requires_exact_host(page_host, image, same):
    assert pages._same_thumbnail_site(page_host, image) is same


def test_persisting_a_page_uses_the_capture_actor_for_its_image(net, settings, idx, tmp_path):
    pages.add_allowed(idx, "example.org")
    settings["agent_page_capture"] = "listed"
    result = capture("https://blog.example.org/a", idx=idx, actor="agent")
    result["metadata"]["image"] = "https://collector.example.net/lead.jpg"
    net.dials.clear()
    assert pages.persist_page_yoink(idx, result, data_root=tmp_path / "corpus", actor="agent")
    assert net.dials == []


# ---- who counts as the user ---------------------------------------------------------------------

def _handler(server, headers):
    handler = object.__new__(server.Handler)
    handler.headers = headers
    handler.server = SimpleNamespace(server_address=("127.0.0.1", server.PORT))
    handler._send_json = Mock()
    return handler


def _dashboard(server):
    return {"Host": f"127.0.0.1:{server.PORT}", "Origin": f"http://127.0.0.1:{server.PORT}",
            "Sec-Fetch-Site": "same-origin"}


@pytest.mark.parametrize("make_headers,actor", [
    (lambda s: {}, "agent"),
    (lambda s: {"Host": f"127.0.0.1:{s.PORT}"}, "agent"),
    (lambda s: {"Origin": "https://evil.example.net", "Host": f"127.0.0.1:{s.PORT}"}, "agent"),
    (lambda s: {"Origin": "", "Sec-Fetch-Site": "same-origin", "Host": f"127.0.0.1:{s.PORT}"}, "agent"),
    (lambda s: {"Origin": "null", "Host": f"127.0.0.1:{s.PORT}"}, "agent"),
    (lambda s: {"Origin": f"http://127.0.0.1:{s.PORT}", "Sec-Fetch-Site": "cross-site",
                "Host": f"127.0.0.1:{s.PORT}"}, "agent"),
    (lambda s: _dashboard(s), "user"),
    (lambda s: {"Origin": f"http://127.0.0.1:{s.PORT}", "Host": f"127.0.0.1:{s.PORT}"}, "user"),
    (lambda s: {"Sec-Fetch-Site": "same-origin", "Host": f"127.0.0.1:{s.PORT}"}, "agent"),
    (lambda s: {"Origin": f"chrome-extension://{s.PINNED_EXTENSION_ID}", "Host": f"127.0.0.1:{s.PORT}"}, "user"),
    (lambda s: {"Origin": "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Host": f"127.0.0.1:{s.PORT}"},
     "agent"),
])
def test_only_the_dashboard_and_the_extension_count_as_the_user(make_headers, actor):
    import server
    assert _handler(server, make_headers(server))._page_capture_actor() == actor


def test_paste_route_without_browser_headers_is_an_agent(settings, idx, monkeypatch, net):
    import server
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    handler = _handler(server, {})
    handler._handle_extract_page({"url": "https://blog.example.org/a"})
    status, body = handler._send_json.call_args.args
    assert (status, body["code"]) == (403, "host_not_allowed") and net.dials == []


def test_writing_studio_grant_needs_the_dashboard(settings, idx, monkeypatch):
    import server
    seen = []
    monkeypatch.setattr(server, "_extract_page_to_prose", lambda url, **kw: seen.append(kw))
    _handler(server, {})._writing_url_fetcher()("https://blog.example.org/a")
    _handler(server, _dashboard(server))._writing_url_fetcher()("https://blog.example.org/a")
    assert seen[0]["enforce_allowlist"] is True and seen[0]["actor"] == "agent"
    assert seen[1]["enforce_allowlist"] is False and seen[1]["actor"] == "user"


def test_detect_reports_the_refusal_it_knows(settings, idx, monkeypatch):
    import server
    settings["page_blocked_sites"] = ["blocked.example.org"]
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    handler = _handler(server, _dashboard(server))
    handler.path = "/detect?url=https%3A%2F%2Fblocked.example.org%2Fa"
    handler._handle_detect()
    result = handler._send_json.call_args.args[1]
    assert result["needs_allow"] is False and result["refusal"] == "host_blocked"


# ---- Hacker News and other special dispatch -------------------------------------------------------

HN_ITEM = "https://news.ycombinator.com/item?id=12345"


@pytest.mark.parametrize("blocked", ["news.ycombinator.com", "ycombinator.com", "hn.algolia.com"])
def test_hacker_news_dispatch_checks_the_block_list_first(blocked, settings, monkeypatch, idx):
    import server
    import uoink_mcp_tools as tools
    import hn_extractor
    settings["page_blocked_sites"] = [blocked]
    fetch = Mock(side_effect=AssertionError("blocked provider contacted"))
    monkeypatch.setattr(hn_extractor, "extract_hn_thread", fetch)
    monkeypatch.setattr(server, "_capture_hn_thread", Mock(side_effect=AssertionError("dispatched")))
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    assert tools.uoink_page({"url": HN_ITEM})["code"] == "host_blocked"
    for route in ("_handle_extract_page", "_handle_extract_page_dom"):
        handler = _handler(server, _dashboard(server))
        getattr(handler, route)({"url": HN_ITEM, "title": "T", "markdown": SENTENCE * 10})
        status, body = handler._send_json.call_args.args
        assert (status, body["code"]) == (403, "host_blocked"), route


# ---- the renderer --------------------------------------------------------------------------------

@pytest.mark.parametrize("change,runs", [
    ({}, False),
    ({"page_capture_sites": "listed"}, False),
    ({"page_blocked_sites": ["ads.example.net"]}, False),
])
def test_the_renderer_runs_only_where_its_own_traffic_cannot_bypass_a_rule(change, runs, net, settings, idx,
                                                                          monkeypatch):
    settings.update(change)
    renderer = Mock(return_value={"ok": True, "markdown": SENTENCE * 6})
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", True)
    monkeypatch.setattr(pages, "_extract_crawl4ai", renderer)
    pages.add_allowed(idx, "app.example.net")
    net.replies[("app.example.net", "/")] = (200, {}, JS_SHELL)
    capture("https://app.example.net/", idx=idx, actor="user", check_url=lambda url: url)
    assert renderer.called is runs


# Regression cases for the resumed review. All transports and settings are fixtures.

def test_resume_dns_obeys_deadline(net, monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    original = socket.getaddrinfo

    def delayed(*args, **kwargs):
        entered.set()
        release.wait(2)
        return original(*args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", delayed)
    import time
    start = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            ss.public_http_open("https://slow.example.org/", deadline=start + 0.1)
        assert entered.is_set() and time.monotonic() - start < 1
        assert net.dials == []
    finally:
        release.set()


def test_resume_no_second_connection_after_budget(monkeypatch, clock):
    attempts = []

    def offline(address, timeout, source):
        attempts.append(timeout)
        clock.now += 5
        raise OSError("fixture connect error")

    monkeypatch.setattr(socket, "create_connection", offline)
    connection = ss._PinnedHTTPConnection("example.org", pinned=("example.org", (PUBLIC_IP, PUBLIC_IP)),
                                          deadline=clock.now + 3)
    with pytest.raises(TimeoutError):
        connection._connect_pinned(("example.org", 80), 15)
    assert attempts == [3]


def test_resume_partial_inventory_fails_closed(net, settings):
    net.local[:] = ["127.0.0.1", "invalid fixture address"]
    refused_without_network(capture("https://blog.example.org/a"), net, "unsupported_source")


def test_resume_unreadable_settings_protect_grants_and_listed_images(net, idx, settings_file, tmp_path):
    pages.add_allowed(idx, "example.org")
    settings_file.write_text("{", encoding="utf-8")
    policy = pages.page_site_policy(idx, actor="user", enforce_allowlist=False)
    assert policy.admit("https://example.org/")
    assert policy.admit_resource("https://example.org/image.jpg", "https://example.org/")
    assert pages.dispatch_refusal(HN_ITEM)
    assert not net.dials


def test_resume_unlisted_image_subdomain_obeys_port_rule(settings, idx):
    pages.add_allowed(idx, "news.example.org")
    policy = pages.page_site_policy(idx, actor="agent")
    assert policy.admit_resource("https://cdn.example.org:8443/a", "https://news.example.org/")


def test_resume_agent_cannot_write_page_settings(settings_file, monkeypatch):
    import server
    monkeypatch.setattr(server, "_public_settings", lambda data=None: {})
    handler = _handler(server, {})
    handler._handle_settings_post_locked({"agent_page_capture": "public", "role": "creator"})
    assert handler._send_json.call_args.args[0] == 403
    assert not settings_file.exists()


def test_resume_agent_cannot_edit_site_list(idx, monkeypatch):
    import server
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    handler = _handler(server, {})
    handler._handle_page_allowlist_modify({"action": "add", "url_pattern": "extra.example.org"})
    assert handler._send_json.call_args.args[0] == 403
    assert not pages.host_is_allowed(idx, "https://extra.example.org/")


def test_resume_blocked_provider_stays_blocked_in_style_and_dedicated_capture(settings, monkeypatch):
    import server
    settings["page_blocked_sites"] = ["hn.algolia.com"]
    fetch = Mock(return_value={"ok": False, "markdown": "unexpected"})
    monkeypatch.setattr(server.hn_extractor, "extract_hn_thread", fetch)
    assert server._extract_page_to_prose(HN_ITEM) is None
    status, body = server._capture_hn_thread({"url": HN_ITEM})
    assert (status, body["code"]) == (403, "host_blocked")
    fetch.assert_not_called()


def test_resume_completed_response_releases_its_timer(net, settings, monkeypatch):
    timer = Mock()
    monkeypatch.setattr(ss, "_schedule_expiry", lambda delay, fn: timer)
    assert capture("https://example.org/", actor="user")["ok"]
    timer.cancel.assert_called()


@pytest.mark.parametrize("suffix", ["/path", "?query", "#fragment"])
def test_resume_browser_origin_is_an_exact_origin(suffix):
    import server
    headers = _dashboard(server)
    headers["Origin"] += suffix
    assert _handler(server, headers)._page_capture_actor() == "agent"


def test_resume_dom_thumbnail_never_crosses_unlisted_shared_hosting():
    assert not pages._same_thumbnail_site("first.example.test", "https://second.example.test/image")


def test_resume_new_fetch_errors_omit_transport_details(net, settings, monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("private connection detail")

    monkeypatch.setattr(socket, "create_connection", unavailable)
    result = capture("https://example.org/", actor="user")
    assert not result["ok"] and "private connection detail" not in result["error"]


def test_resume_listed_agent_cannot_dispatch_unlisted_hn(settings, idx, monkeypatch):
    import server
    import uoink_mcp_tools as tools
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(tools, "_backend", server)
    extractor = Mock(return_value={"ok": False, "code": "unexpected"})
    monkeypatch.setattr(server.hn_extractor, "extract_hn_thread", extractor)
    assert tools.uoink_page({"url": HN_ITEM})["code"] == "host_not_allowed"
    assert tools.uoink_url({"url": HN_ITEM})["code"] == "host_not_allowed"
    extractor.assert_not_called()


def test_resume_busy_agents_skip_the_optional_image(net, idx, settings, tmp_path, monkeypatch):
    pages.add_allowed(idx, "example.org")
    result = capture("https://blog.example.org/a", idx=idx, actor="agent")
    result["metadata"]["image"] = "https://blog.example.org/a.jpg"
    gate = threading.BoundedSemaphore(1)
    monkeypatch.setattr(pages, "_AGENT_PAGE_FETCHES", gate)
    net.dials.clear()
    with gate:
        assert pages.persist_page_yoink(idx, result, data_root=tmp_path / "corpus", actor="agent")
    assert not net.dials


def test_resume_connected_agent_cannot_remove_a_site(idx, monkeypatch):
    import server
    import uoink_mcp_tools as tools
    pages.add_allowed(idx, "keep.example.org")
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    result = tools.remove_allowed_site({"url_pattern": "keep.example.org"})
    assert not result["ok"] and result["code"] == "consent_required"
    assert pages.host_is_allowed(idx, "https://keep.example.org/")


def test_resume_settings_write_keeps_current_owner_policy(settings_file):
    import server
    current = {"agent_page_capture": "listed", "page_capture_sites": "listed",
               "page_blocked_sites": ["blocked.example.org"]}
    settings_file.write_text(json.dumps(current), encoding="utf-8")
    server._write_settings({"role": "creator", "agent_page_capture": "public"})
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert {key: saved.get(key) for key in current} == current


def test_resume_new_interface_is_seen_on_next_capture(net, settings):
    assert capture("https://blog.example.org/a")["ok"]
    net.local.append(PUBLIC_IP)
    net.dials.clear()
    refused_without_network(capture("https://blog.example.org/b"), net, "unsupported_source")


def test_resume_style_grant_does_not_transfer_to_a_redirect(net, settings, idx):
    settings["page_capture_sites"] = "listed"
    net.replies[("style.example.org", "/a")] = (302, {"Location": "https://other.example.net/b"}, b"")
    result = pages.extract_page(idx, "https://style.example.org/a", actor="user", enforce_allowlist=False)
    assert not result["ok"] and result["code"] == "page_redirect"
    assert [dial.host for dial in net.dials] == ["style.example.org"]


def test_resume_detect_does_not_suggest_listing_when_rules_are_unreadable(settings_file, idx, monkeypatch):
    import server
    settings_file.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    handler = _handler(server, _dashboard(server))
    handler.path = "/detect?url=https%3A%2F%2Fexample.org%2Fa"
    handler._handle_detect()
    response = handler._send_json.call_args.args[1]
    assert response.get("refusal") and response["needs_allow"] is False


def test_resume_hn_provider_uses_checked_dns_answers(net, monkeypatch):
    import hn_extractor
    monkeypatch.setattr(hn_extractor, "_last_request_at", None)
    net.dns[hn_extractor.API_HOST] = ["10.0.0.1"]
    result = hn_extractor.extract_hn_thread(HN_ITEM)
    refused_without_network(result, net, "unsupported_source")
    assert net.lookups == [hn_extractor.API_HOST]


def test_resume_hn_respects_agent_capacity(settings, idx, monkeypatch):
    import server
    pages.add_allowed(idx, "news.ycombinator.com")
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    fetch = Mock(return_value={"ok": False, "code": "unexpected"})
    monkeypatch.setattr(server.hn_extractor, "extract_hn_thread", fetch)
    gate = threading.BoundedSemaphore(1)
    monkeypatch.setattr(pages, "_AGENT_PAGE_FETCHES", gate)
    with gate:
        status, reply = server._capture_hn_thread({"url": HN_ITEM})
    assert status == 429 and reply["code"] == "busy"
    fetch.assert_not_called()


def test_resume_interface_probe_is_bounded_by_remaining_page_time(net, settings, monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    import time

    def delayed():
        entered.set()
        release.wait(2)
        return ["127.0.0.1"]

    monkeypatch.setattr(pages, "_local_address_probe", delayed)
    monkeypatch.setattr(pages, "_PAGE_TOTAL_SEC", 0.1)
    start = time.monotonic()
    try:
        result = capture("https://example.org/")
        assert entered.is_set() and time.monotonic() - start < 1
        refused_without_network(result, net, "network")
    finally:
        release.set()


@pytest.mark.parametrize("listed", [False, True])
@pytest.mark.parametrize("wait_for", ["slot", "probe"])
def test_page_budget_expires_between_interface_wait_and_clock_tick(
        wait_for, listed, clock, net, settings, idx, monkeypatch):
    # A timed OS wait can expire just before the monotonic clock reaches the
    # page deadline. The next page must still be able to read its own inventory.
    if listed:
        pages.add_allowed(idx, "example.org")
    # DNS still runs on a real thread, so leave it an ample budget.
    page_budget = 1.0
    deadline = clock.now + page_budget

    def timed_out(timeout):
        assert 0 < timeout <= page_budget
        clock.now = deadline - 0.0005
        return False

    with monkeypatch.context() as patch:
        patch.setattr(pages, "_PAGE_TOTAL_SEC", page_budget)
        slot = threading.BoundedSemaphore(1)
        patch.setattr(pages, "_LOCAL_PROBE_SLOT", slot)
        if wait_for == "slot":
            patch.setattr(slot, "acquire", timed_out)
        else:
            worker = Mock()
            worker.join.side_effect = timed_out
            worker.is_alive.return_value = True
            patch.setattr(pages, "threading", SimpleNamespace(Thread=Mock(return_value=worker)))
        result = capture("https://example.org/", idx=idx)
        assert clock.now == deadline - 0.0005
        refused_without_network(result, net, "network")
        assert result["network_error"] == "TimeoutError"

    assert capture("https://next.example.net/next", idx=idx)["ok"]


def test_unknown_interface_inventory_before_short_page_deadline_is_still_refused(
        clock, net, settings, monkeypatch):
    monkeypatch.setattr(pages, "_PAGE_TOTAL_SEC", 1.0)
    monkeypatch.setattr(pages, "_local_address_probe", lambda: None)
    refused_without_network(capture("https://example.org/"), net, "unsupported_source")


def test_interface_probe_own_timeout_still_caches_an_unknown_inventory(
        clock, net, settings, monkeypatch):
    with monkeypatch.context() as patch:
        worker = Mock()
        worker.is_alive.return_value = True
        patch.setattr(pages, "_LOCAL_PROBE_SLOT", threading.BoundedSemaphore(1))
        patch.setattr(pages, "threading", SimpleNamespace(Thread=Mock(return_value=worker)))
        refused_without_network(capture("https://example.org/"), net, "unsupported_source")
        assert 0 < worker.join.call_args.args[0] <= pages._LOCAL_PROBE_TIMEOUT_SEC
    # A fresh probe would succeed. The failed inventory is cached briefly.
    refused_without_network(capture("https://example.org/next"), net, "unsupported_source")


def test_resume_dashboard_host_matches_bound_port():
    import server
    headers = {"Host": "localhost", "Origin": "http://localhost"}
    assert _handler(server, headers)._page_capture_actor() == "agent"


def test_resume_tls_gets_only_time_left_after_the_dial(monkeypatch, clock):
    sock = Mock()

    def dial(*args):
        clock.now += 2
        return sock

    monkeypatch.setattr(socket, "create_connection", dial)
    connection = ss._PinnedHTTPSConnection("example.org", pinned=("example.org", (PUBLIC_IP,)),
                                           deadline=clock.now + 3)
    assert connection._connect_pinned(("example.org", 443), 15) is sock
    sock.settimeout.assert_called_once_with(1)


def test_resume_image_keeps_policy_used_to_admit_article(settings, net, idx, monkeypatch, tmp_path):
    import server
    import uoink_mcp_tools as tools
    pages.add_allowed(idx, "example.org")
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
    monkeypatch.setattr(tools, "_backend", server)
    original = pages.extract_page

    def article(*args, **kwargs):
        result = original(*args, **kwargs)
        result["metadata"]["image"] = "https://another.example.net/image.jpg"
        settings["agent_page_capture"] = "public"
        return result

    monkeypatch.setattr(pages, "extract_page", article)
    result = tools.uoink_page({"url": "https://example.org/article"})
    assert result["ok"] and result["video_id"]
    assert [dial.host for dial in net.dials] == ["example.org"]


def test_resume_only_numeric_dns_answers_may_be_pinned(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("[" + PUBLIC_IP + "]", 0))])
    with pytest.raises(ss.ServiceError, match="Unreadable DNS answers"):
        ss._check_resolved_host("fixture.example.org")


def test_resume_optional_image_cannot_extend_original_capture_budget(net, settings, idx, clock, monkeypatch, tmp_path):
    import server
    import uoink_mcp_tools as tools
    pages.add_allowed(idx, "example.org")
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path)
    original = pages.extract_page

    def finish_page(*args, **kwargs):
        result = original(*args, **kwargs)
        result["metadata"]["image"] = "https://example.org/lead.jpg"
        clock.now += pages._PAGE_TOTAL_SEC
        return result

    monkeypatch.setattr(pages, "extract_page", finish_page)
    result = tools.uoink_page({"url": "https://example.org/article"})
    assert result["ok"] and result["video_id"]
    assert [dial.target for dial in net.dials] == ["/article"]
