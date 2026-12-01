"""Menu action with a disposable app and a fake Terminal environment."""
import os
from pathlib import Path
import shlex
from unittest.mock import Mock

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
    assert shlex.split(fallback) == [str(command), "connect", "claude-code", "--write"]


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
    assert shlex.split(fallback)[0] == str(command)
    symlink.assert_not_called()


@pytest.mark.parametrize("failure", [PermissionError, FileExistsError])
def test_write_failure_returns_quoted_command(layout, failure):
    command, folder, symlink = layout
    symlink.side_effect = failure
    message, fallback = install_cli_link(command, os.environ["PATH"])
    symlink.assert_called_once_with(command)
    assert "Installed" not in message
    assert shlex.split(fallback) == [str(command), "connect", "claude-code", "--write"]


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

