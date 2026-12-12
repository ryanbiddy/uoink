"""Filesystem and playlist boundaries of authenticated dashboard requests."""
import io
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest

import server


@pytest.fixture
def helper(tmp_path, monkeypatch):
    root = tmp_path / "Library"
    root.mkdir()
    fallback = tmp_path / "Previous library"
    fallback.mkdir()
    monkeypatch.setattr(server, "DESKTOP_ROOT", root)
    monkeypatch.setattr(server, "_allowed_roots", lambda: {root, fallback})
    monkeypatch.setattr(server, "SESSIONS_ROOT", root / "_sessions")
    h = server.Handler.__new__(server.Handler)
    h._send_json = Mock(side_effect=lambda status, data: (status, data))
    h.send_response = Mock()
    h.send_header = Mock()
    h.end_headers = Mock()
    h._cors_origin = lambda: None
    h._send_cors = Mock()
    h.wfile = io.BytesIO()
    return SimpleNamespace(root=root, fallback=fallback, handler=h)


def _get_file(helper, file):
    h = helper.handler
    h.path = "/file?" + urlencode({"path": str(file)})
    return h._handle_file()


@pytest.mark.parametrize("active", [True, False])
def test_served_image_uses_the_same_bounded_read_for_type_and_body(helper, monkeypatch, active):
    image = (helper.root if active else helper.fallback) / "cover.png"
    contents = b"\x89PNG\r\n\x1a\ncover"
    image.write_bytes(contents)
    # No second filename lookup after validating the bytes.
    original = server.read_checked_bytes
    checked = Mock(wraps=original)
    monkeypatch.setattr(server, "read_checked_bytes", checked)
    _get_file(helper, image)
    checked.assert_called_once_with(image.parent, image, limit=server.MAX_SERVED_FILE_BYTES)
    helper.handler.send_response.assert_called_once_with(200)
    helper.handler.send_header.assert_any_call("Content-Type", "image/png")
    helper.handler.send_header.assert_any_call("X-Content-Type-Options", "nosniff")
    assert helper.handler.wfile.getvalue() == contents


def test_saved_image_works_through_a_redirected_desktop_but_not_a_link_in_the_library(tmp_path, monkeypatch):
    desktop = tmp_path / "mapped"
    physical = tmp_path / "real"
    folder = physical / "Uoink"
    folder.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    for link, target in ((desktop, physical), (folder / "moved", outside)):
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
    configured = desktop / "Uoink"
    monkeypatch.setattr(server, "_get_desktop_dir", lambda: desktop)
    monkeypatch.setattr(server, "DESKTOP_ROOT", configured)
    monkeypatch.setattr(server, "_LOCALAPPDATA_OUTPUT", tmp_path / "previous")
    monkeypatch.setattr(server._install_isolation, "current_binding", lambda: None)
    data = b"\x89PNG\r\n\x1a\ncover"
    (folder / "shot.png").write_bytes(data)
    (outside / "shot.png").write_bytes(data)
    for base in (configured, folder):
        assert server._read_served_image(str(base / "shot.png")) == (data, "image/png", 200, None)
        assert server._read_served_image(str(base / "moved" / "shot.png"))[2] == 403


def test_image_rejects_a_second_link_and_oversize_content(helper, tmp_path, monkeypatch):
    file = helper.root / "cover.jpg"
    file.write_bytes(b"\xff\xd8\xffphoto")
    copy = tmp_path / "outside.jpg"
    copy.hardlink_to(file)
    _get_file(helper, file)
    helper.handler.send_response.assert_not_called()
    status, body = helper.handler._send_json.call_args.args
    assert status in (403, 404) and not body["ok"]
    assert helper.handler.wfile.getvalue() == b""
    copy.unlink()
    monkeypatch.setattr(server, "MAX_SERVED_FILE_BYTES", 4)
    assert _get_file(helper, file)[0] == 400
    file.write_bytes(b"bad")
    assert _get_file(helper, file)[0] == 415
    file.unlink()
    assert _get_file(helper, file)[0] == 404


@pytest.mark.parametrize("route", ["image", "open", "import"])
def test_outside_request_rejected_without_resolving_its_target(helper, monkeypatch, route):
    target = helper.root.parent / "Library-copy" / "file.png"
    original = Path.resolve
    seen = []

    def resolve(path, *args, **kwargs):
        if path == target:
            seen.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(server._platform, "open_in_os", Mock(side_effect=AssertionError))
    if route == "image":
        assert _get_file(helper, target)[0] == 403
    elif route == "open":
        helper.handler.path = "/open-folder?" + urlencode({"path": str(target)})
        assert helper.handler._handle_open_folder()[0] == 400
    else:
        assert server.import_corpus_data(target)["ok"] is False
    assert seen == []


