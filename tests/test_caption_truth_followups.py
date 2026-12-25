"""Follow-ups to caption coverage: every local reader tells the same truth.

A 30-minute video whose captions stop at 0:39 is not ``complete``. Research, HTTP
replies, the dashboard and the CLI's text output must not turn that back into
"complete". A save again that would replace transcript.txt or the Markdown
stops, and writes nothing, when either changed while it ran. Media and
captions are fixtures. Nothing reaches the network and no model runs.
"""
import _socket
import contextlib
import io
import json
import socket
import threading
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

import pytest

import capture_queue as queue
import library_lookup
import server
import transcript_review
import uoink_cli as cli
import uoink_mcp_tools as tools
import tests.test_transcript_only_capture as fixture_media
from tests.test_light_and_complete import video_env, video_fixture  # noqa: F401
from tests.test_light_queue_resume import add, library, sidecar  # noqa: F401
from tests.test_research_capture import candidate, run_with
from tests.test_transcript_only_capture import URL

ID = "showep00001"
LONG = 1800


def _stamp(t):
    return f"{t // 3600:02}:{t // 60 % 60:02}:{t % 60:02},000"


def track(n, start=0):
    """n cues of nine seconds every ten seconds: four cues reach 0:39."""
    return "".join(f"{j + 1}\n{_stamp(start + j * 10)} --> {_stamp(start + j * 10 + 9)}\n"
                   f"Tide evidence number {j} now\n\n" for j in range(n))


def row(env):
    return env.idx.get_yoink(ID)


def folder(env):
    return Path(row(env)["sidecar_path"]).parent


def corpus(env):
    return Path(row(env)["corpus_path"])


def call(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(list(argv))
    try:
        return code, json.loads(out.getvalue())
    except ValueError:
        return code, {"text": out.getvalue()}


@pytest.fixture
def lab(library, monkeypatch):
    """A saved-library fixture with the CLI, MCP tools and a loopback helper."""
    env = library
    env.behaviour["duration"] = LONG
    monkeypatch.setattr(fixture_media, "SRT", track(4))
    monkeypatch.setattr(server, "_get_existing_index", lambda *a, **k: env.idx, raising=False)
    monkeypatch.setattr(library_lookup.isolation, "data_root", lambda _: env.root)
    monkeypatch.setattr(cli, "backend", lambda: server)
    monkeypatch.setattr(tools, "_backend", server)
    for name in ("uoink_video", "get_transcript", "research_capture", "research_status", "research_evidence",
                 "uoink_has"):
        limiter = tools.TOOL_REGISTRY[name].rate_limiter
        if limiter:
            monkeypatch.setattr(limiter, "_calls", [])
    resolve = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: _socket.getaddrinfo(host, *a, **k)
                        if host == "127.0.0.1" else resolve(host, *a, **k))
    monkeypatch.setattr(socket.socket, "connect", lambda sock, addr: _socket.socket.connect(sock, addr)
                        if addr[0] == "127.0.0.1" else pytest.fail("network"))
    http = server._YoinkHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=lambda: http.serve_forever(poll_interval=.015), daemon=True).start()

    def request(path, body=None):
        conn = HTTPConnection("127.0.0.1", http.server_port, timeout=15)
        conn.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body),
                     {"X-Uoink-Token": server.TOKEN, "Content-Type": "application/json"})
        reply = conn.getresponse()
        data = reply.read()
        conn.close()
        return reply.status, json.loads(data)

    env.request = staticmethod(request)
    env.port = http.server_port
    yield env
    http.shutdown()
    http.server_close()


def cut_short(shown):
    assert shown["state"] == "cut_short" and shown["reach_seconds"] == 39.0 and shown["duration_seconds"] == LONG
    assert shown["note"].startswith("The captions stop at 0:39 of 30:00")
    return True


# --- 2. Research -------------------------------------------------------------

def test_research_separates_partial_sources_everywhere(lab):
    lab.save_video("agent_light")
    run = run_with(lab, [candidate(1, key="yt:" + ID, url=URL, captions=True, duration=LONG)])
    rid = run["run_id"]
    tool = lambda name, **args: tools.call_tool(name, {"run_id": rid, **args})
    captured = tool("research_capture", top=1, transcript_only=True)
    assert cut_short(captured["already"][0]["caption_coverage"])
    status = tool("research_status")
    assert (status["ready_count"], status["partial_count"]) == (0, 1)
    assert cut_short(status["items"][0]["caption_coverage"]) and "0:39 of 30:00" in status["warning"]
    code, text = call("research", "status", rid, "--text")
    assert text["text"].startswith("0 ready; 1 partial (captions stop early); 0 queued")
    found = tool("research_evidence", query="evidence")
    assert (found["ready_items"], found["partial_items"]) == (1, 1) and "0:39 of 30:00" in found["warning"]
    assert found["excerpts"] and all(cut_short(e["caption_coverage"]) for e in found["excerpts"])


