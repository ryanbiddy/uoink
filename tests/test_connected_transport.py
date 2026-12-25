"""Real paired HTTP listeners on private, ephemeral loopback ports.

Only the local proxy is substituted. Its Host, identity and origin gates,
pairing credentials and request handlers are the production code.
"""
import http.client
import json
import socket
import ssl
import struct
import threading
import time
from urllib.parse import urlsplit

import pytest

from uoink_core import connected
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


NOTE = "note_42"


class _Hold:
    """Stop the next call of one method until the test lets it go.

    The held thread never asserts. A thread that dies there closes its
    connection, and a test that expects an empty answer would then pass with
    the fault still present. It waits a long time instead, and the `hold`
    fixture fails the test if that time ever runs out.
    """

    def __init__(self, monkeypatch, owner, name, when, after):
        self.reached, self._go, self.timed_out = threading.Event(), threading.Event(), False
        call = getattr(owner, name)

        def held(*args, **kwargs):
            wait = not self.reached.is_set() and when(*args, **kwargs)
            if wait and not after:
                self._wait()
            result = call(*args, **kwargs)
            if wait and after:
                self._wait()
            return result

        monkeypatch.setattr(owner, name, held)

    def _wait(self):
        self.reached.set()
        self.timed_out = not self._go.wait(60)

    def release(self):
        self._go.set()


@pytest.fixture
def hold(monkeypatch):
    made = []

    def make(owner, name, when=lambda *args, **kwargs: True, *, after=False):
        made.append(_Hold(monkeypatch, owner, name, when, after))
        return made[-1]

    yield make
    for held in made:
        held.release()
    assert not any(held.timed_out for held in made), "a held thread was never released"


def _hold_answer(hold, stage):
    """Stop the next 200 answer at one stage of writing it.

    "ready": the library has been read and nothing is on the wire.
    "committed": the key passed its last check and no byte has left.
    "started": the status line and headers have left and the body has not.
    """
    if stage == "ready":
        return hold(connected._Reader, "_send", lambda handler, code, *args, **kwargs: code == 200)
    ok = lambda handler: b" 200 " in handler._headers_buffer[0]
    return hold(connected._Reader, "end_headers", ok, after=stage == "started")


def _phone_key(service, proxy):
    invite = service.manage("invite", {"kind": "phone"})["link"]
    return proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(invite).fragment)[1]["token"]


def _raw_request(service, action, body, token):
    """Send one reader request and return the open socket, so a test sees every byte."""
    client = socket.socket()
    client.settimeout(5)
    client.connect(("127.0.0.1", service.port))
    payload = json.dumps(body).encode()
    client.sendall(("POST /api/%s HTTP/1.0\r\nHost: %s\r\nTailscale-User-Login: me\r\n"
                    "Content-Type: application/json\r\nAuthorization: Bearer %s\r\nContent-Length: %d\r\n\r\n"
                    % (action, urlsplit(A).netloc, token, len(payload))).encode() + payload)
    return client


def _drain(client):
    received = b""
    try:
        while chunk := client.recv(1 << 20):
            received += chunk
    except ConnectionError:
        pass  # A cut connection can end in a reset instead of a clean close.
    finally:
        client.close()
    return received


def _answer(client):
    head, _, body = _drain(client).partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(body)


def _no_request_on_record(service):
    until = time.monotonic() + 5
    while service._turns and time.monotonic() < until:
        time.sleep(0.01)
    return not service._turns


def _send_and_hold(monkeypatch, service, proxy, action, body, token):
    """Start a reader request and return once its key has been accepted.

    The caller holds the index lock, so the request then waits for the library
    the way it does behind a long write.
    """
    accepted, replies = threading.Event(), []
    read = getattr(service.catalog, action)

    def held(*args, **kwargs):
        accepted.set()
        return read(*args, **kwargs)

    monkeypatch.setattr(service.catalog, action, held)
    request = threading.Thread(daemon=True, target=lambda: replies.append(
        proxy.request(A, "/api/" + action, body, token)))
    request.start()
    assert accepted.wait(5), "the request never reached the library"
    return request, replies


