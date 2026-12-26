"""Disconnect, retry and replica deletion must preserve the user's work."""
import http.client
import json

import pytest

from test_connected_library import capture, exchange, machines, VIDEO
from test_connected_transport import A, B, linked
from uoink_core import connected
from uoink_core.connected import LinkError, Service


def test_busy_start_does_not_replace_the_identity_or_token(machines, linked):
    a, b, proxy = linked
    b.manage("join", {"confirm": True, "link": a.manage("invite", {"kind": "computer"})["link"]})
    m = machines[0]
    old = a._statefile.read_bytes()
    # a is still listening on this ephemeral port.
    new = Service(m.idx, m.root, m.roots, port=a.port, send=proxy, auto=False)
    try:
        new.boot()
        status = new.status()
        # The first reader has the profile, so this one waits. It does not open
        # the pairing file to say what is in it, and it has no port.
        assert status["warning"] and not status["configured"] and not new.port
        with pytest.raises(LinkError):
            new.manage("enable", {"confirm": True, "address": B})
        assert a._statefile.read_bytes() == old
        a.close()
        assert new.manage("resume", {})["enabled"]
        assert new.status()["paired"] and new.status()["device"] == a.status()["device"]
        assert a._statefile.read_bytes() == old
    finally:
        new.close()


def test_unreadable_settings_are_never_replaced(machines, linked):
    a, _, proxy = linked
    a.close()
    m = machines[0]
    a._statefile.write_bytes(b"broken configuration")
    reader = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        reader.boot()
        with pytest.raises(LinkError):
            reader.manage("enable", {"confirm": True, "address": A})
        assert a._statefile.read_bytes() == b"broken configuration"
    finally:
        reader.close()


def test_pause_keeps_private_edits_and_disconnect_leaves_local_copy_only(machines, linked):
    a, b, proxy = linked
    b.manage("join", {"confirm": True, "link": a.manage("invite", {"kind": "computer"})["link"]})
    m = machines[1]
    capture(machines[0])
    a.sync()
    b.sync()
    b.manage("edit", {"item_id": VIDEO, "operation": "note", "value": "Cover the estuary first."})
    a.catalog.edit(VIDEO, "note", "Remote only")
    b.sync()
    assert b.manage("pause", {})["paused"] and b.port is None
    assert b.manage("search", {"query": "estuary"})["total"] == 1
    with pytest.raises(LinkError):
        b.manage("invite", {"kind": "phone"})
    b.close()
    other = Service(m.idx, m.root, m.roots, port=0, send=proxy, auto=False)
    try:
        other.boot()
        assert other.status()["paired"] and other.status()["paused"] and not other.port
        assert other.manage("resume", {})["enabled"]
        assert other.manage("search", {"query": "estuary"})["total"] == 1
        summary = other.manage("disable", {"confirm": True})
        assert not summary["configured"]
        backup = m.root / "connected" / summary["archive"]
        text = backup.read_text(encoding="utf-8")
        assert "Cover the estuary first." in text and VIDEO in text
        assert "Remote only" not in text and "lighthouse" not in text and "token" not in text
        assert other.catalog.search()["total"] == 0
        other.manage("enable", {"address": B, "confirm": True})
        other.sync()
        assert other.catalog.search()["total"] == 0
    finally:
        other.close()


def test_one_removed_source_cannot_hide_a_surviving_copy(machines):
    a, b = machines
    capture(a)
    capture(b, words="The ferry is still here.")
    a.refresh()
    b.refresh()
    exchange(a, b)
    a.idx.soft_delete_yoink(VIDEO)
    a.refresh()
    exchange(a, b)
    assert a.search("ferry")["total"] == b.search("ferry")["total"] == 1
    b.edit(VIDEO, "hide", True)
    exchange(a, b)
    a.idx.restore_yoink(VIDEO)
    a.refresh()
    exchange(a, b)
    assert b.search("", hidden=True)["total"] == 1


def test_one_lock_error_does_not_send_a_delete(machines, monkeypatch):
    from uoink_core import connected_store
    a, _ = machines
    capture(a)
    a.refresh()
    before = a.cursor(a.device)
    def busy(*args):
        raise PermissionError("locked for a write")
    monkeypatch.setattr(connected_store, "media_files", busy)
    assert a.refresh()["skipped"] == [VIDEO]
    assert a.changes(before) == [] and a.read(VIDEO)["title"] == "On the water"


def test_invitation_navigation_does_not_authorize_any_cross_origin_post(linked):
    a, _, _ = linked
    for method in ["GET", "POST"]:
        c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=4)
        headers = {"Tailscale-User-Login": "me", "Sec-Fetch-Site": "cross-site", "Origin": "https://other.example"}
        c.request(method, "/" if method == "GET" else "/api/search", headers=headers)
        r = c.getresponse()
        assert r.status == (200 if method == "GET" else 403)
        r.read()
        c.close()
