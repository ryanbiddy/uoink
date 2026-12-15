"""The C22 receipt kit's schema target must track the newest migration.

The kit's replay scenarios only run on Windows (about 90 minutes of CI), so a
stale CURRENT_SCHEMA_TARGET used to surface late. This check runs everywhere.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from install_receipt.constants import CURRENT_SCHEMA_TARGET, LEGACY_SCHEMA_VERSION  # noqa: E402
from install_receipt.launcher import inventory_installed  # noqa: E402


def _numbered_migrations() -> dict[str, int]:
    migrations = {
        path.relative_to(ROOT).as_posix(): int(match.group(1))
        for path in (ROOT / "migrations").glob("*.sql")
        if (match := re.match(r"(\d{4})_", path.name))
    }
    assert migrations, "no numbered migrations found"
    return migrations


def test_schema_target_matches_newest_migration():
    newest = max(_numbered_migrations().values())
    assert CURRENT_SCHEMA_TARGET == newest, (
        f"scripts/install_receipt/constants.py CURRENT_SCHEMA_TARGET is "
        f"{CURRENT_SCHEMA_TARGET} but the newest migration is {newest:04d}; "
        f"bump it with the migration"
    )


def test_receipt_lists_upgrade_migrations_even_when_the_install_is_empty(tmp_path):
    files = inventory_installed(tmp_path)["files"]
    listed = {name for name in files if name.startswith("migrations/") and name.endswith(".sql")}
    migrations = _numbered_migrations()
    upgrades = {name for name, version in migrations.items() if version > LEGACY_SCHEMA_VERSION}
    missing = upgrades - listed
    stale = listed - migrations.keys()
    assert not missing, f"Missing from inventory_installed: {sorted(missing)}"
    assert not stale, f"No matching migration on disk: {sorted(stale)}"
    for name in listed:
        assert files[name]["present"] is False, name

    # An installed upgrade must change the receipt, even if all the others are absent.
    sample = min(upgrades)
    path = tmp_path / sample
    path.parent.mkdir(exist_ok=True)
    path.write_bytes((ROOT / sample).read_bytes())
    assert inventory_installed(tmp_path)["files"][sample]["present"] is True
