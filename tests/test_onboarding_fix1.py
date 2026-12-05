"""Regression coverage for first-run settings, desktop ownership and upgrade receipts."""
import json
import os
from pathlib import Path
import subprocess
import threading
from unittest.mock import Mock

import pytest

import agent_config_writer as writer
import server
import uoink_client_apps as apps
import uoink_setup_status as setup
from tests.test_ai_connections import home


def test_verify_preserves_external_edit_and_recovery_backup(home, monkeypatch):
    cfg = writer.codex_config()
    cfg.parent.mkdir()
    cfg.write_bytes(b'option = "before"\n')
    edit = writer.plan_codex_edit(cfg, {"command": "uoink", "args": ["mcp"], "env": {}})
    verify = writer._verify_toml
    def external_write(item, edit):
        cfg.write_bytes(b'option = "editor"\n')
        verify(item, edit)
    monkeypatch.setattr(writer, "_verify_toml", external_write)
    with pytest.raises(writer.ConfigError) as error:
        writer.apply_edits([edit], "Codex")
    assert error.value.http_status == 409
    assert cfg.read_bytes() == b'option = "editor"\n'
    assert edit.backup.read_bytes() == edit.original


def test_json_merge_keeps_client_settings(home):
    cfg = Path.home() / "client.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"mcpServers": {"uoink": {"command": "old", "timeout": 11,
        "disabled": True, "env": {"KEEP": "yes", "UPDATE": "old"}}}}))
    entry = {"command": "new", "args": ["mcp"], "env": {"UPDATE": "new"}}
    edit = writer.plan_edit(cfg, "client", "mcpServers", entry)
    assert json.loads(edit.replacement)["mcpServers"]["uoink"] == {
        **entry, "env": {"KEEP": "yes", "UPDATE": "new"}, "timeout": 11}


def test_connect_repairs_stale_json_launch(home):
    cfg = writer.cline_config()
    cfg.parent.mkdir(parents=True)
    previous = {"command": "old", "args": [], "url": "https://example.test/mcp",
                "type": "http", "enabled": False, "disabled": True, "autoApprove": ["search_clips"],
                "env": {"UOINK_MCP_TOOLSET": "search", "USER_SETTING": "keep"}}
    cfg.write_text(json.dumps({"mcpServers": {"uoink": previous, "other": {"command": "keep"}}}))
    server._connect_ai_client("cline")
    servers = json.loads(cfg.read_bytes())["mcpServers"]
    written = servers["uoink"]
    assert server._entry_launches_uoink(written)
    assert "url" not in written and "UOINK_MCP_TOOLSET" not in written["env"]
    assert written["env"]["USER_SETTING"] == "keep"
    assert written["autoApprove"] == previous["autoApprove"]
    assert servers["other"] == {"command": "keep"}


def test_merge_respects_client_specific_local_transport(home):
    import uoink_cli

    cfg = Path.home() / ".config/opencode/opencode.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"mcp": {"uoink": {"type": "remote", "url": "https://example.test",
        "environment": {"USER_SETTING": "keep", "UOINK_MCP_TOOLSET": "core"}, "enabled": False}}}))
    assert uoink_cli.main(["connect", "opencode", "--write", "--yes"]) == 0
    saved = json.loads(cfg.read_bytes())["mcp"]["uoink"]
    assert saved["type"] == "local" and isinstance(saved["command"], list) and saved["enabled"]
    assert saved["environment"]["USER_SETTING"] == "keep"
    assert "url" not in saved and "UOINK_MCP_TOOLSET" not in saved["environment"]


