"""Saved receipts, research and show jobs use only their own regular files."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import discovery_scrapecreators as discovery
import research
import show_capture as shows


RECEIPT = "20261016T120000000000Z-0123456789abcdef"
RUN = "rr_20261016120000_0123abcd"
JOB = "show_0123456789ab"


def service(root):
    return discovery.DiscoveryService(SimpleNamespace(DATA_ROOT=root))


def receipt(run_id=RECEIPT):
    return {"run_id": run_id, "provider": "scrapecreators", "candidates": []}


def redirect(folder, target):
    target.mkdir()
    try:
        folder.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("Directory symlinks unavailable")
        import _winapi
        _winapi.CreateJunction(str(target), str(folder))


@pytest.mark.parametrize("suffix", ["", "-failed"])
def test_legacy_receipt_retry_is_exclusive_and_leaves_no_staging(tmp_path, suffix):
    store = service(tmp_path)
    key = RECEIPT + suffix
    run = receipt(key)
    store._unsaved_runs[key] = dict(run, save_failed=True)
    assert store.retry_save({"run_id": key}) == run
    path = tmp_path / "discovery" / "runs" / "2026-10" / (key + ".json")
    assert list(path.parent.iterdir()) == [path]
    assert store._load_run(key) == run
    with pytest.raises(FileExistsError):
        store._save_run(dict(run, changed=True), exclusive=True)
    assert store._load_run(key) == run
    assert list(path.parent.iterdir()) == [path]


def test_only_generated_receipt_names_reach_storage(tmp_path, monkeypatch):
    store = service(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", lambda *a, **kw: pytest.fail("unexpected path lookup"))
        for key in (RECEIPT + "-extra", RECEIPT[:-1], RECEIPT.replace("16T", "99T")):
            with pytest.raises(discovery.ResourceError) as error:
                store._run_path(key)
            assert error.value.code == "resource_not_found"


def test_transient_staging_cleanup_failure_keeps_the_new_receipt_readable(tmp_path, monkeypatch):
    store = service(tmp_path)
    key = RECEIPT
    run = receipt()
    store._unsaved_runs[key] = dict(run, save_failed=True)
    path = store._run_path(key)
    unlink = os.unlink
    failed = []

    def one_busy_handle(target, *args, **kwargs):
        if Path(target).name.startswith(".save-") and path.exists() and not failed:
            failed.append(target)
            raise PermissionError("temporarily in use")
        return unlink(target, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", one_busy_handle)
    assert store.retry_save({"run_id": key}) == run
    assert len(failed) == 1
    assert list(path.parent.iterdir()) == [path]
    assert store._load_run(key) == run


def test_retry_does_not_adopt_a_hardlinked_receipt(tmp_path):
    store = service(tmp_path)
    store._save_run(receipt())
    path = store._run_path(RECEIPT)
    (tmp_path / "copy").hardlink_to(path)
    store._unsaved_runs[RECEIPT] = dict(receipt(), save_failed=True)
    result = store.retry_save({"run_id": RECEIPT})
    assert result["error"]["details"]["reason"] == "discovery_storage_path"
    assert RECEIPT in store._unsaved_runs


@pytest.mark.parametrize("exclusive", [False, True])
def test_receipt_writes_reject_redirects_inside_data_root(tmp_path, exclusive):
    redirect(tmp_path / "discovery", tmp_path / "other")
    with pytest.raises(discovery.ResourceError) as error:
        service(tmp_path)._save_run(receipt(), exclusive=exclusive)
    assert error.value.details["reason"] == "discovery_storage_path"
    assert not list((tmp_path / "other").iterdir())


def test_research_reads_require_single_owner(tmp_path):
    research.save_run(tmp_path, {"run_id": RUN, "created_at": "2026-10-16T12:00:00Z",
                                "captures": {"test": {"pending_id": 42, "asr_expected": False}}})
    assert research.active_research_pending_ids(tmp_path, include_older=True) == {42: False}
    path = tmp_path / "research" / RUN / "run.json"
    (tmp_path / "copy").hardlink_to(path)
    with pytest.raises(research.ResearchError) as error:
        research.load_run(tmp_path, RUN)
    assert error.value.code == "store_failed"
    assert research.list_runs(tmp_path) == []
    assert research.active_research_pending_ids(tmp_path, include_older=True) == {}


def test_research_cache_releases_deleted_runs_through_a_configured_alias(tmp_path, monkeypatch):
    alias = tmp_path / "selected"
    real = tmp_path / "physical"
    redirect(alias, real)
    cache = {}
    monkeypatch.setattr(research, "_ACTIVE_RUN_CACHE", cache)
    research.save_run(alias, {"run_id": RUN, "created_at": "2026-10-16T12:00:00Z",
                              "captures": {"test": {"pending_id": 42, "asr_expected": False}}})
    assert research.active_research_pending_ids(alias, include_older=True) == {42: False}
    assert len(cache) == 1
    (real / "research" / RUN / "run.json").unlink()
    assert not research.active_research_pending_ids(alias, include_older=True)
    assert not cache


def test_research_rejects_redirected_run_inside_data_root(tmp_path):
    (tmp_path / "research").mkdir()
    redirect(tmp_path / "research" / RUN, tmp_path / "other")
    with pytest.raises(research.ResearchError) as error:
        research.save_run(tmp_path, {"run_id": RUN})
    assert error.value.code == "invalid_run_id"
    assert not list((tmp_path / "other").iterdir())


def job_file(tmp_path, job_id=JOB):
    path = tmp_path / shows.JOB_DIRNAME / (JOB + ".json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"schema": shows.SCHEMA, "id": job_id, "state": shows.DONE}))
    return path


def test_job_filename_and_stored_id_must_agree(tmp_path):
    path = job_file(tmp_path, "show_888888888888")
    assert shows.list_jobs(tmp_path) == []
    with pytest.raises(shows.ShowCaptureError) as error:
        shows.dismiss(tmp_path, JOB)
    assert error.value.code == "unreadable"
    assert path.exists()


def test_cached_job_with_a_second_link_cannot_be_listed_or_dismissed(tmp_path):
    path = job_file(tmp_path)
    assert [j["id"] for j in shows.list_jobs(tmp_path)] == [JOB]
    (tmp_path / "copy").hardlink_to(path)
    assert shows.list_jobs(tmp_path) == []
    with pytest.raises(shows.ShowCaptureError) as error:
        shows.dismiss(tmp_path, JOB)
    assert error.value.code == "unreadable"
    assert path.exists()


def test_show_directory_redirect_blocks_load_dismiss_and_write(tmp_path):
    redirect(tmp_path / shows.JOB_DIRNAME, tmp_path / "other")
    path = job_file(tmp_path)
    assert shows.list_jobs(tmp_path) == []
    with pytest.raises(shows.ShowCaptureError):
        shows.dismiss(tmp_path, JOB)
    assert path.exists()
    with pytest.raises((OSError, shows.ShowCaptureError)):
        shows.create(tmp_path, "youtube.com/@example")
    assert [p.name for p in (tmp_path / "other").iterdir()] == [path.name]


def test_show_update_cannot_change_identity(tmp_path):
    path = job_file(tmp_path)
    before = path.read_bytes()
    with pytest.raises(shows.ShowCaptureError):
        shows.update(tmp_path, JOB, lambda job: job.update(id="show_888888888888"))
    assert path.read_bytes() == before
    assert list(path.parent.iterdir()) == [path]


def test_non_string_job_id_is_refused(tmp_path):
    with pytest.raises(shows.ShowCaptureError) as error:
        shows.load(tmp_path, 123)
    assert error.value.code == "not_found"
