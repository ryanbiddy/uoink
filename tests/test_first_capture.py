"""What a new person meets between install and the first saved video."""
from __future__ import annotations

import ast
import json
import re
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import capture_queue  # noqa: E402
import server  # noqa: E402
import uoink_browser  # noqa: E402
import uoink_splash  # noqa: E402
from tests.mcp_wire import StdioClient, isolated_env, initialize_request, rpc  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = (ROOT / "assets" / "dashboard" / "index.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/", "youtube.com", "https://www.youtube.com/@mkbhd",
    "https://www.youtube.com/@mkbhd/videos", "https://www.youtube.com/channel/UCBJycsmduvYEL83R_U4JriQ",
    "https://www.youtube.com/results?search_query=cats", "https://m.youtube.com/feed/subscriptions",
    "https://www.youtube.com/feed/history", "https://www.youtube.com/watch",
    "https://music.youtube.com/search?q=test",
])
def test_a_youtube_page_that_is_not_a_video_says_so(url):
    result = server._classify_capture_url(url)
    assert result["ok"] is False and result["source"] == "unsupported" and result["endpoint"] is None
    assert "not a video" in result["note"] and "address bar" in result["note"]


@pytest.mark.parametrize(("url", "source"), [
    ("https://www.youtube.com/live/jNQXAC9IVRw?feature=share", "youtube_video"),
    ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "youtube_video"),
    ("https://youtu.be/jNQXAC9IVRw?si=abc", "youtube_video"),
    ("https://www.youtube.com/shorts/jNQXAC9IVRw", "short_video"),
    ("https://www.youtube.com/playlist?list=PLabcdEFGH12345678", "youtube_playlist"),
    ("https://www.youtube.com/feeds/videos.xml?channel_id=UCBJycsmduvYEL83R_U4JriQ", "podcast_feed"),
    ("https://www.youtube.com/post/UgkxAbCdEf", "web_page"),
    ("https://notyoutube.com/@mkbhd", "web_page"),
    ("https://music.youtube.com/watch?v=jNQXAC9IVRw", "web_page"),
])
def test_links_that_do_save_keep_their_route(url, source):
    result = server._classify_capture_url(url)
    assert result["ok"] is True and result["source"] == source


def test_a_live_link_is_the_same_video_as_its_watch_link():
    assert server._classify_capture_url("https://www.youtube.com/live/jNQXAC9IVRw")["canonical"] \
        == "https://www.youtube.com/watch?v=jNQXAC9IVRw"


OFFLINE = (
    "ERROR: [youtube] jNQXAC9IVRw: Unable to download API page: [Errno 11001] getaddrinfo failed",
    "ERROR: [youtube] jNQXAC9IVRw: Unable to download webpage: Failed to resolve 'www.youtube.com'",
    "ERROR: [youtube] jNQXAC9IVRw: Unable to download webpage: [Errno -3] Temporary failure in name resolution",
    "ERROR: [youtube] jNQXAC9IVRw: Unable to download webpage: ('Unable to connect to proxy', NewConnectionError())",
)


@pytest.mark.parametrize("line", OFFLINE)
def test_no_connection_is_named_in_the_reply(line):
    assert server._plain_error_from_text(line) \
        == "Uoink couldn't reach YouTube. Check your internet connection, then try again."


def test_a_name_lookup_that_fails_before_the_download_is_named_too(monkeypatch):
    def offline(*_args, **_kwargs):
        raise socket.gaierror(11001, "getaddrinfo failed")
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    with pytest.raises(Exception) as caught:
        server._fetch_metadata("https://www.youtube.com/watch?v=jNQXAC9IVRw")
    assert server.friendly_error(caught.value) \
        == "Uoink couldn't reach the source. Check your internet connection, then try again."


def test_the_dashboard_names_the_same_connection_failures():
    source = (ROOT / "server.py").read_text(encoding="utf-8")
    helper = ast.get_source_segment(source, next(
        node for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name == "_plain_error_from_text"))
    signals = re.search(r"signal in lower for signal in \(\s*(\"getaddrinfo\".*?)\)\)", helper, re.S)[1]
    page = re.search(r"\[(\"getaddrinfo\".*?)\]\.some", DASHBOARD, re.S)[1]
    assert json.loads(f"[{' '.join(signals.split())}]") == json.loads(f"[{' '.join(page.split())}]")
    assert "Uoink couldn't reach ${source.replace" in DASHBOARD


@pytest.mark.parametrize("line", [
    "ERROR: [youtube] a: HTTP Error 403: Forbidden", "ERROR: [youtube] a: Unable to download webpage: HTTP Error 500"])
def test_a_refusal_is_not_called_a_connection_problem(line):
    assert "internet connection" not in server._plain_error_from_text(line)


@pytest.mark.parametrize("reason", ["busy", "pace", "rate_limited", "bot_check", "something_new"])
def test_a_waiting_save_explains_itself_and_keeps_its_code(reason):
    wait = capture_queue.PacerWait(reason, 5)
    assert wait.reason == reason
    assert reason not in str(wait).split() and "_" not in str(wait)
    assert str(wait).endswith(".") and "wait" in str(wait).lower()


@pytest.mark.parametrize(("screen", "corner"), [((2560, 1440), (960, 475)), ((1280, 720), (320, 115)), ((600, 400), (0, 0))])
def test_setup_opens_in_the_middle_of_the_screen(screen, corner):
    assert uoink_splash._centered(*screen) == corner


