"""Offline regressions for 3.20 capture, checks and queue settlement."""
from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import capture_queue as queue
import library_lookup
import library_pack
import page_extractor
import server
import source_subscriptions as feeds
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_shelf_audit import library, save
from tests.test_light_and_complete import generic, video_fixture, video_env, GENERIC
from tests.test_transcript_only_capture import URL as VIDEO_URL
from tests.test_shelf_hand_set import helper
from tests.test_x_agent_threads import FIRST_URL, LONG, SHORT, fx_calls, net, switch
from tests.test_x_agent_threads_review import SECOND, fx_entry

ROOT = Path(__file__).resolve().parents[1]
URL = "https://youtu.be/abcdefghijk"


def test_thread_setting_round_trip_and_parent_consent(net):
    from tests.test_page_site_policy import _handler
    handler = _handler(server)
    handler._handle_settings_post({"fxtwitter_thread_lookup": True})
    assert handler._send_json.call_args.args[0] == 200
    assert server._public_settings()["fxtwitter_thread_lookup"] is True
    assert server._normalize_settings({"fxtwitter_thread_lookup": "true"})["fxtwitter_thread_lookup"] is False
    saved = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    assert saved["ok"] and not saved["later_posts_checked"] and fx_calls(net) == []
    assert all("fxtwitter_thread_lookup" not in spec.input_schema.get("properties", {}) for spec in tools.TOOL_REGISTRY.values())


def test_thread_transport_requires_the_enrichment_gate(monkeypatch):
    import x_extractor
    monkeypatch.setattr(x_extractor, "_fxtwitter_gate", lambda: False)
    monkeypatch.setattr(x_extractor, "_fxtwitter_thread_gate", lambda: True)
    monkeypatch.setattr(x_extractor, "_urlopen", lambda *a, **kw: pytest.fail("sent post ID"))
    with pytest.raises(x_extractor.XFetchError) as exc:
        x_extractor.fetch_fxtwitter_status(SHORT["tweet_id"], thread=True)
    assert exc.value.kind == "disabled"


def test_upgrade_keeps_status_lookup_only(net):
    server.SETTINGS_PATH.write_text(json.dumps({"fxtwitter_enrichment_enabled": True}))
    net["syndication"][SHORT["tweet_id"]] = dict(SHORT["syndication"], conversation_count=2)
    short = tools.call_tool("uoink_x", {"url": SHORT["url"]})
    assert short["ok"] and not fx_calls(net)
    assert not short["later_posts_checked"] and short["notice"]
    long = tools.call_tool("uoink_x", {"url": LONG["url"]})
    assert long["ok"] and all("/2/status/" in u for u in fx_calls(net)) and fx_calls(net)
    assert server._public_settings()["fxtwitter_thread_lookup"] is False


@pytest.mark.parametrize("url,blocked", [
    ("https://example.test/story", "example.test"),
    ("https://news.ycombinator.com/item?id=52", "news.ycombinator.com"),
    ("https://news.ycombinator.com/item?id=52", "hn.algolia.com"),
    ("https://news.ycombinator.com/ITEM?id=52", "hn.algolia.com"),
    ("https://example.test/story", None),
    ("https://news.ycombinator.com/item?id=52", None),
])
def test_pre_save_check_respects_policy(library, monkeypatch, url, blocked):
    root, _, db = library
    (root / "settings.json").write_text(json.dumps({"page_blocked_sites": [blocked]}) if blocked else "{")
    monkeypatch.setattr(cli, "_allowed_site_patterns", lambda: ["example.test"])
    import hn_extractor
    stop = lambda *a, **kw: pytest.fail("check attempted a blocked request")
    monkeypatch.setattr(hn_extractor, "_fetch_item", stop)
    monkeypatch.setattr(feeds, "public_http_open", stop)
    reply = cli.check_links([url])["results"][0]
    assert reply["code"] == ("host_blocked" if blocked else "host_not_allowed")
    assert reply["alive"] is None


def test_foreground_stops_after_three_light_requeues(library):
    _, _, db = library
    save(library, "abcdefghijk", metadata={"url": URL, "long_video_mode": "agent_light"})
    pid = db.enqueue_pending(URL, 30, "2000")
    with db.write_transaction() as conn:
        db.remember_pending_shelf(conn, pid, "Clocks")
    for attempt in range(4):
        assert db.mark_pending_running(pid)
        queue.finish_row(db, pid, {"item_id": "abcdefghijk"})
        assert db.pending_status(pid) == ("pending" if attempt < 3 else "failed")
    assert db.get_pending(pid)["last_error_code"] == "light_only"
    assert db.get_yoink("abcdefghijk")["topic"] == "Clocks"


