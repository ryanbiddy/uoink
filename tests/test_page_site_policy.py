"""3.20: public web pages save without adding each site, and the network guard holds.

Everything here is offline. DNS is a fake resolver, sockets are fake, and a
real connect or a second name lookup at dial time fails the test. The real
urllib redirect machinery, http.client connection and Uoink's pinned dial run
on top of the fakes, so a test sees exactly which address a capture would dial.
"""
from __future__ import annotations

import io
import ipaddress
import json
import socket
import ssl
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import page_extractor as pages
import source_subscriptions as ss

PUBLIC_IP = "93.184.216.34"
SENTENCE = "The harbor crew rebuilt the ferry ramp over three long weekends and logged every bolt they replaced. "
ARTICLE = ("<html><head><title>Fixture article</title></head><body><article><h1>Fixture article</h1>"
           + "".join(f"<p>{SENTENCE * 4}</p>" for _ in range(6)) + "</article></body></html>").encode()
JS_SHELL = b"<html><head><title></title><script src='/app.js'></script></head><body><div id='root'></div></body></html>"
JPEG = b"\xff\xd8\xff" + bytes(64)


@pytest.fixture
def settings(monkeypatch):
    """The page site settings a capture reads; empty means every default."""
    values = {}
    monkeypatch.setattr(pages, "_settings_reader", lambda: dict(values))
    return values


@pytest.fixture
def local(monkeypatch):
    """Addresses on this computer's interfaces (loopback only by default)."""
    found = ["127.0.0.1", "::1"]
    monkeypatch.setattr(pages, "_local_address_probe", lambda: list(found))
    monkeypatch.setattr(pages, "_local_cache", [float("-inf"), None])
    return found


@pytest.fixture
def net(monkeypatch, local):
    dns, dials, lookups, replies = {}, [], [], {}

    def forbidden(*args, **kwargs):
        raise AssertionError("real network access is forbidden")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)

    def resolve(host, *args, **kwargs):
        key = host.encode("idna").decode("ascii").rstrip(".").lower()
        lookups.append(key)
        try:
            values = [str(ipaddress.ip_address(key))]
        except ValueError:
            values = dns.get(key, [PUBLIC_IP])
        if callable(values):
            values = values()
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))
                for ip in values]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)

    class FakeSocket:
        def __init__(self, dial):
            self.dial, self.sent = dial, b""

        def setsockopt(self, *args):
            pass

        def settimeout(self, *args):
            pass

        def sendall(self, data):
            self.sent += data

        def makefile(self, *args, **kwargs):
            lines = self.sent.split(b"\r\n")
            target = lines[0].split(b" ", 2)[1].decode("ascii")
            host = next(line.split(b":", 1)[1].strip().decode("latin-1")
                        for line in lines[1:] if line.lower().startswith(b"host:"))
            self.dial.host, self.dial.target = host.rpartition(":")[0] if ":" in host else host, target
            self.dial.headers = b"\r\n".join(lines[1:]).decode("latin-1")
            reply = replies.get((self.dial.host, target), (200, {}, ARTICLE))
            if callable(reply):
                self.dial.stream = reply(self.dial)
                return self.dial.stream
            status, headers, body = reply
            head = [b"HTTP/1.1 %d Fixture" % status]
            head += [f"{name}: {value}".encode("latin-1") for name, value in headers.items()]
            head += [b"Content-Length: %d" % len(body), b"Connection: close"]
            self.dial.stream = io.BytesIO(b"\r\n".join(head) + b"\r\n\r\n" + body)
            return self.dial.stream

        def shutdown(self, how):
            self.dial.shut = True

        def close(self):
            pass

    def create_connection(address, *args, **kwargs):
        dest, port = address
        # A pinned dial is always to an address. A name here would be a second lookup.
        ipaddress.ip_address(dest)
        dial = SimpleNamespace(address=dest, port=port, host=None, target=None, headers="",
                               stream=None, shut=False)
        dials.append(dial)
        return FakeSocket(dial)

    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket",
                        lambda context, sock, *args, server_hostname=None, **kwargs: sock)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    return SimpleNamespace(dns=dns, dials=dials, lookups=lookups, replies=replies, local=local)


@pytest.fixture
def idx(tmp_path):
    import index
    with index.Index.open(tmp_path / "sites.db") as db:
        yield db


