"""Checks on the test setup itself: the slow list, the index template and workers."""
from __future__ import annotations

import ast
from contextlib import closing
import importlib.util
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys

import pytest

import index

TESTS = Path(__file__).resolve().parent


def _slow_entries():
    lines = (TESTS / "slow_tests.txt").read_text(encoding="utf-8").splitlines()
    return [line.split("#")[0].strip() for line in lines if line.split("#")[0].strip()]


def _tests_in(path):
    """Every test in a file as 'name' or 'Class::name'."""
    found = set()
    for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            found.add(node.name)
        elif isinstance(node, ast.ClassDef):
            found |= {f"{node.name}::{item.name}" for item in node.body
                      if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                      and item.name.startswith("test")}
    return found


def test_every_slow_entry_names_one_test_that_exists():
    entries = _slow_entries()
    assert len(entries) == len(set(entries))
    for entry in entries:
        file, _, name = entry.partition("::")
        assert name, f"{entry}: list single tests, so new tests in the file stay in the fast lane"
        assert name.split("[")[0] in _tests_in(TESTS.parent / file), f"{entry} no longer exists"


def test_a_slow_test_is_marked_and_others_are_not(request):
    slow = set(_slow_entries())
    for item in request.session.items:
        listed = item.nodeid in slow or item.nodeid.split("[")[0] in slow
        assert (item.get_closest_marker("slow") is not None) == listed, item.nodeid


def _contents(path):
    with closing(sqlite3.connect(path)) as conn:
        schema = conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        settings = {name: conn.execute(f"PRAGMA {name}").fetchone()[0] for name in
                    ("journal_mode", "page_size", "auto_vacuum", "encoding", "user_version", "application_id")}
        rows = {}
        for kind, name, _table, sql in schema:
            if kind == "table":
                columns = [row[1] for row in conn.execute(f'PRAGMA table_info("{name}")')]
                kept = [c for c in columns if (name, c) != ("schema_version", "applied_at")]
                rows[name] = sorted(map(repr, conn.execute(
                    "SELECT {} FROM \"{}\"".format(", ".join(f'"{c}"' for c in kept), name))))
        return schema, settings, rows


def _live(idx):
    """Settings that belong to the open connection, so the file does not show them."""
    names = ("foreign_keys", "journal_mode", "synchronous", "busy_timeout", "cache_size", "temp_store",
             "recursive_triggers", "secure_delete", "wal_autocheckpoint", "query_only", "trusted_schema",
             "defer_foreign_keys", "ignore_check_constraints", "legacy_alter_table", "locking_mode")
    return ({name: idx._conn.execute(f"PRAGMA {name}").fetchone()[0] for name in names},
            idx._conn.execute("SELECT type, name, sql FROM sqlite_temp_master ORDER BY name").fetchall(),
            [tuple(row)[1] for row in idx._conn.execute("PRAGMA database_list")],
            # Migration 40 registers this one and leaves it behind. No reopened index has it.
            sorted({tuple(row)[:3] for row in idx._conn.execute("PRAGMA function_list")
                    if row[0] != "uoink_podcast_date_ms"}),
            idx._conn.isolation_level, idx._conn.row_factory, idx._conn.in_transaction,
            {name: value for name, value in vars(idx).items() if isinstance(value, (bool, int, type(None)))})


@pytest.fixture
def copying(request, tmp_path, monkeypatch):
    """The fast lane's Index.open, also when the whole suite replays migrations."""
    conftest = request.config.pluginmanager.get_plugin(str(TESTS / "conftest.py"))
    (tmp_path / "template").mkdir()
    monkeypatch.setattr(index.Index, "open", conftest.copying_open(tmp_path / "template"))
    return index.Index.open.__func__


def test_the_index_template_matches_a_real_first_open(tmp_path, copying):
    opened = copying
    with index.Index.open(tmp_path / "copied.db") as copied, \
            opened.real(index.Index, tmp_path / "replayed.db") as replayed:
        assert _live(copied) == _live(replayed)
        assert _live(copied)[0]["foreign_keys"] == 1
    copied, replayed = _contents(tmp_path / "copied.db"), _contents(tmp_path / "replayed.db")
    assert copied == replayed
    assert len(copied[2]["schema_version"]) == len(index._discover_migrations())
    assert sorted(p.name for p in tmp_path.glob("*.db*")) == ["copied.db", "replayed.db"]