def test_import_rejects_duplicate_link_without_opening_index(helper, monkeypatch, tmp_path):
    export = helper.root / "_exports" / "nested" / "backup.json"
    export.parent.mkdir(parents=True)
    export.write_text("{}", encoding="utf-8")
    (tmp_path / "original.json").hardlink_to(export)
    get_index = Mock()
    get_index.return_value.import_payload.return_value = {}
    monkeypatch.setattr(server, "_get_index", get_index)
    assert not server.import_corpus_data(export)["ok"]
    get_index.assert_not_called()


def test_only_library_directories_open_and_parent_parts_are_refused(helper, monkeypatch):
    viewer = Mock()
    monkeypatch.setattr(server._platform, "open_in_os", viewer)
    folder = helper.root / "Notes and articles"
    folder.mkdir()
    for path, status in [(helper.root, 200), (folder, 200), (folder / "missing", 404),
                         (folder / "..", 400), (helper.fallback, 400)]:
        helper.handler.path = "/open-folder?" + urlencode({"path": str(path)})
        helper.handler._handle_open_folder()
        assert helper.handler._send_json.call_args.args[0] == status
    assert [call.args[0] for call in viewer.call_args_list] == [helper.root, folder]


def test_session_does_not_open_a_file_instead_of_a_folder(helper, monkeypatch):
    viewer = Mock()
    monkeypatch.setattr(server._platform, "open_in_os", viewer)
    server.SESSIONS_ROOT.mkdir()
    bad = server.SESSIONS_ROOT / "reading"
    bad.write_bytes(b"file")
    helper.handler._handle_session_open({"session_id": "reading"})
    assert helper.handler._send_json.call_args.args[0] == 404
    viewer.assert_not_called()
    bad.unlink()
    bad.mkdir()
    helper.handler._handle_session_open({"session_id": "reading"})
    assert helper.handler._send_json.call_args.args[0] == 200
    viewer.assert_called_once_with(bad)


def test_native_opener_rejects_non_library_file_types_and_relative_paths(helper, monkeypatch):
    launch = Mock()
    monkeypatch.setattr(os, "startfile", launch, raising=False)
    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.chdir(helper.root)
    file = helper.root / "saved.md"
    file.write_text("saved", encoding="utf-8")
    other = helper.root / "other.txt"
    other.write_bytes(b"")
    for path in (other, Path(file.name), file.parent / ".." / helper.root.name / file.name):
        with pytest.raises((ValueError, OSError)):
            server._platform.open_in_os(path)
    launch.assert_not_called()
    server._platform.open_in_os(helper.root)
    server._platform.open_in_os(file)
    assert launch.call_count == 2


@pytest.mark.parametrize("choice", ["relative", "parent", "control", "other_user"])
def test_folder_settings_refuse_ambiguous_inputs_before_disk_or_picker(helper, monkeypatch, choice):
    monkeypatch.chdir(helper.root)
    target = {"relative": "relative", "parent": str(helper.root / ".." / "Library"),
              "control": str(helper.root / "bad\nname"), "other_user": "~other/Notes"}[choice]
    monkeypatch.setattr(server, "_read_settings", lambda: {})
    picker = Mock(return_value=None)
    monkeypatch.setattr(server, "_pick_output_folder", picker)
    from helper import mac_ui
    monkeypatch.setattr(mac_ui, "pick_folder", picker)
    create = Mock()
    write_probe = Mock(return_value=True)
    monkeypatch.setattr(Path, "mkdir", create)
    monkeypatch.setattr(server, "_is_writable_dir", write_probe)
    assert server._validate_output_dir_value(target)[1]
    assert server._validate_mirror_destination_path(target)[1]
    assert helper.handler._handle_settings_output_folder_pick({"initial_dir": target})[0] == 400
    create.assert_not_called()
    write_probe.assert_not_called()
    picker.assert_not_called()


