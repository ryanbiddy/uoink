"""Menu action with a disposable app and a fake Terminal environment."""
import os
from pathlib import Path
import shlex
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from helper.mac_menubar import install_cli_link


@pytest.fixture
def layout(tmp_path, monkeypatch):
    home = tmp_path / "Fixture's Home"
    command = home / "My Apps/Uoink.app/Contents/Helpers/uoink"
    command.parent.mkdir(parents=True)
    command.touch(mode=0o755)
    folder = home / ".local/bin"
    folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(folder))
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


def test_no_path_and_missing_launcher(layout):
    command, folder, symlink = layout
    message, fallback = install_cli_link(command, "")
    assert "PATH" in message and shlex.split(fallback)[0] == str(command)
    message, fallback = install_cli_link(command.with_name("missing"), str(folder))
    assert "Reinstall" in message and not fallback
    symlink.assert_not_called()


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
    base_stat = Path.stat

    def stat(path, *args, **kwargs):
        fields = list(base_stat(path, *args, **kwargs))
        if path == folder:
            fields[0] |= 0o002
        return os.stat_result(fields)

    monkeypatch.setattr(Path, "stat", stat)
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

