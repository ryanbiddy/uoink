"""A Windows package must carry the 3.21 runtime, dashboard files and migrations.

The staged build checks imports, dashboards and the schema against the source
and receipt. The installer checks for files directly. These tests use disposable
folders to check that both verifiers accept a complete tree and reject omissions.
Each missing file must fail. No build, installer, helper or network is involved.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from install_receipt.constants import CURRENT_SCHEMA_TARGET  # noqa: E402

BUILD = (ROOT / "build.ps1").read_text(encoding="utf-8")
VERIFY = (ROOT / "installer" / "verify_install.ps1").read_text(encoding="utf-8")
LAUNCHER = (ROOT / "scripts" / "install_receipt" / "launcher.py").read_text(encoding="utf-8")
POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell")
needs_powershell = pytest.mark.skipif(POWERSHELL is None, reason="verify_install.ps1 runs in Windows PowerShell")
IGNORE = shutil.ignore_patterns("__pycache__", "node_modules")
VERSION = "3.21.0"

CORE_MODULES = sorted(p.stem for p in (ROOT / "uoink_core").glob("*.py") if p.name != "__init__.py")
DASHBOARD_FILES = sorted(p.name for p in (ROOT / "assets" / "dashboard").iterdir() if p.is_file())
RECEIPT_MIGRATIONS = sorted(set(re.findall(r'"migrations/(\d{4}_[\w.-]+\.sql)"', LAUNCHER)))
NEW_IN_321 = {
    "modules": ["capture_options", "channel_history", "connected", "connected_store", "connected_text",
                "doctor", "research_review", "script_check", "sponsor_reads", "study_cli", "workbench"],
    "dashboard": ["channel-history.js", "connected-library.js", "evidence.js", "offline.js",
                  "phone.css", "phone.html", "phone.js", "workbench.css", "workbench.js"],
    "migrations": ["0045_sponsor_reads.sql", "0046_connected_library.sql"],
}


_TEMPLATE: list[Path] = []


def _link_or_copy(src: str, dst: str) -> None:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


@pytest.fixture(scope="session", autouse=True)
def _payload_template(tmp_path_factory):
    """One copy of this checkout's payload folders; each case links to it."""
    template = tmp_path_factory.mktemp("payload-template")
    for path in ROOT.glob("*.py"):
        shutil.copy2(path, template / path.name)
    for name in ("uoink_core", "migrations", "assets/dashboard"):
        shutil.copytree(ROOT / name, template / name, ignore=IGNORE)
    _TEMPLATE.append(template)
    yield template
    _TEMPLATE.clear()


def fake_tree(dest: Path, drop: tuple[str, ...] = ()) -> Path:
    """The payload folders of an installed app or staging tree, from this checkout.
    Files may be hard links to a shared template: replace a file, never edit it in place."""
    shutil.copytree(_TEMPLATE[0], dest, copy_function=_link_or_copy)
    for rel in drop:
        (dest / rel).unlink()
    return dest


def fake_receipt(dest: Path, target: int = CURRENT_SCHEMA_TARGET) -> Path:
    dest.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "install_receipt" / "launcher.py", dest / "launcher.py")
    text = (ROOT / "scripts" / "install_receipt" / "constants.py").read_text(encoding="utf-8")
    text, count = re.subn(r"(?m)^CURRENT_SCHEMA_TARGET = \d+$", f"CURRENT_SCHEMA_TARGET = {target}", text)
    assert count == 1
    (dest / "constants.py").write_text(text, encoding="utf-8")
    return dest


def run_checker(tmp: Path, stage: Path, receipt: Path, *extra: str) -> subprocess.CompletedProcess:
    script = ROOT / "scripts" / "check_staged_payload.py"
    return subprocess.run([sys.executable, str(script), "--stage", str(stage), "--receipt", str(receipt), *extra],
                          capture_output=True, text=True, cwd=str(tmp), timeout=120)


def verified_files() -> list[str]:
    block = VERIFY.split("$requiredFiles = @(", 1)[1].split("\n)", 1)[0]
    return re.findall(r"(?m)^\s*'([^']+)',?\s*$", block)


def run_verify(tmp: Path, drop: tuple[str, ...] = (), *, directory: bool = False) -> tuple[int, str]:
    """Run installer/verify_install.ps1 from a fake {app}. Its required files are
    empty placeholders, so a complete payload stops at the deno step (exit 24)."""
    app = fake_tree(tmp / "app")
    for rel in verified_files():
        path = app / rel.replace("\\", "/")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
    for rel in drop:
        (app / rel).unlink()
        if directory:
            (app / rel).mkdir()
    (app / "VERSION").write_text(VERSION + "\n", encoding="utf-8")
    shutil.copy2(ROOT / "installer" / "verify_install.ps1", app / "verify_install.ps1")
    temp = tmp / "temp"
    temp.mkdir()
    env = dict(os.environ, TEMP=str(temp), TMP=str(temp))
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-File", str(app / "verify_install.ps1"), "-ExpectedVersion", VERSION],
                          capture_output=True, text=True, env=env, timeout=120,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    log = (temp / "uoink-install-verify.log").read_text(encoding="utf-8-sig")
    return done.returncode, log


