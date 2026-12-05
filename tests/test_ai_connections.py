"""Connect through the public CLI and helper with disposable homes and fake processes."""
import json
import os
from pathlib import Path
import sys
import tomllib
from unittest.mock import Mock

import pytest

import agent_config_writer as writer
import server
import uoink_cli
import uoink_client_apps as apps
import uoink_connect
import uoink_setup_status as receipts
from tests.mcp_wire import HttpClient, StdioClient, isolated_env
from tests.mcp_wire_fixtures import seed_library


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    for key, folder in {"HOME": "home", "USERPROFILE": "home", "APPDATA": "roaming",
                        "LOCALAPPDATA": "local", "CODEX_HOME": "codex home", "ProgramFiles": "programs"}.items():
        monkeypatch.setenv(key, str(tmp_path / folder))
    # GitHub's Linux runners set XDG_CONFIG_HOME; without this the config writers reach the real home.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home" / ".config"))
    monkeypatch.setattr(apps, "process_images", lambda: [])
    # Registration is user-specific. Keep both Windows inventory sources in the fake home.
    def registered_exes(name):
        return [tmp_path / root / apps.WINDOWS_EXE[name] for root in ("local/Programs", "programs")]
    monkeypatch.setattr(apps, "_registered_exe", registered_exes, raising=False)
    monkeypatch.setattr(apps, "_store_registered", lambda family: (tmp_path / "registered" / family).is_file(), raising=False)
    monkeypatch.setattr(uoink_connect, "_path_executable", lambda _: None)
    return tmp_path


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
@pytest.mark.parametrize("update", [True, False])
def test_codex_checked_merge_and_backup(home, newline, update):
    cfg = writer.codex_config()
    cfg.parent.mkdir()
    unrelated = (b'# before\nmodel = "example"\ntext = """\n[mcp_servers.uoink]\n"""\n'
                 b'[mcp_servers."other.server"] # exact spacing\ncommand  =  "other"\n')
    tail = b'# trailing heading\n[profile.work]\nname = "kept"\n'
    owned = (b'[mcp_servers."uoink"] # managed\ncommand = "old" # keep note\nargs = [\n  "old"\n]\n'
             b'[mcp_servers.uoink.env]\nUOINK_MCP_TOOLSET = "full"\nUSER_OPTION = "kept"\n') if update else b''
    before = (unrelated + owned + tail).replace(b"\n", newline)
    cfg.write_bytes(before)
    assert uoink_cli.main(["connect", "codex", "--write", "--yes"]) == 0
    after = cfg.read_bytes()
    assert cfg.with_suffix(".toml.bak").read_bytes() == before
    assert after.startswith(unrelated.replace(b"\n", newline))
    assert tail.replace(b"\n", newline) in after
    if newline == b"\r\n":
        assert b"\n" not in after.replace(newline, b"")
    tables = tomllib.loads(after.decode())["mcp_servers"]
    assert tables["other.server"] == {"command": "other"}
    assert tables["uoink"]["env"]["UOINK_MCP_TOOLSET"] == "core"
    if update:
        assert b'# keep note' in after and b'# managed' in after
        assert tables["uoink"]["env"]["USER_OPTION"] == "kept"
        assert after.index(b'[mcp_servers."uoink"]') < after.index(b"[profile.work]")
    assert not (Path.home() / ".codex").exists()


def test_codex_changes_only_value_bytes_and_keeps_multiline_comments(home):
    cfg = writer.codex_config()
    cfg.parent.mkdir()
    before = ("[mcp_servers.uoink]\r\n"
              "command\t=\t 'old#exe'  \t# launcher\r\n"
              "args = [\r\n  'old',  # first note\r\n  # second note\r\n]\r\n"
              "[mcp_servers.uoink.env]\r\nUOINK_MCP_TOOLSET  = 'core'   # kept verbatim\r\n")
    cfg.write_bytes(before.encode())
    entry = {"command": "new#exe", "args": ["new"], "env": {"UOINK_MCP_TOOLSET": "core"}}
    writer.apply_edits([writer.plan_codex_edit(cfg, entry)], "Codex")
    after = cfg.read_bytes()
    assert b'command\t=\t "new#exe"  \t# launcher\r\n' in after
    assert b'  # first note\r\n  # second note\r\n' in after
    assert after.endswith(b"UOINK_MCP_TOOLSET  = 'core'   # kept verbatim\r\n")
    assert writer.plan_codex_edit(cfg, entry).replacement == after


