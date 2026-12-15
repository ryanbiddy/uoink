"""Exercise the desktop owner surface without opening an installed app."""
import json
from io import BytesIO
from types import SimpleNamespace
from threading import Event, Thread

import pytest

from test_connected_library import VIDEO, capture, machines
from test_connected_transport import A


@pytest.fixture
def desk(machines, monkeypatch):
    import server
    from uoink_core import workbench
    from uoink_install_isolation import IsolationBinding
    machine = machines[0]
    capture(machine)
    # Hosted runners have no process-wide binding. The fixture's dashboard
    # and private reader must still use their own profile and loopback ports.
    binding = IsolationBinding(profile=machine.root, port=18121)
    monkeypatch.setattr(server, "_isolated_binding", lambda: binding)
    monkeypatch.setattr(server, "_get_index", lambda: machine.idx)
    monkeypatch.setattr(server, "_get_existing_index", lambda: machine.idx)
    monkeypatch.setattr(server, "TOKEN", "fixture")
    monkeypatch.setattr(server, "DATA_ROOT", machine.root)
    monkeypatch.setattr(server, "DESKTOP_ROOT", machine.root / "output")
    monkeypatch.setattr(server, "_get_youtube_pacer", lambda: SimpleNamespace(status=lambda: {}))
    monkeypatch.setattr(workbench, "_reader", None)
    import library_lookup
    monkeypatch.setattr(library_lookup, "sidecar_roots", lambda root: [root / "output"])
    origin = binding.base_url
    def request(group="connected", action="status", params=None, *, owner=origin, auth=True, raw=None, token="fixture"):
        handler = object.__new__(server.Handler)
        handler.path, handler.command = "/workbench", "POST"
        handler.server = SimpleNamespace(server_address=(binding.host, binding.port))
        doc = json.dumps({"group":group, "action":action, "params":params if params is not None else {}}).encode()
        payload = raw if raw is not None else doc
        handler.headers = {"Host":f"{binding.host}:{binding.port}","Sec-Fetch-Site":"same-origin",
                           "Content-Length":str(len(payload)),"Content-Type":"application/json"}
        if owner is not None:
            handler.headers["Origin"] = owner
        if auth:
            handler.headers["X-Uoink-Token"] = token
        handler.client_address = (binding.host, binding.port)
        handler.wfile, handler.rfile = BytesIO(), BytesIO(payload)
        handler.connection = SimpleNamespace(gettimeout=lambda: None, settimeout=lambda timeout: None)
        res = {}
        handler.send_response = lambda status: res.update(status=status)
        handler.send_header = lambda *args: None
        handler.end_headers = lambda: None
        handler.do_POST()
        return res["status"], json.loads(handler.wfile.getvalue())
    yield request
    workbench.close()


def test_rejects_missing_auth_and_non_dashboard_without_reading_a_library(desk):
    from uoink_core import workbench
    assert desk(auth=False)[0] == 403 and desk(token="wrong")[0] == 403
    for origin in (None, "", "null", "http://localhost:18121", "https://outside.test",
                   "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"):
        assert desk(owner=origin)[0] == 403
    assert desk(raw=b'{"group":"connected","group":"other"}')[0] == 400
    assert desk(raw=b" " * (1024*1024+1))[0] == 413
    assert desk(action="__dict__")[0] == 400
    assert desk(group="__dict__")[0] == 400
    assert desk(params=[])[0] == 400
    assert desk(group="system",action="doctor",params={"exec":"test"})[0] == 400
    assert desk()[1]["enabled"] is False
    assert workbench._reader is None


def test_script_input_reads_the_note_without_its_generated_metadata(desk, machines):
    import notes
    machine = machines[0]
    body = 'Camera one. “Light flashes at the breakwater.”'
    note_id = notes.persist_note(machine.idx, notes.build_note(body), data_root=machine.root / "output")
    status, doc = desk("review", "note", {"item_id": note_id})
    assert status == 200 and doc == {"ok": True, "text": body}
    for bad in ({"item_id": VIDEO}, {"item_id": "missing"}, {"item_id": note_id, "path": "elsewhere"}):
        assert desk("review", "note", bad)[0] == 400
    assert desk("review", "note", {"item_id": note_id}, owner=None)[0] == 403


