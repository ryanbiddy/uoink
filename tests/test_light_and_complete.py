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
from tests.test_agent_has import RD as RD_HAS, WEB as WEB_HAS, library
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
            if env.behaviour.get("comments_worker_fails"):
                raise subprocess.CalledProcessError(1, cmd, stderr=b"comments unavailable")
            template = Path(cmd[cmd.index("-o") + 1])
            (template.parent / "showep00001_yoink_comments.info.json").write_text(
                json.dumps({"comments": env.behaviour.get("full_comments", comments)}), encoding="utf-8")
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


@pytest.mark.parametrize("stored", ["", "{not json", None])
def test_light_resave_of_legacy_row_with_bad_metadata(video_fixture, stored):
    env, folder, save = video_fixture
    save("full")
    with env.idx.write_transaction() as conn:
        conn.execute("UPDATE yoinks SET metadata_json=? WHERE video_id=?", (stored, "showep00001"))
    save("agent_light")
    meta = json.loads(env.idx.get_yoink("showep00001")["metadata_json"])
    assert meta["has_transcript_words"] is True


def test_full_adds_to_light(video_fixture):
    env, folder, save = video_fixture
    light = save("agent_light")
    before = _files(folder)
    env.behaviour["subs"] = "none"
    full = save("full")
    files = _files(folder)
    assert full["transcript"] == light["transcript"]
    assert files["transcript.txt"] == before["transcript.txt"]
    # The refetch succeeded, so top-comments.json is rewritten from it.
    assert json.loads(files["top-comments.json"]) == full["comments"][:20]
    assert "screenshots/shot_0001.jpg" in files and "thumbnail.jpg" in files
    assert "showep00001_yoink_comments.info.json" in files


@pytest.fixture
def x_video(video_fixture, monkeypatch):
    """The answer is the first video of an X post with two."""
    fetch, first = server._fetch_metadata, {}

    def answer(*args, **kwargs):
        return dict(fetch(*args, **kwargs), **first)
    monkeypatch.setattr(server, "_fetch_metadata", answer)
    return *video_fixture, first


def test_a_full_save_drops_words_an_old_save_read_from_another_x_video(x_video):
    env, folder, save, first = x_video
    old = save("agent_light")  # by 3.22.0: it doesn't say whose words these are
    spoken = old["transcript"][0]["text"]
    assert "x_video_id" not in old and spoken in (folder / "transcript.txt").read_text(encoding="utf-8")
    first.update(x_video_id="1", x_video_notice="X lists 2 videos")
    env.behaviour["subs"] = "none"
    full = save("full")
    assert full["transcript"] == [] and full["x_video_id"] == "1"
    texts = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in folder.rglob("*")
             if p.suffix in (".txt", ".srt", ".vtt", ".md", ".json")}
    assert [name for name, text in texts.items() if spoken in text] == []
    assert "x_video" not in texts["metadata.json"]


def test_a_full_save_keeps_the_words_of_a_new_light_save_without_a_length(x_video):
    env, folder, save, first = x_video
    first.update(x_video_id="1", x_video_notice="X lists 2 videos", duration=None)
    light = save("agent_light")
    assert light["transcript"] and not light["duration_seconds"] and light["x_video_id"] == "1"
    env.behaviour["subs"] = "none"
    first["duration"] = 9
    assert save("full")["transcript"] == light["transcript"]
    assert light["transcript"][0]["text"] in (folder / "transcript.txt").read_text(encoding="utf-8")


def test_words_a_second_light_save_finds_are_known_to_be_the_first_x_videos(x_video):
    env, folder, save, first = x_video
    subs = env.behaviour.get("subs")
    env.behaviour["subs"] = "none"
    assert save("agent_light")["transcript"] == []  # an old save without words
    first.update(x_video_id="1", x_video_notice="X lists 2 videos")
    env.behaviour["subs"] = subs
    found = save("agent_light")
    assert found["transcript"] and found["x_video_id"] == "1"
    env.behaviour["subs"] = "none"
    assert save("full")["transcript"] == found["transcript"]


