"""Single-pass scheme and nested fence recognition on saved page and show input."""
import pytest

import page_dom_capture as dom
import show_capture as shows


@pytest.mark.parametrize("prefix", ["A+.-2", "x" * 480, "p&#9;kg", "pkg\\+ext"])
def test_decoded_footnote_scheme_is_not_a_plain_word(prefix):
    line = "[^note]: " + prefix + "&#58;item"
    assert dom.sanitize_markdown(line) == line.replace("]:", "\\]:")


@pytest.mark.parametrize("prefix", ["2a", "é", "a_b", "a/part", "x" * 480])
def test_plain_footnote_word_survives(prefix):
    line = "[^note]: " + prefix + "!"
    assert dom.sanitize_markdown(line) == line


def test_fence_prefix_consumes_only_whole_list_and_quote_markers():
    prefix = "> \t+ 123456789) - 2. " * 1200
    assert dom._fence_start(prefix + "~~~") == len(prefix)
    assert dom.sanitize_markdown(prefix + "~~~") == prefix + "\\~~~"
    for text in ("1234567890. ~~~", "1.~~~", "+~~~", "~~"):
        assert dom._fence_start(prefix + text) is None
        assert dom.sanitize_markdown(prefix + text) == prefix + text


def test_show_scheme_scanner_distinguishes_ports_and_bare_hosts():
    assert shows._has_scheme("A+.-2:example")
    assert shows._has_scheme("x" * 4096 + ":")
    for text in ("feed.example:8080/rss", "feed.example/path:name", "2a:item",
                 "a_b:item", "é:item", "x" * 4096):
        assert not shows._has_scheme(text)