def test_copilot_update_supplies_missing_tools_and_keeps_user_selection(home, monkeypatch):
    import uoink_cli

    cfg = home / ".copilot" / "mcp-config.json"
    cfg.parent.mkdir()
    monkeypatch.setenv("COPILOT_HOME", str(cfg.parent))
    for previous, expected in [({}, ["*"]), ({"tools": ["search_clips"]}, ["search_clips"])]:
        cfg.write_text(json.dumps({"mcpServers": {"uoink": {"command": "old", **previous}}}))
        assert uoink_cli.main(["connect", "copilot-cli", "--write", "--yes"]) == 0
        assert json.loads(cfg.read_bytes())["mcpServers"]["uoink"]["tools"] == expected


def test_opencode_update_removes_stale_args_and_env(home):
    import uoink_cli

    cfg = Path.home() / ".config/opencode/opencode.json"
    cfg.parent.mkdir(parents=True)
    previous = {"command": "old", "args": ["old.py"], "env": {"STALE": "yes"},
                "environment": {"KEEP": "yes"}, "timeout": 1000}
    cfg.write_text(json.dumps({"mcp": {"uoink": previous}}))
    assert uoink_cli.main(["connect", "opencode", "--toolset", "search", "--write", "--yes"]) == 0
    saved = json.loads(cfg.read_bytes())["mcp"]["uoink"]
    assert {"args", "env"}.isdisjoint(saved)
    assert isinstance(saved["command"], list)
    assert saved["environment"]["UOINK_MCP_TOOLSET"] == "search"
    assert saved["environment"]["KEEP"] == "yes" and saved["timeout"] == 1000


@pytest.mark.parametrize("url_key", ["url", "serverUrl", "httpUrl"])
def test_remote_update_removes_endpoint_and_headers(home, url_key):
    cfg = writer.cline_config()
    cfg.parent.mkdir(parents=True)
    remote = {url_key: "https://example.test/mcp", "headers": {"X-Example": "value"},
              "autoApprove": ["search_clips"]}
    cfg.write_text(json.dumps({"mcpServers": {"uoink": remote}}))
    server._connect_ai_client("cline")
    saved = json.loads(cfg.read_bytes())["mcpServers"]["uoink"]
    assert {url_key, "headers"}.isdisjoint(saved)
    assert server._entry_launches_uoink(saved)
    assert saved["autoApprove"] == remote["autoApprove"]


@pytest.mark.parametrize("bom,inline", [(True, False), (False, True), (True, True)])
def test_codex_bytes_and_detection(home, bom, inline):
    cfg = writer.codex_config()
    cfg.parent.mkdir()
    env = 'env = { "X.Y" = "a#b", UOINK_MCP_TOOLSET = "full" } # mine' if inline else '[mcp_servers.uoink.env]\r\n"X.Y" = "a#b"'
    before = ('[mcp_servers.uoink]\r\ncommand = "old"\r\n' + env + '\r\n[tail] # untouched\r\na=1\r\n').encode()
    prefix = b'\xef\xbb\xbf' if bom else b''
    cfg.write_bytes(prefix + before)
    server._connect_ai_client("codex")
    assert cfg.with_suffix(".toml.bak").read_bytes() == prefix + before
    after = cfg.read_bytes()
    assert after.startswith(prefix + b"[") and after.endswith(b'[tail] # untouched\r\na=1\r\n')
    assert server._client_is_connected(cfg, "mcp_servers")
    import tomllib
    variables = tomllib.loads(after.decode("utf-8-sig"))["mcp_servers"]["uoink"]["env"]
    assert variables["X.Y"] == "a#b" and variables["UOINK_MCP_TOOLSET"] == "core"
    if inline:
        assert b"# mine\r\n" in after


def test_receipt_corruption_recovers_and_bool_is_not_evidence(home):
    path = home / setup.FILENAME
    path.write_text('{"clients":{"Cursor":true},"extension":{"last_seen_at":true}}')
    assert setup.evidence(home) == ({"seen": False, "last_seen_at": None}, [])
    path.write_text('{"clients":null,"extension":[],"helper_version":"bad"}')
    apps.rotate_receipts(home, "3.20.0", server._atomic_write_text)
    for kind, name in (("client", "Cursor"), ("extension", "Chromium")):
        setup._remember(path, kind, name, 123, server._settings_file_lock, server._atomic_write_text)
    extension, clients = setup.evidence(home)
    assert extension["last_seen_at"] == 123 and clients[0]["name"] == "Cursor"