@pytest.mark.parametrize("refetch", ["fails", "works"])
def test_full_after_light_keeps_comments_until_refetched(video_fixture, refetch):
    env, folder, save = video_fixture
    light = save("agent_light")
    assert len(light["comments"]) == 20
    env.behaviour["comments_worker_fails"] = refetch == "fails"
    full = save("full")
    corpus = (folder / "episode.md").read_text(encoding="utf-8")
    comments = corpus.split(server.COMMENTS_START_MARK, 1)[1].split(server.COMMENTS_END_MARK, 1)[0]
    assert full["comments_status"] == "fetched"
    top = json.loads((folder / "top-comments.json").read_text(encoding="utf-8"))
    if refetch == "fails":
        assert full["comments"] == light["comments"] == top
        assert "> Comment 26" in comments and "> Comment 7" in comments and "> Comment 6" not in comments
    else:
        assert len(full["comments"]) == 27 and "> Comment 0" in comments
        assert top == full["comments"][:20]


def test_successful_refetch_rewrites_top_comments(video_fixture):
    env, folder, save = video_fixture
    save("agent_light")
    env.behaviour["full_comments"] = [{"id": f"n{n}", "text": f"Newer {n}", "like_count": 100 + n}
                                      for n in range(30)]
    full = save("full")
    top = json.loads((folder / "top-comments.json").read_text(encoding="utf-8"))
    assert [c["text"] for c in top] == [f"Newer {n}" for n in range(29, 9, -1)]
    assert top == full["comments"][:20]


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


SPOKEN = ("welcome back to the show", "today we talk about tide pools")


def _legacy_empty_cue_markdown(md, layout):
    """The corpus a pre-3.20 save left for a caption track of empty cues."""
    if layout == "media":  # Phase 6 renderer: the cue headings stay, the text line is blank
        for line in SPOKEN:
            assert md.count(f"\n{line}\n") == 1
            md = md.replace(f"\n{line}\n", "\n\n")
        return md
    start, end = server._corpus_transcript_bounds(md)  # v1 renderer: "[0:00] " lines
    return md[:start] + "## Transcript\n\n[0:01] \n[0:03] \n\n" + md[end:]


@pytest.mark.parametrize("layout", ["media", "v1"])
def test_backfill_checks_legacy_caption_health(video_fixture, layout):
    env, folder, save = video_fixture
    save("full")
    sidecar_path = folder / "episode.json"
    sidecar = json.loads(sidecar_path.read_bytes())
    sidecar["transcript"] = [{"start": 0, "end": 2, "text": ""}]
    sidecar_path.write_text(json.dumps(sidecar), encoding="utf-8")
    corpus = folder / "episode.md"
    md = corpus.read_text(encoding="utf-8")
    assert server._corpus_has_words(md)
    corpus.write_text(_legacy_empty_cue_markdown(md, layout), encoding="utf-8")
    with env.idx.write_transaction() as conn:
        conn.execute("UPDATE yoinks SET metadata_json=? WHERE video_id=?",
                     (json.dumps({"url": URL}), "showep00001"))
        # An empty cue indexed no spoken text either.
        conn.execute("UPDATE citations SET text='' WHERE video_id=? AND kind='transcript_chunk'",
                     ("showep00001",))
    item, = server._transcript_backfill_scan()["items"]
    assert item["key"] == "showep00001"
    assert server._transcript_backfill_apply(item, [(0., 2., "Fresh words")], "asr") == "applied"
    assert server._corpus_has_words(corpus.read_text(encoding="utf-8"))


