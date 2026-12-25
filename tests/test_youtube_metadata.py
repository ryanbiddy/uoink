"""Offline Google transport fixtures and ordinary capture/check coverage."""
import io
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import research
import uoink_cli as cli
from tests import test_transcript_only_capture as capture
from tests.test_transcript_only_capture import env

VIDEO = "fixture0001"
MISSING = "fixture0002"
CHANNEL = "UC" + "a" * 22
KEY = "only-a-fixture"

def video(ident=VIDEO):
    return {"id": ident, "snippet": {"title": "Tides", "channelId": CHANNEL,
            "channelTitle": "Harbor", "publishedAt": "2025-04-05T06:00:00Z"},
            "statistics": {"viewCount": "2500"}, "contentDetails": {"duration": "PT1H3M4S"}}


@pytest.fixture
def google(monkeypatch):
    import http.client
    calls = []
    replies = []
    class Connection:
        def __init__(self, host, timeout):
            assert host == "youtube.googleapis.com" and 0 < timeout <= 20

        def request(self, method, path, headers):
            parts = urlsplit(path)
            assert method == "GET" and KEY not in path
            assert headers["X-Goog-Api-Key"] == KEY
            calls.append((parts.path, parse_qs(parts.query)["id"][0].split(",")))

        def getresponse(self):
            status, body = replies.pop(0)
            if isinstance(body, Exception):
                raise body
            stream = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
            stream.status = status
            return stream

        def close(self):
            pass
    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    monkeypatch.setenv("UOINK_YOUTUBE_API_KEY", KEY)
    return replies, calls


def check(ids, limit=50):
    return cli.check_links(["https://youtu.be/" + ident for ident in ids], max_lookups=limit,
                           load_backend=lambda: pytest.fail("API lookup entered the scraping backend"))


def test_check_batches_before_scrape_pause_and_preserves_unknown(google):
    replies, calls = google
    replies.extend([(200, {"items": [video()]}), (200, {"items": [
        {"id": CHANNEL, "statistics": {"hiddenSubscriberCount": False, "subscriberCount": "100"}}]})])
    result = check([VIDEO, MISSING, VIDEO, "fixture0003"], limit=2)
    first, absent, alias, over = result["results"]
    assert first["metadata_source"] == "youtube_data_api"
    assert (first["title"], first["channel"], first["duration_seconds"], first["published"]) == (
        "Tides", "Harbor", 3784, "2025-04-05")
    assert (first["views"], first["subscribers"], first["outlier_score"]) == (2500, 100, 2.5)
    assert alias["views"] == first["views"]
    assert absent["alive"] is None and absent["code"] == "unconfirmed"
    assert over["code"] == "not_checked"
    assert result["summary"]["youtube_lookups"] == 2
    assert result["summary"]["youtube_api_requests"] == 2
    assert calls == [("/youtube/v3/videos", [VIDEO, MISSING]), ("/youtube/v3/channels", [CHANNEL])]
    assert KEY not in json.dumps(result)


def test_cross_batch_channel_cache_and_hidden_counts(google):
    replies, calls = google
    ids = [f"vid{i:08}" for i in range(51)]
    replies.extend([(200, {"items": [video(i) for i in ids[:50]]}), (200, {"items": [
        {"id": CHANNEL, "statistics": {"hiddenSubscriberCount": True, "subscriberCount": "25"}}]}),
        (200, {"items": [video(ids[-1])]})])
    result = check(ids, limit=51)
    assert [len(v) for _, v in calls] == [50, 1, 1]
    assert all(r["views"] == 2500 and r["outlier_score"] is None and r["subscribers"] is None
               for r in result["results"])


def test_channel_batch_handles_zero_missing_and_out_of_order_records(google):
    replies, calls = google
    ids = [f"vid{i:08}" for i in range(3)]
    channels = ["UC" + c * 22 for c in "abc"]
    items = []
    for ident, cid in zip(ids, channels):
        item = video(ident)
        item["snippet"]["channelId"] = cid
        items.append(item)
    items[0]["statistics"] = {"viewCount": "0"}
    items[1]["statistics"] = {}
    replies.extend([(200, {"items": list(reversed(items))}), (200, {"items": [
        {"id": channels[1], "statistics": {"subscriberCount": "100", "hiddenSubscriberCount": False}},
        {"id": channels[0], "statistics": {"subscriberCount": "0", "hiddenSubscriberCount": False}}]})])
    result = check(ids)
    assert calls == [("/youtube/v3/videos", ids), ("/youtube/v3/channels", channels)]
    assert [(r["views"], r["subscribers"], r["outlier_score"]) for r in result["results"]] == [
        (0, 0, 0), (None, 100, None), (2500, None, None)]


