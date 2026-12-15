"""Evidence rules for channel history: provenance, early ages, formats, roots and safety."""
from datetime import datetime, timedelta, timezone
import json
import os
import shutil

import pytest

import index
import uoink_cli
import youtube_metadata
from uoink_core import channel_history as history
from test_channel_history import library, vid  # noqa: F401  (shared fixture)

HQ = "https://i.ytimg.com/vi/{}/hqdefault.jpg"
MAX = "https://i.ytimg.com/vi/{}/maxresdefault.jpg"


def _scraper(monkeypatch, titles, seen=None):
    """Offline CLI check that returns the given titles in order."""
    monkeypatch.setattr(youtube_metadata, "configured_client", lambda: None)
    monkeypatch.setattr(uoink_cli, "_youtube_pause", lambda server: None)
    queue = list(titles)

    def lookup(server, kind, target):
        if seen is not None:
            seen.append(target)
        return {"alive": True, "views": 500, "published": "2026-03-01", "title": queue.pop(0)}
    monkeypatch.setattr(uoink_cli, "_youtube_lookup", lookup)


def _stamp(delta):
    return (datetime.now(timezone.utc) + delta).isoformat(timespec="seconds").replace("+00:00", "Z")


def test_url_change_and_mixed_encodings_never_imply_a_thumbnail_change(library):
    save, call, _ = library
    save(1, thumbnail_url=HQ.format(vid(1)))
    call("snapshot")
    # Only the CDN variant changed. There is no image evidence at all.
    save(1, yoinked_at="2026-03-06T15:00:00Z", thumbnail_url=MAX.format(vid(1)))
    assert call("snapshot")["added"] == 1
    image = save(2, thumbnail_url=HQ.format(vid(2))).parent / "thumbnail.jpg"
    image.write_bytes(b"from hq")
    call("snapshot")
    # Different source variants are different encodings, even for saved files.
    save(2, yoinked_at="2026-03-06T15:00:00Z", thumbnail_url=MAX.format(vid(2)))
    image.write_bytes(b"from maxres")
    call("snapshot")
    for key in (vid(1), vid(2)):
        rows = call("timeline", video_id=key)["observations"]
        assert [r["changes"] for r in rows] == [[], []]
    report = call()
    assert report["changes"] == [] and report["changed_count"] == 0


def test_saved_file_change_is_only_possible_and_checked_image_change_is_comparable(library, monkeypatch):
    import io
    import source_subscriptions
    save, call, _ = library
    image = save(1, thumbnail_url=HQ.format(vid(1))).parent / "thumbnail.jpg"
    image.write_bytes(b"capture one")
    call("snapshot")
    save(1, yoinked_at="2026-03-06T15:00:00Z", thumbnail_url=HQ.format(vid(1)))
    image.write_bytes(b"capture two")
    call("snapshot")
    _scraper(monkeypatch, ["Film 1", "Film 1"])
    served = iter([b"\xff\xd8\xff one", b"\xff\xd8\xff two"])
    monkeypatch.setattr(source_subscriptions, "public_http_open", lambda url, **o: io.BytesIO(next(served)))
    for _ in range(2):
        assert call("refresh", video_id=vid(1), thumbnails=True)["added"] == 1
    rows = call("timeline", video_id=vid(1))["observations"]
    # The first checked image is never compared to a re-encoded saved file.
    assert [r["changes"] for r in rows] == [["thumbnail"], [], ["thumbnail_file"], []]
    assert [r["thumbnail_source"] for r in rows] == ["youtube", "youtube", "saved", "saved"]
    report = call()
    checked, possible = report["changes"]
    assert checked["changes"] == ["thumbnail"] and checked["thumbnail_source"] == "youtube"
    assert checked["source"] == "yt_dlp"
    assert possible["changes"] == ["thumbnail_file"] and possible["thumbnail_source"] == "saved"
    assert possible["source"] == "saved"
    assert report["changed_count"] == report["creator_changed_count"] == 1