def test_backfill_scan_skips_indexed_words_without_opening_sidecars(video_fixture, monkeypatch):
    env, folder, save = video_fixture
    save("full")
    with env.idx.write_transaction() as conn:
        conn.execute("UPDATE yoinks SET metadata_json=? WHERE video_id=?",
                     (json.dumps({"url": URL}), "showep00001"))
        spoken = conn.execute("SELECT count(*) FROM citations WHERE video_id=? AND kind='transcript_chunk' "
                              "AND trim(text) <> ''", ("showep00001",)).fetchone()[0]
    assert spoken
    opened = []
    read = server.read_checked_json
    monkeypatch.setattr(server, "read_checked_json", lambda root, path, *a, **kw: (
        opened.append(Path(path).name), read(root, path, *a, **kw))[1])
    assert server._transcript_backfill_scan()["items"] == []
    assert "episode.json" not in opened


def test_corpus_words_need_text_after_the_stamp():
    assert server._corpus_has_words("## Transcript\n\n[0:01] Words here\n\n---\n")
    assert not server._corpus_has_words("## Transcript\n\n[0:01]   \n\n---\n")
    assert server._corpus_has_words("## Transcript\n\n### Chapter: Intro (0:00)\n\n[0:00] Hi\n\n---\n")
    phase6 = ("## Chapters\n\n- [0:00](https://example.test): Intro\n\n## Transcript\n\n"
              "Speaker labels: diarization off\n\n### [00:00:00.000–00:00:02.000](https://example.test)\n\n"
              "**Speaker provenance:** source metadata (fixture).\n\n{text}\n\n---\n")
    assert server._corpus_has_words(phase6.format(text="Spoken words."))
    assert not server._corpus_has_words(phase6.format(text="  "))
    # The generic /extract/any corpus writes its cues as a list.
    generic = "# Clip\n\n**Source:** https://video.example.test/a\n\n## Transcript\n\n{line}\n"
    assert server._corpus_has_words(generic.format(line="- [00:00:09] Spoken words."))
    assert not server._corpus_has_words(generic.format(line="- [00:00:09] "))
    real_chapter = "## Chapters\n\n- [00:00:00.000–00:00:30.000](https://example.test): Intro\n\n## Transcript\n\n"
    assert not server._corpus_has_words(real_chapter + "- [0:00] \n")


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
    for detail in ("light", "full"):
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
    full = tools.call_tool("uoink_url", {"url": url, "detail": "full"})
    assert full["ok"] and full["completeness"] == "complete"
    monkeypatch.setattr(server, "_capture_caption_entries", lambda *a, **kw: ([], None, None))
    monkeypatch.setattr(server, "_read_settings", lambda: {"asr_fallback_enabled": False})
    light = tools.call_tool("uoink_url", {"url": url, "detail": "light"})
    assert light["item_id"] == full["item_id"] and light["completeness"] == "complete"
    row = helper.get_yoink(full["item_id"])
    assert "Archived words." in Path(row["corpus_path"]).read_text(encoding="utf-8")


GENERIC = "https://video.example.test/fixture-talk"
REAL_GENERIC_TRANSCRIPT = server._extract_generic_transcript


@pytest.fixture
def generic(helper, monkeypatch):
    """The /extract/any generic path with recorded caption requests."""
    state = {"meta": {"title": "Fixture talk", "description": "A talk."}, "captions": [], "cues": [],
             "caption_calls": 0}
    monkeypatch.setattr(server, "_fetch_metadata", lambda url, **kw: dict(state["meta"]))
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    monkeypatch.setattr(server, "_read_settings", lambda: {"asr_fallback_enabled": False})
    monkeypatch.setattr(server, "_extract_generic_transcript", lambda meta: [dict(c) for c in state["cues"]])

    def captions(*a, **kw):
        state["caption_calls"] += 1
        return list(state["captions"]), "uploaded", None
    monkeypatch.setattr(server, "_capture_caption_entries", captions)

    def save(detail):
        result = tools.call_tool("uoink_url", {"url": GENERIC, "detail": detail})
        if not result["ok"]:
            return result, None, None
        row = helper.get_yoink(result["item_id"])
        sidecar = json.loads(Path(row["sidecar_path"]).read_text(encoding="utf-8"))
        return result, sidecar, json.loads(row["metadata_json"])
    state["save"] = save
    return state


