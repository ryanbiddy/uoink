"""A failed channel refresh must not erase the last research observation."""
import pytest

import research
import server
from tests.test_youtube_metadata import CHANNEL, VIDEO, google, video


@pytest.mark.parametrize("mode", ["quota", "hidden", "zero"])
def test_channel_refresh_distinguishes_failure_from_unknown(tmp_path, google, monkeypatch, mode):
    replies, _ = google
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "_read_settings", lambda: {"research_network_sources": ["youtube"]})
    monkeypatch.setattr(server, "_list_import_in_library", lambda _: False)
    monkeypatch.setattr(server, "_research_ytsearch", lambda q, n: {
        "entries": [{"id": VIDEO, "title": "Tides"}]})
    run = research.create_run(tmp_path, {"question": "Tides", "source_kinds": ["youtube"]})
    args = {"run_id": run["run_id"], "queries": ["tide tables"]}
    replies.extend([(200, {"items": [video()]}), (200, {"items": [{
        "id": CHANNEL, "statistics": {"subscriberCount": "2000", "hiddenSubscriberCount": False}}]})])
    assert server._research_discover(args)["candidates"][0]["outlier_score"] == 1.25
    refreshed = video()
    refreshed["statistics"]["viewCount"] = "9000"
    replies.append((200, {"items": [refreshed]}))
    if mode == "quota":
        replies.append((403, {"error": {"errors": [{"reason": "quotaExceeded"}]}}))
    else:
        replies.append((200, {"items": [{"id": CHANNEL, "statistics": {
            "hiddenSubscriberCount": mode == "hidden", "subscriberCount": "0"}}]}))
    result = server._research_discover(args)
    row, = result["candidates"]
    if mode == "quota":
        assert result["errors"][0]["code"] == "api_quota"
        expected = (2500, 2000, 1.25)
    elif mode == "hidden":
        assert not result["errors"]
        expected = (9000, None, None)
    else:
        assert not result["errors"]
        expected = (9000, 0, 9.0)
    assert (row["signals"]["view_count"], row["signals"]["subscribers"], row["outlier_score"]) == expected
