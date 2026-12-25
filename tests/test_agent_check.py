"""`uoink check`: look before you save. Offline: yt-dlp, X, Algolia, Reddit
and web pages are fakes, and the bot-check clock is a fake clock."""
from contextlib import contextmanager
import json
import sqlite3
import subprocess
import urllib.error
from types import SimpleNamespace

import pytest

import index
import research
import server
import source_subscriptions
import uoink_cli as cli

REAL_OPEN = source_subscriptions.public_http_open
YT = "abcdefghijk"
WATCH = "https://www.youtube.com/watch?v=" + YT
DEAD = "zzzzzzzzzzz"
PRIVATE = "privatevid1"
SHORT = "shortsvid01"
PLAYLIST = "https://www.youtube.com/playlist?list=PLfixture0001"
CHANNEL = "https://www.youtube.com/@harborfixture"
X = "https://x.com/harborfixture/status/123"
HN = "https://news.ycombinator.com/item?id=52"
RD = "https://www.reddit.com/r/fixture/comments/ab123/tide_tables"
PAGE = "https://example.test/tides"
OTHER_SITE = "https://elsewhere.test/tides"
TIKTOK = "https://www.tiktok.com/@harborfixture/video/7000000000000000001"

VIDEO = {"id": YT, "title": "Tide tables explained", "channel": "Harbor Fixture", "uploader": "Harbor Fixture",
         "upload_date": "20260102", "duration": 754, "view_count": 250000, "channel_follower_count": 1200}
NOISE = ("WARNING: [youtube] abcdefghijk: Some web_safari client https formats have been skipped as they "
         "are missing a url. YouTube is forcing SABR streaming for this client.")
BOT = ("WARNING: [youtube] abcdefghijk: Sign in to confirm you’re not a bot. Use --cookies-from-browser "
       "or --cookies for the authentication.")
GONE = "WARNING: [youtube] zzzzzzzzzzz: Video unavailable. This video is not available"
LOCKED = "ERROR: [youtube] privatevid1: Private video. Sign in if you've been granted access to this video"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeProc:
    def __init__(self, out, err, code):
        self.out, self.err, self.returncode, self.pid, self.ownership_pid = out, err, code, 1, 1
        self.stdin = self.stdout = self.stderr = None

    def communicate(self, timeout=None):
        return self.out, self.err

    def poll(self):
        return self.returncode


class YouTube:
    """Answers yt-dlp by the link after --, and counts every child and slot."""

    def __init__(self):
        self.answers, self.calls, self.slots = {}, [], 0

    def popen(self, cmd, **kwargs):
        self.calls.append(cmd)
        target = cmd[cmd.index("--") + 1]
        out, err, code = self.answers.get(target, ("", "ERROR: [youtube] x: no fixture", 1))
        return FakeProc(out, err, code)


@pytest.fixture
def library(tmp_path, monkeypatch):
    path = tmp_path / "index.db"
    monkeypatch.setattr(cli.isolation, "data_root", lambda _: tmp_path)
    with index.Index.open(path) as db:
        for vid, kind, url in [(YT, "video", None), ("x_text", "x_thread", X)]:
            db.upsert_yoink({"video_id": vid, "slug": vid, "title": vid, "source_type": kind, "topic": "Research",
                             "yoinked_at": "2026-01-01", "corpus_path": "x.md", "sidecar_path": "x.json",
                             "metadata_json": json.dumps({"url": url})}, content="")
        with db.write_transaction() as conn:
            for site in ("example.test", "other.test", "inside.test", "instagram.com"):
                conn.execute("INSERT INTO allowed_sites (url_pattern, added_at) VALUES (?, '2026-01-01')", (site,))
    return path


@pytest.fixture
def youtube(monkeypatch, public_dns, tmp_path):
    fake = YouTube()
    fake.answers[WATCH] = (json.dumps(VIDEO), NOISE, 0)
    fake.answers["https://www.youtube.com/watch?v=" + SHORT] = (
        json.dumps({**VIDEO, "id": SHORT, "title": "Low tide in a minute", "duration": 42,
                    "view_count": 3000, "channel_follower_count": 50}), "", 0)
    fake.answers["https://www.youtube.com/watch?v=" + DEAD] = (
        json.dumps({"id": DEAD, "title": "youtube video #" + DEAD}), GONE, 0)
    fake.answers["https://www.youtube.com/watch?v=" + PRIVATE] = ("", LOCKED, 1)
    fake.answers["https://www.youtube.com/playlist?list=PLfixture0001"] = (
        json.dumps({"id": "PLfixture0001", "title": "Harbor talks", "channel": "Harbor Fixture",
                    "view_count": 900, "_type": "playlist"}), "", 0)
    fake.answers["https://www.youtube.com/@harborfixture/videos"] = (
        json.dumps({"title": "Harbor Fixture - Videos", "channel": "Harbor Fixture",
                    "channel_follower_count": 1200, "_type": "playlist"}), "", 0)
    monkeypatch.setattr(server, "SUBPROCESS_KW", {})
    monkeypatch.setattr(subprocess, "Popen", fake.popen)
    monkeypatch.setattr(server, "_youtube_call_limiter", server._YouTubeCallLimiter(jitter=lambda: 0.0))
    real_slot = server._youtube_network_slot

    @contextmanager
    def counted_slot(cancel_event):
        fake.slots += 1
        with real_slot(cancel_event):
            yield
    monkeypatch.setattr(server, "_youtube_network_slot", counted_slot)
    import capture_queue
    fake.clock = Clock()
    pacer = capture_queue.YoutubePacer(tmp_path, 0, clock=fake.clock)
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: pacer)
    monkeypatch.setattr(server, "_youtube_bot_check_clock", fake.clock)
    monkeypatch.setattr(server, "_youtube_bot_check_until", None)
    monkeypatch.setattr(server, "_youtube_bot_check_hits", [])
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(cli, "_helper_youtube_pause", lambda _server: None)
    return fake


