"""Interrupted joins, pauses and disconnects keep one peer, one key history and the owner's edits."""
import http.client
import json
import threading
from urllib.parse import urlsplit

import pytest

import moments
from test_connected_library import VIDEO, capture, exchange, machines
from test_connected_transport import A, B, linked
from uoink_core import connected_store
from uoink_core.connected import LinkError, Service


def _lose_reply(proxy, kept):
    """The host handles the claim, then the joining computer never sees the answer."""
    def send(address, action, body, token):
        kept.append(proxy(address, action, body, token))
        raise LinkError("Cannot reach the other computer.", "peer_offline")
    return send


def _code(call):
    with pytest.raises(LinkError) as caught:
        call()
    return caught.value.code


def test_interrupted_join_can_be_retried_with_one_peer_and_single_use_links(linked):
    a, b, proxy = linked
    first = a.manage("invite", {"kind": "computer"})["link"]
    lost = []
    b._send = _lose_reply(proxy, lost)
    assert _code(lambda: b.manage("join", {"confirm": True, "link": first})) == "peer_offline"
    b._send = proxy
    assert a.status()["pending_computer"] and not b.status()["paired"]
    assert proxy.request(A, "/api/claim", {"kind": "computer"}, urlsplit(first).fragment)[0] == 403
    second = a.manage("invite", {"kind": "computer"})["link"]
    b.manage("join", {"confirm": True, "link": second})
    assert b.status()["paired"] and not b.status()["pending_computer"]
    b.sync()
    assert a.status()["paired"] and not a.status()["pending_computer"]
    # The lost key was replaced, never added. Only one computer holds access.
    assert proxy.request(A, "/api/changes", {"cursor": 0}, lost[0]["token"])[0] == 403
    assert proxy.request(A, "/api/claim", {"kind": "computer"}, urlsplit(second).fragment)[0] == 403
    assert _code(lambda: a.manage("invite", {"kind": "computer"})) == "already_paired"


def test_pending_computer_that_uses_its_key_cannot_be_replaced(linked):
    a, b, proxy = linked
    lost = []
    b._send = _lose_reply(proxy, lost)
    link = a.manage("invite", {"kind": "computer"})["link"]
    with pytest.raises(LinkError):
        b.manage("join", {"confirm": True, "link": link})
    b._send = proxy
    retry = a.manage("invite", {"kind": "computer"})["link"]
    # The first computer was fine after all and syncs before the retry is used.
    assert proxy.request(A, "/api/changes", {"cursor": 0}, lost[0]["token"])[0] == 200
    assert not a.status()["pending_computer"]
    assert proxy.request(A, "/api/claim", {"kind": "computer"}, urlsplit(retry).fragment)[0] == 403
    assert _code(lambda: a.manage("invite", {"kind": "computer"})) == "already_paired"


def test_older_pairing_files_stay_confirmed(machines, linked):
    a, b, proxy = linked
    b.manage("join", {"confirm": True, "link": a.manage("invite", {"kind": "computer"})["link"]})
    cfg = json.loads(a._statefile.read_text(encoding="utf-8"))
    cfg["peer"].pop("pending", None)
    a.close()
    a._statefile.write_text(json.dumps(cfg), encoding="utf-8")
    m = machines[0]
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        again.boot()
        assert again.status()["paired"] and not again.status()["pending_computer"]
        assert _code(lambda: again.manage("invite", {"kind": "computer"})) == "already_paired"
    finally:
        again.close()