def test_obsidian_and_mirror_reject_ambiguous_destination_before_access(helper, monkeypatch):
    invalid = str(helper.root / ".." / "Library")
    monkeypatch.setattr(server, "_read_settings", lambda: {})
    write = Mock()
    monkeypatch.setattr(server, "_write_settings", write)
    probe = Mock(return_value=True)
    monkeypatch.setattr(server, "_is_writable_dir", probe)
    helper.handler._settings_post_apply({"obsidian_vault_path": invalid}, boolean_fields=(),
                                        relay_url=None, defer_stop=False)
    assert helper.handler._send_json.call_args.args[0] == 400
    write.assert_not_called()
    probe.assert_not_called()
    assert server._destinations_differ(invalid, str(helper.root))


@pytest.mark.skipif(os.name != "nt", reason="Windows path syntax")
@pytest.mark.parametrize("name", ["my.txt:alternate", "NUL", "subdir.", "subdir ", "bad*name"])
def test_windows_directory_checks_precede_creation(helper, monkeypatch, name):
    create = Mock()
    monkeypatch.setattr(Path, "mkdir", create)
    monkeypatch.setattr(server, "_is_writable_dir", lambda _: True)
    target, error = server._validate_output_dir_value(str(helper.root / name))
    assert target is None and error
    create.assert_not_called()


def test_chosen_absolute_unicode_folder_and_current_home_still_work(helper, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(helper.root))
    monkeypatch.setenv("HOME", str(helper.root))
    folder = helper.root / "Café 研究"
    assert server._validate_output_dir_value("~/Café 研究") == (folder.resolve(), None)
    assert folder.is_dir()
    assert server._validate_mirror_destination_path(str(folder)) == (str(folder.resolve()), None)


def test_import_playlist_dispatch_validates_the_canonical_youtube_url(monkeypatch):
    monkeypatch.setattr(server._platform, "media_capability", lambda: {"available": True})
    checked = Mock(side_effect=lambda url: url)
    monkeypatch.setattr(server.source_subscriptions, "check_public_http_url", checked)
    child = Mock(return_value=SimpleNamespace(stdout='{"entries": []}'))
    monkeypatch.setattr(server, "_run_subprocess", child)
    url = "https://www.youtube.com/playlist?list=PL_0123456789-ABC"
    for invalid in ("uoink-saves:stage", "https://example.test/playlist?list=PL_0123456789-ABC",
                    url + "\n", url + "&extra=1", url + "/item", url + " "):
        with pytest.raises(server.list_imports.ImportListError):
            server._list_import_ytdlp(invalid, 2, 4)
    checked.assert_not_called()
    child.assert_not_called()
    assert server._list_import_ytdlp(url, 2, 4) == {"entries": []}
    checked.assert_called_once_with(url)
    assert child.call_args.args[0] == [
        *server.YTDLP_CMD, "--dump-single-json", "--flat-playlist", "--playlist-items",
        "2:4", "--", url,
    ]


def test_picker_recovers_from_an_invalid_stored_setting(helper, monkeypatch):
    monkeypatch.setattr(server, "_read_settings", lambda: {"output_dir": "relative"})
    monkeypatch.setattr(server, "_public_settings", lambda _: {})
    from helper import mac_ui
    picker = Mock(return_value=None)
    mac_picker = Mock(return_value={"ok": False})
    monkeypatch.setattr(server, "_pick_output_folder", picker)
    monkeypatch.setattr(mac_ui, "pick_folder", mac_picker)
    assert helper.handler._handle_settings_output_folder_pick({})[0] == 200
    used = mac_picker if server.sys.platform == "darwin" else picker
    used.assert_called_once_with(helper.root)


def test_invalid_mirror_preview_never_reaches_the_filesystem(helper, monkeypatch):
    preview = Mock(return_value={"ok": True})
    monkeypatch.setattr(server._platform, "library_mirror_capability", lambda: {"available": True})
    monkeypatch.setattr(server, "_library_mirror", lambda **kw: SimpleNamespace(preview=preview))
    monkeypatch.setattr(server, "_remember_mirror_preview", Mock())
    code, result = helper.handler._library_mirror_preview({"destination": "relative"})
    assert code == 400 and not result["ok"]
    preview.assert_not_called()


@pytest.mark.parametrize("field, value", [("slug", "extra/level"), ("slug", "bad name"),
                                          ("subfolder", "sub/folder"), ("subfolder", ".")])
def test_note_paths_only_use_generated_names_and_one_folder(helper, field, value):
    import notes
    note = notes.build_note("My first idea")
    if field == "slug":
        note["slug"] = value
    kwargs = {"subfolder": value} if field == "subfolder" else {}
    idx = Mock()
    assert notes.persist_note(idx, note, data_root=helper.root, **kwargs) is None
    idx.upsert_yoink.assert_not_called()
    assert not list(helper.root.iterdir())


