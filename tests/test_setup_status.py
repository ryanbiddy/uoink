"""Onboarding observations use the real HTTP/stdio entry points and disposable profiles."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import threading
import time
from unittest.mock import Mock

import pytest

import server
import uoink_setup_status as setup
from tests.mcp_wire import HttpClient, StdioClient, initialize_request
from tests.mcp_wire_fixtures import seed_library


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    for key in ("HOME", "USERPROFILE", "APPDATA"):
        monkeypatch.setenv(key, str(tmp_path / "user"))
    return tmp_path


def request(client, path, headers=None, method="GET"):
    conn = http.client.HTTPConnection("127.0.0.1", client.port, timeout=10)
    try:
        conn.request(method, path, headers=headers or {})
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def snapshot(client):
    code, body = request(client, "/setup/status", {"X-Uoink-Token": client.TOKEN})
    assert code == 200
    return body


def wait_for(client, condition):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        data = snapshot(client)
        if condition(data):
            return data
        time.sleep(.025)
    pytest.fail("No matching setup receipt within five seconds")


def test_status_gates_shape_and_origin_evidence(home):
    with HttpClient(home) as client:
        assert request(client, "/setup/options")[0] == 403
        options = request(client, "/setup/options", {"X-Uoink-Token": client.TOKEN})[1]
        assert "claude mcp add" in options["claude_command"]
        assert "manifest_exists" in options["extension"]
        assert request(client, "/setup/status")[0] == 403
        assert request(client, "/setup/status", {"X-Uoink-Token": "invalid"})[0] == 403
        initial = snapshot(client)
        detected = request(client, "/agents/detect", {"X-Uoink-Token": client.TOKEN})[1]
        assert initial == {"extension": {"seen": False, "last_seen_at": None},
                           "saves": {"count": 0, "latest": None},
                           "ai": {"seen": [], "detected": detected}}
        assert "claude-code" in {c["name"] for c in detected["agents"]}
        auth = {"X-Uoink-Client": "uoink-extension"}
        for page in ("splash", "dashboard"):
            assert request(client, "/token", {**auth, "Sec-Fetch-Site": "same-origin",
                           "Referer": f"http://127.0.0.1:{client.port}/{page}"})[0] == 200
        assert request(client, "/token", {**auth, "Origin": "chrome-extension://unknown"}, "POST")[0] == 403
        origin = "chrome-extension://" + server.PINNED_EXTENSION_ID
        assert request(client, "/token", {"Origin": origin}, "POST")[0] == 403
        assert not snapshot(client)["extension"]["seen"]
        assert client.post({"action":"extension"}, path="/setup/progress")[0] == 409
        real_button = {"X-Yoink-Client": "yoink-extension", "Origin": origin}
        assert request(client, "/token", real_button, "POST")[0] == 200
        assert wait_for(client, lambda s: s["extension"]["seen"])["extension"]["last_seen_at"] > 0
        assert client.post({"action":"extension"}, path="/setup/progress")[0] == 200
        assert client.post({"action":"finish"}, path="/setup/progress")[0] == 409
        profile = home / "profile"
        assert (profile / ".extension-loaded").is_file()
        assert not (profile / setup.COMPLETE).exists()
        assert client.post({"action":"hide"}, path="/setup/progress")[0] == 200
        assert (profile / setup.COMPLETE).exists()
        stored = json.loads((profile / setup.FILENAME).read_text())
        assert set(stored["extension"]) == {"last_seen_at", "browser_family"}
        assert stored["extension"]["browser_family"] == "Chromium"


def test_http_and_stdio_share_receipts_with_indexed_latest_save(home):
    seed_library(home)
    with HttpClient(home) as http, StdioClient.launch(home) as stdio:
        data = snapshot(http)
        assert data["saves"]["count"] == 1
        assert set(data["saves"]["latest"]) == {"id", "title", "source_kind", "transcript"}
        assert data["saves"]["latest"]["id"] == "m2-wire"
        assert data["saves"]["latest"]["title"] == "M2 wire fixture"
        assert data["saves"]["latest"]["source_kind"]
        init = initialize_request("2025-11-25")
        init["params"]["clientInfo"]["name"] = "Cursor"
        stdio.send(init)
        init["params"]["clientInfo"]["name"] = "fixture <client>\n" + "x" * 200
        code, reply = http.post(init)
        assert code == 200 and "result" in reply
        assert "result" in stdio.receive()
        clients = wait_for(http, lambda s: len(s["ai"]["seen"]) == 2)["ai"]["seen"]
        assert any(c["name"] == "Cursor" and c["label"] == "Cursor" for c in clients)
        other = next(c for c in clients if c["name"] != "Cursor")
        assert other["name"].startswith("fixture client ") and len(other["name"]) <= 64
        assert all(set(c) == {"name", "label", "last_seen_at"} for c in clients)
        assert setup.evidence(home / "out") == ({"seen": False, "last_seen_at": None}, [])
        assert setup.evidence(home / "app") == ({"seen": False, "last_seen_at": None}, [])
        init["params"]["clientInfo"]["name"] = "uoink-doctor"
        assert "result" in http.post(init)[1]
    assert len(setup.evidence(home / "profile")[1]) == 2


def test_stdio_refused_handshake_is_not_a_connection(home):
    init = initialize_request("2025-11-25")
    init["params"]["clientInfo"] = {"name": "Incomplete client"}  # version required by the SDK
    with StdioClient.launch(home) as client:
        client.send(init)
        assert "error" in client.receive()
    assert not (home / "profile" / setup.FILENAME).exists()


def test_write_failure_keeps_both_transports_working(home):
    root = home / "profile"
    (root / setup.FILENAME).mkdir(parents=True)
    with HttpClient(home) as http, StdioClient.launch(home) as stdio:
        init = initialize_request("2025-11-25")
        stdio.send(init)
        assert "result" in stdio.receive()
        assert "result" in http.post(init)[1]
        assert "result" in http.post({"id": 2, "jsonrpc": "2.0", "method": "ping"})[1]
        assert snapshot(http)["ai"]["seen"] == []


def test_worker_throttles_persisted_observations_per_client_and_resets(tmp_path):
    path = tmp_path / setup.FILENAME
    write = Mock(wraps=server._atomic_write_text)
    for name, now in [("Cursor", 100), ("Cursor", 159), ("Cline", 159), ("Cursor", 160)]:
        setup._remember(path, "client", name, now, server._settings_file_lock, write)
    assert write.call_count == 3
    assert {c["name"]: c["last_seen_at"] for c in setup.evidence(tmp_path)[1]} == {"Cursor":160,"Cline":159}
    (tmp_path / setup.COMPLETE).touch()
    (tmp_path / ".extension-loaded").touch()
    setup.reset(tmp_path)
    assert not list(tmp_path.iterdir())
    assert setup.evidence(tmp_path) == ({"seen": False, "last_seen_at": None}, [])


def test_slow_disk_does_not_hold_initialize(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def slow_write(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        raise OSError("read-only fixture")
    monkeypatch.setattr(server, "_settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(server, "_atomic_write_text", slow_write)
    handler = object.__new__(server.Handler)
    handler._send_mcp_result = lambda _, result: result
    with ThreadPoolExecutor(max_workers=1) as caller:
        reply = caller.submit(handler._handle_mcp_post, "/mcp/v1", initialize_request("2025-11-25"))
        try:
            assert entered.wait(2)
            assert reply.result(timeout=1)["protocolVersion"] == "2025-11-25"
        finally:
            release.set()
    assert setup.flush(timeout=4)
    assert not (tmp_path / setup.FILENAME).exists()


def test_count_refreshes_after_an_external_index_write(tmp_path):
    import index
    seed_library(tmp_path)
    db = tmp_path / "profile/index.db"
    with index.Index.open(db) as reader, index.Index.open(db) as writer:
        assert reader.setup_saves()["count"] == 1
        writer.soft_delete_yoink("m2-wire")
        assert reader.setup_saves() == {"count": 0, "latest": None}


def test_open_store_uses_supported_browser_even_when_it_is_not_default(monkeypatch):
    import uoink_splash as splash
    open_default = Mock(return_value=True)
    open_app = Mock()
    monkeypatch.setattr(splash.webbrowser, "open", open_default)
    monkeypatch.setattr(splash.subprocess, "Popen", open_app)
    browser = {"id": "brave", "url": "brave://extensions/", "executable": "fixture-brave", "is_default": False}
    monkeypatch.setattr(splash, "_preferred_browser", lambda: browser)
    url = "https://example.test/store"
    assert splash._open_extensions_page("brave", store_url=url)
    assert open_app.call_args.args[0] == ["fixture-brave", url]
    open_default.assert_not_called()
    browser["executable"] = ""
    assert not splash._open_extensions_page("brave", store_url=url)
    open_default.assert_not_called()
    browser["is_default"] = True
    assert splash._open_extensions_page("brave", store_url=url)
    open_default.assert_called_once_with(url)


def test_claude_code_connect_uses_the_same_recipe_as_the_copy_button(home, monkeypatch):
    import uoink_connect as connect
    from agent_config_writer import ConfigError
    run = Mock(return_value=0)
    monkeypatch.setattr(connect, "_run_add", run)
    result = server._connect_ai_client("claude-code")
    assert result["client"] == "claude-code"
    args = run.call_args.args[0]
    expected = connect.server_entry("claude-code", server.HERE, connect.python_command(server.HERE),
                                    server._install_isolation.child_argv())
    assert args == connect.claude_add_argv(expected)
    assert run.call_args.kwargs == {"yes": True, "background": True}
    run.return_value = 1
    with pytest.raises(ConfigError, match="Copy the command"):
        server._connect_ai_client("claude-code")


def test_broken_stdio_output_does_not_certify_a_client(monkeypatch):
    import anyio
    from mcp import types
    from mcp.shared.message import SessionMessage
    import uoink_mcp as mcp

    recorded = Mock()
    monkeypatch.setattr(server, "_record_setup_seen", recorded)
    class ClosedOutput:
        async def write(self, frame):
            raise BrokenPipeError("client disconnected before reading initialize")

    async def disconnect():
        requests = mcp._stdio_requests.set({})
        connection = mcp._stdio_usage_connection.set({})
        try:
            mcp._begin_inbound_transport_scope(types.JSONRPCRequest(**initialize_request("2025-11-25")))
            result = types.JSONRPCResponse(jsonrpc="2.0", id=1, result={"protocolVersion": "2025-11-25"})
            with pytest.raises(BrokenPipeError):
                await mcp._deliver_bounded_outbound(SessionMessage(result), ClosedOutput())
            recorded.assert_not_called()
        finally:
            mcp._stdio_usage_connection.reset(connection)
            mcp._release_stdio_requests()
            mcp._stdio_requests.reset(requests)
    anyio.run(disconnect)
