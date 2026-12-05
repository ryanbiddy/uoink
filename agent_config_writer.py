"""Locate MCP client settings and merge the Uoink JSON or TOML entry."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, field
import errno
from io import StringIO
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import tomllib
import uuid
from uoink_core.storage import checked_path, pinned_parent, read_checked_bytes


_LINK_MESSAGE = "The settings file is a symbolic link. Merge the printed recipe into its target."
_OBSOLETE_STDIO_KEYS = ("url", "serverUrl", "httpUrl", "headers", "disabled")


class ConfigError(ValueError):
    def __init__(self, message: str, status: int = 500):
        super().__init__(message)
        self.http_status = status


def roaming_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def claude_desktop_paths() -> list[Path]:
    name = "claude_desktop_config.json"
    classic = roaming_dir() / "Claude" / name
    if sys.platform != "win32":
        return [classic]
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    # Claude 6 uses the roaming file even when installed from the Store.
    cached = [pkg / "LocalCache/Roaming/Claude" / name
              for pkg in sorted((local / "Packages").glob("Claude_*"))]
    existing = [path for path in [classic, *cached] if path.exists()]
    if existing:
        return existing
    if (local / "Packages/Claude_pzs8sxrjxfjjc").is_dir():
        return [classic]
    return [next((path for path in cached if path.parent.is_dir()), classic)]


def claude_extension_installed() -> bool:
    for config in claude_desktop_paths():
        for manifest in (config.parent / "Claude Extensions").glob("*/manifest.json"):
            try:
                if json.loads(manifest.read_bytes()).get("name") == "uoink":
                    return True
            except (OSError, ValueError, AttributeError):
                continue
    return False


def codex_config() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").absolute() / "config.toml"


def jsonc_text(source):
    """Remove VS Code comments and trailing commas without touching strings."""
    string = r'"(?:\\.|[^"\\])*"'
    source = re.sub(string + r'|//[^\r\n]*|/\*[\s\S]*?\*/',
                    lambda m: m[0] if m[0].startswith('"') else " ", source)
    return re.sub(string + r'|,(?=\s*[}\]])', lambda m: "" if m[0] == "," else m[0], source)


def cline_storage() -> Path:
    return roaming_dir() / "Code/User/globalStorage/saoudrizwan.claude-dev"


def cline_config() -> Path:
    return cline_storage() / "settings/cline_mcp_settings.json"


@dataclass
class ConfigEdit:
    root: Path
    path: Path
    original: bytes | None
    replacement: bytes
    action: str
    expected_toml: dict | None = None

    @property
    def backup(self) -> Path | None:
        if self.original is not None:
            return self.path.with_suffix(self.path.suffix + ".bak")
        return None


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _settings_root(path):
    roots = [roaming_dir(), Path.home(), Path.cwd()]
    for name in ("LOCALAPPDATA", "COPILOT_HOME", "CODEX_HOME"):
        if os.environ.get(name):
            roots.append(Path(os.environ[name]).absolute())
    for root in sorted(roots, key=lambda root: len(root.parts), reverse=True):
        if path.is_relative_to(root):
            return root
    raise ConfigError("The settings file is outside the recognized client configuration folders.", 409)


def _read(path: Path, *, root=None) -> bytes | None:
    if path.is_symlink():
        raise ConfigError(_LINK_MESSAGE, 409)
    try:
        return read_checked_bytes(root, path) if root is not None else path.read_bytes()
    except FileNotFoundError:
        return None


def _invalid_constant(value):
    raise ValueError(f"{value} is not a JSON number")


def plan_edit(path: Path, label: str, section: str, entry: dict) -> ConfigEdit:
    try:
        root = _settings_root(path)
        checked_path(root, path.parent)
        original = _read(path, root=root)
    except OSError as exc:
        raise ConfigError(f"Couldn't read the {label} settings.") from exc
    try:
        data = {} if original is None else json.loads(
            original.decode("utf-8-sig"), object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
        if not isinstance(data, dict) or not isinstance(data.get(section, {}), dict):
            raise ConfigError(f"{label} settings and its {section} field must be JSON objects.", 422)
        servers = data.setdefault(section, {})
        action = "updated" if "uoink" in servers else "added"
        if "uoink" not in servers:
            servers["uoink"] = entry
        else:
            current = servers["uoink"]
            env_key = "environment" if "environment" in entry else "env"
            if not isinstance(current, dict) or not isinstance(current.get(env_key, {}), dict):
                raise ConfigError(f"The existing {label} Uoink entry and its {env_key} must be objects.", 422)
            for key in _OBSOLETE_STDIO_KEYS:
                current.pop(key, None)
            if isinstance(entry.get("command"), list):
                current.pop("args", None)
            if env_key == "environment":
                current.pop("env", None)
            if current.get("enabled") is False:
                current.pop("enabled")
            if current.get("type") != "stdio":
                current.pop("type", None)
            current.update((key, entry[key]) for key in ("command", "args", "type", "enabled") if key in entry)
            if env_key in current or env_key in entry:
                variables = current.setdefault(env_key, {})
                variables.pop("UOINK_MCP_TOOLSET", None)
                variables.update(entry.get(env_key, {}))
            for key, value in entry.items():
                current.setdefault(key, value)
        replacement = (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        if original and b"\r\n" in original:
            replacement = replacement.replace(b"\n", b"\r\n")
    except ConfigError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ConfigError(f"Couldn't merge the {label} settings. Check for invalid JSON or duplicate keys. "
                          "If it uses comments, run uoink connect without --write and merge the printed entry.", 422) from exc
    return ConfigEdit(root, path, original, replacement, action)


def _toml_statements(source):
    """Yield complete statements. A header-looking line inside a string is data."""
    lines = iter(StringIO(source))
    for line in lines:
        statement = line
        while True:
            try:
                parsed = tomllib.loads(statement)
                break
            except tomllib.TOMLDecodeError:
                statement += next(lines)
        yield statement, parsed


def _toml_document(text):
    # NaN compares unequal to itself. Preserve float spellings for the two
    # structural checks, including nan in a completely unrelated table.
    return tomllib.loads(text, parse_float=lambda literal: ("float", literal))


def plan_codex_edit(path: Path, entry: dict) -> ConfigEdit:
    root = _settings_root(path)
    try:
        checked_path(root, path.parent)
        original = _read(path, root=root)
        encoding = "utf-8-sig" if (original or b"").startswith(b"\xef\xbb\xbf") else "utf-8"
        source = (original or b"").decode(encoding)
        expected = _toml_document(source)
        servers = expected.setdefault("mcp_servers", {})
        action = "updated" if "uoink" in servers else "added"
        current = servers.setdefault("uoink", {})
        current.update(command=entry["command"], args=entry["args"])
        for key in _OBSOLETE_STDIO_KEYS:
            current.pop(key, None)
        if current.get("enabled") is False:
            current["enabled"] = True
        variables = current.setdefault("env", {})
        variables.update(entry["env"])
        if "UOINK_MCP_TOOLSET" not in entry["env"]:
            variables.pop("UOINK_MCP_TOOLSET", None)
        newline = "\r\n" if "\r\n" in source else "\n"
        tables = {"mcp_servers.uoink": {"command": entry["command"], "args": entry["args"]},
                  "mcp_servers.uoink.env": dict(entry["env"])}
        if "enabled" in current:
            tables["mcp_servers.uoink"]["enabled"] = current["enabled"]
        found = set()
        output = []
        table = None
        body_start = 0

        def add_missing():
            if table in tables:
                additions = []
                for key, value in tables[table].items():
                    if (table, key) not in found:
                        additions.append(f"{key} = {json.dumps(value, ensure_ascii=False)}{newline}")
                if additions and not output[body_start - 1].endswith("\n"):
                    additions.insert(0, newline)
                output[body_start:body_start] = additions

        for statement, parsed in _toml_statements(source):
            if statement.lstrip().startswith("["):
                add_missing()
                table = next((name for name in tables
                              if parsed == tomllib.loads(f"[{name}]")), None)
                found.add(table)
                body_start = len(output) + 1
            elif table in tables and parsed:
                key = next(iter(parsed))
                obsolete = ((table == "mcp_servers.uoink" and key in _OBSOLETE_STDIO_KEYS)
                            or (table == "mcp_servers.uoink.env" and key == "UOINK_MCP_TOOLSET"))
                if table == "mcp_servers.uoink" and key == "env" and isinstance(parsed[key], dict):
                    found.add("mcp_servers.uoink.env")
                    if parsed[key] != variables:
                        inline = ", ".join(f"{json.dumps(k, ensure_ascii=False)} = {json.dumps(v, ensure_ascii=False)}"
                                           for k, v in variables.items())
                        statement = _edit_toml_value(statement, "{ " + inline + " }", literal=True)
                elif key in tables[table]:
                    found.add((table, key))
                    value = tables[table][key]
                    if parsed[key] != value:
                        statement = _edit_toml_value(statement, value)
                elif obsolete:
                    statement = _edit_toml_value(statement, None)
            output.append(statement)
        add_missing()
        for table in tables:
            if table not in found:
                if output and not output[-1].endswith("\n"):
                    output.append(newline)
                output.append(f"[{table}]{newline}")
                body_start = len(output)
                add_missing()
        replacement = "".join(output)
        if _toml_document(replacement) != expected:
            raise ValueError("unrecognized table layout")
    except (ValueError, TypeError, AttributeError, RuntimeError, OSError) as exc:
        raise ConfigError("Uoink couldn't read the settings file ChatGPT and Codex share (config.toml). Nothing was changed. It may have a typo, or a layout Uoink can't edit safely.", 422) from exc
    return ConfigEdit(root, path, original, replacement.encode(encoding), action, expected)


_TOML_TOKENS = re.compile(r'''"""(?:\\.|(?!""")[^\\])*?"""{1,3}|\x27\x27\x27.*?\x27\x27\x27|"(?:(?:\\.)|[^"\\])*"|\x27[^\x27]*\x27|\#[^\r\n]*''', re.DOTALL)


