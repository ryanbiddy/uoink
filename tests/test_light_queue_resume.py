"""Exercise research joins and caption refusals through the real queue worker."""
import json
from pathlib import Path

import pytest

import capture_queue as queue
import index
import research
import server
import uoink_agent_runtime
from tests.test_capture_queue_lane import command
from tests.test_light_and_complete import video_env, video_fixture
from tests.test_research_capture import candidate, run_with
from tests.test_transcript_only_capture import URL


@pytest.fixture
def library(video_fixture, monkeypatch):
    env, _, save = video_fixture
    env.idx.corpus_root = server.DESKTOP_ROOT
    monkeypatch.setattr(server, "DATA_ROOT", env.root)
    monkeypatch.setattr(server, "_now_iso", index._now_iso)
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    monkeypatch.setattr(server, "_record_single_extract_job", lambda *a, **kw: None)
    monkeypatch.setattr(uoink_agent_runtime, "helper_running", lambda _: False)
    env.save_video = staticmethod(save)
    return env


def add(detail="light", shelf=None):
    return queue.add(server, [URL], shelf, detail, "normal")["results"][0]


def pick(env, transcript_only=True):
    item = candidate(1, key="yt:showep00001", url=URL, captions=None)
    run = run_with(env, [item], budget=9)
    args = {"run_id": run["run_id"], "top": 1, "transcript_only": transcript_only}
    result = server._research_capture(args)
    assert result["asr_minutes_committed"] == 9
    assert server._research_capture(args)["asr_minutes_committed"] == 9
    return result["queued"][0], research.load_run(env.root, run["run_id"])["captures"][item["key"]]


def sidecar(env):
    row = env.idx.get_yoink("showep00001")
    return json.loads(Path(row["sidecar_path"]).read_text(encoding="utf-8"))


@pytest.mark.parametrize("legacy", [False, True])
def test_research_leaves_a_waiting_light_capture_light(library, legacy):
    db = library.idx
    if legacy:
        pid = db.enqueue_pending(URL, 30, "2000", long_video_mode="agent_light")
    else:
        pid = add(shelf="Tides")["pending_id"]
        assert add(shelf="Pools")["pending_id"] == pid
    queued, saved = pick(library)
    assert queued["already_queued"] and queued["pending_id"] == pid
    assert json.loads(db.get_pending(pid)["result_json"])["require_transcript"]
    assert queue.worker_pass(server)
    assert db.get_pending(pid)["status"] == "succeeded"
    assert not [cmd for cmd in library.calls if cmd[0] == "ffmpeg" or "-f" in cmd]
    assert sidecar(library)["long_video_mode"] == "agent_light"
    assert saved["transcript_only"]
    if not legacy:
        assert set(sidecar(library)["shelves"]) >= {"Pools", "Tides"}


@pytest.mark.parametrize("first,transcript_only", [("full", True), ("light", False)])
def test_full_request_wins(library, first, transcript_only):
    pid = add(first)["pending_id"]
    queued, saved = pick(library, transcript_only)
    assert queued["pending_id"] == pid and not saved["transcript_only"]
    assert library.idx.get_pending(pid)["detail"] == "full"


def test_new_research_lite_keeps_sparse_screenshots(library):
    queued, saved = pick(library)
    assert not queued["already_queued"] and saved["transcript_only"]
    assert queue.worker_pass(server)
    side = sidecar(library)
    assert side["long_video_mode"] == "lite" and side["screenshots"]
    assert side["comments_status"] == "skipped"