@pytest.fixture
def others(monkeypatch):
    import hn_extractor
    import reddit_extractor
    import x_extractor
    calls = {"x": [], "hn": [], "reddit": [], "page": []}

    def x_fetch(post_id, timeout=20):
        calls["x"].append(post_id)
        if post_id == "999":
            raise x_extractor.XFetchError("X is rate-limiting (429).", "rate_limited", 30)
        if post_id == "404":
            raise x_extractor.XFetchError("X returned 404 for this post. That can mean deleted, protected "
                                          "account, or X refusing the public endpoint right now.", "gone")
        if post_id == "410":
            raise x_extractor.XFetchError("X served a tombstone: this post is unavailable "
                                          "(deleted, restricted, or withheld).", "gone")
        return {"id_str": post_id, "text": "Low tide at noon, high tide at six", "user": {"screen_name": "harborfixture"},
                "created_at": "2026-02-03T10:00:00.000Z"}

    def hn_fetch(item):
        calls["hn"].append(item)
        if item == "53":
            raise source_subscriptions.ServiceError("fetch_failed", "Algolia could not find this item.",
                                                    http_status=404)
        if item == "54":
            raise source_subscriptions.ServiceError("fetch_failed", "Algolia returned HTTP 403.", http_status=403)
        if item == "55":
            raise ValueError("This Hacker News thread exceeds the download limit.")
        return {"id": 52, "type": "story", "title": "Show HN: Tide tables", "author": "fixturehn",
                "created_at": "2026-03-04T05:06:07.000Z"}

    def reddit_fetch(url, timeout=20):
        calls["reddit"].append(url)
        for status, headers in ((429, {"Retry-After": "120"}), (403, {})):
            if f"/comments/r{status}/" in url:
                refused = reddit_extractor._RedditBlocked(f"Reddit refused this request ({status}).")
                refused.__cause__ = urllib.error.HTTPError(url, status, "refused", headers, None)
                raise refused
        return [{"data": {"children": [{"data": {"title": "Tide tables thread", "author": "fixtureuser",
                                                  "subreddit": "fixture", "created_utc": 1767225600,
                                                  "subreddit_subscribers": 4200}}]}}, {"data": {}}]

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def head(url, **kwargs):
        calls["page"].append((url, kwargs.get("method"), kwargs.get("follow_redirects")))
        for path, status in (("/gone", 404), ("/forbidden", 403), ("/nohead", 405), ("/down", 503),
                             ("/moved", 302), ("/slow", 429)):
            if url.endswith(path):
                raise urllib.error.HTTPError(url, status, "answer", {"Location": "https://example.test/login"},
                                             None)
        return Response()

    monkeypatch.setattr(x_extractor, "fetch_syndication_json", x_fetch)
    monkeypatch.setattr(hn_extractor, "_fetch_item", hn_fetch)
    monkeypatch.setattr(reddit_extractor, "fetch_thread_json", reddit_fetch)
    monkeypatch.setattr(source_subscriptions, "public_http_open", head)
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)
    return calls


def check(capsys, *args):
    status = cli.main(["check", *args])
    out = capsys.readouterr().out
    return status, (json.loads(out) if "--text" not in args else out)


def by_url(payload):
    return {row["url"]: row for row in payload["results"]}


# ---- the score ---------------------------------------------------------------

@pytest.mark.parametrize("views, subscribers, expected", [
    (250000, 1200, 208.33), (1_000_000, 10_000, 100.0), (5000, 10, 5.0), (5000, 0, 5.0),
    (999, 1000, 1.0), (0, 50000, 0.0), (None, 1200, None), (250000, None, None), (None, None, None),
    (True, 1000, None), (-5, 1000, None), (float("nan"), 1000, None),
    ("5000", "1000", 5.0), ("lots", 1000, None), (10**400, 1000, None), (5000, 10**400, None)])
def test_outlier_score_floors_tiny_channels_and_knows_unknowns(views, subscribers, expected):
    assert research.outlier_score(views, subscribers) == expected


# ---- every kind of link ----------------------------------------------------

