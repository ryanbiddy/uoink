"""On Windows nothing else may listen on the helper's port while it runs."""
import http.server
import socket
import sys
import threading
import urllib.request

import pytest

import server

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows address reuse shares a live port")


@pytest.fixture
def normal_install(monkeypatch):
    monkeypatch.setattr(server._install_isolation, "current_binding", lambda *a, **k: None)


def _second_listener(port):
    other = socket.socket()
    try:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", port))
        other.listen(1)
        return True
    except OSError as error:
        assert error.winerror in (10013, 10048)
        return False
    finally:
        other.close()


def test_a_second_process_cannot_share_the_port(normal_install):
    with server._YoinkHTTPServer(("127.0.0.1", 0), server.Handler) as httpd:
        assert not _second_listener(httpd.server_port)


def test_helper_restarts_while_a_browser_keeps_its_connection(normal_install):
    first = server._YoinkHTTPServer(("127.0.0.1", 0), server.Handler)
    port = first.server_port
    worker = threading.Thread(target=first.serve_forever, args=(0.05,), daemon=True)
    worker.start()
    # An accepted connection whose request never finishes stays open.
    with socket.create_connection(("127.0.0.1", port), timeout=10) as held:
        held.sendall(b"GET /health HTTP/1.1\r\n")
        # The next answer proves the listener already accepted the one before it.
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10) as reply:
            assert reply.status == 200
        first.shutdown()
        first.server_close()
        held.settimeout(0.2)
        with pytest.raises(TimeoutError):  # still connected, not reset
            held.recv(1)
        server._YoinkHTTPServer(("127.0.0.1", port), server.Handler).server_close()


def test_startup_waits_for_a_closing_helper(normal_install, monkeypatch):
    closing = server._YoinkHTTPServer(("127.0.0.1", 0), server.Handler)
    monkeypatch.setattr(server, "PORT", closing.server_port)
    monkeypatch.setattr(server, "_existing_server_responds", lambda: False)
    threading.Timer(0.6, closing.server_close).start()
    server._bind_helper(False).server_close()


def test_startup_exits_when_another_helper_wins_the_port(normal_install, monkeypatch):
    with server._YoinkHTTPServer(("127.0.0.1", 0), server.Handler) as winner:
        monkeypatch.setattr(server, "PORT", winner.server_port)
        monkeypatch.setattr(server, "_existing_server_responds", lambda: True)
        with pytest.raises(SystemExit) as stopped:
            server._bind_helper(False)
    assert stopped.value.code == 0


def test_another_app_on_the_port_is_still_reported(normal_install, monkeypatch):
    clock = iter([0.0, 5.0, 10.0])
    monkeypatch.setattr(server, "time", type("Clock", (), {
        "monotonic": staticmethod(lambda: next(clock)), "sleep": staticmethod(lambda _s: None)}))
    monkeypatch.setattr(server, "_existing_server_responds", lambda: False)
    with socket.socket() as app:
        app.bind(("127.0.0.1", 0))
        app.listen(1)
        monkeypatch.setattr(server, "PORT", app.getsockname()[1])
        with pytest.raises(OSError):
            server._bind_helper(False)


@pytest.mark.parametrize("body, uoink", [
    (b"hello", False), (b'{"ok": true}', False), (b"[]", False),
    (b'{"ok": true, "pid": 7, "transcription_worker": {}}', True)])
def test_only_a_uoink_answer_counts_as_already_running(monkeypatch, body, uoink):
    class App(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), App) as app:
        threading.Thread(target=app.serve_forever, args=(0.05,), daemon=True).start()
        monkeypatch.setattr(server, "PORT", app.server_port)
        assert server._existing_server_responds() is uoink
        app.shutdown()
