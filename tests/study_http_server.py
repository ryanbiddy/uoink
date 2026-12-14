"""Launch the product handler without resident jobs, installers or external access."""
import json
import os
from pathlib import Path
import sys
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
assert Path(os.environ["UOINK_ISOLATED_PROFILE"]).resolve() == Path.cwd() / "profile"
assert os.environ["UOINK_ISOLATED_PORT"] != "5179"


def protect(event, args):
    if event == "socket.connect" and args[1][0] not in ("127.0.0.1", "::1"):
        print("Unexpected network access", file=sys.stderr)
        raise RuntimeError("Offline browser fixture")
    if event == "socket.getaddrinfo" and args[0] not in (None, "127.0.0.1", "::1", "localhost"):
        print("Unexpected network access", file=sys.stderr)
        raise RuntimeError("Offline browser fixture")


sys.addaudithook(protect)
import server
from uoink_core import workbench

assert server.DATA_ROOT == Path.cwd() / "profile"
assert server.PORT == int(os.environ["UOINK_ISOLATED_PORT"])
with ThreadingHTTPServer(("127.0.0.1", server.PORT), server.Handler) as httpd:
    worker = threading.Thread(target=httpd.serve_forever, daemon=True)
    worker.start()
    print(json.dumps({"jsonrpc": "2.0", "method": "fixture/ready",
                      "params": {"port": httpd.server_port}}), flush=True)
    try:
        sys.stdin.read()
    finally:
        httpd.shutdown()
        worker.join(timeout=5)
        workbench.close()
