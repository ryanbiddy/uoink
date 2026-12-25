"""On Windows nothing else may listen on the helper's port while it runs."""
import http.client
import socket
import sys
import threading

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
    except OSError:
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
    held = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        held.request("GET", "/brand/fonts/none")
        assert held.getresponse().read()
        first.shutdown()
        first.server_close()
        server._YoinkHTTPServer(("127.0.0.1", port), server.Handler).server_close()
    finally:
        held.close()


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