def test_first_version_stamp_keeps_unfinished_setup(home):
    (home / setup.FILENAME).write_text('{"clients":{"Cursor":100}}')
    apps.rotate_receipts(home, "3.19.0", server._atomic_write_text)
    assert setup.evidence(home)[1][0]["last_seen_at"] == 100


def test_notices_only_for_configured_desktops_and_carry_across_upgrades(home, monkeypatch):
    monkeypatch.setattr(server, "_settings_path", lambda: home / "settings.json")
    agents = [dict(name=name, label=label, installed=True, connected=connected, extension_installed=ext)
              for name, label, connected, ext in [
                  ("claude-desktop", "Claude Desktop", False, True), ("codex", "ChatGPT", True, False),
                  ("claude-code", "Claude Code", True, False), ("vscode", "VS Code", True, False),
                  ("cursor", "Cursor", False, False)]]
    monkeypatch.setattr(server, "_detect_ai_clients", lambda: agents)
    monkeypatch.setattr(server, "_setup_clients", setup.DetectionCache())
    path = home / setup.FILENAME
    path.write_text(json.dumps(dict(helper_version="3.19.0",clients={name:100 for name in
        ["claude-ai","codex-mcp-client","Claude Code","VS Code","Cursor"]})))
    for version in ("3.20.0", "3.20.1"):
        apps.rotate_receipts(home, version, server._atomic_write_text, startup=True)
        assert [row["name"] for row in server._reconnect_notices()] == ["claude-desktop","vscode"]
        monkeypatch.setattr(server, "VERSION", version)
        server._dismiss_reconnect("vscode", version)
        assert [row["name"] for row in server._reconnect_notices()] == ["claude-desktop"]


def test_dismiss_uses_detected_codex_identity(home, monkeypatch):
    monkeypatch.setattr(server, "_settings_path", lambda: home / "settings.json")
    agent = dict(name="codex", label="Codex", installed=True, connected=True)
    cache = setup.DetectionCache()
    monkeypatch.setattr(server, "_setup_clients", cache)
    monkeypatch.setattr(server, "_detect_ai_clients", lambda: [agent])
    path = home / setup.FILENAME
    path.write_text(json.dumps({"helper_version": server.VERSION, "previous_clients": {"ChatGPT": 1}}))

    assert server._reconnect_notices() == []
    with pytest.raises(ValueError):
        server._dismiss_reconnect("codex", server.VERSION)
    assert apps.reconnect_ids(home) == {"chatgpt"}

    agent["label"] = "ChatGPT"
    cache.invalidate()
    notice, = server._reconnect_notices()
    server._dismiss_reconnect(notice["name"], notice["release"])
    cache.invalidate()
    assert server._reconnect_notices() == []
    assert setup._read(path)["dismissed"] == ["chatgpt"]


def test_status_uses_detected_labels_only_for_matching_receipts(home, monkeypatch):
    monkeypatch.setattr(server, "_settings_path", lambda: home / "settings.json")
    monkeypatch.setattr(server, "_get_index", Mock())
    monkeypatch.setattr(server, "_setup_clients", setup.DetectionCache())
    monkeypatch.setattr(server, "_detect_ai_clients", lambda: [
        dict(name="codex", label="ChatGPT", installed=True),
        dict(name="vscode", label="VS Code - Insiders", installed=True)])
    (home / setup.FILENAME).write_text(json.dumps({"clients": {
        "chatgpt": 1, "codex-mcp-client": 2, "code - insiders": 3, "Other": 4}}))

    seen = server._setup_status_payload()["ai"]["seen"]
    assert {r["name"]: r["label"] for r in seen} == {
        "chatgpt": "ChatGPT", "codex-mcp-client": "Codex",
        "code - insiders": "VS Code - Insiders", "Other": "Other"}


