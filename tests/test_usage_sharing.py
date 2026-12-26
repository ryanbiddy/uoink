"""Usage sharing contracts. Every send is mocked; real stdio uses temp files."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import uuid
from unittest.mock import Mock, patch

import pytest

import index
import server
import uoink_install_isolation as isolation
import uoink_mcp_tools as tools
import uoink_usage as usage

_REAL_POST = usage._post


@pytest.fixture
def store(tmp_path, monkeypatch):
    usage._queue.join()
    monkeypatch.setattr(usage, "_root", lambda: tmp_path)
    monkeypatch.setattr(usage, "_version", "3.10.0")
    monkeypatch.setattr(usage, "_kind", "source")
    monkeypatch.delenv("UOINK_USAGE_SHARING", raising=False)
    monkeypatch.delenv("UOINK_USAGE_ENDPOINT", raising=False)
    for key in list(os.environ):
        if key.startswith("UOINK_ISOLATED_"):
            monkeypatch.delenv(key)
    monkeypatch.setattr(isolation, "_CURRENT", None)
    monkeypatch.setattr(server, "_ISOLATION", None)
    monkeypatch.setattr(usage, "_post", Mock(side_effect=AssertionError("No real usage send")))
    yield tmp_path
    usage._queue.join()


def enabled():
    usage.set_enabled(True)
    return usage.disclosure()["next_payload"]


def age():
    now = time.time()
    with usage._transaction() as state:
        state["since"] = now - usage.DAY
        state["last_attempt"] = 0
    return now


def test_default_off_creates_no_file(store):
    assert server._default_settings()["usage_sharing"] is False
    usage.count("searches")
    usage._queue.join()
    assert not usage._path().exists()
    assert usage.disclosure()["sample"] is True
    assert usage.disclosure()["next_payload"]["transports"] == {"stdio": 0, "http": 0}
    assert not usage.send_due()
    usage._post.assert_not_called()


def test_id_only_on_opt_in_and_deleted_on_opt_out(store):
    first = enabled()["install_id"]
    assert uuid.UUID(first).version == 4
    usage.count("searches")
    usage._queue.join()
    usage.set_enabled(False)
    assert usage.disclosure()["sample"] is True
    assert usage.disclosure()["sent"] == []
    assert first.encode() not in usage._path().read_bytes()
    assert enabled()["install_id"] != first


def test_env_zero_forces_off_even_with_saved_true(store, monkeypatch):
    identity = enabled()["install_id"]
    usage.count("searches")
    usage._queue.join()
    before = usage._read_state()
    monkeypatch.setenv("UOINK_USAGE_SHARING", "0")
    assert server._normalize_settings({"usage_sharing": True})["usage_sharing"] is False
    usage.set_enabled(True)
    usage.count("searches")
    assert usage.disclosure()["sample"] is True
    assert not usage.send_due()
    assert usage._read_state() == before
    usage._post.assert_not_called()
    monkeypatch.delenv("UOINK_USAGE_SHARING")
    assert usage.disclosure()["next_payload"]["install_id"] == identity
    assert usage.disclosure()["next_payload"]["searches"] == 1


def test_schema_and_fuzzed_content_never_enter_counts(store):
    enabled()
    secret = "PRIVATE_title https://secret.example/path?query=private C:/Users/alice/secret.txt"
    @usage.capture("page")
    def capture(result):
        return result
    for i in range(60):
        capture({"ok": i % 2 == 0, "url": secret, "title": secret, "path": secret,
                 "query": secret, "username": secret, "ip": "192.0.2.42", "content": secret})
        usage.count("mcp_clients", secret + str(i))
        usage.mcp_call(secret, "http")
    usage.mcp_call("search_library", "stdio")
    usage.count("mcp_clients", "Claude Code")
    usage.count("searches")
    usage._queue.join()
    p = usage.disclosure()["next_payload"]
    assert set(p) == {"schema", "install_id", "report_id", "version", "os", "os_major", "arch",
                      "install_kind", "period_hours", "mcp_clients", "transports", "tools", "captures", "searches", "milestones"}
    assert p["schema"] == 1 and p["os"] in ("windows", "macos", "linux")
    assert p["captures"] == {"page": {"ok": 30, "failed": 30}}
    assert p["mcp_clients"] == {"other": 60, "claude-code": 1}
    assert p["tools"] == {"search_library": 1} and p["transports"] == {"stdio": 1, "http": 0}
    assert p["searches"] == 1
    encoded = usage._encode(p)
    for word in ("PRIVATE", "secret", "https:", "C:/", "alice", "192.0.2.42", "query"):
        assert word.encode() not in encoded
        assert word.encode() not in usage._path().read_bytes()


def test_payload_caps_keys_counts_and_actual_wire_bytes(store):
    enabled()
    with usage._transaction() as state:
        state["counts"] = {"tools": {name: usage.MAX_COUNT * 9 for name in tools.TOOL_REGISTRY},
                           "mcp_clients": {"other": usage.MAX_COUNT},
                           "captures": {s + ":" + o: usage.MAX_COUNT for s in usage.SOURCES for o in ("ok", "failed")}}
    p = usage.disclosure()["next_payload"]
    assert len(p["tools"]) <= usage.MAX_TOOL_KEYS
    assert all(n == usage.MAX_COUNT for n in p["tools"].values())
    assert len(usage._encode(p)) < 4096


@pytest.mark.parametrize("override", [None, "", usage.USAGE_ENDPOINT, "http://example.invalid/ping"])
def test_tests_cannot_call_sender_without_explicit_safe_override(store, monkeypatch, override):
    enabled()
    now = age()
    if override is not None:
        monkeypatch.setenv("UOINK_USAGE_ENDPOINT", override)
    assert not usage.send_due(now)
    usage._post.assert_not_called()


def test_daily_gate_stable_retry_and_history(store, monkeypatch):
    enabled()
    usage.count("searches")
    usage._queue.join()
    now = age()
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    sender = Mock(side_effect=[None, None, 204] + [204] * 11)
    monkeypatch.setattr(usage, "_post", sender)
    assert not usage.send_due(now)
    first = sender.call_args.args[1]
    usage.count("searches")
    usage._queue.join()
    assert not usage.send_due(now + usage.DAY - 1)
    assert sender.call_count == 1
    assert usage.disclosure()["next_payload"] == first
    assert not usage.send_due(now + usage.DAY)
    assert sender.call_args.args[1] == first
    assert usage.send_due(now + 2 * usage.DAY)
    assert sender.call_args.args[1] == first
    assert usage.disclosure()["next_payload"]["searches"] == 1
    assert usage.disclosure()["next_payload"]["report_id"] != first["report_id"]
    assert usage.disclosure()["sent"][0]["payload"] == sender.call_args.args[1]
    for day in range(3, 14):
        assert usage.send_due(now + day * usage.DAY)
    history = usage.disclosure()["sent"]
    assert len(history) == 10 and all(row["date"].endswith("Z") for row in history)
    assert not usage.send_due(now + 13 * usage.DAY + 1)


def test_opt_out_and_restart_do_not_bypass_daily_gate(store, monkeypatch):
    enabled()
    now = age()
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    monkeypatch.setattr(usage, "_post", Mock(return_value=204))
    assert usage.send_due(now)
    usage.set_enabled(False)
    enabled()
    assert not usage.send_due(now + 1)
    assert usage._post.call_count == 1


def test_first_send_waits_24_hours_after_consent(store, monkeypatch):
    enabled()
    with usage._transaction() as state:
        since = state["since"]
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    monkeypatch.setattr(usage, "_post", Mock(return_value=204))
    assert not usage.send_due(since + usage.DAY - 1)
    usage._post.assert_not_called()
    assert usage.send_due(since + usage.DAY)


def test_post_has_socket_timeout_and_no_redirects(store, monkeypatch):
    payload = enabled()
    response = Mock(status=204)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    opener = Mock()
    opener.open.return_value = response
    build = Mock(return_value=opener)
    monkeypatch.setattr(usage.urllib.request, "build_opener", build)
    assert _REAL_POST("https://usage-test.invalid/v1/ping", payload) == 204
    request = opener.open.call_args.args[0]
    assert opener.open.call_args.kwargs == {"timeout": usage.SEND_DEADLINE}
    assert request.method == "POST" and request.data == usage._encode(payload)
    assert isinstance(build.call_args.args[0], usage._NoRedirect)
    assert build.call_args.args[0].redirect_request(None, None, 302, None, None, "https://other.invalid") is None


@pytest.mark.parametrize("mode", ["environment", "empty_environment", "binding", "server_binding"])
def test_isolation_never_sends(store, monkeypatch, mode):
    enabled()
    now = age()
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    if mode == "binding":
        monkeypatch.setattr(isolation, "_CURRENT", isolation.IsolationBinding(store, 5187))
    elif mode == "server_binding":
        monkeypatch.setattr(server, "_ISOLATION", isolation.IsolationBinding(store, 5187))
    else:
        monkeypatch.setenv("UOINK_ISOLATED_ANYTHING", "" if mode == "empty_environment" else "1")
    assert not usage.send_due(now)
    usage._post.assert_not_called()


def test_nested_capture_counts_once_and_errors_are_failed(store):
    enabled()
    @usage.capture("page")
    def inner():
        raise ValueError("private title")
    @usage.capture("x")
    def outer():
        return inner()
    with pytest.raises(ValueError):
        outer()
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["captures"] == {"x": {"ok": 0, "failed": 1}}


def test_queued_live_stream_is_not_a_finished_capture(store):
    enabled()
    @usage.capture("youtube")
    def live():
        return {"ok": True, "queued": True}
    live()
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["captures"] == {}


def test_http_video_metadata_failure_is_counted(store, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    enabled()
    monkeypatch.setattr(server, "DESKTOP_ROOT", store)
    monkeypatch.setattr(server, "_manual_extraction_ownership", lambda url: nullcontext(
        SimpleNamespace(ok=True, conflict=None, completed_while_waiting=False)))
    monkeypatch.setattr(server, "_fetch_metadata", Mock(side_effect=ValueError("private title")))
    monkeypatch.setattr(server, "_record_single_extract_job", lambda *a, **k: {})
    monkeypatch.setattr(server._platform, "capability_refusal", lambda *args: None)
    handler = object.__new__(server.Handler)
    handler._send_json = lambda status, payload: payload
    handler._handle_extract({"url": "https://www.youtube.com/watch?v=abcdefghijk", "interval": 30})
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["captures"] == {"youtube": {"ok": 0, "failed": 1}}


def test_slow_counter_writer_never_blocks_caller(store, monkeypatch):
    enabled()
    entered, release = threading.Event(), threading.Event()
    def blocked(*args):
        entered.set()
        release.wait(5)
        raise OSError("disk error")
    monkeypatch.setattr(usage, "_record", blocked)
    try:
        usage.count("searches")
        assert entered.wait(2)
        done = threading.Event()
        threading.Thread(target=lambda: (usage.mcp_call("search_library", "stdio"), done.set()), daemon=True).start()
        assert done.wait(1)
    finally:
        release.set()
        usage._queue.join()


def test_stale_queued_event_does_not_cross_consent_periods(store):
    enabled()
    before = time.time()
    usage.set_enabled(False)
    enabled()
    usage._record(usage._path(), "searches", "count", "ok", before)
    assert usage.disclosure()["next_payload"]["searches"] == 0


def open_failure(kind):
    if kind == "permission":
        return PermissionError("sharing violation")
    error = usage.sqlite3.OperationalError("unable to open database file")
    error.sqlite_errorcode = usage.sqlite3.SQLITE_CANTOPEN
    return error


@pytest.mark.parametrize("kind", ["permission", "sqlite"])
@pytest.mark.parametrize("operation", ["record", "disclosure"])
def test_transient_database_open_failure_preserves_counts(store, monkeypatch, kind, operation):
    enabled()
    usage.count("searches")
    usage._queue.join()
    connect = usage.sqlite3.connect
    attempts = []

    def open_once_denied(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise open_failure(kind)
        return connect(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(usage.sqlite3, "connect", open_once_denied)
        if operation == "record":
            for _ in range(20):
                usage.count("searches")
            usage._queue.join()
        else:
            assert usage.disclosure()["next_payload"]["searches"] == 1
    assert usage.disclosure()["next_payload"]["searches"] == (21 if operation == "record" else 1)
    assert len(attempts) == (21 if operation == "record" else 2)
    usage._post.assert_not_called()


@pytest.mark.parametrize("kind", ["permission", "sqlite"])
def test_persistent_open_failure_is_bounded_and_does_not_escape_count(store, monkeypatch, kind):
    enabled()
    sleep = Mock()
    connect = Mock(side_effect=open_failure(kind))
    with monkeypatch.context() as patch:
        patch.setattr(usage.sqlite3, "connect", connect)
        patch.setattr(usage, "time", SimpleNamespace(time=time.time, sleep=sleep))
        usage.count("searches")
        usage._queue.join()
    assert 1 < connect.call_count <= 4
    assert sum(call.args[0] for call in sleep.call_args_list) <= 0.35 + 1e-9
    usage.count("searches")
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["searches"] == 1
    usage._post.assert_not_called()


def test_queue_join_waits_for_sqlite_lock_and_committed_count(store, monkeypatch):
    enabled()
    entered, joined = threading.Event(), threading.Event()
    connect = usage.sqlite3.connect

    def observed_connect(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.set_trace_callback(lambda sql: entered.set() if sql == "BEGIN IMMEDIATE" else None)
        return conn

    blocker = connect(usage._path())
    blocker.execute("BEGIN IMMEDIATE")
    waiter = threading.Thread(target=lambda: (usage._queue.join(), joined.set()), daemon=True)
    try:
        monkeypatch.setattr(usage.sqlite3, "connect", observed_connect)
        usage.count("searches")
        assert entered.wait(2)
        waiter.start()
        assert not joined.wait(0.05)
    finally:
        blocker.rollback()
        blocker.close()
        if waiter.ident is not None:
            waiter.join(10)
    assert joined.is_set()
    assert usage.disclosure()["next_payload"]["searches"] == 1


@pytest.mark.parametrize("modern", [False, True], ids=["legacy", "modern"])
@pytest.mark.parametrize("client_name,bucket", [("private client name", "other"), ("claude-code", "claude-code")])
def test_stdio_wire_path_records_to_shared_file(store, monkeypatch, modern, client_name, bucket):
    from mcp import types
    from tests.mcp_wire import StdioClient, isolated_env, ROOT
    from tests.test_mcp_wire import modern_params
    env = isolated_env(store)
    profile = Path(env["UOINK_ISOLATED_PROFILE"])
    monkeypatch.setattr(usage, "_root", lambda: profile)
    enabled()
    client = StdioClient([sys.executable, str(ROOT / "uoink_mcp.py")], ROOT, env)
    try:
        info = {"name": client_name, "version": "private"}
        if modern:
            params = modern_params()
            params["_meta"][types.CLIENT_INFO_META_KEY] = info
            # The 2026-07-28 era opens with server/discover; ping is a legacy-only method.
            assert "result" in client.request(1, "server/discover", params)
        else:
            assert "result" in client.request(1, "initialize", {
                "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": info})
            client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        for ident in (2, 3):
            params = {"name": "search_uoinks", "arguments": {"query": ""}}
            if modern:
                params = modern_params(params)
                # Later per-request identity must not count a second client.
                params["_meta"][types.CLIENT_INFO_META_KEY] = {"name": "cursor", "version": "1"}
            assert "result" in client.request(ident, "tools/call", params)
        deadline = time.monotonic() + 10  # the stdio child flushes counts asynchronously; slow runners need headroom
        while time.monotonic() < deadline:
            p = usage.disclosure()["next_payload"]
            # Tool and transport counts are separate queue entries.
            if (p and p["tools"].get("search_uoinks") == 2 and p["mcp_clients"].get(bucket)
                    and p["transports"].get("stdio") == 2):
                break
            time.sleep(0.02)
        assert p["tools"] == {"search_uoinks": 2}
        assert p["mcp_clients"] == {bucket: 1}
        assert p["transports"] == {"stdio": 2, "http": 0}
    finally:
        client.close()


@pytest.mark.parametrize("modern", [False, True])
@pytest.mark.parametrize("bounded", [False, True], ids=["sdk-stream", "bounded-stream"])
def test_stdio_usage_failures_preserve_responses_and_connection_counts(monkeypatch, modern, bounded):
    import anyio
    from mcp.shared.message import SessionMessage
    import uoink_mcp as u
    from tests.mcp_wire import initialize_request, rpc
    from tests.test_mcp_wire import modern_params
    from tests.test_phase5_az5h import _Input

    clients, calls = [], []
    broken = False

    def count(group, name="count", outcome="ok"):
        if group != "mcp_clients":
            return
        clients.append((group, name))
        if broken:
            raise OSError("synthetic usage failure")

    def call(name, transport):
        calls.append((name, transport))
        if broken:
            raise OSError("synthetic usage failure")

    monkeypatch.setattr(usage, "count", count)
    monkeypatch.setattr(usage, "mcp_call", call)
    # Searches in earlier tests share this process's 30-a-minute limit.
    monkeypatch.setattr(tools.TOOL_REGISTRY["search_uoinks"].rate_limiter, "_calls", [])

    async def connection():
        incoming, reads = anyio.create_memory_object_stream(0)
        writes, outgoing = anyio.create_memory_object_stream(0)

        class Output:
            async def write(self, text):
                await writes.send(text)

            async def flush(self):
                pass

        async def serve():
            if bounded:
                async with u.bounded_stdio_server(_Input(reads), Output()) as (reader, writer):
                    await u.mcp.run(reader, writer, u.mcp.create_initialization_options())
            else:
                await u.mcp.run(reads, writes, u.mcp.create_initialization_options())

        async def send(message):
            text = json.dumps(message)
            await incoming.send(text + "\n" if bounded else SessionMessage(u.parse_stdio_message(text)))

        async def reply():
            frame = await outgoing.receive()
            return json.loads(frame if bounded else frame.message.model_dump_json(by_alias=True, exclude_none=True))

        responses = []
        with anyio.fail_after(8):
            async with anyio.create_task_group() as group:
                group.start_soon(serve)
                opening = (rpc(1, "ping", modern_params()) if modern else
                           initialize_request("2025-11-25"))
                await send(opening)
                responses.append(await reply())
                if not modern:
                    await send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                    # SDK 1 counted every initialize. U2 intentionally counts
                    # the client only once for this connection.
                    await send(dict(opening, id=4))
                    responses.append(await reply())
                for ident in (2, 3):
                    params = {"name": "search_uoinks", "arguments": {"query": ""}}
                    await send(rpc(ident, "tools/call", modern_params(params) if modern else params))
                    responses.append(await reply())
                await incoming.aclose()
        return responses

    baseline = anyio.run(connection)
    broken = True
    assert anyio.run(connection) == baseline
    assert clients == [("mcp_clients", None if modern else "uoink-wire-characterization")] * 2
    assert calls == [("search_uoinks", "stdio")] * 4


@pytest.mark.parametrize("modern", [False, True])
def test_stdio_usage_counts_attempts_before_validation_admission_and_cancellation(monkeypatch, modern):
    import anyio
    import library_resources as lr
    from tests.test_mcp_sdk2_adversarial import session
    calls = Mock()
    monkeypatch.setattr(usage, "mcp_call", calls)
    monkeypatch.setattr(usage, "count", Mock())
    guard = lr.ReadGuard(admissions_per_minute=1)
    guard.admit()
    guard.release()
    monkeypatch.setattr(lr, "_PROCESS_GUARD", guard)

    async def check():
        async with session(modern) as client:
            # A cancellation with no request is not a tool call.
            await client.cancel(99)
            await client.quiet()
            calls.assert_not_called()
            # A valid JSON-RPC request still counts when typed parameters fail.
            await client.request(2, params={"name": "search_uoinks", "arguments": []})
            assert json.loads(await client.receive())["error"]["code"] == -32602
            # The old hook ran before budget admission, so refusals also count.
            await client.request(3, name="get_library_item")
            result = json.loads(await client.receive())["result"]
            assert result["isError"] is True
            assert json.loads(result["content"][0]["text"])["error"]["code"] == "rate_limited"
            assert [entry.args for entry in calls.call_args_list] == [
                ("search_uoinks", "stdio"), ("get_library_item", "stdio")]
    anyio.run(check)


@pytest.mark.parametrize("modern", [False, True])
def test_stdio_usage_excludes_bad_frames_duplicates_and_notifications(monkeypatch, modern):
    import anyio
    from tests.mcp_sdk import replace_handler
    from tests.test_mcp_sdk2_adversarial import session
    import uoink_mcp as u
    calls = Mock()
    monkeypatch.setattr(usage, "mcp_call", calls)
    monkeypatch.setattr(usage, "count", Mock())

    async def check():
        entered = anyio.Event()

        async def pending(ctx, params):
            entered.set()
            await anyio.sleep_forever()

        with replace_handler(u.mcp, "tools/call", pending):
            async with session(modern) as client:
                for frame in (
                    '{"jsonrpc":',
                    '{"jsonrpc":"2.0","id":[],"method":"tools/call","params":{"name":"search_uoinks"}}',
                    '{"jsonrpc":"2.0","id":2,"id":3,"method":"tools/call","params":{"name":"search_uoinks"}}',
                ):
                    await client.input.send(frame + "\n")
                    assert "error" in json.loads(await client.receive())
                await client.send({"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "search_uoinks"}})
                await client.send({"jsonrpc": "2.0", "id": 80, "result": {}})
                await client.quiet()
                calls.assert_not_called()
                await client.request(2, name="search_uoinks")
                await entered.wait()
                await client.request(2, name="search_uoinks")
                assert json.loads(await client.receive())["error"]["code"] == -32600
                calls.assert_called_once_with("search_uoinks", "stdio")
                await client.cancel(2)
                await client.until(lambda: not client.states)
                await client.quiet()
                # Cancellation after input does not undo the original count.
                calls.assert_called_once_with("search_uoinks", "stdio")
    anyio.run(check)


def test_concurrent_processes_do_not_lose_counts(store):
    enabled()
    script = ('import sys; from pathlib import Path; import uoink_usage as u; '
              'u.configure(lambda: Path(sys.argv[1]), "3.10.0"); '
              '[u.count("searches") for _ in range(100)]; u._queue.join()')
    procs = [subprocess.Popen([sys.executable, "-c", script, str(store)]) for _ in range(2)]
    for proc in procs:
        assert proc.wait(timeout=90) == 0  # 200 durable writes; 15 s was too short on a busy CI disk
    disclosure = usage.disclosure()
    assert disclosure["next_payload"] is not None, disclosure
    assert disclosure["next_payload"]["searches"] == 200


def test_settings_toggle_and_one_time_card(store, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_PATH", store / "settings.json")
    monkeypatch.setattr(server, "_ISOLATION", None)
    monkeypatch.setattr(server, "_get_saved_anthropic_key", lambda: "")
    monkeypatch.setattr(server, "_get_saved_scrapecreators_key", lambda: "")
    monkeypatch.setattr(server, "_load_topics", lambda: {})
    monkeypatch.setattr(server, "_autostart_enabled", lambda: False)
    monkeypatch.setattr(server, "_reliability_model_status", lambda *args: {})
    monkeypatch.setattr(server.whisper_runner, "is_whisperx_available", lambda: False)
    handler = object.__new__(server.Handler)
    replies = []
    handler._send_json = lambda status, body: replies.append((status, body))
    handler._handle_settings_get()
    assert replies[-1][1]["settings"]["usage_sharing"] is False
    handler._handle_usage_prompt()
    assert replies[-1][1]["show"] is True
    handler._handle_usage_prompt()
    assert replies[-1][1]["show"] is False
    handler._handle_settings_post({"usage_sharing": True})
    assert replies[-1][1]["settings"]["usage_sharing"] is True
    assert usage.disclosure()["next_payload"] is not None
    handler._handle_settings_post({"usage_sharing": False, "usage_sharing_prompt_seen": False})
    assert server._read_settings()["usage_sharing_prompt_seen"] is True
    assert usage.disclosure()["sample"] is True
    monkeypatch.setenv("UOINK_USAGE_SHARING", "0")
    handler._handle_settings_post({"usage_sharing": True})
    assert replies[-1][1]["settings"]["usage_sharing"] is False
    assert replies[-1][1]["settings"]["usage_sharing_forced_off"] is True


def test_dashboard_disclosure_and_default_choice():
    root = Path(__file__).resolve().parents[1]
    html = (root / "assets/dashboard/index.html").read_text(encoding="utf-8")
    assert 'usageSharing: ["usage_sharing", false]' in html
    assert 'type="submit" id="usageNoThanks">No thanks' in html
    assert 'summary>See what is sent</summary>' in html
    assert 'JSON.stringify(disclosure.next_payload ?? null, null, 2)' in html
    assert 'JSON.stringify(disclosure.sent || [], null, 2)' in html
    assert 'Sharing is forced off by UOINK_USAGE_SHARING=0.' in html
    assert 'usageOptInCard' not in (root / "assets/splash/index.html").read_text(encoding="utf-8")


def test_dashboard_usage_javascript():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", str(root / "tests/js/usage_sharing_test.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_http_mcp_counts_only_registered_names(store):
    enabled()
    handler = object.__new__(server.Handler)
    handler._send_mcp_result = lambda *args: None
    handler._handle_mcp_post("/mcp/v1", {"id": 1, "method": "initialize", "params": {
        "clientInfo": {"name": "Cursor", "version": "private"}}})
    handler._handle_mcp_post("/mcp/v1", {"id": 2, "method": "tools/call", "params": {
        "name": "search_uoinks", "arguments": {"query": ""}}})
    handler._handle_mcp_post("/mcp/v1", {"id": 3, "method": "tools/call", "params": {
        "name": "private unknown name", "arguments": {}}})
    usage._queue.join()
    p = usage.disclosure()["next_payload"]
    assert p["tools"] == {"search_uoinks": 1}
    assert p["transports"] == {"http": 1, "stdio": 0}
    assert p["mcp_clients"] == {"cursor": 1}


def test_http_capture_counts_persist_failure_as_failed(store, monkeypatch):
    enabled()
    monkeypatch.setattr(server, "_get_index", lambda: None)
    monkeypatch.setattr(server.page_extractor, "extract_page", lambda *a, **k: {
        "ok": True, "title": "private title", "url": "https://private.invalid"})
    monkeypatch.setattr(server.page_extractor, "persist_page_yoink", Mock(side_effect=OSError("failed")))
    handler = object.__new__(server.Handler)
    handler._send_json = lambda status, payload: payload
    handler._handle_extract_page({"url": "https://private.invalid"})
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["captures"] == {"page": {"ok": 0, "failed": 1}}


def test_generic_mcp_capture_probe_records_the_response(store, monkeypatch):
    enabled()
    @usage.capture("page", response=True)
    def handler(self, body):
        self._send_json(200, {"ok": True, "video_id": "private-id"})
    monkeypatch.setattr(server.Handler, "_handle_extract_any", handler)
    monkeypatch.setattr(tools, "_b", lambda: server)
    assert tools.uoink_url({"url": "https://private.invalid"})["ok"]
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["captures"] == {"page": {"ok": 1, "failed": 0}}


def test_generic_http_capture_counts_metadata_failure(store, monkeypatch):
    enabled()
    monkeypatch.setattr(server, "DESKTOP_ROOT", store / "output")
    monkeypatch.setattr(server, "_fetch_metadata", Mock(side_effect=OSError("offline")))
    handler = object.__new__(server.Handler)
    handler._send_json = lambda status, payload: payload
    handler._handle_extract_any({"url": "https://example.test/private-title?query=private"})
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["captures"] == {"other": {"ok": 0, "failed": 1}}


def test_memory_browsing_does_not_count_as_a_search(store):
    enabled()
    idx = server.index.Index.open(store / "library.db")
    try:
        idx.search_yoinks_for_memory()
        usage._queue.join()
        assert usage.disclosure()["next_payload"]["searches"] == 0
        idx.search_yoinks_for_memory(q="private search text")
        usage._queue.join()
        assert usage.disclosure()["next_payload"]["searches"] == 1
    finally:
        idx.close()


def test_usage_failure_preserves_search_and_capture_results(store, monkeypatch):
    monkeypatch.setattr(usage, "count", Mock(side_effect=OSError("counter unavailable")))
    result = {"ok": True}
    error = ValueError("original failure")
    for decorate in (usage.search, usage.capture("page")):
        assert decorate(lambda: result)() is result

        @decorate
        def failed():
            raise error

        with pytest.raises(ValueError) as caught:
            failed()
        assert caught.value is error
    assert usage._search.get() is False and usage._capture.get() is None


def test_http_mcp_usage_failure_preserves_responses(store, monkeypatch):
    handler = object.__new__(server.Handler)
    handler._send_mcp_result = lambda ident, payload: payload
    requests = [{"id": 1, "method": "initialize", "params": {}},
                {"id": 2, "method": "tools/call", "params": {
                    "name": "search_uoinks", "arguments": {"query": ""}}}]
    expected = [handler._handle_mcp_post("/mcp/v1", body) for body in requests]
    for name in ("count", "mcp_call"):
        monkeypatch.setattr(usage, name, Mock(side_effect=OSError("usage unavailable")))
    assert [handler._handle_mcp_post("/mcp/v1", body) for body in requests] == expected


def test_queued_events_survive_successful_send(store, monkeypatch):
    enabled()
    occurred = time.time()
    now = age()
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    monkeypatch.setattr(usage, "_post", Mock(return_value=204))
    assert usage.send_due(now)
    usage._record(usage._path(), "searches", "count", "ok", occurred)
    assert usage.disclosure()["next_payload"]["searches"] == 1


def test_success_clears_zero_keys_for_the_next_period(store, monkeypatch):
    enabled()
    names = list(tools.TOOL_REGISTRY)
    for name in names[:usage.MAX_TOOL_KEYS]:
        usage.count("tools", name)
    usage._queue.join()
    now = age()
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    monkeypatch.setattr(usage, "_post", Mock(return_value=204))
    assert usage.send_due(now)
    with usage._transaction() as state:
        assert state["counts"] == {}
    usage.count("tools", names[-1])
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["tools"] == {names[-1]: 1}


def test_unrelated_settings_save_does_not_wait_on_usage_store(store, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_PATH", store / "settings.json")
    monkeypatch.setattr(usage, "set_enabled", Mock(side_effect=AssertionError("Unrelated write touched usage DB")))
    server._write_settings({"notifications_enabled": False})
    usage.set_enabled.assert_not_called()


@pytest.mark.parametrize("alias,label", sorted(usage.CLIENTS.items()))
def test_real_client_aliases_are_exact_and_case_insensitive(store, alias, label):
    assert usage._label("mcp_clients", " " + alias.upper() + " ") == label
    assert usage._label("mcp_clients", alias + " private suffix") == "other"


@pytest.mark.parametrize("machine,arch", [("AMD64", "x86_64"), ("aarch64", "arm64"),
                                        ("i386", "other"), ("PRIVATE computer", "other")])
def test_arch_is_a_fixed_enum(store, monkeypatch, machine, arch):
    monkeypatch.setattr(usage.platform, "machine", lambda: machine)
    assert usage._metadata()["arch"] == arch


def test_readers_never_write_or_create_usage_state(store, monkeypatch):
    monkeypatch.setattr(server, "SETTINGS_PATH", store / "settings.json")
    monkeypatch.setattr(server, "_get_saved_anthropic_key", lambda: "")
    monkeypatch.setattr(server, "_get_saved_scrapecreators_key", lambda: "")
    monkeypatch.setattr(server, "_load_topics", lambda: {})
    monkeypatch.setattr(server, "_autostart_enabled", lambda: False)
    monkeypatch.setattr(server, "_reliability_model_status", lambda *args: {})
    monkeypatch.setattr(server.whisper_runner, "is_whisperx_available", lambda: False)
    assert usage.disclosure()["sample"]
    assert not usage._path().exists()
    enabled()
    before = usage._path().read_bytes()
    monkeypatch.setattr(usage, "_transaction", Mock(side_effect=AssertionError("read acquired write lock")))
    assert server._public_settings()["usage_sharing_disclosure"]["sample"] is False
    monkeypatch.setenv("UOINK_USAGE_SHARING", "0")
    sample = server._public_settings()["usage_sharing_disclosure"]
    assert sample["sample"] and sample["next_payload"]["install_id"] == usage.SAMPLE_ID
    assert usage._path().read_bytes() == before


@pytest.mark.parametrize("damaged, clean", [
    (["private", "saved_another_day", "saved", "saved"], ["saved", "saved_another_day"]),
    ("saved_another_day", []), (1, []), (None, []), ({"saved": 1}, [])])
def test_pending_payload_is_revalidated_before_send(store, monkeypatch, damaged, clean):
    enabled()
    now = age()
    with usage._transaction() as state:
        payload = usage._payload(state, now)
        payload.update(private="secret", arch="PRIVATE path", os_major="PRIVATE user", install_kind="PRIVATE")
        payload["tools"] = {"search_library": 1, "private_tool": 9}
        payload["milestones"] = damaged
        payload["mcp_clients"] = {"codex": 2, "private-client": 9}
        payload["transports"] = {"stdio": 1, "private": 9}
        payload["captures"] = {"page": {"ok": 1, "failed": 0, "private": 8}, "private-site": {"ok": 9}}
        state.update(pending=payload, pending_created=now, pending_until=now)
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    monkeypatch.setattr(usage, "_post", Mock(return_value=204))
    assert usage.send_due(now)
    sent = usage._post.call_args.args[1]
    assert sent["tools"] == {"search_library": 1}
    assert sent["milestones"] == clean
    assert sent["mcp_clients"] == {"codex": 2}
    assert sent["transports"] == {"stdio": 1, "http": 0}
    assert sent["captures"] == {"page": {"ok": 1, "failed": 0}}
    assert b"private" not in usage._encode(sent).lower()


@pytest.mark.parametrize("status", [200, 202, 400, 503, 208])
def test_only_recorded_or_report_duplicate_acknowledges_snapshot(store, monkeypatch, status):
    enabled()
    usage.count("searches")
    usage._queue.join()
    now = age()
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    sender = Mock(side_effect=[503, status])
    monkeypatch.setattr(usage, "_post", sender)
    assert not usage.send_due(now)  # receiver may have recorded it before a lost reply
    usage.count("searches")
    usage._queue.join()
    assert usage.send_due(now + usage.DAY) is (status == 208)
    assert sender.call_args_list[0].args[1] == sender.call_args_list[1].args[1]
    state = usage._read_state()
    assert state["counts"]["searches"]["count"] == (1 if status == 208 else 2)
    assert len(state["history"]) == (1 if status == 208 else 0)


@pytest.mark.parametrize("legacy", [False, True])
def test_expired_or_legacy_snapshot_is_not_recounted_under_new_id(store, monkeypatch, legacy):
    enabled()
    usage.count("searches")
    usage._queue.join()
    now = age()
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    sender = Mock(side_effect=[503, 204])
    monkeypatch.setattr(usage, "_post", sender)
    assert not usage.send_due(now)
    first = sender.call_args.args[1]
    if legacy:
        with usage._transaction() as state:
            state["pending"].pop("report_id")
    for _ in range(2):
        usage.count("searches")
    usage._queue.join()
    assert usage.send_due(now + (1 if legacy else 7) * usage.DAY)
    sent = sender.call_args.args[1]
    assert sent["report_id"] != first["report_id"]
    assert sent["searches"] == 2  # first snapshot's uncertain count is not sent twice
    assert usage.disclosure()["next_payload"]["searches"] == 0


@usage.capture("page")
def finished_save(ok=True):
    return {"ok": ok}


def save_on(day, *, ok=True):
    """A save someone asked for on this day of a made-up month."""
    noon = time.mktime((2030, 5, day, 12, 0, 0, 0, 0, -1))
    with patch.object(usage.time, "time", lambda: noon), index.explicit_save():
        finished_save(ok)
    usage._queue.join()
    return usage.disclosure()["next_payload"]["milestones"]


def test_first_save_and_another_day_are_each_reported_once(store, monkeypatch):
    assert enabled()["milestones"] == []
    assert save_on(1, ok=False) == []
    assert save_on(1) == save_on(1) == ["saved"]
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    sender = Mock(side_effect=[503, 204, 204, 204])
    monkeypatch.setattr(usage, "_post", sender)
    now = age()
    assert not usage.send_due(now)
    assert save_on(2) == ["saved"]  # The preview shows the report still waiting.
    for days in (1, 2, 3):
        assert usage.send_due(now + days * usage.DAY)
        save_on(2 + days)
    sent = [call.args[1] for call in sender.call_args_list]
    assert [report["milestones"] for report in sent] == [["saved"], ["saved"], ["saved_another_day"], []]
    assert sent[0]["report_id"] == sent[1]["report_id"]  # So the receiver counts it once.
    # The day itself never leaves the computer.
    assert all(b"2030" not in usage._encode(report) for report in sent)


def test_saves_nobody_asked_for_reach_no_milestone(store):
    enabled()
    finished_save()  # A followed feed.
    with index.explicit_save("2030-05-01T10:00:00"):  # The queue, which a watched playlist also fills.
        finished_save()
        with index.explicit_save():  # The worker saves through the tools an agent calls.
            finished_save()
        usage.capture("note")(lambda: {"ok": True})()  # A phone link kept as a note.
    usage._queue.join()
    payload = usage.disclosure()["next_payload"]
    assert payload["captures"] == {"page": {"ok": 3, "failed": 0}, "note": {"ok": 1, "failed": 0}}
    assert payload["milestones"] == []


def test_an_earlier_date_is_not_a_return_visit(store):
    enabled()
    assert save_on(5) == save_on(4) == ["saved"]  # A flight west, or a corrected clock.
    assert save_on(6) == ["saved", "saved_another_day"]


def post(path, body, monkeypatch, **replaced):
    """One real POST through the helper's routes. Returns the status and what was counted."""
    handler, replies = object.__new__(server.Handler), []
    handler.path, handler.headers = path, {}
    monkeypatch.setattr(server.Handler, "_require_token", lambda self: True)
    monkeypatch.setattr(server.Handler, "_read_json_body", lambda self, **kwargs: body)

    def send(self, status, payload):
        usage.capture_result(payload)
        replies.append(status)
    monkeypatch.setattr(server.Handler, "_send_json", send)
    for name, value in replaced.items():
        monkeypatch.setattr(server.Handler, name, value)
    handler.do_POST()
    usage._queue.join()
    payload = usage.disclosure()["next_payload"]
    return replies, payload["captures"], payload["milestones"]