def test_local_title_edit_is_separate_from_creator_evidence(library, monkeypatch):
    save, call, _ = library
    save(1, title="Creator A")
    call("snapshot")
    save(1, title="My rename")
    assert call("snapshot")["added"] == 1
    _scraper(monkeypatch, ["Creator A", "Creator B"])
    for _ in range(2):
        assert call("refresh", video_id=vid(1))["added"] == 1
    rows = call("timeline", video_id=vid(1))["observations"]
    assert [r["source"] for r in rows] == ["yt_dlp", "yt_dlp", "local_edit", "saved"]
    # YouTube still showing the creator's title is not a change back from the local rename.
    assert [r["changes"] for r in rows] == [["title"], [], ["local_title"], []]
    report = call()
    creator, local = report["changes"]
    assert creator["before_title"] == "Creator A" and creator["after_title"] == "Creator B"
    assert creator["before_title_source"] == "yt_dlp" and creator["source"] == "yt_dlp"
    assert local["before_title"] == "Creator A" and local["after_title"] == "My rename"
    assert local["before_title_source"] == "saved" and local["source"] == "local_edit"
    assert report["changed_count"] == report["creator_changed_count"] == 1
    save(2, title="Only renamed")
    call("snapshot")
    save(2, title="Renamed again")
    call("snapshot")
    assert call()["changed_count"] == 2 and call()["creator_changed_count"] == 1


def test_first_week_uses_precise_hours_within_ten_percent(library):
    save, call, _ = library
    capture = "2026-03-03T05:00:00Z"
    # Requirement change: a definitive outlier needs a confirmed format, so give a length.
    long = dict(duration_seconds=600, yoinked_at=capture)
    save(1, 400, published_at="2026-03-01T23:00:00Z", **long)         # 30 h
    for n in (2, 3, 4):
        save(n, 100, published_at="2026-03-01T22:00:00Z", **long)     # 31 h
    for n in (5, 6, 7):
        save(n, 1000, published_at="2026-03-01T01:00:00Z", **long)    # 52 h
    call("snapshot")
    videos = {v["video_id"]: v for v in call()["videos"]}
    target = videos[vid(1)]
    assert target["comparison"] == "hours" and target["age_hours"] == 30.0
    assert {p["video_id"] for p in target["baseline"]} == {vid(2), vid(3), vid(4)}
    assert all(p["age_hours"] == 31.0 for p in target["baseline"])
    assert target["baseline_views"] == 100 and target["ratio"] == 4.0
    assert target["outlier"] and not target["uncertain"] and not target["outlier_suppressed"]
    # Only two peers within 10% of 52 hours. Requirement change: the 30 and 31 hour
    # videos were rejected by hours, so they never return through calendar day 2.
    early = videos[vid(5)]
    assert early["comparison"] == "hours" and early["age_days"] == 2 and early["age_hours"] == 52.0
    assert {p["video_id"] for p in early["baseline"]} == {vid(6), vid(7)}
    assert early["ratio"] is None and not early["outlier"] and not early["outlier_suppressed"]
    timeline = call("timeline", video_id=vid(1))["observations"][0]
    assert timeline["age_hours"] == 30.0 and timeline["published_time"] == "2026-03-01T23:00:00.000000Z"


def test_rough_early_outliers_are_suppressed_and_marked(library):
    save, call, _ = library
    # Lengths confirm the format, so only the age decides.
    for n, views in enumerate((100, 100, 100, 900), 1):
        save(n, views, duration_seconds=600, yoinked_at="2026-03-03T15:00:00Z")      # date-only publish, day 2
    # Requirement change: date-only day 3 is 48 to 96 hours and is still too early, so the
    # video meant to qualify is on day 4.
    for n, views in enumerate((100, 100, 100, 900), 11):
        save(n, views, duration_seconds=600, yoinked_at="2026-03-05T15:00:00Z",
             channel_url="https://www.youtube.com/channel/UC" + "c"*22)
    call("snapshot")
    report = call()
    videos = {v["video_id"]: v for v in report["videos"]}
    early, later = videos[vid(4)], videos[vid(14)]
    assert early["ratio"] == 9.0 and early["outlier_suppressed"] and not early["outlier"]
    assert early["uncertain"] and early["comparison"] == "days" and early["age_hours"] is None
    assert early["suppression_reasons"] == ["rough_age"]
    assert later["outlier"] and later["uncertain"] and not later["outlier_suppressed"]
    assert [v["video_id"] for v in report["outliers"]] == [vid(14)]
    assert any("3 days" in c for c in report["caveats"])


