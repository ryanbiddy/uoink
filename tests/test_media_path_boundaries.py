"""Offline path contracts for image captures, legacy sidecars and ASR caches."""
import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

import images
import index
import provenance
import uoink_install_isolation as isolation
import whisper_runner as runner


PNG = b"\x89PNG\r\n\x1a\n" + bytes(32)


def _link_directory(link, target):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("field,value", [
    ("slug", "nested/item"), ("slug", r"nested\item"), ("slug", ".."),
    ("ext", "md"), ("ext", "webp"), ("subfolder", "a/b"), ("subfolder", ".."),
])
def test_image_rejects_invalid_layout_before_publication(tmp_path, field, value):
    built = images.build_image(PNG)
    folder = "Images"
    if field == "subfolder":
        folder = value
    else:
        built[field] = value
    idx = Mock()
    assert images.persist_image(idx, built, PNG, data_root=tmp_path, subfolder=folder) is None
    idx.upsert_yoink.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("thumbnail", ["directory", "hardlink", "file"])
def test_only_regular_private_image_thumbnail_is_advertised(tmp_path, monkeypatch, thumbnail):
    built = images.build_image(PNG, filename="../Mémé.png")
    folder = tmp_path / "Images privées" / built["slug"]
    folder.mkdir(parents=True)
    thumb = folder / "thumbnail.jpg"
    if thumbnail == "directory":
        thumb.mkdir()
    else:
        thumb.write_bytes(b"preview")
        if thumbnail == "hardlink":
            os.link(thumb, tmp_path / "other")
    monkeypatch.setattr(images, "_write_thumbnail", lambda *a, **kw: (None, None))
    assert images.persist_image(Mock(), built, PNG, data_root=tmp_path,
                                subfolder=folder.parent.name) == built["video_id"]
    saved = json.loads((folder / (built["slug"] + ".json")).read_text(encoding="utf-8"))
    assert saved["thumbnail"] == ("thumbnail.jpg" if thumbnail == "file" else None)
    assert saved["original_filename"] == "../Mémé.png"


def test_sidecar_without_a_trusted_root_cannot_override_metadata(tmp_path):
    sidecar = tmp_path / "page.json"
    sidecar.write_text('{"kind":"image"}')
    for path in (sidecar, str(sidecar)):
        assert provenance.derive_source_type(platform="web", sidecar_path=path) == "page"


@pytest.mark.skipif(os.name != "nt", reason="Windows device and stream names")
@pytest.mark.parametrize("name", ["NUL.json", "con.txt.json", "data:other.json"])
def test_device_and_stream_names_are_refused_before_open(tmp_path, monkeypatch, name):
    read = Mock(return_value={"kind": "image"})
    monkeypatch.setattr(provenance, "read_checked_json", read)
    assert provenance.derive_source_type(
        platform="web", sidecar_path=tmp_path / name, sidecar_roots=(tmp_path,)) == "page"
    read.assert_not_called()


def test_sidecar_requires_owned_regular_json_and_preserves_local_names(tmp_path):
    library = tmp_path / "Library"
    library.mkdir()
    name = "Épisode #1.JSON" if os.name == "nt" else "Épisode: #1.JSON"
    valid = library / name
    valid.write_text('{"kind":"image"}')
    outside = tmp_path / "other.json"
    outside.write_text('{"kind":"note"}')
    alias = library / "linked.json"
    os.link(outside, alias)
    wrong = library / "other.txt"
    wrong.write_text('{"kind":"note"}')
    bad = library / "bad.json"
    bad.write_bytes(b"\xff")
    for path in (outside, alias, wrong, bad, library / ".." / "other.json",
                 Path("other.json"), "bad\0.json"):
        assert provenance.derive_source_type(platform="web", sidecar_path=path,
                                             sidecar_roots=(library,)) == "page"
    assert provenance.derive_source_type(sidecar_path=valid, sidecar_roots=(library,)) == "image"


@pytest.mark.parametrize("standalone", [False, True])
def test_index_writes_and_repairs_use_profile_roots_only(tmp_path, monkeypatch, standalone):
    binding = isolation.IsolationBinding(tmp_path / "profile", 18173)
    monkeypatch.setattr(isolation, "current_binding", lambda: binding)
    root = tmp_path if standalone else binding.profile
    binding.output_dir.mkdir(parents=True)
    sidecar = binding.output_dir / "page.json"
    sidecar.write_text('{"kind":"note"}')
    unrelated = root / "settings.json"
    unrelated.write_text('{"kind":"image"}')
    with index.Index.open(root / "index.db") as idx:
        for key, path in (("other", unrelated), ("capture", sidecar)):
            idx.upsert_yoink({"video_id": key, "slug": key, "platform": "web",
                              "yoinked_at": "2026-01-01", "corpus_path": "",
                              "sidecar_path": str(path)})
        for repair in (False, True):
            if repair:
                with idx.write_transaction() as conn:
                    conn.execute("UPDATE yoinks SET source_type=NULL")
                assert provenance.backfill_source_types(idx)["updated"] == 2
            assert idx.get_yoink("other")["source_type"] == "page"
            assert idx.get_yoink("capture")["source_type"] == ("page" if standalone else "note")