@pytest.mark.parametrize("path", ["/extract", "/extract/any"])
@pytest.mark.parametrize("reply, counted, reached", [
    ({"ok": True}, {"ok": 1, "failed": 0}, ["saved"]),
    ({"ok": False, "error": "no"}, {"ok": 0, "failed": 1}, []),
    ({"ok": True, "queued": True}, None, [])])
def test_a_video_from_the_browser_button_counts(store, monkeypatch, path, reply, counted, reached):
    """The route answers through a stand-in _send_json, and the handler returns nothing."""
    enabled()

    @usage.capture("youtube", response=True)
    def extract(self, body):
        self._send_json(200, reply)
    replies, captures, milestones = post(path, {"url": "https://www.youtube.com/watch?v=jNQXAC9IVRw", "interval": 30},
                                         monkeypatch, _handle_extract=extract, _handle_extract_any=extract)
    assert replies == [200]
    assert captures == ({"youtube": counted} if counted else {}) and milestones == reached


def test_a_save_that_breaks_after_a_good_first_step_is_a_failure(store):
    enabled()

    @usage.capture("x", response=True)
    def post_then_video():
        usage.capture_result({"ok": True})  # The post was saved.
        raise OSError("disk full")
    with index.explicit_save(), pytest.raises(OSError):
        post_then_video()
    usage._queue.join()
    payload = usage.disclosure()["next_payload"]
    assert payload["captures"] == {"x": {"ok": 0, "failed": 1}} and payload["milestones"] == []