@pytest.mark.parametrize(("action", "body"), [
    ("search", {"query": "removed"}),
    ("read", {"item_id": NOTE}),
    ("media", {"item_id": VIDEO, "offset": 0}),
])
def test_a_phone_removed_while_its_request_waits_receives_nothing(machines, linked, monkeypatch, action, body):
    a, _, proxy = linked
    (capture(machines[0]) / "thumbnail.jpg").write_bytes(b"picture")
    a.sync()
    token = _phone_key(a, proxy)
    if action == "media":
        medium = a.catalog.read(VIDEO)["media"][0]
        body = dict(body, device=medium["device"], key=medium["key"])
        assert proxy.request(A, "/api/media", body, token)[0] == 200
    with machines[0].idx._lock:
        request, replies = _send_and_hold(monkeypatch, a, proxy, action, body, token)
        a.manage("revoke_phone", {})
        capture(machines[0], NOTE, words="Written after the phone was removed.", kind="note", shelf="Notes")
        a.catalog.refresh()
    request.join(5)
    status, reply = replies[0]
    assert (status, reply.get("code")) == (403, "not_paired"), reply
    assert set(reply) == {"ok", "error", "code"}
    assert a.catalog.read(NOTE)["title"] == "On the water"
    assert proxy.request(A, "/api/search", {}, token)[0] == 403
    assert _no_request_on_record(a)


@pytest.mark.parametrize("reader", ["phone", "computer"])
def test_a_request_waiting_when_sharing_pauses_receives_nothing(machines, linked, monkeypatch, reader):
    a, b, proxy = linked
    capture(machines[0])
    a.sync()
    if reader == "phone":
        action, body, token = "search", {"query": "lighthouse"}, _phone_key(a, proxy)
    else:
        b.manage("join", {"link": a.manage("invite", {"kind": "computer"})["link"], "confirm": True})
        action, body, token = "changes", {"cursor": 0}, b._cfg["peer"]["send"]
    assert proxy.request(A, "/api/" + action, body, token)[0] == 200
    with machines[0].idx._lock:
        request, replies = _send_and_hold(monkeypatch, a, proxy, action, body, token)
        a.manage("pause", {})
    request.join(5)
    status, reply = replies[0]
    # Paused is temporary. The reader keeps its key and gets nothing until sharing resumes.
    assert (status, reply.get("code")) == (503, "paused"), reply
    assert set(reply) == {"ok", "error", "code"}
    a.manage("resume", {})
    assert proxy.request(A, "/api/" + action, body, token)[0] == 200


def test_a_request_that_waited_through_a_pause_is_not_answered_after_sharing_resumes(machines, linked, hold):
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    reading = hold(a.catalog, "search")
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert reading.reached.wait(5)
    a.manage("pause", {})
    a.manage("resume", {})
    reading.release()
    # What it read while sharing was off stays here. The phone keeps its key and asks again.
    status, reply = _answer(client)
    assert (status, reply) == (503, {"ok": False, "code": "paused", "error": reply["error"]})
    assert proxy.request(A, "/api/search", {"query": "lighthouse"}, token)[1]["total"] == 1


def test_a_computer_disconnected_while_its_request_waits_receives_nothing(machines, linked, monkeypatch):
    a, b, proxy = linked
    capture(machines[0])
    a.sync()
    b.manage("join", {"link": a.manage("invite", {"kind": "computer"})["link"], "confirm": True})
    token = b._cfg["peer"]["send"]
    assert proxy.request(A, "/api/changes", {"cursor": 0}, token)[1]["changes"]
    with machines[0].idx._lock:
        request, replies = _send_and_hold(monkeypatch, a, proxy, "changes", {"cursor": 0}, token)
        a.manage("disable", {"confirm": True})
    request.join(5)
    status, reply = replies[0]
    assert (status, reply.get("code")) == (403, "not_paired"), reply
    assert set(reply) == {"ok", "error", "code"}


def test_a_phone_removed_before_its_answer_is_written_receives_nothing(machines, linked, hold):
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    # The library has been read and the answer is ready. Nothing is on the wire yet.
    ready = _hold_answer(hold, "ready")
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert ready.reached.wait(5)
    a.manage("revoke_phone", {})
    assert proxy.request(A, "/api/search", {}, token)[0] == 403
    ready.release()
    status, reply = _answer(client)
    assert (status, reply["code"], set(reply)) == (403, "not_paired", {"ok", "error", "code"})


