"""Exercise only the built payload from a relocated path and disposable profile."""
from __future__ import annotations

import argparse
import ast
from contextlib import nullcontext
import json
import os
from pathlib import Path
import queue
import plistlib
import shutil
import signal
import sys
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
import wave

from build_bundle import ROOT, PYTHON_EXECUTABLE, development_payload, tree_inventory, sha256
from qualify_deps import write_json
from ffmpeg_bundle import probe_torchcodec
from import_smoke import COCOA_IMPORT
import mac_look


def verify_launchagent(config: dict, launcher: Path) -> None:
    program = config["ProgramArguments"]
    assert len(program) == 3 and program[1:] == ["--helper", "--startup"], ("launchagent args", program)
    assert Path(program[0]).resolve() == launcher.resolve(), ("launchagent program", program, str(launcher))
    assert config["RunAtLoad"] is True
    assert config["KeepAlive"] == {"SuccessfulExit": False}
    assert config["KeepAlive"]["SuccessfulExit"] is False
    assert type(config["ThrottleInterval"]) is int and config["ThrottleInterval"] == 30
    # The supervisor captures and rotates helper output. launchd must not
    # create a second, unbounded copy in the user's Logs directory.
    assert config["StandardOutPath"] == config["StandardErrorPath"] == "/dev/null"


# Run in the bundled interpreter, using only the disposable profile's recorded
# identities. Stop intent suppresses recovery for this abrupt menu EOF test.
KILL_HELPER = r'''
import os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _platform
import uoink_supervisor as recovery
root = Path(os.environ['UOINK_ISOLATED_PROFILE'])
state = recovery.read_json(root / recovery.STATE_FILE)
identity = recovery.read_json(root / 'runtime-identity.json')
assert state['supervisor_pid'] == int(sys.argv[2]) and state['status'] == 'running'
assert identity['pid'] == state['helper_pid']
assert Path(identity['script']).resolve() == Path(sys.argv[1], 'server.py').resolve()
assert Path(identity['executable']).resolve() == Path(sys.executable).resolve()
assert _platform.darwin_liveness(identity['pid'], identity['created_ms'], identity['executable']) == 'alive'
recovery.request_stop(root, reason='smoke-helper-death')
os.kill(identity['pid'], signal.SIGKILL)
'''


def environment(scratch: Path, port: int) -> dict:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("DYLD_"):
            env.pop(key)
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE",
                "PYTHONEXECUTABLE", "UOINK_ISOLATED_APP_DIR"):
        env.pop(key, None)
    for key, relative in (("HOME", "home"), ("USERPROFILE", "home"), ("APPDATA", "roaming"),
                          ("LOCALAPPDATA", "local"), ("XDG_DATA_HOME", "data"),
                          ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                          ("UOINK_ISOLATED_PROFILE", "profile"), ("UOINK_OUTPUT_DIR", "output"),
                          ("TMPDIR", "tmp"), ("TMP", "tmp"), ("TEMP", "tmp")):
        path = scratch / relative
        path.mkdir(exist_ok=True)
        env[key] = str(path)
    env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin",
               UOINK_ISOLATED_PORT=str(port), YOINK_OUTPUT_DIR=env["UOINK_OUTPUT_DIR"],
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
    return env


def stop(proc):
    if proc is None:
        return
    # Each process was started in a new session; never terminate by name.
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except PermissionError:
        # macOS refuses signals to a group whose leader exited unreaped.
        if proc.poll() is None:
            raise
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)


def helper_logs(launch_log: Path, env: dict) -> list[Path]:
    """Since #291 the supervisor captures the helper's and menu's output in the profile."""
    return [launch_log, Path(env["UOINK_ISOLATED_PROFILE"]) / "helper-output.log"]


def menu_icon_evidence(log_files, pid: int, app: Path) -> dict:
    """Require both signed template resources, not just the user-facing fallback."""
    marker = "menu bar icon: "
    rows = []
    for log_file in [log_files] if isinstance(log_files, Path) else log_files:
        if not log_file.is_file():
            continue
        for line in log_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if marker in line:
                try:
                    rows.append(json.loads(line.split(marker, 1)[1]))
                except ValueError:
                    continue  # A line split across captured chunks proves nothing.
    matches = [row for row in rows if row.get("pid") == pid]
    if len(matches) != 1:
        raise ValueError(f"Missing or ambiguous menu icon evidence for PID {pid}")
    proof = matches[0]
    names = {"menubar-template.png", "menubar-template@2x.png"}
    if proof.get("mode") != "image" or {row["name"] for row in proof["templates"]} != names:
        raise ValueError("Both menu templates must decode in AppKit")
    for row in proof["templates"]:
        expected = app / "Contents/Resources/assets/brand" / row["name"]
        if Path(row["path"]).resolve() != expected.resolve() or row["sha256"] != sha256(expected):
            raise ValueError("Menu template differs from running bundle resource")
    return proof