@pytest.mark.parametrize("path, source, name", [("/notes", "note", "_handle_create_note"),
                                                ("/images", "image", "_handle_create_image")])
def test_a_note_or_image_added_on_the_dashboard_counts(store, monkeypatch, path, source, name):
    enabled()

    @usage.capture(source, response=True)
    def handler(self, body=None):
        return self._send_json(200, {"ok": True, "video_id": "x"})
    _, captures, milestones = post(path, {"text": "hello"}, monkeypatch, **{name: handler})
    assert captures == {source: {"ok": 1, "failed": 0}} and milestones == ["saved"]


def test_a_milestone_in_a_report_nobody_took_is_not_sent_again(store, monkeypatch):
    enabled()
    save_on(1)
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "https://usage-test.invalid/v1/ping")
    sender = Mock(side_effect=[503, 204])
    monkeypatch.setattr(usage, "_post", sender)
    now = age()
    assert not usage.send_due(now)
    assert usage.send_due(now + 7 * usage.DAY)  # The receiver may have counted it, and has forgotten the ID.
    assert [call.args[1]["milestones"] for call in sender.call_args_list] == [["saved"], []]
    assert save_on(2) == ["saved_another_day"]


def test_milestones_need_consent_that_described_them(store):
    enabled()
    with usage._transaction() as state:
        state.pop("milestones")  # Turned on in an app that did not have this field.
    assert save_on(1) == save_on(2) == []
    usage.set_enabled(False)
    enabled()
    assert save_on(3) == ["saved"]
    usage.set_enabled(False)
    assert b"2030-05" not in usage._path().read_bytes()


def test_an_agent_save_carries_the_mark(store, monkeypatch):
    enabled()

    @usage.capture("page", response=True)
    def handler(self, body):
        self._send_json(200, {"ok": True, "video_id": "private-id"})
    monkeypatch.setattr(server.Handler, "_handle_extract_any", handler)
    monkeypatch.setattr(tools, "_b", lambda: server)
    tools.call_tool("uoink_url", {"url": "https://private.invalid"})
    usage._queue.join()
    assert usage.disclosure()["next_payload"]["milestones"] == ["saved"]