@pytest.mark.parametrize("offset,local,observed,age", [
    (9, "2026-03-05T00:30:00", "2026-03-04T15:30:00.000000Z", 3),
    (-8, "2026-03-05T00:00:00", "2026-03-05T08:00:00.000000Z", 4),
    (0, "2026-03-05 00:00", "2026-03-05T00:00:00.000000Z", 4),
])
def test_naive_local_midnight_capture_is_rough(library, monkeypatch, offset, local, observed, age):
    monkeypatch.setattr(history, "_LOCAL_TZ", timezone(timedelta(hours=offset)), raising=False)
    save, call, _ = library
    for n, views in enumerate((100, 100, 100, 500), 1):
        # A confirmed format, so only the rough age can hold back the outlier.
        save(n, views, yoinked_at=local, published_at="2026-03-01T10:00:00Z", duration_seconds=600)
    assert call("snapshot")["added"] == 4
    assert call("snapshot")["unchanged"] == 4
    row = call("timeline", video_id=vid(4))["observations"][0]
    assert row["observed_at"] == observed and row["age_days"] == age
    # The capture zone was assumed, so hours would overstate precision.
    assert row["capture_zone"] == "local" and row["age_hours"] is None
    target = {v["video_id"]: v for v in call()["videos"]}[vid(4)]
    assert target["comparison"] == "days" and target["uncertain"] and target["estimate"]
    # Requirement change: a date-only day 3 could be 48 hours old, so it is held back.
    assert target["outlier"] is (age >= 4) and target["outlier_suppressed"] is (age <= 3)
    assert target["suppression_reasons"] == ([] if age >= 4 else ["rough_age"])


def test_future_clock_skew_is_tolerated_but_bounded(library):
    save, call, backend = library
    ahead = _stamp(timedelta(hours=2))
    save(1, yoinked_at=ahead, upload_date="20260301")
    save(2, yoinked_at=_stamp(timedelta(days=3)))
    result = call("snapshot")
    assert result["added"] == 1 and result["skipped"] == 1
    assert result["issues"] == [{"video_id": vid(2), "code": "capture_unavailable",
                                 "error": "Could not read a dated capture."}]
    # A local edit recorded after a fast-clock capture still sorts after it.
    save(1, yoinked_at=ahead, title="Renamed")
    assert call("snapshot")["added"] == 1
    rows = call("timeline", video_id=vid(1))["observations"]
    assert [r["source"] for r in rows] == ["local_edit", "saved"]
    assert rows[0]["changes"] == ["local_title"]
    # History written by a machine whose clock ran days ahead stays readable.
    save(3)
    call("snapshot")
    path = history._history_path(backend.DATA_ROOT, vid(3))
    doc = json.loads(path.read_bytes())
    future = _stamp(timedelta(days=2)).replace("Z", ".000000Z")
    doc["items"][0].update(observed_at=future, capture_at=future)
    path.write_text(json.dumps(doc), encoding="utf-8")
    report = call()
    assert not report["issues"] and report["observations"] == 3
    assert call("timeline", video_id=vid(3))["observations"][0]["observed_at"] == future


def test_shorts_are_never_mixed_without_evidence(library):
    save, call, _ = library
    for n in (1, 2, 3):
        save(n, 100, duration_seconds=600)
    for n in (4, 5, 6):
        save(n, 1000, duration_seconds=45)                 # tagged video, could be a Short
    save(7, 250, duration_seconds=600)
    save(8, 100, original_url="https://www.youtube.com/shorts/" + vid(8))
    save(9, 100, kind="short_video")
    call("snapshot")
    report = call()
    videos = {v["video_id"]: v for v in report["videos"]}
    target = videos[vid(7)]
    assert target["format"] == "video" and target["format_evidence"] == "length"
    assert {p["video_id"] for p in target["baseline"]} == {vid(1), vid(2), vid(3)}
    assert target["ratio"] == 2.5 and target["outlier"]
    possible = videos[vid(4)]
    assert possible["format"] == "unconfirmed" and possible["format_evidence"] is None
    assert possible["baseline_count"] == 2 and possible["ratio"] is None
    assert (videos[vid(8)]["format"], videos[vid(8)]["format_evidence"]) == ("short", "shorts_link")
    assert (videos[vid(9)]["format"], videos[vid(9)]["format_evidence"]) == ("short", "short_tag")
    assert any("Shorts" in c for c in report["caveats"])


