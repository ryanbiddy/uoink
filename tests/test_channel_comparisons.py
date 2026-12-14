"""Comparisons of saved videos at similar ages: exact hours, date-only estimates,
unconfirmed formats and channels, historical samples and two-decimal ratios.

Every fixture runs through the real index, sidecars, snapshot and report.
"""
from datetime import datetime, timedelta, timezone
import json
import time

import pytest

from uoink_core import channel_history as history
from test_channel_history import library, vid  # noqa: F401  (shared fixture)

LONG = 600            # seconds. Over three minutes rules out a Short.
OTHER = "https://www.youtube.com/channel/UC" + "z" * 22


def _videos(call, **payload):
    report = call(**payload)
    return report, {v["video_id"]: v for v in report["videos"]}


def _snapshot(call, count):
    assert call("snapshot")["added"] == count


# 1. Exact ages -----------------------------------------------------------------

def test_exact_age_rejected_by_hours_never_returns_through_calendar_days(library):
    save, call, _ = library
    # 95.83 hours, calendar day 3.
    save(1, 20000, duration_seconds=LONG, published_at="2026-03-01T00:05:00Z", yoinked_at="2026-03-04T23:55:00Z")
    for n, views in ((2, 9500), (3, 10000), (4, 10500)):
        # 48.17 hours, also calendar day 3.
        save(n, views, duration_seconds=LONG, published_at="2026-03-01T23:50:00Z", yoinked_at="2026-03-04T00:00:00Z")
    _snapshot(call, 4)
    report, videos = _videos(call)
    target = videos[vid(1)]
    assert target["age_hours"] == 95.83 and target["age_days"] == 3
    assert videos[vid(2)]["age_hours"] == 48.17 and videos[vid(2)]["age_days"] == 3
    # Twice the age is not a similar age, whatever the calendar says.
    assert target["ratio"] is None and target["baseline_count"] == 0
    assert not target["outlier"] and not target["outlier_suppressed"]
    assert report["outlier_count"] == 0 and report["comparable"] == 0


def test_exact_hours_match_within_ten_percent_beyond_the_first_week(library):
    save, call, _ = library
    capture = "2026-03-15T12:00:00Z"
    save(1, 120000, duration_seconds=LONG, published_at="2026-03-01T12:00:00Z", yoinked_at=capture)   # 336 h
    for n, published in ((2, "2026-03-01T18:00:00Z"), (3, "2026-03-01T12:00:00Z"), (4, "2026-03-01T06:00:00Z")):
        save(n, 50000, duration_seconds=LONG, published_at=published, yoinked_at=capture)             # 330/336/342 h
    # Calendar day 13, 301 hours: one day away, but more than 10% younger.
    for n in (5, 6, 7):
        save(n, 10, duration_seconds=LONG, published_at="2026-03-02T23:00:00Z", yoinked_at=capture)
    _snapshot(call, 7)
    report, videos = _videos(call)
    target = videos[vid(1)]
    assert target["age_days"] == 14 and target["age_hours"] == 336.0
    assert target["comparison"] == "hours" and not target["estimate"] and not target["uncertain"]
    assert {p["video_id"] for p in target["baseline"]} == {vid(2), vid(3), vid(4)}
    assert sorted(p["age_hours"] for p in target["baseline"]) == [330.0, 336.0, 342.0]
    assert target["baseline_views"] == 50000 and target["ratio"] == 2.4
    assert target["outlier"] and not target["outlier_suppressed"] and target["suppression_reason"] is None
    assert [v["video_id"] for v in report["outliers"]] == [vid(1)]
    # From 301 hours, 10% reaches 331: the 330-hour video is a peer, 336 and 342 are not.
    young = videos[vid(5)]
    assert young["comparison"] == "hours"
    assert {p["video_id"] for p in young["baseline"]} == {vid(2), vid(6), vid(7)}


def test_positive_control_at_two_days_by_exact_hours(library):
    save, call, _ = library
    capture = "2026-03-03T12:00:00Z"
    save(1, 25000, duration_seconds=LONG, published_at="2026-03-01T12:00:00Z", yoinked_at=capture)    # 48 h
    for n, published in ((2, "2026-03-01T14:00:00Z"), (3, "2026-03-01T12:00:00Z"), (4, "2026-03-01T10:00:00Z")):
        save(n, 10000, duration_seconds=LONG, published_at=published, yoinked_at=capture)             # 46/48/50 h
    _snapshot(call, 4)
    report, videos = _videos(call)
    target = videos[vid(1)]
    assert target["comparison"] == "hours" and target["age_hours"] == 48.0
    assert target["ratio"] == 2.5 and target["outlier"] and not target["outlier_suppressed"]
    assert report["outlier_count"] == 1