def expected_tools() -> dict:
    tree = ast.parse((ROOT / "tests/test_c01_mcp_stdio.py").read_text(encoding="utf-8"))
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"CORE_STDIO_TOOLS", "CANONICAL_STDIO_TOOLS"}:
                    values[target.id] = set(ast.literal_eval(node.value))
    assert len(values["CORE_STDIO_TOOLS"]) == 36 and len(values["CANONICAL_STDIO_TOOLS"]) == 100
    return {"core": values["CORE_STDIO_TOOLS"], "full": values["CANONICAL_STDIO_TOOLS"]}


def stdio(python: Path, resources: Path, scratch: Path, env: dict, mode: str, output: Path):
    proc = None
    with (output / f"mcp-{mode}-stderr.txt").open("w") as log:
        try:
            proc = subprocess.Popen([str(python), "-B", "-s", str(resources / "uoink_mcp.py")],
                                    cwd=scratch, env={**env, "UOINK_MCP_TOOLSET": mode}, text=True,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                    start_new_session=True)
            replies = queue.Queue()
            threading.Thread(target=lambda: [replies.put(line) for line in proc.stdout], daemon=True).start()

            def exchange(message):
                proc.stdin.write(json.dumps(message) + "\n")
                proc.stdin.flush()
                if "id" not in message:
                    return None
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    try:
                        reply = json.loads(replies.get(timeout=1))
                    except queue.Empty:
                        if proc.poll() is not None:
                            raise AssertionError(f"MCP {mode} exited: {proc.returncode}")
                        continue
                    if reply.get("id") == message["id"]:
                        return reply
                raise AssertionError(f"MCP {mode} timed out")

            init = exchange({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "bundle-smoke", "version": "1"}}})
            assert init["result"]["serverInfo"]["version"] == (resources / "VERSION").read_text().strip()
            assert "library_mirror_unavailable_macos" in init["result"]["instructions"]
            assert "media_requires_ffmpeg" not in init["result"]["instructions"]
            exchange({"jsonrpc": "2.0", "method": "notifications/initialized"})
            listed = exchange({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            names = [row["name"] for row in listed["result"]["tools"]]
            assert len(names) == len(set(names)) and set(names) == expected_tools()[mode]
            write_json(output / f"tools-{mode}.json", listed)
            activity = exchange({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                 "params": {"name": "get_library_activity", "arguments": {}}})
            text = activity["result"]["content"][0]["text"]
            if "<untrusted_uoink_library_context>\n" in text:
                text = text.split("<untrusted_uoink_library_context>\n", 1)[1].split("\n</untrusted_uoink_library_context>", 1)[0]
            envelope = json.loads(text)
            assert envelope["capabilities"]["library_mirror"]["code"] == "library_mirror_unavailable_macos"
            return {"toolset": mode, "count": len(names), "ok": True}
        finally:
            stop(proc)


# Same lockdown flags as the /diagnose probe in server.py. Offline, no permissions.
DENO_FLAGS = ["eval", "--no-prompt", "--no-remote", "--no-npm", "--no-lock",
              "--no-config", "--node-modules-dir=none"]
# A hot loop makes V8 compile optimized code, so a Deno that starts but is not
# allowed to JIT dies here. The result is a known constant (sum of 0..199999).
DENO_JIT_LOOP = "let t = 0; for (let i = 0; i < 200000; i++) { t += i % 7 + (i & 3); } console.log(t)"


def deno_expected_loop() -> str:
    return str(sum(i % 7 + (i & 3) for i in range(200000)))


def deno_smoke(contents: Path, scratch: Path, env: dict) -> dict:
    """Run real JavaScript in the bundled Deno. `deno --version` proves nothing:
    it works even when the hardened runtime blocks V8 from generating code."""
    deno = contents / "Helpers/deno"
    assert deno.is_file() and not deno.is_symlink(), f"Missing bundled Deno: {deno}"
    deno_env = {**env, "DENO_DIR": str(scratch / "deno-cache"), "DENO_NO_UPDATE_CHECK": "1"}
    report = {}
    for name, source, expected in (("eval", "console.log(6*7)", "42"),
                                   ("jit_loop", DENO_JIT_LOOP, deno_expected_loop())):
        result = subprocess.run([str(deno), *DENO_FLAGS, source], cwd=scratch, env=deno_env,
                                capture_output=True, text=True, timeout=60)
        if result.returncode != 0 or result.stdout.strip() != expected:
            print(f"deno smoke {name} failed: exit {result.returncode}"
                  f"\n{result.stderr[-2000:]}",
                  file=sys.stderr, flush=True)
            raise AssertionError(f"Bundled Deno {name}: exit {result.returncode}, "
                                 f"expected {expected!r}, got {result.stdout.strip()[:80]!r}")
        report[name] = result.stdout.strip()
    return report


def media_smoke(contents: Path, scratch: Path, env: dict) -> dict:
    """Use generated local fixtures; every command names the relocated binary."""
    ffmpeg, ffprobe = [str(contents / "Helpers" / name) for name in ("ffmpeg", "ffprobe")]

    def run(command):
        try:
            return subprocess.run(command, cwd=scratch, env=env, check=True,
                                  capture_output=True, text=True, timeout=60).stdout
        except subprocess.CalledProcessError as error:
            print(f"media smoke command failed: {command[:3]}\n{error.stderr}", file=sys.stderr, flush=True)
            raise

    report = {name: run([binary, "-version"]) for name, binary in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe))}
    source, decoded = scratch / "input.wav", scratch / "decoded.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setparams((2, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x10\x00\x20\x00" * 8000)
    run([ffmpeg, "-v", "error", "-nostdin", "-i", str(source), "-ar", "16000", "-ac", "1",
         "-c:a", "pcm_s16le", str(decoded)])
    with wave.open(str(decoded), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getnframes()) == (16000, 1, 2, 16000)
        assert any(audio.readframes(16000))
    probe = json.loads(run([ffprobe, "-v", "error", "-show_streams", "-of", "json", str(decoded)]))
    assert probe["streams"][0]["sample_rate"] == "16000"
    # Native PPM -> MJPEG/MOV needs no video encoder library or fixture download.
    image = scratch / "input.ppm"
    image.write_bytes(b"P6\n16 16\n255\n" + b"\xff\x40\x20" * 256)
    video, frame = scratch / "generated.mov", scratch / "frame.jpg"
    run([ffmpeg, "-v", "error", "-nostdin", "-loop", "1", "-i", str(image), "-t", "1",
         "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", str(video)])
    run([ffmpeg, "-v", "error", "-nostdin", "-i", str(video), "-vf", "fps=1,scale=16:16",
         "-pix_fmt", "yuvj420p", "-q:v", "2", "-frames:v", "1", "-update", "1", str(frame)])
    assert frame.read_bytes().startswith(b"\xff\xd8")
    report.update(audio="16000 Hz mono PCM WAV", frame="MJPEG/MOV -> JPEG")
    python = contents.parent / PYTHON_EXECUTABLE
    qualification = json.loads((contents / "Resources/notices/torchcodec.json").read_text())
    if qualification["available"]:
        report["torchcodec"] = probe_torchcodec(python, contents / "Frameworks/FFmpeg7", scratch, env)
    else:
        assert not (contents / "Frameworks/FFmpeg7").exists()
        report["torchcodec"] = qualification
    # Test the resolver and actual cached self-test in the bundled interpreter.
    run([str(python), "-B", "-s", "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
         "import _platform; from pathlib import Path; "
         "assert Path(_platform.media_binary('ffmpeg')).resolve() == Path(sys.argv[2]).resolve(), (_platform.media_binary('ffmpeg'), sys.argv[2]); "
         "assert _platform.media_capability()['available']; "
         "assert _platform.alignment_capability()['available'] == (sys.argv[3] == 'True')",
         str(contents / "Resources"), ffmpeg, str(qualification["available"])])
    return report