def test_open_it_shows_the_saved_item_and_leaves_setup_open(monkeypatch):
    opened = []
    monkeypatch.setattr(uoink_splash, "_spawn_dashboard", opened.append)
    api = uoink_splash.JsApi()
    assert api.open_item("jNQXAC9IVRw") and api.open_item("a/b#c") and api.open_item("")
    assert [url.split("/dashboard")[1] for url in opened] == ["#item/jNQXAC9IVRw", "#item/a%2Fb%23c", ""]
    assert api._dismissed is False
    import uoink_dashboard
    assert all(uoink_dashboard._allowed_url(url) for url in opened)


def test_the_mac_helper_opens_the_same_item(monkeypatch, tmp_path):
    # The splash posts the item id; the helper builds the same address.
    sent = []
    (tmp_path / "token.txt").write_text("fixture", encoding="utf-8")
    monkeypatch.setattr(uoink_splash.sys, "platform", "darwin")
    monkeypatch.setattr(uoink_splash, "_data_root", lambda: tmp_path)
    import _platform
    monkeypatch.setattr(_platform, "app_state_path", lambda _here, root, name: root / name)

    class Reply:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self, *_): return b'{"ok": true}'

    monkeypatch.setattr(uoink_splash.urllib.request, "urlopen",
                        lambda request, timeout: sent.append(json.loads(request.data)) or Reply())
    uoink_splash.JsApi().open_item("a/b#c")
    assert sent == [{"settings": False, "item": "a/b#c", "connect_ai": False}]
    monkeypatch.setattr(uoink_splash.sys, "platform", "win32")

    launched = []
    monkeypatch.setattr(server.sys, "platform", "win32")
    monkeypatch.setattr(server.subprocess, "Popen", lambda command, **_: launched.append(command))
    assert server._spawn_dashboard_window(reason="test", item="a/b#c")
    assert launched[0][2].endswith("/dashboard#item/a%2Fb%23c")


def test_app_windows_turn_the_text_menu_on(monkeypatch):
    settings = SimpleNamespace(AreDefaultContextMenusEnabled=False)
    seen = []

    class EdgeChrome:
        def on_webview_ready(self, sender, args):
            seen.append(args.IsSuccess)

    for name in ("webview", "webview.platforms"):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace(__path__=[]))
    monkeypatch.setitem(sys.modules, "webview.platforms.edgechromium", SimpleNamespace(EdgeChrome=EdgeChrome))
    monkeypatch.setattr(uoink_browser.sys, "platform", "win32")
    assert uoink_browser.allow_text_menu() is True
    sender = SimpleNamespace(CoreWebView2=SimpleNamespace(Settings=settings))
    EdgeChrome().on_webview_ready(sender, SimpleNamespace(IsSuccess=False))
    assert settings.AreDefaultContextMenusEnabled is False
    EdgeChrome().on_webview_ready(sender, SimpleNamespace(IsSuccess=True))
    assert settings.AreDefaultContextMenusEnabled is True and seen == [False, True]
    monkeypatch.setitem(sys.modules, "webview.platforms.edgechromium", None)
    assert uoink_browser.allow_text_menu() is False
    for path in ("uoink_splash.py", "uoink_dashboard.py"):
        source = (ROOT / path).read_text(encoding="utf-8")
        assert source.rindex("allow_text_menu()") < source.rindex("webview.create_window(")


def test_reader_lists_each_most_replayed_time_once():
    start = DASHBOARD.index("    function readerReplayHtml(")
    body = DASHBOARD[start:DASHBOARD.index("\n    }\n", start) + 7]
    script = """const storedTime = v => Number.isFinite(v) ? v : null;
const readerClock = s => `0:${String(Math.floor(s)).padStart(2, "0")}`;
""" + body + """
const html = readerReplayHtml([0, 0.2, 0.4, 7, 7.1].map(s => ({start_seconds: s, end_seconds: s + 0.2})));
console.log(JSON.stringify([...html.matchAll(/>(0:\\d\\d)</g)].map(m => m[1])));"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["0:00", "0:07"]


def _stdio(env, tmp_path):
    client = StdioClient([sys.executable, "-B", str(ROOT / "uoink_mcp.py")], cwd=tmp_path, env=env, timeout=60)
    client.send(initialize_request("2025-11-25"))
    assert "result" in client.wait_for(1)
    client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return client


def test_an_ai_app_connected_before_the_first_save_sees_an_empty_library(tmp_path):
    env = isolated_env(tmp_path)
    client = _stdio(env, tmp_path)
    try:
        client.send(rpc(2, "resources/list"))
        listed = client.wait_for(2)
        assert "error" not in listed, listed
        assert listed["result"]["resources"] == []
    finally:
        client.close()
    # Looking must not make a database. An empty one here would stop the helper
    # from moving an older Yoink library over (migrate_install), and could race
    # a restore or the helper's own first start.
    assert not list(Path(env["UOINK_ISOLATED_PROFILE"]).glob("index.db*"))


def test_a_library_that_went_missing_is_still_reported(tmp_path):
    # Only a library that never existed starts empty.
    env = isolated_env(tmp_path)
    profile = Path(env["UOINK_ISOLATED_PROFILE"])
    (profile / "index.db.corrupt-20260101-000000-abc").mkdir()
    client = _stdio(env, tmp_path)
    try:
        client.send(rpc(2, "resources/list"))
        assert client.wait_for(2)["error"]["data"]["error"]["code"] == "library_unavailable"
    finally:
        client.close()
    assert not (profile / "index.db").exists()