def test_known_thread_omission_survives_unchecked_resave(net, helper, monkeypatch):
    switch(net, True)
    net["thread_extra"] = [fx_entry("1900000000000032010", parent=SECOND)]
    first = tools.call_tool("uoink_x", {"url": FIRST_URL})
    switch(net, False)
    again = tools.call_tool("uoink_x", {"url": FIRST_URL})
    for item in (first, again):
        assert item["cut_off_reason"] == "later_posts" and item["missing"] == ["thread"]
    monkeypatch.setattr(server, "DATA_ROOT", Path(helper._path).parent)
    queued = queue.add(server, [FIRST_URL], None, "full", "normal")
    assert queued["results"][0]["status"] == "queued"


def test_scraper_checks_cooldown_inside_slot(tmp_path, monkeypatch):
    pacer = queue.YoutubePacer(tmp_path, 0, clock=lambda: 1000)
    held = queue.CaptureLock.try_acquire(tmp_path, "youtube-network")
    assert held is not None
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(server, "_youtube_call_limiter", None)
    monkeypatch.setattr(feeds, "check_public_http_url", lambda url: url)
    waits = []
    def release(_seconds):
        assert not waits, "slept through cooldown"
        waits.append(True)
        pacer.refused("rate_limited", 29)
        held.release()
    monkeypatch.setattr(queue.time, "sleep", release)
    result = cli._youtube_lookup(server, "video", "https://www.youtube.com/watch?v=abcdefghijk")
    assert result["code"] == "rate_limited" and result["retry_after_seconds"] == 29


@pytest.mark.parametrize("action", ["preview", "start"])
def test_dashboard_playlist_returns_shared_delay(monkeypatch, action):
    handler = object.__new__(server.Handler)
    handler._send_json = lambda status, result: (status, result)
    handler._validate_playlist_body = lambda *a, **kw: (URL, 30, None, 200)
    monkeypatch.setattr(server._platform, "capability_refusal", lambda _: None)
    def preview(url):
        group = getattr(queue.local, "capture", None)
        assert group and group["interactive"]
        raise queue.PacerWait("bot_check", 1799)
    monkeypatch.setattr(server, "_fetch_playlist_preview", preview)
    status, result = getattr(handler, "_handle_playlist_" + action)({})
    assert status == 429 and result["retry_after_seconds"] == 1799


def test_youtube_atom_cooldown_and_429(helper, monkeypatch):
    pacer = queue.YoutubePacer(server.DATA_ROOT, 0, clock=lambda: 1000)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(server, "_source_service_instance", None)
    fetch = Mock(return_value=feeds.FetchResponse(429, {"Retry-After": "19"}, b""))
    monkeypatch.setattr(feeds, "default_http_fetch", fetch)
    adapters = server._source_service().adapters
    for kind in ("youtube_channel", "youtube_playlist"):
        adapter = adapters["youtube_channel_rss_v1" if kind == "youtube_channel" else "youtube_playlist_flat_v1"]
        reply = adapter.poll({"kind": kind, "source_key": "fixture"}, None, conditional=False)
        assert reply.retry_after_ms == 19000
        assert pacer.status()["reason"] == "rate_limited"
    assert fetch.call_count == 1
    podcast = {"source_key": "https://example.test/feed.xml"}
    adapters["podcast_rss_v1"].poll(podcast, None, conditional=False)
    assert fetch.call_args.args[0] == podcast["source_key"]
    assert fetch.call_args.kwargs["podcast_limit"] == feeds.PODCAST_ENTRIES_PER_POLL


@pytest.mark.parametrize("reuse", [False, True])
def test_queue_records_light_gaps(library, monkeypatch, reuse):
    root, _, db = library
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    import uoink_agent_runtime
    monkeypatch.setattr(uoink_agent_runtime, "helper_running", lambda _: False)
    pid = queue.add(server, [URL], None, "light", "normal")["results"][0]["pending_id"]
    def capture(*args):
        save(library, "abcdefghijk", metadata={"url": URL, "has_transcript_words": False,
                                              "long_video_mode": "agent_light"})
        return {"ok": True, "item_id": "abcdefghijk", "detail": "light", "completeness": "empty",
                "missing": ["transcript"]}
    if reuse:
        capture()
    monkeypatch.setattr(tools, "call_tool", capture)
    assert db.mark_pending_running(pid)
    assert queue.settle(server, db, db.get_pending(pid))
    receipt = json.loads(db.get_pending(pid)["result_json"])
    assert [receipt.get(k) for k in ("detail", "completeness", "missing")] == ["light", "empty", ["transcript"]]