def capture(url, *, idx=None, actor="user", **kwargs):
    return pages.extract_page(idx, url, render_mode="static", include_screenshot=False,
                              actor=actor, **kwargs)


def refused_without_network(result, net, *codes):
    assert result["ok"] is False, result
    assert result["code"] in codes, result
    assert net.dials == [], "nothing may be dialed"


# ---- open mode ---------------------------------------------------------------

def test_default_settings_save_a_public_page_from_an_unlisted_site(net, settings):
    result = capture("https://blog.example.org/2026/ferry-ramp")
    assert result["ok"] is True, result
    assert [(d.address, d.port, d.host, d.target) for d in net.dials] == [
        (PUBLIC_IP, 443, "blog.example.org", "/2026/ferry-ramp")]


def test_requests_carry_no_token_cookie_or_library_data(net, settings):
    import server
    assert capture("https://blog.example.org/a")["ok"]
    sent = net.dials[0].headers.lower()
    assert "cookie" not in sent and "authorization" not in sent
    assert "x-uoink-token" not in sent and str(server.TOKEN).lower() not in sent
    assert set(line.split(":", 1)[0] for line in sent.splitlines() if line) <= {
        "host", "user-agent", "accept-encoding", "connection"}


# Literal and name forms are refused before any DNS lookup or connection.
@pytest.mark.parametrize("url", [
    "http://127.0.0.1:5179/health", "http://127.0.0.1/", "http://10.0.0.1/", "http://172.16.0.1/",
    "http://192.168.1.1/", "http://169.254.169.254/", "http://169.254.169.254/latest/meta-data/",
    "http://100.64.0.1/", "http://100.101.102.103/", "http://0.0.0.0/", "http://224.0.0.1/",
    "http://8.8.8.8/", "http://127.1/", "http://2130706433/", "http://0x7f000001/",
    "http://0177.0.0.1/", "http://017700000001/", "http://0x7f.1/", "http://localhost/",
    "http://LocalHost:5179/", "http://a.localhost/", "http://printer.local/", "http://db.internal/",
    "http://router.home.arpa/", "http://nas.lan/", "http://box.home/", "http://wiki.corp/",
    "http://portal.intranet/", "http://web.localdomain/", "http://files.private/", "http://intranet/",
])
def test_non_public_names_and_literals_are_refused_before_dns(url, net, settings):
    refused_without_network(capture(url), net, "unsupported_source")
    assert net.lookups == []


@pytest.mark.parametrize("url", [
    "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://[fe80::1]/", "http://[fd00::1]/",
    "http://[64:ff9b::7f00:1]/", "http://[2002:7f00:1::]/", "http://localhost./",
    "http://blog.example.org./", "https://user:secret@blog.example.org/", "https://user@blog.example.org/",
    "file:///etc/passwd", "ftp://blog.example.org/a", "gopher://blog.example.org/", "data:text/html,hi",
    "javascript:alert(1)", "vbscript:x", "blob:https://blog.example.org/x",
])
def test_bad_schemes_credentials_and_bracketed_hosts_never_reach_dns(url, net, settings):
    refused_without_network(capture(url), net, "invalid_url")
    assert net.lookups == []


@pytest.mark.parametrize("answer", [
    ["127.0.0.1"], ["10.1.2.3"], ["172.16.0.1"], ["192.168.1.1"], ["169.254.169.254"],
    ["100.64.0.1"], ["100.101.102.103"], ["0.0.0.0"], ["224.0.0.1"], ["255.255.255.255"],
    ["192.0.0.8"], ["198.18.0.1"], ["::1"], ["::"], ["fe80::1"], ["fd7a:115c:a1e0::1"], ["fc00::1"],
    ["fec0::1"], ["ff02::1"], ["::ffff:127.0.0.1"], ["::ffff:10.0.0.1"], ["64:ff9b::a00:1"],
    ["64:ff9b:1::1"], ["2002:7f00:1::"], ["2002:c0a8:101::"], ["2001::1"],
    [PUBLIC_IP, "10.0.0.1"], ["2606:4700:4700::1111", "::1"],
])
def test_a_name_with_any_non_public_answer_is_refused(answer, net, settings):
    net.dns["evil.example.net"] = answer
    refused_without_network(capture("https://evil.example.net/x"), net, "unsupported_source")
    assert net.lookups == ["evil.example.net"]