def test_pause_during_a_reader_request_is_transient_and_writes_nothing(linked):
    a, b, proxy = linked
    invite = a.manage("invite", {"kind": "phone"})["link"]
    phone = proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(invite).fragment)[1]["token"]
    lost = []
    b._send = _lose_reply(proxy, lost)
    with pytest.raises(LinkError):
        b.manage("join", {"confirm": True, "link": a.manage("invite", {"kind": "computer"})["link"]})
    pending = a.manage("invite", {"kind": "phone"})["link"]
    # A request over HTTP whose handler thread is already running when the owner pauses.
    arrived, paused, answers = threading.Event(), threading.Event(), []
    receive = a.receive

    def late(*args):
        arrived.set()
        paused.wait(30)
        return receive(*args)

    a.receive = late
    request = threading.Thread(daemon=True, target=lambda: answers.append(
        proxy.request(A, "/api/search", {}, phone)))
    request.start()
    assert arrived.wait(5)
    a.manage("pause", {})
    before = a._statefile.read_bytes()
    assert _code(lambda: receive("search", {}, phone)) == "paused"
    assert _code(lambda: receive("changes", {"cursor": 0}, lost[0]["token"])) == "paused"
    assert _code(lambda: receive("claim", {"kind": "phone"}, urlsplit(pending).fragment)) == "paused"
    assert _code(lambda: receive("search", {}, "Z" * 43)) == "not_paired"
    assert a._statefile.read_bytes() == before and a.status()["pending_computer"]
    paused.set()
    request.join(5)
    status, data = answers[0]  # Over HTTP the same answer is a retryable 503, not a lost pairing.
    assert (status, data["code"]) == (503, "paused")
    assert a._statefile.read_bytes() == before
    assert a.manage("resume", {})["enabled"]
    assert proxy.request(A, "/api/search", {}, phone)[0] == 200


def _paired_with_edit(machines, linked):
    a, b, proxy = linked
    b.manage("join", {"confirm": True, "link": a.manage("invite", {"kind": "computer"})["link"]})
    capture(machines[0])
    a.sync()
    b.sync()
    b.manage("edit", {"item_id": VIDEO, "operation": "note", "value": "Mind the estuary."})
    return a, b, proxy


def test_interrupted_disconnect_never_resumes_under_the_old_key(machines, linked, monkeypatch):
    a, b, proxy = _paired_with_edit(machines, linked)
    old = b.status()["device"]
    save = Service._save
    def crash_before_identity_removal(self, config):
        if config == {}:
            raise OSError("power lost")
        save(self, config)
    monkeypatch.setattr(Service, "_save", crash_before_identity_removal)
    with pytest.raises(OSError):
        b.manage("disable", {"confirm": True})
    monkeypatch.setattr(Service, "_save", save)
    b.close()
    m = machines[1]
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        again.boot()
        status = again.status()
        assert status["disconnecting"] and status["warning_code"] == "disconnect_pending" and not again.port
        assert _code(lambda: again.manage("resume", {})) == "disconnect_pending"
        assert _code(lambda: again.manage("pause", {})) == "disconnect_pending"
        assert _code(lambda: again.manage("edit", {
            "item_id": VIDEO, "operation": "note", "value": "Never apply this edit.",
        })) == "disconnect_pending"
        assert again.catalog.cursor(old) == 0
        # Even a second failure while recovering must never re-enable the old key.
        with monkeypatch.context() as retry:
            def interrupted():
                raise OSError("recovery read failed")
            retry.setattr(again.catalog, "forget", interrupted)
            with pytest.raises(OSError, match="recovery read failed"):
                again.manage("disable", {"confirm": True})
        assert again.status()["disconnecting"]
        assert again.status()["warning_code"] == "disconnect_pending"
        assert again._configuration()["disconnecting"] is True
        assert _code(lambda: again.manage("resume", {})) == "disconnect_pending"
        done = again.manage("disable", {"confirm": True})
        assert not done["configured"] and done["archive"] == "my-edits-" + old + ".jsonl"
        assert "Mind the estuary." in (m.root / "connected" / done["archive"]).read_text(encoding="utf-8")
        assert again.manage("enable", {"address": B, "confirm": True})["device"] != old
    finally:
        again.close()


def test_archive_failure_keeps_the_pairing_and_edits(machines, linked, monkeypatch):
    a, b, proxy = _paired_with_edit(machines, linked)
    device = b.status()["device"]
    real = connected_store.storage.atomic_output
    def full(path, **kwargs):
        if path.name.startswith("my-edits-"):
            raise OSError("disk full")
        return real(path, **kwargs)
    monkeypatch.setattr(connected_store.storage, "atomic_output", full)
    with pytest.raises(OSError):
        b.manage("disable", {"confirm": True})
    monkeypatch.undo()
    status = b.status()
    assert status["paused"] and status["paired"] and not status["disconnecting"]
    assert b.manage("resume", {})["device"] == device
    assert b.manage("search", {"query": "estuary"})["total"] == 1


