"""Checks on the test setup itself: the slow list, the index template and workers."""
from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys

import pytest

import index

TESTS = Path(__file__).resolve().parent


def _entries(name):
    lines = (TESTS / name).read_text(encoding="utf-8").splitlines()
    return [line.split("#")[0].strip() for line in lines if line.split("#")[0].strip()]


def test_every_listed_test_exists():
    """Ask pytest, so a mistyped parameter counts as missing too."""
    for name in ("slow_tests.txt", "alone_tests.txt"):
        entries = _entries(name)
        assert entries and len(entries) == len(set(entries))
        assert all("::" in entry for entry in entries), "list single tests, so new ones in the file stay in the fast lane"
        files = sorted({entry.partition("::")[0] for entry in entries})
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("PYTEST_", "UOINK_FAST_LANE", "UOINK_TEST_PASS"))}
        found = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", *files], cwd=TESTS.parent,
                               env=env, capture_output=True, text=True).stdout.splitlines()
        assert found, "pytest collected nothing"
        known = set(found) | {line.split("[")[0] for line in found}
        assert not set(entries) - known, f"{name} lists tests that do not exist"
    # The fast lane makes one pass, so it has to leave these out.
    assert set(_entries("alone_tests.txt")) <= set(_entries("slow_tests.txt"))


def test_a_slow_test_is_marked_and_others_are_not(request):
    for name in ("slow", "alone"):
        entries = set(_entries(f"{name}_tests.txt"))
        for item in request.session.items:
            listed = item.nodeid in entries or item.nodeid.split("[")[0] in entries
            assert (item.get_closest_marker(name) is not None) == listed, item.nodeid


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


def _collect(tmp_path, *args, **environment):
    """The tests pytest picks in a tiny suite that uses this folder's conftest."""
    suite = tmp_path / "tests"
    if not suite.exists():
        suite.mkdir()
        (suite / "conftest.py").write_bytes((TESTS / "conftest.py").read_bytes())
        (suite / "slow_tests.txt").write_text("tests/test_a.py::test_slow  # reason\n", encoding="utf-8")
        (suite / "alone_tests.txt").write_text("tests/test_a.py::test_alone\n", encoding="utf-8")
        (suite / "test_a.py").write_text("def test_slow(): pass\ndef test_quick(): pass\ndef test_alone(): pass\n",
                                         encoding="utf-8")
        (tmp_path / "chosen.txt").write_text("tests/test_a.py\n", encoding="utf-8")
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(("PYTEST_", "UOINK_FAST_LANE", "UOINK_TEST_PASS"))}
    env.update(environment, PYTHONPATH=os.pathsep.join([str(tmp_path), str(TESTS.parent)]))
    done = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-o", "testpaths=tests",
                           f"--rootdir={tmp_path}", "-p", "no:cacheprovider", *args],
                          cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.returncode in (0, 5), done.stdout + done.stderr
    return {line.rpartition("::test_")[2] for line in done.stdout.splitlines() if "::test_" in line}


@pytest.mark.parametrize("args,addopts,slow_runs", [
    ([], "", False),
    (["--durations=5"], "-ra", False),
    (["tests/test_a.py"], "", True),
    ([str(Path("tests", "test_a.py"))], "", True),
    (["@chosen.txt"], "", True),
    (["--pyargs", "tests.test_a"], "", True),
    (["-k", "slow or quick"], "", True),
    ([], "-k 'slow or quick'", True),
    ([], "tests/test_a.py", True),
    ([], "-m slow", True),
])
def test_only_a_plain_run_leaves_slow_tests_out(tmp_path, args, addopts, slow_runs):
    picked = _collect(tmp_path, *args, UOINK_FAST_LANE="1", PYTEST_ADDOPTS=addopts)
    assert ("slow" in picked) is slow_runs
    assert slow_runs or picked == {"quick", "alone"}


@pytest.mark.parametrize("args", [[], ["-k", "slow or alone"], ["tests/test_a.py::test_alone"]])
def test_the_two_passes_together_run_whatever_was_chosen(tmp_path, args):
    everything = _collect(tmp_path, *args)
    together = _collect(tmp_path, *args, UOINK_TEST_PASS="together")
    alone = _collect(tmp_path, *args, UOINK_TEST_PASS="alone")
    assert everything and alone == {"alone"}
    assert together | alone == everything and not together & alone


def test_ci_runs_both_passes():
    ci = (TESTS.parent / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert ci.count("UOINK_TEST_PASS: together") == ci.count("UOINK_TEST_PASS: alone") == 1