def test_date_only_ages_are_estimates_and_suppressed_through_day_three(library):
    save, call, _ = library
    # Published as a date only. Day 3 is anywhere from 48 to 96 hours.
    for n, views in enumerate((100, 100, 100, 900), 1):
        save(n, views, duration_seconds=LONG, yoinked_at="2026-03-04T15:00:00Z")
    # Day 4, the first day a date-only age can call an outlier.
    for n, views in enumerate((100, 100, 100, 900), 11):
        save(n, views, duration_seconds=LONG, yoinked_at="2026-03-05T15:00:00Z", channel_url=OTHER)
    _snapshot(call, 8)
    report, videos = _videos(call)
    early, later = videos[vid(4)], videos[vid(14)]
    assert early["age_days"] == 3 and early["age_hours"] is None
    assert early["ratio"] == 9.0 and early["outlier_suppressed"] and not early["outlier"]
    assert early["comparison"] == "days" and early["estimate"]
    assert early["suppression_reason"] == "rough_age" and early["suppression_reasons"] == ["rough_age"]
    assert later["age_days"] == 4 and later["comparison"] == "days" and later["estimate"]
    assert later["outlier"] and not later["outlier_suppressed"] and later["suppression_reasons"] == []
    assert [v["video_id"] for v in report["outliers"]] == [vid(14)]
    assert report["suppressed_count"] == 1


def test_exact_target_can_use_consistent_date_only_peers_as_an_estimate(library):
    save, call, _ = library
    # 100 hours exact, calendar day 4.
    save(1, 3000, duration_seconds=LONG, published_at="2026-03-01T08:00:00Z", yoinked_at="2026-03-05T12:00:00Z")
    # Date-only day 4: 72 to 120 hours, which overlaps 90 to 110.
    for n in (2, 3, 4):
        save(n, 1000, duration_seconds=LONG, yoinked_at="2026-03-05T12:00:00Z")
    # Exact 52 hours on day 2: never a peer of a 100-hour video.
    save(5, 1, duration_seconds=LONG, published_at="2026-03-03T08:00:00Z", yoinked_at="2026-03-05T12:00:00Z")
    _snapshot(call, 5)
    _, videos = _videos(call)
    target = videos[vid(1)]
    assert target["age_hours"] == 100.0 and target["age_days"] == 4
    assert target["comparison"] == "days" and target["estimate"]
    assert {p["video_id"] for p in target["baseline"]} == {vid(2), vid(3), vid(4)}
    assert target["ratio"] == 3.0 and target["outlier"]


# 2. Unconfirmed formats and channels ---------------------------------------------

def test_unknown_short_is_never_a_definitive_outlier_against_unknown_clips(library):
    save, call, _ = library
    save(1, 5000, duration_seconds=45)            # could be a Short
    for n in (2, 3, 4):
        save(n, 1000, duration_seconds=150)       # could be horizontal clips
    _snapshot(call, 4)
    report, videos = _videos(call)
    target = videos[vid(1)]
    assert target["format"] == "unconfirmed"
    # The ratio against possible peers stays useful.
    assert target["ratio"] == 5.0 and target["baseline_count"] == 3
    assert not target["outlier"] and target["outlier_suppressed"]
    assert target["suppression_reason"] == "unconfirmed_format"
    assert report["outlier_count"] == 0 and report["outliers"] == [] and report["hooks"] == []
    assert report["repeat_channels"] == [] and report["suppressed_count"] == 1
    assert report["comparable"] == 4


def test_missing_channel_id_never_proves_the_same_channel(library):
    save, call, _ = library
    for n, views in enumerate((1000, 1000, 1000, 4000), 1):
        save(n, views, duration_seconds=LONG, channel_url="")
    _snapshot(call, 4)
    report, videos = _videos(call)
    target = videos[vid(4)]
    assert target["channel_confirmed"] is False
    assert target["ratio"] == 4.0 and not target["outlier"] and target["outlier_suppressed"]
    assert target["suppression_reasons"] == ["channel_unconfirmed"]
    assert report["outlier_count"] == 0
    assert any("by name" in c for c in report["caveats"])


def test_unknown_time_and_format_together_report_every_reason(library):
    save, call, _ = library
    for n, views in enumerate((100, 100, 100, 900), 1):
        save(n, views, yoinked_at="2026-03-03T15:00:00Z", channel_url="")    # day 2, no length, name only
    _snapshot(call, 4)
    _, videos = _videos(call)
    target = videos[vid(4)]
    assert target["ratio"] == 9.0 and not target["outlier"]
    assert target["suppression_reasons"] == ["unconfirmed_format", "channel_unconfirmed", "rough_age"]
    assert target["suppression_reason"] == "unconfirmed_format"


# 3. Historical comparisons --------------------------------------------------------