@pytest.mark.parametrize("refusal,code", [("bot", "bot_check"), ("429", "rate_limited")])
def test_published_light_gap_retries_then_repairs_in_place(library, refusal, code):
    library.behaviour["subs"] = refusal
    pid = add()["pending_id"]
    assert queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert not sidecar(library)["transcript"]
    assert (row["status"], row["attempt_count"], row["last_error_code"]) == ("pending", 1, code)
    assert row["retry_after"] > server._now_iso()
    assert add()["pending_id"] == pid
    library.behaviour["subs"] = "write"
    assert library.idx.retry_pending_now(pid)
    assert queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert (row["status"], row["attempt_count"]) == ("succeeded", 1)
    assert json.loads(row["result_json"])["completeness"] == "complete"
    assert sidecar(library)["transcript"]
    assert sidecar(library)["captions_skipped_reason"] is None
    assert add()["status"] == "already_saved"
    assert not [cmd for cmd in library.calls if cmd[0] == "ffmpeg" or "-f" in cmd]


def test_light_readd_without_shelf_repairs_prior_refusal(library, monkeypatch):
    library.behaviour["subs"] = "429"
    assert library.save_video("agent_light")["captions_skipped_reason"] == "captions_rate_limited"
    library.behaviour["subs"] = "write"
    with index.Index.open(library.root / "index.db") as reopened:
        monkeypatch.setattr(server, "_get_index", lambda: reopened)
        result, = command("add", "https://youtu.be/showep00001", "--light")["results"]
        assert result["status"] == "queued"
        assert queue.worker_pass(server)
        assert reopened.pending_status(result["pending_id"]) == "succeeded"
    assert sidecar(library)["transcript"]


@pytest.mark.parametrize("subs", ["none", "write"])
def test_no_automatic_retry_for_missing_captions_or_disabled_comments(library, subs):
    library.behaviour.update(subs=subs, refused_comments=True)
    pid = add()["pending_id"]
    assert queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert (row["status"], row["attempt_count"]) == ("succeeded", 0)
    assert add()["status"] == "already_saved"


def test_admission_pause_does_not_cost_an_attempt(library, monkeypatch):
    pacer = queue.YoutubePacer(library.root)
    pacer.refused("rate_limited")

    def blocked(*args, **kwargs):
        with pacer.request():
            pytest.fail("no request during cooldown")

    monkeypatch.setattr(server, "_fetch_metadata", blocked)
    pid = add()["pending_id"]
    assert queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert (row["status"], row["attempt_count"]) == ("pending", 0)
    assert row["retry_after"] > server._now_iso() and not library.calls
    assert library.idx.get_yoink("showep00001") is None


def test_repeated_refusals_stop_and_allow_manual_readd(library):
    library.behaviour["subs"] = "bot"
    pid = add(shelf="Tides")["pending_id"]
    assert add(shelf="Pools")["pending_id"] == pid
    for attempt in range(1, 6):
        assert library.idx.retry_pending_now(pid)
        assert queue.worker_pass(server)
        row = library.idx.get_pending(pid)
        assert row["attempt_count"] == attempt
    assert (row["status"], row["last_error_code"]) == ("failed", "gave_up")
    assert not queue.worker_pass(server)
    assert set(sidecar(library)["shelves"]) >= {"Tides", "Pools"}
    assert add()["status"] == "queued"


def test_retry_after_timeout_stays_repairable_and_keeps_the_original_row(library, monkeypatch):
    library.behaviour["subs"] = "bot"
    pid = add()["pending_id"]
    assert queue.worker_pass(server)
    with monkeypatch.context() as patch:
        patch.setattr(server, "_fetch_video_subtitles", lambda *a, **kw: "captions_failed")
        assert library.idx.retry_pending_now(pid)
        assert queue.worker_pass(server)
    item = sidecar(library)
    assert item["captions_skipped_reason"] == "captions_failed" and not item["transcript"]
    row = library.idx.get_pending(pid)
    assert (row["status"], row["attempt_count"], row["last_error_code"]) == ("pending", 2, "network")
    assert "paused" not in row["last_error"].lower()
    assert row["retry_after"] > server._now_iso()
    assert add()["pending_id"] == pid
    library.behaviour["subs"] = "write"
    assert library.idx.retry_pending_now(pid)
    assert queue.worker_pass(server)
    assert library.idx.pending_status(pid) == "succeeded"
    assert sidecar(library)["transcript"]