def _cues(*texts):
    return [{"start": n, "end": n + 1, "text": text} for n, text in enumerate(texts)]


def test_generic_light_resave_keeps_a_full_save(generic):
    generic["cues"] = _cues("One.", "[Music]", "Two.", "Three.")
    full, before, _ = generic["save"]("full")
    assert [c["text"] for c in before["transcript"]] == ["One.", "Two.", "Three."]
    assert before["held_transcript_lines"]
    folder = Path(full["folder"])
    files = _files(folder)
    generic["captions"] = [(0, 1, "Only one.")]
    generic["meta"]["comments"] = [{"id": "1", "text": "A comment", "like_count": 1}]
    light, after, meta = generic["save"]("light")
    assert light["ok"] and light["item_id"] == full["item_id"] and light["completeness"] == "complete"
    assert generic["caption_calls"] == 0  # words are stored, so no caption request
    assert after["transcript"] == before["transcript"]
    assert after["held_transcript_lines"] == before["held_transcript_lines"]
    assert "long_video_mode" not in after and "long_video_mode" not in meta
    changed = _files(folder)
    assert {name: changed[name] for name in files} == files
    assert json.loads(changed["top-comments.json"])[0]["text"] == "A comment"


def test_generic_light_resave_fills_missing_words(generic):
    generic["cues"] = _cues("[Music]")
    full, before, _ = generic["save"]("full")
    assert full["completeness"] != "complete"
    generic["captions"] = [(0, 1, "Spoken at last.")]
    light, after, meta = generic["save"]("light")
    assert light["completeness"] == "complete" and generic["caption_calls"] == 1
    assert [c["text"] for c in after["transcript"]] == ["Spoken at last."]
    # The shared backfill writer keeps the old held lines in the Restore backup.
    assert before["held_transcript_lines"] and after["transcript_backup"]
    assert "long_video_mode" not in after and "long_video_mode" not in meta


def test_generic_light_resave_keeps_comments(generic):
    generic["captions"] = [(0, 1, "Light words.")]
    generic["meta"]["comments"] = [{"id": str(n), "text": f"Comment {n}", "like_count": n} for n in range(5)]
    _, first, _ = generic["save"]("light")
    assert len(first["comments"]) == 5 and first["long_video_mode"] == "agent_light"
    generic["meta"]["comments"] = generic["meta"]["comments"][:2]
    generic["captions"] = []
    _, again, _ = generic["save"]("light")
    assert again["comments"] == first["comments"] and again["transcript"] == first["transcript"]


@pytest.mark.parametrize("new_captions, kept", [([(0, 1, "New full words.")], False), ([], True)])
def test_generic_full_after_light_is_full(generic, monkeypatch, new_captions, kept):
    monkeypatch.setattr(server, "_extract_generic_transcript", REAL_GENERIC_TRANSCRIPT)
    generic["captions"] = [(0, 1, "Light words.")]
    generic["meta"]["comments"] = [{"id": "1", "text": "A comment", "like_count": 1}]
    _, light, light_meta = generic["save"]("light")
    assert light["long_video_mode"] == light_meta["long_video_mode"] == "agent_light"
    generic["captions"] = new_captions
    generic["meta"].pop("comments")
    generic["meta"]["subtitles"] = {"en": [{"ext": "vtt", "url": "https://video.example.test/en.vtt"}]}
    result, full, meta = generic["save"]("full")
    assert result["ok"] and result["detail"] == "full" and result["completeness"] == "complete"
    assert "long_video_mode" not in full and "long_video_mode" not in meta
    assert [c["text"] for c in full["transcript"]] == (["Light words."] if kept else ["New full words."])
    assert full["comments"] == light["comments"]