def test_dns_answer_that_changes_after_the_check_cannot_move_the_dial(net, settings):
    answers = iter([[PUBLIC_IP], ["127.0.0.1"], ["127.0.0.1"]])
    net.dns["rebind.example.net"] = lambda: next(answers)
    assert capture("https://rebind.example.net/a")["ok"]
    assert net.lookups == ["rebind.example.net"]
    assert [d.address for d in net.dials] == [PUBLIC_IP]


@pytest.mark.parametrize("url", ["https://blog.example.org:8443/a", "http://blog.example.org:8080/a",
                                 "https://blog.example.org:80/a", "http://blog.example.org:443/a",
                                 "https://blog.example.org:22/a"])
def test_unlisted_sites_use_only_the_usual_web_port(url, net, settings):
    refused_without_network(capture(url), net, "port_not_allowed")
    assert net.lookups == []


@pytest.mark.parametrize("url,port", [("https://blog.example.org:443/a", 443),
                                      ("http://blog.example.org:80/a", 80)])
def test_explicit_default_ports_are_fine(url, port, net, settings):
    assert capture(url)["ok"]
    assert [d.port for d in net.dials] == [port]


def test_listed_site_keeps_its_other_ports(net, settings, idx):
    pages.add_allowed(idx, "example.org")
    assert capture("https://blog.example.org:8443/a", idx=idx)["ok"]
    assert [d.port for d in net.dials] == [8443]


# ---- redirects -----------------------------------------------------------------

@pytest.mark.parametrize("location", [
    "http://127.0.0.1:5179/health", "http://169.254.169.254/latest/meta-data/", "http://[::1]/",
    "http://localhost/", "http://nas.lan/", "http://2130706433/", "https://user:pw@cdn.example.net/",
    "file:///etc/passwd", "ftp://cdn.example.net/a",
])
def test_redirect_to_a_non_public_target_is_refused_at_that_hop(location, net, settings):
    net.replies[("blog.example.org", "/start")] = (302, {"Location": location}, b"")
    result = capture("https://blog.example.org/start")
    assert result["ok"] is False and result["code"] in ("unsupported_source", "page_redirect"), result
    assert [d.address for d in net.dials] == [PUBLIC_IP]
    assert net.lookups == ["blog.example.org"]


def test_redirect_to_a_name_with_a_private_answer_is_resolved_but_never_dialed(net, settings):
    net.dns["inner.example.net"] = ["10.0.0.5"]
    net.replies[("blog.example.org", "/start")] = (301, {"Location": "https://inner.example.net/x"}, b"")
    result = capture("https://blog.example.org/start")
    assert result["ok"] is False and result["code"] == "unsupported_source"
    assert [d.host for d in net.dials] == ["blog.example.org"]


def test_redirect_to_another_port_on_an_unlisted_site_is_refused(net, settings):
    net.replies[("blog.example.org", "/start")] = (302, {"Location": "https://cdn.example.net:8443/x"}, b"")
    result = capture("https://blog.example.org/start")
    assert result["ok"] is False and result["code"] == "page_redirect"
    assert len(net.dials) == 1 and "cdn.example.net" not in net.lookups


def test_redirect_to_a_public_site_follows_and_every_hop_is_pinned(net, settings):
    net.dns["cdn.example.net"] = ["2606:4700:4700::1111"]
    net.replies[("blog.example.org", "/start")] = (302, {"Location": "https://cdn.example.net/final"}, b"")
    result = capture("https://blog.example.org/start")
    assert result["ok"] and result["final_url"] == "https://cdn.example.net/final"
    assert [(d.address, d.host) for d in net.dials] == [
        (PUBLIC_IP, "blog.example.org"), ("2606:4700:4700::1111", "cdn.example.net")]


def test_redirect_limits_and_downgrade_stay(net, settings):
    net.replies[("blog.example.org", "/start")] = (302, {"Location": "http://blog.example.org/plain"}, b"")
    result = capture("https://blog.example.org/start")
    assert result["code"] == "page_redirect" and "HTTPS to HTTP" in result["error"]
    for hop in range(7):
        net.replies[("hops.example.net", f"/{hop}")] = (302, {"Location": f"/{hop + 1}"}, b"")
    result = capture("https://hops.example.net/0")
    assert result["code"] == "page_redirect" and "more than 5" in result["error"]