def test_normal_profile_uses_configured_and_legacy_library_locations(tmp_path, monkeypatch):
    import _platform

    data = tmp_path / "profile"
    data.mkdir()
    desktop = tmp_path / "desktop"
    selected = tmp_path / "selected"
    custom = tmp_path / "custom"
    (data / "settings.json").write_text(json.dumps({"output_dir": str(selected)}), encoding="utf-8")
    # Supply every path explicitly. No production profile or desktop is consulted.
    monkeypatch.setattr(_platform, "user_data_dir", lambda: data)
    monkeypatch.setattr(_platform, "desktop_dir", lambda: desktop)
    monkeypatch.setenv("UOINK_OUTPUT_DIR", str(custom))
    monkeypatch.setattr(isolation, "current_binding", lambda: None)
    roots = provenance.index_sidecar_roots(data / "index.db")
    for folder in (selected, custom, desktop / "Uoink", desktop / "Yoink", data / "output", data / "Podcasts"):
        folder.mkdir(parents=True)
        file = folder / "old.json"
        file.write_text('{"kind":"note"}', encoding="utf-8")
        assert provenance.derive_source_type(sidecar_path=file, sidecar_roots=roots) == "note"
    assert not provenance.index_sidecar_roots(tmp_path / "copy.db")
    assert provenance.derive_source_type(sidecar_path=data / "settings.json", sidecar_roots=roots) == "video"


def test_opening_a_copy_cannot_permanently_misclassify_an_unidentified_legacy_row(tmp_path, monkeypatch):
    active = isolation.IsolationBinding(tmp_path / "attached", 18173)
    other = isolation.IsolationBinding(tmp_path / "separate", 18173)
    active.output_dir.mkdir(parents=True)
    file = active.output_dir / "old.json"
    file.write_text('{"kind":"note"}', encoding="utf-8")
    database = active.profile / "index.db"
    monkeypatch.setattr(isolation, "current_binding", lambda: active)
    with index.Index.open(database) as idx:
        idx.upsert_yoink({"video_id": "old", "slug": "old", "yoinked_at": "2026-01-01",
                          "sidecar_path": str(file), "corpus_path": ""})
        with idx.write_transaction() as conn:
            conn.execute("UPDATE yoinks SET source_type=NULL, platform=NULL, metadata_json=NULL")
    monkeypatch.setattr(isolation, "current_binding", lambda: other)
    with index.Index.open(database) as idx:
        assert idx.get_yoink("old")["source_type"] is None
    monkeypatch.setattr(isolation, "current_binding", lambda: active)
    with index.Index.open(database) as idx:
        assert idx.get_yoink("old")["source_type"] == "note"


def _cache(root, model="base", *, legacy=False):
    repo = runner._model_repo_root(root, model, legacy=legacy)
    snapshot = repo / "snapshots" / ("a" * 40)
    snapshot.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text(snapshot.name, encoding="ascii")
    for name in runner._ASR_CACHE_FILES:
        (snapshot / name).write_bytes(b"placeholder")
    return repo, snapshot


@pytest.mark.parametrize("model", ["../base", "unknown", "C:base", None])
def test_invalid_model_id_cannot_select_a_populated_base_cache(tmp_path, model, monkeypatch):
    monkeypatch.setattr(runner, "_bundled_snapshot", lambda _: None)
    _cache(tmp_path)
    assert not runner.is_model_downloaded(tmp_path, model)
    assert runner._read_model_snapshot(tmp_path, model) is None
    with pytest.raises(ValueError):
        runner._model_cache_root(tmp_path, model)
    with pytest.raises(ValueError):
        runner._prepare_model_snapshot(tmp_path, model, consent_given=False)


def test_invalid_model_is_refused_before_worker_dispatch(tmp_path, monkeypatch):
    audio = tmp_path / "placeholder.wav"
    audio.touch()
    dispatch = Mock()
    monkeypatch.setattr(runner, "_asr_offload_active", lambda: True)
    monkeypatch.setattr(runner.asr_worker, "call", dispatch)
    with pytest.raises(ValueError):
        runner.transcribe_audio(audio, data_root=tmp_path, model_size="../base")
    dispatch.assert_not_called()