def test_changed_migrations_are_replayed_for_real(tmp_path, copying, monkeypatch):
    first = index._discover_migrations()[:1]
    monkeypatch.setattr(index, "_discover_migrations", lambda: first)
    with index.Index.open(tmp_path / "index.db") as idx:
        assert idx.schema_version() == first[0][0]


@pytest.mark.parametrize("leftover", ["index.db", "index.db-wal"])
def test_the_template_never_lands_beside_an_existing_file(tmp_path, copying, monkeypatch, leftover):
    (tmp_path / leftover).write_bytes(b"")
    replays = []
    real = sqlite3.Connection
    monkeypatch.setattr(index, "_backfill_clips_if_needed",
                        lambda conn, version: replays.append(conn.execute(
                            "SELECT COUNT(DISTINCT applied_at) FROM schema_version").fetchone()[0]))
    monkeypatch.setattr(index, "_now_iso", lambda: "this open")
    with index.Index.open(tmp_path / "index.db") as idx:
        assert isinstance(idx._conn, real) and replays == [1]
        assert idx._conn.execute("SELECT DISTINCT applied_at FROM schema_version").fetchone()[0] == "this open"


def test_each_worker_gets_its_own_library_and_port(tmp_path, monkeypatch, request):
    conftest = request.config.pluginmanager.get_plugin(str(TESTS / "conftest.py"))
    monkeypatch.setenv("UOINK_ISOLATED_PROFILE", str(tmp_path))
    monkeypatch.setenv("UOINK_ISOLATED_PORT", "1")
    seen = set()
    for worker in ("gw0", "gw1"):
        monkeypatch.setenv("UOINK_ISOLATED_PROFILE", str(tmp_path))
        conftest._isolate_worker(worker)
        assert Path(os.environ["UOINK_ISOLATED_PROFILE"]) == tmp_path / worker
        assert os.environ["UOINK_ISOLATED_PORT"] not in ("1", "5179")
        seen.add(os.environ["UOINK_ISOLATED_PORT"])
    assert len(seen) == 2
    # Another test process finds the port reserved, and the helper still can use it.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other, pytest.raises(OSError):
        other.bind(("127.0.0.1", int(os.environ["UOINK_ISOLATED_PORT"])))
    with socket.socket() as helper:
        helper.bind(("127.0.0.1", int(os.environ["UOINK_ISOLATED_PORT"])))
    assert (tmp_path / "gw1").is_dir()


def test_this_folder_wins_over_an_installed_tests_package():
    import tests
    assert list(tests.__path__) == [str(TESTS)]


def test_two_uoink_processes_use_one_writer_gate():
    """conftest renames the gate for each test process, so check the app's own name."""
    ask = "import library_mirror as m; print(m._WRITER_ADMISSION_MUTEX, m._admission_gate_key('library'))"
    names = {subprocess.run([sys.executable, "-c", ask], cwd=TESTS.parent, capture_output=True,
                            text=True, check=True).stdout.strip() for _ in range(2)}
    assert len(names) == 1 and names.pop().startswith("Local\\uoink-mirror-writer-admission ")


@pytest.mark.parametrize("args,command", [
    ([], ["tests/", "-m", "not slow"]),
    (["-q", "--durations=5"], ["tests/", "-m", "not slow", "-q", "--durations=5"]),
    (["--full"], ["tests/"]),
    (["tests/test_clips.py"], ["tests/test_clips.py"]),
    ([".\\tests\\test_clips.py::test_a"], [".\\tests\\test_clips.py::test_a"]),
    ([str(TESTS / "test_clips.py") + "::test_a[x/y]"], [str(TESTS / "test_clips.py") + "::test_a[x/y]"]),
    (["@chosen.txt"], ["@chosen.txt"]),
    (["--pyargs", "tests.test_clips"], ["--pyargs", "tests.test_clips"]),
    # Anything that narrows the run keeps the slow tests in: too much, never too little.
    (["-k", "receipt"], ["tests/", "-k", "receipt"]),
    (["-kreceipt"], ["tests/", "-kreceipt"]),
    (["--lf"], ["tests/", "--lf"]),
    (["-m", "slow"], ["tests/", "-m", "slow"]),
])
def test_only_a_plain_run_leaves_slow_tests_out(args, command):
    spec = importlib.util.spec_from_file_location("run_tests", TESTS.parent / "scripts" / "run_tests.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    full = "--full" in args
    chosen, fast = runner.selection([arg for arg in args if arg != "--full"], full)
    assert chosen == command
    assert fast is ("not slow" in command)
