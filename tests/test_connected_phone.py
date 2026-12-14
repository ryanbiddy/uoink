"""Phone acceptance against the product HTTP reader and a private local origin."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from test_connected_library import VIDEO, capture, machines
from test_connected_transport import A, linked
from uoink_core import connected


def test_shell_is_static_and_requires_private_proxy(machines, linked):
    import http.client
    a, b, proxy = linked
    for path, expected in [("/", 200), ("/phone.css", 200), ("/phone.js", 200), ("/offline.js", 200),
                           ("/dashboard", 404), ("/../server.py", 404), ("/?query=abc", 404),
                           ("/api/read", 404), ("/connected/device.json", 404)]:
        for allowed in [False, True]:
            c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=5)
            c.request("GET", path, headers={"Tailscale-User-Login": "owner"} if allowed else {})
            r = c.getresponse()
            assert r.status == (expected if allowed else 403)
            assert r.getheader("Cache-Control") == "no-store"
            assert r.getheader("Referrer-Policy") == "no-referrer"
            data = r.read()
            assert a.catalog.device.encode() not in data
            if expected == 200 and allowed:
                assert len(data) > 100
            c.close()


def test_phone_search_copy_and_explicit_offline_cache(machines, linked, monkeypatch):
    if not os.environ.get("UOINK_PLAYWRIGHT_PATH") or not shutil.which("node"):
        pytest.skip("Supply UOINK_PLAYWRIGHT_PATH to run local browser acceptance.")
    a, _, _ = linked
    capture(machines[0])
    a.sync()
    a.catalog.edit(VIDEO, "note", "Plain <b>text</b> stays plain.")
    original = connected._Reader._authorized_transport
    origin = "http://127.0.0.1:" + str(a.port)
    # A reverse proxy normally supplies identity and the public Origin. Keep
    # this fixture on loopback so that a real service worker can run offline.
    def forward(request):
        if request.headers.get("Origin") == origin:
            request.headers.replace_header("Origin", A)
        request.headers["Tailscale-User-Login"] = "owner"
        return original(request)
    monkeypatch.setattr(connected._Reader, "_authorized_transport", forward)
    for width, theme in [(320, "light"), (390, "dark"), (768, "light")]:
        payload = dict(url=a.manage("invite", {"kind": "phone"})["link"].replace(A, origin),
                       width=width, theme=theme)
        proc = subprocess.run(["node", str(Path(__file__).parent / "js" / "connected_phone_browser.mjs")],
                              timeout=65, input=json.dumps(payload), text=True, capture_output=True)
        if proc.returncode == 77:
            pytest.skip("Browser not installed.")
        assert proc.returncode == 0, proc.stderr[-2200:]