def test_research_join_survives_worker_retry(library, monkeypatch):
    root, _, idx = library
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    import uoink_agent_runtime
    monkeypatch.setattr(uoink_agent_runtime, "helper_running", lambda _: False)
    pid = queue.add(server, [URL], None, "full", "normal")["results"][0]["pending_id"]
    assert idx.mark_pending_running(pid)
    monkeypatch.setattr(tools, "call_tool", Mock(side_effect=OSError("offline")))
    def join_before_retry(message):
        assert idx.enqueue_pending_once(URL, 30, "2000", require_transcript=True) == (pid, False)
        return message
    monkeypatch.setattr(server, "_sanitize_error", join_before_retry)
    assert queue.settle(server, idx, idx.get_pending(pid))
    assert idx.pending_status(pid) == "pending"
    assert json.loads(idx.get_pending(pid)["result_json"])["require_transcript"]


def test_late_queue_reuse_reads_completeness_from_row(library):
    _, _, db = library
    save(library, "abcdefghijk", metadata={"url": URL, "duration_seconds": 6})
    db.insert_citations("abcdefghijk", [{"seq": 0, "kind": "transcript_chunk", "text": "Indexed words.",
                                         "timestamp_start": 0, "timestamp_end": 5}])
    pid = db.enqueue_pending(URL, 30, "2000")
    assert db.mark_pending_running(pid)
    assert queue.finish_row(db, pid, {"ok": True, "already_saved": True, "item_id": "abcdefghijk"})
    receipt = json.loads(db.get_pending(pid)["result_json"])
    assert receipt["completeness"] == "complete" and receipt["missing"] == [] and receipt["detail"] == "full"


def test_pack_respects_explicit_absence_of_words(library, tmp_path):
    _, _, db = library
    save(library, "abcdefghijk", metadata={"has_transcript_words": False, "url": URL})
    db.insert_citations("abcdefghijk", [{"seq": 0, "kind": "transcript_chunk", "text": "Old words."}])
    pack = library_pack.pack_library(shelf="Research", output=tmp_path / "pack", flat=True)
    assert pack["items"][0]["missing"] == ["transcript"]
    assert pack["items"][0]["completeness"] == library_lookup.audit_library()["items"][0]["completeness"]


@pytest.mark.parametrize("kind,url,tool", [
    ("page", "https://example.test/story", "uoink_page"),
    ("reddit", "https://www.reddit.com/r/fixture/comments/abc12/title", "uoink_reddit_thread"),
    ("hn", "https://news.ycombinator.com/item?id=52", "uoink_page"),
])
def test_second_shelf_keeps_fresh_source_keys(library, monkeypatch, kind, url, tool):
    root, output, db = library
    monkeypatch.setattr(server, "_get_index", lambda: db)
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", output)
    monkeypatch.setattr(tools, "_backend", server)
    import hn_extractor
    import reddit_extractor
    result = {"ok": True, "url": url, "title": "Fixture", "markdown": "Fixture words.",
              "extracted_at": "2026-01-01", "metadata": {"author": "Fixture"}}
    if kind == "page":
        result.update(article_status="found", extraction_version="1", final_url=url)
    else:
        result.update(comments_captured=1)
    if kind == "hn":
        result.update(output_truncated=False)
    for module, name in ((page_extractor, "extract_page"), (reddit_extractor, "extract_reddit_thread"),
                         (hn_extractor, "extract_hn_thread")):
        monkeypatch.setattr(module, name, lambda *a, **kw: dict(result))
    monkeypatch.setattr(page_extractor.PageSitePolicy, "admit", lambda *a: None)
    first, reused = [tools.call_tool(tool, {"url": url, "shelf": shelf}) for shelf in ("First", "Second")]
    assert first["ok"] and reused.get("already_saved"), (first, reused)
    assert set(first) <= set(reused)
    for key in set(result) - {"markdown", "metadata"}:
        assert first[key] == reused[key]


@pytest.mark.parametrize("source", ["post", "article"])
def test_second_shelf_keeps_x_result_keys(net, helper, monkeypatch, source):
    monkeypatch.setattr(server, "DATA_ROOT", Path(helper._path).parent)
    switch(net, True, thread=False)
    if source == "article":
        case = json.loads((ROOT / "tests/fixtures/x_fulltext_cases.json").read_text())["cases"]["article_only"]
        net["syndication"][case["tweet_id"]] = case["syndication"]
        net["fx"][case["tweet_id"]] = case["fxtwitter"]["status"]
        url = f"https://x.com/example_author/status/{case['tweet_id']}"
    else:
        url = SHORT["url"]
    first = tools.call_tool("uoink_x", {"url": url, "shelf": "First"})
    saved_url = first["url"] if source == "post" else json.loads(helper.get_yoink(first["item_id"])["metadata_json"])["url"]
    reused = tools.call_tool("uoink_x", {"url": saved_url, "shelf": "Second"})
    assert first["ok"] and reused.get("already_saved"), (first, reused)
    assert set(first) <= set(reused)


