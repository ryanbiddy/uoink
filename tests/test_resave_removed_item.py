"""Saving an item again after removing it.

Only a save somebody asked for after removing an item brings it back. Queue
rows from before the removal, imports, research shortlists and other
background refreshes leave it in the trash. Made-up saves only, no network.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

import capture_queue
import index as index_mod
import list_imports
import server
import uoink_mcp_tools as tools
from tests import test_list_imports_helper as imports
from tests import test_research_capture as research_fixtures
from tests.test_agent_saves import HN, PAGE, REDDIT, X, offline
from tests.test_light_and_complete import video_env, video_fixture
from tests.test_light_queue_resume import library
from tests.test_shelf_hand_set import helper, page_result
from tests.test_transcript_only_capture import URL
from tests.test_trash_purge_rows import backdate, remove

VIDEO = "showep00001"
OLD = "2020-01-01T00:00:00"


def post(path, body):
    """One request through the real route table."""
    handler = object.__new__(server.Handler)
    handler.path, handler.headers = path, {}
    handler._reject_bad_host = lambda: False
    handler._require_token = lambda: True
    handler._read_json_body = lambda **kwargs: body
    return server._handler_reply(handler, lambda _: handler.do_POST(), body)


def removed(idx, video_id):
    return bool(idx.get_yoink(video_id)["deleted_at"])


@pytest.fixture
def pages(helper, monkeypatch):
    server.page_extractor.add_allowed(helper, "news.ycombinator.com")
    server.page_extractor.add_allowed(helper, "example.test")
    monkeypatch.setattr(server.x_extractor, "extract_x_thread", lambda u, **kw: page_result(u))
    monkeypatch.setattr(server.reddit_extractor, "extract_reddit_thread", lambda u, **kw: page_result(u))
    monkeypatch.setattr(server.hn_extractor, "extract_hn_thread", lambda u: page_result(u))
    monkeypatch.setattr(server.page_extractor, "extract_page", lambda idx, u, **kw: page_result(u))
    return helper


# ---- a save someone asked for brings the item back -------------------------

@pytest.mark.parametrize("name,url", [
    ("uoink_x", X), ("uoink_reddit_thread", REDDIT), ("uoink_page", HN), ("uoink_page", PAGE), ("uoink_url", HN)])
def test_agent_save_brings_a_removed_item_back(pages, monkeypatch, name, url):
    events = []
    monkeypatch.setattr(server, "_mirror_event", lambda kind, **kw: events.append((kind, kw.get("video_id"))))
    item = tools.call_tool(name, {"url": url})["item_id"]
    remove(item)
    again = tools.call_tool(name, {"url": url})
    assert again["ok"] and again["item_id"] == item, again
    row = pages.get_yoink(item)
    assert row["deleted_at"] is None and Path(row["corpus_path"]).is_file()
    # The mirror dropped its copy on removal, so it has to hear about this too.
    assert ("restore", item) in events


@pytest.mark.parametrize("path,url", [("/extract/page", PAGE), ("/extract/x", X), ("/extract/reddit", REDDIT)])
def test_extension_save_brings_a_removed_item_back(pages, path, url):
    item = post(path, {"url": url})[1]["video_id"]
    remove(item)
    status, answer = post(path, {"url": url})
    assert status == 200 and answer["video_id"] == item, answer
    assert not removed(pages, item)


def test_page_read_in_the_tab_brings_a_removed_item_back(pages):
    body = {"url": PAGE, "title": "Bread", "markdown": "The levain needs a warm place to rise overnight. " * 8}
    item = post("/extract/page/dom", body)[1]["video_id"]
    remove(item)
    assert post("/extract/page/dom", body)[1]["video_id"] == item
    assert not removed(pages, item)


@pytest.mark.parametrize("route", ["request", "queue", "legacy queue"])
def test_video_save_brings_a_removed_video_back(library, route):
    library.save_video("full")
    remove(VIDEO)
    if route == "request":
        status, answer = post("/extract", {"url": URL})
        assert status == 200 and answer["ok"], answer
    else:
        if route == "queue":
            pid = capture_queue.add(server, [URL], None, "full", "normal")["results"][0]["pending_id"]
        else:
            pid = library.idx.enqueue_pending(URL, 30, "2000")
        assert capture_queue.worker_pass(server)
        assert library.idx.get_pending(pid)["status"] == "succeeded", library.idx.get_pending(pid)
    row = library.idx.get_yoink(VIDEO)
    assert row["deleted_at"] is None and Path(row["corpus_path"]).is_file()


def test_recapture_from_the_composer_brings_a_removed_video_back(library, monkeypatch):
    library.save_video("full")
    remove(VIDEO)
    monkeypatch.setattr(server, "_reyoink_source", lambda *a: (URL, 30))
    status, answer = post(f"/yoinks/{VIDEO}/reyoink", {})
    assert status == 200 and answer["ok"], answer
    assert not removed(library.idx, VIDEO)


@pytest.mark.parametrize("asked", ["dashboard", "agent", "background"])
def test_publishing_a_podcast_episode_again(recorded_episode, monkeypatch, asked):
    import podcasts
    idx, episode_id = recorded_episode
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    monkeypatch.setattr(tools, "_backend", server)
    saved = {"video_id": "podcast_fixture"}

    def publish(index, number, **kw):
        index.upsert_yoink({"video_id": saved["video_id"], "slug": "episode", "title": "Episode",
                            "corpus_path": "e.md", "sidecar_path": "e.json", "yoinked_at": OLD}, content="x")
        return {"ok": True, **saved}

    monkeypatch.setattr(podcasts, "episode_to_corpus", publish)
    publish(idx, episode_id)
    idx.soft_delete_yoink(saved["video_id"])
    if asked == "dashboard":
        assert post("/podcasts/episodes/to-corpus", {"episode_id": episode_id})[0] == 200
    elif asked == "agent":
        assert tools.call_tool("episode_to_corpus", {"episode_id": episode_id})["ok"]
    else:
        podcasts.episode_to_corpus(idx, episode_id)
    assert removed(idx, saved["video_id"]) == (asked == "background")


# ---- everything else leaves it removed -------------------------------------

@pytest.mark.parametrize("legacy", [False, True])
def test_a_queue_row_from_before_the_removal_does_not_bring_it_back(library, legacy):
    library.save_video("full")
    if legacy:
        pid = library.idx.enqueue_pending(URL, 30, "2000")
    else:
        # A saved video needs no new row, so queue it as if it were wanted fuller.
        pid = library.idx.enqueue_pending(URL, 30, "2000")
        with library.idx.write_transaction() as db:
            db.execute("UPDATE pending_yoinks SET source='youtube_video',detail='full' WHERE pending_id=?", (pid,))
    with library.idx.write_transaction() as db:
        db.execute("UPDATE pending_yoinks SET queued_at=? WHERE pending_id=?", (OLD, pid))
    remove(VIDEO)
    capture_queue.worker_pass(server)
    assert removed(library.idx, VIDEO)


def test_a_background_refresh_leaves_a_removed_item_removed(pages):
    item = tools.call_tool("uoink_page", {"url": PAGE})["item_id"]
    remove(item)
    server.page_extractor.persist_page_yoink(pages, page_result(PAGE), data_root=server.DESKTOP_ROOT,
                                             topic_classifier=server._route_topic)
    assert removed(pages, item)


def test_removing_an_item_during_its_save_wins(pages, monkeypatch):
    item = tools.call_tool("uoink_page", {"url": PAGE})["item_id"]

    def extract(idx, url, **kw):
        idx.soft_delete_yoink(item)
        with idx.write_transaction() as db:
            db.execute("UPDATE yoinks SET deleted_at='2999-01-01T00:00:00' WHERE video_id=?", (item,))
        return page_result(url)

    monkeypatch.setattr(server.page_extractor, "extract_page", extract)
    tools.call_tool("uoink_page", {"url": PAGE})
    assert removed(pages, item)


def test_the_intent_ends_with_the_save(pages):
    item = tools.call_tool("uoink_page", {"url": PAGE})["item_id"]
    remove(item)
    with index_mod.explicit_save():
        pass
    pages.upsert_yoink({**pages.get_yoink(item), "title": "Refreshed"}, content="x")
    assert removed(pages, item)


def test_list_import_leaves_removed_videos_out(helper, monkeypatch):
    monkeypatch.setattr(list_imports, "http_get_json", imports.fake_fetch)
    source = "https://hackertube.org/p/hn-canon"
    videos = server._list_import_preview(source)["videos"]
    gone = videos[0]["video_id"]
    helper.upsert_yoink({"video_id": gone, "slug": gone, "title": "A talk", "topic": "Talks",
                         "yoinked_at": OLD, "corpus_path": "x.md", "sidecar_path": "x.json"}, content="x")
    helper.soft_delete_yoink(gone)
    result = server._list_import_start(source)
    assert result["queued"] == len(videos) - 1 and result["skipped"] == 0
    assert gone not in {row["video_id"] for row in result["videos"]}
    assert "1 you removed from your library" in result["message"]


research_helper = research_fixtures.helper


@pytest.mark.parametrize("by_rank", [True, False])
def test_research_shortlist_leaves_removed_videos_out(research_helper, by_rank):
    gone, new = (research_fixtures.candidate(n, captions=True) for n in (1, 2))
    run = research_fixtures.run_with(research_helper, [gone, new])
    research_fixtures.save_library(research_helper, gone, deleted=True)
    picks = {"top": 2} if by_rank else {"keys": [gone["key"], new["key"]]}
    answer = research_fixtures.capture(run, **picks)
    queued = [row["key"] for row in answer["queued"]]
    if by_rank:
        assert queued == [new["key"]]
        assert answer["skipped"] == [{"key": gone["key"], "reason": "removed_from_library"}]
    else:
        assert queued == [gone["key"], new["key"]]  # named, so asked for


# ---- the copy left in the trash ---------------------------------------------

def test_purge_removes_the_old_copy_of_an_item_saved_again(pages):
    item = tools.call_tool("uoink_page", {"url": PAGE})["item_id"]
    other = tools.call_tool("uoink_page", {"url": PAGE + "2"})["item_id"]
    remove(item)
    remove(other)
    backdate(pages, item, (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds"))
    old = server._trash_folder_for(pages.get_yoink(item))
    waiting = server._trash_folder_for(pages.get_yoink(other))
    strange = server._trash_root() / "Notes" / "mine"
    strange.mkdir(parents=True)
    tools.call_tool("uoink_page", {"url": PAGE})
    assert old.is_dir()
    server._purge_trash()
    assert not old.exists()
    assert waiting.is_dir() and strange.is_dir()
    assert Path(pages.get_yoink(item)["corpus_path"]).is_file()
