"""The playlist monitor tool refuses values its schema does not allow."""
import pytest

import index
import server
import uoink_mcp_tools as tools

URL = "https://www.youtube.com/playlist?list=PLabcdefghijklmnop"


@pytest.fixture
def idx(tmp_path, monkeypatch):
    with index.Index.open(tmp_path / "index.db") as db:
        monkeypatch.setattr(tools, "_backend", server)
        monkeypatch.setattr(server, "_get_index", lambda: db)
        yield db


def rows(idx):
    return idx._conn.execute("SELECT COUNT(*) FROM monitored_playlists").fetchone()[0]


@pytest.mark.parametrize("field,value", [
    ("name", 5), ("name", {"a": 1}), ("name", ["x"]),
    ("poll_interval_min", "x"), ("poll_interval_min", "60"),
    ("poll_interval_min", 2.9), ("poll_interval_min", True), ("poll_interval_min", False),
])
def test_wrong_types_are_refused_before_a_row_exists(idx, field, value):
    result = tools.add_monitored_playlist({"playlist_url": URL, field: value})
    assert result == {"ok": False, "code": "invalid_arguments", "error": result["error"]}
    assert result["error"].startswith(field + " must be")
    assert rows(idx) == 0


def test_optional_fields_and_the_minimum_interval_still_work(idx):
    first = tools.add_monitored_playlist({"playlist_url": URL, "name": None, "poll_interval_min": None})
    assert first["ok"] and first["playlist"]["poll_interval_min"] == 15
    again = tools.add_monitored_playlist({"playlist_url": URL, "name": "Talks", "poll_interval_min": 60})
    assert again["ok"] and again["playlist"]["id"] == first["playlist"]["id"]
    assert rows(idx) == 1