WHISPER_SMOKE = r'''
import json, sys
from pathlib import Path
resources = Path(sys.argv[1])
sys.path.insert(0, str(resources))
import uoink_reliability as rel
info = rel.bundled_model_info()
assert info and Path(info["path"]).resolve().is_relative_to(resources.resolve()), info
user_cache = Path(sys.argv[3])
status = rel.reliability_model_status(info["model"], user_cache)
assert status["cached"] is True and status["source"] == "bundled", status
model = rel._load_model(info["model"], user_cache)
segments, _info = model.transcribe(sys.argv[2], beam_size=1, vad_filter=False)
decoded = list(segments)
entries = rel.transcribe_media(sys.argv[2], model_name=info["model"], model_root=user_cache)
assert not user_cache.exists(), "a bundled load must not create the user cache"
print(json.dumps({"model": info["model"], "revision": info["revision"], "path": info["path"],
                  "decoded_segments": len(decoded), "entries": len(entries)}))
'''


def whisper_smoke(contents: Path, scratch: Path, env: dict) -> dict:
    """The bundled model loads by path, offline, and runs the decoder.

    The tone carries no words; the point is that the CTranslate2 weights load
    from Resources with HF_HUB_OFFLINE and nothing is written there (the
    caller's before/after tree inventory proves the bundle is unchanged).
    """
    audio = scratch / "whisper-tone.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x10\x00\xf0" * 16000)
    python = contents.parent / PYTHON_EXECUTABLE
    result = subprocess.run([str(python), "-B", "-s", "-c", WHISPER_SMOKE, str(contents / "Resources"),
                             str(audio), str(scratch / "user-whisper-cache")],
                            cwd=scratch, env=env, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        print(f"whisper smoke failed:\n{result.stderr}", file=sys.stderr, flush=True)
        raise AssertionError("Bundled Whisper model did not load and run")
    return json.loads(result.stdout.strip().splitlines()[-1])


def smoke(app: Path, output: Path, *, scratch: Path | None = None,
          env: dict | None = None, observer=None) -> dict:
    """Receipt callers keep the installed path/profile and observe live processes."""
    output.mkdir(parents=True)
    report = {"ok": False, "mcp": []}
    checks_passed = False
    relocate = scratch is None
    context = tempfile.TemporaryDirectory(prefix="uoink-bundle-smoke-") if relocate else nullcontext(scratch)
    with context as temporary:
        scratch = Path(temporary)
        # Move, then restore, to prove the loader does not depend on build paths.
        relocated = scratch / "Relocated App With Spaces" / "Uoink.app" if relocate else app
        if relocate:
            relocated.parent.mkdir()
            shutil.move(str(app), relocated)
        before = tree_inventory(relocated)
        helper = None
        try:
            report["development_payload"] = [p.relative_to(relocated).as_posix()
                                             for p in development_payload(relocated)]
            assert not report["development_payload"], report["development_payload"]
            # Finder, the Dock and the DMG window all read this file.
            report["app_icon"] = mac_look.check_app_icon(relocated)
            if env is None:
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    port = sock.getsockname()[1]
                env = environment(scratch, port)
            port = int(env["UOINK_ISOLATED_PORT"])
            assert port != 5179
            contents = relocated / "Contents"
            python = relocated / PYTHON_EXECUTABLE
            resources = contents / "Resources"
            launcher = contents / "MacOS/Uoink"
            cli = contents / "Helpers/uoink"
            # Exercise a PATH-style symlink as well as the bundle's direct shim.
            cli_link = scratch / "uoink"
            cli_link.symlink_to(cli)
            connection = subprocess.run([str(cli_link), "connect", "claude-desktop"],
                                        env=env, cwd=scratch, capture_output=True, text=True,
                                        check=True, timeout=90)
            entry = json.loads(connection.stdout)["mcpServers"]["uoink"]
            # /var is a symlink to /private/var on macOS; compare real locations.
            def same_file(printed: str, expected: Path) -> bool:
                return Path(printed).resolve() == expected.resolve()
            assert same_file(entry["command"], python), ("connect command", entry, str(python))
            assert entry["args"][:2] == ["-B", "-s"], ("connect args", entry)
            assert same_file(entry["args"][2], resources / "uoink_mcp.py"), ("connect script", entry)
            assert str(Path(env["HOME"]) / "Library/Application Support/Claude/claude_desktop_config.json") in connection.stderr
            report["connect"] = entry
            agent = subprocess.run([str(python), "-B", "-s", "-m", "helper.mac_lifecycle", "plist", str(relocated)],
                                   env=env, cwd=resources, capture_output=True, check=True, timeout=30)
            agent_path = Path(env["HOME"]) / "Library/LaunchAgents/com.ryanbiddy.uoink.plist"
            agent_path.parent.mkdir(parents=True)
            agent_path.write_bytes(agent.stdout)
            config = plistlib.loads(agent.stdout)
            verify_launchagent(config, launcher)
            report["launchagent"] = {"generated": True, "bootstrapped": False, "config": config}
            report["media"] = media_smoke(contents, scratch, env)
            report["deno"] = deno_smoke(contents, scratch, env)
            report["whisper"] = whisper_smoke(contents, scratch, env)
            cocoa = subprocess.run([str(python), "-B", "-s", "-c", COCOA_IMPORT],
                                   cwd=scratch, env=env, capture_output=True, text=True,
                                   check=True, timeout=60)
            report["cocoa"] = {"import_only": True, "stdout": cocoa.stdout}
            # The runner proves the menu run loop, not a visible WebKit window.
            # A current sentinel suppresses first-run UI only in this test profile.
            (Path(env["UOINK_ISOLATED_PROFILE"]) / ".setup-complete").write_text(
                (resources / "VERSION").read_text(), encoding="utf-8")
            report["splash"] = "suppressed in disposable smoke profile; interactive acceptance required"
            with (output / "helper.txt").open("w") as log:
                helper = subprocess.Popen([str(launcher), "--helper"], cwd=scratch, env=env,
                                          stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    if helper.poll() is not None:
                        raise AssertionError(f"Helper exited: {helper.returncode}")
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
                            health = json.load(response)
                        assert health["ok"] is True
                        assert health["capabilities"]["library_mirror"]["code"] == "library_mirror_unavailable_macos"
                        assert health["capabilities"]["media"]["available"] is True
                        assert health["capabilities"]["media"]["code"] is None
                        if health["helper_recovery"]["status"] != "running":
                            time.sleep(0.2)
                            continue
                        report["health"] = health
                        break
                    except OSError:
                        time.sleep(0.2)
                else:
                    raise AssertionError("Bundled helper health timed out")
                base = f"http://127.0.0.1:{port}"
                # Obtain a fixture token via the normal local-UI handshake. Do
                # not read or log credential files or persist this response.
                request = urllib.request.Request(base + "/token", headers={
                    "X-Uoink-Client": "uoink-extension", "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"})
                with urllib.request.urlopen(request, timeout=3) as response:
                    token = json.load(response)["token"]

                def ui_request(path, body=None):
                    headers = {"X-Uoink-Token": token, "Content-Type": "application/json"}
                    request = urllib.request.Request(base + path, headers=headers,
                        data=None if body is None else json.dumps(body).encode())
                    with urllib.request.urlopen(request, timeout=5) as response:
                        return json.load(response)

                def wait_menu():
                    deadline = time.monotonic() + 45
                    while time.monotonic() < deadline:
                        state = ui_request("/helper/ui")
                        if state["alive"] and state["connected"]:
                            return state
                        time.sleep(.25)
                    raise AssertionError("Installed AppKit menu did not connect: " + str(state))

                menu = wait_menu()
                if observer:
                    observer("connected", helper, menu)
                menu_pid = menu["pid"]
                command = subprocess.run(["/bin/ps", "-p", str(menu_pid), "-o", "command="],
                                         capture_output=True, text=True, check=True).stdout
                assert "-m helper.mac_menubar" in command, command
                assert str(python) in command or str(python.resolve()) in command, command
                report["menubar"] = {**menu, "bundled_command": command.strip()}
                report["menubar"]["icon"] = menu_icon_evidence(helper_logs(output / "helper.txt", env), menu_pid, relocated)

                def menu_pids():
                    listing = subprocess.run(["/bin/ps", "-axo", "pid=,command="],
                                             capture_output=True, text=True, check=True).stdout
                    return [int(line.strip().split(None, 1)[0]) for line in listing.splitlines()
                            if "-m helper.mac_menubar" in line
                            and str(Path(env["UOINK_ISOLATED_PROFILE"]).resolve()) in line]

                duplicate = subprocess.run([str(launcher), "--helper"], cwd=scratch, env=env,
                                           capture_output=True, text=True, timeout=45)
                assert duplicate.returncode == 0, duplicate.stderr
                assert wait_menu()["pid"] == menu_pid
                time.sleep(2)
                assert ui_request("/helper/ui")["alive"]
                assert menu_pids() == [menu_pid]
                report["menubar"]["duplicate_launch_same_pid"] = True
                status = subprocess.run([str(cli_link), "status"], cwd=scratch, env=env,
                                        capture_output=True, text=True, timeout=90)
                assert status.returncode == 0, status.stderr
                report["status"] = json.loads(status.stdout)
                assert report["status"]["ok"] is True
                assert report["status"]["helper_running"] is True
                assert report["status"]["capabilities"]["media"]["available"] is True
                # A fresh profile has no downloaded model: the helper must
                # report the bundled one as ready for caption-less capture.
                model_status = ui_request("/reliability/model/status")["model"]
                assert model_status["cached"] is True, model_status
                assert model_status["source"] == "bundled", model_status
                assert model_status["model"] == model_status["bundled_model"], model_status
                report["whisper_status"] = model_status
                mirror = subprocess.run([str(launcher), "mirror", "status"], cwd=scratch, env=env,
                                        capture_output=True, text=True, timeout=90)
                assert mirror.returncode == 1, mirror.stderr
                report["mirror"] = json.loads(mirror.stdout)
                assert report["mirror"]["ok"] is False
                assert report["mirror"]["code"] == "library_mirror_unavailable_macos"
                for mode in ("full", "core"):
                    report["mcp"].append(stdio(python, resources, scratch, env, mode, output))
                # A native Pillow operation with an output file outside the app.
                subprocess.run([str(python), "-B", "-c", "from PIL import Image; "
                                "im=Image.new('RGB',(8,8)); im.save('pillow.png'); "
                                "assert Image.open('pillow.png').size == (8,8)"],
                               cwd=scratch, env=env, check=True, timeout=60)
                report["pillow"] = "passed"
                assert ui_request("/helper/quit", {})["ok"]
                helper.wait(timeout=20)

                def assert_menu_gone(pid):
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        check = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "stat="],
                                               capture_output=True, text=True)
                        if check.returncode != 0 or check.stdout.strip().startswith("Z"):
                            return
                        time.sleep(.1)
                    raise AssertionError(f"Menu process survived helper exit: {pid}")

                assert_menu_gone(menu_pid)
                assert menu_pids() == []
                report["menubar"]["quit_no_survivor"] = True
                if observer:
                    observer("quit", helper, menu)
                # A second supervisor must acquire the released lock. Its
                # helper owns the menu lifeline; the launcher PID no longer does.
                helper = subprocess.Popen([str(launcher), "--helper"], cwd=scratch, env=env,
                                          stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    try:
                        restarted = wait_menu()
                        if ui_request("/health")["helper_recovery"]["status"] != "running":
                            time.sleep(.2)
                            continue
                        break
                    except OSError:
                        if helper.poll() is not None:
                            raise AssertionError(f"Relaunched helper exited with {helper.returncode}; see helper.txt")
                        time.sleep(.2)
                else:
                    raise AssertionError("Menu did not reconnect after relaunch")
                assert restarted["pid"] != menu_pid
                report["menubar"]["relaunch_icon"] = menu_icon_evidence(helper_logs(output / "helper.txt", env), restarted["pid"], relocated)
                if observer:
                    observer("relaunch", helper, restarted)
                report["menubar"]["relaunch_connected"] = True
                subprocess.run([str(python), "-B", "-s", "-c", KILL_HELPER, str(resources), str(helper.pid)],
                               cwd=scratch, env=env, check=True, timeout=10)
                helper.wait(timeout=10)
                assert helper.returncode == 0
                assert_menu_gone(restarted["pid"])
                assert menu_pids() == []
                report["menubar"]["helper_death_no_survivor"] = True
                report["menubar"]["helper_death_stop_intent"] = True
                if observer:
                    observer("helper_death", helper, restarted)
                checks_passed = True
        finally:
            stop(helper)
            after = tree_inventory(relocated)
            report["bundle_unchanged"] = before == after
            report["ok"] = checks_passed and report["bundle_unchanged"]
            write_json(output / "tree-before.json", before)
            write_json(output / "tree-after.json", after)
            write_json(output / "smoke.json", report)
            if relocate:
                shutil.move(str(relocated), app)
            if before != after:
                raise AssertionError("Bundle changed during smoke")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    smoke(args.app.resolve(), args.output.resolve())
