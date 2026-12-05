"""Menu action with a disposable app and a fake Terminal environment."""
import os
from pathlib import Path
import shlex
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

import uoink_connect
from helper.mac_menubar import install_cli_link


@pytest.fixture
def layout(tmp_path, monkeypatch):
    home = tmp_path / "Fixture's Home"
    command = home / "My Apps/Uoink.app/Contents/Helpers/uoink"
    command.parent.mkdir(parents=True)
    command.touch(mode=0o755)
    folder = home / "terminal-commands"
    folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setattr(uoink_connect, "SYSTEM_COMMAND_FOLDERS", ())
    # Simulate POSIX permissions and link creation even on a Windows test host.
    stat = Path.stat

    def posix_stat(path, *args, **kwargs):
        raw = stat(path, *args, **kwargs)
        fields = list(raw)
        fields[0] &= ~0o002
        return os.stat_result(fields)

    monkeypatch.setattr(Path, "stat", posix_stat)
    symlink = Mock()
    monkeypatch.setattr(Path, "symlink_to", symlink)
    return command, folder, symlink


def mark_world_writable(monkeypatch, folder):
    original_stat = Path.stat

    def stat(path, *args, **kwargs):
        fields = list(original_stat(path, *args, **kwargs))
        if path == folder:
            fields[0] |= 0o002
        return os.stat_result(fields)

    monkeypatch.setattr(Path, "stat", stat)


def test_install_in_existing_path(layout, monkeypatch):
    command, folder, symlink = layout
    denied = folder.parent / "denied"
    denied.mkdir()
    monkeypatch.setattr(os, "access", lambda path, mode: path != denied)
    path = os.pathsep.join(map(str, ["", ".", "relative", denied, folder / "missing", folder]))
    calls = []
    monkeypatch.setattr(Path, "symlink_to", lambda link, target: calls.append((link, target)))
    message, fallback = install_cli_link(command, path)
    assert calls == [(folder / "uoink", command)]
    assert f"Installed {folder / 'uoink'}" in message
    assert "uoink status" in message and fallback == ""


def test_menu_installs_in_existing_user_bin_with_a_gui_path(layout, monkeypatch):
    from helper import mac_menubar
    import _platform

    command, protected, symlink = layout
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(os, "access", lambda path, mode: path != protected)
    monkeypatch.setattr(_platform, "mac_bundle_contents", lambda: command.parents[1])
    local = Path.home() / ".local/bin"
    appkit = Mock()
    alert = appkit.NSAlert.alloc.return_value.init.return_value
    mac_menubar.show_install_command(appkit)
    symlink.assert_not_called()
    assert not local.exists()
    local.mkdir(parents=True)
    mac_menubar.show_install_command(appkit)
    symlink.assert_called_once_with(command)
    assert f"Installed {local / 'uoink'}" in alert.setInformativeText_.call_args.args[0]


def test_install_checks_user_bin_before_writing_to_path(layout, monkeypatch):
    command, writable, symlink = layout
    monkeypatch.setattr(sys, "platform", "darwin")
    occupied = Path.home() / "bin/uoink"
    occupied.parent.mkdir()
    occupied.write_text("another install")
    # A folder excluded from executable discovery still counts as a name conflict.
    mark_world_writable(monkeypatch, occupied.parent)
    message, fallback = install_cli_link(command, str(writable))
    symlink.assert_not_called()
    assert str(occupied) in message and shlex.split(fallback)[0] == str(command)
    assert occupied.read_text() == "another install"


def test_user_command_shadows_existing_system_link(layout, monkeypatch):
    command, terminal, symlink = layout
    monkeypatch.setattr(sys, "platform", "darwin")
    system = Path.home() / "opt/homebrew/bin"
    local = Path.home() / ".local/bin"
    monkeypatch.setattr(uoink_connect, "SYSTEM_COMMAND_FOLDERS", (system,))
    for directory in (system, local):
        directory.mkdir(parents=True)
    (system / "uoink").hardlink_to(command)
    occupied = local / "uoink"
    occupied.write_text("another install")
    occupied.chmod(0o755)
    assert uoink_connect.command_folders(str(terminal)) == [terminal, local, system]
    message, fallback = install_cli_link(command, str(terminal))
    assert f"already an entry at {occupied}" in message
    assert shlex.split(fallback) == [str(command), "connect", "--list"]
    symlink.assert_not_called()


def test_install_checks_command_folder_that_is_cwd(layout, monkeypatch):
    command, terminal, symlink = layout
    monkeypatch.setattr(sys, "platform", "darwin")
    occupied = Path.home() / "bin/uoink"
    occupied.parent.mkdir()
    occupied.touch()
    monkeypatch.chdir(occupied.parent)
    assert occupied.parent not in uoink_connect.command_folders(str(terminal))
    message, fallback = install_cli_link(command, str(terminal))
    assert f"already an entry at {occupied}" in message
    assert shlex.split(fallback) == [str(command), "connect", "--list"]
    symlink.assert_not_called()