def _edit_toml_value(statement, value, *, literal=False):
    """Retain key spacing, comments (including array comments), and their line endings."""
    comments = []
    for token in _TOML_TOKENS.finditer(statement):
        if token[0].startswith("#"):
            start = token.start()
            while start and statement[start - 1] in " \t":
                start -= 1
            end = token.end()
            while end < len(statement) and statement[end] in "\r\n":
                end += 1
            comments.append(statement[start:end])
    if value is None:
        return "".join(comments)
    key = statement[:statement.index("=") + 1]
    space = re.match(r"[ \t]*", statement[len(key):])[0]
    suffix = "".join(comments) if comments else re.search(r"[ \t\r\n]*\Z", statement)[0]
    return key + space + (value if literal else json.dumps(value, ensure_ascii=False)) + suffix


def _verify_toml(item, edit):
    try:
        actual, _ = item.path.read()
        if actual != edit.replacement or _toml_document(actual.decode("utf-8-sig")) != edit.expected_toml:
            raise ValueError("unexpected config")
    except (ValueError, AttributeError) as exc:
        raise ConfigError("Couldn't verify the saved Codex settings.", 409) from exc


@dataclass(frozen=True)
class _ConfigFile:
    path: Path
    dir_fd: int | None = field(compare=False)

    def temporary(self) -> _ConfigFile:
        return _ConfigFile(self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex}"), self.dir_fd)

    def read_posix(self) -> tuple[bytes, int]:
        try:
            fd = os.open(self.path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.dir_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ConfigError(_LINK_MESSAGE, 409) from exc
            raise
        try:
            stream = os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
        with stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode):
                raise OSError("Choose a regular file.")
            return stream.read(), stat.S_IMODE(mode)

    def read(self) -> tuple[bytes | None, int | None]:
        if self.dir_fd is None:
            return _read(self.path), None
        try:
            return self.read_posix()
        except FileNotFoundError:
            return None, None

    def link_target(self) -> Path | str | None:
        if self.dir_fd is None:
            return self.path.readlink() if self.path.is_symlink() else None
        try:
            return os.readlink(self.path.name, dir_fd=self.dir_fd)
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.EINVAL):
                raise
            return None

    def replace(self, destination: _ConfigFile) -> None:
        if self.dir_fd is None:
            self.path.replace(destination.path)
        else:
            os.replace(self.path.name, destination.path.name,
                       src_dir_fd=self.dir_fd, dst_dir_fd=destination.dir_fd)

    def unlink(self) -> None:
        if self.dir_fd is None:
            self.path.unlink()
        else:
            os.unlink(self.path.name, dir_fd=self.dir_fd)