def test_research_counts_whole_tracks_as_before(lab, monkeypatch):
    monkeypatch.setattr(fixture_media, "SRT", track(178))
    lab.save_video("agent_light")
    run = run_with(lab, [candidate(1, key="yt:" + ID, url=URL, captions=True, duration=LONG)])
    status = tools.call_tool("research_status", {"run_id": run["run_id"]})
    assert status["ready_count"] == 0  # nothing captured by this run yet
    tools.call_tool("research_capture", {"run_id": run["run_id"], "top": 1, "transcript_only": True})
    status = tools.call_tool("research_status", {"run_id": run["run_id"]})
    assert (status["ready_count"], status["partial_count"]) == (1, 0) and "warning" not in status
    assert call("research", "status", run["run_id"], "--text")[1]["text"].startswith("1 ready; 0 queued")


# --- 3. HTTP replies for a saved short track ---------------------------------

def test_busy_and_timestamp_replies_carry_coverage(lab, monkeypatch):
    monkeypatch.setattr(server, "_EXTRACT_SLOT_WAIT_SEC", .02)
    code, saved = lab.request("/extract", dict(url=URL, interval=30, detail="full"))
    assert code == 200 and cut_short(saved["caption_coverage"])
    code, pinned = lab.request("/extract", dict(url=URL + "&t=20s", interval=30, detail="full"))
    assert code == 200 and pinned["reused"] and cut_short(pinned["caption_coverage"])
    with server._extract_lock:
        code, busy = lab.request("/extract", dict(url=URL, interval=30, detail="full"))
    assert code == 200 and busy.get("queued") and cut_short(busy["caption_coverage"])


# --- 4. A save again never replaces files that changed while it ran ---------

def snapshot(env):
    """The saved files, without a running save's own staging folder (.s-*)."""
    files = {p.relative_to(folder(env)).as_posix(): p for p in folder(env).rglob("*") if p.is_file()}
    return {name: path.read_bytes() for name, path in files.items() if not name.startswith(".s-")}


def text_file(env):
    return folder(env) / "transcript.txt"


def edit_both(env, mark=b" MY_EDIT"):
    for path in (text_file(env), corpus(env)):
        path.write_bytes(path.read_bytes().replace(b"number 3 now", b"number 3 now" + mark))


def edit_during(monkeypatch, edit, *, subtitles=True):
    """Run edit() once, when the save asks for subtitles (or, for a save that
    reuses its words, at its first download), and remember the files then."""
    real, seen = server._run_subprocess, []

    def late(cmd, **kwargs):
        due = (any(flag in cmd for flag in ("--write-subs", "--write-auto-subs")) if subtitles
               else "--dump-single-json" not in cmd)
        if due and not seen:
            seen.append(edit())
        return real(cmd, **kwargs)
    monkeypatch.setattr(server, "_run_subprocess", late)
    return seen


def save_again(env, route, detail="full"):
    if route == "cli":
        return call("capture", URL, "--" + detail)[1]
    if route == "http":
        return env.request("/extract", dict(url=URL, interval=30, detail=detail))[1]
    pid = add(detail)["pending_id"]
    assert queue.worker_pass(server)
    return dict(env.idx.get_pending(pid))


def test_an_unedited_full_save_again_rewrites_as_before(lab, monkeypatch):
    lab.save_video("full")
    monkeypatch.setattr(fixture_media, "SRT", track(6))
    result = server._run_extraction(URL, 30, lab.root / "lib" / "episode", topic="Shows", notify=False,
                                    generate_paste=False, long_video_mode="full")
    assert result["ok"] and len(sidecar(lab)["transcript"]) == 6
    assert (folder(lab) / "transcript.txt").read_text(encoding="utf-8").endswith("Tide evidence number 5 now")
    assert not list((folder(lab) / ".media-inputs").glob("transcript-pending-*"))


# --- 5. The dashboard and the CLI's text output -------------------------------

NOTE = "The captions stop at 0:39 of 30:00"


def test_the_dashboard_details_reply_carries_coverage(lab):
    assert call("capture", URL, "--full")[0] == 0
    code, reply = lab.request(f"/yoinks/{ID}/details")
    assert code == 200 and cut_short(reply["details"]["caption_coverage"])


