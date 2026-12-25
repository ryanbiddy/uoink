"""Real paired HTTP listeners on private, ephemeral loopback ports.

Only the local proxy is substituted. Its Host, identity and origin gates,
pairing credentials and request handlers are the production code.
"""
import http.client
import json
import ssl
import threading
import time
from urllib.parse import urlsplit

import pytest

from uoink_core.connected import Service, LinkError, endpoint, post
from test_connected_library import VIDEO, capture, machines

A = "https://one.private.ts.net:8443"
B = "https://two.private.ts.net:8443"


class Proxy:
    def __init__(self):
        self.hosts = {}

    def request(self, address, path, body, token="", *, identity="me", origin=None, host=None):
        port = self.hosts[address].port
        if port is None:
            raise ConnectionRefusedError("Reader is offline.")
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Content-Type": "application/json", "Host": host or urlsplit(address).netloc}
        if identity:
            headers["Tailscale-User-Login"] = identity
        if origin:
            headers["Origin"] = origin
        if token:
            headers["Authorization"] = "Bearer " + token
        client.request("POST", path, body=json.dumps(body), headers=headers)
        response = client.getresponse()
        status, data = response.status, json.loads(response.read())
        client.close()
        return status, data

    def __call__(self, address, action, body, token):
        status, data = self.request(address, "/api/" + action, body, token)
        if status != 200:
            raise LinkError(data["error"], data["code"])
        return data


@pytest.fixture
def linked(machines):
    proxy = Proxy()
    services = {}
    for address, m in zip((A, B), machines):
        svc = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
        services[address] = svc
        assert not svc.status()["enabled"] and not svc.port
        svc.manage("enable", {"address": address, "confirm": True})
    proxy.hosts = services
    yield services[A], services[B], proxy
    for svc in services.values():
        svc.close()


@pytest.mark.parametrize("address", [
    "http://one.private.ts.net", "https://localhost:8443", "https://192.0.2.3",
    "https://one.private.ts.net.example.com", "https://one.private.ts.net/?x",
    "https://one.private.ts.net:1234", "https://abc@one.private.ts.net",
    "https://one.private.ts.net/#secret", "one.private.ts.net\n", None])
def test_only_private_serve_origins(address):
    with pytest.raises(LinkError):
        endpoint(address)


def test_wrong_address_rejected_before_connecting(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected TCP connection")
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: [(2, 1, 6, "", ("203.0.113.5", 8443))])
    monkeypatch.setattr(socket, "create_connection", unexpected)
    with pytest.raises(LinkError):
        post(A, "changes", {}, "A" * 43)


def test_single_use_link_real_pair_sync_offline_and_read_only_phone(machines, linked):
    a, b, proxy = linked
    capture(machines[0])
    capture(machines[1], "xyzxyzxyzxy", words="Count the ships in the bay.")
    a.sync()
    link = a.manage("invite", {"kind": "computer"})["link"]
    b.manage("join", {"link": link, "confirm": True})
    assert a.status()["paired"] and b.status()["paired"]
    b.sync()
    a.sync()
    assert b.catalog.search("lighthouse")["total"] == 1
    assert a.catalog.search("ships")["total"] == 1
    b.catalog.edit(VIDEO, "note", "A useful fact.")
    a.sync()
    assert a.catalog.read(VIDEO)["notes"][0]["text"] == "A useful fact."
    assert link not in json.dumps(a.status())
    status, _ = proxy.request(A, "/api/claim", {"kind": "computer"}, urlsplit(link).fragment)
    assert status >= 400
    invite = a.manage("invite", {"kind": "phone"})["link"]
    claim = lambda: proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(invite).fragment, origin=A)
    code, result = claim()
    assert code == 200
    assert claim()[0] == 403
    token = result["token"]
    assert token not in json.dumps(a.status())
    # Both videos have a comment about the river. The lighthouse is spoken in only one.
    assert proxy.request(A, "/api/search", {"query": "river"}, token)[1]["total"] == 2
    assert proxy.request(A, "/api/search", {"query": "lighthouse"}, token)[1]["total"] == 1
    assert proxy.request(A, "/api/read", {"item_id": VIDEO}, token)[1]["title"] == "On the water"
    for path in ("/api/invite", "/api/changes", "/api/edit", "/token", "/file", "/settings"):
        assert proxy.request(A, path, {}, token)[0] in (403, 404)
    for override in ({"identity": None}, {"origin": B}, {"host": "other.private.ts.net"}):
        assert proxy.request(A, "/api/search", {}, token, **override)[0] == 403
    assert proxy.request(A, "/api/search", {}, "")[0] == 403
    a.manage("revoke_phone", {})
    assert proxy.request(A, "/api/search", {}, token)[0] == 403
    a.close()
    assert b.catalog.read(VIDEO)["title"] == "On the water"
    assert b.sync()["online"] is False
    assert b.catalog.read(VIDEO)["title"] == "On the water"


