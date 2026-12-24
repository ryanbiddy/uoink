"""A title never fails a save because of the file names made from it.

Windows refuses a path of 260 characters or more unless long paths are turned
on, and helper programs may refuse one even then. These checks measure every
path a save writes, so they hold on any platform. Everything is offline.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

import podcasts
import server
import uoink_cli as cli
import uoink_mcp_tools as tools
from uoink_core import storage
from tests.test_podcast_corpus_bridge import _seed_episode
from tests.test_shelf_hand_set import helper  # noqa: F401

LIMIT = 259
ODD = ("CON: \u201cWhy\u201d AI/agents \\ <win> | ok? * \u202eRTL\u202c e\u0301 \U0001F600\t\x01"
       " Territory - Main Street Boring Local Business Marketing Tea . . ") * 3
TITLES = ["A" * 300, ODD, "\U0001F600" * 200, "CON", "nul.txt", "...", "Clip"]


# Record writes, including temporary names that disappear before a save ends.
# Paths written by the test's own fakes are kept too: they
# stand in for yt-dlp and ffmpeg, which write the same names.
_RECORDINGS = []


def _audit(event, args):
    if not _RECORDINGS:
        return
    if event == "open":
        path, mode, flags = args
        if not ((isinstance(mode, str) and set(mode) & set("wax+"))
                or (mode is None and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))):
            return
    elif event in ("os.mkdir",):
        path = args[0]
    elif event in ("os.rename", "os.replace", "os.link", "shutil.copyfile"):
        path = args[1]
    else:
        return
    if isinstance(path, (str, os.PathLike)):
        _RECORDINGS[-1].add(os.fspath(path))


sys.addaudithook(_audit)


@contextmanager
def written():
    paths = set()
    _RECORDINGS.append(paths)
    try:
        yield paths
    finally:
        _RECORDINGS.remove(paths)


def record_saved_files(paths, folder):
    # On POSIX, atomic_output opens and renames relative to a directory fd.
    # The audit hook sees bare names, so also measure the published files.
    paths.update(str(p) for p in folder.rglob("*") if p.is_file())


def inside(paths, folder):
    """Names written inside ``folder``, measured from it."""
    folder = os.path.normcase(os.path.abspath(folder))
    names = set()
    for path in paths:
        path = os.path.normcase(os.path.abspath(path))
        if path.startswith(folder + os.sep):
            names.add(path[len(folder) + 1:])
    return names


def check_budget(names, folder_name, deepest=None, own_extra=None):
    """Each name fits the budget its folder was named with: a name that
    repeats the folder's own name (sidecar, corpus, their temporary copies) is
    at most that name plus ``own_extra``, any other name at most ``deepest``."""
    deepest = storage.CAPTURE_DEEPEST_NAME if deepest is None else deepest
    own_extra = storage.CAPTURE_OWN_NAME_EXTRA if own_extra is None else own_extra
    folder_name = os.path.normcase(folder_name)
    for name in names:
        if folder_name in name:
            assert len(name) <= len(folder_name) + own_extra, (len(name), name)
        else:
            assert len(name) <= deepest, (len(name), name)


# Files a save writes past its folder, at their longest: X text repair's
# temporary copy of the corpus (10-digit Windows process and thread ids), the
# retranscription backup and the caption repair backup.
def deepest(folder):
    name = folder.name
    return [folder / f".{name}.md.{'9' * 10}.{'9' * 10}.xfix.tmp",
            folder / ".media-inputs" / ("transcript-before-" + 64 * "f" + ".txt"),
            folder / f"captions-before-{64 * 'f'}.bak"]


ONEDRIVE_SHELF = r"C:\Users\firstname.lastname\OneDrive - Synthetic Fixture Company\Desktop\Uoink" + "\\" + "S" * 64
# The deepest shelf that still holds the 16-character source identity and
# every file: 259 - 2 separators - "_99" - 16 - CAPTURE_DEEPEST_NAME.
DEEPEST_SHELF = "C:\\" + "S" * 135


@pytest.mark.parametrize("parent", [
    r"C:\Users\dummy\Desktop\Uoink\Clips",
    r"C:\Users\firstname.lastname\Desktop\Uoink\Customer Research 2026",
    r"C:\Users\dummy\Desktop\Uoink" + "\\" + "S" * 64,
    ONEDRIVE_SHELF[:-10],
    DEEPEST_SHELF,
])
@pytest.mark.parametrize("title", TITLES)
def test_video_folder_leaves_room_for_every_file(parent, title):
    parent = PureWindowsPath(parent)
    folder = server._video_capture_folder(parent, "https://www.youtube.com/watch?v=abcdefghijk", {"title": title})
    assert folder.parent == parent and folder.name.isascii()
    assert folder.name.split(".")[0].upper() not in ("CON", "NUL") and not folder.name.endswith((".", " "))
    for crowded in (folder, folder.with_name(folder.name + "_99")):
        for path in deepest(crowded):
            assert len(str(path)) <= LIMIT, (len(str(path)), path)
        assert len(str(crowded)) + 1 + storage.CAPTURE_DEEPEST_NAME <= LIMIT


def test_a_shelf_too_deep_for_any_title_keeps_the_identity_name():
    # 143 characters: no title fits, so the name is the source identity alone.
    # Every file a save writes still fits; only a later retranscription backup
    # (100 characters inside the folder) can pass the limit, by the shelf's depth.
    parent = PureWindowsPath(ONEDRIVE_SHELF)
    assert len(str(parent)) == 143
    folder = server._video_capture_folder(parent, "https://www.youtube.com/watch?v=abcdefghijk", {"title": "A" * 300})
    assert len(folder.name) == 16 and int(folder.name, 16) >= 0
    for crowded in (folder, folder.with_name(folder.name + "_99")):
        for path in deepest(crowded)[::2] + [crowded / ".media-inputs" / (64 * "f" + ".json")]:
            assert len(str(path)) <= LIMIT, (len(str(path)), path)


def test_short_paths_keep_todays_names():
    parent = PureWindowsPath(r"C:\Users\dummy\Desktop\Uoink\Clips")
    folder = server._video_capture_folder(parent, "https://www.youtube.com/watch?v=abcdefghijk", {"title": "A" * 300})
    assert folder.name == "A" * 63 + "_" + folder.name[-16:]


def _fake_media(cmd, **kwargs):
    cmd = list(cmd)
    if Path(cmd[0]).stem == "ffprobe":
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"streams": [{"index": 1}]}), b"")
    if Path(cmd[0]).stem == "ffmpeg":
        Path(cmd[-1].replace("%04d", "0001")).write_bytes(b"jpeg")
    elif "-o" in cmd:
        template = cmd[cmd.index("-o") + 1]
        if "--skip-download" in cmd:
            Path(template.replace("%(ext)s", "en.srt")).write_text(
                "1\n00:00:00,000 --> 00:00:02,000\nPlatform captions.\n", encoding="utf-8")
        else:
            Path(template.replace("%(section_number)03d", "001").replace("%(ext)s", "mp4")).write_bytes(b"media")
    return subprocess.CompletedProcess(cmd, 0, b"", b"")


def _padded(tmp_path_factory, length):
    base = tmp_path_factory.mktemp("n")
    if len(str(base)) > length - 5:
        pytest.skip("temporary folder is too deep for this check")
    root = base / ("L" * (length - len(str(base)) - 1))
    assert len(str(root)) == length
    root.mkdir()
    return root


@pytest.fixture
def library(helper, tmp_path_factory, monkeypatch, public_dns):  # noqa: F811
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("network access"))
    monkeypatch.setattr(tools, "_backend", server)
    spec = tools.TOOL_REGISTRY["uoink_video"]
    monkeypatch.setitem(tools.TOOL_REGISTRY, "uoink_video", replace(spec, rate_limiter=None))
    # A Desktop folder deeper than a OneDrive one.
    root = _padded(tmp_path_factory, 120)
    monkeypatch.setattr(server, "DESKTOP_ROOT", root)
    monkeypatch.setattr(server, "_run_subprocess", _fake_media)
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    for name in ("_start_comments_thread", "_should_start_hook_type", "_anthropic_key_for_feature"):
        monkeypatch.setattr(server, name, lambda *a, **k: None)
    monkeypatch.setattr(server, "_fetch_channel_context", lambda *a, **k: {})
    monkeypatch.setattr(server.uoink_reliability, "transcribe_media",
                        lambda *a, **k: pytest.fail("local transcription ran"))
    monkeypatch.setattr(cli, "backend", lambda: server)
    return root


def capture(monkeypatch, capsys, video_id, title, *extra):
    meta = {"id": video_id, "title": title, "duration": 60, "channel": "Fixture", "uploader": "Fixture",
            "webpage_url": f"https://www.youtube.com/watch?v={video_id}"}
    monkeypatch.setattr(server, "_fetch_metadata", lambda url, **kw: dict(meta))
    status = cli.main(["capture", f"https://www.youtube.com/watch?v={video_id}", *extra])
    return status, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("detail", ["--full", "--light"])
def test_long_title_on_a_long_shelf_saves_within_the_limit(library, helper, monkeypatch, capsys, detail):  # noqa: F811
    shelf = "Research"
    folders = set()
    for n, title in enumerate(TITLES):
        status, result = capture(monkeypatch, capsys, f"abcdefghi{n:02d}", title, "--shelf", shelf, detail)
        assert status == 0 and result["ok"] and result["shelf"] == shelf, result
        row = helper.get_yoink(result["item_id"])
        for field in ("corpus_path", "sidecar_path"):
            path = Path(row[field])
            assert path.is_file() and len(str(path)) <= LIMIT - len(".abcdefgh.tmp") - 1
            folders.add(path.parent)
    assert len(folders) == len(TITLES)
    written_files = [p for p in library.rglob("*") if p.is_file()]
    assert max(len(str(p)) for p in written_files) <= LIMIT, max(written_files, key=lambda p: len(str(p)))


def _shorter_transcript(monkeypatch):
    def fake_audio(url, tmp_dir, cancel_event=None):
        path = Path(tmp_dir) / "audio.m4a"
        path.write_bytes(b"audio")
        return path
    monkeypatch.setattr(server, "_download_reliability_audio", fake_audio)
    monkeypatch.setattr(server, "_media_has_audio", lambda path, cancel=None: True)
    monkeypatch.setattr(server, "_reliability_model_status", lambda name=None: {"cached": True})
    monkeypatch.setattr(server, "_resolve_video_transcript", lambda *a, **kw: ([(0, 1, "\u77ed")], "asr", {}))


def test_every_name_a_save_writes_fits_the_folder_budget(library, helper, monkeypatch, capsys):  # noqa: F811
    """Save light, refresh in full, transcribe again (keeping a backup of the
    longer transcript) and restore it, recording every name written inside
    the capture folder. A writer that adds a longer name fails here."""
    video_id = "abcdefghi42"
    with written() as paths:
        status, light = capture(monkeypatch, capsys, video_id, "B" * 200, "--shelf", "Research", "--light")
        assert status == 0, light
        status, full = capture(monkeypatch, capsys, video_id, "B" * 200, "--shelf", "Research", "--full")
        assert status == 0, full
        folder = Path(helper.get_yoink(video_id)["corpus_path"]).parent
        _shorter_transcript(monkeypatch)
        result = server.retranscribe_item(video_id, "small")
        assert result["shorter"]
        record_saved_files(paths, folder)
        backup = json.loads(Path(helper.get_yoink(video_id)["sidecar_path"]).read_bytes())["transcript_backup"]
        assert server.retranscribe_item(video_id, "small", restore=backup)["restored"]
    names = inside(paths, folder)
    assert len(folder.name) < 63 + 17 and max(len(p) for p in paths if p.startswith(str(library))) <= LIMIT
    check_budget(names, folder.name)
    # The longest name in the list behind CAPTURE_DEEPEST_NAME is a real one.
    assert max(len(n) for n in names if os.path.normcase(folder.name) not in n) == storage.CAPTURE_DEEPEST_NAME
    assert any(n.startswith(os.path.join(".media-inputs", "transcript-before-")) and n.endswith(".txt")
               for n in names)


VID = "talk0000001"
WORDS = "the blue sky above us today shows stars before sunset beyond the far ridge".split()
ROLLING = [(i, i + 3, " ".join(WORDS[2 * i:2 * i + 6])) for i in range(5)]


def test_caption_repair_backup_fits_the_folder_budget(library, helper, monkeypatch):  # noqa: F811
    url = "https://www.youtube.com/watch?v=" + VID
    folder = server._video_capture_folder(library / "Research", url, {"title": "C" * 200})
    folder.mkdir(parents=True)
    side = {"video_id": VID, "url": url, "transcript_source": "captions", "source_chapters": [],
            "duration_seconds": 20, "yoinked_at": "2026-01-01T00:00:00Z"}
    side["transcript"] = server._transcript_entries_with_links(side, ROLLING)
    corpus, side_path = folder / f"{folder.name}.md", folder / f"{folder.name}.json"
    helper.upsert_yoink({"video_id": VID, "slug": folder.name, "channel": "Fixture", "title": "C" * 200,
                         "topic": "Research", "hook_type": None, "yoinked_at": side["yoinked_at"],
                         "corpus_path": str(corpus), "sidecar_path": str(side_path),
                         "metadata_json": json.dumps({"url": url}), "schema_version": 2,
                         "source_type": "video", "platform": "youtube", "author": "Fixture"})
    side_path.write_text(json.dumps(side), encoding="utf-8")
    corpus.write_text("Notes\n" + server._capture_media_plan(side, folder)["markdown"], encoding="utf-8")
    (folder / "transcript.txt").write_text("\n".join(t for _, _, t in ROLLING), encoding="utf-8")
    server._publish_capture_media(helper, folder, side, corpus, side_path)
    with written() as paths:
        assert server.repair_rolling_captions(VID, dry_run=False)["removed_words"] > 0
        record_saved_files(paths, folder)
    names = inside(paths, folder)
    assert any(n.startswith("captions-before-") for n in names)
    check_budget(names, folder.name)
    assert max(len(p) for p in paths if p.startswith(str(library))) <= LIMIT


def test_writers_that_repeat_the_folder_name_fit_the_folder_budget(tmp_path):
    """The writers that name a file after its capture folder: X text repair,
    the publication retry queue and library_media without a publication root."""
    import index
    import library_media
    import x_text_repair
    folder = tmp_path / ("D" * 63 + "_0123456789abcdef")
    folder.mkdir()
    with written() as paths:
        x_text_repair.write_text_atomic(folder / f"{folder.name}.md", "# corpus\n")
        x_text_repair.write_text_atomic(folder / "metadata.json", "{}")
        index.PublicationRetryQueue._create(folder / f"{folder.name}.json", {"video_id": "v"})
        index.PublicationRetryQueue._replace(folder / f"{folder.name}.json", {"video_id": "v"})
        library_media._atomic_replace(folder / f"{folder.name}.json", b"{}")
        library_media.archive_artifact(folder, b"{}")
    names = inside(paths, folder)
    assert any(".xfix.tmp" in n for n in names) and any(n.endswith(".json") for n in names)
    check_budget(names, folder.name)
    # Windows process and thread ids are 32-bit: at most 10 digits each.
    xfix = next(n for n in names if n.startswith(os.path.normcase(f".{folder.name}.md.")) and n.endswith(".xfix.tmp"))
    pid, tid = xfix[len(f".{folder.name}.md."):-len(".xfix.tmp")].split(".")
    assert len(xfix) - len(pid) - len(tid) + 20 == len(folder.name) + storage.CAPTURE_OWN_NAME_EXTRA


def test_lookalike_titles_get_their_own_folders_and_a_resave_keeps_one(library, helper, monkeypatch, capsys):  # noqa: F811
    folders = []
    for video_id, title in (("abcdefghi01", "Clip"), ("abcdefghi02", "CLIP"), ("abcdefghi03", "Clip?"),
                            ("abcdefghi04", "Clip!")):
        status, result = capture(monkeypatch, capsys, video_id, title, "--shelf", "Shelf")
        assert status == 0, result
        folders.append(Path(helper.get_yoink(video_id)["corpus_path"]).parent)
    assert len({f.name.casefold() for f in folders}) == 4
    status, again = capture(monkeypatch, capsys, "abcdefghi02", "CLIP, renamed by its channel", "--shelf", "Shelf")
    assert status == 0 and Path(helper.get_yoink("abcdefghi02")["corpus_path"]).parent == folders[1]


def test_a_save_made_under_the_old_long_name_keeps_its_folder(library, helper, monkeypatch, capsys):  # noqa: F811
    title = "B" * 200
    old_rule = lambda parent, url, metadata: parent / ("B" * 63 + "_" + server.hashlib.sha256(  # noqa: E731
        server._video_capture_source(url).encode("utf-8")).hexdigest()[:16])
    with monkeypatch.context() as before:
        before.setattr(server, "_video_capture_folder", old_rule)
        status, first = capture(monkeypatch, capsys, "abcdefghi09", title, "--shelf", "Shelf")
    assert status == 0, first
    old = Path(helper.get_yoink("abcdefghi09")["corpus_path"]).parent
    assert old.name.startswith("B" * 63)
    status, again = capture(monkeypatch, capsys, "abcdefghi09", title, "--shelf", "Shelf", "--full")
    assert status == 0 and again["item_id"] == "abcdefghi09"
    assert Path(helper.get_yoink("abcdefghi09")["corpus_path"]).parent == old
    assert [p for p in old.parent.iterdir() if p.is_dir()] == [old]


# ---- podcasts ---------------------------------------------------------------
SHOW = "The Long Form Conversation About Building Small Businesses With Friends"
EPISODE = "Episode 412: How a Two-Person Card Shop Grew Online Without Ads, Part Two (Live From the Show)"
SHOW_80 = "Show " + "s" * 75
EPISODE_80 = "Episode " + "e" * 72
assert len(podcasts._slugify(SHOW_80)) == len(podcasts._slugify(EPISODE_80)) == 80


def _deepest_data_root():
    # The deepest data folder whose podcast names still fit at their shortest.
    return LIMIT - len(r"\Podcasts") - 1 - podcasts._SHORTEST_SLUG - max(
        1 + podcasts._SHORTEST_SLUG + podcasts._TRANSCRIPT_TAIL, podcasts._corpus_room(podcasts._SHORTEST_SLUG))


def _long_titles(idx, episode_id, show, title):
    with idx.write_transaction() as conn:
        feed_id = conn.execute("SELECT feed_id FROM podcast_episodes WHERE id=?", (episode_id,)).fetchone()[0]
        conn.execute("UPDATE podcast_feeds SET title=? WHERE id=?", (show, feed_id))
        conn.execute("UPDATE podcast_episodes SET title=? WHERE id=?", (title, episode_id))


def _record_transcript(root, idx, episode_id):
    """Move the seeded transcript to the name the current titles give it."""
    episode = podcasts.get_episode_with_feed(idx, episode_id)
    import whisper_runner
    audio = podcasts._episode_audio_path(root, podcasts.get_feed(idx, episode["feed_id"]), episode)
    data = json.loads(Path(episode["transcript_local_path"]).read_bytes())
    transcript = whisper_runner.write_transcript(data, audio_path=audio, root=podcasts.podcast_storage(root))
    audio.write_bytes(b"audio")
    with idx.write_transaction() as conn:
        conn.execute("UPDATE podcast_episodes SET transcript_local_path=?, audio_local_path=?, "
                     "audio_size_bytes=5 WHERE id=?", (str(transcript), str(audio), episode_id))
    return audio, transcript


def _add_episode(root, idx, feed_id, guid, title):
    podcasts.upsert_episodes(idx, feed_id, [{
        "guid": guid, "title": title, "audio_url": f"https://cdn.example/{guid}.mp3",
        "episode_page_url": f"https://show.example/episodes/{guid}", "duration_seconds": 90,
        "published_at": "2026-08-02T12:00:00Z", "description": "Another episode."}])
    episode = next(e for e in podcasts.list_episodes(idx, feed_id=feed_id) if e["guid"] == guid)
    transcript = podcasts._episode_audio_path(root, podcasts.get_feed(idx, feed_id), episode).with_suffix(
        ".transcript.json")
    transcript.write_text(json.dumps({"model": "base", "language": "en", "segments": [
        {"start": 0.0, "end": 4.0, "text": "Another grounded line."}]}), encoding="utf-8")
    with idx.write_transaction() as conn:
        conn.execute("UPDATE podcast_episodes SET transcript_local_path=?, transcript_status='done', "
                     "transcript_model_used='base' WHERE id=?", (str(transcript), episode["id"]))
    return episode["id"]


def _publish(root, idx, episode_id):
    result = podcasts.episode_to_corpus(idx, episode_id, data_root=root)
    assert result["ok"], result
    return idx.get_yoink(podcasts._episode_corpus_id(podcasts.get_episode_with_feed(idx, episode_id))[0])


def _artwork_opener(*args, **kwargs):
    class Reply:
        headers = {"Content-Type": "image/png"}

        def read(self, *a):
            return b"\x89PNG\r\n\x1a\n" + b"0" * 64

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    return Reply()


@pytest.mark.parametrize("depth", [80, 95, 110, "deepest"])
def test_long_show_and_episode_titles_fit_at_every_depth(tmp_path_factory, monkeypatch, depth):
    root = _padded(tmp_path_factory, _deepest_data_root() if depth == "deepest" else depth)
    idx, episode_id, _, _ = _seed_episode(root)
    try:
        _long_titles(idx, episode_id, SHOW_80, EPISODE_80)
        with written() as paths:
            audio, transcript = _record_transcript(root, idx, episode_id)
            assert len(str(transcript.with_name(f".{transcript.name}.abcdefgh.tmp"))) <= LIMIT
            row = _publish(root, idx, episode_id)
            podcasts.cache_feed_artwork(root, podcasts.get_feed(idx, podcasts.get_episode_with_feed(
                idx, episode_id)["feed_id"]), "https://cdn.example/art.png", opener=_artwork_opener)
        folder = Path(row["corpus_path"]).parent
        # The recording, its transcript, the corpus folder and any artwork share one show folder.
        assert folder.parent == audio.parent == transcript.parent
        assert (folder.parent / "artwork.png").is_file()
        check_budget(inside(paths, folder), folder.name, podcasts._CORPUS_DEEPEST_NAME, len(".json"))
        assert len(str(folder)) + 1 + podcasts._CORPUS_DEEPEST_NAME <= LIMIT
        longest = max([*paths, *map(str, (root / "Podcasts").rglob("*"))], key=len)
        assert len(longest) <= LIMIT, (len(longest), longest)
        assert podcasts.corpus_storage(idx, row, root)
    finally:
        idx.close()


@pytest.mark.parametrize("profile", ["dummy", "firstname.lastname"])
@pytest.mark.parametrize("show,episode", [
    ("Acquired", "NVIDIA Part II: The Machine Learning Era"),
    ("My First Million", "How to Buy a Boring Local Business With Zero Down"),
    ("Lex Fridman Podcast", "#452 \u2013 Dario Amodei: Anthropic CEO on Claude, AGI & the Future of AI & Humanity"),
])
def test_ordinary_depths_keep_todays_podcast_names(monkeypatch, profile, show, episode):
    monkeypatch.setattr(podcasts, "checked_path", lambda root, path: Path(path))
    monkeypatch.setattr(podcasts, "ensure_parent", lambda *a: None)
    # Use native paths with the same length as a Windows profile on both hosts.
    root = Path("C:/" if os.name == "nt" else "/c") / "Users" / profile / "AppData" / "Local" / "Uoink"
    storage_root = root / "Podcasts"
    feed = {"id": 1, "title": show, "feed_url": "https://show.example/feed.xml"}
    row = {"id": 2, "feed_id": 1, "title": episode, "podcast_title": show, "guid": "g",
           "feed_url": feed["feed_url"]}
    full_show, full_title = podcasts._slugify(show), podcasts._slugify(episode)
    # Today's names already fit here: the sidecar and the media input record.
    folder_len = len(str(storage_root)) + 1 + len(full_show) + 1 + len(full_title) + 12
    assert folder_len + 1 + max(len(full_title) + 12 + len(".json"), 83) <= LIMIT
    folder = podcasts.episode_corpus_folder(storage_root, row)
    assert folder.parent == storage_root / full_show and folder.name.startswith(full_title + "-")
    audio = podcasts._episode_audio_path(root, feed, row)
    assert audio.parent == storage_root / full_show and audio.name.startswith(full_title + "--")


def test_a_folder_too_deep_for_the_shortest_name_fails_clearly(tmp_path_factory, monkeypatch):
    root = _padded(tmp_path_factory, _deepest_data_root() + 1)
    monkeypatch.setattr(podcasts, "_limit_applies", lambda: True)
    idx, episode_id, _, _ = _seed_episode(tmp_path_factory.mktemp("seed"))
    try:
        _long_titles(idx, episode_id, SHOW_80, EPISODE_80)
        episode = podcasts.get_episode_with_feed(idx, episode_id)
        with pytest.raises(storage.PathTooLongError, match=r"path of 2\d\d characters.*allows 259"):
            podcasts._episode_audio_path(root, podcasts.get_feed(idx, episode["feed_id"]), episode)
        with pytest.raises(storage.PathTooLongError, match=r"path of 2\d\d characters"):
            podcasts.episode_corpus_folder(podcasts.podcast_storage(root), episode)
        result = podcasts.download_episode_audio(idx, episode_id, data_root=root, ytdlp_cmd=["yt-dlp"],
                                                 resolve_url=lambda *a, **k: pytest.fail("network"))
        assert not result["ok"] and "characters" in result["error"] and "259" in result["error"]
        assert not (root / "Podcasts").exists() or not any((root / "Podcasts").iterdir())
    finally:
        idx.close()


def test_a_folder_too_deep_still_saves_where_long_paths_work(tmp_path_factory, monkeypatch):
    # With long paths on (or off Windows) the save goes ahead with the shortest names.
    root = _padded(tmp_path_factory, _deepest_data_root() + 1)
    monkeypatch.setattr(podcasts, "_limit_applies", lambda: False)
    idx, episode_id, _, _ = _seed_episode(tmp_path_factory.mktemp("seed"))
    try:
        _long_titles(idx, episode_id, SHOW_80, EPISODE_80)
        episode = podcasts.get_episode_with_feed(idx, episode_id)
        audio = podcasts._episode_audio_path(root, podcasts.get_feed(idx, episode["feed_id"]), episode)
        corpus = podcasts.episode_corpus_folder(podcasts.podcast_storage(root), episode)
        assert len(audio.parent.name) == len(corpus.parent.name) == podcasts._SHORTEST_SLUG
        assert audio.name.startswith(podcasts._slugify(EPISODE_80)[:podcasts._SHORTEST_SLUG])
    finally:
        idx.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows long path support")
def test_the_clear_error_waits_for_a_real_windows_limit(monkeypatch):
    # A PC with long paths turned on saves deep paths today; only a process
    # without them gets the clear error instead of the OS's own.
    import ctypes

    class LongPaths:
        restype = None

        def __init__(self, enabled):
            self.enabled = enabled

        def __call__(self):
            return self.enabled
    for enabled, applies in ((1, False), (0, True)):
        monkeypatch.setattr(ctypes.windll.ntdll, "RtlAreLongPathsEnabled", LongPaths(enabled))
        assert podcasts._limit_applies() is applies


def _move_library(idx, old, new):
    """What moving the data folder does: copy the files, then point the index at them."""
    shutil.copytree(old / "Podcasts", new / "Podcasts")
    swap = lambda value: value and str(new) + value[len(str(old)):]  # noqa: E731
    with idx.write_transaction() as conn:
        for table, key, fields in (("yoinks", "video_id", ("corpus_path", "sidecar_path")),
                                   ("podcast_episodes", "id", ("transcript_local_path", "audio_local_path"))):
            for row in conn.execute(f"SELECT {key}, {', '.join(fields)} FROM {table}").fetchall():
                conn.execute(f"UPDATE {table} SET {', '.join(f + '=?' for f in fields)} WHERE {key}=?",
                             (*(swap(row[f]) for f in fields), row[key]))


@pytest.mark.parametrize("move", ["shallower", "deeper"])
def test_a_moved_podcast_library_keeps_its_folders(tmp_path_factory, monkeypatch, move):
    first = _padded(tmp_path_factory, 110)
    idx, episode_id, _, _ = _seed_episode(first)
    try:
        _long_titles(idx, episode_id, SHOW, EPISODE)
        audio, _ = _record_transcript(first, idx, episode_id)
        saved = _publish(first, idx, episode_id)
        target = _padded(tmp_path_factory, 80 if move == "shallower" else 115)
        _move_library(idx, first, target)
        moved = idx.get_yoink(saved["video_id"])
        assert moved["corpus_path"] == str(target) + saved["corpus_path"][len(str(first)):]
        assert podcasts.corpus_storage(idx, moved, target)
        folders = {p for p in (target / "Podcasts").rglob("*") if p.is_dir()}
        again = _publish(target, idx, episode_id)
        assert (again["corpus_path"], again["sidecar_path"]) == (moved["corpus_path"], moved["sidecar_path"])
        assert podcasts.corpus_storage(idx, again, target)
        # Saving the episode again reuses its recording where the move put it.
        result = podcasts.download_episode_audio(
            idx, episode_id, data_root=target, ytdlp_cmd=["yt-dlp"],
            resolve_url=lambda *a, **k: pytest.fail("downloaded again"))
        assert result["ok"] and result["skipped_existing"], result
        assert result["local_path"] == str(target) + str(audio)[len(str(first)):]
        assert _publish(target, idx, episode_id)["corpus_path"] == moved["corpus_path"]
        assert {p for p in (target / "Podcasts").rglob("*") if p.is_dir()} == folders
    finally:
        idx.close()


def _files_under(folder):
    return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_a_folder_of_another_episode_is_never_adopted(tmp_path_factory, monkeypatch):
    root = _padded(tmp_path_factory, 110)
    idx, first_id, _, _ = _seed_episode(root)
    try:
        _long_titles(idx, first_id, SHOW, EPISODE)
        _record_transcript(root, idx, first_id)
        feed_id = podcasts.get_episode_with_feed(idx, first_id)["feed_id"]
        other_id = _add_episode(root, idx, feed_id, "other-guid", EPISODE + " (Rebroadcast)")
        other = _publish(root, idx, other_id)
        other_folder = Path(other["corpus_path"]).parent
        protected = _files_under(other_folder)
        first = podcasts.get_episode_with_feed(idx, first_id)
        # A folder with the first episode's full name, holding the other episode's sidecar.
        show, title = podcasts._slugify(SHOW), podcasts._slugify(EPISODE)
        decoy = root / "Podcasts" / show / f"{title}-{podcasts._episode_corpus_id(first)[1]}"
        decoy.mkdir(parents=True)
        (decoy / f"{decoy.name}.json").write_bytes(protected[other_folder / f"{other_folder.name}.json"])
        decoy_files = _files_under(decoy)
        row = _publish(root, idx, first_id)
        folder = Path(row["corpus_path"]).parent
        assert folder not in (decoy, other_folder)
        assert _files_under(other_folder) == protected and _files_under(decoy) == decoy_files
        # An index row pointing at the other episode's folder is not followed either.
        with idx.write_transaction() as conn:
            conn.execute("UPDATE yoinks SET corpus_path=?, sidecar_path=? WHERE video_id=?",
                         (other["corpus_path"], other["sidecar_path"], row["video_id"]))
        with pytest.raises(storage.LibraryPathError):
            podcasts.corpus_storage(idx, idx.get_yoink(row["video_id"]), root)
        try:
            podcasts.episode_to_corpus(idx, first_id, data_root=root)
        except Exception:  # refusing is fine; writing into the other folder is not
            pass
        assert _files_under(other_folder) == protected and _files_under(decoy) == decoy_files
    finally:
        idx.close()


def test_a_podcast_saved_under_the_full_long_name_still_opens(tmp_path_factory, monkeypatch):
    root = _padded(tmp_path_factory, 100)
    idx, episode_id, _, _ = _seed_episode(root)
    try:
        _long_titles(idx, episode_id, SHOW, EPISODE)
        _record_transcript(root, idx, episode_id)
        episode = podcasts.get_episode_with_feed(idx, episode_id)
        show, title = podcasts._slugify(SHOW), podcasts._slugify(EPISODE)
        full = lambda root, row: podcasts.checked_path(root, Path(root) / show / (  # noqa: E731
            f"{title}-{podcasts._episode_corpus_id(row)[1]}"))
        with monkeypatch.context() as before:
            before.setattr(podcasts, "episode_corpus_folder", full)
            old = _publish(root, idx, episode_id)
        legacy = Path(old["corpus_path"]).parent
        assert legacy.name.startswith(title) and legacy != podcasts.episode_corpus_folder(
            podcasts.podcast_storage(root), episode)
        assert podcasts.corpus_storage(idx, old, root)
        again = _publish(root, idx, episode_id)
        assert (again["corpus_path"], again["sidecar_path"]) == (old["corpus_path"], old["sidecar_path"])
        # Without its index row (a rebuilt index), the folder's sidecar still claims it.
        assert podcasts._existing_corpus_folder(podcasts.podcast_storage(root), episode, None) == legacy
    finally:
        idx.close()
