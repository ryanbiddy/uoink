"""A reader that is refused still receives the refusal."""
import json
import socket
import threading
import time
from urllib.parse import urlsplit

import pytest

from test_connected_library import machines  # noqa: F401
from test_connected_transport import A, linked  # noqa: F401


def _late_body(service, headers, *, send_body=True):
    """Send the headers of a request, wait until the reader has answered, then send the body."""
    client = socket.socket()
    client.settimeout(8)
    client.connect(("127.0.0.1", service.port))
    body = json.dumps({"query": "river"}).encode()
    lines = dict({"Host": urlsplit(A).netloc, "Content-Type": "application/json",
                  "Content-Length": str(len(body))}, **headers)
    client.sendall(("POST /api/search HTTP/1.0\r\n" + "".join(
        "%s: %s\r\n" % line for line in lines.items()) + "\r\n").encode())
    time.sleep(0.3)
    began, answer = time.monotonic(), b""
    try:
        if send_body:
            client.sendall(body)
        while chunk := client.recv(65536):
            answer += chunk
    finally:
        client.close()
    return answer, time.monotonic() - began


@pytest.mark.parametrize("headers", [
    {"Tailscale-User-Login": "me"},  # No key.
    {"Authorization": "Bearer " + "A" * 43},  # Not through private Serve.
    {"Tailscale-User-Login": "me", "Authorization": "Bearer " + "A" * 43, "Host": "other.private.ts.net"},
])
def test_a_refusal_reaches_a_reader_whose_body_arrives_late(linked, headers):  # noqa: F811
    # The refusal is ready before the body is read. Closing at that point made
    # Windows reset the connection when the body arrived, and the reader got
    # an error in place of the answer.
    answer, _ = _late_body(linked[0], headers)
    head, _, body = answer.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.0 403 ") and json.loads(body)["code"] == "private_only"


def test_a_refused_reader_that_never_sends_its_body_is_let_go(linked):  # noqa: F811
    answer, waited = _late_body(linked[0], {"Tailscale-User-Login": "me"}, send_body=False)
    # The reader waited for the body, about two seconds, and then let go.
    assert answer.startswith(b"HTTP/1.0 403 ") and 1 < waited < 5
    # The listener still answers.
    assert _late_body(linked[0], {"Tailscale-User-Login": "me"})[0].startswith(b"HTTP/1.0 403 ")


def test_a_refused_reader_that_sends_its_body_a_byte_at_a_time_is_let_go(linked):  # noqa: F811
    # Two seconds is for the whole body, not for each piece of it. Eight slow
    # senders would otherwise hold every place the listener has, with no key.
    client = socket.socket()
    client.settimeout(15)
    client.connect(("127.0.0.1", linked[0].port))
    client.sendall(("POST /api/search HTTP/1.0\r\nHost: %s\r\nTailscale-User-Login: me\r\n"
                    "Content-Type: application/json\r\nContent-Length: 4000\r\n\r\n" % urlsplit(A).netloc).encode())
    stop = threading.Event()

    def trickle():
        try:
            while not stop.wait(0.3):
                client.sendall(b" ")
        except OSError:
            pass  # The reader let go.

    sender = threading.Thread(target=trickle, daemon=True)
    began, answer = time.monotonic(), b""
    sender.start()
    try:
        while chunk := client.recv(65536):
            answer += chunk
    except ConnectionError:
        pass  # Bytes that arrive after the reader let go can reset the connection.
    finally:
        waited = time.monotonic() - began
        stop.set()
        sender.join(5)
        client.close()
    assert answer.startswith(b"HTTP/1.0 403 ") and waited < 5