def test_the_321_payload_is_in_this_checkout():
    # The cases below enumerate from the checkout; make sure 3.21 is in it.
    assert set(NEW_IN_321["modules"]) <= set(CORE_MODULES)
    assert set(NEW_IN_321["dashboard"]) <= set(DASHBOARD_FILES)
    assert set(NEW_IN_321["migrations"]) <= set(RECEIPT_MIGRATIONS)
    assert CURRENT_SCHEMA_TARGET == 46


def test_current_layout_passes_and_a_new_database_reaches_the_receipt_target(tmp_path):
    stage = fake_tree(tmp_path / "stage")
    done = run_checker(tmp_path, stage, fake_receipt(tmp_path / "receipt"), "--source", str(ROOT), "--open-db")
    assert done.returncode == 0, done.stderr
    assert f"payload: OK, schema {CURRENT_SCHEMA_TARGET}," in done.stdout
    assert f"{len(DASHBOARD_FILES)} dashboard files" in done.stdout
    assert not (stage / "_staged_payload_check.py").exists()


@pytest.mark.parametrize("module", CORE_MODULES)
def test_staged_check_fails_without_each_uoink_core_module(tmp_path, module):
    # No --source here: the staged imports alone must catch it, the way a
    # clean clone without an untracked module would look.
    stage = fake_tree(tmp_path / "stage", drop=(f"uoink_core/{module}.py",))
    done = run_checker(tmp_path, stage, fake_receipt(tmp_path / "receipt"))
    assert done.returncode == 1
    assert f"payload: missing uoink_core/{module}.py (imported by " in done.stderr


@pytest.mark.parametrize("name", DASHBOARD_FILES)
def test_staged_check_fails_without_each_dashboard_file(tmp_path, name):
    stage = fake_tree(tmp_path / "stage", drop=(f"assets/dashboard/{name}",))
    done = run_checker(tmp_path, stage, fake_receipt(tmp_path / "receipt"))
    assert done.returncode == 1
    assert f"payload: missing assets/dashboard/{name} (named by " in done.stderr


@pytest.mark.parametrize("name", RECEIPT_MIGRATIONS)
def test_staged_check_fails_without_each_receipt_migration(tmp_path, name):
    stage = fake_tree(tmp_path / "stage", drop=(f"migrations/{name}",))
    done = run_checker(tmp_path, stage, fake_receipt(tmp_path / "receipt"))
    assert done.returncode == 1
    assert f"payload: missing migrations/{name} (listed by the install receipt)" in done.stderr


@pytest.mark.parametrize("target", [CURRENT_SCHEMA_TARGET - 1, CURRENT_SCHEMA_TARGET + 1])
def test_staged_check_fails_when_the_receipt_target_and_migrations_disagree(tmp_path, target):
    # The old smoke passed any nonempty schema_version; 44 got through with 0045 and 0046 gone.
    stage = fake_tree(tmp_path / "stage")
    done = run_checker(tmp_path, stage, fake_receipt(tmp_path / "receipt", target), "--open-db")
    assert done.returncode == 1
    assert (f"newest staged migration is {CURRENT_SCHEMA_TARGET:04d} but the install receipt "
            f"targets {target}") in done.stderr


def test_staged_check_opens_a_database_and_fails_when_the_newest_migration_cannot_apply(tmp_path):
    stage = fake_tree(tmp_path / "stage")
    newest = next((stage / "migrations").glob(f"{CURRENT_SCHEMA_TARGET:04d}_*.sql"))
    newest.unlink()  # may be a link to the shared template
    newest.write_text("CREATE TABLE broken_payload_check (;\n", encoding="utf-8")
    receipt = fake_receipt(tmp_path / "receipt")
    assert run_checker(tmp_path, stage, receipt).returncode == 0  # the files are all there
    done = run_checker(tmp_path, stage, receipt, "--open-db")
    assert done.returncode != 0
    assert "payload: OK" not in done.stdout


def test_staged_check_compares_staging_with_the_source_folders(tmp_path):
    source = fake_tree(tmp_path / "source")
    (source / "assets" / "dashboard" / "unreferenced.css").write_text("a{}\n", encoding="utf-8")
    stage = fake_tree(tmp_path / "stage")
    done = run_checker(tmp_path, stage, fake_receipt(tmp_path / "receipt"), "--source", str(source))
    assert done.returncode == 1
    assert "payload: not staged: assets/dashboard/unreferenced.css" in done.stderr