# ---- this computer's own network -----------------------------------------------

def test_an_address_in_this_computers_own_ipv6_network_is_refused(net, settings):
    net.local.append("2600:1700:abcd:1234:a1b2:c3d4:e5f6:1")
    net.dns["router.example.net"] = ["2600:1700:abcd:1234::1"]
    refused_without_network(capture("https://router.example.net/"), net, "unsupported_source")
    net.dns["elsewhere.example.net"] = ["2600:1700:abcd:9999::1"]
    assert capture("https://elsewhere.example.net/")["ok"]


def test_this_computers_own_public_address_is_refused_also_on_a_redirect(net, settings):
    net.local.append("93.184.216.40")
    net.dns["home.example.net"] = ["93.184.216.40"]
    net.replies[("blog.example.org", "/start")] = (302, {"Location": "https://home.example.net/admin"}, b"")
    result = capture("https://blog.example.org/start")
    assert result["ok"] is False and result["code"] == "unsupported_source"
    assert [d.address for d in net.dials] == [PUBLIC_IP]


@pytest.mark.parametrize("answer", ["::ffff:93.184.216.40", "64:ff9b::5db8:d828", "2002:5db8:d828::1"])
def test_own_public_address_inside_an_ipv6_answer_is_refused(answer, net, settings):
    net.local.append("93.184.216.40")
    net.dns["home.example.net"] = [answer]
    refused_without_network(capture("https://home.example.net/"), net, "unsupported_source")


def test_a_listed_site_on_the_own_network_keeps_working(net, settings, idx):
    net.local.append("93.184.216.40")
    net.dns["nas.example.org"] = ["93.184.216.40"]
    pages.add_allowed(idx, "nas.example.org")
    assert capture("https://nas.example.org/", idx=idx)["ok"]


def test_local_address_probe_failure_is_unknown_not_empty(monkeypatch):
    # Review round: a failed read is "unknown" (unlisted sites refused), never an empty allow.
    monkeypatch.setattr(pages, "_local_cache", [float("-inf"), None])

    def no_interfaces():
        raise OSError("no interface list")

    monkeypatch.setattr(pages, "_windows_interface_addresses", no_interfaces)
    monkeypatch.setattr(pages, "_posix_interface_addresses", no_interfaces)
    assert pages._local_network_addresses() is None


# ---- listed mode is today's behaviour ---------------------------------------------

def test_listed_mode_refuses_unlisted_sites_before_dns(net, settings, idx):
    settings["page_capture_sites"] = "listed"
    result = capture("https://blog.example.org/a", idx=idx)
    assert result["code"] == "host_not_allowed"
    assert result["error"] == pages.host_not_allowed_result("https://blog.example.org/a")["error"]
    assert net.lookups == [] and net.dials == []
    pages.add_allowed(idx, "example.org")
    assert capture("https://blog.example.org/a", idx=idx)["ok"]


def test_listed_mode_redirect_to_an_unlisted_site_keeps_its_message(net, settings, idx):
    settings["page_capture_sites"] = "listed"
    pages.add_allowed(idx, "example.org")
    net.replies[("blog.example.org", "/start")] = (302, {"Location": "https://other.example.net/"}, b"")
    result = capture("https://blog.example.org/start", idx=idx)
    assert result["code"] == "page_redirect" and result["redirect_url"] == "https://other.example.net/"
    assert result["error"] == ("This page moved to https://other.example.net/. Save that link instead, "
                               "or allow other.example.net first.")
    assert len(net.dials) == 1


def test_listed_mode_does_not_add_the_open_site_rules(net, settings, idx):
    settings["page_capture_sites"] = "listed"
    net.local.append("93.184.216.40")
    net.dns["nas.example.org"] = ["93.184.216.40"]
    pages.add_allowed(idx, "example.org")
    assert capture("https://nas.example.org:8443/", idx=idx)["ok"]


@pytest.mark.parametrize("value,expected", [
    (None, "public"), ("public", "public"), (" Listed ", "listed"), ("listed", "listed"),
    ("lsited", "listed"), (1, "listed"), ("", "listed"),
])
def test_mode_setting_unknown_values_fail_closed(value, expected):
    raw = {} if value is None else {"page_capture_sites": value}
    assert pages.normalize_page_site_settings(raw)["page_capture_sites"] == expected


