"""Offline general doctor. No server startup, credentials, OS prompts or network."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import index
import uoink_install_isolation as isolation
from uoink_core import doctor


@pytest.fixture
def profile(tmp_path, monkeypatch):
    root = tmp_path / "private-folder"
    root.mkdir()
    with isolation.bound_isolation(profile=root, port=int(os.getenv("UOINK_ISOLATED_PORT", "18126"))) as binding:
        binding.output_dir.mkdir()
        monkeypatch.setenv("UOINK_OUTPUT_DIR", str(tmp_path / "wrong-folder"))
        monkeypatch.setenv("UOINK_YOUTUBE_API_KEY", "private-value")
        monkeypatch.setattr(doctor, "_media", lambda name: str(tmp_path / name))

        def invoke(argv, deadline):
            if "--help" in argv:
                return b"usage: uoink"
            if "--version" in argv:
                return b"2026.01.02\n"
            return (Path(argv[0]).name + " version 7.1 private-value").encode()

        monkeypatch.setattr(doctor, "_invoke", invoke)
        yield binding


def rows(result):
    assert doctor.exit_code(result) == (0 if result["ok"] else 1)
    if not result["ok"]:
        assert result["code"] == "doctor_failed" and result["error"]
    checks = {c["id"]: c for c in result["checks"]}
    assert len(checks) == len(result["checks"])
    for check in checks.values():
        assert check["status"] in ("ok", "warning", "error", "skipped", "unknown")
        assert check["message"] and check["label"]
        if check["status"] != "ok":
            assert check["fix"]
    for rendered in (json.dumps(result, allow_nan=False), doctor.format_text(result)):
        assert "private-value" not in rendered and "private-folder" not in rendered
        assert str(Path.home()) not in rendered
    return checks


def test_read_only_fresh_profile_and_effective_consent(profile, monkeypatch):
    settings = {"output_dir": "private-folder", "research_network_sources": ["youtube", "private-value"],
                "fxtwitter_thread_lookup": True, "fxtwitter_enrichment_enabled": False,
                "scrapecreators_key": "private-value", "relay_token": "private-value",
                "agent_default_detail": "private-value"}
    path = profile.profile / "settings.json"
    path.write_text(json.dumps(settings))
    before = list(profile.profile.rglob("*"))
    result = doctor.run()
    check = rows(result)
    assert result["ok"] and result["isolated"]
    assert result["version"] == (doctor._APP / "VERSION").read_text().strip()
    assert "this process" in check["output"]["message"].lower()
    assert check["output"]["status"] == "ok"
    assert check["library"]["status"] == "skipped"
    assert check["helper"]["status"] == "warning"
    assert "YouTube" in check["research"]["message"] and "Research network sources" in check["research"]["fix"]
    assert "off" in check["x_threads"]["message"]
    assert "present" in check["youtube_api"]["message"]
    assert check["credentials"]["status"] == "skipped"
    assert list(profile.profile.rglob("*")) == before and json.loads(path.read_text()) == settings


def test_tool_invocations_report_only_verified_versions(profile, monkeypatch):
    calls = []

    def fake(cmd, deadline):
        calls.append(cmd)
        assert time.monotonic() < deadline
        if "--help" in cmd:
            assert str(doctor._APP / "uoink_cli.py") in cmd and str(profile.profile) in cmd
            return b"usage: uoink"
        if "--version" in cmd:
            assert cmd[0] == sys.executable and "yt_dlp" in cmd and "--ignore-config" in cmd
            return b"private-value"
        if Path(cmd[0]).name == "ffprobe":
            raise subprocess.TimeoutExpired(cmd, 1, stderr=b"private-value")
        return b"ffmpeg version 7.1 private-value"

    monkeypatch.setattr(doctor, "_invoke", fake)
    check = rows(doctor.run())
    assert len(calls) == 4
    assert check["cli"]["status"] == "ok"
    assert check["yt_dlp"]["status"] == "error"
    assert "7.1" in check["ffmpeg"]["message"]
    assert check["ffprobe"]["status"] == "error" and "timed out" in check["ffprobe"]["message"]


def test_child_is_killed_and_timeout_does_not_wait_for_process_exit():
    start = time.monotonic()
    with pytest.raises((subprocess.TimeoutExpired, TimeoutError)):
        doctor._invoke([sys.executable, "-B", "-c", "import time; time.sleep(15)"], start + .3)
    assert time.monotonic() - start < 3


def test_hung_output_is_bounded_and_repeated_checks_share_limit(profile, monkeypatch):
    release = threading.Event()
    started = []

    def slow(path):
        started.append(path)
        release.wait(5)
        return True

    monkeypatch.setattr(doctor.storage, "_is_writable_dir", slow)
    start = time.monotonic()
    try:
        for _ in range(2):
            result = doctor.run(timeout=.15, total_timeout=1)
            check = rows(result)
            assert not result["ok"] and check["output"]["status"] == "error"
            assert "timed out" in check["output"]["message"]
            assert check["ffmpeg"]["status"] == "ok"
        assert time.monotonic() - start < 2 and started == [profile.output_dir]
    finally:
        release.set()


def test_total_budget_bounds_multiple_hung_children(profile, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(doctor, "_invoke", lambda *_: release.wait(5))
    start = time.monotonic()
    try:
        result = doctor.run(timeout=4, total_timeout=.2)
        check = rows(result)
        assert time.monotonic() - start < 1.5
        assert not result["ok"] and check["cli"]["status"] == "error"
        assert check["yt_dlp"]["status"] in ("error", "skipped")
    finally:
        release.set()


def test_missing_output_is_not_created_and_bad_settings_fail_closed(profile):
    profile.output_dir.rmdir()
    (profile.profile / "settings.json").write_text("private-value")
    check = rows(doctor.run())
    assert check["settings"]["status"] == check["output"]["status"] == "error"
    assert check["research"]["status"] == "unknown"
    assert not profile.output_dir.exists()


def test_shared_cooldown_and_no_secret_or_path_echo(profile):
    (profile.profile / "youtube-pacer.json").write_text(json.dumps(
        {"reason": "bot_check", "until": time.time() + 100, "hits": [], "detail": "private-value"}))
    (profile.profile / "helper-recovery.json").write_text(json.dumps(
        {"status": "crash_loop", "reason": "private-value"}))
    check = rows(doctor.run())
    assert check["cooldown"]["status"] == "warning" and "bot" in check["cooldown"]["message"].lower()
    assert check["recovery"]["status"] == "error"


def test_read_only_index_and_missing_file(profile):
    path = profile.profile / "index.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE schema_version(version INTEGER)")
        db.execute("INSERT INTO schema_version VALUES (?)", (index.latest_schema_version(),))
        db.execute("CREATE TABLE yoinks(corpus_path TEXT, deleted_at TEXT)")
        db.execute("INSERT INTO yoinks VALUES (?, NULL)", (str(profile.output_dir / "private-value"),))
        db.execute("INSERT INTO yoinks VALUES ('removed', '2026-01-01')")
        db.commit()
    before = {p.name: p.stat().st_mtime_ns for p in profile.profile.iterdir() if p.is_file()}
    check = rows(doctor.run())
    assert check["library"]["status"] == "ok"
    assert check["integrity"]["status"] == "error" and "1 of 1" in check["integrity"]["message"]
    assert {p.name: p.stat().st_mtime_ns for p in profile.profile.iterdir() if p.is_file()} == before
    (profile.output_dir / "private-value").write_text("test")
    assert rows(doctor.run())["integrity"]["status"] == "ok"


def test_outdated_schema_is_not_upgraded(profile):
    path = profile.profile / "index.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE schema_version(version INTEGER)")
    before = path.read_bytes()
    assert rows(doctor.run())["library"]["status"] == "error"
    assert path.read_bytes() == before


def test_profile_mismatch_does_not_fall_back(profile, monkeypatch):
    touched = []
    monkeypatch.setattr(doctor.storage, "_is_writable_dir", lambda p: touched.append(p))
    result = doctor.run(SimpleNamespace(DATA_ROOT=profile.profile.parent, PORT=profile.port))
    assert not result["ok"] and rows(result)["isolation"]["status"] == "error"
    assert not touched


def test_helper_heartbeat_is_local_and_redacted(profile):
    server = SimpleNamespace(DATA_ROOT=profile.profile, PORT=profile.port, DESKTOP_ROOT=profile.output_dir,
                             _heartbeat_payload=lambda: {"freshness": {"state": "stale"}, "error": "private-value"})
    check = rows(doctor.run(server))
    assert check["helper"]["status"] == "ok"
    assert check["heartbeat"]["status"] == "error"


def test_macos_bundle_shadowed_command_and_detached_guidance(profile, monkeypatch):
    contents = profile.profile / "Test.app" / "Contents"
    launcher = contents / "Helpers" / "uoink"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("test")
    launcher.chmod(0o755)
    monkeypatch.setattr(doctor, "_PLATFORM", "darwin")
    monkeypatch.setattr(doctor._platform, "mac_bundle_contents", lambda: contents)
    monkeypatch.setattr(doctor.shutil, "which", lambda _: str(profile.profile / "private-value"))
    monkeypatch.setattr(doctor, "_interactive", lambda: False)
    check = rows(doctor.run())
    assert check["launcher"]["status"] == "ok"
    assert check["path"]["status"] == "warning"
    assert check["launchd"]["status"] == "unknown"
    assert "detached" in check["launchd"]["message"].lower()
    assert "Privacy & Security" in check["launchd"]["fix"]
    monkeypatch.setattr(doctor.shutil, "which", lambda _: str(launcher))
    assert rows(doctor.run())["path"]["status"] == "ok"


def test_bad_identity_never_reports_alive(profile):
    profile.identity_path.write_text(json.dumps({"mode": isolation.ISOLATION_MODE, "port": profile.port + 1,
                                                "script": "private-value", "profile": "private-folder"}))
    check = rows(doctor.run())
    assert check["helper"]["status"] == "error"


def test_report_explains_agent_defaults_and_privacy_override(profile, monkeypatch):
    monkeypatch.setenv("UOINK_USAGE_SHARING", "0")
    (profile.profile / "settings.json").write_text(json.dumps({
        "agent_default_detail": "light", "agent_page_capture": "public", "usage_sharing": True,
        "fxtwitter_thread_lookup": True, "fxtwitter_enrichment_enabled": True,
        "scrapecreators_agent_calls_enabled": True, "scrapecreators_enabled": False,
    }))
    check = rows(doctor.run())
    assert "light" in check["agent_saves"]["message"] and "public" in check["agent_saves"]["message"]
    assert "off" in check["usage"]["message"]
    assert "lookup is on" in check["x_threads"]["message"]
    assert "Agent calls off" in check["scrapecreators"]["message"]
    assert "Python " in check["cli"]["message"] and "uoink_cli.py" in check["cli"]["message"]


def test_malformed_pacer_does_not_report_no_delay(profile):
    (profile.profile / "youtube-pacer.json").write_text('{"until":"private-value"}')
    check = rows(doctor.run())
    assert check["cooldown"]["status"] == "unknown"


def test_late_probe_is_not_a_success_if_collected_after_its_deadline():
    checks = doctor._Checks(.05, 1)
    collect = checks.start("late", "Probe", "Retry.", lambda _: time.sleep(.1) or True)
    time.sleep(.2)
    assert collect() is None and checks.rows[0]["status"] == "error"


def test_failed_thread_start_can_be_retried(profile, monkeypatch):
    def fail(thread):
        raise RuntimeError("private-value")

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", fail)
        result = doctor.run()
        assert not result["ok"] and rows(result)["isolation"]["status"] == "error"
    assert doctor.run()["ok"]


def test_isolated_settings_do_not_override_profile_output(profile, monkeypatch):
    seen = []
    monkeypatch.setattr(doctor.storage, "_is_writable_dir", lambda p: seen.append(p) or False)
    check = rows(doctor.run())
    assert seen == [profile.output_dir] and check["output"]["status"] == "error"


def test_legacy_desktop_or_custom_output_without_fallback(tmp_path, monkeypatch):
    desktop = tmp_path / "Desktop"
    legacy = desktop / "Yoink"
    legacy.mkdir(parents=True)
    monkeypatch.setattr(doctor._platform, "desktop_dir", lambda: desktop)
    monkeypatch.delenv("UOINK_OUTPUT_DIR", raising=False)
    monkeypatch.delenv("YOINK_OUTPUT_DIR", raising=False)
    assert doctor._output(tmp_path, None, None, {}, time.monotonic() + 3) == (legacy, "legacy Desktop", True)
    selected = tmp_path / "private-folder"
    monkeypatch.setenv("UOINK_OUTPUT_DIR", str(selected))
    target, source, ok = doctor._output(tmp_path, None, None, {}, time.monotonic() + 3)
    assert target == selected and source == "environment" and not ok and not target.exists()


def test_child_timeout_never_keeps_cli_alive(profile):
    code = """
