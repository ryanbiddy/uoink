"""Public HTTP admission and redirects with the in-memory DNS and socket fixtures."""
import http.client
import urllib.parse
import urllib.request

import pytest

import source_subscriptions as ss
from test_sec_ssrf import dialer, network  # noqa: F401 (pytest fixtures)


def test_check_url_does_not_construct_a_connection(monkeypatch, network):
    def unexpected_connection(*args, **kwargs):
        pytest.fail("URL admission must not construct an HTTP connection")

    monkeypatch.setattr(http.client, "HTTPConnection", unexpected_connection)
    url = "https://Docs.Example.:8443/guide?part=2"
    assert ss.check_public_http_url(url) == url
    assert network.lookups == ["Docs.Example."]


def test_every_request_uses_rebuilt_authority_and_preserves_selector(
        monkeypatch, network, dialer):
    seen = []

    class RecordingRequest(urllib.request.Request):
        def __init__(self, url, *args, **kwargs):
            seen.append(url)
            super().__init__(url, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "Request", RecordingRequest)
    first = "/a%2Fb;v=1?k=one&k=&next=https%3A%2F%2Fother.example"
    last = "//files/x;v=2?sig=a%2Bb%3D&flag"
    dialer.replies[("Docs.Example.", first)] = (
        302, {"Location": f"https://Cdn.Example:08443{last}#section"}, b"")
    final = ss.resolve_public_http_url(f"HTTP://Docs.Example.:08080{first}")

    assert final == f"https://Cdn.Example:8443{last}"
    assert {urllib.parse.urlsplit(url).netloc for url in seen} == {
        "Docs.Example.:8080", "Cdn.Example:8443"}
    assert network.lookups == ["Docs.Example.", "Cdn.Example"]
    assert [(d.host, d.port, d.sni, d.targets) for d in dialer.dials] == [
        ("Docs.Example.", 8080, None, [first]),
        ("Cdn.Example", 8443, "Cdn.Example", [last])]
    assert all(d.validated for d in dialer.dials)


@pytest.mark.parametrize("hop", ["initial", "redirect"])
def test_request_authority_must_match_including_port(hop, monkeypatch, network, dialer):
    class RewritingRequest(urllib.request.Request):
        def _parse(self):
            super()._parse()
            if self.host == "docs.example:443" and self.selector == "/guide":
                self.host = "docs.example:8443"

    monkeypatch.setattr(urllib.request, "Request", RewritingRequest)
    target = "https://docs.example:443/guide"
    dialer.replies[("start.example", "/")] = (302, {"Location": target}, b"")
    with pytest.raises(ss.ServiceError, match="Non-canonical URL hosts"):
        ss.public_http_open(target if hop == "initial" else "https://start.example/")
    assert [d.host for d in dialer.dials] == ([] if hop == "initial" else ["start.example"])


@pytest.mark.parametrize("selector", ["/a;?", "/a/;x;?flag&", "?q=1&q=2"])
def test_selector_keeps_empty_delimiters_and_query_order(selector, network, dialer):
    url = "https://docs.example" + selector
    assert ss.resolve_public_http_url(url) == url
    assert dialer.dials[0].targets == [("/" if selector.startswith("?") else "") + selector]
