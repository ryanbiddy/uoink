"""Uoink Relay, desktop side: settings, the keyring token, the relay-inbox
poller and its two routes.

The poller runs against a small fake relay on a loopback port with a stubbed
tools module. Settings live in tmp_path; the keyring is a fake. No real
relay, capture, network or credential store is used.
"""
from __future__ import annotations

import io
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

import server

TOKEN = "pull-token-for-desktop-tests-" + "k" * 20
HELPER_TOKEN = "fixture-helper-token"
YOUTUBE = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
PAGE = "https://example.com/article"


def test_importing_the_helper_starts_no_relay_thread():
    assert not any(t.name == "relay-inbox" for t in threading.enumerate())


# ---- fixtures ----------------------------------------------------------------

class FakeKeyring:
    def __init__(self):
        self.values, self.calls = {}, []

    def get_password(self, service, username):
        self.calls.append(("get", service, username))
        return self.values.get((service, username))

    def set_password(self, service, username, value):
        self.calls.append(("set", service, username))
        self.values[service, username] = value

    def delete_password(self, service, username):
        self.calls.append(("delete", service, username))
        del self.values[service, username]


class NullKeyring(FakeKeyring):
    """Accepts writes and forgets them, like keyring.backends.null."""

    def set_password(self, service, username, value):
        self.calls.append(("set", service, username))


class Probe(server.Handler):
    def __init__(self, path, body=None, *, method="POST", headers=None):
        self.command = method
        self.path = path
        self.client_address = ("127.0.0.1", 1)
        raw = json.dumps(body if body is not None else {}).encode()
        self.rfile = io.BytesIO(raw)
        self.headers = {"Host": f"127.0.0.1:{server.PORT}", "X-Uoink-Token": HELPER_TOKEN,
                        "Content-Type": "application/json", "Content-Length": str(len(raw)),
                        **(headers or {})}
        self.status = self.payload = None

    def _send_json(self, status, payload):
        self.status, self.payload = status, payload


@pytest.fixture
def relay_state(monkeypatch):
    """Fresh in-memory poller state for every test."""
    monkeypatch.setattr(server, "_relay_state", {
        "last_poll_at": None, "last_ok_at": None, "last_error": None, "last_capture_error": None,
        "picked_up_total": 0, "last_pending_count": None, "polling": False, "generation": 0,
        "next_due": 0.0})
    monkeypatch.setattr(server, "_relay_retries", {})
    monkeypatch.setattr(server, "_relay_wake", threading.Event())
    monkeypatch.setattr(server, "_relay_stop", threading.Event())
    monkeypatch.setattr(server, "_relay_cond", threading.Condition())
    return server._relay_state


@pytest.fixture
def settings_route(tmp_path, monkeypatch, relay_state):
    fake = FakeKeyring()
    monkeypatch.setattr(server, "_keyring", fake)
    monkeypatch.setattr(server, "_isolated_binding", lambda: SimpleNamespace(profile=tmp_path))
    # These tests cover the OS credential store path, through a fake keyring.
    # An isolated profile uses its credentials.json by default instead
    # (tests/test_credential_store_safety.py).
    monkeypatch.setattr(server, "_credential_store_mode", lambda: "keyring")
    monkeypatch.setattr(server, "_autostart_enabled", lambda: False)
    monkeypatch.setattr(server, "_load_topics", lambda: {})
    monkeypatch.setattr(server, "_reliability_model_status", lambda *args: {})
    monkeypatch.setattr(server, "DESKTOP_ROOT", tmp_path / "output")
    monkeypatch.setattr(server, "TOKEN", HELPER_TOKEN)
    return fake, tmp_path


def post_settings(body):
    probe = Probe("/settings", body)
    probe.do_POST()
    return probe


# ---- settings ------------------------------------------------------------------