import sys, time
from uoink_core import doctor
doctor._media = lambda name: name
doctor._invoke = lambda *args: time.sleep(30)
doctor.storage._is_writable_dir = lambda path: time.sleep(30)
result = doctor.run(timeout=.2, total_timeout=1)
assert not result['ok']
assert not {'server', 'torch', 'keyring', 'faster_whisper', 'yt_dlp'} & set(sys.modules)
"""
    completed = subprocess.run([sys.executable, "-B", "-c", code], cwd=doctor._APP,
                               stdin=subprocess.DEVNULL, capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=6)
    assert completed.returncode == 0, completed.stderr


def test_active_index_keeps_committed_content_and_ignores_uncommitted_changes(profile):
    path = profile.profile / "index.db"
    file = profile.output_dir / "saved.md"
    file.write_text("private-value")
    with index.Index.open(path) as db:
        db.upsert_yoink({"video_id": "abcdefghijk", "slug": "saved", "title": "private-value",
                         "source_type": "video", "yoinked_at": "2026-01-01",
                         "corpus_path": str(file), "sidecar_path": str(file.with_suffix(".json"))}, content="")
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("UPDATE yoinks SET corpus_path = 'private-value'")
            result = doctor.run()
            assert rows(result)["integrity"]["status"] == "ok" and result["ok"]
            assert writer.in_transaction
    assert file.read_text() == "private-value"


def test_mac_binary_missing_or_not_on_path(profile, monkeypatch):
    monkeypatch.setattr(doctor, "_PLATFORM", "darwin")
    monkeypatch.setattr(doctor._platform, "mac_bundle_contents", lambda: profile.profile / "Contents")
    monkeypatch.setattr(doctor.shutil, "which", lambda _: None)
    check = rows(doctor.run())
    assert check["launcher"]["status"] == "error" and check["path"]["status"] == "warning"
    assert "Install the uoink command" in check["path"]["fix"]


def test_wrong_version_and_missing_executable_are_actionable(profile, monkeypatch):
    server = SimpleNamespace(DATA_ROOT=profile.profile, PORT=profile.port, DESKTOP_ROOT=profile.output_dir,
                             VERSION="private-value", _heartbeat_payload=lambda: {"freshness": {"state": "fresh"}})
    def missing(name):
        raise FileNotFoundError("private-value")

    monkeypatch.setattr(doctor, "_media", missing)
    result = doctor.run(server)
    check = rows(result)
    assert result["version"] is None and check["cli"]["status"] == "error"
    assert check["ffmpeg"]["status"] == check["ffprobe"]["status"] == "error"
    assert check["heartbeat"]["status"] == "ok"


def test_damaged_or_missing_isolated_profile_does_not_pass_as_empty(profile, monkeypatch):
    missing = profile.profile / "private-value"
    broken = isolation.IsolationBinding(missing, profile.port)
    monkeypatch.setattr(isolation, "current_binding", lambda: broken)
    assert rows(doctor.run())["isolation"]["status"] == "error"
    assert not missing.exists()


def test_scheduler_recovery_wait_is_visible(profile):
    (profile.profile / "helper-recovery.json").write_text('{"status":"backoff","reason":"private-value"}')
    assert rows(doctor.run())["recovery"]["status"] == "warning"


def test_no_files_is_not_evidence_of_file_integrity(profile):
    with index.Index.open(profile.profile / "index.db"):
        pass
    assert rows(doctor.run())["integrity"]["status"] == "skipped"


def test_child_environment_is_private(monkeypatch):
    observed = []
    monkeypatch.setenv("FFREPORT", "private-value")
    monkeypatch.setenv("UOINK_YOUTUBE_API_KEY", "private-value")

    def fail(cmd, **kwargs):
        observed.append(kwargs)
        raise OSError("private-value")

    monkeypatch.setattr(subprocess, "Popen", fail)
    with pytest.raises(OSError):
        doctor._invoke([sys.executable, "--version"], time.monotonic() + 1)
    options, = observed
    assert "FFREPORT" not in options["env"] and "UOINK_YOUTUBE_API_KEY" not in options["env"]
    assert options["stdin"] == options["stderr"] == subprocess.DEVNULL and not options.get("shell")


def test_cli_path_and_version_probe_survives_localized_help(profile, monkeypatch):
    monkeypatch.setattr(doctor, "_invoke", lambda *_: b"utilisation : uoink [-h]")
    check = rows(doctor.run())
    assert check["cli"]["status"] == "ok" and "interpreter" in check["cli"]["message"]


def test_mac_path_and_output_are_independently_bounded(profile, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(doctor, "_PLATFORM", "darwin")
    monkeypatch.setattr(doctor._platform, "mac_bundle_contents", lambda: None)
    monkeypatch.setattr(doctor.shutil, "which", lambda _: release.wait(5))
    try:
        check = rows(doctor.run(timeout=.2, total_timeout=2))
        assert check["path"]["status"] == "error" and "timed out" in check["path"]["message"]
        assert check["output"]["status"] == "ok" and check["launcher"]["status"] == "skipped"
    finally:
        release.set()


@pytest.mark.parametrize("platform, tty, dashboard, limits, slow_allowed", [
    ("darwin", False, False, {}, True),
    ("darwin", True, False, {}, False),
    ("darwin", True, True, {}, False),
    ("darwin", False, True, {}, True),
    ("win32", False, False, {}, False),
    ("linux", False, False, {}, False),
    ("darwin", False, False, {"timeout": 1}, False),
    ("darwin", False, False, {"total_timeout": 2}, False),
])
def test_slow_python_probes_only_get_extra_time_in_unattended_mac_processes(
        profile, monkeypatch, platform, tty, dashboard, limits, slow_allowed):
    """A working yt-dlp took over seven seconds with launchd's Background priority."""
    monkeypatch.setattr(doctor, "_PLATFORM", platform)
    monkeypatch.setattr(doctor, "_interactive", lambda: tty)
    monkeypatch.setattr(doctor._platform, "mac_bundle_contents", lambda: None)
    backend = SimpleNamespace(DATA_ROOT=profile.profile, PORT=profile.port,
                              DESKTOP_ROOT=profile.output_dir,
                              _heartbeat_payload=lambda: {"freshness": {"state": "fresh"}})
    original = doctor._invoke
    windows = {}

    def slow_python(argv, deadline):
        if argv[0] == sys.executable:
            name = "cli" if "--help" in argv else "yt_dlp"
            windows[name] = deadline - time.monotonic()
            if windows[name] < 7.5:
                raise subprocess.TimeoutExpired(argv, windows[name])
        else:
            windows[Path(argv[0]).stem] = deadline - time.monotonic()
        return original(argv, deadline)

    output = doctor._output

    def check_folder(root, binding, server, settings, deadline):
        windows["output"] = deadline - time.monotonic()
        return output(root, binding, server, settings, deadline)

    monkeypatch.setattr(doctor, "_invoke", slow_python)
    monkeypatch.setattr(doctor, "_output", check_folder)
    check = rows(doctor.run(backend if dashboard else None, **limits))
    for name in ("cli", "yt_dlp"):
        assert check[name]["status"] == ("ok" if slow_allowed else "error")
        if slow_allowed:
            assert 7.5 < windows[name] <= 15
        else:
            assert "timed out" in check[name]["message"]
            assert windows[name] <= min(limits.get("timeout", 3), limits.get("total_timeout", 8))
    for name in ("output", "ffmpeg", "ffprobe"):
        assert windows[name] <= 3 and check[name]["status"] == "ok"


@pytest.mark.parametrize("env_only", [False, True])
def test_python_probe_inherits_only_the_selected_isolation_and_offline_policy(tmp_path, monkeypatch, env_only):
    root = tmp_path / "isolated"
    root.mkdir()
    monkeypatch.setenv("UOINK_YOUTUBE_API_KEY", "private-value")
    monkeypatch.setenv("UOINK_USAGE_SHARING", "1")
    monkeypatch.setenv("UOINK_DISABLE_AVAILABILITY_CHECK", "0")
    code = "import os, json; print(json.dumps({k:v for k,v in os.environ.items() if k.startswith('UOINK_')}))"
    with isolation.bound_isolation(profile=root, port=int(os.getenv("UOINK_ISOLATED_PORT", "18126"))) as binding:
        if env_only:
            monkeypatch.setattr(isolation, "current_binding", lambda: None)
        data = doctor._invoke([sys.executable, "-B", "-S", "-c", code], time.monotonic() + 5)
        assert json.loads(data) == {
            **isolation.child_environ(binding), "UOINK_USAGE_SHARING": "0",
            "UOINK_DISABLE_AVAILABILITY_CHECK": "1",
        }
