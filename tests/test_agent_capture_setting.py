"""The owner chooses agent defaults. Other settings writers must preserve them."""
import json

import pytest

import server
from tests.test_page_site_policy import _handler


@pytest.fixture
def owner(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(server, "_settings_path", lambda: path)
    for service in ("anthropic", "scrapecreators"):
        monkeypatch.setattr(server, "_get_saved_" + service + "_key", lambda: "")
    return _handler(server), path


def test_owner_can_change_video_default_and_only_owner_writes_it(owner):
    handler, path = owner
    initial = server._read_settings()
    assert server._public_settings(initial)["agent_default_detail"] == "light"
    for value in ("full", "light"):
        stale = server._read_settings()
        handler._handle_settings_post_locked({"agent_default_detail": value})
        status, data = handler._send_json.call_args.args
        assert status == 200 and data["settings"]["agent_default_detail"] == value
        server._write_settings(stale)
        assert json.loads(path.read_text("utf-8"))["agent_default_detail"] == value
        assert server._public_settings()["agent_default_detail"] == value
    handler.headers.pop("Origin")
    handler._handle_settings_post_locked({"agent_default_detail": "full"})
    status, data = handler._send_json.call_args.args
    assert status == 403 and data["code"] == "consent_required"
    assert server._read_settings()["agent_default_detail"] == "light"


@pytest.mark.parametrize("choice", [True, 1, None, "captions", "FULL", {}, []])
def test_bad_default_cannot_save_other_changes(owner, choice):
    handler, path = owner
    handler._handle_settings_post_locked({"agent_default_detail": choice, "youtube_pace_seconds": 34})
    assert handler._send_json.call_args.args[0] == 400
    assert not path.exists()