def _discard(staged: _ConfigFile):
    try:
        staged.unlink()
    except PermissionError:
        if staged.dir_fd is None:
            try:
                if not staged.path.is_symlink():
                    staged.path.chmod(0o600)
                    staged.path.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


def _staged_file(path: _ConfigFile, cleanup: ExitStack) -> _ConfigFile:
    # A unique sibling makes replace atomic without following an old .tmp or .bak link.
    with tempfile.NamedTemporaryFile(dir=path.path.parent, prefix=path.path.name + ".", delete=False) as f:
        staged = _ConfigFile(Path(f.name), None)
    cleanup.callback(_discard, staged)
    return staged


def _check_original(path: _ConfigFile, expected: bytes | Path | str | None, label: str) -> int | None:
    mode = None
    if isinstance(expected, (Path, str)):
        # A saved .bak link that is gone or no longer a link has changed;
        # never open whatever took its name.
        current = path.link_target()
    else:
        current, mode = path.read()
    if current != expected:
        raise ConfigError(f"The {label} settings changed. Review the new settings and try again.", 409)
    return mode


def _stage_bytes(path: _ConfigFile, data: bytes, cleanup: ExitStack, *, mode: int | None = None) -> _ConfigFile:
    if path.dir_fd is None:
        staged = _staged_file(path, cleanup)
        stream = staged.path.open("wb")
    else:
        staged = path.temporary()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(staged.path.name, flags, 0o600, dir_fd=path.dir_fd)
        try:
            cleanup.callback(_discard, staged)
            stream = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
    with stream as f:
        f.write(data)
        f.flush()
        if mode is not None:
            os.fchmod(f.fileno(), mode)
        os.fsync(f.fileno())
    return staged


