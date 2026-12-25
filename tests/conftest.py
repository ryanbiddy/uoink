import importlib.machinery
import importlib.util
import os
import random
import shutil
import socket
import sys
import tempfile
import uuid
from contextlib import suppress
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent


def _use_this_tests_folder():
    """Some packages install a top-level ``tests`` that hides this folder."""
    spec = importlib.machinery.ModuleSpec("tests", None, is_package=True)
    spec.submodule_search_locations = [str(TESTS)]
    sys.modules["tests"] = importlib.util.module_from_spec(spec)


def _isolate_worker(worker):
    """Give each parallel worker its own library and port before server loads."""
    parent = os.environ.get("UOINK_ISOLATED_PROFILE")
    if parent:
        profile = Path(parent) / worker
        profile.mkdir(exist_ok=True)
    else:
        profile = Path(tempfile.mkdtemp(prefix=f"uoink-{worker}-"))
    # Every worker draws from its own set, below the ports the system hands out.
    ports = list(range(20000 + int(worker[2:]) % 64, 30000, 64))
    random.shuffle(ports)
    for port in ports:
        with suppress(OSError), socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
            break
    os.environ.update(UOINK_ISOLATED_PROFILE=str(profile), UOINK_ISOLATED_PORT=str(port))


_use_this_tests_folder()
# GitHub's Linux runners set this. The tests that redirect HOME then still wrote
# client configs to the real one, where another worker could read them.
os.environ.pop("XDG_CONFIG_HOME", None)
if os.environ.get("PYTEST_XDIST_WORKER"):
    _isolate_worker(os.environ["PYTEST_XDIST_WORKER"])


def _slow_tests():
    lines = (TESTS / "slow_tests.txt").read_text(encoding="utf-8").splitlines()
    return {line.split("#")[0].strip() for line in lines} - {""}


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: listed in tests/slow_tests.txt; skipped by the fast lane")


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    slow = _slow_tests()
    for item in items:
        if item.nodeid in slow or item.nodeid.split("[")[0] in slow:
            item.add_marker(pytest.mark.slow)


@pytest.fixture(scope="session", autouse=True)
def _new_index_from_template(tmp_path_factory):
    """Start a brand-new index from one the real migrations built this session.

    Replaying every migration took most of the time in thousands of tests. The
    copy lands only where no file exists, so existing databases and competing
    processes still get the ordinary open. A test that changes the migrations
    gets the real replay, and tests/test_fast_lane.py compares the two.
    """
    import index
    real_open = index.Index.open.__func__
    copyfile, link, remove = shutil.copyfile, os.link, os.remove  # Tests patch these.
    watched = ("_MIGRATIONS_DIR", "_discover_migrations", "_run_migrations")
    expected = [getattr(index, name) for name in watched]
    template = tmp_path_factory.mktemp("index-template") / "index.db"
    real_open(index.Index, template).close()

    def place_template(path):
        partial = f"{path}.{uuid.uuid4().hex}"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            copyfile(template, partial)
            link(partial, path)  # Unlike a rename on Linux, never replaces a file.
        except OSError:
            pass  # Someone else made it, or the path is unusable: open as usual.
        finally:
            with suppress(OSError):
                remove(partial)

    def open_index(cls, path):
        # A leftover -wal or -shm belongs to another database, so keep away.
        if (str(path) != ":memory:"
                and not any(os.path.lexists(f"{path}{end}") for end in ("", "-wal", "-shm", "-journal"))
                and [getattr(index, name) for name in watched] == expected):
            place_template(Path(path))
        return real_open(cls, path)

    open_index.real = real_open
    index.Index.open = classmethod(open_index)
    yield
    index.Index.open = classmethod(real_open)


@pytest.fixture(scope="module", autouse=True)
def _real_first_open(_new_index_from_template, request):
    """Files about building or repairing the database never get the copy."""
    import index
    topics = ("migration", "index", "schema", "upgrade", "recovery")
    if not any(topic in request.module.__name__ for topic in topics):
        yield
        return
    copying = index.Index.__dict__["open"]
    index.Index.open = classmethod(copying.__func__.real)
    yield
    index.Index.open = copying


@pytest.fixture(scope="session", autouse=True)
def _own_mirror_mutex():
    """The Windows writer gate is one name for the whole computer. Parallel
    workers, other test runs and an installed Uoink must not share it. A test
    whose child process competes for the gate passes the name along, and
    tests/test_fast_lane.py checks the name the app itself uses."""
    import library_mirror
    library_mirror._WRITER_ADMISSION_MUTEX = "Local\\uoink-test-mirror-" + uuid.uuid4().hex


@pytest.fixture(autouse=True)
def isolated_usage_store(tmp_path, monkeypatch):
    """Every test, including settings readers, uses disposable usage state."""
    import uoink_usage
    uoink_usage.flush()
    root = lambda: tmp_path / "usage"
    monkeypatch.setattr(uoink_usage, "_root", root)
    configure = uoink_usage.configure
    # A late server import also calls configure. It must not undo isolation.
    monkeypatch.setattr(uoink_usage, "configure", lambda _, version, install_kind="source":
                        configure(root, version, install_kind))
    monkeypatch.setenv("UOINK_USAGE_ENDPOINT", "")

    def no_send(*args, **kwargs):
        raise AssertionError("Usage sends must be mocked")

    monkeypatch.setattr(uoink_usage, "_post", no_send)
    yield
    assert uoink_usage.flush(timeout=6), "usage counts did not finish in the test store"


@pytest.fixture
def tmp(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def recorded_episode(tmp_path):
    import index
    from tests.podcast_fixtures import _seed_downloaded_episodes

    with index.Index.open(tmp_path / "index.db") as idx:
        episode_id, = _seed_downloaded_episodes(idx, tmp_path, count=1)
        yield idx, episode_id


@pytest.fixture
def public_dns(monkeypatch):
    from tests.offline_dns import public_address
    monkeypatch.setattr("socket.getaddrinfo", public_address)


@pytest.fixture
def isolated_mirror_mutex(monkeypatch):
    """Keep the Windows writer gate shared by this test and its competitor."""
    import uuid
    import library_mirror

    monkeypatch.setattr(library_mirror, "_WRITER_ADMISSION_MUTEX",
                        "Local\\uoink-test-mirror-" + uuid.uuid4().hex)