def test_generic_second_full_save_keeps_light_words(generic, monkeypatch):
    """The real metadata reader gives caption-track rows with no text."""
    monkeypatch.setattr(server, "_extract_generic_transcript", REAL_GENERIC_TRANSCRIPT)
    generic["meta"]["subtitles"] = {"en": [{"ext": "vtt", "url": "https://video.example.test/en.vtt"}]}
    assert server._extract_generic_transcript(generic["meta"]) and not any(
        row.get("text") for row in server._extract_generic_transcript(generic["meta"]))
    generic["captions"] = [(0, 1, "Light words.")]
    generic["meta"]["comments"] = [{"id": "1", "text": "A comment", "like_count": 1}]
    _, light, _ = generic["save"]("light")
    generic["captions"] = []
    generic["meta"].pop("comments")
    for _ in range(2):
        result, full, meta = generic["save"]("full")
        assert result["ok"] and result["completeness"] == "complete"
        assert [c["text"] for c in full["transcript"]] == ["Light words."]
        assert full["comments"] == light["comments"]
        assert "long_video_mode" not in full and "long_video_mode" not in meta
        assert meta["has_transcript_words"] is True
    generic["captions"] = [(0, 2, "Newer caption words.")]
    result, full, meta = generic["save"]("full")
    assert [c["text"] for c in full["transcript"]] == ["Newer caption words."]
    assert full["comments"] == light["comments"] and "long_video_mode" not in meta


def test_generic_light_stall_is_retryable(generic, monkeypatch, helper):
    monkeypatch.setattr(server, "_light_transcript", lambda *a, **kw: (
        [], None, {"status": "failed", "stopped": True, "error": "Transcription stopped making progress."}))
    result, _, _ = generic["save"]("light")
    assert not result["ok"] and result["retryable"] and "Transcription stopped" in result["error"]
    assert not helper.list_capture_sources()
    generic["cues"] = _cues("[Music]")
    full, before, _ = generic["save"]("full")
    files = _files(Path(full["folder"]))
    result, _, _ = generic["save"]("light")
    assert not result["ok"] and result["retryable"]
    assert _files(Path(full["folder"])) == files