def _check_writable(mode: int, label: str) -> None:
    if not mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
        raise ConfigError(f"The {label} settings or backup file is read-only. Check its permissions.")


def _stage_copy(path: _ConfigFile, expected: bytes, cleanup: ExitStack, label: str) -> _ConfigFile:
    if path.dir_fd is None:
        _check_writable(path.path.stat().st_mode, label)
        staged = _staged_file(path, cleanup)
        # Hold a writable descriptor for fsync even if copy2 copies a read-only attribute.
        with staged.path.open("r+b") as f:
            shutil.copy2(path.path, staged.path)
            os.fsync(f.fileno())
    else:
        data, mode = path.read_posix()
        _check_writable(mode, label)
        staged = _stage_bytes(path, data, cleanup, mode=mode)
    _check_original(staged, expected, label)
    return staged


@dataclass
class _PendingWrite:
    path: _ConfigFile
    before: bytes | Path | str | None
    after: bytes | None
    staged: _ConfigFile
    restore: _ConfigFile | None
    backup: _ConfigFile | None = None


def _previous_backup(backup: _ConfigFile, cleanup: ExitStack, label: str):
    # The previous writer could replace a .bak symlink. Save the link itself
    # for rollback without ever opening its target.
    target = backup.link_target()
    if target is not None:
        if backup.dir_fd is None:
            attributes = getattr(backup.path.lstat(), "st_file_attributes", 0)
            restore = _staged_file(backup, cleanup)
            restore.unlink()
            restore.path.symlink_to(target, target_is_directory=bool(attributes & stat.FILE_ATTRIBUTE_DIRECTORY))
        else:
            restore = backup.temporary()
            os.symlink(target, restore.path.name, dir_fd=backup.dir_fd)
            cleanup.callback(_discard, restore)
        return target, restore
    before, _ = backup.read()
    return before, None if before is None else _stage_copy(backup, before, cleanup, label)


def apply_edits(edits: list[ConfigEdit], label: str) -> None:
    """Prepare every file and backup before replacing any settings."""
    # An unchanged file needs no write. Rewriting it would replace the .bak
    # that still holds the settings from before Uoink was first added.
    edits = [edit for edit in edits if edit.original != edit.replacement]
    if not edits:
        return
    with ExitStack() as cleanup:
        configs = []
        backups = []
        applied = []
        try:
            for edit in edits:
                directory, dir_fd = cleanup.enter_context(pinned_parent(edit.root, edit.path, create=True))
                path = _ConfigFile(directory / edit.path.name, dir_fd)
                mode = _check_original(path, edit.original, label)
                new = _stage_bytes(path, edit.replacement, cleanup, mode=mode)
                restore = None
                backup = None
                if edit.original is not None:
                    backup = _ConfigFile(directory / edit.backup.name, dir_fd)
                    try:
                        original_copy = _stage_copy(path, edit.original, cleanup, label)
                        previous, previous_copy = _previous_backup(backup, cleanup, label)
                    except OSError as exc:
                        raise ConfigError(f"Couldn't back up the {label} settings.") from exc
                    backups.append(_PendingWrite(backup, previous, edit.original, original_copy, previous_copy))
                    restore = _stage_bytes(path, edit.original, cleanup, mode=mode)
                    if dir_fd is None:
                        shutil.copymode(path.path, restore.path)
                        shutil.copymode(path.path, new.path)
                configs.append(_PendingWrite(path, edit.original, edit.replacement, new, restore, backup))

            pending = backups + configs
            for item in pending:
                _check_original(item.path, item.before, label)
            for item in pending:
                _check_original(item.path, item.before, label)
                item.staged.replace(item.path)
                applied.append(item)
            for item, edit in zip(configs, edits):
                if edit.expected_toml is not None:
                    _verify_toml(item, edit)
        except (OSError, ConfigError) as exc:
            # Restore configs before their backups. Keep the recovery copy if a restore fails.
            keep_backups = set()
            incomplete = False
            for item in reversed(applied):
                if item.path in keep_backups:
                    continue
                try:
                    _check_original(item.path, item.after, label)
                    if item.restore is None:
                        item.path.unlink()
                    else:
                        item.restore.replace(item.path)
                except (OSError, ConfigError):
                    incomplete = True
                    if item.backup is not None:
                        keep_backups.add(item.backup)
            if incomplete:
                message = str(exc) if isinstance(exc, ConfigError) else f"Couldn't save the {label} settings."
                raise ConfigError(message + " Couldn't restore all files. Check the settings and their .bak copies.",
                                  getattr(exc, "http_status", 500)) from exc
            if isinstance(exc, ConfigError):
                raise
            raise ConfigError(f"Couldn't save the {label} settings. Check file permissions and try again.") from exc
