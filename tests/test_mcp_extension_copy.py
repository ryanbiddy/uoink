"""Copying a saved item in the popup is an explicit request for its whole Markdown."""
import http.client
import json

import index
from tests.mcp_wire import HttpClient, ROOT
from tests.test_shelf_audit import save


def test_legacy_copy_button_and_agents_have_different_read_defaults(tmp_path, monkeypatch):
    root = tmp_path / "profile"
    output = root / "output"
    output.mkdir(parents=True)
    text = "Full clipboard text.\n" * 3400
    with index.Index.open(root / "index.db") as idx:
        corpus, _ = save((root, output, idx), "saved-video")
        corpus.write_bytes(text.encode())
    extension = "chrome-extension://"
    configured = "a" * 32
    monkeypatch.setenv("UOINK_EXTENSION_IDS", configured)
    store = json.loads((ROOT / "extension/store-config.json").read_text("utf-8"))["chrome_web_store_id"]
    assert store and store != configured
    with HttpClient(tmp_path) as child:
        def copy(origin=None, path="/mcp/v1/tools/call", *, token=HttpClient.TOKEN, **options):
            headers = {"Content-Type": "application/json", "X-Uoink-Token": token}
            if origin is not None:
                headers["Origin"] = origin
            params = {"name": "get_uoink_corpus", "arguments": {"slug": "saved-video", **options}}
            if path == "/mcp/v1":
                params = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
            c = http.client.HTTPConnection("127.0.0.1", child.port, timeout=15)
            try:
                c.request("POST", path, json.dumps(params), headers)
                response = c.getresponse()
                payload = json.loads(response.read())
                if response.status == 403:
                    assert "Full clipboard text" not in str(payload)
                    return {"denied": True}
                assert response.status == 200
                return payload["result"]["structuredContent"]
            finally:
                c.close()

        assert copy()["code"] == "full_required"
        assert copy(full=True)["corpus_md"] == text
        for ext in (extension + store, extension + configured, "moz-extension://" + configured):
            assert copy(ext, token="wrong") == {"denied": True}
            assert copy(ext, full=False)["code"] == "full_required"
            assert copy(ext, path="/mcp/v1")["code"] == "full_required"
            assert copy(ext, full=True)["corpus_md"] == text
            assert copy(ext).get("corpus_md") == text
        for other in ("null", "https://example.invalid", extension + configured + "a",
                      extension + configured + "/extra", "http://127.0.0.1:" + str(child.port)):
            answer = copy(other)
            assert answer.get("denied") or answer.get("code") == "full_required"