def test_each_kind_with_metadata_and_the_same_saved_answer_as_has(library, youtube, others, capsys):
    links = [WATCH, "https://youtu.be/" + YT + "?si=x", "https://www.youtube.com/shorts/" + SHORT, PLAYLIST,
             CHANNEL, X, "https://twitter.com/i/status/123", HN, RD, PAGE]
    status, payload = check(capsys, *links)
    assert status == 0, payload
    rows = payload["results"]
    assert [r["kind"] for r in rows] == ["video", "video", "short", "playlist", "channel", "post", "post",
                                       "thread", "thread", "page"]
    assert all(r["alive"] is True and r["code"] is None for r in rows)
    video = rows[0]
    assert {k: video[k] for k in ("key", "title", "channel", "published", "duration_seconds", "views",
                                  "subscribers", "outlier_score")} == {
        "key": "yt:" + YT, "title": "Tide tables explained", "channel": "Harbor Fixture",
        "published": "2026-01-02", "duration_seconds": 754, "views": 250000, "subscribers": 1200,
        "outlier_score": 208.33}
    assert rows[2]["outlier_score"] == 3.0  # 3,000 views on a 50-subscriber channel counts as 1,000
    assert (rows[3]["title"], rows[3]["views"], rows[3]["outlier_score"]) == ("Harbor talks", 900, None)
    assert (rows[4]["title"], rows[4]["subscribers"]) == ("Harbor Fixture", 1200)
    assert (rows[5]["author"], rows[5]["published"]) == ("@harborfixture", "2026-02-03")
    assert (rows[7]["title"], rows[7]["author"]) == ("Show HN: Tide tables", "fixturehn")
    assert (rows[8]["author"], rows[8]["channel"], rows[8]["published"]) == ("u/fixtureuser", "r/fixture",
                                                                            "2026-01-01")
    # Two spellings of one video and of one post: one lookup each.
    assert len(youtube.calls) == 4 == youtube.slots and others["x"] == ["123"]
    assert payload["summary"]["youtube_lookups"] == 4
    assert others["page"] == [(PAGE, "HEAD", False)]
    assert cli.main(["has", *links]) == 3
    has = json.loads(capsys.readouterr().out)
    assert [r["saved"] for r in rows] == [r["saved"] for r in has["results"]]
    assert [r["saved"] for r in rows][:2] == [True, True] and rows[5]["saved"] and rows[6]["saved"]
    assert rows[0]["items"] == has["results"][0]["items"]


def test_youtube_lookup_is_one_light_call(library, youtube, others, capsys):
    check(capsys, WATCH, PLAYLIST)
    video, listing = youtube.calls
    assert video[:len(server.YTDLP_CMD)] == server.YTDLP_CMD
    assert video[len(server.YTDLP_CMD):] == [*cli.CHECK_VIDEO_ARGS, "--", WATCH]
    assert listing[len(server.YTDLP_CMD):] == [*cli.CHECK_LIST_ARGS, "--", PLAYLIST]
    flags = " ".join(video + listing)
    for heavy in ("--write-comments", "--get-comments", "--write-thumbnail", "--write-subs",
                  "--write-auto-subs", "-f ", "--format", "--list-formats"):
        assert heavy not in flags
    assert "player_skip=configs,js" in flags and "skip=hls,dash" in flags
    for call in (video, listing):  # no hidden retries behind the one-request promise
        assert call[call.index("--extractor-retries") + 1] == "0"


def test_dead_and_private_are_answers_and_fail_on_dead_exits_3(library, youtube, others, capsys):
    links = ["https://www.youtube.com/watch?v=" + DEAD, "https://www.youtube.com/watch?v=" + PRIVATE,
             "https://x.com/harborfixture/status/410", "https://news.ycombinator.com/item?id=53",
             "https://example.test/gone"]
    status, payload = check(capsys, *links)
    assert status == 0
    assert [(r["alive"], r["code"]) for r in payload["results"]] == [
        (False, "not_found"), (False, "blocked"), (False, "not_found"), (False, "not_found"), (False, "not_found")]
    assert "Video unavailable" in payload["results"][0]["error"]
    assert payload["summary"]["dead"] == 5
    assert server._youtube_bot_check_status()["hits"] == 0
    assert cli.main(["check", *links, "--fail-on-dead"]) == 3
    assert cli.main(["check", WATCH, "--fail-on-dead"]) == 0


def test_bot_check_is_retryable_and_stops_the_rest(library, youtube, others, capsys):
    # The shape a real watch page gave on 2026-12-10: the reason, then generic lines.
    youtube.answers[WATCH] = (json.dumps(VIDEO), BOT + "\nWARNING: No video formats found!\n"
                              "WARNING: Requested format is not available", 0)
    links = [WATCH, "https://www.youtube.com/shorts/" + SHORT, PLAYLIST, X]
    status, payload = check(capsys, *links)
    assert status == 4
    rows = by_url(payload)
    assert len(youtube.calls) == 1  # nothing more went to YouTube after the bot check
    for url in links[:3]:
        assert (rows[url]["alive"], rows[url]["code"], rows[url]["retryable"]) == (None, "bot_check", True)
    assert "not a bot" in rows[WATCH]["error"]
    assert rows[X]["alive"] is True  # other sites are not paused
    assert server._youtube_bot_check_status()["hits"] == 1  # counted toward the helper's cooldown


def test_bot_check_error_from_yt_dlp_is_counted_once(library, youtube, others, capsys):
    youtube.answers[WATCH] = ("", BOT.replace("WARNING:", "ERROR:"), 1)
    status, payload = check(capsys, WATCH, PLAYLIST)
    assert status == 4 and len(youtube.calls) == 1
    assert [r["code"] for r in payload["results"]] == ["bot_check", "bot_check"]
    assert server._youtube_bot_check_status()["hits"] == 1