@pytest.mark.parametrize("kind", ["other", "same", "broken"])
def test_occupied_name_anywhere_in_path(layout, monkeypatch, kind):
    command, folder, symlink = layout
    existing = folder.parent / "other-bin"
    existing.mkdir()
    link = existing / "uoink"
    link.write_text("existing")

    def samefile(self, target):
        if kind == "broken":
            raise FileNotFoundError
        return kind == "same" and self == link and target == command

    monkeypatch.setattr(Path, "samefile", samefile)
    message, fallback = install_cli_link(command, os.pathsep.join(map(str, (folder, existing))))
    assert ("already available" in message) == (kind == "same")
    assert str(link) in message and link.read_text() == "existing"
    if kind == "same":
        assert "uoink status" in message and fallback == ""
    else:
        assert shlex.split(fallback) == [str(command), "connect", "--list"]
    symlink.assert_not_called()


@pytest.mark.parametrize("failure", [PermissionError, FileExistsError])
def test_write_failure_returns_quoted_command(layout, failure):
    command, folder, symlink = layout
    symlink.side_effect = failure
    message, fallback = install_cli_link(command, os.environ["PATH"])
    symlink.assert_called_once_with(command)
    assert "Installed" not in message
    assert shlex.split(fallback) == [str(command), "connect", "--list"]


def test_no_path_and_missing_launcher(layout, monkeypatch):
    command, folder, symlink = layout
    monkeypatch.setattr(sys, "platform", "darwin")
    message, fallback = install_cli_link(command, "")
    assert "PATH" in message and shlex.split(fallback)[0] == str(command)
    message, fallback = install_cli_link(command.with_name("missing"), str(folder))
    assert "Reinstall" in message and not fallback
    symlink.assert_not_called()

    user_bin = Path.home() / "bin"
    user_bin.mkdir()
    message, fallback = install_cli_link(command, "")
    symlink.assert_called_once_with(command)
    assert f"Installed {user_bin / 'uoink'}" in message and fallback == ""
    assert "add its folder to Terminal's PATH in ~/.zshrc" in message
    export = next(line for line in message.splitlines() if line.startswith("export PATH="))
    assert shlex.split(export) == ["export", f"PATH={user_bin}:$PATH"]


@pytest.mark.parametrize("unsafe", ["folder", "resolved"])
def test_command_search_skips_world_writable_fallbacks(layout, monkeypatch, unsafe):
    _, terminal, _ = layout
    monkeypatch.setattr(sys, "platform", "darwin")
    user_bin = Path.home() / "bin"
    target = Path.home() / "shared"
    user_bin.mkdir()
    target.mkdir()
    original_resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda path: target if path == user_bin else original_resolve(path))
    mark_world_writable(monkeypatch, user_bin if unsafe == "folder" else target)
    assert uoink_connect.command_folders(str(terminal)) == [terminal]
    assert uoink_connect.command_folders(str(user_bin)) == [user_bin]


def test_missing_home_uses_only_path(layout, monkeypatch):
    _, terminal, _ = layout
    monkeypatch.setattr(sys, "platform", "darwin")
    system = terminal.parent / "system"
    system.mkdir()
    monkeypatch.setattr(uoink_connect, "SYSTEM_COMMAND_FOLDERS", (system,))
    monkeypatch.setattr(Path, "home", Mock(side_effect=RuntimeError("no home")))
    assert uoink_connect.command_folders(str(terminal)) == [terminal]


def test_deleted_cwd_keeps_absolute_commands(layout, monkeypatch):
    _, terminal, _ = layout
    launcher = terminal / "example.exe"
    launcher.touch(mode=0o755)
    monkeypatch.setattr(uoink_connect.shutil, "which", lambda path: path)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "cwd", Mock(side_effect=FileNotFoundError("deleted cwd")))
        folders = uoink_connect.command_folders(str(terminal))
        found = uoink_connect._path_executable(launcher.name)
    assert folders == [terminal]
    assert found == str(launcher)


def test_install_prefers_terminal_then_system_then_home(layout, monkeypatch):
    command, terminal, _ = layout
    monkeypatch.setattr(sys, "platform", "darwin")
    home = Path.home()
    system = (home / "opt/homebrew/bin", home / "usr/local/bin")
    preference = [terminal, *system, home / ".local/bin", home / "bin"]
    monkeypatch.setattr(uoink_connect, "SYSTEM_COMMAND_FOLDERS", system)
    for folder in preference[1:]:
        folder.mkdir(parents=True)
    denied = set()
    monkeypatch.setattr(os, "access", lambda path, mode: path not in denied)
    installed = []
    monkeypatch.setattr(Path, "symlink_to", lambda link, target: installed.append(link))
    for expected in preference:
        message, fallback = install_cli_link(command, str(terminal))
        assert installed[-1] == expected / "uoink" and fallback == ""
        # Only the given PATH and /usr/local/bin are sure to be on Terminal's PATH.
        assert ("export PATH=" in message) == (expected in (system[0], *preference[-2:]))
        denied.add(expected)


