"""Offline contracts for channel history using the production index and capture layout."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

import index
import source_subscriptions
import uoink_cli
import youtube_metadata
from uoink_core import channel_history as history


def vid(i):
    return f"demo{i:07}"


@pytest.fixture
def library(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Unexpected request")

    monkeypatch.setattr("socket.getaddrinfo", offline)
    monkeypatch.setattr(youtube_metadata, "configured_client", offline)
    backend = SimpleNamespace(DATA_ROOT=tmp_path, DESKTOP_ROOT=tmp_path / "output")
    with index.Index.open(tmp_path / "index.db") as db:
        def save(i=1, views=120, *, shelf="Demo", kind="video", **fields):
            key = vid(i)
            folder = backend.DESKTOP_ROOT / shelf / key
            folder.mkdir(exist_ok=True, parents=True)
            path = folder / (key + ".json")
            data = dict(video_id=key, url="https://www.youtube.com/watch?v=" + key,
                        platform="youtube", source_type=kind, topic=shelf, title=f"Film {i}",
                        channel="Studio", channel_url="https://www.youtube.com/channel/UC" + "a"*22,
                        yoinked_at="2026-03-05T15:00:00Z", upload_date="20260301",
                        view_count=views, transcript=[], comments=[])
            data.update(fields)
            path.write_text(json.dumps(data), encoding="utf-8")
            db.upsert_yoink(dict(data, slug=key, sidecar_path=str(path), corpus_path="",
                                 metadata_json=json.dumps({"url": data["url"]}), shelf_by_hand=True))
            return path

        def call(action="report", **payload):
            return history.dispatch(action, payload, backend=backend)

        yield save, call, backend


def test_dated_idempotent_snapshot_timeline_and_restart(library):
    save, call, backend = library
    image = save(views=0, thumbnail_url="https://i.ytimg.com/vi/demo0000001/hqdefault.jpg").parent / "thumbnail.jpg"
    image.write_bytes(b"original")
    assert call()["observations"] == 0
    assert call("snapshot")["added"] == 1
    assert call("snapshot")["unchanged"] == 1
    save(views=230, title="Second cut", yoinked_at="2026-03-06T15:00:00Z",
         thumbnail_url="https://i.ytimg.com/vi/demo0000001/hqdefault.jpg")
    image.write_bytes(b"new bytes")
    assert call("snapshot")["added"] == 1
    rows = call("timeline", video_id=vid(1))["observations"]
    assert [r["views"] for r in rows] == [230, 0]
    assert [r["age_days"] for r in rows] == [5, 4]
    # Review: two saved files can differ by re-encoding, so this is a possible file change.
    assert rows[0]["changes"] == ["title", "thumbnail_file"]
    assert rows[0]["thumbnail_sha256"] != rows[1]["thumbnail_sha256"]
    assert call()["changes"][0]["before_title"] == "Film 1"
    script = """
import json, sys
from pathlib import Path
from types import SimpleNamespace
from uoink_core.channel_history import dispatch
root = Path(sys.argv[1])
print(json.dumps(dispatch('timeline', {'video_id':'demo0000001'},
      backend=SimpleNamespace(DATA_ROOT=root, DESKTOP_ROOT=root / 'output'))))