@pytest.mark.parametrize(("action", "body", "code"), [
    ("search", {"query": "lighthouse"}, None),
    ("read", {"item_id": NOTE}, "item_missing"),
    ("search", {"limit": -1}, "invalid_request"),
])
def test_a_phone_removed_as_its_answer_is_encoded_learns_nothing(machines, linked, hold, action, body, code):
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    # An error is an answer too. Whether an item exists is the library's to tell.
    encoding = hold(connected, "encode", lambda value: "ok" in value and value.get("code") == code)
    client = _raw_request(a, action, body, token)
    assert encoding.reached.wait(5)
    a.manage("revoke_phone", {})
    encoding.release()
    status, reply = _answer(client)
    assert (status, reply["code"], set(reply)) == (403, "not_paired", {"ok", "error", "code"})


@pytest.mark.parametrize("action", ["revoke_phone", "pause", "pair_another_phone"])
def test_an_answer_already_started_is_cut_when_the_reader_loses_access(machines, linked, hold, action):
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    committed = _hold_answer(hold, "committed")
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert committed.reached.wait(5)
    if action == "pair_another_phone":
        _phone_key(a, proxy)  # Pairing a new phone replaces the old one.
    else:
        a.manage(action, {})
    committed.release()
    assert _drain(client) == b""
    assert not committed.timed_out and _no_request_on_record(a)
    if action == "pause":
        a.manage("resume", {})
        assert proxy.request(A, "/api/search", {"query": "lighthouse"}, token)[1]["total"] == 1


def _started_answer(machines, service, proxy, hold):
    """A phone whose answer has left its headers and is about to send the library data."""
    capture(machines[0])
    service.sync()
    token = _phone_key(service, proxy)
    started = _hold_answer(hold, "started")
    client = _raw_request(service, "search", {"query": "lighthouse"}, token)
    assert started.reached.wait(5)
    return token, client, started


def _only_the_headers(client):
    head, _, body = _drain(client).partition(b"\r\n\r\n")
    return head.startswith(b"HTTP/1.0 200 ") and body == b""


def test_removing_a_phone_stops_an_answer_it_is_partway_through(machines, linked, hold):
    a, _, proxy = linked
    token, client, started = _started_answer(machines, a, proxy, hold)
    a.manage("revoke_phone", {})
    started.release()
    assert _only_the_headers(client)
    assert not started.timed_out and _no_request_on_record(a)
    assert proxy.request(A, "/api/search", {}, token)[0] == 403


def test_an_unrelated_change_leaves_an_answer_alone(machines, linked, hold):
    a, b, proxy = linked
    token, client, started = _started_answer(machines, a, proxy, hold)
    b.manage("join", {"link": a.manage("invite", {"kind": "computer"})["link"], "confirm": True})
    started.release()
    assert _answer(client)[1]["total"] == 1
    assert _no_request_on_record(a)


def test_a_closed_reader_stops_its_answers_before_another_opens(machines, linked, hold):
    a, _, proxy = linked
    token, client, started = _started_answer(machines, a, proxy, hold)
    a.close()
    # The helper opens the same profile again. Only the new reader hears about the removal.
    m = machines[0]
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        again.boot()
        proxy.hosts[A] = again
        assert again.status()["phone"]
        again.manage("revoke_phone", {})
        assert proxy.request(A, "/api/search", {}, token)[0] == 403
        started.release()
        assert _only_the_headers(client)
        assert not started.timed_out
    finally:
        again.close()


def test_a_reader_that_hangs_up_leaves_no_request_on_record(machines, linked, hold):
    a, _, proxy = linked
    capture(machines[0])
    a.sync()
    token = _phone_key(a, proxy)
    committed = _hold_answer(hold, "committed")
    client = _raw_request(a, "search", {"query": "lighthouse"}, token)
    assert committed.reached.wait(5)
    client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH", 1, 0))
    client.close()
    committed.release()
    assert _no_request_on_record(a)
    assert proxy.request(A, "/api/search", {"query": "lighthouse"}, token)[1]["total"] == 1
