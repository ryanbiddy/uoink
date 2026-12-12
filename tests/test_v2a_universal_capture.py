"""V-2a -- universal "paste a URL to uoink" capture.

Run: python tests/test_v2a_universal_capture.py  (also collected by pytest)

Covers the detection brain (server._classify_capture_url), the GET /detect
route that exposes it, and the dashboard wiring that routes each detected
source to the right existing capture endpoint.

Red on unpatched main: _classify_capture_url doesn't exist and GET /detect
404s.

Detection reuses the validators that already ship (_normalize_youtube_url,
_normalize_playlist_url, _normalize_twitter_url,
reddit_extractor.is_reddit_thread_url, _normalize_any_url), so the chip can
never claim a source the capture route would reject.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = (ROOT / "assets" / "dashboard" / "index.html").read_text(
    encoding="utf-8")

_PORT = 0


def _assert(cond, msg):
    if not cond:
        raise AssertionError(msg)


# ---- classifier unit coverage --------------------------------------------

def test_classifier_routes_each_source():
    cases = {
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ":
            ("youtube_video", "/extract", "url"),
        "https://youtu.be/dQw4w9WgXcQ?si=track":
            ("youtube_video", "/extract", "url"),
        "https://www.youtube.com/playlist?list=PLabcdEFGH12345678":
            ("youtube_playlist", "/playlist/start", "url"),
        "https://x.com/ryanbiddy/status/1790000000000000000":
            ("x_video", "/extract/x", "url"),
        "https://twitter.com/i/status/1790000000000000000":
            ("x_video", "/extract/x", "url"),
        "https://www.reddit.com/r/python/comments/abc123/some_title/":
            ("reddit_thread", "/extract/reddit", "url"),
        "https://feeds.megaphone.fm/vergecast":
            ("podcast_feed", "/podcasts/feeds", "feed_url"),
        "https://example.com/podcast/feed.xml":
            ("podcast_feed", "/podcasts/feeds", "feed_url"),
        "https://arstechnica.com/some/article/":
            ("web_page", "/extract/page", "url"),
    }
    for url, (source, endpoint, key) in cases.items():
        r = server._classify_capture_url(url)
        _assert(r["ok"] is True, f"{url} should be supported: {r}")
        _assert(r["source"] == source,
                f"{url} -> {r['source']} expected {source}")
        _assert(r["endpoint"] == endpoint,
                f"{url} endpoint {r['endpoint']} expected {endpoint}")
        _assert(r["payload_key"] == key,
                f"{url} payload_key {r['payload_key']} expected {key}")
        _assert(r["canonical"], f"{url} should carry a canonical form: {r}")
    print("ok  every supported source routes to its existing endpoint")


def test_classifier_video_wins_over_playlist():
    # A watch URL that also carries a list= is a video (they're watching
    # one), not a playlist add.
    r = server._classify_capture_url(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLabcdEFGH12345678")
    _assert(r["source"] == "youtube_video",
            f"watch+list should be a video: {r}")
    print("ok  watch?v=...&list=... is a single video, not a playlist")


def test_page_detection_describes_the_save_before_site_permissions_are_checked():
    result = server._classify_capture_url("https://science.nasa.gov/moon/formation/")
    assert result["source"] == "web_page" and result["endpoint"] == "/extract/page"
    # The URL alone does not say whether the owner requires a site list.
    note = result["note"].lower()
    assert "allowed sites" not in note and "allow this site" not in note
    assert "article" in note and "source link" in note


def test_classifier_x_routes_to_text_capture_and_is_honest():
    # M-3: X text/thread capture shipped this release, so the dashboard box
    # must route an X link to /extract/x (the same path the extension uses)
    # and must NOT claim the feature "isn't supported yet".
    r = server._classify_capture_url(
        "https://x.com/ryanbiddy/status/1790000000000000000")
    _assert(r["endpoint"] == "/extract/x",
            f"X must route to the text+thread path: {r}")
    note = (r.get("note") or "").lower()
    _assert("isn't supported" not in note and "not supported" not in note,
            f"X note must not claim the shipped feature is unsupported: {r}")
    _assert("text" in note,
            f"X note must tell the truth that post text is captured: {r}")
    print("ok  X detection routes to /extract/x and is honest about text")


def test_classifier_unsupported_is_honest_not_an_error():
    for bad in ("ftp://evil.com/x", "javascript:alert(1)", "not a url", ""):
        r = server._classify_capture_url(bad)
        _assert(r["ok"] is False, f"{bad!r} should not be supported: {r}")
        _assert(r["endpoint"] is None, f"{bad!r} has no endpoint: {r}")
    unsup = server._classify_capture_url("ftp://evil.com/x")
    _assert("not a supported source" in (unsup["label"] or "").lower(),
            f"unsupported label must be plain: {unsup}")
    print("ok  unsupported URLs answer honestly instead of failing weird")


# ---- GET /detect route ----------------------------------------------------

def _get(path, token=True):
    headers = {"X-Uoink-Token": server.TOKEN} if token else {}
    req = urllib.request.Request(
        f"http://127.0.0.1:{_PORT}{path}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


@contextmanager
def _server():
    global _PORT
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    _PORT = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield
    finally:
        httpd.shutdown()


def test_detect_route_classifies():
    with _server():
        status, res = _get(
            "/detect?url=" + urllib.parse.quote(
                "https://www.reddit.com/r/python/comments/abc/x/"))
        _assert(status == 200, f"/detect must exist (red on main 404): {status}")
        _assert(res.get("source") == "reddit_thread"
                and res.get("endpoint") == "/extract/reddit",
                f"reddit routed: {res}")

        status, res = _get(
            "/detect?url=" + urllib.parse.quote(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
        _assert(res.get("ok") is True and res.get("endpoint") == "/extract",
                f"youtube routed: {res}")

        # Unsupported is a valid 200 answer, not an HTTP error.
        status, res = _get("/detect?url=" + urllib.parse.quote("ftp://x/y"))
        _assert(status == 200 and res.get("ok") is False,
                f"unsupported answers 200 ok:false: {status} {res}")
    print("ok  GET /detect classifies and answers 200 for unsupported")


def test_detect_route_token_gated():
    with _server():
        status, _res = _get("/detect?url=https://x.com/a/status/1", token=False)
        _assert(status in (401, 403), f"detect must be token-gated: {status}")
    print("ok  GET /detect is token-gated")


def test_detect_reports_page_permission_without_capturing(tmp_path, monkeypatch):
    import index as index_mod
    import page_extractor

    idx = index_mod.Index.open(tmp_path / "index.db")
    monkeypatch.setattr(server, "_get_index", lambda: idx)
    # 3.20: the listed-sites rule is now a setting (default: public pages).
    monkeypatch.setattr(page_extractor, "_settings_reader", lambda: {"page_capture_sites": "listed"})
    def forbidden(*_args, **_kwargs):
        raise AssertionError("detection must not capture")
    monkeypatch.setattr(page_extractor, "extract_page", forbidden)
    try:
        with _server():
            url = "https://www.example.com/post"
            path = "/detect?url=" + urllib.parse.quote(url)
            before = page_extractor.list_allowed(idx)
            code, result = _get(path)
            assert code == 200 and result["ok"]
            assert result["needs_allow"] is True
            assert page_extractor.list_allowed(idx) == before
            page_extractor.add_allowed(idx, "*.example.com")
            code, result = _get(path)
            assert code == 200 and result["needs_allow"] is False
            _, other = _get("/detect?url=https://example.com.evil.test/post")
            assert other["needs_allow"] is True
            _, video = _get("/detect?url=https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            assert "needs_allow" not in video
    finally:
        idx.close()


# ---- dashboard wiring -----------------------------------------------------

def test_dashboard_has_universal_capture_box():
    for marker in (
        'id="universalCapture"',
        'id="universalCaptureInput"',
        'id="universalCaptureChip"',
        'id="universalCaptureButton"',
        'id="universalCaptureNote"',
        'data-focus-library-box>Paste a link</button>',
    ):
        _assert(marker in DASHBOARD, f"dashboard missing {marker}")
    print("ok  universal capture box + empty-state entry present")


def test_dashboard_detects_and_routes_by_endpoint():
    _assert("/detect?url=" in DASHBOARD,
            "dashboard must call GET /detect for detection")
    _assert("runUniversalCapture" in DASHBOARD
            and "universalState.endpoint" in DASHBOARD,
            "dashboard must route the capture off the detected endpoint")
    # A second paste may change the detector while the first POST is in flight.
    handler = DASHBOARD.split("async function runUniversalCapture() {", 1)[1].split("\n    }", 1)[0]
    snapshot = handler.index("const endpoint = universalState.endpoint;")
    submit = handler.index("data = await authFetch(endpoint, {")
    _assert(snapshot < submit and 'method: "POST"' in handler[submit:submit + 120],
            "capture must POST to the detected endpoint saved at submission")
    _assert("feed_url" in DASHBOARD,
            "podcast feed uses the feed_url payload key")
    print("ok  dashboard routes each source to its detected endpoint")


def test_dashboard_x_video_only_copy_is_honest():
    # The honesty copy is server-owned (the note travels with detection),
    # so the box shows exactly what the classifier says.
    _assert("universalCaptureNote" in DASHBOARD
            and "result.note" in DASHBOARD,
            "dashboard must render the server detection note verbatim")
    print("ok  dashboard renders the honest per-source note")


def test_sources_and_settings_open_with_one_heading_and_visible_actions():
    for tab in ("sources", "settings"):
        start = DASHBOARD.split(f'id="tab-{tab}"', 1)[1]
        heading = start.split('<div class="page-head">', 1)[1].split("</div>", 1)[0]
        assert f"<h1>{tab.title()}</h1>" in heading
        assert 'class="eyebrow"' not in heading
    sources = DASHBOARD.split('id="tab-sources"', 1)[1].split('id="tab-settings"', 1)[0]
    assert "capture surfaces" not in sources
    capture = sources.split('id="universalCapture"', 1)[1].split("</div>", 1)[0]
    assert 'placeholder="https://…"' in capture
    assert "YouTube" in capture and "Reddit" in capture and "public web pages" in capture
    assert "Nothing gets captured until you click Uoink it." in sources
    assert "25" in sources and "10 starts per UTC day" in sources
    assert "off by default" in sources


def test_new_copy_has_no_em_dashes():
    # Voice DNA: no em dashes in user-facing copy. Check the strings we added.
    for snippet in ("Uoink anything", "Paste a link",
                    "Detection runs as you paste"):
        idx = DASHBOARD.find(snippet)
        _assert(idx != -1, f"expected copy present: {snippet}")
    # No em dash or en dash in the universal-capture block.
    block = DASHBOARD.split('id="universalCapture"', 1)[1].split(
        'id="getExtensionCard"', 1)[0]
    _assert("—" not in block and "–" not in block,
            "no em/en dashes in the universal capture copy")
    print("ok  new copy respects Voice DNA (no em dashes)")


def main():
    for fn in (
        test_classifier_routes_each_source,
        test_classifier_video_wins_over_playlist,
        test_classifier_x_routes_to_text_capture_and_is_honest,
        test_classifier_unsupported_is_honest_not_an_error,
        test_detect_route_classifies,
        test_detect_route_token_gated,
        test_dashboard_has_universal_capture_box,
        test_dashboard_detects_and_routes_by_endpoint,
        test_dashboard_x_video_only_copy_is_honest,
        test_new_copy_has_no_em_dashes,
    ):
        fn()
    print("\nALL V-2A UNIVERSAL CAPTURE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