def test_historical_sample_keeps_its_own_title_and_names_newer_evidence(library):
    save, call, _ = library
    for n in (2, 3, 4):
        save(n, 1000, duration_seconds=LONG)                                      # day 4
    save(1, 3000, duration_seconds=LONG, title="Original title")                  # day 4
    _snapshot(call, 4)
    later = "2026-03-31T15:00:00Z"
    save(1, 9000, duration_seconds=LONG, title="New creator title", yoinked_at=later)   # day 30, no peers
    assert call("snapshot")["added"] == 1
    save(1, 9000, duration_seconds=LONG, title="My rename", yoinked_at=later)           # local edit
    assert call("snapshot")["added"] == 1
    report, videos = _videos(call)
    target = videos[vid(1)]
    # Early evidence is kept although the current count has no peers.
    assert target["age_days"] == 4 and target["views"] == 3000 and target["ratio"] == 3.0
    assert target["title"] == "Original title"
    assert target["outlier"] and target["comparison_is_historical"]
    assert target["observed_at"] == "2026-03-05T15:00:00.000000Z"
    assert target["latest_title"] == "New creator title"
    assert target["latest_observed_at"] == "2026-03-31T15:00:00.000000Z"
    assert target["latest_views"] == 9000
    # A local rename is never shown as the creator's title.
    assert target["local_title"] == "My rename"
    assert report["outliers"][0]["title"] == "Original title"
    current = videos[vid(2)]
    assert not current["comparison_is_historical"] and current["latest_title"] is None
    assert current["latest_observed_at"] is None and current["local_title"] is None


def test_title_of_a_historical_sample_without_its_own_title_is_the_title_then(library):
    save, call, _ = library
    for n in (2, 3, 4):
        save(n, 1000, duration_seconds=LONG)
    save(1, 3000, duration_seconds=LONG, title="Creator then")
    _snapshot(call, 4)
    save(1, 5000, duration_seconds=LONG, title="Creator now", yoinked_at="2026-04-20T15:00:00Z")
    call("snapshot")
    path = history._history_path(library[2].DATA_ROOT, vid(1))
    doc = json.loads(path.read_bytes())
    doc["items"][0]["title"] = None       # older history can lack a title
    path.write_text(json.dumps(doc), encoding="utf-8")
    _, videos = _videos(call)
    target = videos[vid(1)]
    assert target["comparison_is_historical"] and target["title"] is None
    assert target["latest_title"] == "Creator now"


# 4. Two-decimal ratios --------------------------------------------------------------

@pytest.mark.parametrize("views,peer,outlier", [(1996, 1000, False), (199999, 100000, False),
                                                (2000, 1000, True), (2001, 1000, True)])
def test_ratio_shown_to_two_decimals_stays_on_the_correct_side_of_two(library, views, peer, outlier):
    save, call, _ = library
    for n in (2, 3, 4):
        save(n, peer, duration_seconds=LONG)
    save(1, views, duration_seconds=LONG)
    _snapshot(call, 4)
    _, videos = _videos(call)
    target = videos[vid(1)]
    assert target["outlier"] is outlier
    assert (target["ratio"] >= 2) is outlier
    assert (f"{target['ratio']:.2f}" >= "2.00") is outlier
    assert f"{target['ratio']:g}" == f"{target['ratio']:.2f}".rstrip("0").rstrip(".")


# 5. Scale and bounds --------------------------------------------------------------

def _seed_history(backend, keys, per_video, hours_for, views_for):
    for i, key in enumerate(keys):
        items = []
        for j in range(per_video):
            hours = hours_for(i, j)
            published = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=i)
            observed = published + timedelta(hours=hours)
            stamp = observed.isoformat(timespec="microseconds").replace("+00:00", "Z")
            items.append(dict(source="yt_dlp", observed_at=stamp, title=f"Film {i}", published_at="2026-01-01",
                              published_time=published.isoformat(timespec="microseconds").replace("+00:00", "Z"),
                              views=views_for(i, j), thumbnail_url=None, thumbnail_sha256=None,
                              thumbnail_source=None))
        path = history._history_path(backend.DATA_ROOT, key)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"version": 1, "video_id": key, "items": items}), encoding="utf-8")


def test_thousand_videos_fifty_thousand_observations_stay_bounded(library):
    save, call, backend = library
    keys = [vid(i) for i in range(1000)]
    for i in range(1000):
        save(i, 1000, duration_seconds=LONG)
    # Every video observed every 12 hours for 25 days: 50,000 exact observations.
    _seed_history(backend, keys, 50, lambda i, j: 12 * (j + 1) + (i % 7), lambda i, j: 1000 + 10 * j + i % 5)
    started = time.perf_counter()
    report = call(limit=100)
    elapsed = time.perf_counter() - started
    assert report["observations"] == 50000 and report["analyzed"] == 1000
    assert report["comparable"] == 1000
    assert not any("work limit" in c for c in report["caveats"])
    sample = report["videos"][0]
    assert sample["comparison"] == "hours" and sample["baseline_count"] == 20
    assert elapsed < 60, elapsed


def test_matching_work_is_capped_when_no_comparison_can_succeed(library, monkeypatch):
    save, call, backend = library
    keys = [vid(i) for i in range(30)]
    for i in range(30):
        save(i, 0, duration_seconds=LONG)
    # Zero views everywhere: every sample is tried and none can succeed.
    _seed_history(backend, keys, 40, lambda i, j: 10 * (j + 1), lambda i, j: 0)
    monkeypatch.setattr(history, "_MATCH_STEPS", 5000)
    report = call()
    assert report["comparable"] == 0 and report["comparison_limited"]
    assert any("work limit" in c for c in report["caveats"])
    monkeypatch.setattr(history, "_MATCH_STEPS", 10**9)
    full = call()
    assert not full["comparison_limited"] and not any("work limit" in c for c in full["caveats"])