@pytest.mark.parametrize("argv", [["cues", ID], ["cues"], ["search", "evidence"], ["recent"], ["get", ID],
                                  ["get", "SLUG", "--slug"], ["capture", URL, "--full"]])
def test_text_output_says_where_the_captions_stop(lab, argv):
    assert call("capture", URL, "--light")[0] == 0
    argv = [row(lab)["slug"] if arg == "SLUG" else arg for arg in argv]
    code, out = call(*argv, "--text")
    assert code == 0 and NOTE in out["text"]
    if argv[0] == "get":
        assert cut_short(call(*argv)[1]["caption_coverage"])  # and the JSON form


# --- 6. The rule's edges and the background tick -----------------------------

@pytest.mark.parametrize("duration", [600, 601, 700, 1234, 1800, 3599, 7200])
def test_the_quarter_and_last_minute_edges_are_exact(duration):
    def state(reach):
        fact = transcript_review.caption_coverage({
            "transcript_source": "captions", "duration_seconds": duration,
            "transcript": [{"start": s, "end": min(s + 9, reach), "text": "talk"} for s in range(0, int(reach) + 1, 9)]})
        return (fact or {}).get("state")
    quarter, minute = duration / 4, duration - 60
    assert state(quarter) == "ends_early" and state(quarter - 0.01) == "cut_short"
    assert state(minute) == "ends_early" and state(minute + 0.01) is None


def test_the_coverage_tick_is_not_starved_by_the_engagement_scan(monkeypatch):
    order = []
    monkeypatch.setattr(server, "_run_backfill", lambda: None)
    monkeypatch.setattr(server, "_run_phase2_author_backfill_once", lambda: None)
    monkeypatch.setattr(server, "_run_engagement_backfill_tick",
                        lambda after: order.append("engagement") or {"complete": len(order) > 20,
                                                                      "after_video_id": "x"})
    monkeypatch.setattr(server, "_run_caption_coverage_backfill_tick",
                        lambda after: order.append("coverage") or {"complete": True})
    started = []
    monkeypatch.setattr(server.threading, "Thread", lambda target, **kw: SimpleNamespace(
        start=lambda: started.append(target)))

    class Stop(threading.Event):
        def wait(self, delay):
            return len(order) >= 2  # one boot's first wait ends the session
    monkeypatch.setattr(server, "_backfill_cancel", Stop())
    server._start_backfill_thread()
    started[0]()
    assert order == ["engagement", "coverage"]


def test_the_tick_reads_only_the_remaining_budget(library, monkeypatch):
    paths = []
    with library.idx.write_transaction() as db:
        for n in range(3):
            vid = f"grow{n:07d}"
            path = library.root / "lib" / f"{vid}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"video_id": vid, "transcript_source": "captions", "duration_seconds": LONG,
                                        "transcript": [{"start": 0, "end": 39, "text": "Intro."}]}),
                            encoding="utf-8")
            paths.append(path)
            db.execute("INSERT INTO yoinks (video_id, slug, yoinked_at, corpus_path, sidecar_path, source_type, "
                       "metadata_json) VALUES (?, ?, '2025-01-01T00:00:00', '', ?, 'video', ?)",
                       (vid, vid, str(path), json.dumps({"duration_seconds": LONG})))
    # The budget runs out exactly at the end of the second file, which then grows.
    budget = paths[0].stat().st_size + paths[1].stat().st_size
    monkeypatch.setattr(server, "_ENGAGEMENT_BACKFILL_MAX_BYTES", budget)
    real_open = Path.open
    read = []

    class Counted:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, size=-1):
            data = self.stream.read(size)
            read.append(len(data))
            return data

    def grow(path, mode="r", *args, **kwargs):
        if path in paths and mode == "rb":
            if path == paths[1] and path.stat().st_size < 1000:
                with real_open(path, "ab") as stream:
                    stream.write(b" " * 5000)  # it grows between stat and read
            return Counted(real_open(path, mode, *args, **kwargs))
        return real_open(path, mode, *args, **kwargs)
    monkeypatch.setattr(Path, "open", grow)
    result = server._run_caption_coverage_backfill_tick()
    assert result["bytes_read"] == sum(read) <= budget  # the cap holds for what was really read from disk
    assert result["after_video_id"] == "grow0000000" and result["updated"] == 1
    read.clear()
    later = server._run_caption_coverage_backfill_tick(result["after_video_id"])
    assert later["bytes_read"] == sum(read) <= budget and later["scanned"] >= 1