def test_missing_settings_with_old_rows_need_an_explicit_clear(machines, linked):
    a, b, proxy = _paired_with_edit(machines, linked)
    capture(machines[1], "xyzxyzxyzxy", words="Count the ships in the bay.")
    b.sync()
    b.close()
    m = machines[1]
    b._statefile.unlink()
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        again.boot()
        assert _code(lambda: again.manage("enable", {"address": B, "confirm": True})) == "stale_copies"
        assert not b._statefile.exists() and connected_store.Catalog.leftovers(m.idx)
        result = again.manage("enable", {"address": B, "confirm": True, "clear": True})
        assert result["archive"].startswith("my-edits-recovered-")
        assert "Mind the estuary." in (m.root / "connected" / result["archive"]).read_text(encoding="utf-8")
        # The disconnected computer indexes its own capture again, under its new key only.
        again.catalog.refresh()
        assert again.catalog.search("ships")["total"] == 1
        assert again.catalog.search("lighthouse")["total"] == 0
        assert again.catalog.search("estuary")["total"] == 0
    finally:
        again.close()


def test_disconnected_computer_reindexes_its_own_capture(machines, linked):
    a, b, proxy = _paired_with_edit(machines, linked)
    capture(machines[1], "xyzxyzxyzxy", words="Count the ships in the bay.")
    b.sync()
    b.manage("disable", {"confirm": True})
    b.manage("enable", {"address": B, "confirm": True})
    b.sync()
    assert b.catalog.search("ships")["total"] == 1 and b.catalog.search("lighthouse")["total"] == 0


def test_unreadable_settings_warn_and_recover_after_restore(machines, linked):
    a, b, proxy = _paired_with_edit(machines, linked)
    device = b.status()["device"]
    good = b._statefile.read_bytes()
    b.close()
    b._statefile.write_bytes(b"{broken")
    m = machines[1]
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        again.boot()
        status = again.status()
        assert status["warning_code"] == "pairing_unreadable" and "device.json" in status["warning"]
        assert _code(lambda: again.manage("resume", {})) == "pairing_unreadable"
        assert _code(lambda: again.manage("enable", {"address": B, "confirm": True})) == "pairing_unreadable"
        assert b._statefile.read_bytes() == b"{broken"
        b._statefile.write_bytes(good)
        status = again.manage("resume", {})
        assert status["enabled"] and status["paired"] and status["device"] == device and not status["warning"]
    finally:
        again.close()


def test_unrepresentable_rows_are_skipped_without_losing_good_copies(machines, monkeypatch):
    a, _ = machines
    capture(a)
    a.refresh()
    capture(a, words="A much longer revision that cannot be sent.")
    capture(a, "xyzxyzxyzxy", words="Count the ships in the bay.")
    moments.add(a.idx, "xyzxyzxyzxy", 10**9)  # No valid pin field exists for this moment.
    capture(a, "note_42", words="Check the old chart.", kind="note")
    real = connected_store.document
    def oversized(row, *args):
        if row["video_id"] == VIDEO:
            raise LinkError()
        return real(row, *args)
    monkeypatch.setattr(connected_store, "document", oversized)
    result = a.refresh()
    assert sorted(result["skipped"]) == sorted([VIDEO, "xyzxyzxyzxy"]) and result["indexed"] == 1
    assert "lighthouse" in a.read(VIDEO)["body"] + json.dumps(a.read(VIDEO)["cues"])
    assert a.search("chart")["total"] == 1