def test_empty_store_and_older_squirrel_image(home, monkeypatch):
    monkeypatch.setattr(apps.sys, "platform", "win32")
    (home / "local/Packages" / apps.STORE["claude-desktop"][0]).mkdir(parents=True)
    monkeypatch.setattr(apps, "_store_registered", lambda _: False, raising=False)
    base = home / "local/AnthropicClaude"
    old, new = [base / version / "claude.exe" for version in ("app-1", "app-2")]
    for exe in (old, new):
        exe.parent.mkdir(parents=True)
        exe.touch()
    monkeypatch.setattr(apps, "_registered_exe", lambda _: [new], raising=False)
    target = apps.launch_target("claude-desktop")
    assert target == ("exe", str(new))
    assert apps.matches_image("claude-desktop", target, old)
    assert apps.matches_image("claude-desktop", None, old)
    assert not apps.matches_image("claude-desktop", target, base / "other/claude.exe")
    cache = home / "local/Packages" / apps.STORE["claude-desktop"][0] / "LocalCache/Roaming/Claude/claude_desktop_config.json"
    cache.parent.mkdir(parents=True)
    cache.touch()
    assert writer.claude_desktop_paths() == [cache]


def test_squirrel_registration_uses_installer_version_and_quoted_icon(home, monkeypatch):
    import sys
    from types import SimpleNamespace
    base = home / "local/AnthropicClaude"
    binary = base / "app-1.3.2/claude.exe"
    values = {"DisplayIcon": f'"{binary}",0', "InstallLocation": str(base), "DisplayVersion": "1.3.2"}
    registry = SimpleNamespace(QueryValueEx=lambda key, field: (values[field], 1))
    monkeypatch.setitem(sys.modules, "winreg", registry)
    assert list(apps._uninstall_exes(None, "claude-desktop", "claude.exe")) == [binary, base/"claude.exe", binary]
    values["DisplayVersion"] = []
    assert list(apps._uninstall_exes(None, "claude-desktop", "claude.exe")) == [binary, base/"claude.exe"]


def test_operation_clears_pending_on_unexpected_exception(home, monkeypatch):
    monkeypatch.setattr(apps, "launch_target", lambda _: ("exe", "fixture"))
    monkeypatch.setattr(apps, "operate", Mock(side_effect=KeyError("fixture")))
    monkeypatch.setattr(apps, "_operations", {})
    apps.operation("cursor", "restart")
    import time
    limit = time.monotonic() + 1
    while apps.operation("cursor") == "pending" and time.monotonic() < limit:
        time.sleep(.01)
    assert apps.operation("cursor") == "failed"


def test_http_initialize_survives_receipt_exception(home, monkeypatch):
    from tests.mcp_wire import initialize_request
    monkeypatch.setattr(server, "_record_setup_seen", Mock(side_effect=RuntimeError("busy")))
    handler = object.__new__(server.Handler)
    handler._send_mcp_result = lambda _, result: result
    assert handler._handle_mcp_post("/mcp/v1", initialize_request("2025-11-25"))["protocolVersion"] == "2025-11-25"


def test_receipt_worker_is_daemon_and_flush_has_deadline(home):
    entered, release = threading.Event(), threading.Event()
    observed = []
    def write(*args, **kwargs):
        observed.append(threading.current_thread().daemon)
        entered.set()
        release.wait(2)
    try:
        setup.record(home, "client", "Cursor", server._settings_file_lock, write)
        assert entered.wait(1)
        assert observed == [True]
        assert not setup.flush(.01)
    finally:
        release.set()
    assert setup.flush(1)