@pytest.mark.parametrize("stray", ["My notes", ".stfolder", "Préférences", "bad_content"])
def test_stray_folders_do_not_block_session_start_or_listing(helper, stray):
    folder = server.SESSIONS_ROOT / stray
    folder.mkdir(parents=True)
    if stray == "bad_content":
        (folder / "session.json").write_bytes(b"\xff")
    assert server._all_sessions() == []
    helper.handler._handle_session_start({"name": "Research"})
    status, data = helper.handler._send_json.call_args.args
    assert status == 200
    session = server._active_session()
    assert session["slug"] == data["session_id"]
    assert server._all_sessions() == [session]


def test_long_session_names_stay_addressable_even_after_a_name_collision(helper, monkeypatch):
    monkeypatch.setattr(server, "_active_session", lambda: None)
    title = "a" * 80
    for _ in range(2):
        helper.handler._handle_session_start({"name": title})
        status, data = helper.handler._send_json.call_args.args
        assert status == 200
        session_id = data["session_id"]
        assert server._is_valid_session_id(session_id)
        assert server._read_session(session_id)["name"] == title
    assert len(list(server.SESSIONS_ROOT.iterdir())) == 2
    for name in ("nested/session", "name\n", "a/b/../c"):
        with pytest.raises(ValueError):
            server._session_folder(name)


@pytest.mark.parametrize("kind", ["relative", "parent", "wrong_type", "option"])
def test_screenshot_output_uses_an_absolute_frame_pattern(helper, kind):
    pattern = {"relative": Path("shot_%04d.jpg"),
               "parent": helper.root / ".." / "shot_%04d.jpg",
               "wrong_type": helper.root / "shot_%04d.txt",
               "option": Path("-invalid")}[kind]
    with pytest.raises(ValueError):
        server._screenshot_ffmpeg_command(helper.root / "video.mkv", 10, pattern)
    valid = helper.root / "chunk_001_shot_%04d.jpg"
    assert server._screenshot_ffmpeg_command(helper.root / "video.mkv", 10, valid)[-1] == str(valid)


def test_library_reads_reject_ambiguous_names_before_open(helper):
    from uoink_core import storage

    with pytest.raises(storage.LibraryPathError):
        with storage.open_regular(helper.root, helper.root / "bad\tname.md"):
            pytest.fail("opened a control character in a library name")


def test_atomic_publication_rejects_ambiguous_names_before_open(helper, monkeypatch):
    from uoink_core import storage

    target = helper.root / "invalid\nname.md"
    # No temporary file should be created even on systems which allow newlines.
    create = Mock(side_effect=AssertionError("attempted to create a temporary file"))
    monkeypatch.setattr(os, "open", create)
    with pytest.raises(storage.LibraryPathError):
        storage._atomic_write_text(target, "test", root=helper.root)
    create.assert_not_called()


def test_session_metadata_must_match_the_directory_before_it_can_supply_a_media_path(helper):
    session = {"slug": "original", "name": "Group", "status": "open", "videos": []}
    server._write_session("copy", session)
    assert server._read_session("copy") is None
    server._write_session("original", session)
    assert server._read_session("original") == session


def test_font_handler_serves_only_the_bundled_regular_file(helper, monkeypatch):
    folder = helper.root / "fonts"
    folder.mkdir()
    font = folder / "inter.woff"
    font.write_bytes(b"font")
    monkeypatch.setattr(server, "BRAND_FONTS_DIR", folder)
    linked = helper.root / "other"
    linked.hardlink_to(font)
    handler = helper.handler
    assert handler._handle_brand_font("/brand/fonts/inter.woff")[0] == 404
    assert handler.wfile.getvalue() == b""
    linked.unlink()
    handler._handle_brand_font("/brand/fonts/inter.woff")
    assert handler.wfile.getvalue() == b"font"
    assert handler._handle_brand_font("/brand/fonts/../inter.woff")[0] == 404


def test_notice_uses_only_the_bundled_filename(helper):
    helper.handler._send_file = Mock(return_value="served")
    name = "Gemma-Terms-of-Use.txt"
    assert helper.handler._handle_search_notice(name) == "served"
    helper.handler._send_file.assert_called_once_with(server.HERE / "third-party-notices" / name,
                                                     "text/plain; charset=utf-8")
    for other in (name.lower(), "../" + name, "missing.txt"):
        assert helper.handler._handle_search_notice(other)[0] == 404
    helper.handler._send_file.assert_called_once()