def test_concurrent_edits_converge_in_any_delivery_order(machines):
    a, b = machines
    capture(a)
    capture(b, words="The ferry is still here.")
    a.refresh()
    b.refresh()
    exchange(a, b)
    a.edit(VIDEO, "add_shelf", "Boats")
    b.edit(VIDEO, "remove_shelf", "Boats")
    a.edit(VIDEO, "pin", 12)
    b.edit(VIDEO, "unpin", 12)
    b.edit(VIDEO, "hide", True)
    a.edit(VIDEO, "note", "Low tide at noon.")
    # b receives a's page in two halves, a receives b's page in one.
    exchange(a, b, limit=1)
    seen = [connected_store._resolve(m.idx._conn, VIDEO) for m in (a, b)]
    assert seen[0] == seen[1]
    assert "Boats" in seen[0]["shelves"] and seen[0]["hidden"] is True
    assert [p["seconds"] for p in seen[0]["pins"]] == [12]


def test_device_keys_persist_and_a_new_phone_replaces_the_old_one(machines, linked):
    a, b, proxy = linked
    b.manage("join", {"confirm": True, "link": a.manage("invite", {"kind": "computer"})["link"]})
    claim = lambda svc: proxy.request(A, "/api/claim", {"kind": "phone"},
                                      urlsplit(svc.manage("invite", {"kind": "phone"})["link"]).fragment)[1]["token"]
    first = claim(a)
    a.close()
    m = machines[0]
    again = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    proxy.hosts[A] = again
    try:
        again.boot()
        assert proxy.request(A, "/api/search", {}, first)[0] == 200
        assert b.sync()["online"] is True
        second = claim(again)
        assert proxy.request(A, "/api/search", {}, first)[0] == 403
        assert proxy.request(A, "/api/search", {}, second)[0] == 200
        again.manage("revoke_phone", {})
        assert proxy.request(A, "/api/search", {}, second)[0] == 403
        assert b.sync()["online"] is True
    finally:
        again.close()


@pytest.mark.parametrize("headers", [
    {"Origin": "https://other.example"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Origin": "https://other.example", "Sec-Fetch-Site": "same-site"},
])
def test_cross_origin_post_with_a_valid_key_is_refused(linked, headers):
    a, _, proxy = linked
    token = proxy.request(A, "/api/claim", {"kind": "phone"},
                          urlsplit(a.manage("invite", {"kind": "phone"})["link"]).fragment)[1]["token"]
    body = json.dumps({}).encode()
    c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=4)
    c.request("POST", "/api/search", body=body, headers=dict(headers, **{
        "Host": urlsplit(A).netloc, "Tailscale-User-Login": "me", "Content-Type": "application/json",
        "Authorization": "Bearer " + token}))
    r = c.getresponse()
    # A rejected proxy or Origin never proved that this key was revoked.
    assert r.status == 403 and json.loads(r.read())["code"] == "private_only"
    c.close()
    assert proxy.request(A, "/api/search", {}, token)[0] == 200


def test_a_restored_older_history_reports_sync_reset(machines):
    a, b = machines
    capture(a)
    a.refresh()
    exchange(a, b)
    b.edit(VIDEO, "note", "First")
    b.edit(VIDEO, "add_shelf", "Boats")
    exchange(a, b)
    a.edit(VIDEO, "note", "Seen both")
    # b goes back to a backup taken before its second edit.
    with b.idx.write_transaction() as db:
        db.execute("DELETE FROM connected_events WHERE actor=? AND seq>1", (b.device,))
    cursor = b.cursor(a.device)
    with pytest.raises(LinkError) as caught:
        b.apply(a.device, a.changes(cursor))
    assert caught.value.code == "sync_reset" and b.cursor(a.device) == cursor


def test_missing_proxy_identity_does_not_signal_phone_revocation(linked):
    a, _, proxy = linked
    claim = a.manage("invite", {"kind": "phone"})["link"]
    token = proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(claim).fragment)[1]["token"]
    denied, wrong_network = proxy.request(A, "/api/search", {}, token, identity=None)
    assert (denied, wrong_network["code"]) == (403, "private_only")
    assert proxy.request(A, "/api/search", {}, token)[0] == 200
    a.manage("revoke_phone", {})
    denied, removed = proxy.request(A, "/api/search", {}, token)
    assert (denied, removed["code"]) == (403, "not_paired")