@pytest.mark.skipif(os.name != "nt", reason="uses the shipped PowerShell runtime")
def test_windows_quit_script_one_budget_for_owned_inspectable_processes(home):
    # Get-Process returns only these in-memory fixtures. No OS process handle or launch.
    fixture = r"""
function Get-Process($Id, $Name, $ErrorAction) {
    if ($Id) { return @{SessionId=42} }
    for ($i=0; $i -lt 14; $i++) {
        $p = [pscustomobject]@{SessionId=42;Handle=1;Path='X:\fixture\Claude.exe';Index=$i;HasExited=$false;MainWindowHandle=0}
        if ($i -eq 12) { $p.SessionId=41 }
        if ($i -eq 13) { $p | Add-Member ScriptProperty Handle {throw 'Access denied'} -Force }
        $p | Add-Member ScriptMethod WaitForExit {param($ms)
            if ($ms -gt 0) { throw 'per-process timeout' }
            return $this.HasExited
        }
        $p | Add-Member ScriptMethod Kill {
            Write-Host "fixture $($this.Index)"
            $this.HasExited=$true
        }
        $p
    }
}
"""
    exe = r"X:\fixture\Claude.exe"
    env = dict(os.environ, UOINK_RESTART_IMAGES=json.dumps([exe]), UOINK_RESTART_IMAGE=exe, UOINK_RESTART_CHAT="1")
    run = subprocess.run(apps._powershell(fixture + apps._WIN_QUIT), env=env, capture_output=True,
                         text=True, timeout=9, creationflags=subprocess.CREATE_NO_WINDOW)
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == [f"fixture {i}" for i in range(12)]


def test_registered_bundle_ambiguity_and_signature_failure_are_manual(home, monkeypatch):
    import sys
    monkeypatch.setattr(sys, "platform", "darwin")
    bundle = Path.home() / "Applications/Claude.app"
    bundle.mkdir(parents=True)
    system = Path("/Applications/Claude.app")
    lookup = Mock(return_value=[system, bundle])
    monkeypatch.setattr(apps, "_bundle_paths", lookup, raising=False)
    assert apps.launch_target("claude-desktop") is None
    lookup.assert_called_with("com.anthropic.claudefordesktop")
    lookup.return_value = [bundle]
    refusal = Mock(side_effect=subprocess.CalledProcessError(1, "codesign"))
    monkeypatch.setattr(subprocess, "run", refusal)
    with pytest.raises(subprocess.CalledProcessError):
        apps.operate("claude-desktop", "open")
    assert refusal.call_count == 1
    assert refusal.call_args.args[0][0] == "/usr/bin/codesign"


def test_mac_quit_selects_only_current_uid_and_exact_bundle(home, monkeypatch):
    import sys
    from types import SimpleNamespace
    current = str(Path.home() / "Applications/Cursor.app")
    apps_list = []
    for pid, path in ((17, current), (18, current), (19, "/other/Cursor.app")):
        app = Mock()
        app.processIdentifier.return_value = pid
        app.bundleURL.return_value.path.return_value = path
        app.isTerminated.return_value = True
        apps_list.append(app)
    workspace = Mock()
    workspace.sharedWorkspace.return_value.runningApplications.return_value = apps_list
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSWorkspace=workspace))
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    ps = Mock(return_value=SimpleNamespace(stdout=" 17\n 19\n"))
    monkeypatch.setattr(subprocess, "run", ps)
    apps._quit_mac(current)
    assert ps.call_args.args[0] == ["/bin/ps", "-U", "501", "-o", "pid="]
    assert [app.terminate.call_count for app in apps_list] == [1, 0, 0]


def test_registered_exe_requires_plain_path_and_existing_registration(home, monkeypatch):
    import sys
    monkeypatch.setattr(sys, "platform", "win32")
    exe = home / "local/Programs/cursor/Cursor.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    monkeypatch.setattr(apps, "_registered_exe", lambda _: [], raising=False)
    assert apps.launch_target("cursor") is None
    monkeypatch.setattr(apps, "_registered_exe", lambda _: [exe], raising=False)
    assert apps.launch_target("cursor") == ("exe", str(exe))
    original = Path.lstat
    def reparse_parent(path):
        if path == exe.parent:
            from types import SimpleNamespace
            return SimpleNamespace(st_mode=0o40755, st_file_attributes=0x400)
        return original(path)
    monkeypatch.setattr(Path, "lstat", reparse_parent)
    assert apps.launch_target("cursor") is None