@pytest.mark.parametrize("where", ["here", "helper"])
def test_active_cooldown_sends_nothing_to_youtube(library, youtube, others, capsys, monkeypatch, where):
    if where == "here":
        monkeypatch.setattr(server, "_youtube_bot_check_until", server._youtube_bot_check_clock() + 600)
    else:
        monkeypatch.setattr(cli, "_helper_youtube_pause",
                            lambda _server: {"seconds_left": 600, "until": "2026-12-10T12:10:00+00:00"})
    status, payload = check(capsys, WATCH, "https://www.youtube.com/shorts/" + SHORT, CHANNEL, X)
    assert status == 4
    assert youtube.calls == [] and youtube.slots == 0
    for row in payload["results"][:3]:
        assert (row["alive"], row["code"], row["retry_after_seconds"], row["retryable"]) == (
            None, "bot_check", 600, True)
    assert payload["results"][3]["alive"] is True
    assert cli.main(["check", WATCH, "--text"]) == 4 and youtube.calls == []
    assert "bot_check, try again in 10 min" in capsys.readouterr().out


def test_session_limit_warning_is_a_rate_limit_and_side_notes_are_not_refusals(
        library, youtube, others, capsys):
    youtube.answers[WATCH] = (json.dumps(VIDEO), "WARNING: [youtube] abcdefghijk: This content isn't "
                              "available, try again later. The current session has been rate-limited.", 0)
    status, payload = check(capsys, WATCH, PLAYLIST)
    assert status == 4 and len(youtube.calls) == 1
    assert [(r["alive"], r["code"]) for r in payload["results"]] == [(None, "rate_limited")] * 2
    youtube.answers[WATCH] = (json.dumps(VIDEO), NOISE + "\nWARNING: [youtube] abcdefghijk: The playlist "
                              "does not exist.", 0)
    status, payload = check(capsys, WATCH)
    assert status == 0 and payload["results"][0]["alive"] is True


def test_rate_limit_is_retryable(library, youtube, others, capsys):
    youtube.answers[WATCH] = ("", "ERROR: [youtube] abcdefghijk: HTTP Error 429: Too Many Requests", 1)
    status, payload = check(capsys, WATCH, PLAYLIST)
    assert status == 4 and len(youtube.calls) == 1
    assert [(r["code"], r["retryable"]) for r in payload["results"]] == [("rate_limited", True)] * 2
    status, payload = check(capsys, "https://x.com/a/status/999", "https://x.com/a/status/124")
    assert status == 4 and others["x"] == ["999"]
    assert [(r["code"], r.get("retry_after_seconds")) for r in payload["results"]] == [("rate_limited", 30)] * 2


def test_max_caps_youtube_lookups(library, youtube, others, capsys, monkeypatch):
    links = [WATCH, "https://www.youtube.com/shorts/" + SHORT, PLAYLIST]
    status, payload = check(capsys, *links, "--max", "2")
    assert status == 4 and len(youtube.calls) == 2
    last = payload["results"][2]
    assert (last["alive"], last["code"], last["retryable"]) == (None, "not_checked", True)
    assert payload["summary"]["youtube_lookups"] == 2 and payload["summary"]["max_youtube_lookups"] == 2
    monkeypatch.setattr(cli, "backend", lambda: pytest.fail("--max 0 loaded the helper"))
    status, payload = check(capsys, *links, X, "--max", "0")
    assert status == 0 and len(youtube.calls) == 2  # rerunning --max 0 would never help
    assert [(r["code"], r["retryable"]) for r in payload["results"]] == [("not_checked", False)] * 3 + [
        (None, False)]
    for bad in ("-1", "501"):
        assert cli.main(["check", WATCH, "--max", bad]) == 2


def test_default_max_is_fifty(library, youtube, others, capsys):
    links = [f"https://www.youtube.com/watch?v=vid{n:08d}" for n in range(52)]
    for link in links:
        youtube.answers[link] = (json.dumps({**VIDEO, "id": link[-11:]}), "", 0)
    status, payload = check(capsys, *links)
    assert status == 4 and len(youtube.calls) == 50
    assert [r["code"] for r in payload["results"][50:]] == ["not_checked", "not_checked"]


def test_file_input_follows_has_rules(library, youtube, others, capsys, tmp_path):
    links = tmp_path / "links.txt"
    links.write_text("\ufeff# found by the scout\n\n  " + WATCH + "  \n   # skipped too\n" + HN + "\n",
                     encoding="utf-8")
    status, payload = check(capsys, X, "--file", str(links))
    assert status == 0 and [r["url"] for r in payload["results"]] == [X, WATCH, HN]
    assert cli.main(["check"]) == 2
    assert cli.main(["check", "--file", str(tmp_path / "missing.txt")]) == 2