def test_defaults_are_off_and_the_token_is_write_only(settings_route):
    fake, folder = settings_route
    public = server._public_settings()
    assert (public["relay_enabled"], public["relay_url"], public["relay_poll_minutes"],
            public["relay_token_set"]) == (False, "", 5, False)
    probe = post_settings({"relay_url": "https://my-relay.onrender.com/", "relay_token": TOKEN,
                           "relay_enabled": True, "relay_poll_minutes": 15})
    assert probe.status == 200 and probe.payload["ok"] is True, probe.payload
    settings = probe.payload["settings"]
    assert (settings["relay_url"], settings["relay_enabled"], settings["relay_poll_minutes"],
            settings["relay_token_set"]) == ("https://my-relay.onrender.com", True, 15, True)
    assert "relay_token" not in settings and TOKEN not in json.dumps(probe.payload)
    stored = (folder / "settings.json").read_text(encoding="utf-8")
    assert TOKEN not in stored and "relay_token" not in json.loads(stored)
    assert fake.values == {(server._isolated_keyring_service(folder), "relay_pull_token"): "https://my-relay.onrender.com:443\n" + TOKEN}
    assert all(service == server._isolated_keyring_service(folder) for _, service, _ in fake.calls)
    get = Probe("/settings", method="GET")
    get._handle_settings_get()
    assert get.payload["settings"]["relay_token_set"] is True
    assert TOKEN not in json.dumps(get.payload)


@pytest.mark.parametrize("clear", [None, ""])
def test_null_or_empty_token_clears_it(settings_route, clear):
    fake, _ = settings_route
    assert post_settings({"relay_token": TOKEN}).payload["settings"]["relay_token_set"] is True
    probe = post_settings({"relay_token": clear})
    assert probe.payload["ok"] is True and probe.payload["settings"]["relay_token_set"] is False
    assert fake.values == {}


def test_changing_relay_origin_clears_pull_token(settings_route):
    post_settings({"relay_url": "https://first.example", "relay_token": TOKEN})
    result = post_settings({"relay_url": "https://second.example"})
    assert result.payload["ok"]
    assert not result.payload["settings"]["relay_token_set"]


def test_saving_keeps_the_token_when_it_is_left_out(settings_route):
    post_settings({"relay_url": "https://r.example:443/first", "relay_token": TOKEN})
    probe = post_settings({"relay_enabled": True, "relay_url": "https://r.example"})
    assert probe.payload["settings"]["relay_token_set"] is True


@pytest.mark.parametrize("body", [
    {"relay_url": "http://my-relay.example.com"},
    {"relay_url": "http://127.0.0.2:8000"},
    {"relay_url": "ftp://my-relay.example.com"},
    {"relay_url": "https://user:pw@my-relay.example.com"},
    {"relay_url": "https://my-relay.example.com/?x=1"},
    {"relay_url": "https://my-relay.example.com/#top"},
    {"relay_url": "https://"},
    {"relay_url": "https://exa mple.com"},
    {"relay_url": "https://example.com:99999"},
    {"relay_url": 42},
    {"relay_poll_minutes": 0}, {"relay_poll_minutes": 61}, {"relay_poll_minutes": True},
    {"relay_poll_minutes": "5"}, {"relay_poll_minutes": 2.5},
    {"relay_enabled": "true"}, {"relay_enabled": 1},
    {"relay_token": 42}, {"relay_token": "too-short"}, {"relay_token": "has spaces " + "x" * 40},
    {"relay_token": "x" * 4097},
])
def test_invalid_relay_settings_are_refused_without_writes(settings_route, body):
    fake, folder = settings_route
    probe = post_settings(body)
    assert probe.status == 400 and probe.payload["ok"] is False
    assert fake.calls == [] and not (folder / "settings.json").exists()
    value = body.get("relay_token")
    if isinstance(value, str):
        assert value not in probe.payload["error"]