def test_server_backend_reads_every_trusted_sidecar_root(library, tmp_path, monkeypatch):
    import _platform
    import uoink_install_isolation as isolation
    save, call, backend = library
    monkeypatch.setattr(isolation, "_CURRENT", None)
    monkeypatch.setattr(_platform, "user_data_dir", lambda *a, **k: backend.DATA_ROOT)
    monkeypatch.setattr(_platform, "desktop_dir", lambda *a, **k: tmp_path / "Desk")
    path = save(1, 321)
    moved = tmp_path / "Desk" / "Uoink" / "Demo" / vid(1)
    moved.parent.mkdir(parents=True)
    shutil.move(path.parent, moved)
    with index.Index.open(backend.DATA_ROOT / "index.db") as db:
        with db.write_transaction():
            db._conn.execute("UPDATE yoinks SET sidecar_path=? WHERE video_id=?",
                             (str(moved / path.name), vid(1)))
    save(2)
    result = call("snapshot")
    assert result["added"] == 2 and not result["issues"]
    assert call("timeline", video_id=vid(1))["observations"][0]["views"] == 321


def test_bad_thumbnail_is_ignored_without_losing_counts(library):
    save, call, _ = library
    big = save(1, 321, thumbnail_url=HQ.format(vid(1))).parent / "thumbnail.jpg"
    big.write_bytes(b"\xff\xd8\xff" + b"0" * (2 << 20))
    (save(2, 654).parent / "thumbnail.jpg").mkdir()
    result = call("snapshot")
    assert result["added"] == 2 and result["skipped"] == 0
    assert {i["code"] for i in result["issues"]} == {"thumbnail_unavailable"}
    for n, views in ((1, 321), (2, 654)):
        row = call("timeline", video_id=vid(n))["observations"][0]
        assert row["views"] == views and row["thumbnail_sha256"] is None


def test_hidden_saves_are_skipped_before_any_lookup_or_report(library, monkeypatch):
    save, call, _ = library
    save(1)
    save(2)
    call("snapshot")
    save(2, is_private=True)
    snap = call("snapshot")
    assert snap["hidden"] == snap["skipped"] == snap["unchanged"] == 1 and not snap["issues"]
    report = call()
    assert [v["video_id"] for v in report["videos"]] == [vid(1)]
    assert report["hidden"] == 1 and report["observations"] == 1 and not report["issues"]
    assert call("timeline", video_id=vid(2))["code"] == "not_found"
    seen = []
    _scraper(monkeypatch, ["Film 1"], seen)
    checked = call("refresh")
    assert seen == ["https://www.youtube.com/watch?v=" + vid(1)]
    assert checked["hidden"] == checked["skipped"] == checked["added"] == 1
    assert checked["next_offset"] is None
    api = youtube_metadata.DataAPI("fixture")

    def items(resource, ids):
        assert resource == "videos" and ids == [vid(1)]
        api.requests += 1
        api.video_lookups += 1
        return {vid(1): {"snippet": {"title": "Observed"}, "statistics": {"viewCount": "5"}}}
    monkeypatch.setattr(api, "_items", items)
    monkeypatch.setattr(youtube_metadata, "configured_client", lambda: api)
    checked = call("refresh")
    assert checked["api_requests"] == 1 and checked["hidden"] == 1 and checked["added"] == 1


def test_writer_unlocks_before_close_even_on_error(tmp_path, monkeypatch):
    calls = []
    if os.name == "nt":
        import msvcrt
        real = msvcrt.locking

        def spy(fd, mode, size):
            calls.append("unlock" if mode == msvcrt.LK_UNLCK else "lock")
            return real(fd, mode, size)
        monkeypatch.setattr(msvcrt, "locking", spy)
    else:
        import fcntl
        real = fcntl.flock

        def spy(fd, mode):
            calls.append("unlock" if mode == fcntl.LOCK_UN else "lock")
            return real(fd, mode)
        monkeypatch.setattr(fcntl, "flock", spy)
    real_close = os.close

    def close(fd):
        calls.append("close")
        return real_close(fd)
    monkeypatch.setattr(history.os, "close", close)
    with pytest.raises(RuntimeError):
        with history._writer(tmp_path):
            raise RuntimeError("stop")
    monkeypatch.setattr(history.os, "close", real_close)
    assert calls[0] == "lock" and "unlock" in calls
    assert calls.index("unlock") < len(calls) - 1 - calls[::-1].index("close")
    with history._writer(tmp_path):
        pass
    assert calls[-2:] == ["lock", "unlock"]