def test_retry_discards_stale_refusal_if_captions_are_absent(library):
    library.behaviour["subs"] = "bot"
    pid = add()["pending_id"]
    assert queue.worker_pass(server)
    library.behaviour.update(subs="none", refused_comments=True)
    assert library.idx.retry_pending_now(pid)
    assert queue.worker_pass(server)
    assert library.idx.pending_status(pid) == "succeeded"
    assert add()["status"] == "already_saved"
    assert "bot check" not in sidecar(library)["transcript_note"]
    corpus = Path(library.idx.get_yoink("showep00001")["corpus_path"])
    assert "bot check" not in corpus.read_text(encoding="utf-8")


@pytest.mark.parametrize("bot_first", [False, True])
def test_confirmed_absence_ends_a_retry_after_a_download_failure(library, monkeypatch, bot_first):
    pid = add()["pending_id"]
    if bot_first:
        library.behaviour["subs"] = "bot"
        assert queue.worker_pass(server)
        assert library.idx.retry_pending_now(pid)
    with monkeypatch.context() as patch:
        patch.setattr(server, "_fetch_video_subtitles", lambda *a, **kw: "captions_failed")
        assert queue.worker_pass(server)
    attempts = library.idx.get_pending(pid)["attempt_count"]
    assert attempts == 1 + int(bot_first)
    assert sidecar(library)["captions_skipped_reason"] == "captions_failed"
    library.behaviour["subs"] = "none"
    assert library.idx.retry_pending_now(pid)
    assert queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert row["status"] == "succeeded" and row["attempt_count"] == attempts
    assert not row["last_error_code"]
    assert not sidecar(library)["captions_skipped_reason"]
    assert add()["status"] == "already_saved"


def test_readd_ignores_full_save_with_caption_refusal(library):
    library.behaviour["subs"] = "429"
    assert library.save_video("full")["captions_skipped_reason"] == "captions_rate_limited"
    assert add()["status"] == "already_saved"
    assert add("full")["status"] == "already_saved"


def test_research_join_keeps_word_requirement_across_caption_pause(library, monkeypatch):
    pid = add()["pending_id"]
    with monkeypatch.context() as paused:
        paused.setattr(server, "_youtube_bot_check_cooldown_active", lambda: True)
        assert queue.worker_pass(server)
    assert library.idx.pending_status(pid) == "pending"
    queued, saved = pick(library)
    assert queued["pending_id"] == pid and saved["transcript_only"]
    library.behaviour["subs"] = "429"
    assert library.idx.retry_pending_now(pid)
    assert queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert json.loads(row["result_json"])["require_transcript"]
    assert row["last_error_code"] == "rate_limited" and row["attempt_count"] == 2
    library.behaviour["subs"] = "none"
    assert library.idx.retry_pending_now(pid)
    assert queue.worker_pass(server)
    row = library.idx.get_pending(pid)
    assert (row["status"], row["last_error_code"]) == ("failed", "missing_transcript")


def test_a_new_full_request_upgrades_a_paused_light_row(library):
    library.behaviour["subs"] = "429"
    pid = add()["pending_id"]
    assert queue.worker_pass(server)
    assert add("full")["pending_id"] == pid
    library.behaviour["subs"] = "write"
    assert library.idx.retry_pending_now(pid)
    assert queue.worker_pass(server)
    assert library.idx.pending_status(pid) == "succeeded"
    assert sidecar(library)["long_video_mode"] == "full"


@pytest.mark.parametrize("field,value", [
    ("video_id", "other000001"),
    ("captions_skipped_reason", ["captions_bot_check"]),
    ("transcript", 42),
    ("pending_transcript_review", True),
])
def test_readd_requires_matching_caption_evidence(library, field, value):
    library.behaviour["subs"] = "bot"
    side = library.save_video("agent_light")
    side[field] = value
    path = Path(library.idx.get_yoink("showep00001")["sidecar_path"])
    path.write_text(json.dumps(side), encoding="utf-8")
    assert add()["status"] == "already_saved"