@pytest.mark.parametrize("raw,expected", [
    ("https://my-relay.onrender.com", "https://my-relay.onrender.com"),
    ("  https://my-relay.onrender.com///  ", "https://my-relay.onrender.com"),
    ("https://example.com/relay/", "https://example.com/relay"),
    ("http://127.0.0.1:18095", "http://127.0.0.1:18095"),
    ("http://localhost:18095/", "http://localhost:18095"),
    ("HTTP://LOCALHOST", "HTTP://LOCALHOST"),
    ("", ""), (None, ""),
])
def test_relay_url_rules_allow_http_only_for_loopback(raw, expected):
    assert server._normalize_relay_url(raw) == (expected, None)


def test_bad_values_in_the_settings_file_fall_back(settings_route):
    _, folder = settings_route
    (folder / "settings.json").write_text(json.dumps({
        "relay_url": "http://evil.example", "relay_enabled": "yes", "relay_poll_minutes": 999,
        "relay_token": TOKEN}), encoding="utf-8")
    data = server._read_settings()
    assert (data["relay_url"], data["relay_enabled"], data["relay_poll_minutes"]) == ("", False, 5)
    assert "relay_token" not in data


def test_a_credential_store_that_forgets_the_token_is_reported(settings_route, monkeypatch, caplog):
    _, folder = settings_route
    monkeypatch.setattr(server, "_keyring", NullKeyring())
    probe = post_settings({"relay_token": TOKEN, "relay_enabled": True})
    # 3.17.0: a plain message the dashboard shows as is, plus a stable code
    # (was the bare "credential store unavailable").
    unsaved = {"ok": False, "code": "credential_store_unavailable",
               "error": "The system credential store didn't save this. "
                        "Unlock it or allow access, then select Save again."}
    assert probe.status == 200 and probe.payload == unsaved
    assert not (folder / "settings.json").exists()
    monkeypatch.setattr(server, "_keyring", None)
    assert post_settings({"relay_token": TOKEN}).payload == unsaved
    assert TOKEN not in caplog.text


def test_saving_relay_settings_wakes_the_poller(settings_route, relay_state):
    relay_state["next_due"] = 10 ** 12
    relay_state["last_error"] = "old"
    post_settings({"relay_poll_minutes": 2})
    assert server._relay_wake.is_set() and relay_state["next_due"] == 0.0
    assert relay_state["last_error"] is None


# ---- a fake relay ----------------------------------------------------------------

class FakeRelay:
    def __init__(self):
        self.links: list[dict] = []
        self.requests: list[tuple[str, str, str | None]] = []
        self.list_status = 200
        self.delete_status = None
        self.redirect = False
        handler = self._handler()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05},
                                       daemon=True)
        self.thread.start()

    def add(self, url, note=None, n=None):
        n = len(self.links) if n is None else n
        link = {"id": f"{1800000000000 + n:013d}-{n:012x}", "url": url, "note": note,
                "created_at": "2026-10-30T09:00:00Z"}
        self.links.append(link)
        return link["id"]

    def _handler(self):
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status, payload, headers=None):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                relay.requests.append(("GET", self.path, self.headers.get("Authorization")))
                if relay.redirect:
                    return self._reply(302, {}, {"Location": "http://127.0.0.1:1/elsewhere"})
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._reply(401, {"ok": False})
                if relay.list_status != 200:
                    return self._reply(relay.list_status, {"ok": False})
                return self._reply(200, {"ok": True, "links": list(reversed(relay.links))})

            def do_DELETE(self):
                relay.requests.append(("DELETE", self.path, self.headers.get("Authorization")))
                if relay.delete_status:
                    return self._reply(relay.delete_status, {"ok": False})
                link_id = self.path.rsplit("/", 1)[-1]
                before = len(relay.links)
                relay.links[:] = [link for link in relay.links if link["id"] != link_id]
                return self._reply(200 if len(relay.links) < before else 404, {"ok": True})

        return Handler

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Tools:
    def __init__(self):
        self.calls = []
        self.raises: set[str] = set()
        self.results: dict[str, dict] = {}
        self.note_result: dict | Exception = {"ok": True}

    def call_tool(self, name, args):
        self.calls.append((name, args))
        if name == "uoink_note":
            if isinstance(self.note_result, Exception):
                raise self.note_result
            return self.note_result
        url = args.get("url") or args.get("feed_url")
        if url in self.raises:
            raise RuntimeError("tool exploded")
        return self.results.get(url, {"ok": True})

    def notes(self):
        return [args for name, args in self.calls if name == "uoink_note"]