def test_links_nobody_looks_up(library, youtube, others, capsys):
    links = [TIKTOK, OTHER_SITE, "not a url", "https://www.youtube.com/results?search_query=tides",
             # youtube.com, x.com and instagram.com are on the allowed-sites list, but no page
             # request may reach them outside their own handlers.
             "https://studio.youtube.com/video/abcdefghijk", "https://gaming.youtube.com/watch?v=abcdefghijk",
             "https://x.com/harborfixture", "https://x.com/i/article/123", "https://m.instagram.com/reel/abc",
             "https://x.com/a/status/" + "1" * 30]
    status, payload = check(capsys, *links)
    assert status == 0  # finished answers: a runner that loops on exit 4 stops here
    assert [(r["kind"], r["alive"], r["code"], r["retryable"]) for r in payload["results"]] == [
        ("short", None, "not_checked", False), ("page", None, "not_checked", False),
        ("unknown", None, "unsupported_url", False), ("unknown", None, "not_checked", False),
        ("unknown", None, "not_checked", False), ("unknown", None, "not_checked", False),
        ("page", None, "not_checked", False), ("page", None, "not_checked", False),
        ("short", None, "not_checked", False), ("post", None, "unsupported_url", False)]
    assert youtube.calls == [] and others["page"] == [] and others["x"] == []
    # A link Uoink cannot read at all is an answer, not a reason to wait.
    assert cli.main(["check", "not a url"]) == 0


def test_library_items_index_and_queue_are_unchanged(library, youtube, others, capsys):
    """The promise in docs/cli.md: no item, index byte or queue row changes. Loading the
    helper code may write Uoink's own log, as for any command that loads it."""
    def state():
        with sqlite3.connect(library) as db:
            items = db.execute("SELECT * FROM yoinks ORDER BY video_id").fetchall()
            queue = db.execute("SELECT * FROM pending_yoinks ORDER BY pending_id").fetchall()
        return library.read_bytes(), items, queue
    before = state()
    status, payload = check(capsys, WATCH, "https://www.youtube.com/watch?v=" + DEAD, PLAYLIST, CHANNEL, X, HN,
                            RD, PAGE, TIKTOK)
    assert status == 0 and payload["summary"]["alive"] == 7
    assert state() == before and len(before[1]) == 2


def test_unreadable_library_still_checks(tmp_path, monkeypatch, youtube, others, capsys):
    monkeypatch.setattr(cli.isolation, "data_root", lambda _: tmp_path)
    status, payload = check(capsys, WATCH)
    assert status == 0 and payload["results"][0]["alive"] is True
    assert payload["results"][0]["saved"] is None and payload["library_error"]["code"] == "library_unreadable"
    assert not (tmp_path / "index.db").exists()


def test_text_lists_one_line_per_link(library, youtube, others, capsys):
    status = cli.main(["check", WATCH, "https://www.youtube.com/watch?v=" + DEAD, TIKTOK, "--text"])
    lines = capsys.readouterr().out.splitlines()
    assert status == 0
    assert lines == [
        "alive | video | saved | Tide tables explained | Harbor Fixture | 250,000 views, 1,200 subscribers, "
        "outlier 208.33",
        "gone | video | not saved | not_found | https://www.youtube.com/watch?v=" + DEAD,
        "unknown | short | not saved | not_checked | " + TIKTOK,
        "1 alive, 1 gone, 1 unknown. 2 YouTube lookups."]


def test_help_names_exit_codes(capsys):
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["check", "--help"])
    out = capsys.readouterr().out
    assert "docs/cli.md" in out and "--fail-on-dead" in out and "--max" in out


def test_reference_documents_check():
    from pathlib import Path
    doc = (Path(cli.__file__).resolve().parent / "docs/cli.md").read_text(encoding="utf-8")
    assert "| `check URL ...` |" in doc
    section = doc.split("## Check links before saving", 1)[1].split("\n## ", 1)[0]
    for field in ("url", "key", "kind", "alive", "title", "author", "channel", "published", "duration_seconds",
                  "views", "subscribers", "outlier_score", "saved", "items", "code", "error", "retryable",
                  "retry_after_seconds"):
        assert f"| `{field}` |" in section
    for flag in ("--file", "--max", "--fail-on-dead", "--text"):
        assert flag in section


# ---- research discovery ----------------------------------------------------

def test_discovery_candidates_carry_the_score():
    rows = research.parse_ytsearch({"entries": [
        {"id": "aaaaaaaaaaa", "title": "Tides one", "channel": "Big", "view_count": 60000,
         "channel_follower_count": 2_000_000},
        {"id": "bbbbbbbbbbb", "title": "Tides two", "channel": "Small", "view_count": 90000,
         "channel_follower_count": 300},
        {"id": "ccccccccccc", "title": "Tides three", "channel": "Unknown", "view_count": 7000}]})
    assert rows[2]["signals"] == {"found_by": [], "view_count": 7000}
    ranked, _ = research.rank_candidates(rows, ["tides"], research.normalize_scope({"question": "tides"}),
                                         now=None)
    scores = {c["key"]: c["outlier_score"] for c in ranked}
    assert scores == {"yt:aaaaaaaaaaa": 0.03, "yt:bbbbbbbbbbb": 90.0, "yt:ccccccccccc": None}