"""
    # The child inherits the isolated parent profile, with a separate fixture index.
    result = subprocess.run([sys.executable, "-c", script, str(backend.DATA_ROOT)],
                            capture_output=True, text=True, check=True, timeout=30,
                            cwd=Path(__file__).resolve().parents[1],
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert json.loads(result.stdout)["observations"] == rows


def test_outliers_distinct_peers_formats_and_real_timed_openings(library):
    save, call, _ = library
    # Requirement change: only a confirmed format can name an outlier, so the
    # videos meant to qualify carry a length over three minutes.
    for n, views in enumerate((110, 120, 130, 140, 700, 980), 1):
        save(n, views, duration_seconds=600,
             transcript=[{"start": 2.75, "end": 5, "text": "Can we fix this?"},
                         {"start": 71, "end": 75, "text": "Do not quote this."}])
    save(7, 50000, upload_date="20250202")
    save(8, 10000, kind="short_video")
    save(9, 10000, channel_url="https://www.youtube.com/channel/UC" + "b"*22)
    save(10, 120, shelf="Other")
    save(11, 120, shelf="Other", shelves=["Other", "Demo"], duration_seconds=600)
    assert call("snapshot", shelf="  demo ")["added"] == 10
    report = call(shelf="Demo")
    assert report["comparable"] == 7
    assert report["outlier_count"] == 2
    assert report["repeat_channels"][0]["count"] == 2
    assert set(report["repeat_channels"][0]["video_ids"]) == {vid(5), vid(6)}
    winner = report["outliers"][0]
    assert winner["video_id"] == vid(6)
    assert winner["baseline_views"] == 125
    assert winner["baseline_count"] == 6
    assert winner["ratio"] == 7.84
    assert {r["video_id"] for r in winner["baseline"]} == {vid(i) for i in (1, 2, 3, 4, 5, 11)}
    assert len(report["hooks"]) == 2
    hook = report["hooks"][0]
    assert hook["text"] == "Can we fix this?"
    assert hook["pattern"] == "Question"
    assert hook["start_seconds"] == 2.75 and hook["url"].endswith("&t=2s")
    # A later capture of just the winner must not destroy the earlier comparison.
    save(6, 2500, yoinked_at="2026-05-01T00:00:00Z", duration_seconds=600,
         transcript=[{"start": 91, "text": "Later"}])
    call("snapshot")
    later = call(shelf="Demo")["outliers"][0]
    assert later["views"] == 980
    # The comparison is from the earlier capture, and says the newer one exists.
    assert later["comparison_is_historical"] and later["latest_views"] == 2500
    assert later["latest_observed_at"] == "2026-05-01T00:00:00.000000Z"
    assert len(call(shelf="Demo")["hooks"]) == 1


def test_unknowns_and_no_baseline_from_repeated_same_video(library):
    save, call, _ = library
    for i in range(5):
        save(1, 12, yoinked_at=f"2026-03-05T0{i}:00:00Z")
        call("snapshot")
    save(2, 1000)
    save(3, True, upload_date="20260230")
    save(4, -12, upload_date="20270913")
    save(5, None, yoinked_at="missing")
    result = call("snapshot")
    assert result["skipped"] == 1
    report = call()
    assert not report["outliers"] and not report["hooks"] and not report["comparable"]
    assert all(v["ratio"] is None for v in report["videos"])
    for n in (3, 4):
        row = call("timeline", video_id=vid(n))["observations"][0]
        assert row["views"] is None and row["age_days"] is None
    assert call("timeline", video_id=vid(5))["total"] == 0


def test_sampled_questions_with_provenance_and_uploader_exclusion(library):
    save, call, _ = library
    question = "Which camera do you use?"
    for n in (1, 2):
        save(n, comments=[
            {"id": "a", "text": question if n == 1 else "What camera are you using?"},
            {"id": "a", "text": question},
            {"id": "b", "text": "Where is the camera guide?", "author_is_uploader": True},
            {"id": "c", "text": "Which microphone do you use?", "author_id": "UC" + "a"*22},
            {"text": "Where can I watch more?"},
            {"id": "bad&lc=3", "text": "Does this work?"},
            None,
        ])
    save(3, comments=[{"id": "q", "text": "Does this work?"},
                      {"id": "r", "text": "Does this work?"}])
    report = call()
    assert len(report["questions"]) == 1
    group = report["questions"][0]
    assert group["video_count"] == group["comment_count"] == 2
    assert {e["video_id"] for e in group["examples"]} == {vid(1), vid(2)}
    assert all(e["url"].endswith("&lc=a") for e in group["examples"])
    assert "sample" in " ".join(report["caveats"]).lower()


def test_corrupt_outside_linked_and_oversized_sidecars(library):
    save, call, backend = library
    save(1).write_text("[", encoding="utf-8")
    path = save(2)
    os.link(path, backend.DATA_ROOT / "outside.json")
    save(3).write_text(json.dumps({"video_id": vid(31)}), encoding="utf-8")
    with save(4).open("wb") as stream:
        stream.truncate(18 * 1024 * 1024)
    save(5, url="https://example.test/private")
    save(6)
    with index.Index.open(backend.DATA_ROOT / "index.db") as db:
        with db.write_transaction():
            db._conn.execute("UPDATE yoinks SET sidecar_path=? WHERE video_id=?",
                             (str(backend.DATA_ROOT / "outside.json"), vid(6)))
    result = call("snapshot")
    assert not result["added"] and result["skipped"] == 6
    assert str(backend.DATA_ROOT) not in json.dumps(result)
    assert call()["observations"] == 0


def test_history_corruption_fails_closed(library):
    save, call, backend = library
    save()
    call("snapshot")
    path, = (backend.DATA_ROOT / "channel-history").glob("*.json")
    path.write_bytes(b"{")
    assert call("snapshot")["skipped"] == 1
    assert not call("timeline", video_id=vid(1))["ok"]
    assert path.read_bytes() == b"{"


@pytest.mark.parametrize("action,payload", [("report", {"limit": True}), ("refresh", {"limit": 101}),
    ("timeline", {"video_id": "../outside"}), ("snapshot", {"offset": -1}),
    ("refresh", {"thumbnails": "false"}), ("snapshot", {"shelf": []}),
    ("snapshot", {"observed_at": "2026-01-01"}), ("bogus", {})])
def test_validation(library, action, payload):
    _, call, _ = library
    assert call(action, **payload)["code"] == "bad_request"


def test_refresh_scraper_pacing_and_thumbnail_same_url(library, monkeypatch):
    save, call, backend = library
    save(1, views=120)
    save(2)
    monkeypatch.setattr(youtube_metadata, "configured_client", lambda: None)
    calls = []
    monkeypatch.setattr(uoink_cli, "_youtube_pause", lambda server: None)
    def lookup(server, kind, target):
        calls.append(target)
        return {"alive": True, "views": 820, "published": "2026-03-01", "title": "New title"}
    monkeypatch.setattr(uoink_cli, "_youtube_lookup", lookup)
    def image(url, **options):
        assert url == "https://i.ytimg.com/vi/demo0000001/hqdefault.jpg"
        assert not options["follow_redirects"]
        return io.BytesIO(b"\xff\xd8\xff" + bytes([len(calls)]) + b"\xff\xd9")
    monkeypatch.setattr(source_subscriptions, "public_http_open", image)
    call("snapshot")
    for _ in range(2):
        checked = call("refresh", video_id=vid(1), thumbnails=True)
        assert checked["added"] == checked["lookups"] == checked["thumbnail_requests"] == 1
    assert calls == ["https://www.youtube.com/watch?v=" + vid(1)] * 2
    assert call("snapshot")["unchanged"] == 2
    rows = call("timeline", video_id=vid(1))["observations"]
    assert len(rows) == 3
    assert rows[0]["changes"] == ["thumbnail"]
    assert rows[1]["changes"] == ["title"]
    monkeypatch.setattr(uoink_cli, "_youtube_pause", lambda server: {"seconds_left": 120})
    result = call("refresh")
    assert result["next_offset"] == 0 and result["added"] == 0
    assert result["issues"][0]["retry_after_seconds"] == 120
    assert len(calls) == 2
    assert history.dispatch("refresh", {}, backend=backend, cancelled=lambda: True)["cancelled"]


def test_api_quota_preserves_success_without_scrape_or_stale_views(library, monkeypatch):
    save, call, _ = library
    save(1)
    save(2)
    api = youtube_metadata.DataAPI("fixture")
    def items(resource, ids):
        assert resource == "videos" and ids == [vid(1), vid(2)]
        api.requests += 1
        api.video_lookups += 2
        return {vid(1): {"snippet": {"title": "Observed", "publishedAt": "2026-03-01"}}}
    monkeypatch.setattr(api, "_items", items)
    monkeypatch.setattr(youtube_metadata, "configured_client", lambda: api)
    monkeypatch.setattr(uoink_cli, "_youtube_lookup", lambda *a: pytest.fail("scrape"))
    result = call("refresh")
    assert result["api_requests"] == 1 and result["lookups"] == 2
    assert result["added"] == result["skipped"] == 1
    assert call("timeline", video_id=vid(1))["observations"][0]["views"] is None
    def refuse(*args):
        raise youtube_metadata.MetadataError("api_quota")
    monkeypatch.setattr(api, "_items", refuse)
    result = call("refresh")
    assert result["next_offset"] == 0 and result["issues"][0]["code"] == "api_quota"
    assert call()["observations"] == 1


def test_batch_and_paging(library):
    save, call, _ = library
    for i in range(1, 151):
        save(i, views=i*100, comments=[{"id": str(i), "text": "Which camera do you use?"}])
    assert call("snapshot", limit=99)["next_offset"] == 99
    assert call("snapshot", offset=99)["added"] == 51
    report = call(limit=10)
    assert report["total"] == report["comparable"] == 150
    assert report["questions"][0]["video_count"] == 150
    assert len(report["videos"]) == report["next_offset"] == 10
    assert call(limit=10, offset=140)["next_offset"] is None
    assert len(json.dumps(report)) < 100000



def test_same_capture_edit_no_recycled_count_or_signature_noise(library):
    save, call, _ = library
    url = f"https://i.ytimg.com/vi/{vid(1)}/hqdefault.jpg"
    image = save(1, thumbnail_url=url+"?version=old").parent / "thumbnail.jpg"
    image.write_bytes(b"image 1")
    call("snapshot")
    save(1, views=999, thumbnail_url=url+"?version=new")
    assert call("snapshot")["unchanged"] == 1
    image.write_bytes(b"image 2")
    save(1, views=999, title="Edited locally", thumbnail_url=url)
    assert call("snapshot")["added"] == 1
    assert call("snapshot")["unchanged"] == 1
    edited, original = call("timeline", video_id=vid(1))["observations"]
    assert edited["source"] == "local_edit" and edited["views"] is None
    # Review: a same-capture edit is local evidence, not a creator change.
    assert edited["changes"] == ["local_title", "thumbnail_file"]
    assert original["views"] == 120 and original["thumbnail_url"] == url
    assert "version=" not in json.dumps(call())


def test_real_isolated_binding_filters_deleted_and_other_sources(library):
    import uoink_install_isolation as isolation

    save, call, backend = library
    save(1)
    save(2, platform="generic")
    save(3, kind="page")
    save(4)
    with index.Index.open(backend.DATA_ROOT / "index.db") as db:
        assert db.soft_delete_yoink(vid(4))["deleted_at"]
    with isolation.bound_isolation(profile=backend.DATA_ROOT, port=18124):
        result = history.dispatch("snapshot", {})
        assert result["added"] == result["total"] == 1
        assert history.dispatch("report", {})["videos"] == call()["videos"]
        assert history.dispatch("timeline", {"video_id": vid(3)})["code"] == "not_found"


def test_real_cli_scrape_check_passes_cancel_and_stops_on_pacer(library, monkeypatch):
    import capture_queue
    save, call, backend = library
    save(1)
    save(2)
    monkeypatch.setattr(youtube_metadata, "configured_client", lambda: None)
    monkeypatch.setattr(uoink_cli, "_helper_youtube_pause", lambda server: None)
    backend._youtube_bot_check_status = lambda: {}
    backend.YTDLP_CMD = ["fixture"]
    backend.source_subscriptions = SimpleNamespace(check_public_http_url=lambda url: None)
    def run(cmd, cancel_event, **options):
        assert capture_queue.local.capture["stop_on_cooldown"]
        assert not cancel_event.is_set() and "--skip-download" in cmd
        if cmd[-1].endswith(vid(2)):
            raise capture_queue.PacerWait("rate_limited", 90)
        return SimpleNamespace(stderr="", stdout=json.dumps({
            "id": vid(1), "title": "New title", "channel": "Studio",
            "upload_date": "20260301", "view_count": 330,
        }))
    backend._run_subprocess = run
    result = call("refresh")
    assert result["processed"] == result["added"] == result["next_offset"] == 1
    assert result["issues"][0]["retry_after_seconds"] == 90
    assert call("timeline", video_id=vid(1))["observations"][0]["views"] == 330


def test_incomplete_history_fails_closed(library):
    save, call, backend = library
    save(1)
    call("snapshot")
    path, = (backend.DATA_ROOT / "channel-history").glob("*.json")
    doc = json.loads(path.read_bytes())
    del doc["items"][0]["views"]
    original = json.dumps(doc)
    path.write_text(original, encoding="utf-8")
    assert call("snapshot")["skipped"] == 1
    assert call()["issues"][0]["code"] == "history_unavailable"
    assert not call("timeline", video_id=vid(1))["ok"]
    assert path.read_text(encoding="utf-8") == original


def test_cancel_retains_checked_prefix_and_restart_offset(library, monkeypatch):
    save, call, backend = library
    for i in (1, 2, 3):
        save(i)
    monkeypatch.setattr(youtube_metadata, "configured_client", lambda: None)
    monkeypatch.setattr(uoink_cli, "_youtube_pause", lambda server: None)
    def lookup(server, kind, target):
        return {"alive": True, "title": "Observed", "views": 100}
    monkeypatch.setattr(uoink_cli, "_youtube_lookup", lookup)
    directory = backend.DATA_ROOT / "channel-history"
    result = history.dispatch("refresh", {}, backend=backend,
                              cancelled=lambda: any(directory.glob("*.json")))
    assert result["cancelled"] and result["added"] == result["next_offset"] == 1
    assert call("refresh", offset=1)["added"] == 2
    assert call()["observations"] == 3


def test_partial_data_api_failure_halts_before_next_batch(library, monkeypatch):
    save, call, _ = library
    for i in range(51):
        save(i)
    api = youtube_metadata.DataAPI("fixture")
    sent = []
    def items(resource, ids):
        sent.append(resource)
        api.requests += 1
        if resource == "channels":
            raise youtube_metadata.MetadataError("api_quota")
        api.video_lookups += len(ids)
        return {key: {"snippet": {"channelId": "UC" + "a"*22, "title": "Fresh"},
                      "statistics": {"viewCount": "77"}} for key in ids}
    monkeypatch.setattr(api, "_items", items)
    monkeypatch.setattr(youtube_metadata, "configured_client", lambda: api)
    result = call("refresh", limit=100)
    assert sent == ["videos", "channels"]
    assert result["next_offset"] == result["added"] == result["lookups"] == 50
    assert result["issues"][0]["code"] == "api_quota"
    assert call("timeline", video_id=vid(0))["observations"][0]["views"] == 77



def test_reply_ids_private_evidence_and_bad_timings(library):
    save, call, _ = library
    for n in range(4):
        # A confirmed format, so the 9x video can be an outlier with an opening.
        save(n, views=900 if n == 3 else 100, duration_seconds=600, comments=[
            {"id": "parent.reply", "text": "Where is the lens guide?"},
            {"id": "private", "text": "Can we discuss this privately?", "private": True},
            {"id": "mine", "text": "Which model should I try?", "is_uploader": True},
        ], transcript=[
            {"start": 0.1, "end": 1, "text": "Hidden words", "held_line": 1},
            {"start": 1, "end": 0, "text": "Reversed times"},
            {"start": 2, "end": 4, "text": "I tested two lenses."},
        ])
    call("snapshot")
    result = call()
    assert len(result["questions"]) == 1
    assert result["questions"][0]["examples"][0]["comment_id"] == "parent.reply"
    assert result["hooks"][0]["text"] == "I tested two lenses."
    assert result["hooks"][0]["start_seconds"] == 2


def test_contradictory_source_ids_never_become_evidence(library):
    save, call, _ = library
    save(1, youtube_id=vid(2))
    save(2, webpage_url="https://youtu.be/" + vid(3))
    assert call("snapshot")["skipped"] == 2
    assert call()["observations"] == 0


def test_zero_median_and_age_boundary(library):
    save, call, _ = library
    for n in range(3):
        save(n, 0, upload_date="20260222")
    save(3, 1000, upload_date="20260223")
    save(4, 1000, upload_date="20260224")
    call("snapshot")
    result = {r["video_id"]: r for r in call()["videos"]}
    assert result[vid(3)]["baseline_count"] == 4
    assert result[vid(3)]["ratio"] is None
    assert result[vid(4)]["baseline_count"] == 0
    assert result[vid(4)]["ratio"] is None



def test_fixed_output_child_stays_pinned_to_profile(library, monkeypatch):
    import uoink_install_isolation as isolation
    from uoink_core import storage
    save, call, backend = library
    path = save(1)
    original = storage.read_checked_bytes
    def checked(root, candidate, **kwargs):
        if candidate == path:
            assert isinstance(root, storage.StorageSubtree)
            assert root.parent == backend.DATA_ROOT and root.name == "output"
        return original(root, candidate, **kwargs)
    monkeypatch.setattr(storage, "read_checked_bytes", checked)
    assert call("snapshot")["added"] == 1
    with isolation.bound_isolation(profile=backend.DATA_ROOT, port=18124):
        assert history.dispatch("snapshot", {})["unchanged"] == 1