def test_tray_click_refreshes_after_open_and_releases_manual_fallback(home, monkeypatch):
    from io import BytesIO
    import uoink_tray
    tray = uoink_tray.UoinkTray(host="localhost", port=18135, version="3.20.0", token_path=home/"token",
                                output_dir=home, dashboard_url="", stop_callback=None)
    agent = dict(name="cursor", label="Cursor", running=False, can_restart=True)
    tray._reconnect = [agent]
    tray._manual_reconnect.add("vscode")
    tray._last_interaction = 0
    monkeypatch.setattr(tray, "_get", lambda *args, **kw: ({"agents":[]}, 200))
    monkeypatch.setattr(tray._stopping, "wait", lambda _: False)
    monkeypatch.setattr(uoink_tray.urllib.request, "urlopen", lambda *args, **kw: BytesIO(b'{"state":"opened"}'))
    applied = threading.Event()
    monkeypatch.setattr(tray, "_apply", applied.set)
    tray.reconnect(agent)
    assert applied.wait(2)
    assert tray._last_interaction > 0
    assert not tray._reconnect and not tray._manual_reconnect


def test_stdio_receipt_probe_failure_does_not_interrupt_accepted_response(home, monkeypatch):
    import uoink_mcp as mcp
    from types import SimpleNamespace
    message = mcp.mcp_types.JSONRPCResponse(jsonrpc="2.0", id=1, result={})
    monkeypatch.setattr(mcp, "_opening_client", Mock(side_effect=RuntimeError("fixture")))
    token = mcp._stdio_usage_connection.set({})
    try:
        mcp._record_accepted_stdio_client(message, SimpleNamespace(message=object()))
        mcp._opening_client.assert_called_once()
    finally:
        mcp._stdio_usage_connection.reset(token)


def test_dismiss_requires_token_and_only_affects_the_current_release(home):
    from tests.mcp_wire import HttpClient
    root = home / "profile"
    root.mkdir()
    path = root / setup.FILENAME
    path.write_text(json.dumps({"helper_version":server.VERSION,"previous_clients":{"Cursor":100}}))
    body = {"name":"cursor","release":server.VERSION}
    route = "/agents/reconnect/dismiss"
    with HttpClient(home) as client:
        assert client.post(body, path=route, token=None)[0] == 403
        assert client.post({**body,"release":"past"}, path=route)[0] == 409
        assert apps.reconnect_ids(root) == {"cursor"}
        assert client.post(body, path=route)[0] == 200
    assert apps.reconnect_ids(root) == set()
    apps.rotate_receipts(root, "99.0.0", server._atomic_write_text, startup=True)
    assert apps.reconnect_ids(root) == {"cursor"}


def test_manual_dismiss_from_tray_never_opens_an_app(home, monkeypatch):
    import uoink_tray
    tray = uoink_tray.UoinkTray(host="localhost", port=18135, version="3.20.0", token_path=home/"token",
                                output_dir=home, dashboard_url="", stop_callback=None)
    agent = dict(name="cursor", label="Cursor", release="3.20.0", running=True)
    applied = threading.Event()
    monkeypatch.setattr(tray, "_apply", applied.set)
    monkeypatch.setattr(tray, "_get", lambda *args, **kwargs: ({"agents":[]}, 200))
    post = Mock(return_value={"ok":True})
    monkeypatch.setattr(tray, "post", post, raising=False)
    tray.dismiss_reconnect(agent)
    assert applied.wait(2)
    post.assert_called_once_with("/agents/reconnect/dismiss", {"name":"cursor","release":"3.20.0"})

