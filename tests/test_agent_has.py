import json
import sqlite3

import pytest

import index
import shelf_router
import uoink_cli as cli

YT = "abcdefghijk"
X = "https://x.com/example/status/123"
RD = "https://reddit.com/r/fixture/comments/ab123/topic"
WEB = "https://example.test/Story?id=5"
HN = "https://news.ycombinator.com/item?id=52"
TRACKING = "fbclid gclid dclid msclkid mc_cid mc_eid igshid ref_src ref_url _hsenc _hsmi yclid twclid ttclid si utm_campaign".split()

PAIRS = ([(YT, "https://" + path) for path in (
    "youtube.com/watch?v=abcdefghijk&t=10", "youtu.be/abcdefghijk?si=x", "youtube.com/shorts/abcdefghijk",
    "youtube.com/embed/abcdefghijk", "youtube.com/live/abcdefghijk", "music.youtube.com/watch?v=abcdefghijk",
    "m.youtube.com/watch?v=abcdefghijk&list=x&index=2&feature=x&pp=x")]
    + [(X, "https://" + host + "/i/status/123/video/1?t=4") for host in
       ("twitter.com", "mobile.twitter.com", "www.twitter.com", "www.x.com", "x.com")]
    + [(X, "https://twitter.com/Other/status/123/photo/1?s=20")]
    + [(RD, "https://" + host + "/r/x/comments/AB123.json?share_id=1") for host in
       ("www.reddit.com", "old.reddit.com", "new.reddit.com", "np.reddit.com", "m.reddit.com")]
    + [(RD, "https://redd.it/ab123"), (RD, RD + "/")]
    + [(WEB, WEB + "&" + key + "=test") for key in TRACKING]
    + [(WEB, "HTTP://WWW.EXAMPLE.TEST:80/Story/?id=5#part"), (WEB, "https://example.test:443/Story?id=5"),
       (HN, "HTTP://WWW.NEWS.YCOMBINATOR.COM:80/item/?id=52&si=a"),
       (WEB + "&b=2", "https://example.test/Story?b=2&id=5")])


@pytest.mark.parametrize("a,b", PAIRS)
def test_equivalent_urls(a, b):
    assert shelf_router.lookup_key(a) and shelf_router.lookup_key(a) == shelf_router.lookup_key(b)


@pytest.mark.parametrize("a,b", [(YT, "bbcdefghijk"), (X, X+"4"), (RD, RD.replace("ab123", "ab124")),
    (WEB, WEB[:-1]+"6"), (WEB, WEB.replace("Story", "story")), (WEB, WEB+"&tag="),
    (WEB, WEB.replace(".test", ".org")), (WEB, WEB.replace(".test", ".test:8443")),
    (WEB, WEB.replace("/Story", "/Story/more")), (HN, HN+"1"), (HN, HN+"&p=2")])
def test_different_urls(a, b):
    assert shelf_router.lookup_key(a) != shelf_router.lookup_key(b)


@pytest.fixture
def library(tmp_path, monkeypatch):
    path = tmp_path / "index.db"
    monkeypatch.setattr(cli.isolation, "data_root", lambda _: tmp_path)
    monkeypatch.setattr(cli, "backend", lambda: pytest.fail("lookup loaded the helper"))
    with index.Index.open(path) as db:
        for vid, kind, url, shelf in [
            (YT, "video", None, "Research"), ("x_text", "x_thread", X, "Research"),
            ("123", "video", X, "Media"), ("reddit_id", "reddit_thread", RD, None),
            ("hn_id", "hn_thread", HN, "Research"), ("web_id", "page", WEB+"&utm_source=a", "Research"),
            ("redirect", "page", "https://example.test/original", "Media")]:
            meta = {"url": url}
            if vid == "redirect":
                meta["final_url"] = "https://example.test/landing"
            db.upsert_yoink({"video_id": vid, "slug": vid, "title": vid, "source_type": kind,
                             "topic": shelf, "yoinked_at": "2026-01-01", "corpus_path": "x.md",
                             "sidecar_path": "x.json", "metadata_json": json.dumps(meta)}, content="")
    return path