@pytest.mark.parametrize("status,code,want", [
    (403, "not_paired", "not_paired"), (403, "private_only", "private_only"),
    (503, "paused", "paused"), (503, "other", "peer_offline"), (403, "other", "peer_offline"),
])
def test_desktop_only_reports_a_lost_pairing_for_a_rejected_key(monkeypatch, status, code, want):
    from uoink_core import connected

    class Reply:
        def __init__(self):
            self.status = status

        def getheader(self, name, default=""):
            return "application/json" if name == "Content-Type" else default

        def read(self, size):
            assert 0 < size <= 8193
            return json.dumps({"ok": False, "code": code, "error": "never display peer text"}).encode()

    class Peer:
        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return Reply()

        def close(self):
            pass

    monkeypatch.setattr(connected, "_PrivateTLS", lambda *args, **kwargs: Peer())
    with pytest.raises(LinkError) as problem:
        connected.post(A, "search", {}, "K" * 43)
    assert problem.value.code == want
    assert "never display" not in str(problem.value)


def test_two_lost_claim_replies_and_background_checks_keep_the_phone(linked):
    a, b, proxy = linked
    phone_link = a.manage("invite", {"kind": "phone"})["link"]
    phone = proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(phone_link).fragment)[1]["token"]
    lost = []
    b._send = _lose_reply(proxy, lost)
    for _ in range(2):
        link = a.manage("invite", {"kind": "computer"})["link"]
        assert _code(lambda: b.manage("join", {"confirm": True, "link": link})) == "peer_offline"
        assert proxy.request(A, "/api/claim", {"kind": "computer"}, urlsplit(link).fragment)[0] == 403
        # The inviter can poll the other computer before the join reply reaches it.
        assert a.sync()["reason"] == "not_paired"
        assert a.status()["pending_computer"] and not b.status()["paired"]
        assert proxy.request(A, "/api/search", {}, phone)[0] == 200
    b._send = proxy
    third = a.manage("invite", {"kind": "computer"})["link"]
    assert b.manage("join", {"confirm": True, "link": third})["paired"]
    assert b.sync()["online"] and a.sync()["online"]
    assert not a.status()["pending_computer"]
    assert len(lost) == 2 and lost[0]["token"] != lost[1]["token"]
    for stale in lost:
        assert proxy.request(A, "/api/changes", {"cursor": 0}, stale["token"])[0] == 403
    assert proxy.request(A, "/api/search", {}, phone)[0] == 200


def test_resume_does_not_apply_the_old_in_flight_page_twice(machines, linked):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    a, b, proxy = _paired_with_edit(machines, linked)
    peer = a.status()["device"]
    before = b.catalog.cursor(peer)
    a.manage("edit", {"item_id": VIDEO, "operation": "note", "value": "After the rain."})
    arrived, release = Event(), Event()

    def delayed(*args):
        reply = proxy(*args)
        assert reply["changes"]
        arrived.set()
        assert release.wait(10)
        return reply

    b._send = delayed
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(b.sync)
        try:
            assert arrived.wait(10)
            assert b.manage("pause", {})["paused"]
            assert b.manage("resume", {})["enabled"]
        finally:
            release.set()
        assert task.result(timeout=10)["cancelled"]
    assert b.catalog.cursor(peer) == before
    b._send = proxy
    assert b.sync()["received"] == 1
    assert b.sync()["received"] == 0
    assert sorted(note["text"] for note in b.catalog.read(VIDEO)["notes"]) == [
        "After the rain.", "Mind the estuary."]


def test_phone_request_waiting_behind_pause_retains_its_key(linked):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    a, _, proxy = linked
    invite = a.manage("invite", {"kind": "phone"})["link"]
    key = proxy.request(A, "/api/claim", {"kind": "phone"}, urlsplit(invite).fragment)[1]["token"]
    entered = Event()

    def read():
        entered.set()
        return _code(lambda: a.receive("search", {}, key))

    with ThreadPoolExecutor(max_workers=1) as pool:
        with a._lock:
            task = pool.submit(read)
            assert entered.wait(5)
            assert a.manage("pause", {})["paused"]
        assert task.result(timeout=5) == "paused"
    a.manage("resume", {})
    assert proxy.request(A, "/api/search", {}, key)[0] == 200
