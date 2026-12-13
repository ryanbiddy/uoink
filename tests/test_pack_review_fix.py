"""Portable exports do not disclose alternate private IP spellings or lose type names."""
import socket

import pytest

import library_pack as pack
from library_resources import LibraryReader
from test_shelf_audit import library, save


@pytest.mark.parametrize("host", ["127.1", "0177.0.0.1", "127.00.00.01", "10.1", "192.168.1",
                                  "0x7f.1", "0x7f000001", "2130706433", "169.254.1", "172.16.1"])
def test_alternate_private_ips_are_not_exported(host, monkeypatch, tmp_path):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: pytest.fail("export must not resolve DNS"))
    reader = LibraryReader(None, data_root=tmp_path)
    text = pack._clean(f"Bare http://{host}/private and [secret](http://{host}/hidden). "
                       "Keep https://example.test/guide and https://8.8.8.8/dns.", {}, reader)
    assert host not in text
    assert "secret" in text
    assert "https://example.test/guide" in text and "https://8.8.8.8/dns" in text


def test_flat_export_keeps_programming_types_and_strips_html(library, tmp_path):
    corpus, _ = save(library, "page_types", kind="page", metadata={"has_body": True})
    corpus.write_text("# Types\n\nUse vector<int>, List<T> and Map<String, Integer>. "
                      "<strong>Readable words</strong> <script>alert(1)</script>\n", encoding="utf-8")
    result = pack.pack_library(shelf="Research", output=tmp_path / "types", flat=True)
    assert result["ok"] is True
    text = ((tmp_path / "types") / result["files"][0]["name"]).read_text(encoding="utf-8")
    for name in ("vector<int>", "List<T>", "Map<String, Integer>"):
        assert name in text
    assert "Readable words" in text
    assert "<script>" not in text and "<strong>" not in text