@pytest.mark.parametrize("tool", ["uoink_video", "uoink_url"])
@pytest.mark.parametrize("setting,explicit,expected", [
    (None, None, "light"), ("light", None, "light"), ("light", "full", "full"),
    ("full", "light", "light"), ("bogus", None, "light"), ("full", None, "full"),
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


def test_explicit_long_video_mode_beats_agent_setting(media, monkeypatch):
    server.SETTINGS_PATH.write_text(json.dumps({"agent_default_detail": "light"}), encoding="utf-8")
    modes = []
    save = server._run_extraction

    def record(*args, **kwargs):
        modes.append(kwargs.get("long_video_mode", "full"))
        return save(*args, **kwargs)

    monkeypatch.setattr(server, "_run_extraction", record)
    reply = tools.call_tool("uoink_url", {"url": YT, "long_video_mode": "lite"})
    assert reply["ok"] and reply["detail"] == "full"
    assert modes == ["lite"]


def test_capture_light_and_queue(media, monkeypatch, helper, capsys):
    monkeypatch.setattr(cli, "backend", lambda: server)
    media.busy = "A fixture save holds the slot."
    assert cli.main(["capture", YT, "--light"]) == 4
    queued = json.loads(capsys.readouterr().out)
    assert queued["queued"] and queued["detail"] == "light"
    assert helper.get_pending(queued["pending_id"])["long_video_mode"] == "agent_light"


def test_queued_answer_reports_the_saved_row_or_none(media, helper):
    media.busy = "A fixture save holds the slot."
    first = tools.call_tool("uoink_video", {"url": YT})
    assert first["queued"] and (first["completeness"], first["missing"]) == ("none", [])
    media.busy = None
    saved = tools.call_tool("uoink_video", {"url": YT})
    with helper.write_transaction() as conn:  # the fixture's save has words
        conn.execute("UPDATE yoinks SET metadata_json=? WHERE video_id=?",
                     (json.dumps({"url": YT, "has_transcript_words": True}), saved["item_id"]))
    media.busy = "A fixture save holds the slot."
    again = tools.call_tool("uoink_video", {"url": YT, "detail": "light"})
    assert again["queued"] and (again["completeness"], again["missing"]) == ("complete", [])


def test_failed_answer_without_a_row_is_none(media):
    failed = tools.call_tool("uoink_video", {"url": YT, "shelf": "   "})
    assert not failed["ok"] and (failed["completeness"], failed["missing"]) == ("none", [])


def test_overlapping_full_upgrade_owns_the_extraction_slot(helper, monkeypatch):
    def completed_light(owner, *args, **kwargs):
        owner.completed_while_waiting = owner.reused_light = True
        owner.reused = {"ok": True}

    monkeypatch.setattr(server._ManualOwnership, "recheck", completed_light)
    with server._manual_extraction_ownership(YT) as owner:
        assert owner.ok and owner.process_lock_held


def test_dashboard_defaults_to_full_and_honors_explicit_light(media, monkeypatch):
    server.SETTINGS_PATH.write_text('{"agent_default_detail":"light"}', encoding="utf-8")
    handler = object.__new__(server.Handler)
    handler._send_json = lambda status, reply: (status, reply)
    modes = []
    save = server._run_extraction

    def record(*args, **kwargs):
        modes.append(kwargs["long_video_mode"])
        return save(*args, **kwargs)

    monkeypatch.setattr(server, "_run_extraction", record)
    handler._handle_extract({"url": YT})
    assert modes == ["full"]
    handler._handle_extract({"url": YT, "detail": "light"})
    assert modes == ["full", "agent_light"]
    status, _ = handler._handle_extract({"url": YT, "long_video_mode": "agent_light"})
    assert status == 400


def test_agent_detail_setting_on_upgrade():
    for stored in ({}, {"agent_default_detail": "invalid"}):
        assert server._normalize_settings(stored)["agent_default_detail"] == "light"
    assert server._normalize_settings({"agent_default_detail": "full"})["agent_default_detail"] == "full"
    assert server._normalize_settings({"agent_default_detail": "light"})["agent_default_detail"] == "light"


def test_has_complete_leaves_an_unjudged_old_video_alone(library, capsys):
    assert cli.main(["has", YT]) == 0
    ordinary = json.loads(capsys.readouterr().out)
    assert cli.main(["has", YT, "--complete"]) == 0
    complete = json.loads(capsys.readouterr().out)
    assert cli.main(["has", YT, "--strict"]) == 3
    strict = json.loads(capsys.readouterr().out)
    assert ordinary["results"] == complete["results"] == strict["results"]
    item = strict["results"][0]
    assert item["saved"] and item["complete"] is None
    assert item["items"][0]["completeness"] == "unknown"
    for answer in (ordinary, complete):
        assert answer["summary"]["missing"] == answer["summary"]["partial"] == 0
        assert answer["summary"]["unknown"] == 1
    assert strict["summary"]["missing"] == strict["summary"]["unknown"] == 1


def test_has_summary_adds_up(library, capsys):
    import index
    with index.Index.open(library) as db, db.write_transaction() as conn:
        for vid, meta in [("abcdefghijk", {"has_transcript_words": True}),
                          ("web_id", {"url": WEB_HAS, "has_body": False})]:
            conn.execute("UPDATE yoinks SET metadata_json=? WHERE video_id=?", (json.dumps(meta), vid))
    links = [YT, WEB_HAS, RD_HAS, "https://example.test/never-saved"]
    expected = {(): (3, 1), ("--complete",): (2, 2), ("--strict",): (1, 3)}
    for flags, (saved, missing) in expected.items():
        assert cli.main(["has", *links, *flags]) == 3
        answer = json.loads(capsys.readouterr().out)
        assert [r["complete"] for r in answer["results"]] == [True, False, None, False]
        assert [r["saved"] for r in answer["results"]] == [True, True, True, False]
        summary = answer["summary"]
        assert (summary["saved"], summary["missing"], summary["partial"], summary["unknown"]) == (
            saved, missing, 1, 1)
        assert summary["checked"] == summary["saved"] + summary["missing"] == 4
    for links, flags, code in [([YT, RD_HAS], ["--complete"], 0), ([YT, RD_HAS], ["--strict"], 3),
                               ([YT, WEB_HAS], ["--complete"], 3), ([YT, WEB_HAS], [], 0)]:
        assert cli.main(["has", *links, *flags]) == code
        capsys.readouterr()


def test_partial_match_beats_unknown_one(library, capsys):
    """X matches two rows: the video is partial, the post text row is unknown."""
    import index
    X_HAS = "https://x.com/example/status/123"
    with index.Index.open(library) as db:
        with db.write_transaction() as conn:
            conn.execute("UPDATE yoinks SET metadata_json=? WHERE video_id='123'", (json.dumps(
                {"url": X_HAS, "has_transcript_words": False, "has_supporting_content": True}),))
        assert library_lookup.link_completeness(X_HAS, lambda: db) == {
            "completeness": "partial", "missing": ["transcript"]}
    for flags in ([], ["--complete"], ["--strict"]):
        code = cli.main(["has", X_HAS, *flags])
        answer = json.loads(capsys.readouterr().out)
        link, = answer["results"]
        assert {i["completeness"] for i in link["items"]} == {"partial", "unknown"}
        assert link["complete"] is False
        assert (answer["summary"]["partial"], answer["summary"]["unknown"]) == (1, 0)
        assert code == (0 if not flags else 3)


def test_light_and_complete_stdio(stdio, env):
    listing = stdio.request(11, "tools/list")["result"]["tools"]
    schemas = {item["name"]: item["inputSchema"]["properties"] for item in listing}
    full = env["UOINK_MCP_TOOLSET"] == "full"
    assert ("uoink_url" in schemas) is full
    video_tools = ("uoink_video", "uoink_url") if full else ("uoink_video",)
    for name in video_tools:
        assert set(schemas[name]["detail"]["enum"]) == {"full", "light", "captions"}
        for policy in ("original_language", "highlights"):
            assert schemas[name][policy]["type"] == "boolean"
    assert schemas["uoink_has"]["strict"]["type"] == "boolean"
    for request_id, extra, missing in [(12, {}, 0), (13, {"strict": True}, 1)]:
        args = {"urls": [YT], "complete_only": True, **extra}
        reply = stdio.request(request_id, "tools/call", {"name": "uoink_has", "arguments": args})["result"]
        assert not reply["isError"]
        result = json.loads(reply["content"][0]["text"])
        assert result["results"][0]["saved"] and result["results"][0]["complete"] is None
        assert result["summary"]["missing"] == missing and result["summary"]["unknown"] == 1


def test_docs_name_every_completeness_value_and_exit_3():
    root = Path(__file__).resolve().parents[1]
    reference = (root / "docs/cli.md").read_text(encoding="utf-8")
    save_results = reference.split("## Single-save results", 1)[1].split("\n## ", 1)[0]
    row = next(line for line in save_results.splitlines() if line.startswith("| `completeness` |"))
    enum = tools.OUTPUT_SCHEMAS["uoink_note"]["properties"]["completeness"]["enum"]
    assert set(enum) == {"complete", "partial", "empty", "unknown", "none"}
    assert all(f"`{value}`" in row for value in enum)
    assert "Every `uoink_video` and `uoink_url` answer carries `detail`" in reference
    assert "--strict" in reference and "`checked` is `saved` plus `missing`" in reference
    for path in ("skills/uoink", "agent-kit/skills/uoink", "agent-kit/plugins/uoink/skills/uoink"):
        skill = (root / path / "SKILL.md").read_text(encoding="utf-8")
        assert "with `--complete`, also a link with only partial or empty saves" in skill
        assert "with `--strict`" in skill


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
    ("", {"x_capture": {"posts": [{"text": "", "media": [{"type": "photo"}], "quote": None,
                                   "attachments": {}}]}}, "complete", []),
    ("", {"x_capture": {"posts": [{"text": "", "media": [], "quote": None,
                                   "attachments": {"poll": {"options": ["Yes", "No"]}}}]}}, "complete", []),
    ("", {"x_capture": {"posts": [{"text": "", "media": [], "quote": None,
                                   "attachments": {"card": {"title": "Fixture card"}}}]}}, "complete", []),
    ("A long post", {"x_capture": {"posts": [{"text": "A long post"}]},
                     "x_text": {"long_post": True, "text_completeness": "unknown", "quote_complete": True}},
     "partial", ["thread"]),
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
    result = tools.call_tool("uoink_url", {"url": PAGE, "detail": "full"})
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


def test_podcast_blank_cue_never_reaches_the_index():
    """episode_to_corpus sets has_transcript_words from segments this loader
    returns, and the loader refuses a blank cue, so a blank-only episode is
    never published as having words."""
    import podcasts
    blank = json.dumps({"segments": [{"start": 0, "end": 1, "text": "   "}]}).encode()
    with pytest.raises(ValueError, match="invalid timing or text"):
        podcasts._transcript_from_bytes(blank)
    _, segments = podcasts._transcript_from_bytes(
        json.dumps({"segments": [{"start": 0, "end": 1, "text": " Spoken. "}]}).encode())
    assert [s["text"] for s in segments] == ["Spoken."]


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


@pytest.mark.parametrize("kind", ["page", "x_article"])
@pytest.mark.parametrize("heading", ["# AI_2026 [Draft]", "# AI\\_2026 \\[Draft\\]"])
def test_title_only_page_has_no_body(helper, kind, heading):
    import page_extractor
    extracted = page_result(PAGE, "AI_2026 [Draft]", heading + "\n")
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
            "url": url, "has_transcript_words": True,
            "x_text": {"long_post": True, "text_completeness": "truncated", "quote_complete": True}}), vid))
    row = helper.get_yoink(vid)
    assert library_lookup.item_completeness(row)["missing"] == ["thread"]
    record = {"text": MEDIA["full_text"], "description": MEDIA["full_text"], "text_completeness": "complete",
              "long_post": True, "provider": "fixture"}
    assert x_text_repair.rewrite_video(row, record, index=helper)["outcome"] == "fixed"
    result = tools._single_save_result("uoink_video", {"url": url}, {"ok": True, "video_id": vid})
    assert_saved_facts(result, url, "complete", [], tmp_path, monkeypatch)


@pytest.mark.parametrize("stored", [None, "{not json"])
def test_x_repair_of_row_without_readable_metadata(helper, tmp_path, stored):
    """A row whose index metadata can't be read never held a cut-off marker,
    so lookup can't say "thread" before or after the file repair."""
    from tests.test_x_text_repair import MEDIA, video_save
    import x_text_repair
    vid = video_save(helper, tmp_path / "library", "fixture-video", MEDIA["tweet_id"],
                     MEDIA["syndication"]["text"], title="Fixture")
    with helper.write_transaction() as db:
        db.execute("UPDATE yoinks SET metadata_json=? WHERE video_id=?", (stored, vid))
    row = helper.get_yoink(vid)
    assert "thread" not in library_lookup.item_completeness(row)["missing"]
    record = {"text": MEDIA["full_text"], "description": MEDIA["full_text"], "text_completeness": "complete",
              "long_post": True, "provider": "fixture"}
    assert x_text_repair.rewrite_video(row, record, index=helper)["outcome"] == "fixed"
    row = helper.get_yoink(vid)
    assert row["metadata_json"] == stored
    assert "thread" not in library_lookup.item_completeness(row)["missing"]
