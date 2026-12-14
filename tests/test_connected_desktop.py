"""Desktop connected-library UI, offline in Chromium.

The browser test answers /workbench from a fake. This wrapper gives it reply
shapes and a document made by the real service on an isolated capture, so the
fake cannot drift from uoink_core/connected.py and connected_store.py.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import moments
from test_connected_library import VIDEO, capture, machines  # noqa: F401
from test_connected_transport import linked  # noqa: F401
from uoink_core import workbench

ROOT = Path(__file__).resolve().parents[1]


def test_manage_devices_and_connected_library_in_the_dashboard(machines, linked, tmp_path):  # noqa: F811
    if not os.environ.get("UOINK_PLAYWRIGHT_PATH") or not shutil.which("node"):
        pytest.skip("Supply UOINK_PLAYWRIGHT_PATH to run local browser acceptance.")
    assert workbench._reader is None
    idle = SimpleNamespace(DATA_ROOT=tmp_path / "inactive")
    code, off = workbench.dispatch(idle, {"group": "connected", "action": "status", "params": {}})
    assert code == 200
    assert not idle.DATA_ROOT.exists()
    service = linked[0]
    folder = capture(machines[0])
    (folder / "thumbnail.jpg").write_bytes(b"\xff\xd8\xff" + b"sample data" * 150)
    moments.add(machines[0].idx, VIDEO, 34)
    service.sync()
    service.manage("edit", {"item_id": VIDEO, "operation": "note", "value": "Plain <b>text</b> stays plain."})
    doc = service.manage("read", {"item_id": VIDEO})
    found = service.manage("search", {"query": ""})
    first = doc["media"][0]
    contract = {
        "off": [k for k in off if k != "ok"],
        "status": list(service.manage("status", {})),
        "invite": list(service.manage("invite", {"kind": "phone"})),
        "search": list(found),
        "summary": list(found["items"][0]),
        "read": list(doc),
        "media": list(service.manage("media", {"item_id": VIDEO, "device": first["device"], "key": first["key"]})),
        "edit": list(service.manage("edit", {"item_id": VIDEO, "operation": "pin", "value": 3})),
    }
    contract["enable"] = contract["status"]
    contract["disable"] = list(service.manage("disable", {"confirm": True}))
    assert "archive" in contract["disable"]
    # The fake's own synthetic save uses the same title, so rename the copy.
    payload = {"device": first["device"], "contract": contract,
               "documents": {"realcatalog01": dict(doc, title="Real catalog save")}}
    env = dict(os.environ, UOINK_QA_OUTPUT=os.environ.get("UOINK_QA_OUTPUT") or str(tmp_path / "screens"))
    proc = subprocess.run(["node", str(ROOT / "tests" / "js" / "connected_desktop_browser.mjs")], cwd=ROOT,
                          input=json.dumps(payload), text=True, encoding="utf-8", capture_output=True,
                          timeout=300, env=env)
    if proc.returncode == 77:
        pytest.skip("Browser not installed.")
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-3000:]
    assert "real-catalog" in proc.stdout