def test_unreadable_settings_fail_closed(net, monkeypatch):
    def broken():
        raise OSError("settings locked")

    monkeypatch.setattr(pages, "_settings_reader", broken)
    assert pages.page_site_settings()["page_capture_sites"] == "listed"
    assert capture("https://blog.example.org/a")["code"] == "host_not_allowed"


# ---- block list ------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["public", "listed"])
@pytest.mark.parametrize("url", ["https://blocked.example.org/a", "https://www.BLOCKED.example.org/a",
                                 "https://news.blocked.example.org:8443/a"])
def test_block_list_refuses_in_both_modes_even_when_listed(mode, url, net, settings, idx):
    settings.update(page_capture_sites=mode, page_blocked_sites=["blocked.example.org"])
    pages.add_allowed(idx, "example.org")
    result = capture(url, idx=idx)
    refused_without_network(result, net, "host_blocked")
    assert net.lookups == []
    assert "blocked" in result["error"]


@pytest.mark.parametrize("mode", ["public", "listed"])
def test_redirect_to_a_blocked_site_is_refused_before_its_lookup(mode, net, settings, idx):
    settings.update(page_capture_sites=mode, page_blocked_sites=["*.tracker.example.net"])
    pages.add_allowed(idx, "example.org")
    pages.add_allowed(idx, "example.net")
    net.replies[("blog.example.org", "/start")] = (302, {"Location": "https://a.tracker.example.net/x"}, b"")
    result = capture("https://blog.example.org/start", idx=idx)
    assert result["ok"] is False and result["code"] == "host_blocked"
    assert net.lookups == ["blog.example.org"] and len(net.dials) == 1


def test_block_list_matches_like_the_allow_list():
    assert pages.normalize_blocked_sites(["Example.ORG", "*.ads.example.net", "co.uk", "", 5,
                                          "example.org"]) == ["example.org", "*.ads.example.net"]
    with pytest.raises(ValueError):
        pages.validate_blocked_sites(["github.io"])
    with pytest.raises(ValueError):
        pages.validate_blocked_sites("example.org")
    assert pages.host_is_blocked("https://cdn.example.org/x", ["example.org"])
    assert not pages.host_is_blocked("https://example.org.evil.example.net/x", ["example.org"])
    assert pages.host_is_blocked("https://EXAMPLE.org./x", ["example.org"])


# ---- agents -------------------------------------------------------------------------

def test_agents_follow_the_people_rule_once_opted_in(net, settings):
    # Review round: agents default to the list; agent_page_capture=public opts them in.
    settings["agent_page_capture"] = "public"
    assert capture("https://blog.example.org/a", actor="agent")["ok"]


def test_agents_can_be_kept_to_the_list_while_the_user_pastes_freely(net, settings, idx):
    settings["agent_page_capture"] = "listed"
    result = capture("https://blog.example.org/a", idx=idx, actor="agent")
    assert result["code"] == "host_not_allowed" and net.dials == []
    assert pages.extract_page(idx, "https://blog.example.org/b", render_mode="static")["code"] == "host_not_allowed"
    assert capture("https://blog.example.org/a", idx=idx, actor="user")["ok"]


def test_uoink_page_tool_counts_as_an_agent(net, settings, monkeypatch):
    import server
    import uoink_mcp_tools as tools
    monkeypatch.setattr(tools, "_backend", server)
    seen = {}
    monkeypatch.setattr(pages, "extract_page", lambda idx, url, **kw: seen.update(kw) or {"ok": False, "code": "x"})
    tools.uoink_page({"url": "https://blog.example.org/a"})
    assert seen["actor"] == "agent"