@pytest.fixture
def poll_rig(monkeypatch, relay_state):
    relay = FakeRelay()
    tools = Tools()
    settings = {"relay_enabled": True, "relay_url": relay.base, "relay_poll_minutes": 1}
    token = {"value": TOKEN}
    monkeypatch.setattr(server, "_read_settings", lambda: server._normalize_settings(dict(settings)))
    monkeypatch.setattr(server, "_get_saved_relay_token", lambda: token["value"])
    monkeypatch.setattr(server, "_mcp_tools_module", lambda: tools)
    try:
        yield SimpleNamespace(relay=relay, tools=tools, settings=settings, token=token, state=relay_state)
    finally:
        relay.close()


# ---- the poller ---------------------------------------------------------------------

@pytest.fixture(params=[None, "light", "full"], ids=["new", "light", "full"])
def phone_video_args(poll_rig, request):
    # A phone save stays full even when agents use light saves. Upgraded
    # profiles with an explicit full default still send just the URL.
    if request.param is not None:
        poll_rig.settings["agent_default_detail"] = request.param
    return {"url": YOUTUBE} if request.param == "full" else {"url": YOUTUBE, "detail": "full"}


def test_routes_each_link_to_the_cli_tool_oldest_first_and_deletes_it(poll_rig, phone_video_args):
    first = poll_rig.relay.add(YOUTUBE)
    second = poll_rig.relay.add(PAGE)
    status = server._relay_poll_once()
    assert poll_rig.tools.calls == [("uoink_video", phone_video_args), ("uoink_page", {"url": PAGE})]
    assert poll_rig.relay.links == []
    assert poll_rig.relay.requests == [
        ("GET", "/v1/links", f"Bearer {TOKEN}"),
        ("DELETE", f"/v1/links/{first}", f"Bearer {TOKEN}"),
        ("DELETE", f"/v1/links/{second}", f"Bearer {TOKEN}")]
    assert status["picked_up_total"] == 2 and status["last_pending_count"] == 2
    assert status["last_error"] is None and status["last_ok_at"] and status["last_poll_at"]
    assert status["enabled"] is True and status["polling"] is False


def test_uses_the_shared_capture_map(poll_rig):
    import uoink_cli
    assert server._capture_tools() is uoink_cli.CAPTURE_TOOLS
    assert uoink_cli.CAPTURE_TOOLS["podcast_feed"] == ("add_podcast_feed", "feed_url")
    poll_rig.relay.add("https://example.com/feed.xml")
    server._relay_poll_once()
    assert poll_rig.tools.calls == [("add_podcast_feed", {"feed_url": "https://example.com/feed.xml"})]


def test_hn_comment_relay_preserves_the_selected_item(poll_rig):
    url = "https://news.ycombinator.com/item?id=903"
    poll_rig.relay.add(url + "&utm_source=phone")
    server._relay_poll_once()
    assert poll_rig.tools.calls == [("uoink_page", {"url": url})]
    assert poll_rig.relay.links == []


def test_a_failed_capture_becomes_a_note_then_leaves_the_relay(poll_rig):
    poll_rig.relay.add(PAGE, note="Read later")
    poll_rig.tools.results[PAGE] = {"ok": False, "error": "fetch failed for C:\\Users\\x\\file.txt"}
    status = server._relay_poll_once()
    assert poll_rig.relay.links == [] and status["picked_up_total"] == 1
    assert [name for name, _ in poll_rig.tools.calls] == ["uoink_page", "uoink_note"]
    note = poll_rig.tools.notes()[0]
    assert note["title"] == "From my phone (not captured)"
    lines = note["text"].split("\n\n")
    assert lines[:2] == ["Read later", PAGE]
    assert lines[2].startswith("Uoink couldn't capture this link: fetch failed")
    assert "C:\\Users" not in note["text"]   # the reason is sanitized
    assert "saved as a note" in status["last_capture_error"]