def test_discovery_keeps_a_score_from_any_source_of_the_same_video():
    search = research.parse_ytsearch({"entries": [{"id": "aaaaaaaaaaa", "title": "Tides", "view_count": 9000}]})
    hint = research._candidate("yt:aaaaaaaaaaa", "youtube", "https://www.youtube.com/watch?v=aaaaaaaaaaa",
                               "Tides", signals={"subscribers": 3000})
    ranked, _ = research.rank_candidates([*search, hint], ["tides"],
                                         research.normalize_scope({"question": "tides"}), now=None)
    assert ranked[0]["outlier_score"] == 3.0


class Tools:
    def __init__(self, candidates):
        self.candidates, self.calls = candidates, []

    def __call__(self, name, args):
        self.calls.append((name, args))
        if name == "research_start":
            return {"ok": True, "run_id": "rr_20261103000000_aabbccdd", "scope": args, "needs_consent": []}
        if name == "research_discover":
            return {"ok": True, "candidates": self.candidates, "skipped": [], "errors": []}
        if name == "research_capture":
            return {"ok": True, "queued": [], "already": [], "skipped": [], "eta": {}}
        pytest.fail(name)


@pytest.mark.parametrize("sort, order, capture", [
    (None, ["yt:aaaaaaaaaaa", "yt:bbbbbbbbbbb", "yt:ccccccccccc"], {"top": 2}),
    ("score", ["yt:aaaaaaaaaaa", "yt:bbbbbbbbbbb", "yt:ccccccccccc"], {"top": 2}),
    ("outlier", ["yt:ccccccccccc", "yt:aaaaaaaaaaa", "yt:bbbbbbbbbbb"],
     {"keys": ["yt:ccccccccccc", "yt:aaaaaaaaaaa"]})])
def test_research_sort_by_outlier_lists_and_captures_in_that_order(tmp_path, sort, order, capture):
    tools = Tools([{"key": "yt:aaaaaaaaaaa", "title": "A", "outlier_score": 2.5},
                   {"key": "yt:bbbbbbbbbbb", "title": "B", "outlier_score": None},
                   {"key": "yt:ccccccccccc", "title": "C", "outlier_score": 40.0}])
    messages = []
    ns = cli.parser().parse_args(["research", "tides", "--yes", "--no-wait", "--max", "2",
                                  *(["--sort", sort] if sort else [])])
    result = cli.research_command(ns, SimpleNamespace(DATA_ROOT=tmp_path), call_tool=tools,
                                  progress=messages.append)
    assert [c["key"] for c in result["discovery"]["candidates"]] == order
    assert tools.calls[2] == ("research_capture", {"run_id": "rr_20261103000000_aabbccdd", **capture})
    assert any("outlier 40.00" in line for line in messages)


def test_research_sort_needs_a_question(tmp_path):
    ns = cli.parser().parse_args(["research", "list", "--sort", "outlier"])
    with pytest.raises(cli.UsageError):
        cli.research_action(ns)


def test_research_outlier_next_step_quotes_the_keys_for_a_shell(tmp_path):
    import io
    tools = Tools([{"key": "yt:aaaaaaaaaaa", "outlier_score": 2.5}, {"key": "yt:ccccccccccc", "outlier_score": 40}])
    ns = cli.parser().parse_args(["research", "tides", "--sort", "outlier"])
    result = cli.research_command(ns, SimpleNamespace(DATA_ROOT=tmp_path), call_tool=tools,
                                  progress=lambda _m: None, stdin=io.StringIO())
    import sys
    picks = result["capture_args"]
    assert picks["keys"] == ["yt:ccccccccccc", "yt:aaaaaaaaaaa"]
    # Bash and zsh keep JSON quotes intact. Windows PowerShell strips them
    # before a .cmd sees them, so it passes the same object on stdin.
    unix = cli._research_resume_command(picks, windows=False)
    assert """'keys=["yt:ccccccccccc","yt:aaaaaaaaaaa"]'""" in unix
    ps = cli._research_resume_command(picks, windows=True)
    assert ps.startswith("echo '") and ps.endswith("' | uoink call research_capture --args-file -")
    assert json.loads(ps.split("'")[1]) == picks
    assert (ps if sys.platform == "win32" else unix) in result["next_step"]


# ---- review fixes: exit 4 only for retryable rows, alive only for the item -----

def test_exit_4_only_when_some_row_can_be_retried(library, youtube, others, capsys):
    finished = ["https://example.test/forbidden", "https://example.test/nohead", "https://example.test/moved",
                "https://news.ycombinator.com/item?id=54", "https://news.ycombinator.com/item?id=55"]
    status, payload = check(capsys, *finished)
    assert status == 0
    assert [(r["alive"], r["code"], r["retryable"]) for r in payload["results"]] == [
        (None, "blocked", False), (None, "upstream_http_error", False), (None, "page_redirect", False),
        (None, "upstream_http_error", False), (None, "fetch_failed", False)]
    status, payload = check(capsys, "https://example.test/down")
    assert status == 4 and payload["results"][0]["retryable"] is True


def test_fail_on_dead_waits_for_retryable_rows_first(library, youtube, others, capsys):
    dead = "https://www.youtube.com/watch?v=" + DEAD
    youtube.answers[WATCH] = ("", "ERROR: [youtube] abcdefghijk: HTTP Error 429: Too Many Requests", 1)
    assert cli.main(["check", dead, WATCH, "--fail-on-dead"]) == 4
    assert cli.main(["check", dead, "https://example.test/forbidden", "--fail-on-dead"]) == 4
    youtube.clock.now += 301  # The shared 429 cooldown expires before a new lookup.
    assert cli.main(["check", dead, "https://example.test/forbidden", "--fail-on-dead"]) == 3
    assert cli.main(["check", dead, "https://example.test/forbidden"]) == 0