def test_codex_repairs_remote_and_disabled_settings(home):
    cfg = writer.codex_config()
    cfg.parent.mkdir()
    before = (b'[mcp_servers.uoink]\nserverUrl = "old"\nhttpUrl = "old"\nheaders = { X = "old" }\n'
              b'disabled = true\nenabled = false\nstartup_timeout_sec = 20\n'
              b'[mcp_servers.other.headers]\nX = "keep"\n')
    cfg.write_bytes(before)
    server._connect_ai_client("codex")
    assert server._client_is_connected(cfg, "mcp_servers")
    servers = tomllib.loads(cfg.read_text(encoding="utf-8"))["mcp_servers"]
    assert {"serverUrl", "httpUrl", "headers", "disabled"}.isdisjoint(servers["uoink"])
    assert servers["uoink"]["enabled"] and servers["uoink"]["startup_timeout_sec"] == 20
    assert servers["other"] == {"headers": {"X": "keep"}}
    assert cfg.with_suffix(".toml.bak").read_bytes() == before


def test_codex_refuses_remote_headers_subtable(home):
    cfg = writer.codex_config()
    cfg.parent.mkdir()
    before = b'[mcp_servers.uoink]\ncommand = "old"\n[mcp_servers.uoink.headers]\nX = "keep"\n'
    cfg.write_bytes(before)
    with pytest.raises(writer.ConfigError, match="layout Uoink can't edit safely") as error:
        server._connect_ai_client("codex")
    assert error.value.http_status == 422
    assert cfg.read_bytes() == before and list(cfg.parent.iterdir()) == [cfg]


def test_malformed_toml_refusal(home, capsys):
    cfg = writer.codex_config()
    cfg.parent.mkdir()
    cfg.write_bytes(b'[unterminated')
    assert uoink_cli.main(["connect", "codex", "--write", "--yes"]) == 1
    assert "Nothing was changed" in capsys.readouterr().err
    assert list(cfg.parent.iterdir()) == [cfg] and cfg.read_bytes() == b'[unterminated'


def test_post_write_corruption_rolls_back_both_files(home, monkeypatch):
    cfg = writer.codex_config()
    cfg.parent.mkdir()
    cfg.write_bytes(b'option="original"\n')
    cfg.with_suffix(".toml.bak").write_bytes(b"previous backup")
    real = writer._verify_toml
    def corrupt_then_verify(item, edit):
        assert item.path.path == cfg and cfg.with_suffix(".toml.bak").read_bytes() == edit.original
        # An internal verification mismatch while our installed bytes are still on disk.
        edit.expected_toml["option"] = "different"
        real(item, edit)
    monkeypatch.setattr(writer, "_verify_toml", corrupt_then_verify)
    with pytest.raises(writer.ConfigError, match="verify"):
        server._connect_ai_client("codex")
    assert cfg.read_bytes() == b'option="original"\n'
    assert cfg.with_suffix(".toml.bak").read_bytes() == b"previous backup"


