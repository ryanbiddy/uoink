"""Single-save detail and completeness, with recorded subprocess arguments."""
import hashlib
import json
from pathlib import Path
import subprocess

import pytest

import library_lookup
import server
import uoink_cli as cli
import uoink_mcp_tools as tools
from tests.test_agent_has import library
from tests.test_agent_saves import PAGE, X, YT, helper, media, offline
from tests.test_mcp_has import env, stdio
from tests.test_shelf_hand_set import page_result
from tests.test_transcript_only_capture import URL, _metadata, env as video_env


@pytest.fixture
def video_fixture(video_env, monkeypatch):
    env = video_env
    fake_media = server._run_subprocess
    metadata = _metadata(subtitles={"en": [{"ext": "vtt"}]})
    comments = [{"id": str(n), "text": f"Comment {n}", "like_count": n,
                 "private_fixture_field": "discard this field"} for n in range(27)]

    def subprocess_fixture(cmd, **kwargs):
        if "--dump-single-json" in cmd:
            env.calls.append(cmd)
            info = dict(metadata)
            if env.behaviour.get("total_comments"):
                info["comment_count"] = env.behaviour["total_comments"]
            if "--write-comments" in cmd:
                if env.behaviour.get("refused_comments"):
                    raise subprocess.CalledProcessError(1, cmd, stderr=b"comments unavailable")
                info["comments"] = comments
                info["comment_count"] = len(comments)
            return subprocess.CompletedProcess(cmd, 0, json.dumps(info), "")
        if "--print" in cmd and "--write-comments" in cmd:
            env.calls.append(cmd)
            if env.behaviour.get("refused_comments"):
                raise subprocess.CalledProcessError(1, cmd, stderr=b"comments unavailable")
            return subprocess.CompletedProcess(cmd, 0, json.dumps(comments), "")
        if "--write-info-json" in cmd:
            env.calls.append(cmd)
            template = Path(cmd[cmd.index("-o") + 1])
            (template.parent / "showep00001_yoink_comments.info.json").write_text(
                json.dumps({"comments": comments}), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if "-f" in cmd and cmd[cmd.index("-f") + 1] == "bestaudio":
            env.calls.append(cmd)
            out = cmd[cmd.index("-o") + 1]
            Path(out.replace("%(ext)s", "m4a")).write_bytes(b"fixture audio")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        result = fake_media(cmd, **kwargs)
        if "--skip-download" in cmd and "-o" in cmd:
            for srt in Path(cmd[cmd.index("-o") + 1]).parent.glob("*.srt"):
                srt.write_bytes(srt.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        return result

    monkeypatch.setattr(server, "_now_iso", lambda: "2025-03-04T15:00:00")
    # Pin the fixture to the original Windows artifact bytes on every OS.
    write_text = server._atomic_write_text
    def write_fixture_text(path, text, **kwargs):
        kwargs.setdefault("newline", "\r\n")
        return write_text(path, text, **kwargs)
    monkeypatch.setattr(server, "_atomic_write_text", write_fixture_text)
    monkeypatch.setattr(server, "_run_subprocess", subprocess_fixture)
    monkeypatch.setattr(server, "_download_thumbnail", lambda m, folder, **kw:
                        (folder / "thumbnail.jpg").write_bytes(b"thumbnail"))
    monkeypatch.setattr(server, "_start_comments_thread", server._comments_worker)
    monkeypatch.setattr(server, "_start_hook_type_thread", lambda *a, **kw: None)
    monkeypatch.setattr(server, "_start_comment_intelligence_thread", lambda *a, **kw: None)
    monkeypatch.setattr(server._platform, "require_media", lambda: None)
    monkeypatch.setattr(server, "maybe_toast", lambda *args: None)
    monkeypatch.setattr(server.socket.socket, "connect", lambda *a: pytest.fail("network"))
    folder = env.root / "lib" / "episode"
    folder.parent.mkdir()

    def save(mode):
        server._run_extraction(URL, 30, folder, topic="Shows", notify=False,
                               generate_paste=False, long_video_mode=mode)
        return json.loads((folder / "episode.json").read_text(encoding="utf-8"))

    return env, folder, save


def _files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_light_files_and_requests(video_fixture):
    env, folder, save = video_fixture
    env.behaviour["total_comments"] = 267
    sidecar = save("agent_light")
    commands = env.calls
    assert len(commands) == 3
    meta, captions, top = commands
    assert "--dump-single-json" in meta and "--write-comments" not in meta
    assert "--no-write-info-json" in top and "--write-comments" in top
    assert top[top.index("--print") + 1] == "%(comments)j"
    assert any("max_comments=20,20,0,0" in arg and "comment_sort=top" in arg for arg in top)
    assert "--skip-download" in captions and "--write-subs" in captions
    assert all("--no-check-formats" in cmd and "--no-write-thumbnail" in cmd for cmd in commands)
    assert not [url for url in env.started["channel_urls"] if url]
    files = _files(folder)
    assert not any("screenshot" in f or "contact" in f or "thumbnail" in f
                   or "yoink_comments.info" in f for f in files)
    parsed = json.loads(files["top-comments.json"])
    assert len(parsed) == 20 and parsed == sidecar["comments"]
    assert [row["like_count"] for row in parsed] == list(range(26, 6, -1))
    assert b"private_fixture_field" not in files["top-comments.json"]
    assert "comments" not in json.loads(files["metadata.json"])
    assert json.loads(files["metadata.json"])["comment_count"] == sidecar["comment_count"] == 267
    assert [r["text"] for r in sidecar["transcript"]] == [
        "welcome back to the show", "today we talk about tide pools"]
    assert sidecar["health"]["screenshots"] == "skipped"


def test_capture_light_is_complete_at_lookup(video_fixture, monkeypatch, capsys):
    fixture, _, _ = video_fixture
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    monkeypatch.setattr(server, "_record_single_extract_job", lambda *a, **kw: None)
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: fixture.root)
    assert cli.main(["capture", URL, "--light"]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved["detail"] == "light" and saved["completeness"] == "complete" and saved["missing"] == []
    assert cli.main(["has", URL, "--complete"]) == 0
    found = json.loads(capsys.readouterr().out)
    link, = found["results"]
    match, = link["items"]
    assert link["saved"] and link["complete"]
    assert match["item_id"] == saved["item_id"] and match["missing"] == []
    assert found["summary"]["partial"] == found["summary"]["missing"] == 0


def test_comment_refusal_preserves_light_transcript(video_fixture):
    env, folder, save = video_fixture
    env.behaviour["refused_comments"] = True
    saved = save("agent_light")
    assert saved["transcript"] and saved["comments_status"] == "unavailable"
    assert not (folder / "top-comments.json").exists()


def test_full_fixture_bytes(video_fixture):
    _, folder, save = video_fixture
    save("full")
    files = _files(folder)
    # Hash the original fixture artifacts as a single length-delimited stream.
    digest = hashlib.sha256()
    for name, data in sorted(files.items()):
        digest.update(name.encode() + b"\0" + len(data).to_bytes(8, "big") + data)
    assert digest.hexdigest() == "ae4a49db53d10c1a97394dea28d5321ccb9d1b3a01c3607bf0168509605b374a"


def test_resave_preserves_full_artifacts(video_fixture):
    _, folder, save = video_fixture
    save("full")
    full = _files(folder)
    save("agent_light")
    after = _files(folder)
    assert {name: after[name] for name in full} == full


def test_full_adds_to_light(video_fixture):
    env, folder, save = video_fixture
    light = save("agent_light")
    before = _files(folder)
    env.behaviour["subs"] = "none"
    full = save("full")
    files = _files(folder)
    assert full["transcript"] == light["transcript"]
    assert files["transcript.txt"] == before["transcript.txt"]
    assert files["top-comments.json"] == before["top-comments.json"]
    assert "screenshots/shot_0001.jpg" in files and "thumbnail.jpg" in files
    assert "showep00001_yoink_comments.info.json" in files


def test_light_keeps_existing_asr_settings(video_fixture, monkeypatch):
    env, folder, save = video_fixture
    env.behaviour["subs"] = "none"
    assert not save("agent_light")["transcript"]
    assert not [c for c in env.calls if "-f" in c]
    monkeypatch.setattr(server, "_read_settings", lambda: {"asr_fallback_enabled": True})
    monkeypatch.setattr(server, "_reliability_model_status", lambda *_: {"cached": True})
    monkeypatch.setattr(server, "_media_has_audio", lambda *a: True)
    monkeypatch.setattr(server.uoink_reliability, "transcribe_media",
                        lambda *a, **kw: [(0., 2., "Local words")])
    assert save("agent_light")["transcript"][0]["text"] == "Local words"
    formats = [c[c.index("-f") + 1] for c in env.calls if "-f" in c]
    assert formats == ["bestaudio"]
    assert not list(folder.glob(".asr-*"))


def test_empty_caption_is_offered_by_backfill(video_fixture, monkeypatch):
    env, _, save = video_fixture
    monkeypatch.setattr(server, "_capture_caption_entries",
                        lambda *a, **kw: ([(0., 2., " ")], "captions", None))
    sidecar = save("full")
    assert sidecar["health"]["transcript"] == "missing"
    assert [item["key"] for item in server._transcript_backfill_scan()["items"]] == ["showep00001"]


def test_backfill_checks_legacy_caption_health(video_fixture):
    env, folder, save = video_fixture
    save("full")
    sidecar_path = folder / "episode.json"
    sidecar = json.loads(sidecar_path.read_bytes())
    sidecar["transcript"] = [{"start": 0, "end": 2, "text": ""}]
    sidecar_path.write_text(json.dumps(sidecar), encoding="utf-8")
    (folder / "episode.md").write_text("## Transcript\n", encoding="utf-8")
    with env.idx.write_transaction() as conn:
        conn.execute("UPDATE yoinks SET metadata_json=? WHERE video_id=?",
                     (json.dumps({"url": URL}), "showep00001"))
    assert [item["key"] for item in server._transcript_backfill_scan()["items"]] == ["showep00001"]


def test_light_publication_retry_keeps_request_budget(video_fixture):
    env, folder, save = video_fixture
    sidecar = save("agent_light")
    env.calls.clear()
    env.started["entities"] = 0
    server._finish_publication_retry(folder, sidecar, folder / "episode.md",
                                     {"metadata": _metadata(), "markdown_index_attempted": True})
    assert env.calls == [] and env.started["entities"] == 0


def test_generic_light_reads_caption_text_and_full_keeps_it(helper, monkeypatch):
    url = "https://video.example.test/episode"
    meta = {"title": "Fixture film", "duration": 9, "description": "A film."}
    monkeypatch.setattr(server, "_fetch_metadata", lambda url, **kw: dict(meta))
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    monkeypatch.setattr(server, "_capture_caption_entries",
                        lambda *a, **kw: ([(0, 9, "Words from the film.")], "uploaded", None))
    for detail in ("full", "light", "full"):
        result = tools.call_tool("uoink_url", {"url": url, "detail": detail})
        assert result["ok"], result
        if detail == "light":
            assert result["completeness"] == "complete"
            first = result["item_id"]
    assert result["item_id"] == first and result["completeness"] == "complete"


def test_generic_light_preserves_stored_words_when_captions_disappear(helper, monkeypatch):
    url = "https://video.example.test/retired-track"
    monkeypatch.setattr(server, "_fetch_metadata", lambda *a, **kw: {"title": "Fixture"})
    monkeypatch.setattr(server, "_extract_generic_transcript",
                        lambda meta: [{"start": 0, "end": 1, "text": "Archived words."}])
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    full = tools.call_tool("uoink_url", {"url": url})
    assert full["ok"] and full["completeness"] == "complete"
    monkeypatch.setattr(server, "_capture_caption_entries", lambda *a, **kw: ([], None, None))
    monkeypatch.setattr(server, "_read_settings", lambda: {"asr_fallback_enabled": False})
    light = tools.call_tool("uoink_url", {"url": url, "detail": "light"})
    assert light["item_id"] == full["item_id"] and light["completeness"] == "complete"
    row = helper.get_yoink(full["item_id"])
    assert "Archived words." in Path(row["corpus_path"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("tool", ["uoink_video", "uoink_url"])
@pytest.mark.parametrize("setting,explicit,expected", [
    (None, None, "full"), ("light", None, "light"), ("light", "full", "full"),
    ("full", "light", "light"), ("bogus", None, "full"),
])
def test_agent_video_detail(media, monkeypatch, tool, setting, explicit, expected):
    server.SETTINGS_PATH.write_text(json.dumps({"agent_default_detail": setting}), encoding="utf-8")
    modes = []
    save = server._run_extraction

    def record(*args, **kwargs):
        modes.append(kwargs.get("long_video_mode", "full"))
        return save(*args, **kwargs)

    monkeypatch.setattr(server, "_run_extraction", record)
    args = {"url": YT, **({"detail": explicit} if explicit else {})}
    reply = tools.call_tool(tool, args)
    assert reply["ok"] and reply["detail"] == expected
    assert modes == ["agent_light" if expected == "light" else "full"]


def test_capture_light_and_queue(media, monkeypatch, helper, capsys):
    monkeypatch.setattr(cli, "backend", lambda: server)
    media.busy = "A fixture save holds the slot."
    assert cli.main(["capture", YT, "--light"]) == 4
    queued = json.loads(capsys.readouterr().out)
    assert queued["queued"] and queued["detail"] == "light"
    assert helper.get_pending(queued["pending_id"])["long_video_mode"] == "agent_light"


def test_overlapping_full_upgrade_owns_the_extraction_slot(helper, monkeypatch):
    def completed_light(owner, *args, **kwargs):
        owner.completed_while_waiting = owner.reused_light = True
        owner.reused = {"ok": True}

    monkeypatch.setattr(server._ManualOwnership, "recheck", completed_light)
    with server._manual_extraction_ownership(YT) as owner:
        assert owner.ok and owner.process_lock_held


def test_dashboard_capture_ignores_agent_detail(media, monkeypatch):
    server.SETTINGS_PATH.write_text('{"agent_default_detail":"light"}', encoding="utf-8")
    handler = object.__new__(server.Handler)
    handler._send_json = lambda status, reply: (status, reply)
    modes = []
    save = server._run_extraction

    def record(*args, **kwargs):
        modes.append(kwargs["long_video_mode"])
        return save(*args, **kwargs)

    monkeypatch.setattr(server, "_run_extraction", record)
    handler._handle_extract({"url": YT, "detail": "light"})
    assert modes == ["full"]
    status, _ = handler._handle_extract({"url": YT, "long_video_mode": "agent_light"})
    assert status == 400


def test_agent_detail_setting_on_upgrade():
    for stored in ({}, {"agent_default_detail": "invalid"}):
        assert server._normalize_settings(stored)["agent_default_detail"] == "full"
    assert server._normalize_settings({"agent_default_detail": "light"})["agent_default_detail"] == "light"


def test_has_complete_retries_an_old_video(library, capsys):
    assert cli.main(["has", YT]) == 0
    ordinary = json.loads(capsys.readouterr().out)
    assert cli.main(["has", YT, "--complete"]) == 3
    strict = json.loads(capsys.readouterr().out)
    assert ordinary["results"] == strict["results"]
    item = strict["results"][0]
    assert item["saved"] and not item["complete"]
    assert item["items"][0]["completeness"] == "unknown"
    assert ordinary["summary"]["missing"] == 0
    assert strict["summary"]["missing"] == strict["summary"]["partial"] == 1


def test_light_and_complete_stdio(stdio):
    listing = stdio.request(11, "tools/list")["result"]["tools"]
    schemas = {item["name"]: item["inputSchema"]["properties"] for item in listing}
    for name in ("uoink_video", "uoink_url"):
        assert set(schemas[name]["detail"]["enum"]) == {"full", "light"}
    args = {"urls": [YT], "complete_only": True}
    reply = stdio.request(12, "tools/call", {"name": "uoink_has", "arguments": args})["result"]
    assert not reply["isError"]
    result = json.loads(reply["content"][0]["text"])
    assert result["results"][0]["saved"] and not result["results"][0]["complete"]
    assert result["summary"]["missing"] == result["summary"]["partial"] == 1


def assert_saved_facts(result, url, expected, missing, tmp_path, monkeypatch):
    assert result["ok"], result
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: tmp_path)
    link, = library_lookup.lookup_library([url])["results"]
    item = next(i for i in link["items"] if i["item_id"] == result["item_id"])
    for answer in (result, item):
        assert (answer["completeness"], answer["missing"]) == (expected, missing)
    assert link["complete"] == (expected == "complete")


@pytest.mark.parametrize("body, status, missing", [("", "empty", ["body"]), ("Local text.", "complete", [])])
def test_page_body_without_generated_title(helper, tmp_path, monkeypatch, body, status, missing):
    monkeypatch.setattr(server.page_extractor, "extract_page",
                        lambda idx, url, **kw: page_result(url, text=body))
    result = tools.call_tool("uoink_page", {"url": PAGE})
    assert_saved_facts(result, PAGE, status, missing, tmp_path, monkeypatch)


@pytest.mark.parametrize("text,metadata,status,missing", [
    ("Part of the text", {"text_cut_off": {"reason": "long_post"}}, "partial", ["thread"]),
    ("", {"x_capture": {"posts": [{"text": "", "text_completeness": "complete"}]}}, "empty", ["body"]),
    ("A reply", {"x_capture": {"posts": [{"text": "A reply", "missing_parent":
                                          {"id": "1001", "reason": "ancestor limit reached"}}]}},
     "partial", ["thread"]),
    ("A reply", {"x_capture": {"posts": [{"text": "A reply", "missing_parent":
                                          {"id": "1001", "reason": "outside same-author scope"}}]}},
     "complete", []),
])
def test_thread_facts_survive_lookup(helper, tmp_path, monkeypatch, text, metadata, status, missing):
    monkeypatch.setattr(server.x_extractor, "extract_x_thread", lambda url, **kw: {
        **page_result(url, text=text or "## Post details"), "metadata": metadata})
    result = tools.call_tool("uoink_x", {"url": X})
    assert_saved_facts(result, X, status, missing, tmp_path, monkeypatch)


def test_failed_video_stays_partial_on_lookup(media, tmp_path, monkeypatch):
    monkeypatch.setattr(server.x_extractor, "extract_x_thread", lambda url, **kw: {
        **page_result(url), "metadata": {"has_video": True}})
    def no_media(handler, body):
        return handler._send_json(200, {"ok": False, "error": "No media", "code": "not_found"})
    monkeypatch.setattr(server.Handler, "_handle_extract", no_media)
    result = tools.call_tool("uoink_url", {"url": X})
    assert_saved_facts(result, X, "partial", ["video"], tmp_path, monkeypatch)


@pytest.mark.parametrize("segments,description,status,missing", [
    ([], "", "empty", ["transcript"]),
    ([{"text": "   ", "start": 0}], "A description", "partial", ["transcript"]),
    ([{"text": "Spoken text.", "start": 0}], "", "complete", []),
])
def test_generic_video_transcript_facts(helper, tmp_path, monkeypatch, segments, description, status, missing):
    monkeypatch.setattr(server, "_fetch_metadata", lambda url: {"title": "Clip", "description": description})
    monkeypatch.setattr(server, "_extract_generic_transcript", lambda meta: segments)
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    result = tools.call_tool("uoink_url", {"url": PAGE})
    assert_saved_facts(result, PAGE, status, missing, tmp_path, monkeypatch)


def test_legacy_page_facts_do_not_open_sidecar(helper, tmp_path, monkeypatch):
    from uoink_core import storage
    helper.upsert_yoink({"video_id": "old-page", "slug": "old-page", "title": "Fixture",
                         "yoinked_at": "2026-01-01", "source_type": "page",
                         "metadata_json": json.dumps({"url": PAGE}),
                         "corpus_path": str(tmp_path / "old.md"),
                         "sidecar_path": str(tmp_path / "old.json")})
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: tmp_path)
    monkeypatch.setattr(storage, "read_checked_json", lambda *a: pytest.fail("opened old sidecar"))
    answer = library_lookup.lookup_library([PAGE], resolve_sidecar_roots=lambda _: [tmp_path])
    item, = answer["results"][0]["items"]
    assert (item["completeness"], item["missing"]) == ("unknown", [])


@pytest.mark.parametrize("kind", ["video", "short_video", "episode"])
def test_indexed_media_words(kind):
    row = {"source_type": kind, "metadata_json": json.dumps({"has_transcript_words": False})}
    assert library_lookup.item_completeness(row) == {"completeness": "empty", "missing": ["transcript"]}

@pytest.mark.parametrize("kind, engine, header, section", [
    ("reddit_thread", "reddit-json", "**r/fixture**", "(No comments cleared the score threshold.)"),
    ("hn_thread", "hn-algolia", "**Hacker News**", "(No public comments.)"),
])
def test_thread_without_posts_or_comments(helper, kind, engine, header, section):
    import page_extractor
    title = "Empty fixture"
    md = f"# {title}\n\n{header}\n\n**Source:** {PAGE}\n\n## Top comments\n\n{section}\n"
    extracted = {**page_result(PAGE, title, md), "metadata": {"comments_captured": 0},
                 "extraction_engine": engine}
    item = page_extractor.persist_page_yoink(helper, extracted, source_type=kind, data_root=server.DESKTOP_ROOT)
    assert library_lookup.item_completeness(helper.get_yoink(item)) == {"completeness": "empty", "missing": ["body"]}


def test_legacy_transcript_citations_answer_both_readers(helper, tmp_path, monkeypatch):
    item = "abcdefghijk"
    helper.upsert_yoink({"video_id": item, "slug": item, "source_type": "video",
                         "yoinked_at": "2026-01-01", "title": "Indexed cues",
                         "metadata_json": json.dumps({"url": YT}),
                         "corpus_path": "old.md", "sidecar_path": "old.json"})
    helper.insert_citations(item, [{"kind": "transcript_chunk", "seq": 0, "text": "Already indexed."}])
    result = tools._single_save_result("uoink_video", {"url": YT}, {"ok": True, "video_id": item})
    assert_saved_facts(result, YT, "complete", [], tmp_path, monkeypatch)


def test_old_video_with_indexed_missing_transcript_and_screenshots(helper, tmp_path, monkeypatch):
    item = "abcdefghijk"
    helper.upsert_yoink({"video_id": item, "slug": item, "source_type": "video",
                         "yoinked_at": "2026-01-01", "title": "Stills",
                         "metadata_json": json.dumps({"url": YT}),
                         "health_score_json": json.dumps({"transcript": "missing", "screenshots": "ok"}),
                         "corpus_path": "old.md", "sidecar_path": "old.json"})
    result = tools._single_save_result("uoink_video", {"url": YT}, {"ok": True, "video_id": item})
    assert_saved_facts(result, YT, "partial", ["transcript"], tmp_path, monkeypatch)


def test_tidy_and_restore_update_transcript_facts(tmp_path, monkeypatch):
    import transcript_review
    from tests.test_transcript_backfill import Library
    lib = Library(tmp_path, monkeypatch)
    try:
        vid = "abcdefghijk"
        lib.add_video(vid, url=YT, video_id=vid, title="Music", duration=10,
                      saved_at="2026-01-01", words=[(0, 2, "[Music]")])
        for options, expected in [({"apply": True}, "partial"), ({"restore": (vid, 1)}, "complete")]:
            assert transcript_review.tidy(server, **options)["ok"]
            row = lib.idx.get_yoink(vid)
            assert json.loads(row["metadata_json"])["has_transcript_words"] == (expected == "complete")
            result = tools._single_save_result("uoink_video", {"url": YT}, {"ok": True, "video_id": vid})
            assert_saved_facts(result, YT, expected, ["transcript"] if expected == "partial" else [],
                               lib.data, monkeypatch)
    finally:
        lib.idx.close()


def test_repaired_x_video_marker_updates_completeness(helper, tmp_path, monkeypatch):
    from tests.test_x_text_repair import MEDIA, video_save
    import x_text_repair
    vid = video_save(helper, tmp_path / "library", "fixture-video", MEDIA["tweet_id"],
                     MEDIA["syndication"]["text"], title="Fixture")
    row = helper.get_yoink(vid)
    url = json.loads(row["metadata_json"])["url"]
    with helper.write_transaction() as db:
        db.execute("UPDATE yoinks SET metadata_json=? WHERE video_id=?", (json.dumps({
            "url": url, "has_transcript_words": True, "x_text": {"text_completeness": "truncated"}}), vid))
    row = helper.get_yoink(vid)
    assert library_lookup.item_completeness(row)["missing"] == ["thread"]
    record = {"text": MEDIA["full_text"], "description": MEDIA["full_text"], "text_completeness": "complete",
              "long_post": True, "provider": "fixture"}
    assert x_text_repair.rewrite_video(row, record, index=helper)["outcome"] == "fixed"
    result = tools._single_save_result("uoink_video", {"url": url}, {"ok": True, "video_id": vid})
    assert_saved_facts(result, url, "complete", [], tmp_path, monkeypatch)