def test_yt_dlp_that_cannot_start_fails_the_command(library, youtube, others, capsys, monkeypatch):
    def missing(cmd, **kwargs):
        raise FileNotFoundError(2, "No such file or directory")
    monkeypatch.setattr(subprocess, "Popen", missing)
    status, payload = check(capsys, WATCH, PLAYLIST, X)
    assert status == 1
    assert payload["ok"] is False and payload["code"] == "failed" and "yt-dlp" in payload["error"]
    assert [r["code"] for r in payload["results"]] == ["failed", "failed", None]


def test_a_stray_404_warning_does_not_make_a_video_gone(library, youtube, others, capsys):
    youtube.answers[WATCH] = (json.dumps(VIDEO), "WARNING: [youtube] abcdefghijk: Unable to download API page: "
                              "HTTP Error 404: Not Found\nWARNING: [youtube] abcdefghijk: HTTP Error 410: Gone", 0)
    status, payload = check(capsys, WATCH, "--fail-on-dead")
    assert status == 0 and payload["results"][0]["alive"] is True


@pytest.mark.parametrize("record, warning, expected", [
    ({"title": "[Private video]"}, "", (False, "blocked")),
    ({"title": "[Deleted video]"}, "", (False, "not_found")),
    ({**VIDEO, "availability": "private"}, "", (False, "blocked")),
    ({**VIDEO, "availability": "needs_auth"}, "", (False, "blocked")),
    ({**VIDEO, "availability": "premium_only"}, "", (False, "blocked")),
    ({**VIDEO, "availability": "subscriber_only"}, "", (False, "blocked")),
    ({"title": "youtube video #abcdefghijk"}, "", (None, "fetch_failed")),
    ({"title": "youtube video #abcdefghijk"}, "WARNING: [youtube] abcdefghijk: This video requires payment "
                                              "to watch", (False, "blocked")),
    ({"title": "youtube video #abcdefghijk"}, "WARNING: [youtube] abcdefghijk: This video is available to "
                                              "this channel's members on level: Crew", (False, "blocked")),
    ({"title": "youtube video #abcdefghijk"}, "WARNING: [youtube] abcdefghijk: Sign in to view this video",
     (False, "blocked")),
    ({"title": "youtube video #abcdefghijk"}, "WARNING: [youtube] abcdefghijk: This video is no longer "
                                              "available because the YouTube account associated with this "
                                              "video has been terminated.", (False, "not_found")),
    ({**VIDEO, "availability": "public"}, "", (True, None)),
    ({**VIDEO, "availability": "unlisted"}, "", (True, None))])
def test_placeholders_and_paywalls_are_not_alive(library, youtube, others, capsys, record, warning, expected):
    youtube.answers[WATCH] = (json.dumps({"id": YT, **record}), warning, 0)
    status, payload = check(capsys, WATCH)
    row = payload["results"][0]
    assert (row["alive"], row["code"]) == expected
    assert row["retryable"] is False and status == 0


def test_third_bot_check_reports_the_cooldown_it_starts(library, youtube, others, capsys):
    server._youtube_bot_check_hits.extend([990.0, 995.0])
    youtube.answers[WATCH] = (json.dumps(VIDEO), BOT, 0)
    status, payload = check(capsys, WATCH, PLAYLIST)
    assert status == 4
    assert [r.get("retry_after_seconds") for r in payload["results"]] == [1800, 1800]


def test_reddit_429_is_retryable_and_403_is_an_answer(library, youtube, others, capsys):
    slow = "https://www.reddit.com/r/fixture/comments/r429/slow"
    shut = "https://www.reddit.com/r/fixture/comments/r403/shut"
    status, payload = check(capsys, slow, RD)
    assert status == 4 and len(others["reddit"]) == 1  # no more Reddit calls after it said slow down
    assert [(r["code"], r["retryable"], r.get("retry_after_seconds")) for r in payload["results"]] == [
        ("rate_limited", True, 120)] * 2
    status, payload = check(capsys, shut, RD)
    assert status == 0 and len(others["reddit"]) == 3  # one closed thread does not stop the others
    assert [(r["alive"], r["code"], r["retryable"]) for r in payload["results"]] == [
        (None, "reddit_blocked", False), (True, None, False)]


def test_x_tombstone_is_gone_and_a_bare_404_is_unconfirmed(library, youtube, others, capsys):
    gone, unclear = "https://x.com/harborfixture/status/410", "https://x.com/harborfixture/status/404"
    status, payload = check(capsys, gone, unclear)
    assert status == 0
    assert [(r["alive"], r["code"], r["retryable"]) for r in payload["results"]] == [
        (False, "not_found", False), (None, "unconfirmed", False)]
    assert cli.main(["check", unclear, "--fail-on-dead"]) == 0