def test_a_phone_can_be_removed_while_sharing_is_paused(machines, linked):
    a, b, proxy = linked
    b.manage("join", {"confirm": True, "link": a.manage("invite", {"kind": "computer"})["link"]})
    invite = a.manage("invite", {"kind": "phone"})["link"]
    token = proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(invite).fragment)[1]["token"]
    a.manage("pause", {})
    status = a.manage("revoke_phone", {})
    assert status["paused"] and not status["phone"] and not a.port
    a.manage("resume", {})
    assert proxy.request(A, "/api/search", {}, token)[1]["code"] == "not_paired"
    assert b.sync()["online"] is True


def test_removing_a_phone_needs_a_connected_library(machines):
    m = machines[0]
    svc = Service(m.idx, m.root, m.roots, port=0, auto=False)
    with pytest.raises(LinkError) as caught:
        svc.manage("revoke_phone", {})
    assert caught.value.code == "disabled"


def test_disable_and_resume_from_private_profile(machines, linked):
    a, b, proxy = linked
    capture(machines[0])
    link = a.manage("invite", {"kind": "computer"})["link"]
    b.manage("join", {"link": link, "confirm": True})
    a.sync()
    b.sync()
    b.close()
    m = machines[1]
    other = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        other.boot()
        assert other.status()["paired"]
        assert other.catalog.search("river")["total"] == 1
        with pytest.raises(LinkError):
            other.manage("disable", {})
        other.manage("disable", {"confirm": True})
        assert not other.status()["enabled"] and not other.port
        assert not other.catalog.search("river")["total"]
        assert machines[0].idx.get_yoink(VIDEO)
    finally:
        other.close()


def test_invite_expires_and_never_becomes_a_bearer_for_content(linked, monkeypatch):
    a, _, proxy = linked
    token = urlsplit(a.manage("invite", {"kind":"phone"})["link"]).fragment
    assert proxy.request(A, "/api/search", {}, token)[0] == 403
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 700)
    assert proxy.request(A, "/api/claim", {"kind":"phone"}, token)[0] == 403


@pytest.mark.parametrize("reason", ["not_paired", "private_only", "paused"])
def test_a_peer_refusal_never_reads_as_a_lost_phone_pairing(machines, linked, monkeypatch, reason):
    a, b, proxy = linked
    (capture(machines[1]) / "thumbnail.jpg").write_bytes(b"picture")
    link = a.manage("invite", {"kind": "computer"})["link"]
    b.manage("join", {"link": link, "confirm": True})
    b.sync()
    a.sync()
    invite = a.manage("invite", {"kind": "phone"})["link"]
    token = proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(invite).fragment)[1]["token"]
    medium = a.catalog.read(VIDEO)["media"][0]
    wanted = {"item_id": VIDEO, "device": medium["device"], "key": medium["key"], "offset": 0}
    assert proxy.request(A, "/api/media", wanted, token)[0] == 200
    if reason == "not_paired":
        # The other computer starts over. This one still holds its old key.
        b.manage("disable", {"confirm": True})
        b.manage("enable", {"address": B, "confirm": True})
    else:
        def refuse(*args):
            raise LinkError("Refused", reason)
        monkeypatch.setattr(a, "_send", refuse)
    status, reply = proxy.request(A, "/api/media", wanted, token)
    assert (status, reply["code"]) == (400, "peer_offline")
    assert proxy.request(A, "/api/read", {"item_id": VIDEO}, token)[0] == 200
    # The desktop owner still sees the actual reason.
    with pytest.raises(LinkError) as caught:
        a.manage("media", wanted)
    assert caught.value.code == reason