def test_no_tool_can_change_the_page_site_settings(tmp_path, monkeypatch):
    import server
    import uoink_mcp_tools as tools
    monkeypatch.setattr(tools, "_backend", server)
    keys = ("page_capture_sites", "agent_page_capture", "page_blocked_sites")
    for spec in tools.TOOL_REGISTRY.values():
        schema = json.dumps(spec.input_schema)
        assert not any(key in schema for key in keys), spec.name
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"page_capture_sites": "listed", "agent_page_capture": "listed",
                                "page_blocked_sites": ["blocked.example.org"]}), encoding="utf-8")
    monkeypatch.setattr(server, "_settings_path", lambda: path)
    result = tools.set_user_role({"role": "researcher", "page_capture_sites": "public",
                                  "agent_page_capture": "same", "page_blocked_sites": []})
    assert result["ok"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["page_capture_sites"] == "listed" and saved["agent_page_capture"] == "listed"
    assert saved["page_blocked_sites"] == ["blocked.example.org"]
    assert tools.add_allowed_site({"url_pattern": "example.org"})["code"] == "consent_required"


# ---- the renderer ------------------------------------------------------------------

def test_even_a_listed_site_stays_on_the_pinned_transport(net, settings, idx, monkeypatch):
    renderer = Mock(return_value={"ok": True, "markdown": SENTENCE * 6})
    monkeypatch.setattr(pages, "_CRAWL4AI_AVAILABLE", True)
    monkeypatch.setattr(pages, "_extract_crawl4ai", renderer)
    net.replies[("app.example.net", "/")] = (200, {}, JS_SHELL)
    result = capture("https://app.example.net/", idx=idx)
    assert result["ok"] is False and renderer.call_count == 0
    pages.add_allowed(idx, "app.example.net")
    capture("https://app.example.net/", idx=idx, check_url=lambda url: url)
    renderer.assert_not_called()


# ---- what a page save fetches afterwards ---------------------------------------------

@pytest.mark.parametrize("image,dns", [
    ("https://img.blocked.example.org/a.jpg", {}),
    ("https://img.example.net:8443/a.jpg", {}),
    ("http://127.0.0.1:5179/health", {}),
    ("https://img.example.net/a.jpg", {"img.example.net": ["10.0.0.9"]}),
    ("https://img.example.net/a.jpg", {"img.example.net": ["93.184.216.40"]}),
])
def test_page_thumbnail_uses_the_same_guards(image, dns, net, settings, tmp_path):
    settings["page_blocked_sites"] = ["blocked.example.org"]
    net.local.append("93.184.216.40")
    net.dns.update(dns)
    policy = pages.page_site_policy(None, actor="user")
    assert pages._save_page_thumbnail(image, "https://blog.example.org/a", tmp_path, policy=policy) is None
    assert net.dials == []


def test_page_thumbnail_redirect_to_a_private_address_is_refused(net, settings, tmp_path):
    net.replies[("img.example.net", "/a.jpg")] = (302, {"Location": "https://10.0.0.9/a.jpg"}, b"")
    policy = pages.page_site_policy(None, actor="user")  # review round: agents now keep to the list
    assert pages._save_page_thumbnail("https://img.example.net/a.jpg", "https://blog.example.org/a",
                                      tmp_path, policy=policy) is None
    assert [d.host for d in net.dials] == ["img.example.net"]


def test_persisted_page_fetches_its_thumbnail_through_the_policy(net, settings, idx, tmp_path, monkeypatch):
    settings["page_blocked_sites"] = ["img.example.net"]
    result = capture("https://blog.example.org/a", idx=idx)
    result["metadata"]["image"] = "https://img.example.net/lead.jpg"
    net.dials.clear()
    assert pages.persist_page_yoink(idx, result, data_root=tmp_path / "corpus", actor="user")
    assert net.dials == []


# ---- helper routes ------------------------------------------------------------------------

def _handler(server):
    # Review round: these routes count the dashboard (its Origin) as the user.
    handler = object.__new__(server.Handler)
    handler.headers = {"Host": f"127.0.0.1:{server.PORT}", "Origin": f"http://127.0.0.1:{server.PORT}",
                       "Sec-Fetch-Site": "same-origin"}
    handler.server = SimpleNamespace(server_address=("127.0.0.1", server.PORT))
    handler._send_json = Mock()
    return handler


def test_detect_needs_allow_follows_the_mode(settings, idx, monkeypatch):
    import server
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    handler = _handler(server)
    handler.path = "/detect?url=https%3A%2F%2Fblog.example.org%2Fa"
    handler._handle_detect()
    assert handler._send_json.call_args.args[1]["needs_allow"] is False
    settings["page_capture_sites"] = "listed"
    handler._handle_detect()
    assert handler._send_json.call_args.args[1]["needs_allow"] is True


@pytest.mark.parametrize("url,status,code", [
    ("http://127.0.0.1:5179/health", 400, "unsupported_source"),
    ("https://blocked.example.org/a", 403, "host_blocked"),
    ("https://blog.example.org:8443/a", 400, "port_not_allowed"),
])
def test_dom_capture_uses_the_same_admission(url, status, code, settings, idx, monkeypatch):
    import server
    settings["page_blocked_sites"] = ["blocked.example.org"]
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    persist = Mock(side_effect=AssertionError("refused pages are never saved"))
    monkeypatch.setattr(server.page_extractor, "persist_page_yoink", persist)
    handler = _handler(server)
    handler._handle_extract_page_dom({"url": url, "title": "T", "markdown": SENTENCE * 10})
    sent_status, body = handler._send_json.call_args.args
    assert (sent_status, body["code"]) == (status, code)


def test_paste_box_route_is_the_user_and_maps_blocked_to_403(settings, idx, monkeypatch):
    import server
    settings.update(agent_page_capture="listed", page_blocked_sites=["blocked.example.org"])
    seen = []

    def spy(*args, **kwargs):
        seen.append(kwargs.get("actor"))
        return {"ok": False, "code": "page_fetch_failed", "error": "fixture"}

    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server.page_extractor, "extract_page", spy)
    handler = _handler(server)
    handler._handle_extract_page({"url": "https://blocked.example.org/a"})
    # Review round: the block list is checked before any extractor is chosen.
    assert seen == []
    assert handler._send_json.call_args.args[0] == 403
    assert handler._send_json.call_args.args[1]["code"] == "host_blocked"
    handler._handle_extract_page({"url": "https://blog.example.org/a"})
    assert seen == ["user"]