def test_detect_store_classic_cli_and_editors(home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    packages = home / "local/Packages"
    (packages / "OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0").mkdir(parents=True)
    def inventory():
        return {item["name"]:item for item in server._detect_ai_clients()}
    assert not inventory()["codex"]["installed"]
    writer.codex_config().parent.mkdir()
    assert inventory()["codex"]["label"] == "Codex" and inventory()["codex"]["installed"]
    for family, _, _ in apps.STORE.values():
        (packages / family).mkdir()
        (home / "registered").mkdir(exist_ok=True)
        (home / "registered" / family).touch()
    cli = home / "bin/claude.exe"
    cli.parent.mkdir()
    cli.touch()
    monkeypatch.setattr(uoink_connect, "_path_executable", lambda name: str(cli) if name == "claude" else None)
    for name in ("cursor", "vscode"):
        path = home / "programs" / apps.WINDOWS_EXE[name]
        path.parent.mkdir(parents=True)
        path.touch()
    image = home / "programs/WindowsApps/OpenAI.Codex_6.0_x64__2p2nqsd0c76g0/app/ChatGPT.exe"
    monkeypatch.setattr(apps, "process_images", lambda: [image, cli])
    agents = inventory()
    assert all(agents[name]["installed"] for name in ("claude-desktop","codex","claude-code","cursor","vscode"))
    assert agents["codex"]["label"] == "ChatGPT" and agents["codex"]["running"] and agents["claude-code"]["running"]
    assert not agents["claude-desktop"]["running"]
    assert writer.claude_desktop_paths() == [home / "roaming/Claude/claude_desktop_config.json"]
    assert server._connect_ai_client("codex")["action"] == "added" and inventory()["codex"]["connected"]
    cfg = writer.codex_config()
    cfg.write_text('[mcp_servers.uoink]\ncommand="unrelated"\nargs=[]\n')
    assert not inventory()["codex"]["connected"]


def test_linux_running_editors_and_terminal_client(home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    cli = home / "bin/claude"
    cli.parent.mkdir()
    cli.touch()
    monkeypatch.setattr(uoink_connect, "_path_executable", lambda name: str(cli) if name == "claude" else None)
    monkeypatch.setattr(apps, "process_images", lambda: [Path("claude"), Path("cursor"), Path("code")])
    agents = {row["name"]: row for row in server._detect_ai_clients()}
    for name in ("claude-code", "cursor", "vscode"):
        assert agents[name]["installed"] and agents[name]["running"]
        assert not agents[name]["can_restart"]


def test_claude_extension_is_separate_from_connected_config(home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    config = writer.claude_desktop_paths()[0]
    manifest = config.parent / "Claude Extensions/local.uoink/manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"uoink"}')
    agent = next(agent for agent in server._detect_ai_clients() if agent["name"] == "claude-desktop")
    assert agent["extension_installed"] and not agent["connected"]
    assert server._connect_ai_client("claude-desktop")["action"] == "extension_installed"
    assert uoink_cli.main(["connect", "claude-desktop", "--write", "--yes"]) == 0
    assert not config.exists()


def test_dashboard_claude_repair_uses_one_launcher(home, monkeypatch):
    config = uoink_connect.claude_config_path()
    config.parent.mkdir(parents=True)
    config.write_text('{"mcpServers":{"uoink":{"command":"old"}}}')
    launcher = str(home / "claude.exe")
    lookup = Mock(return_value=launcher)
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(uoink_connect, "_path_executable", lookup)
    monkeypatch.setattr(uoink_connect.subprocess, "run", run)

    result = server._connect_ai_client(" Claude-Code ")
    assert result == {"client": "claude-code", "label": "Claude Code", "config_path": str(config)}
    lookup.assert_called_once_with("claude")
    assert [call.args[0][:3] for call in run.call_args_list] == [
        [launcher, "mcp", "remove"], [launcher, "mcp", "add"]]


@pytest.mark.parametrize("client", ["claude-desktop", "codex"])
@pytest.mark.parametrize("action", ["open", "restart"])
def test_store_commands_are_scoped_to_app_image(home, monkeypatch, client, action):
    monkeypatch.setattr(sys, "platform", "win32")
    family, app, exe = apps.STORE[client]
    (home / "local/Packages" / family).mkdir(parents=True)
    (home / "registered").mkdir()
    (home / "registered" / family).touch()
    pkg, publisher = family.split("_")
    real = home / f"programs/WindowsApps/{pkg}_6.0_x64__{publisher}/app" / exe
    classic = home / "programs/WindowsApps/OpenAI.ChatGPT-Desktop_1_x64__2p2nqsd0c76g0" / exe
    monkeypatch.setattr(apps, "process_images", lambda:[classic, real, home / "elsewhere" / exe])
    run, launch = Mock(), Mock()
    monkeypatch.setattr(apps.subprocess, "run", run)
    monkeypatch.setattr(os, "startfile", launch, raising=False)
    monkeypatch.setenv("SystemRoot", str(home / "windows"))
    apps.operate(client, action)
    assert run.call_count == (action == "restart")
    if action == "restart":
        assert json.loads(run.call_args.kwargs["env"]["UOINK_RESTART_IMAGES"]) == [str(real)]
        assert "WaitForExit" in run.call_args.args[0][-1]
    launch.assert_called_once_with("shell:AppsFolder\\" + family + "!" + app)


def test_nonstore_and_mac_restart_commands(home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    exe = home / "local/Programs/Claude/Claude.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    start = Mock()
    monkeypatch.setattr(apps.subprocess, "Popen", start)
    apps.operate("claude-desktop", "open")
    assert start.call_args.args[0] == [str(exe)]
    monkeypatch.setattr(sys, "platform", "darwin")
    bundle = Path.home() / "Applications/Claude.app"
    bundle.mkdir(parents=True)
    monkeypatch.setattr(apps, "_bundle_paths", lambda _: [bundle])
    monkeypatch.setattr(apps, "process_images", Mock(side_effect=[[bundle / "Contents/MacOS/Claude"], []]))
    run = Mock()
    quit_app = Mock()
    monkeypatch.setattr(apps, "_quit_mac", quit_app)
    monkeypatch.setattr(apps.subprocess, "run", run)
    apps.operate("claude-desktop", "restart")
    quit_app.assert_called_once()
    assert quit_app.call_args.args[0] == str(bundle)
    verify, launch = [c.args[0] for c in run.call_args_list]
    assert verify[:4] == ["/usr/bin/codesign", "--verify", "--strict", "-R"]
    assert "com.anthropic.claudefordesktop" in verify[4] and verify[-1] == str(bundle)
    assert launch == ["/usr/bin/open", "-a", str(bundle)]


def test_previous_version_receipts_clear_by_client_across_restarts(home, monkeypatch):
    monkeypatch.setattr(server, "_settings_path", lambda: home / "settings.json")
    def record(name):
        server._record_setup_seen("client", name)
        assert receipts.flush(timeout=5)
    monkeypatch.setattr(server, "VERSION", "3.19.0")
    record("claude-ai")
    record("Cursor")
    monkeypatch.setattr(server, "VERSION", "3.20.0")
    apps.rotate_receipts(home, server.VERSION, server._atomic_write_text)
    assert apps.reconnect_ids(home) == {"claude-desktop", "cursor"}
    assert not receipts.evidence(home)[1]
    record("claude-desktop")
    apps.rotate_receipts(home, server.VERSION, server._atomic_write_text)
    assert apps.reconnect_ids(home) == {"cursor"}


def test_shared_engine_receipt_identifies_only_its_desktop_host(home, monkeypatch):
    import uoink_install_isolation as isolation
    monkeypatch.setattr(sys, "platform", "win32")
    root = home / "programs/WindowsApps"
    cli = home / "tools/codex.exe"
    desktop = root / "OpenAI.Codex_6.0_x64__2p2nqsd0c76g0/app/resources/codex.exe"
    monkeypatch.setattr(isolation, "_process_executable", lambda _: str(cli))
    assert apps.stdio_receipt_name("codex-mcp-client") == "codex-mcp-client"
    assert apps.stdio_receipt_name("codex-mcp-client", "ChatGPT") == "ChatGPT"
    monkeypatch.setattr(isolation, "_process_executable", lambda _: str(desktop))
    assert apps.stdio_receipt_name("codex-mcp-client") == "ChatGPT"
    assert apps.stdio_receipt_name("Cursor") == "Cursor"


def test_helper_transport_failure_tells_client_how_to_resume(home, monkeypatch):
    import urllib.error
    monkeypatch.setattr(server, "_current_token", lambda: "fixture")
    monkeypatch.setattr(server.urllib.request, "urlopen", Mock(side_effect=urllib.error.URLError("offline")))
    result = server._call_http_registry_tool("job_status", {})
    assert not result["ok"]
    assert "Open Uoink, wait for the dashboard, then try again" in result["error"]


def test_mac_more_apps_passes_the_settings_anchor_to_native_dashboard(home, monkeypatch):
    import uoink_splash as splash
    import helper.mac_ui as mac_ui
    from io import BytesIO
    monkeypatch.setattr(sys, "platform", "darwin")
    token = home / "fixture-token"
    token.write_text("fixture")
    monkeypatch.setattr(server._platform, "app_state_path", lambda *_: token)
    request = Mock(return_value=BytesIO(b'{"ok":true}'))
    monkeypatch.setattr(splash.urllib.request, "urlopen", request)
    splash._spawn_dashboard(server._install_isolation.helper_url("/dashboard#connect-ai"))
    assert json.loads(request.call_args.args[0].data)["connect_ai"] is True
    start = Mock()
    monkeypatch.setattr(server._platform, "mac_bundle_contents", lambda: home / "Contents")
    monkeypatch.setattr(mac_ui, "spawn", start)
    assert server._spawn_dashboard_window(reason="fixture", connect_ai=True)
    assert start.call_args.args[1].endswith("/dashboard#connect-ai")


def test_reconnect_and_app_actions_require_token(home):
    from tests.test_setup_status import request
    with HttpClient(home) as client:
        auth = {"X-Uoink-Token": client.TOKEN}
        for route in ("/agents/reconnect", "/agents/restart/codex"):
            assert request(client, route)[0] == 403
            assert request(client, route, auth)[0] == 200
        route = "/agents/restart/unknown"
        assert client.post({"action":"restart"}, path=route, token=None)[0] == 403
        assert client.post({"action":"restart"}, path=route)[0] == 400
        assert client.post({"action":"invalid"}, path="/agents/restart/codex")[0] == 400


def test_failed_quit_does_not_launch_another_instance(home, monkeypatch):
    import subprocess
    monkeypatch.setattr(sys, "platform", "win32")
    exe = home / "local/Programs/Claude/Claude.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    monkeypatch.setenv("SystemRoot", str(home / "windows"))
    monkeypatch.setattr(apps, "process_images", lambda: [exe])
    monkeypatch.setattr(apps.subprocess, "run", Mock(side_effect=subprocess.TimeoutExpired("quit", 9)))
    start = Mock()
    monkeypatch.setattr(apps.subprocess, "Popen", start)
    with pytest.raises(subprocess.TimeoutExpired):
        apps.operate("claude-desktop", "restart")
    start.assert_not_called()


def test_update_notice_disappears_after_chatgpt_reconnects(home, monkeypatch):
    monkeypatch.setattr(server, "_settings_path", lambda: home / "settings.json")
    monkeypatch.setattr(server, "_setup_clients", receipts.DetectionCache())
    monkeypatch.setattr(sys, "platform", "win32")
    (home / "local/Packages" / apps.STORE["codex"][0]).mkdir(parents=True)
    (home / "registered").mkdir()
    (home / "registered" / apps.STORE["codex"][0]).touch()
    server._connect_ai_client("codex")
    def record(name):
        server._record_setup_seen("client", name)
        assert receipts.flush(timeout=5)
    monkeypatch.setattr(server, "VERSION", "3.19.0")
    record("ChatGPT")
    monkeypatch.setattr(server, "VERSION", "3.20.0")
    apps.rotate_receipts(home, server.VERSION, server._atomic_write_text, startup=True)
    record("codex-mcp-client")
    [notice] = server._reconnect_notices()
    assert (notice["name"], notice["label"], notice["can_restart"]) == ("codex", "ChatGPT", True)
    record("ChatGPT")
    assert server._reconnect_notices() == []


def test_written_codex_launch_reads_first_save_with_helper_closed(home, monkeypatch):
    seed_library(home)
    env = isolated_env(home)
    for key in ("UOINK_ISOLATED_PROFILE","UOINK_ISOLATED_PORT"):
        monkeypatch.setenv(key, env[key])
    monkeypatch.setattr(server._install_isolation, "child_argv", lambda: [
        "--isolated-profile", env["UOINK_ISOLATED_PROFILE"], "--isolated-port", env["UOINK_ISOLATED_PORT"]])
    writer.codex_config().parent.mkdir(exist_ok=True)
    server._connect_ai_client("codex")
    entry = tomllib.loads(writer.codex_config().read_text(encoding="utf-8"))["mcp_servers"]["uoink"]
    with StdioClient([entry["command"], *entry["args"]], home, env | entry["env"]) as client:
        assert "result" in client.initialize()
        assert len(client.request(2, "tools/list")["result"]["tools"]) == 36
        result = client.request(3, "tools/call", {"name":"search_clips","arguments":{"query":"deterministic"}})
        assert "m2-wire" in str(result) and not result["result"].get("isError")