@pytest.mark.parametrize("status,body,code", [
    (400, {"error": {"message": KEY, "details": [{"reason": "API_KEY_INVALID"}]}}, "invalid_api_key"),
    (403, {"error": {"errors": [{"reason": "quotaExceeded"}]}}, "api_quota"),
    (503, {"error": {"message": KEY}}, "network"),
    (302, {}, "api_error"), (200, {}, "invalid_response"), (200, b"x" * (2**20+1), "invalid_response"),
    (200, TimeoutError(KEY), "network")], ids=["bad-key", "quota", "server", "redirect", "shape", "size", "timeout"])
def test_api_errors_never_scrape_disclose_or_charge_unsent_ids(google, status, body, code):
    replies, calls = google
    replies.append((status, body))
    result = check([f"vid{i:08}" for i in range(51)], limit=51)
    assert len(calls) == 1
    assert result["summary"]["youtube_lookups"] == 50
    assert {r["code"] for r in result["results"]} == {code}
    assert all(r["alive"] is None for r in result["results"])
    assert KEY not in json.dumps(result)


def test_channel_failure_preserves_video_facts(google):
    replies, _ = google
    replies.extend([(200, {"items": [video()]}), (403, {"error": {"errors": [{"reason": "quotaExceeded"}]}})])
    row, = check([VIDEO])["results"]
    assert row["alive"] and row["views"] == 2500 and row["subscribers"] is None
    assert row["code"] == "api_quota"


def test_quota_before_limit_is_the_reason_later_ids_were_not_sent(google):
    replies, calls = google
    replies.append((429, {}))
    result = check([f"vid{i:08}" for i in range(61)], limit=55)
    assert len(calls) == 1 and result["summary"]["youtube_lookups"] == 50
    assert all(row["code"] == "api_quota" for row in result["results"])


def test_research_api_respects_consent_and_query_limit(tmp_path, google, monkeypatch):
    import server
    replies, calls = google
    consent = []
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "_read_settings", lambda: {"research_network_sources": consent})
    monkeypatch.setattr(server, "_list_import_in_library", lambda _: False)
    monkeypatch.setattr(server, "_research_ytsearch", lambda q, n: {"entries": [
        {"id": ident, "title": "Tides", "view_count": 99} for ident in (VIDEO, MISSING)]})
    run = research.create_run(tmp_path, {"question": "Tides", "source_kinds": ["youtube"]})
    args = {"run_id": run["run_id"], "queries": ["tides"], "per_query": 1}
    assert not server._research_discover(args)["candidates"] and not calls
    consent.append("youtube")
    replies.extend([(200, {"items": [video()]}), (200, {"items": [
        {"id": CHANNEL, "statistics": {"subscriberCount": "2000", "hiddenSubscriberCount": False}}]})])
    result = server._research_discover(args)
    row, = result["candidates"]
    assert row["signals"]["metadata_source"] == "youtube_data_api" and row["outlier_score"] == 1.25
    assert calls[0][1] == [VIDEO]
    replies.append((403, {"error": {"errors": [{"reason": "quotaExceeded"}]}}))
    assert server._research_discover(args)["errors"][0]["code"] == "api_quota"
    assert KEY not in json.dumps(research.load_run(tmp_path, run["run_id"]))


def point(start, end, value):
    return {"start_time": start, "end_time": end, "value": value}


def test_replay_peaks_validate_overlap_ties_and_bounds():
    heatmap = [point(6, 9, .8), point(0, 4, .8), point(2, 5, .8), point(9, 11, 1),
               point(1, 0, 1), point(-1, 0, 1), point(float("nan"), 2, 1),
               point(0, 1, float("inf")), point(5, 6, True), point(5, 6, 1.1), None]
    facts = cli._youtube_facts("video", {"title": "Tides", "duration": 10, "heatmap": heatmap})
    assert facts["replay_peaks"] == [{"start_seconds": 0, "end_seconds": 4, "intensity": .8},
                                     {"start_seconds": 6, "end_seconds": 9, "intensity": .8}]
    for bad in ([], {}, None, [None] * 5000, [point(0, 1, 0)]):
        assert not cli._youtube_facts("video", {"title": "Tides", "heatmap": bad}).get("replay_peaks")
    many = [point(i, i+1, 1) for i in range(100)]
    assert len(cli._youtube_facts("video", {"title": "Tides", "heatmap": many})["replay_peaks"]) == 5