def test_a_page_blocked_by_the_allowlist_says_how_to_fix_it(poll_rig):
    blocked = "https://example.org/some-article"
    poll_rig.relay.add(blocked)
    poll_rig.tools.results[blocked] = {
        "ok": False, "code": "host_not_allowed",
        "error": "host 'example.org' is not in the allowlist. Add it via /extract/page/allowlist."}
    server._relay_poll_once()
    note = poll_rig.tools.notes()[0]
    assert note["text"] == (
        f"{blocked}\n\nUoink couldn't capture this link: example.org isn't in Sites Uoink works on. "
        "Allow the site in Settings > Capture > Sites Uoink works on, then Re-uoink.")
    assert poll_rig.relay.links == []


def test_a_raising_tool_keeps_the_link_once_then_saves_it_as_a_note(poll_rig, caplog):
    link_id = poll_rig.relay.add(YOUTUBE, note="the zoo one")
    poll_rig.tools.raises.add(YOUTUBE)
    server._relay_poll_once()
    assert [link["id"] for link in poll_rig.relay.links] == [link_id]
    assert server._relay_retries[link_id].attempts == 1 and poll_rig.tools.notes() == []
    server._relay_poll_once()
    assert poll_rig.relay.links == [] and server._relay_retries == {}
    assert [name for name, _ in poll_rig.tools.calls] == ["uoink_video", "uoink_video", "uoink_note"]
    note = poll_rig.tools.notes()[0]
    assert note["text"] == (f"the zoo one\n\n{YOUTUBE}\n\nUoink couldn't capture this link: "
                            "the capture failed 2 times (RuntimeError).")
    assert server._relay_state["picked_up_total"] == 0
    assert "failed 2 times" in caplog.text and YOUTUBE not in caplog.text


def test_unsupported_links_become_notes_without_a_capture(poll_rig, monkeypatch):
    poll_rig.relay.add("https://example.com/odd")
    monkeypatch.setattr(server, "_classify_capture_url", lambda url: {"ok": False, "source": "unsupported"})
    status = server._relay_poll_once()
    assert [name for name, _ in poll_rig.tools.calls] == ["uoink_note"]
    assert poll_rig.tools.notes()[0]["text"] == (
        "https://example.com/odd\n\nUoink couldn't capture this link: "
        "Uoink doesn't support this kind of link yet.")
    assert poll_rig.relay.links == [] and status["picked_up_total"] == 0


@pytest.mark.parametrize("failure", [{"ok": False, "error": "disk full"}, OSError("disk full"), None])
def test_a_fallback_note_that_fails_keeps_the_link_and_retries_only_the_note(poll_rig, failure):
    link_id = poll_rig.relay.add(PAGE)
    poll_rig.tools.results[PAGE] = {"ok": False, "code": "host_not_allowed", "error": "not allowed"}
    poll_rig.tools.note_result = failure
    status = server._relay_poll_once()
    assert [link["id"] for link in poll_rig.relay.links] == [link_id]
    assert server._relay_retries[link_id].stage == "fallback"
    assert "Uoink will try again" in status["last_capture_error"]
    poll_rig.tools.note_result = {"ok": True}
    server._relay_poll_once()
    assert poll_rig.relay.links == [] and server._relay_retries == {}
    # The capture ran once; the second check only saved the owed note.
    assert [name for name, _ in poll_rig.tools.calls] == ["uoink_page", "uoink_note", "uoink_note"]
    assert "isn't in Sites Uoink works on" in poll_rig.tools.notes()[-1]["text"]