@pytest.mark.parametrize("tool,path", [("uoink_video", VIDEO_URL), ("uoink_url", VIDEO_URL),
                                       ("uoink_url", VIDEO_URL.replace("watch?v=", "shorts/"))])
def test_second_shelf_keeps_video_result_keys(video_fixture, monkeypatch, tool, path):
    env, _, _ = video_fixture
    monkeypatch.setattr(server, "DATA_ROOT", env.root)
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    monkeypatch.setattr(server, "_record_single_extract_job", lambda *a, **kw: None)
    monkeypatch.setattr(tools, "_backend", server)
    first, reused = [tools.call_tool(tool, {"url": path, "detail": "light", "shelf": shelf})
                     for shelf in ("First", "Second")]
    assert first["ok"] and reused.get("already_saved"), (first, reused)
    assert set(first) <= set(reused)


@pytest.mark.parametrize("options", [{}, {"detail": "light"}, {"detail": "full"}])
def test_second_shelf_keeps_generic_result_keys(generic, helper, monkeypatch, options):
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(server, "DATA_ROOT", Path(helper._path).parent)
    monkeypatch.setitem(tools.TOOL_REGISTRY, "uoink_url", replace(tools.TOOL_REGISTRY["uoink_url"], rate_limiter=None))
    monkeypatch.setattr(helper, "corpus_root", server.DESKTOP_ROOT, raising=False)
    # The full fixture gets text from metadata. Light reads the caption track.
    generic["cues"] = [{"start": 0, "text": "Fixture words."}]
    generic["captions"] = [(0, 1, "Fixture words.")]
    first, reused = [tools.call_tool("uoink_url", {"url": GENERIC, "shelf": shelf, **options})
                     for shelf in ("First", "Second")]
    assert first["ok"] and reused.get("already_saved"), (first, reused)
    assert set(first) <= set(reused)
    assert first["completeness"] == reused["completeness"] == "complete"
    assert first["item_id"] == reused["item_id"]
    assert set(reused["shelves"]) == {"First", "Second"}
    assert generic["caption_calls"] == (0 if options.get("detail") == "full" else 1)


def test_second_shelf_does_not_reuse_a_generic_save_without_words(generic, helper, monkeypatch):
    monkeypatch.setattr(tools, "_backend", server)
    monkeypatch.setattr(server, "DATA_ROOT", Path(helper._path).parent)
    monkeypatch.setattr(tools.TOOL_REGISTRY["uoink_url"].rate_limiter, "_calls", [])
    monkeypatch.setattr(helper, "corpus_root", server.DESKTOP_ROOT, raising=False)
    first = tools.call_tool("uoink_url", {"url": GENERIC, "shelf": "First"})
    assert first["ok"] and first["completeness"] != "complete"
    generic["captions"] = [(0, 1, "Restored words.")]
    second = tools.call_tool("uoink_url", {"url": GENERIC, "shelf": "Second"})
    assert second["ok"] and second["completeness"] == "complete"
    saved = helper.get_yoink(second["item_id"])
    assert "Restored words." in Path(saved["corpus_path"]).read_text(encoding="utf-8")
    sidecar = json.loads(Path(saved["sidecar_path"]).read_text(encoding="utf-8"))
    assert sidecar["transcript"][0]["text"] == "Restored words."
    assert first["item_id"] == second["item_id"]
    assert set(second["shelves"]) == {"First", "Second"}
    assert generic["caption_calls"] == 2


def test_privacy_names_pre_save_destinations_and_consent():
    doc = (ROOT / "docs/privacy-policy.md").read_text(encoding="utf-8")
    for term in ("uoink check", "youtube.googleapis.com", "X-Goog-Api-Key", "UOINK_YOUTUBE_API_KEY",
                 "cdn.syndication.twimg.com", "www.reddit.com", "hn.algolia.com", "HEAD",
                 "www.youtube.com/feeds/videos.xml"):
        assert term in doc


def test_release_notes_match_counts_and_scrape_pause():
    notes = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split("## [3.19", 1)[0]
    assert "items with words" in notes and "three" in next(l for l in notes.splitlines() if "`uoink check`" in l)
    cli_doc = (ROOT / "docs/cli.md").read_text(encoding="utf-8")
    assert "`check` returns exit 4 immediately during" not in cli_doc


def test_only_the_owner_can_turn_on_fxtwitter_settings():
    """Both FxTwitter switches send post ids to a third party: a non-owner token holder is refused."""
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "server.py").read_text(encoding="utf-8")
    start = source.index("def _handle_settings_post_locked(")
    body = source[start:start + 3000]
    gate = body.index('("fxtwitter_enrichment_enabled", "fxtwitter_thread_lookup")')
    assert "self._page_capture_actor() != page_extractor.ACTOR_USER" in body[gate:gate + 300]
    assert '"consent_required"' in body[gate:gate + 600]