def test_capture_sidecar_and_index_carry_only_normalized_peaks(env):
    result = capture._run(env, "transcript", capture._metadata(
        duration=8, subtitles={"en": [{"ext": "vtt"}]}, heatmap=[point(3, 8, .75)]))
    sidecar = capture._sidecar(result)
    saved = json.loads(env.idx.get_yoink("showep00001")["metadata_json"])
    assert sidecar["replay_peaks"] == saved["replay_peaks"] == [
        {"start_seconds": 3, "end_seconds": 8, "intensity": .75}]
    assert "heatmap" not in sidecar and "heatmap" not in saved
    assert len(env.calls) == 1 and "--skip-download" in env.calls[0]


def test_mixed_links_apply_pause_only_to_the_scrape(google, monkeypatch):
    replies, calls = google
    replies.extend([(200, {"items": [video()]}), (200, {"items": []})])
    monkeypatch.setattr(cli, "_youtube_pause", lambda _: {"seconds_left": 30})
    monkeypatch.setattr(cli, "_youtube_lookup", lambda *args: pytest.fail("scrape during pause"))
    result = cli.check_links(["https://www.youtube.com/@fixture", "https://youtu.be/" + VIDEO],
                             max_lookups=1, load_backend=object)
    listing, item = result["results"]
    assert listing["code"] == "bot_check" and item["alive"] and item["subscribers"] is None
    assert result["summary"]["youtube_lookups"] == 1 and len(calls) == 2


def test_response_text_and_retained_errors_do_not_disclose_key(google):
    import youtube_metadata
    replies, _ = google
    item = video()
    item["snippet"]["title"] = "A\u001b[2J\n" + KEY
    replies.extend([(200, {"items": [item]}), (200, TimeoutError(KEY))])
    api = youtube_metadata.configured_client()
    facts = api.lookup([VIDEO])[VIDEO]
    assert KEY not in json.dumps(facts) and "\x1b" not in facts["title"] and "\n" not in facts["title"]
    assert api.failure.__context__ is None and api.failure.__traceback__ is None


def test_check_text_shows_partial_api_error_and_available_replay_ranges(google):
    replies, _ = google
    replies.extend([(200, {"items": [video()]}), (429, {})])
    result = check([VIDEO])
    assert "api_quota" in cli.check_text(result)
    result["results"][0].update(cli._youtube_facts("video", {
        "title": "Tides", "heatmap": [point(5, 8, .75)]}))
    result["results"][0]["code"] = None
    assert "5-8s" in cli.check_text(result)


def test_research_keeps_last_observation_if_refresh_fails(tmp_path, google, monkeypatch):
    import server
    replies, _ = google
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "_read_settings", lambda: {"research_network_sources": ["youtube"]})
    monkeypatch.setattr(server, "_list_import_in_library", lambda _: False)
    monkeypatch.setattr(server, "_research_ytsearch", lambda q, n: {"entries": [{"id": VIDEO, "title": "Tides"}]})
    run = research.create_run(tmp_path, {"question": "Tides", "source_kinds": ["youtube"]})
    args = {"run_id": run["run_id"], "queries": ["tide tables"]}
    replies.extend([(200, {"items": [video()]}), (200, {"items": [
        {"id": CHANNEL, "statistics": {"subscriberCount": "2000", "hiddenSubscriberCount": False}}]})])
    assert server._research_discover(args)["candidates"][0]["outlier_score"] == 1.25
    replies.append((403, {"error": {"errors": [{"reason": "quotaExceeded"}]}}))
    result = server._research_discover(args)
    assert result["errors"][0]["code"] == "api_quota"
    assert result["candidates"][0]["outlier_score"] == 1.25
    replies.extend([(200, {"items": [video()]}), (200, {"items": []})])
    assert server._research_discover(args)["candidates"][0]["outlier_score"] is None