def test_opt_in_off_by_default_and_restart_preserves_one_reader(desk, machines):
    from uoink_core import workbench
    import server
    workbench.boot(server)
    assert workbench._reader is None
    assert desk(action="enable", params={"address":A})[0] == 400
    code, result = desk(action="enable", params={"address":A,"confirm":True})
    assert code == 200 and result["enabled"] and result["port"] not in (5179, 5386, 18121)
    instance = workbench._reader
    assert instance._listener.server_address[0] == "127.0.0.1"
    assert desk(action="invite", params={"kind":"phone"})[1]["link"].startswith(A + "/#")
    instance.catalog.refresh()
    assert desk(action="search",params={"query":"lighthouse"})[1]["items"][0]["item_id"] == VIDEO
    assert desk(action="edit",params={"operation":"note","item_id":VIDEO,"value":"A lighthouse note"})[1]["ok"]
    assert "link" not in desk()[1]
    workbench.close()
    assert instance.port is None
    workbench.boot(server)
    assert desk()[1]["enabled"] and workbench._reader is not instance
    assert desk(action="read",params={"item_id":VIDEO})[1]["notes"][0]["text"] == "A lighthouse note"
    assert desk(action="disable",params={"confirm":True})[1]["enabled"] is False
    assert desk(action="search")[0] == 400
    assert machines[0].idx.get_yoink(VIDEO)


def test_real_script_and_coverage_routes(desk):
    result = desk("review","coverage",{"covered_ids":[]})[1]
    assert result["ok"] and result["counts"]["omitted"] == 1, result
    result = desk("review","check",{"text":'“The river passed the old lighthouse.” [01:03]'})[1]
    assert result["ok"] and result["counts"]["exact"] == 1 and result["counts"]["wrong_time"] == 1, result
    assert desk("review","repair",{"item_ids":[VIDEO]})[0] == 400
    assert desk("channels","snapshot")[1]["ok"]
    assert desk("channels","report")[1]["total"] == 1


def test_stop_only_the_named_channel_request(desk, monkeypatch):
    from uoink_core import channel_history
    started = Event()
    def fake(action, params, *, backend, cancelled):
        assert action == "refresh" and params == {"limit":1}
        started.set()
        assert cancelled.__self__.wait(5)
        return {"ok":True, "cancelled":cancelled()}
    monkeypatch.setattr(channel_history,"dispatch",fake)
    key = "a"*32
    result = []
    def run():
        result.append(desk("channels","refresh",{"request_id":key,"limit":1}))
    worker = Thread(target=run,daemon=True)
    worker.start()
    assert started.wait(4)
    assert desk("channels","cancel",{"request_id":"b"*32})[0] == 400
    assert desk("channels","cancel",{"request_id":key})[1]["ok"]
    worker.join(3)
    assert result[0][1]["cancelled"]
    assert desk("channels","cancel",{"request_id":key})[0] == 400


def test_status_retries_a_failed_reader_start_without_overwriting_a_pairing(desk, monkeypatch):
    from uoink_core import workbench

    code, enabled = desk(action="enable", params={"address": A, "confirm": True})
    assert code == 200 and enabled["enabled"]
    workbench.close()
    original = workbench._new_reader
    attempts = []

    def start(backend):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError("temporarily busy")
        return original(backend)

    monkeypatch.setattr(workbench, "_new_reader", start)
    code, failed = desk()
    assert code == 200 and failed["warning_code"] == "unavailable"
    assert not failed["enabled"] and workbench._reader is None
    assert desk(action="enable", params={"address": A, "confirm": True})[1]["code"] == "unavailable"
    code, recovered = desk()
    assert code == 200 and recovered["enabled"]
    assert recovered["device"] == enabled["device"]
    assert len(attempts) == 2