def test_has_file_filter_counts_and_read_only(library, capsys, tmp_path):
    urls = [YT, X, RD, HN, WEB, "https://example.test/original", "https://example.test/landing"]
    links = tmp_path / "links.txt"
    links.write_text("# collected links\n\n" + "\n".join(urls), encoding="utf-8")
    def snapshot():
        return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.iterdir() if p.is_file()}
    before = snapshot()
    assert cli.main(["has", "--file", str(links)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert [r["url"] for r in result["results"]] == urls
    assert result["summary"] == {"checked": 7, "saved": 7, "missing": 0,
                                 "by_shelf": {"Research": 4, "Media": 3, "Uncategorized": 1}}
    assert {i["item_id"] for i in result["results"][1]["items"]} == {"123", "x_text"}
    assert cli.main(["has", X, WEB, "not a url", "--shelf", "Media"]) == 3
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] and result["summary"]["missing"] == 2
    assert result["results"][2]["key"] is None and result["results"][2]["note"]
    assert cli.main(["has", X, WEB, "--shelf", "Media", "--text"]) == 3
    assert capsys.readouterr().out.splitlines() == ["saved | Media | 123 [123]", "not saved | " + WEB]
    assert cli.main(["shelves", "counts"]) == 0
    counts = json.loads(capsys.readouterr().out)
    assert counts == {"ok": True, "total": 7, "shelves": [
        {"shelf": "Research", "count": 4}, {"shelf": "Media", "count": 2}, {"shelf": "Uncategorized", "count": 1}]}
    assert snapshot() == before


def test_has_reads_while_writer_uses_wal(library, capsys):
    with sqlite3.connect(library) as writer:
        writer.execute("UPDATE yoinks SET topic='Later' WHERE video_id='123'")
        writer.commit()
        writer.execute("UPDATE yoinks SET topic='Uncommitted' WHERE video_id='123'")
        assert cli.main(["has", X, "--shelf", "Later"]) == 0
        assert json.loads(capsys.readouterr().out)["results"][0]["items"][0]["shelf"] == "Later"


def test_has_leaves_an_unrecovered_wal_untouched(library, tmp_path, monkeypatch, capsys):
    import shutil
    detached = tmp_path / "unrecovered"
    detached.mkdir()
    with sqlite3.connect(library) as writer:
        writer.execute("UPDATE yoinks SET topic='New' WHERE video_id='123'")
        writer.commit()
        for suffix in ("", "-wal"):
            shutil.copyfile(str(library) + suffix, detached / ("index.db" + suffix))
    monkeypatch.setattr(cli.isolation, "data_root", lambda _: detached)
    before = {p.name: p.read_bytes() for p in detached.iterdir()}
    assert cli.main(["has", X]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "library_unreadable"
    assert {p.name: p.read_bytes() for p in detached.iterdir()} == before


def test_has_reads_source_from_old_sidecar(library, tmp_path, monkeypatch, capsys):
    folder = tmp_path / "output"
    folder.mkdir()
    sidecar = folder / "older.json"
    sidecar.write_text(json.dumps({"source_url": WEB, "final_url": "https://example.test/new"}), encoding="utf-8")
    monkeypatch.setattr(cli, "_lookup_sidecar_roots", lambda _: (folder,))
    with sqlite3.connect(library) as db:
        db.execute("UPDATE yoinks SET source_type='video', platform=NULL, metadata_json=NULL, sidecar_path=? "
                   "WHERE video_id='redirect'", (str(sidecar),))
    assert cli.main(["has", "https://example.test/new"]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["items"][0]["item_id"] == "redirect"


def test_legacy_media_identity_uses_the_source(library, capsys):
    with sqlite3.connect(library) as db:
        db.execute("UPDATE yoinks SET video_id='12345678901',platform=NULL WHERE video_id='123'")
        db.execute("UPDATE yoinks SET source_type='short_video',platform='youtube' WHERE video_id=?", (YT,))
    assert cli.main(["has", YT, "12345678901", X]) == 3
    matches = json.loads(capsys.readouterr().out)["results"]
    assert [r["saved"] for r in matches] == [True, False, True]
    assert {i["item_id"] for i in matches[2]["items"]} == {"12345678901", "x_text"}


def test_has_missing_index_and_empty_input(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli.isolation, "data_root", lambda _: tmp_path)
    assert cli.main(["has"]) == 2
    assert cli.main(["has", YT]) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]
    assert not (tmp_path / "index.db").exists()
