"""Regression tests for the v3.2.1 splash hotfix.

Run: python tests/test_splash_hotfix.py
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import uoink_splash  # noqa: E402


def _assert(cond, msg):
    if not cond:
        raise AssertionError(msg)


class FakeWindow:
    def __init__(self):
        self.calls = []

    def destroy(self):
        self.calls.append("destroy")

    def close(self):
        self.calls.append("close")

    def minimize(self):
        self.calls.append("minimize")


def test_js_api_close_destroys_window_and_preserves_unfinished_setup():
    fake = FakeWindow()
    with tempfile.TemporaryDirectory() as d:
        with patch.object(uoink_splash, "_data_root", return_value=Path(d)):
            api = uoink_splash.JsApi()
            api.attach(fake)
            api.close()
        sentinel = Path(d) / uoink_splash.COMPLETE
        time.sleep(0.2)
        _assert(api._dismissed is True, "close should mark the splash dismissed")
        _assert(not sentinel.exists(), "closing unfinished setup must leave it available")
        _assert(fake.calls == ["destroy"], f"close should destroy, got {fake.calls}")
        api.close()
        time.sleep(0.1)
        _assert(fake.calls == ["destroy"], "close should be idempotent")
    print("ok  JsApi.close: leaves setup unfinished + destroys window + idempotent")


def test_splash_copy_and_dismiss_order():
    html = (Path(__file__).resolve().parent.parent
            / "assets" / "splash" / "index.html").read_text(encoding="utf-8")
    _assert("Click the rust U" not in html, "old pre-positioning-lock copy remains")
    _assert("Save your first video" in html and "Connect your AI" in html,
            "setup must guide the first capture and AI connection")
    dismiss_src = html.split("function dismiss()", 1)[1].split(
        "async function openLastYoutube", 1)[0]
    _assert(dismiss_src.index("native.close") < dismiss_src.index("native.minimize"),
            "dismiss should prefer native.close over native.minimize")
    _assert('event.key === "Escape"' in html, "Escape-to-dismiss missing")
    print("ok  splash HTML: setup steps + close-before-minimize dismiss")


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_legacy_marker_skips_splash_before_migration(tmp_path, monkeypatch, platform):
    from helper import mac_ui

    (tmp_path / ".first-run-done").touch()
    monkeypatch.setattr(uoink_splash, "_data_root", lambda: tmp_path)
    monkeypatch.setattr(uoink_splash.sys, "platform", platform)
    monkeypatch.setattr(mac_ui, "watch_parent", lambda: None)
    monkeypatch.setitem(sys.modules, "webview", ModuleType("webview"))
    monkeypatch.setattr(uoink_splash, "_helper_health_ok", lambda: pytest.fail("splash tried to open"))
    assert uoink_splash.main() == 0


def test_legacy_marker_suppresses_spawn_until_uninstall(tmp_path):
    import server
    import uoink_setup_status as setup

    complete = tmp_path / setup.COMPLETE
    assert server._splash_should_spawn(complete)
    (tmp_path / ".first-run-done").touch()
    assert not server._splash_should_spawn(complete)
    complete.touch()
    setup.reset(tmp_path)
    assert server._splash_should_spawn(complete)


@pytest.mark.parametrize("startup", [True, False], ids=["helper-first", "stdio-first"])
def test_upgrade_migrates_old_version_before_rotating_receipts(tmp_path, startup):
    import json
    import server
    import uoink_client_apps as apps
    import uoink_setup_status as setup

    old = tmp_path / ".first-run-done"
    old.write_text("3.18.1\n")
    receipts = tmp_path / setup.FILENAME
    receipts.write_text('{"clients":{"Cursor":123}}')
    apps.rotate_receipts(tmp_path, "3.19.0", server._atomic_write_text, startup=startup)
    complete = tmp_path / setup.COMPLETE
    assert complete.read_text().strip() == "3.18.1"
    assert json.loads(receipts.read_text())["previous_version"] == "3.18.1"
    assert apps.reconnect_ids(tmp_path) == {"cursor"}

    old.write_text("2.0.0")
    apps.rotate_receipts(tmp_path, "3.19.0", server._atomic_write_text, startup=True)
    assert complete.read_text().strip() == "3.18.1"


def test_startup_migrates_unversioned_marker_even_with_current_history(tmp_path):
    import server
    import uoink_client_apps as apps
    import uoink_setup_status as setup

    (tmp_path / ".first-run-done").write_bytes(b"\xff")
    (tmp_path / setup.FILENAME).write_text('{"helper_version":"3.19.0"}')
    apps.rotate_receipts(tmp_path, "3.19.0", server._atomic_write_text, startup=True)
    assert (tmp_path / setup.COMPLETE).is_file()


@pytest.mark.parametrize("already_migrated", [False, True])
def test_deleting_setup_marker_after_migration_brings_setup_back(tmp_path, already_migrated):
    import server
    import uoink_setup_status as setup

    complete = tmp_path / setup.COMPLETE
    legacy = tmp_path / setup.LEGACY_COMPLETE
    legacy.write_text("3.18.1\n")
    if already_migrated:
        complete.write_text("3.19.0\n")
    assert setup.setup_complete(complete)
    setup.migrate_legacy_completion(tmp_path, server._atomic_write_text)
    assert complete.read_text().strip() == ("3.19.0" if already_migrated else "3.18.1")
    complete.unlink()
    setup.migrate_legacy_completion(tmp_path, server._atomic_write_text)
    assert not setup.setup_complete(complete)


def test_legacy_cleanup_retries_after_locked_marker(tmp_path, monkeypatch):
    import server
    import uoink_setup_status as setup

    legacy = tmp_path / setup.LEGACY_COMPLETE
    complete = tmp_path / setup.COMPLETE
    legacy.write_text("3.18.1")
    unlink = Path.unlink
    with monkeypatch.context() as patcher:
        def locked(path, *args, **kwargs):
            if path == legacy:
                assert complete.read_text().strip() == "3.18.1"
                raise PermissionError("locked")
            return unlink(path, *args, **kwargs)

        patcher.setattr(Path, "unlink", locked)
        setup.migrate_legacy_completion(tmp_path, server._atomic_write_text)
    assert complete.is_file() and legacy.is_file()
    setup.migrate_legacy_completion(tmp_path, server._atomic_write_text)
    assert complete.is_file() and not legacy.exists()


def main():
    test_js_api_close_destroys_window_and_preserves_unfinished_setup()
    test_splash_copy_and_dismiss_order()
    print("\nALL SPLASH HOTFIX TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
