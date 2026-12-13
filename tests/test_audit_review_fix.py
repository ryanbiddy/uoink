"""A bad indexed root path does not discard the rest of a shelf audit."""
import json
from pathlib import Path

import library_lookup as lookup
import uoink_cli
from test_shelf_audit import library, save


def test_configured_root_is_incomplete_and_other_items_survive(library, capsys):
    root, output, db = library
    save(library, "bad", kind="note")
    good, good_sidecar = save(library, "good", kind="note")
    (root / "outside-capture-secret.bin").write_bytes(b"x" * 100000)
    with db.write_transaction() as conn:
        conn.execute("UPDATE yoinks SET corpus_path=?,sidecar_path=? WHERE video_id='bad'", (str(output), str(output)))
    result = lookup.audit_library()
    assert result["ok"] and result["total"] == 2 and result["size_complete"] is False
    items = {item["item_id"]: item for item in result["items"]}
    assert items["bad"]["size_bytes"] == 0 and items["bad"]["size_complete"] is False
    assert items["good"]["size_complete"] is True
    assert result["size_bytes"] == good.stat().st_size + good_sidecar.stat().st_size
    assert uoink_cli.main(["audit"]) == 0
    assert json.loads(capsys.readouterr().out)["size_complete"] is False