def test_translocated_app_does_not_install_a_temporary_link(layout):
    command, folder, symlink = layout
    temporary = folder.parent / "AppTranslocation/Uoink.app/Contents/Helpers/uoink"
    temporary.parent.mkdir(parents=True)
    temporary.touch(mode=0o755)
    message, fallback = install_cli_link(temporary, str(folder))
    assert "Move Uoink to Applications" in message
    assert shlex.split(fallback)[0] == str(temporary)
    symlink.assert_not_called()


def test_no_writes_inside_bundle(layout):
    command, folder, symlink = layout
    embedded = command.parents[1] / "Resources/bin"
    embedded.mkdir(parents=True)
    message, fallback = install_cli_link(command, str(embedded))
    assert "PATH" in message and shlex.split(fallback)[0] == str(command)
    symlink.assert_not_called()


def test_skip_world_writable_path(layout, monkeypatch):
    command, folder, symlink = layout
    mark_world_writable(monkeypatch, folder)
    message, fallback = install_cli_link(command, str(folder))
    assert "PATH" in message and shlex.split(fallback) == [str(command), "connect", "--list"]
    symlink.assert_not_called()


def test_read_only_volume(layout, monkeypatch):
    command, folder, symlink = layout
    # Model the mounted location on hosts without /Volumes or statvfs.
    is_relative_to = Path.is_relative_to
    monkeypatch.setattr(Path, "is_relative_to", lambda p, root:
                        (p == command) if root == "/Volumes" else is_relative_to(p, root))
    monkeypatch.setattr(os, "ST_RDONLY", 1, raising=False)
    volume = Mock(return_value=SimpleNamespace(f_flag=1))
    monkeypatch.setattr(os, "statvfs", volume, raising=False)
    message, fallback = install_cli_link(command, str(folder))
    volume.assert_called_once_with(command)
    assert "Move Uoink" in message and shlex.split(fallback) == [str(command), "connect", "--list"]
    symlink.assert_not_called()


def test_bundle_reached_via_alias(layout, monkeypatch):
    command, folder, symlink = layout
    embedded = command.parents[1] / "Resources/bin"
    embedded.mkdir(parents=True)
    original = Path.resolve
    alias = command.parents[3]
    physical = alias.with_name("Physical apps")

    def resolve(path, *args, **kwargs):
        if path.is_relative_to(alias):
            return physical / path.relative_to(alias)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    message, fallback = install_cli_link(command, str(embedded))
    assert "PATH" in message and shlex.split(fallback)[-2:] == ["connect", "--list"]
    symlink.assert_not_called()


@pytest.mark.parametrize("component", ["launcher", "Helpers"])
def test_linked_bundle_component_is_refused(layout, monkeypatch, component):
    command, folder, symlink = layout
    linked = command if component == "launcher" else command.parent
    monkeypatch.setattr(Path, "is_symlink", lambda p: p == linked)
    message, command_to_copy = install_cli_link(command, str(folder))
    assert "Reinstall" in message and command_to_copy == ""
    symlink.assert_not_called()


def test_shallow_launcher(layout, monkeypatch):
    _, folder, symlink = layout
    launcher = Path("uoink")
    monkeypatch.setattr(Path, "is_file", lambda path: True)
    monkeypatch.setattr(os, "access", lambda path, mode: True)
    message, command_to_copy = install_cli_link(launcher, str(folder))
    assert "Reinstall" in message and command_to_copy == ""
    symlink.assert_not_called()


def test_alert_activates_before_modal_and_copies_only_on_request(monkeypatch, layout):
    from helper import mac_menubar
    import _platform

    launcher, folder, _ = layout
    monkeypatch.setattr(_platform, "mac_bundle_contents", lambda: launcher.parents[1])
    appkit = Mock()
    alert = appkit.NSAlert.alloc.return_value.init.return_value
    app = appkit.NSApplication.sharedApplication.return_value
    events = Mock()
    events.attach_mock(app.activateIgnoringOtherApps_, "activate")
    events.attach_mock(alert.runModal, "modal")
    alert.runModal.return_value = appkit.NSAlertFirstButtonReturn
    monkeypatch.setenv("PATH", "")
    mac_menubar.show_install_command(appkit)
    assert events.mock_calls == [call.activate(True), call.modal()]
    assert "To list AI clients" in alert.setInformativeText_.call_args.args[0]
    assert alert.addButtonWithTitle_.call_args_list == [call("Copy command"), call("Done")]
    command = appkit.NSPasteboard.generalPasteboard.return_value.setString_forType_.call_args.args[0]
    assert shlex.split(command) == [str(launcher), "connect", "--list"]
    appkit.reset_mock()
    alert.runModal.return_value = object()
    mac_menubar.show_install_command(appkit)
    appkit.NSPasteboard.generalPasteboard.assert_not_called()
    appkit.reset_mock()
    monkeypatch.setenv("PATH", str(folder))
    mac_menubar.show_install_command(appkit)
    alert.addButtonWithTitle_.assert_called_once_with("Done")
    assert "uoink status" in alert.setInformativeText_.call_args.args[0]
    appkit.NSPasteboard.generalPasteboard.assert_not_called()