def test_build_runs_the_payload_check_in_the_staged_smoke():
    smoke = BUILD.split("Write-Step 'Staged smoke'", 1)[1].split("Write-Step 'Generating wizard images'", 1)[0]
    assert BUILD.index('Write-Host "Source staging complete: $StagingDir"') < BUILD.index("Write-Step 'Staged smoke'")
    assert "$payloadPy = Join-Path $RepoRoot 'scripts\\check_staged_payload.py'" in smoke
    run = smoke.split("& '.\\python\\python.exe' $payloadPy", 1)[1].split("}", 1)[0]
    assert "--stage $StagingDir" in run and "--source $RepoRoot" in run and "--open-db" in run
    assert "--receipt (Join-Path $RepoRoot 'scripts\\install_receipt')" in run
    assert "if ($LASTEXITCODE -ne 0) {\n        throw 'staged payload check failed" in smoke
    assert smoke.index("$payloadPy --stage") < smoke.index("-m py_compile")
    assert "check_staged_payload.py" not in (ROOT / "installer" / "uoink.iss").read_text(encoding="utf-8")
    for name in ("constants.py", "launcher.py"):
        assert f"'scripts\\install_receipt\\{name}'" in BUILD.split("foreach ($f in @(", 1)[1].split(")) {", 1)[0]
    assert not re.search(r"schema_version\s*[<>=!]=?\s*\d", BUILD), "no hand-kept schema number in build.ps1"


def test_installer_checks_every_module_and_dashboard_file_even_if_unreferenced():
    for field, expected in [("coreModules", [name + ".py" for name in CORE_MODULES]),
                            ("dashboardFiles", DASHBOARD_FILES)]:
        block = VERIFY.split(f"${field} = @(", 1)[1].split("\n)", 1)[0]
        assert sorted(re.findall(r"(?m)^\s*'([^']+)',?\s*$", block)) == expected


def test_install_check_names_the_receipt_target_migration():
    migrations = [rel.replace("\\", "/") for rel in verified_files() if rel.startswith("migrations\\")]
    assert any(re.fullmatch(rf"migrations/{CURRENT_SCHEMA_TARGET:04d}_[\w.-]+\.sql", rel) for rel in migrations), (
        f"installer/verify_install.ps1 must name migration {CURRENT_SCHEMA_TARGET:04d} "
        f"(scripts/install_receipt/constants.py CURRENT_SCHEMA_TARGET)")
    assert {f"migrations/{name}" for name in NEW_IN_321["migrations"]} <= set(migrations)
    stale = [rel for rel in migrations if not (ROOT / rel).is_file()]
    assert not stale, stale


@needs_powershell
def test_install_check_passes_the_current_layout_and_agrees_with_the_build_check(tmp_path):
    code, log = run_verify(tmp_path)
    assert code == 24, log  # past every file check; the placeholder deno.exe cannot run
    assert "MISSING" not in log
    found = re.search(r"payload references present: (\d+) uoink_core modules, (\d+) dashboard files", log)
    assert found, log
    stage = fake_tree(tmp_path / "stage")
    done = run_checker(tmp_path, stage, fake_receipt(tmp_path / "receipt"))
    assert f"{found.group(1)} uoink_core modules, {found.group(2)} dashboard files" in done.stdout


@needs_powershell
@pytest.mark.parametrize("module", CORE_MODULES)
def test_install_check_fails_without_each_uoink_core_module(tmp_path, module):
    code, log = run_verify(tmp_path, drop=(f"uoink_core/{module}.py",))
    assert code == 25, log
    assert [s.split("MISSING ")[1] for s in log.splitlines() if "MISSING " in s] == [
        f"payload file: uoink_core\\{module}.py"]


@needs_powershell
@pytest.mark.parametrize("name", DASHBOARD_FILES)
def test_install_check_fails_without_each_dashboard_file(tmp_path, name):
    code, log = run_verify(tmp_path, drop=(f"assets/dashboard/{name}",))
    assert code == 25, log
    assert [s.split("MISSING ")[1] for s in log.splitlines() if "MISSING " in s] == [
        f"payload file: assets\\dashboard\\{name}"]


@needs_powershell
@pytest.mark.parametrize("name", NEW_IN_321["migrations"])
def test_install_check_fails_without_each_321_migration(tmp_path, name):
    code, log = run_verify(tmp_path, drop=(f"migrations/{name}",))
    assert code == 23, log
    assert f"MISSING bundled file: migrations\\{name}" in log


@needs_powershell
@pytest.mark.parametrize(("path", "directory", "status"), [
    ("uoink_core/__init__.py", False, 25),
    ("assets/dashboard/workbench.js", True, 25),
    ("migrations/0046_connected_library.sql", True, 23),
])
def test_install_needs_a_package_and_actual_files(tmp_path, path, directory, status):
    code, log = run_verify(tmp_path, drop=(path,), directory=directory)
    assert code == status, log
    assert "MISSING" in log and path.replace("/", "\\") in log
