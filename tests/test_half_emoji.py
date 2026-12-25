"""Half an emoji in a title or text never fails a save.

A site that cuts text in the middle of an emoji sends one half of it in its
JSON (a lone surrogate). Python reads that, but no file or database can store
it, so the whole save used to fail with "'utf-8' codec can't encode character".
Each case here saves through the real tool with only the download replaced.
"""
import base64
import io
import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

import hn_extractor
import list_imports
import page_extractor
import reddit_extractor
import server
import uoink_cli as cli
import uoink_mcp_tools as tools
from provenance import well_formed
from tests.test_reddit_extractor import RAW
from tests.test_shelf_hand_set import helper  # noqa: F401
from tests.test_title_safe_names import _fake_media, library  # noqa: F401
from tests.test_x_agent_threads import net  # noqa: F401

HALF = "Low tide \ud83d at noon"
FIXED = "Low tide \ufffd at noon"
WAVE = "\U0001F30A"


def saved_files(row):
    """The files must be valid UTF-8 and carry the repaired words."""
    texts = [Path(row[key]).read_text(encoding="utf-8") for key in ("corpus_path", "sidecar_path")]
    assert all("Low tide" in text and "\\ud83d" not in text for text in texts), texts
    return json.loads(texts[1])


def test_only_broken_text_changes():
    ordinary = {"title": f"Tide {WAVE} caf\u00e9", "n": 3, "none": None, "list": ["a", 1.5, True]}
    assert well_formed(ordinary) == ordinary
    assert well_formed(HALF) == FIXED
    assert well_formed("end \ud83c") == "end \ufffd" and well_formed("\udf0a start") == "\ufffd start"
    assert well_formed("\ud83c\udf0a") == WAVE  # two halves that belong together
    assert well_formed({HALF: [{"text": HALF}]}) == {FIXED: [{"text": FIXED}]}


@pytest.mark.parametrize("detail", ["--full", "--light", "--captions-only"])
def test_video(library, helper, monkeypatch, capsys, detail):  # noqa: F811
    url = "https://www.youtube.com/watch?v=abcdefghijk"

    def run(cmd, **kwargs):
        if "--dump-single-json" not in cmd:
            return _fake_media(cmd, **kwargs)
        # yt-dlp prints ASCII JSON, so half an emoji arrives as a \\ud83d escape.
        return subprocess.CompletedProcess(cmd, 0, json.dumps({
            "id": "abcdefghijk", "title": HALF, "description": HALF, "duration": 60, "channel": HALF,
            "tags": [HALF], "webpage_url": url}), "")
    monkeypatch.setattr(server, "_run_subprocess", run)
    status = cli.main(["capture", url, detail])
    result = json.loads(capsys.readouterr().out)
    assert status == 0 and result["ok"], result
    row = helper.get_yoink("abcdefghijk")
    assert row["title"] == FIXED
    saved_files(row)


def test_playlist_listing(library, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "_run_subprocess", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, json.dumps({
        "title": HALF, "entries": [{"id": "abcdefghij1", "title": HALF}, {"id": "abcdefghij2", "title": "Dawn"}]}), ""))
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", lambda url: url)
    listing, error, status = server._fetch_playlist_preview("https://www.youtube.com/playlist?list=PLtide00000001")
    assert (error, status) == (None, 200)
    assert [video["title"] for video in listing["videos"]] == [FIXED, "Dawn"]
    json.dumps(listing, ensure_ascii=False).encode("utf-8")


def test_list_from_another_site(monkeypatch):
    body = io.BytesIO(json.dumps({"title": HALF}).encode())
    monkeypatch.setattr(list_imports.urllib.request, "urlopen", lambda *a, **kw: body)
    assert list_imports.http_get_json("https://hn.algolia.com/api/v1/items/1") == {"title": FIXED}


def test_x_post_and_a_repeat_save(net, helper):  # noqa: F811
    post = "2131393448515105075"
    net["syndication"][post] = {"id_str": post, "text": HALF, "user": {"screen_name": "h", "name": HALF}}
    for _ in range(2):
        saved = tools.call_tool("uoink_x", {"url": f"https://x.com/h/status/{post}"})
        assert saved["ok"], saved
    saved_files(helper.get_yoink(saved["item_id"]))


@pytest.fixture
def pages(helper, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tools, "_backend", server)
    for name in ("uoink_page", "uoink_reddit_thread"):
        monkeypatch.setitem(tools.TOOL_REGISTRY, name, replace(tools.TOOL_REGISTRY[name], rate_limiter=None))


def test_reddit_thread(pages, helper, monkeypatch):  # noqa: F811
    raw = json.loads(json.dumps(RAW))
    raw[0]["data"]["children"][0]["data"].update(title=HALF, selftext=HALF, author=HALF)
    raw[1]["data"]["children"][0]["data"]["body"] = HALF
    monkeypatch.setattr(reddit_extractor, "fetch_thread_json", lambda url, **kw: raw)
    saved = tools.call_tool("uoink_reddit_thread", {"url": "https://www.reddit.com/r/LocalLLaMA/comments/abc/best/"})
    assert saved["ok"], saved
    saved_files(helper.get_yoink(saved["item_id"]))


def test_hacker_news_thread(pages, helper, monkeypatch):  # noqa: F811
    monkeypatch.setattr(page_extractor, "_settings_reader", lambda: {"agent_page_capture": "public"})
    answer = io.BytesIO(json.dumps({
        "id": 1, "type": "story", "title": HALF, "author": "ann", "text": f"<p>{HALF}</p>", "points": 3,
        "created_at": "2026-01-01T00:00:00Z", "url": None, "children": [
            {"id": 2, "type": "comment", "author": "bo", "text": HALF, "children": [],
             "created_at": "2026-01-01T00:00:00Z"}]}).encode())
    answer.status = 200
    monkeypatch.setattr(hn_extractor, "wait_for_algolia", lambda deadline: None)
    monkeypatch.setattr(hn_extractor.source_subscriptions, "public_http_open", lambda *a, **kw: answer)
    saved = tools.call_tool("uoink_page", {"url": "https://news.ycombinator.com/item?id=1"})
    assert saved["ok"], saved
    saved_files(helper.get_yoink(saved["item_id"]))


def test_page_from_the_browser(helper, tmp_path):  # noqa: F811
    result = {"ok": True, "url": "https://example.com/tide", "title": HALF, "markdown": HALF,
              "metadata": {"author": HALF}}
    item = page_extractor.persist_page_yoink(helper, result, data_root=tmp_path)
    assert result["title"] == FIXED  # the answer matches the saved item
    saved_files(helper.get_yoink(item))


def test_note_and_image(pages, helper):  # noqa: F811
    note = tools.call_tool("uoink_note", {"text": HALF, "title": HALF, "author": HALF})
    assert note["ok"] and note["title"] == FIXED, note
    saved_files(helper.get_yoink(note["item_id"]))
    # The smallest PNG header the image check accepts.
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 128).decode()
    image = tools.call_tool("uoink_image", {"image_base64": png, "caption": HALF, "filename": f"{HALF}.png"})
    assert image["ok"] and image["title"] == FIXED, image
    saved_files(helper.get_yoink(image["item_id"]))