def test_a_note_is_saved_after_a_successful_capture(poll_rig, phone_video_args):
    poll_rig.relay.add(YOUTUBE, note="Watch the opening")
    server._relay_poll_once()
    assert poll_rig.tools.calls == [
        ("uoink_video", phone_video_args),
        ("uoink_note", {"title": "From my phone", "author": "Phone inbox", "text": f"Watch the opening\n\n{YOUTUBE}"})]


def test_a_registry_rate_limit_leaves_the_link_for_the_next_check(poll_rig):
    poll_rig.relay.add(YOUTUBE)
    poll_rig.relay.add(PAGE)
    poll_rig.tools.results[YOUTUBE] = {"ok": False, "error": "rate limit exceeded: max 5/minute"}
    server._relay_poll_once()
    assert len(poll_rig.relay.links) == 2 and len(poll_rig.tools.calls) == 1
    poll_rig.tools.results.clear()
    server._relay_poll_once()
    assert poll_rig.relay.links == []


def test_a_failed_delete_is_retried_without_capturing_twice(poll_rig):
    link_id = poll_rig.relay.add(YOUTUBE)
    poll_rig.relay.delete_status = 500
    server._relay_poll_once()
    assert server._relay_retries[link_id].stage == "delete" and len(poll_rig.relay.links) == 1
    poll_rig.relay.delete_status = None
    server._relay_poll_once()
    assert poll_rig.relay.links == [] and server._relay_retries == {}
    assert len(poll_rig.tools.calls) == 1


def test_off_or_unconfigured_contacts_nothing(poll_rig):
    poll_rig.relay.add(YOUTUBE)
    for change in ({"relay_enabled": False}, {"relay_url": ""}):
        saved = dict(poll_rig.settings)
        poll_rig.settings.update(change)
        server._relay_poll_once()
        poll_rig.settings.clear()
        poll_rig.settings.update(saved)
    poll_rig.token["value"] = ""
    server._relay_poll_once()
    assert poll_rig.relay.requests == [] and poll_rig.tools.calls == []


@pytest.mark.parametrize("setup,expected", [
    (lambda rig: rig.token.update(value="wrong-token-" + "w" * 30), "didn't accept the pull token"),
    (lambda rig: setattr(rig.relay, "list_status", 403), "push token"),
    (lambda rig: setattr(rig.relay, "list_status", 404), "no relay at this address"),
    (lambda rig: setattr(rig.relay, "list_status", 503), "storage isn't answering"),
    (lambda rig: setattr(rig.relay, "redirect", True), "redirects"),
])
def test_relay_errors_are_plain_and_never_hold_the_token(poll_rig, setup, expected, caplog):
    setup(poll_rig)
    status = server._relay_poll_once()
    assert expected in status["last_error"]
    assert TOKEN not in json.dumps(status) and TOKEN not in caplog.text
    assert poll_rig.tools.calls == []
    # A redirect is never followed with the token.
    assert all(path != "/elsewhere" for _, path, _ in poll_rig.relay.requests)


def test_an_unreachable_relay_is_reported(poll_rig):
    poll_rig.relay.close()
    status = server._relay_poll_once()
    assert status["last_error"] == "Couldn't reach the relay. Check the address and your connection."
    assert status["last_ok_at"] is None and status["polling"] is False