@pytest.mark.parametrize("name", ["refs/main", "model.bin", "config.json", "tokenizer.json"])
def test_cache_rejects_hardlinked_refs_and_assets(tmp_path, name):
    repo, snapshot = _cache(tmp_path)
    os.link((repo if name == "refs/main" else snapshot) / name, tmp_path / "alias")
    assert runner._read_model_snapshot(tmp_path, "base") is None


def test_snapshot_redirects_are_limited_to_repository_blobs(tmp_path, monkeypatch):
    repo, snapshot = _cache(tmp_path)
    other = repo / "refs" / "main"
    blob = repo / "blobs" / "tokenizer"
    blob.parent.mkdir()
    blob.write_bytes(b"local blob")
    resolve = Path.resolve

    def redirected(path, *args, **kwargs):
        if path == snapshot / "tokenizer.json":
            return target
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", redirected)
    target = blob
    assert runner._read_model_snapshot(tmp_path, "base") == snapshot
    target = other
    assert runner._read_model_snapshot(tmp_path, "base") is None


def test_legacy_cache_is_for_turbo_only(tmp_path):
    _, snapshot = _cache(tmp_path, "large-v3-turbo", legacy=True)
    assert runner._cached_model_snapshot(tmp_path, "large-v3-turbo") == snapshot
    with pytest.raises(ValueError):
        runner._model_repo_root(tmp_path, "base", legacy=True)


def test_configured_root_may_be_linked_but_children_must_stay_local(tmp_path, monkeypatch):
    data = tmp_path / "data"
    _, snapshot = _cache(data)
    root = tmp_path / "selected"
    _link_directory(root, data)
    assert runner._read_model_snapshot(root, "base") == snapshot.resolve()
    other = tmp_path / "other"
    other.mkdir()
    _link_directory(other / "whisper_models", data / "whisper_models")
    assert runner._read_model_snapshot(other, "base") is None

    saved = data / "saved.json"
    saved.write_text('{"kind":"note"}')
    for path in (saved, root / saved.name):
        assert provenance.derive_source_type(sidecar_path=path, sidecar_roots=(root,)) == "note"
    _link_directory(root / "Images", other)
    (other / "x.json").write_text('{"kind":"note"}')
    assert provenance.derive_source_type(
        sidecar_path=root / "Images" / "x.json", sidecar_roots=(root,)) == "video"
    with pytest.raises(OSError):
        images.persist_image(Mock(), images.build_image(PNG), PNG, data_root=root)
    assert sorted(p.name for p in other.iterdir()) == ["whisper_models", "x.json"]

    binding = isolation.IsolationBinding(tmp_path, 18173)
    monkeypatch.setattr(isolation, "current_binding", lambda: binding)
    _link_directory(tmp_path / "Podcasts", data)
    roots = provenance.index_sidecar_roots(tmp_path / "index.db")
    assert provenance.derive_source_type(
        sidecar_path=tmp_path / "Podcasts" / saved.name, sidecar_roots=roots) == "video"


def test_real_hub_link(tmp_path):
    repo, snapshot = _cache(tmp_path)
    asset = snapshot / "config.json"
    blob = repo / "blobs" / "config"
    blob.parent.mkdir()
    asset.rename(blob)
    try:
        asset.symlink_to(Path("..") / ".." / "blobs" / "config")
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        pytest.skip(f"Symlinks unavailable: {exc}")
    assert runner._read_model_snapshot(tmp_path, "base") == snapshot.resolve()
    asset.unlink()
    asset.symlink_to(repo / "refs" / "main")
    assert runner._read_model_snapshot(tmp_path, "base") is None


def test_hub_link_text_is_checked_before_resolution(tmp_path, monkeypatch):
    repo, snapshot = _cache(tmp_path)
    asset = snapshot / "config.json"
    blob = repo / "blobs" / "config"
    blob.parent.mkdir()
    blob.write_bytes(b"asset")
    original = Path.resolve

    def resolve(path, *args, **kwargs):
        if path == asset:
            pytest.fail("Do not follow a mutable snapshot link to validate the target")
        return original(path, *args, **kwargs)

    is_link, readlink = Path.is_symlink, Path.readlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == asset or is_link(path))
    monkeypatch.setattr(Path, "readlink", lambda path: target if path == asset else readlink(path))
    monkeypatch.setattr(Path, "resolve", resolve)
    targets = [Path("../../blobs/config"), blob]
    if os.name == "nt":
        targets.append(Path("\\\\?\\" + str(blob)))
    for target in targets:
        assert runner._read_model_snapshot(tmp_path, "base") == snapshot
    target = repo / "refs" / "main"
    assert runner._read_model_snapshot(tmp_path, "base") is None