@pytest.mark.parametrize("was_paused", [True, False])
def test_keep_copies_then_restore_pairing_without_restarting(desk, machines, was_paused):
    """Restoring a backup never requires a new identity or a fresh invitation."""
    from uoink_core import workbench
    settings = machines[0].root / "connected" / "device.json"
    initial = desk(action="enable", params={"address": A, "confirm": True})[1]
    workbench._reader.catalog.refresh()
    assert desk(action="edit", params={"operation": "note", "item_id": VIDEO,
                                       "value": "Preserve this local edit."})[1]["ok"]
    if was_paused:
        assert desk(action="pause")[1]["paused"]
    workbench.close()
    backup = settings.read_bytes()
    settings.unlink()
    assert not desk()[1]["enabled"]
    code, reply = desk(action="enable", params={"address": A, "confirm": True})
    assert (code, reply["code"]) == (400, "stale_copies")
    assert not settings.exists() and not desk()[1]["enabled"]
    settings.write_bytes(backup)
    restored = desk()[1]
    assert restored["configured"] and restored["device"] == initial["device"]
    assert restored["paused"] and not restored["enabled"]
    assert settings.read_bytes() == backup
    assert desk(action="read", params={"item_id": VIDEO})[1]["notes"][0]["text"] == "Preserve this local edit."
    assert not list(settings.parent.glob("my-edits-*.jsonl"))
    assert desk(action="resume")[1]["enabled"]
    assert desk()[1]["device"] == initial["device"]


def test_restored_file_with_error_stays_off_and_can_be_replaced(desk, machines):
    from uoink_core import workbench
    settings = machines[0].root / "connected" / "device.json"
    original = desk(action="enable", params={"address": A, "confirm": True})[1]
    workbench._reader.catalog.refresh()
    workbench.close()
    backup = settings.read_bytes()
    settings.unlink()
    assert desk(action="enable", params={"address": A, "confirm": True})[1]["code"] == "stale_copies"
    settings.write_bytes(b"{unfinished")
    result = desk()[1]
    assert result["warning_code"] == "pairing_unreadable" and not result["enabled"]
    assert settings.read_bytes() == b"{unfinished"
    settings.write_bytes(backup)
    assert desk(action="resume")[1]["enabled"]
    assert desk()[1]["device"] == original["device"]


@pytest.mark.parametrize("cleared", [None, b"{}"])
def test_cleared_bad_pairing_returns_to_setup_without_losing_edits(desk, machines, cleared):
    from uoink_core import workbench
    settings = machines[0].root / "connected" / "device.json"
    options = {"address": A, "confirm": True}
    assert desk(action="enable", params=options)[1]["enabled"]
    workbench._reader.catalog.refresh()
    assert desk(action="edit", params={"operation": "note", "item_id": VIDEO,
                                       "value": "A note to recover."})[1]["ok"]
    workbench.close()
    settings.write_bytes(b"{unfinished")
    for _ in range(2):
        assert desk()[1]["warning_code"] == "pairing_unreadable"
        assert settings.read_bytes() == b"{unfinished"
    if cleared is None:
        settings.unlink()
    else:
        settings.write_bytes(cleared)
    off = desk()[1]
    assert off["warning_code"] is None and off["warning"] is None
    assert not off["enabled"] and not off["configured"] and off["port"] is None
    assert desk(action="resume")[1]["code"] == "disabled"
    assert desk(action="enable", params=options)[1]["code"] == "stale_copies"
    assert not list(settings.parent.glob("my-edits-*.jsonl"))
    assert (settings.read_bytes() if settings.exists() else None) == cleared
    new = desk(action="enable", params=dict(options, clear=True))[1]
    assert new["enabled"]
    assert "A note to recover." in (settings.parent / new["archive"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("try_enable", [False, True])
def test_pairing_restored_after_empty_start_waits_for_explicit_resume(desk, machines, try_enable):
    """Checking status must not expose restored copies, even before the first setup attempt."""
    import server
    from uoink_core import workbench
    settings = machines[0].root / "connected" / "device.json"
    options = {"address": A, "confirm": True}
    original = desk(action="enable", params=options)[1]
    workbench.close()
    saved = settings.read_bytes()
    settings.unlink()
    workbench.boot(server)
    assert workbench._reader is None and not desk()[1]["enabled"]
    settings.write_bytes(saved)
    if try_enable:
        assert desk(action="enable", params=options)[1]["code"] == "already_configured"
    state = desk()[1]
    assert state["device"] == original["device"] and state["configured"]
    assert state["paused"] and not state["enabled"] and state["port"] is None
    assert settings.read_bytes() == saved
    assert desk(action="resume")[1]["enabled"]
    assert desk()[1]["device"] == original["device"]