def test_one_sites_429_does_not_stop_another_site(library, youtube, others, capsys):
    status, payload = check(capsys, "https://example.test/slow", "https://example.test/more",
                            "https://other.test/tides")
    assert status == 4
    assert [(r["alive"], r["code"]) for r in payload["results"]] == [
        (None, "rate_limited"), (None, "rate_limited"), (True, None)]
    assert [url for url, _m, _r in others["page"]] == ["https://example.test/slow", "https://other.test/tides"]


def test_page_check_keeps_the_network_guards(library, youtube, others, capsys, monkeypatch):
    import socket
    monkeypatch.setattr(source_subscriptions, "public_http_open", REAL_OPEN)
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0))])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("connected"))
    status, payload = check(capsys, "https://inside.test/admin")
    row = payload["results"][0]
    assert (status, row["alive"], row["code"], row["retryable"]) == (0, None, "not_checked", False)


# ---- review round 2: failed runs read their ERROR lines; transport trouble is retryable --

SIDE_404 = "WARNING: [youtube] abcdefghijk: Unable to download API page: HTTP Error 404: Not Found\n"


@pytest.mark.parametrize("stderr, expected", [
    (SIDE_404 + "ERROR: [youtube] abcdefghijk: Unable to download webpage: HTTP Error 503: Service Unavailable",
     (None, "network", True)),
    (SIDE_404 + "ERROR: [youtube] abcdefghijk: Unable to download webpage: <urlopen error timed out>",
     (None, "network", True)),
    (SIDE_404 + "WARNING: [youtube] abcdefghijk: HTTP Error 410: Gone\n"
     "ERROR: [youtube] abcdefghijk: Something nobody has seen before", (None, "fetch_failed", False)),
    ("ERROR: [youtube] abcdefghijk: Unable to download webpage: HTTP Error 404: Not Found",
     (False, "not_found", False)),
    ("ERROR: [youtube] abcdefghijk: Something nobody has seen before", (None, "fetch_failed", False))])
def test_failed_run_is_read_from_its_error_lines(library, youtube, others, capsys, stderr, expected):
    youtube.answers[WATCH] = ("", stderr, 1)
    status, payload = check(capsys, WATCH, "--fail-on-dead")
    row = payload["results"][0]
    assert (row["alive"], row["code"], row["retryable"]) == expected
    assert status == (4 if expected[2] else 3 if expected[0] is False else 0)


@pytest.mark.parametrize("problem", [
    "<urlopen error timed out>", "<urlopen error [Errno 104] Connection reset by peer>",
    "<urlopen error [WinError 10061] No connection could be made because the target machine actively "
    "refused it>", "<urlopen error [Errno 111] Connection refused>",
    "('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))",
    "<urlopen error [Errno 11001] getaddrinfo failed>", "<urlopen error [Errno -2] Name or service not known>",
    "<urlopen error [Errno 8] nodename nor servname provided, or not known>",
    "<urlopen error [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1006)>",
    "<urlopen error _ssl.c:983: The handshake operation timed out>",
    "HTTPSConnectionPool(host='www.youtube.com', port=443): Read timed out. (read timeout=20.0)",
    "IncompleteRead(1024 bytes read, 2048 more expected)"])
def test_transport_failures_are_retryable(library, youtube, others, capsys, problem):
    youtube.answers[WATCH] = ("", f"ERROR: [youtube] abcdefghijk: Unable to download webpage: {problem}", 1)
    status, payload = check(capsys, WATCH)
    row = payload["results"][0]
    assert (status, row["alive"], row["code"], row["retryable"]) == (4, None, "network", True)


def test_stand_in_record_with_a_server_error_is_retryable(library, youtube, others, capsys):
    stand_in = json.dumps({"id": YT, "title": "youtube video #" + YT})
    youtube.answers[WATCH] = (stand_in, "WARNING: [youtube] abcdefghijk: Unable to download webpage: "
                              "HTTP Error 503: Service Unavailable", 0)
    status, payload = check(capsys, WATCH)
    assert status == 4 and (payload["results"][0]["code"], payload["results"][0]["retryable"]) == ("network", True)
    youtube.answers[WATCH] = (json.dumps(VIDEO), "WARNING: [youtube] abcdefghijk: Unable to download API page: "
                              "HTTP Error 503: Service Unavailable", 0)
    status, payload = check(capsys, WATCH)
    assert status == 0 and payload["results"][0]["alive"] is True  # a healthy record stays alive


@pytest.mark.parametrize("message, retryable", [
    ("X answered with an empty body. It blocks this endpoint sometimes; try again later.", True),
    ("X sent a bigger answer than one post needs.", False), ("Unexpected X response shape.", False),
    ("X didn't return JSON (block page or outage).", False), ("X returned HTTP 403.", False),
    ("X returned HTTP 502.", True)])
def test_x_failures_retry_only_when_they_can_change(library, youtube, others, capsys, monkeypatch,
                                                    message, retryable):
    import x_extractor

    def refuse(post_id, timeout=20, **_kwargs):
        raise x_extractor.XFetchError(message, "unavailable")
    monkeypatch.setattr(x_extractor, "fetch_post_json", refuse)
    status, payload = check(capsys, X)
    assert (payload["results"][0]["code"], payload["results"][0]["retryable"]) == ("fetch_failed", retryable)
    assert status == (4 if retryable else 0)