def test_settings_route_validates_and_saves_the_page_site_settings(tmp_path, monkeypatch):
    import server
    path = tmp_path / "settings.json"
    monkeypatch.setattr(server, "_settings_path", lambda: path)
    monkeypatch.setattr(server, "_public_settings", lambda data=None: dict(data or {}))
    handler = _handler(server)
    for bad in ({"page_capture_sites": "everything"}, {"agent_page_capture": True},
                {"page_blocked_sites": "example.org"}, {"page_blocked_sites": ["co.uk"]},
                {"agent_page_capture": "same"}):
        handler._handle_settings_post_locked(bad)
        assert handler._send_json.call_args.args[0] == 400, bad
    assert not path.exists()
    handler._handle_settings_post_locked({"page_capture_sites": "listed", "agent_page_capture": "listed",
                                          "page_blocked_sites": ["Blocked.Example.org", "blocked.example.org"]})
    assert handler._send_json.call_args.args[0] == 200
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert (saved["page_capture_sites"], saved["agent_page_capture"], saved["page_blocked_sites"]) == (
        "listed", "listed", ["blocked.example.org"])


def test_upgrades_default_to_open_pages_and_keep_their_list(tmp_path, monkeypatch):
    import server
    path = tmp_path / "settings.json"
    path.write_text('{"role":"creator"}', encoding="utf-8")
    monkeypatch.setattr(server, "_settings_path", lambda: path)
    monkeypatch.setattr(pages, "_settings_reader", server._read_page_site_settings)
    clean = pages.page_site_settings()
    assert path.read_text(encoding="utf-8") == '{"role":"creator"}'
    assert clean["page_capture_sites"] == "public" and clean["agent_page_capture"] == "listed"
    assert clean["page_blocked_sites"] == []


def test_new_codes_are_documented_for_the_page_tool():
    import uoink_mcp_tools as tools
    assert {"host_blocked", "port_not_allowed"} <= tools.SAVE_ERROR_CODES_BY_TOOL["uoink_page"]
    text = (Path(__file__).resolve().parents[1] / "docs" / "cli.md").read_text(encoding="utf-8")
    assert "| `host_blocked` |" in text and "| `port_not_allowed` |" in text


@pytest.mark.parametrize("address", ["192.0.0.8", "192.0.0.200", "198.18.0.1", "198.51.100.7", "203.0.113.9",
                                     "240.0.0.1", "100.64.0.1", "2001:db8::1", "2001::1", "100::1"])
def test_special_purpose_ranges_are_refused_on_every_python(address):
    """Python 3.11 reports some of these as global; the guard must not depend on that."""
    import ipaddress
    import source_subscriptions
    assert source_subscriptions._is_nonpublic_address(ipaddress.ip_address(address))