def test_the_real_relay_app_round_trip(poll_rig, monkeypatch):
    """The poller against relay/app.py itself, not only the fake."""
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "uoink_relay_app_for_inbox", Path(__file__).resolve().parents[1] / "relay" / "app.py")
    app = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, app)  # dataclasses resolve annotations here
    spec.loader.exec_module(app)
    push = "push-token-for-desktop-tests-" + "p" * 20
    config = app.Config(push_token=push, pull_token=TOKEN, store=app.MemoryStore())
    httpd = app.make_server(config, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        httpd.inbox.add(YOUTUBE, "From the bus")
        poll_rig.settings["relay_url"] = f"http://127.0.0.1:{httpd.server_address[1]}/"
        status = server._relay_poll_once()
        assert status["picked_up_total"] == 1 and httpd.inbox.list() == []
        assert poll_rig.tools.calls[-1] == ("uoink_note", {"title": "From my phone", "author": "Phone inbox",
                                                          "text": f"From the bus\n\n{YOUTUBE}"})
    finally:
        httpd.shutdown()
        httpd.server_close()


# ---- the thread, status and check routes ---------------------------------------------

def test_status_and_check_routes_are_token_gated(settings_route):
    for method, path in (("GET", "/relay/status"), ("POST", "/relay/check")):
        probe = Probe(path, method=method, headers={"X-Uoink-Token": "wrong"})
        getattr(probe, f"do_{method}")()
        assert probe.status == 403


def test_status_route_reports_without_the_token(settings_route):
    post_settings({"relay_token": TOKEN, "relay_url": "https://r.example", "relay_enabled": True})
    probe = Probe("/relay/status", method="GET")
    probe.do_GET()
    assert probe.status == 200
    assert set(probe.payload) == {"ok", "enabled", "configured", "last_poll_at", "last_ok_at",
                                  "last_error", "last_capture_error", "picked_up_total", "last_pickup_at",
                                  "last_pending_count", "polling"}
    assert probe.payload["enabled"] is True and probe.payload["configured"] is True
    assert TOKEN not in json.dumps(probe.payload)


def test_check_when_off_returns_at_once(settings_route):
    probe = Probe("/relay/check")
    probe.do_POST()
    assert probe.status == 200 and probe.payload["enabled"] is False
    assert not server._relay_wake.is_set()


def test_check_now_wakes_the_thread_and_it_stops_promptly(poll_rig, monkeypatch):
    poll_rig.relay.add(PAGE)
    poll_rig.state["next_due"] = 10 ** 12   # not due: only the wake can poll
    thread = server._start_relay_inbox_thread()
    try:
        assert thread.name == "relay-inbox" and thread.daemon
        status = server._relay_request_check(wait=5)
        assert status["picked_up_total"] == 1 and poll_rig.relay.links == []
    finally:
        server._stop_relay_inbox_thread()
        thread.join(5)
    assert not thread.is_alive()


def test_tick_respects_the_interval(poll_rig):
    server._relay_tick()
    assert len(poll_rig.relay.requests) == 1
    server._relay_tick()
    assert len(poll_rig.relay.requests) == 1   # not due for another minute
    server._relay_tick(force=True)
    assert len(poll_rig.relay.requests) == 2


def test_poll_logs_hold_no_token_url_or_note(poll_rig, caplog):
    caplog.set_level(logging.INFO, logger="uoink")
    poll_rig.relay.add(YOUTUBE, note="private words")
    poll_rig.relay.add(PAGE)
    poll_rig.tools.raises.add(PAGE)
    server._relay_poll_once()
    poll_rig.token["value"] = "wrong-token-" + "w" * 30
    server._relay_poll_once()
    for secret in (TOKEN, "wrong-token-", YOUTUBE, "jNQXAC9IVRw", PAGE, "private words", poll_rig.relay.base):
        assert secret not in caplog.text
    assert "relay: checked 2 link(s)" in caplog.text


def test_poll_inspects_at_most_one_hundred_links(poll_rig, monkeypatch):
    links = [{"id": f"1800000000000-{n:012x}"} for n in range(101)]
    monkeypatch.setattr(server, "_relay_http", lambda *a: (200, {"ok": True, "links": links}))
    seen = []
    monkeypatch.setattr(server, "_relay_handle_link", lambda link, *a: seen.append(link) or "skipped")
    server._relay_poll_once()
    assert seen == links[:100]


def test_a_phone_link_is_asked_for_but_not_right_now(poll_rig, monkeypatch):
    from index import explicit_save, save_is_direct
    poll_rig.relay.add(PAGE)
    marks = []

    def handle(*args):
        with explicit_save():  # Every save tool sets its own mark.
            marks.append(save_is_direct())
        return "skipped"
    monkeypatch.setattr(server, "_relay_handle_link", handle)
    server._relay_poll_once()
    assert marks == [False] and save_is_direct() is None


@pytest.mark.parametrize("captured", [True, False])
def test_note_rate_limit_pauses_poll_and_retries_only_the_note(poll_rig, captured):
    first = poll_rig.relay.add(PAGE, "Read later")
    second = poll_rig.relay.add(YOUTUBE)
    poll_rig.tools.results[PAGE] = {"ok": captured}
    poll_rig.tools.note_result = {"ok": False, "error": "rate limit exceeded: max 30/minute"}
    server._relay_poll_once()
    assert [name for name, _ in poll_rig.tools.calls] == ["uoink_page", "uoink_note"]
    assert [link["id"] for link in poll_rig.relay.links] == [first, second]
    poll_rig.tools.note_result = {"ok": True}
    server._relay_poll_once()
    assert [name for name, _ in poll_rig.tools.calls[2:]] == ["uoink_note", "uoink_video"]
    assert not poll_rig.relay.links


def test_delete_rate_limit_defers_the_rest_of_the_batch(poll_rig):
    poll_rig.relay.add(PAGE)
    poll_rig.relay.add(YOUTUBE)
    poll_rig.relay.delete_status = 429
    server._relay_poll_once()
    assert [name for name, _ in poll_rig.tools.calls] == ["uoink_page"]
    poll_rig.relay.delete_status = None
    server._relay_poll_once()
    assert [name for name, _ in poll_rig.tools.calls] == ["uoink_page", "uoink_video"]
    assert not poll_rig.relay.links


@pytest.mark.parametrize("stage", ["raises", "fallback", "delete"])
@pytest.mark.parametrize("limit", ["age", "count"])
def test_old_retry_state_expires_and_evicts_oldest(poll_rig, monkeypatch, stage, limit):
    monkeypatch.setattr(server, "RELAY_RETRY_LIMIT", 2, raising=False)
    if stage == "raises":
        poll_rig.tools.raises.add(PAGE)
    if stage == "fallback":
        poll_rig.tools.results[PAGE] = {"ok": False}
        poll_rig.tools.note_result = {"ok": False}
    poll_rig.relay.delete_status = 503
    for n in range(3 if limit == "count" else 1):
        poll_rig.relay.add(PAGE, n=n)
    server._relay_poll_once()
    if limit == "age":
        monkeypatch.setattr(server, "RELAY_DONE_TTL_SEC", 0)
    poll_rig.relay.links[:] = poll_rig.relay.links[:1]
    poll_rig.tools.calls.clear()
    server._relay_poll_once()
    assert [name for name, _ in poll_rig.tools.calls] == (
        ["uoink_page", "uoink_note"] if stage == "fallback" else ["uoink_page"])


def test_oversize_relay_response_is_refused_before_json_decode(monkeypatch):
    from unittest.mock import Mock
    cap = 1024 * 1024
    body = b'{"ok": true}'.ljust(cap + 1)
    response = io.BytesIO(body)
    response.status = 200
    read = Mock(wraps=response.read)
    monkeypatch.setattr(response, "read", read)
    opener = Mock()
    opener.open.return_value = response
    monkeypatch.setattr(server.urllib.request, "build_opener", lambda *a: opener)
    with pytest.raises(server._RelayError, match="too large"):
        server._relay_http("GET", "https://relay.example.test/v1/links", TOKEN)
    read.assert_called_once_with(cap + 1)
    assert response.closed


def test_both_phone_note_paths_record_the_inbox_as_author(poll_rig):
    poll_rig.relay.add(PAGE, "Read later")
    poll_rig.relay.add(YOUTUBE)
    poll_rig.tools.results[YOUTUBE] = {"ok": False}
    server._relay_poll_once()
    assert [note.get("author") for note in poll_rig.tools.notes()] == ["Phone inbox", "Phone inbox"]
