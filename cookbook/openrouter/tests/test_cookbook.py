"""Exercise both command lines against a disposable loopback OpenRouter."""
import base64
import io
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import kit
import orkit
import uoink_lib as library
import video_state
import launch_video
from media_models import error_message, output_lock
transcribe = importlib.import_module("01_transcript_check")
recap = importlib.import_module("02_cited_recap")
teaser = importlib.import_module("04_teaser_clip")
compare = importlib.import_module("05_three_models")
bench = importlib.import_module("06_edit_bench")
explainer = importlib.import_module("08_explainer")
FIXTURE = ROOT / "tests" / "fixtures" / "cues.json"
KEY = "fixture-credential-only"
MODEL = orkit.DEFAULTS["video_model"]
PNG = b"\x89PNG\r\n\x1a\nfixture"
JPEG = b"\xff\xd8\xfffixture"
WEBP = b"RIFF\x04\x00\x00\x00WEBP"


def find_bash():
    """Git Bash or a Unix bash. The WSL launcher in System32 cannot open Windows paths."""
    found = shutil.which("bash")
    if found and os.name == "nt" and "system32" in found.lower():
        found = next((str(c) for c in (Path(os.environ.get("ProgramFiles", "")) / "Git/bin/bash.exe",)
                      if c.is_file()), None)
    return found


BASH = find_bash()


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, code=200, headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_call(self):
        server = self.server
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.loads(raw) if self.headers.get_content_type() == "application/json" else raw
        path = self.path.removeprefix("/api/v1")
        server.calls.append((self.command, path, body))
        expected = {"Authorization": f"Bearer {KEY}", "HTTP-Referer": "https://uoink.app",
                    "X-Title": "Uoink Cookbook"}
        if path == "/signed-image":
            if any(self.headers.get(k) for k in expected):
                return self.reply({}, 403)
            return self.reply(*server.responses[path])
        if not all(self.headers.get(k) == v for k, v in expected.items()):
            return self.reply({"error": {"message": "missing headers"}}, 401)
        if path in server.responses:
            return self.reply(*server.responses[path])
        if path in server.catalog:
            return self.reply({"data": server.catalog[path]})
        if path.startswith("/images/models/") and path.endswith("/endpoints"):
            return self.reply({"id": path, "endpoints": [{"provider_name": "Test provider", "pricing": [
                {"billable": "output_image", "unit": "image", "cost_usd": .05},
                {"billable": "input_text", "unit": "token", "cost_usd": .0002}]}]})
        if path in orkit.MODELS.values():
            return self.reply({"data": [{"id": MODEL, "supported_durations": [6],
                                         "supported_frame_images": ["first_frame"],
                                         "supported_resolutions": ["720p"],
                                         "pricing_skus": {"cents_per_video_output_second_720p": "2"}}]})
        if path == "/audio/transcriptions":
            return self.reply({"text": "The light was green.", "usage": {"seconds": 4, "cost": .01}})
        if path == "/chat/completions":
            text = "The light turns green. [00:00]\nA bell rings. [99:59]\nThe gate opens. [00:11]"
            return self.reply({"id": "chat-id", "choices": [{"message": {"content": text}}],
                               "usage": {"cost": .02}})
        if path == "/audio/speech":
            return self.reply(b"ID3fixture", headers={"X-Generation-Id": "speech-id"})
        if path == "/generation?id=speech-id":
            if server.misses:
                server.misses -= 1
                return self.reply({}, 404)
            return self.reply({"data": {"total_cost": .03}})
        if path == "/images":
            reference_failure = server.fail_reference and "input_references" in body
            if body["model"] == "bad-model" or body["model"] in server.fail_images or reference_failure:
                return self.reply({"error": {"message": "Unsupported model " + KEY}}, 422)
            return self.reply({"data": [{"b64_json": base64.b64encode(PNG).decode()}],
                               "usage": {"cost": server.image_costs.get(body["model"], .04)}})
        if path == "/videos":
            return self.reply({"id": "clip-id", "status": "pending"}, 202)
        if path == "/videos/clip-id":
            if server.blips:
                server.blips -= 1
                return self.reply({"error": {"message": "try again"}}, 503)
            status = server.statuses.pop(0) if len(server.statuses) > 1 else server.statuses[0]
            return self.reply({"id": "clip-id", "status": status, "urls": ["https://secret.test/token"],
                               **({"usage": {"cost": .12}} if status == "completed" else {})})
        if path == "/videos/clip-id/content?index=0":
            return self.reply(b"MP4fixture")
        return self.reply({"error": {"message": "unexpected endpoint"}}, 404)

    do_POST = do_GET = handle_call


class Cookbook(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "cookbook"
        shutil.copytree(ROOT, self.root, ignore=shutil.ignore_patterns("out", "runs.jsonl", "__pycache__", "sample"))
        sample = self.root / "sample"
        for kind in ("episode", "video"):
            (sample / kind).mkdir(parents=True)
            shutil.copyfile(FIXTURE, sample / kind / "cues.json")
        cues = json.loads(FIXTURE.read_text(encoding="utf-8"))["data"]["cues"]
        (sample / "video" / "pin.json").write_text(json.dumps({"seconds": 0, "lines": cues, "deep_link": "x"}))
        (sample / "episode" / "audio.mp3").write_bytes(b"ID3test")
        (sample / "video" / "frame.jpg").write_bytes(b"JPEGtest")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        self.server.catalog = {}
        self.server.responses = {}
        self.server.image_costs = {}
        self.server.fail_images = set()
        self.server.fail_reference = False
        self.server.calls = []
        self.server.misses = 0
        self.server.blips = 0
        self.server.statuses = ["completed"]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}/api/v1"
        self.enterContext(patch.dict(os.environ, OPENROUTER_BASE_URL=self.base, OPENROUTER_API_KEY=KEY,
                                     NO_PROXY="127.0.0.1", no_proxy="127.0.0.1"))
        self.enterContext(patch.object(orkit, "RUNS", self.root / "runs.jsonl"))
        self.enterContext(patch.object(orkit, "OUT", self.root / "out"))

    def invoke(self, number, *args, bash=False, ok=True):
        folder = self.root / "curl" if bash else self.root
        script = next(folder.glob(number + "_*." + ("sh" if bash else "py")))
        result = subprocess.run([BASH if bash else sys.executable, script.as_posix(), *args],
                                capture_output=True, encoding="utf-8", timeout=30,
                                env={**os.environ, "POLL_SECONDS": "0"})
        output = result.stdout + result.stderr
        self.assertNotIn(KEY, output)
        self.assertEqual(result.returncode == 0, ok, output)
        return output

    def receipts(self):
        return [json.loads(line) for line in orkit.RUNS.read_text().splitlines()]

    def test_words_and_citations(self):
        self.assertEqual(transcribe.wer("One TWO, three.", "one two three"), 0)
        self.assertEqual(transcribe.wer("one two three four", "one three five"), .5)
        self.assertEqual(transcribe.wer("one", "one two three"), 2)
        self.assertEqual(transcribe.wer("one two", ""), 1)
        self.assertEqual(library.mmss(3711.9), "61:51")
        self.assertEqual(library.citation_link("https://youtube.com/watch?v=a&t=85&start=7#old", 11.5),
                         "https://youtube.com/watch?v=a&t=9s")
        self.assertEqual(library.citation_link("https://example.test/e#old", 1), "https://example.test/e#t=0")
        data = library.load_sample(FIXTURE)
        md, script, dropped = recap.verify(
            "Light [00:00].\nWrong. [88:88]\nMixed. [00:11][01:00]\nUncited.\n"
            "Dr. Smith of the U.S. team opens the gate. [0:11]", data)
        # An abbreviation is not a second sentence, and [0:11] is the same second as [00:11].
        self.assertEqual(script, "Light.\nDr. Smith of the U.S. team opens the gate.\n")
        self.assertIn("#t=0", md)
        self.assertIn("[00:11]", md)
        self.assertNotIn("88:88", md)
        self.assertEqual(dropped, ["Wrong. [88:88]", "Mixed. [00:11][01:00]", "Uncited."])
        with self.assertRaisesRegex(ValueError, "No cited lines"):
            recap.verify("Uncited.", data)

    def test_poll_survives_a_blip_without_paying_twice(self):
        job = {"id": "clip-id", "model": MODEL, "history": []}
        self.server.blips = 2
        self.server.statuses = ["in_progress", "completed"]
        teaser.poll(job, 10, interval=.01)
        self.assertEqual((orkit.OUT / "04/teaser.mp4").read_bytes(), b"MP4fixture")
        self.assertFalse([c for c in self.server.calls if c[:2] == ("POST", "/videos")])
        # A job that never finishes ends with the resume line, not a new submission.
        self.server.statuses = ["pending"]
        with self.assertRaisesRegex(ValueError, "--resume clip-id"):
            teaser.poll({"id": "clip-id", "model": MODEL, "history": []}, .2, interval=.01)

    def test_key_with_line_break_is_refused_before_any_request(self):
        with patch.dict(os.environ, OPENROUTER_API_KEY=KEY + "\r"):
            with self.assertRaisesRegex(SystemExit, "space or line break"):
                orkit.models("video")
        self.assertEqual(self.server.calls, [])

    def test_cli_paging_pin_audio(self):
        first = library.load_sample(FIXTURE)
        first["page"]["next_offset"] = 2
        second = {"page": {"next_offset": None}, "cues": [{"start": 20, "end": 22, "text": "End"}]}
        with patch.object(library, "cli", side_effect=[{"data": first}, {"data": second}]) as cli:
            self.assertEqual(library.cues("item")["cue_count"], 3)
            self.assertEqual(cli.call_args.args[-2:], ("--offset", "2"))
        pin = {"seconds": 11, "lines": second["cues"], "deep_link": "https://example.test/#t=9"}
        with patch.object(library, "cli", return_value={"pins": [pin]}):
            self.assertEqual(library.moment("item"), pin)
        with patch.object(library, "cli", side_effect=[{"episodes": [{"id": 3, "yoink_video_id": "item"}]},
                                                       {"local_path": "episode.mp3"}]) as cli:
            self.assertEqual(library.episode_audio("item"), Path("episode.mp3"))
            self.assertEqual(cli.call_args.args, ("call", "download_podcast_episode", "episode_id=3"))

    def test_speech_lookup_retries_and_logs(self):
        self.server.misses = 1
        with patch("orkit.time.sleep") as sleep:
            _, cost = orkit.speech("voice-model", "voice", "Line.", orkit.OUT / "line.mp3", "02")
        self.assertEqual(cost, .03)
        sleep.assert_called_once()
        rows = self.receipts()
        self.assertEqual([r["ok"] for r in rows], [False, True, True])
        self.assertEqual(rows[-1]["generation_id"], "speech-id")
        self.assertEqual(rows[-1]["cost"], .03)
        self.assertEqual(self.server.calls[0][2]["response_format"], "mp3")

    def exercise_recipes(self, bash):
        self.assertIn("25.00%", self.invoke("01", bash=bash))
        sent = self.server.calls[0][2]
        if bash:
            self.assertIn(b'name="file"', sent)
            self.assertIn(b"ID3test", sent)
        else:
            self.assertEqual(base64.b64decode(sent["input_audio"]["data"], validate=True), b"ID3test")
        self.invoke("02", bash=bash)
        self.assertNotIn("bell", (orkit.OUT / "02/script.txt").read_text())
        self.assertIn("#t=9", (orkit.OUT / "02/recap.md").read_text())
        self.assertEqual((orkit.OUT / "02/recap.mp3").read_bytes(), b"ID3fixture")
        self.invoke("03", bash=bash)
        self.assertEqual(self.server.calls[-1][2]["input_references"][0]["image_url"]["url"],
                         "data:image/jpeg;base64,SlBFR3Rlc3Q=")
        self.invoke("04", bash=bash)
        post = next(body for _, path, body in self.server.calls if path == "/videos")
        self.assertEqual(post["frame_images"][0]["frame_type"], "first_frame")
        self.assertIs(post["generate_audio"], False)
        self.assertEqual((orkit.OUT / "04/teaser.mp4").read_bytes(), b"MP4fixture")
        self.invoke("05", "--model", "bad-model", "model2", "model3", bash=bash)
        rows = json.loads((orkit.OUT / "05/benchmark.json").read_text())
        self.assertEqual([r["ok"] for r in rows], [False] + [True] * 5)
        self.assertIn("Unsupported model", (orkit.OUT / "05/benchmark.md").read_text())
        self.assertNotIn(KEY, json.dumps(rows))
        self.assertEqual(rows[-1]["cost"], .03)
        self.assertEqual(len(self.receipts()), len(self.server.calls))
        for row in self.receipts():
            self.assertTrue({"timestamp", "recipe", "endpoint", "model", "seconds", "cost",
                             "generation_id", "output_path"} <= row.keys())

    def test_python_recipes(self):
        self.exercise_recipes(False)

    @unittest.skipUnless(BASH and shutil.which("curl"), "requires Bash and curl")
    def test_curl_recipes(self):
        out = self.root / "out"
        self.invoke("01", bash=True)
        sent = self.server.calls[0][2]
        self.assertIn(b'name="file"', sent)
        self.assertIn(b"ID3test", sent)
        text = self.invoke("02", bash=True)
        self.assertIn("chat cost: $0.02", text)
        self.assertIn("speech cost: $0.03", text)
        speech = next(body for _, path, body in self.server.calls if path == "/audio/speech")
        self.assertEqual(speech["response_format"], "mp3")
        self.assertNotIn("[", speech["input"])
        self.assertEqual((out / "02/recap.curl.mp3").read_bytes(), b"ID3fixture")
        self.invoke("03", bash=True)
        self.assertEqual(self.server.calls[-1][2]["input_references"][0]["image_url"]["url"],
                         "data:image/jpeg;base64,SlBFR3Rlc3Q=")
        self.assertEqual((out / "03/cover.curl.png").read_bytes(), PNG)
        self.server.statuses = ["pending", "completed"]
        text = self.invoke("04", bash=True)
        self.assertIn("pending", text)
        self.assertIn("completed", text)
        self.assertEqual((out / "04/teaser.curl.mp4").read_bytes(), b"MP4fixture")
        self.assertNotIn("secret.test", (out / "04/status.curl.json").read_text())
        posts = len([c for c in self.server.calls if c[:2] == ("POST", "/videos")])
        self.assertIn("completed", self.invoke("04", "--resume", "clip-id", bash=True))
        self.assertEqual(len([c for c in self.server.calls if c[:2] == ("POST", "/videos")]), posts)
        self.server.statuses = ["pending"]
        os.environ["TIMEOUT"] = "0"
        self.addCleanup(os.environ.pop, "TIMEOUT", None)
        self.assertIn("--resume clip-id", self.invoke("04", "--resume", "clip-id", bash=True, ok=False))
        os.environ.pop("TIMEOUT")
        self.server.statuses = ["completed"]
        self.assertEqual(self.invoke("05", bash=True).count("HTTP 200"), 3)

    def test_video_lifecycle(self):
        self.server.statuses = ["pending", "in_progress", "completed"]
        job = video_state.restore("clip-id", "video-model")
        teaser.poll(job, 10, interval=0)
        self.assertEqual([s["status"] for s in job["history"]], ["pending", "in_progress", "completed"])
        self.assertNotIn("secret.test", (orkit.OUT / "04/job.json").read_text())
        for status in ("failed", "cancelled", "expired"):
            self.server.statuses = [status]
            with self.assertRaisesRegex(ValueError, status):
                teaser.poll(job, 10, interval=0)

    def test_video_timeout_resume_guard(self):
        self.server.statuses = ["pending"]
        output = self.invoke("04", "--timeout", "0.25", ok=False)
        self.assertIn("--resume clip-id", output)
        self.server.statuses = ["completed"]
        self.invoke("04", "--resume", "clip-id")
        self.assertEqual(sum(path == "/videos" for _, path, _ in self.server.calls), 1)
        history = json.loads((orkit.OUT / "04/job.json").read_text())["history"]
        self.assertEqual(history[-1]["status"], "completed")
        for _ in range(9):
            orkit.log_run(endpoint="/videos", method="POST")
        self.assertIn("--yes-more-video", self.invoke("04", ok=False))
        self.invoke("04", "--yes-more-video")
        self.assertEqual(sum(path == "/videos" for _, path, _ in self.server.calls), 2)
        self.assertIn("duration", self.invoke("04", "--duration", "7", ok=False))

    def test_offline_preview_help_and_missing_key(self):
        with patch.dict(os.environ, OPENROUTER_API_KEY=""):
            for n in ("01", "02", "03", "04", "05"):
                self.invoke(n, "--help")
            self.assertIn("pricing_skus", self.invoke("04", "--dry-run"))
            output = self.invoke("02", ok=False).strip()
            self.assertEqual(len(output.splitlines()), 1)
            self.assertIn("OPENROUTER_API_KEY", output)
        self.assertFalse(self.server.calls)

    def test_live_preview_only_reads_prices(self):
        self.assertIn("$0.120000", self.invoke("04", "--dry-run"))
        self.assertEqual([(m, p) for m, p, _ in self.server.calls], [("GET", "/videos/models")])

    def test_missing_speech_price_keeps_audio(self):
        self.server.misses = 100
        clock = [100.0]

        def advance(seconds):
            clock[0] += seconds

        with patch("orkit.time.sleep", side_effect=advance), patch("orkit.time.monotonic", side_effect=lambda: clock[0]):
            path = orkit.OUT / "unpriced.mp3"
            _, cost = orkit.speech("model", "voice", "Line.", path, "02")
        self.assertIsNone(cost)
        self.assertIsNone(self.receipts()[-1]["cost"])
        self.assertEqual(path.read_bytes(), b"ID3fixture")
        self.assertEqual(clock[0], 120)

    def test_image_url_download_has_no_auth(self):
        url = "https://example.test/image?signature=fixture"
        with patch.object(orkit, "request", return_value=(b"image", {})) as download:
            self.assertEqual(orkit.image_bytes({"data": [{"url": url}]}), b"image")
        download.assert_called_once_with("GET", url, {}, None, 120)
        for data in ([], [None], [{}]):
            with self.assertRaises(ValueError):
                orkit.image_bytes({"data": data})

    def media_lists(self):
        def record(mid, day, **params):
            return {"id": mid, "name": mid.title(), "created": 1704067200 + day * 86400, **params}

        def image(mid, refs, day):
            return record(mid, day, endpoints=f"/api/v1/images/models/{mid}/endpoints",
                          supported_parameters={"input_references": {"type": "range", "min": 0, "max": refs}})

        self.server.catalog = {
            orkit.MODELS["image"]: [image("lab/first", 1, 1), image("lab/second", 2, 2), image("lab/plain", 0, 3)],
            orkit.MODELS["speech"]: [record("lab/speech", 4, output_modalities=[{
                "supported_parameters": {"voice": {"values": ["Ada", "Bea"]}}}])],
            orkit.MODELS["transcription"]: [record("lab/ears", 5)],
            orkit.MODELS["video"]: [record("lab/video", 6, supported_durations=[6, 2],
                                           supported_resolutions=["1080p", "480p", "720p"],
                                           supported_frame_images=["first_frame"],
                                           pricing_skus={"duration_seconds_480p": ".02"})]}

    def edits(self, directory):
        directory.mkdir(parents=True)
        tasks = []
        for name in ("visor", "rover"):
            (directory / (name + ".jpg")).write_bytes(name.encode())
            tasks.append({"id": name, "image": name + ".jpg", "instruction": "Recolor the " + name + "."})
        path = directory / "tasks.json"
        orkit.save_json(path, {"tasks": tasks})
        return path

    def posts(self):
        return [(p, b) for m, p, b in self.server.calls if m == "POST"]

    def test_edit_plan_receipts_and_retry(self):
        self.media_lists()
        tasks = self.edits(self.root / "my tasks")
        args = ["--tasks", str(tasks), "--model", "lab/first", "lab/second", "lab/plain", "no/model"]
        plan = self.invoke("06", *args, "--dry-run")
        for description in ("4 edit calls", "unknown image model", "cannot take a reference", "input_text", "token"):
            self.assertIn(description, plan)
        self.assertEqual([p for _, p, _ in self.server.calls], [
            "/images/models", "/images/models/lab/first/endpoints", "/images/models/lab/second/endpoints"])
        self.assertEqual(self.posts(), [])

        self.server.image_costs.update({"lab/first": .02, "lab/second": .05})
        self.server.fail_images.add("lab/first")
        self.invoke("06", *args)
        folder = orkit.OUT / "06"

        def rows():
            return json.loads((folder / "results.json").read_bytes())

        self.assertEqual([r["ok"] for r in rows()], [False, True, False, True])
        self.assertEqual(len(self.posts()), 4)
        for row, (_, body) in zip(rows(), self.posts()):
            self.assertEqual(body["prompt"], bench.PREFIX + "Recolor the " + row["task"] + ".")
            ref, = body["input_references"]
            self.assertEqual(ref["type"], "image_url")
            self.assertEqual(base64.b64decode(ref["image_url"]["url"].split(",")[1]), row["task"].encode())
            if row["ok"]:
                self.assertEqual((folder / row["file"]).read_bytes(), PNG)
                self.assertEqual(row["bytes"], len(PNG))
            else:
                self.assertIn("422", row["error"])
        self.assertNotIn(KEY, (folder / "benchmark.md").read_text(encoding="utf-8"))

        self.server.fail_images.clear()
        self.invoke("06", *args, "--only", "visor")
        self.assertEqual(len(rows()), 4)
        self.assertEqual(self.posts()[4][1]["model"], "lab/first")
        self.assertIn("1 edit call planned", self.invoke("06", *args))
        self.assertEqual(len(self.posts()), 6)
        md = (folder / "benchmark.md").read_text(encoding="utf-8")
        self.assertIn("## visor", md)
        self.assertIn("## rover", md)
        self.assertIn("| lab/first | 2 | $0.040000 | $0.020000 | 1.0x |", md)
        self.assertIn("| lab/second | 2 | $0.100000 | $0.050000 | 2.5x |", md)
        self.assertIn("0 edit calls", self.invoke("06", *args))
        (folder / "rover/lab-second.png").rename(folder / "rover/archived.png")
        self.invoke("06", *args)
        self.assertEqual(self.posts()[6][1]["model"], "lab/second")
        self.invoke("06", *args, "--only", "visor", "--force")
        self.assertEqual(len(self.posts()), 9)
        self.assertEqual(len(self.receipts()), len(self.server.calls))

    def test_comparison_checkpoints_each_pair_and_skips_saved_rows(self):
        args = ["--model", "bad-model", "img2", "img3"]
        real_api = orkit.api

        def interrupt(method, endpoint, body, **kwargs):
            if body["model"] == "img3":
                raise KeyboardInterrupt()
            return real_api(method, endpoint, body, **kwargs)

        with patch.object(sys, "argv", ["05", *args]), patch.object(orkit, "api", side_effect=interrupt), \
                patch.object(library, "SAMPLE", self.root / "sample"), self.assertRaises(KeyboardInterrupt):
            compare.main()
        book = orkit.OUT / "05/benchmark.json"
        rows = json.loads(book.read_bytes())
        self.assertEqual([(r["model"], r["ok"]) for r in rows], [("bad-model", False), ("img2", True)])
        self.invoke("05", *args)
        self.assertEqual(len(self.posts()), 6)
        self.assertEqual(len(json.loads(book.read_bytes())), 6)
        self.invoke("05", "--model", "img3", "img2", "bad-model")
        self.assertEqual(len(self.posts()), 6)
        self.invoke("05", *args, "--force")
        self.assertEqual(len(self.posts()), 12)

    def signed_image_fixture(self):
        # Route the fixture's HTTPS URL to loopback even when the recipe runs in Bash's child Python.
        signed = "https://media.invalid/picture?signature=fixture"
        shim = self.root / "test-transport"
        shim.mkdir()
        (shim / "sitecustomize.py").write_text(
            "from urllib.request import OpenerDirector\n"
            "original = OpenerDirector.open\n"
            "def fixture_open(self, req, *args, **kwargs):\n"
            f"    if req.full_url == {signed!r}: req.full_url = {self.base + '/signed-image'!r}\n"
            "    return original(self, req, *args, **kwargs)\n"
            "OpenerDirector.open = fixture_open\n", encoding="utf-8")
        self.enterContext(patch.dict(os.environ, PYTHONPATH=str(shim)))
        self.server.responses["/images"] = ({"usage": {"cost": .04}, "data": [{"url": signed}]}, 200)
        self.server.responses["/signed-image"] = ({}, 503)
        return signed

    def test_paid_image_retries_download_without_a_second_post(self):
        self.media_lists()
        tasks = self.edits(self.root / "sample/edits")
        signed = self.signed_image_fixture()
        for recipe, args in [("06", ["--tasks", str(tasks), "--model", "lab/first", "--only", "visor"]),
                             ("07", ["lab/plain"])]:
            with self.subTest(recipe=recipe):
                folder = orkit.OUT / recipe
                count = len(self.posts())
                self.server.responses["/signed-image"] = ({}, 503)
                self.invoke(recipe, *args, ok=False)
                cached, = folder.rglob("*.response.json")
                self.assertEqual(json.loads(cached.read_bytes())["data"][0]["url"], signed)
                if recipe == "06":
                    before, = json.loads((folder / "results.json").read_bytes())
                    self.assertEqual((before["ok"], before["cost"]), (False, .04))
                    self.assertIn("0 edit calls", self.invoke(recipe, *args, "--dry-run"))
                self.server.responses["/signed-image"] = (JPEG, 200)
                self.invoke(recipe, *args)
                self.assertEqual(len(self.posts()), count + 1)
                jpg, = folder.rglob("*.jpg")
                self.assertEqual(jpg.read_bytes(), JPEG)
                for file in folder.rglob("*"):
                    if file.is_file():
                        self.assertNotIn(signed.encode(), file.read_bytes())
                if recipe == "06":
                    after, = json.loads((folder / "results.json").read_bytes())
                    self.assertEqual((after["ok"], after["cost"], after["seconds"]), (True, .04, before["seconds"]))

    def test_edit_decode_failure_keeps_the_paid_response_until_force(self):
        self.media_lists()
        tasks = self.edits(self.root / "tasks")
        args = ["--tasks", str(tasks), "--model", "lab/first", "--only", "visor"]
        self.server.responses["/images"] = ({"data": [{"b64_json": "!"}], "usage": {"cost": .04}}, 200)
        self.invoke("06", *args, ok=False)
        del self.server.responses["/images"]
        self.invoke("06", *args, ok=False)
        row, = json.loads((orkit.OUT / "06/results.json").read_bytes())
        self.assertEqual((row["ok"], row["cost"]), (False, .04))
        self.assertEqual(len(self.posts()), 1)
        self.invoke("06", *args, "--force")
        self.assertEqual((orkit.OUT / "06/visor/lab-first.png").read_bytes(), PNG)
        self.assertEqual(len(self.posts()), 2)

    def test_invalid_json_is_retried_on_resume(self):
        self.media_lists()
        tasks = self.edits(self.root / "sample/edits")
        raw = b'  {"truncated":'
        for recipe, endpoint, args in [
                ("06", "/images", ["--tasks", str(tasks), "--model", "lab/first", "--only", "visor"]),
                ("07", "/audio/transcriptions", ["lab/ears"]),
                ("07", "/videos", ["lab/video", "--yes-video"])]:
            with self.subTest(recipe=recipe):
                self.server.responses[endpoint] = (raw, 200)
                posts = len(self.posts())
                self.invoke(recipe, *args, ok=False)
                self.assertFalse(list((orkit.OUT / recipe).rglob("*.response.json")))
                del self.server.responses[endpoint]
                self.invoke(recipe, *args)
                self.assertEqual(len(self.posts()), posts + 2)

    def test_parallel_edit_does_not_buy_another_image(self):
        self.media_lists()
        tasks = self.edits(self.root / "tasks")
        with output_lock(orkit.OUT / "06"):
            result = self.invoke("06", "--tasks", str(tasks), "--model", "lab/first", ok=False)
        self.assertIn("Another run", result)
        self.assertFalse(self.posts())

    def test_edit_checkpoint_survives_an_interrupted_write(self):
        self.media_lists()
        tasks = self.edits(self.root / "my tasks")
        argv = ["06", "--tasks", str(tasks), "--model", "lab/first", "--only", "visor"]
        with patch.object(sys, "argv", argv), patch.object(bench, "finish_edit", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                bench.main()
        self.assertEqual(len(self.posts()), 1)
        self.assertTrue((orkit.OUT / "06/pending.json").is_file())
        self.invoke("06", *argv[1:])
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual((orkit.OUT / "06/visor/lab-first.png").read_bytes(), PNG)
        row, = json.loads((orkit.OUT / "06/results.json").read_bytes())
        self.assertTrue(row["ok"])
        self.assertEqual(row["cost"], .04)

    def test_edit_totals_with_unknown_cost(self):
        row = dict(task="visor", model="first", file="visor/m.png", bytes=3, cost=None,
                   seconds=2.4, ok=True, error=None)
        text = bench.benchmark([row, {**row, "model": "second", "cost": 0.0}], ["first", "second"])
        self.assertIn("| first | 1 | unknown | unknown | n/a | 2.40 |", text)
        self.assertIn("| second | 1 | $0.000000 | $0.000000 | n/a | 2.40 |", text)

    @unittest.skipUnless(BASH and shutil.which("curl"), "requires Bash and curl")
    def test_curl_edit_defaults_overrides_and_skip(self):
        self.edits(self.root / "sample/edits")
        self.invoke("06", bash=True)
        body = self.posts()[0][1]
        self.assertNotIn("output_format", body)
        self.assertEqual(body["model"], orkit.DEFAULTS["edit_models"][0])
        self.assertEqual(body["prompt"], bench.PREFIX + "Recolor the visor.")
        self.invoke("06", bash=True)
        self.assertEqual(len(self.posts()), 1)
        self.invoke("06", "--force", bash=True)
        self.invoke("06", (self.root / "sample/video/frame.jpg").as_posix(), "Draw a ring.", "lab/third", bash=True)
        self.assertEqual(len(self.posts()), 3)
        self.assertEqual(self.posts()[-1][1]["model"], "lab/third")
        self.assertEqual(self.posts()[-1][1]["input_references"], [orkit.image_ref(self.root / "sample/video/frame.jpg")])
        files = list((orkit.OUT / "06").rglob("*.png"))
        self.assertEqual([p.read_bytes() for p in files], [PNG] * 2)

    @unittest.skipUnless(BASH and shutil.which("curl"), "requires Bash and curl")
    def test_curl_recovers_temp_reply_and_downloads_signed_image(self):
        self.edits(self.root / "sample/edits")
        signed = self.signed_image_fixture()
        self.invoke("06", bash=True, ok=False)
        reply, = (orkit.OUT / "06/curl").rglob("edit.curl.json")
        self.assertNotIn(signed, reply.read_text())
        self.assertIn("--force", self.invoke("06", bash=True, ok=False))
        self.assertEqual(len(self.posts()), 1)
        # A complete temporary reply from the previous script can still be recovered.
        orkit.save_json(reply, {"data": [{"url": signed}]})
        (reply.parent / "submitting").mkdir()  # stale lock from the older script
        reply.rename(reply.with_suffix(".json.tmp"))  # stopped between curl and mv
        self.server.responses["/signed-image"] = (WEBP, 200)
        self.invoke("06", bash=True)
        self.assertEqual(reply.with_suffix(".webp").read_bytes(), WEBP)
        self.assertNotIn(signed, reply.read_text())
        self.server.responses["/signed-image"] = ({}, 403)
        self.invoke("06", bash=True)
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(sum(p == "/signed-image" for _, p, _ in self.server.calls), 2)
        saved = reply.read_bytes()
        reply.rename(reply.with_suffix(".json.tmp"))
        self.server.responses["/images"] = ({}, 503)
        self.invoke("06", "--force", bash=True, ok=False)
        self.assertEqual(reply.read_bytes(), saved)
        self.invoke("06", bash=True)
        self.assertEqual(len(self.posts()), 2)

    def test_edit_costs_separate_successful_rows_from_total_spend(self):
        good = dict(task="visor", model="first", file="m.png", error=None, seconds=2, bytes=1, ok=True, cost=.02)
        failed = {**good, "file": None, "error": "", "ok": False, "cost": .10, "seconds": 9}
        second = {**good, "model": "second", "cost": .04}
        models = ["first", "second"]
        text = bench.benchmark([good, failed, second], models)
        self.assertIn("| first | 1 | $0.120000 | $0.020000 | 1.0x | 2.00 |", text)
        self.assertIn("| second | 1 | $0.040000 | $0.040000 | 2.0x | 2.00 |", text)
        self.assertIn("| error |", text)
        self.assertEqual(error_message(TimeoutError()), "TimeoutError")
        text = bench.benchmark([good, {**failed, "cost": None}, second], models)
        self.assertIn("| first | 1 | unknown | $0.020000 | 1.0x | 2.00 |", text)
        self.assertIn("| second | 1 | $0.040000 | $0.040000 | 2.0x |", text)
        text = bench.benchmark([{**good, "cost": 0}, second], models)
        self.assertIn("| first | 1 | $0.000000 | $0.000000 | n/a |", text)
        self.assertIn("| second | 1 | $0.040000 | $0.040000 | n/a |", text)

    def test_kit_keeps_each_result_and_the_unrounded_cost(self):
        self.server.image_costs["lab/ok"] = .037126
        models = [{"id": mid} for mid in ("bad-model", "lab/ok")]
        out, rows = kit.make_images(models, "Edit this.", "1:1", JPEG)
        self.assertEqual((out / "photo.jpg").read_bytes(), JPEG)
        self.assertIn("422", rows[0]["error"])
        self.assertIsNone(rows[0]["file"])
        self.assertEqual((out / rows[1]["file"]).read_bytes(), PNG)
        self.assertEqual(rows[1]["cost"], .037126)
        self.assertEqual(json.loads((out / "results.json").read_bytes()), rows)
        self.assertEqual(len(self.posts()), 2)
        self.assertTrue(self.posts()[1][1]["input_references"][0]["image_url"]["url"].startswith("data:image/jpeg;"))
        self.server.responses["/images"] = ({"error": {"message": "No image today"}, "usage": {"cost": .017}}, 200)
        again, failed = kit.make_images(models[1:], "Try it.", "1:1")
        self.assertNotEqual(out, again)
        self.assertEqual((failed[0]["error"], failed[0]["cost"]), ("No image today", .017))

    def test_kit_and_cover_keep_signed_urls_off_disk(self):
        signed = self.signed_image_fixture()
        for fails in (False, True):
            with self.subTest(fails=fails):
                rows = [{"url": signed}, {"url": signed + "-second"}]
                self.server.responses["/images"] = ({"data": rows, "usage": {"cost": .04}}, 200)
                self.server.responses["/signed-image"] = ({}, 503) if fails else (JPEG, 200)
                self.invoke("03", ok=not fails)
                request = orkit.request

                def local_request(method, url, headers, payload, timeout):
                    if url == signed:
                        url = self.base + "/signed-image"
                    return request(method, url, headers, payload, timeout)

                with patch.object(orkit, "request", local_request):
                    out, result = kit.make_images([{"id": "m"}], "Edit.", "1:1")
                self.assertEqual(bool(result[0]["error"]), fails)
                if not fails:
                    self.assertEqual((orkit.OUT / "03/cover.jpg").read_bytes(), JPEG)
                    self.assertEqual((out / result[0]["file"]).read_bytes(), JPEG)
                for file in orkit.OUT.rglob("*"):
                    if file.is_file():
                        self.assertNotIn(signed.encode(), file.read_bytes(), file)
                for receipt in self.receipts():
                    self.assertTrue((self.root / receipt["output_path"]).is_file())

    @unittest.skipUnless(BASH and shutil.which("curl"), "requires Bash and curl")
    def test_curl_cover_saves_url_images_and_scrubs_failed_replies(self):
        signed = self.signed_image_fixture()
        rows = [{"url": signed}, {"url": signed + "-extra"}]
        self.server.responses["/images"] = ({"data": rows}, 200)
        for mode in ("url", "failed", "both"):
            with self.subTest(mode=mode):
                if mode == "both":
                    rows[0]["b64_json"] = base64.b64encode(JPEG).decode()
                self.server.responses["/signed-image"] = (JPEG, 200) if mode == "url" else ({}, 503)
                self.invoke("03", bash=True, ok=mode != "failed")
                folder = orkit.OUT / "03"
                if mode != "failed":
                    self.assertEqual((folder / "cover.curl.jpg").read_bytes(), JPEG)
                for file in folder.iterdir():
                    self.assertNotIn(signed.encode(), file.read_bytes())

    @unittest.skipUnless(BASH and shutil.which("curl"), "requires Bash and curl")
    def test_curl_failed_force_scrubs_an_older_saved_url(self):
        self.edits(self.root / "sample/edits")
        signed = self.signed_image_fixture()
        self.server.responses["/signed-image"] = (JPEG, 200)
        self.invoke("06", bash=True)
        cache, = (orkit.OUT / "06").rglob("edit.curl.json")
        body = json.loads(cache.read_bytes())
        body["data"][0]["url"] = signed
        orkit.save_json(cache, body)
        self.server.responses["/images"] = ({}, 503)
        self.invoke("06", "--force", bash=True, ok=False)
        self.assertNotIn(signed.encode(), cache.read_bytes())
        self.invoke("06", bash=True)
        self.assertEqual(len(self.posts()), 2)

    @unittest.skipUnless(BASH and shutil.which("curl"), "requires Bash and curl")
    def test_curl_resumes_after_image_write_failure_without_a_request(self):
        self.edits(self.root / "sample/edits")
        signed = self.signed_image_fixture()
        self.server.responses["/signed-image"] = (PNG, 200)
        self.invoke("06", bash=True)
        cache, = (orkit.OUT / "06").rglob("edit.curl.json")
        self.server.responses["/signed-image"] = (JPEG, 200)
        blocked = cache.with_suffix(".jpg")
        blocked.mkdir()
        self.invoke("06", "--force", bash=True, ok=False)
        self.assertNotIn(signed.encode(), cache.read_bytes())
        calls = len(self.server.calls)
        blocked.rmdir()
        self.invoke("06", bash=True)
        self.assertEqual(blocked.read_bytes(), JPEG)
        self.assertEqual(len(self.server.calls), calls)

    def test_http_200_error_is_retried_on_resume(self):
        self.media_lists()
        tasks = self.edits(self.root / "sample/edits")
        for recipe, endpoint, args in [
                ("06", "/images", ["--tasks", str(tasks), "--model", "lab/first", "--only", "visor"]),
                ("07", "/images", ["lab/plain"]), ("07", "/audio/transcriptions", ["lab/ears"])]:
            with self.subTest(endpoint=endpoint, recipe=recipe):
                self.server.responses[endpoint] = ({"error": {"message": "try later"}, "usage": {"cost": .01}}, 200)
                self.invoke(recipe, *args, ok=False)
                self.assertFalse(list((orkit.OUT / recipe).rglob("*.response.json")))
                receipt = next(row for row in reversed(self.receipts()) if row["endpoint"] == endpoint)
                self.assertEqual((receipt["ok"], receipt["cost"]), (False, .01))
                del self.server.responses[endpoint]
                posts = len(self.posts())
                self.invoke(recipe, *args)
                self.assertEqual(len(self.posts()), posts + 1)

    def test_legacy_bad_reply_is_cleared_before_retry(self):
        self.media_lists()
        tasks = self.edits(self.root / "sample/edits")
        launch = importlib.import_module("07_new_model")
        model = self.server.catalog["/images/models"][-1]
        _, path, body = launch.requests_for("image", model, None, orkit.OUT / "07/lab-plain")[0]
        voice = self.server.catalog["/audio/speech/models"][0]
        _, audio, speech = launch.requests_for("speech", voice, None, orkit.OUT / "07/lab-speech")[0]
        for recipe, response, bad, args in [
                ("06", orkit.OUT / "06/visor/lab-first.response.json", b"<html>oops",
                 ["--tasks", str(tasks), "--model", "lab/first", "--only", "visor"]),
                ("07", launch.response_path(path, body), b'{"error":{"message":"failed"}}', ["lab/plain"]),
                ("07", launch.response_path(audio, speech), b'{"error":"no audio"}', ["lab/speech"])]:
            with self.subTest(recipe=recipe):
                orkit.save(response, bad)
                before = len(self.posts())
                self.invoke(recipe, *args, ok=False)
                self.assertFalse(response.exists())
                self.assertEqual(len(self.posts()), before)
                self.invoke(recipe, *args)
                self.assertEqual(len(self.posts()), before + 1)

    def test_speech_rejects_http_200_json_error_before_writing_audio(self):
        self.media_lists()
        for headers in ({}, {"Content-Type": "application/json"}):
            with self.subTest(headers=headers):
                self.server.responses["/audio/speech"] = ({"error": {"message": "no audio"}}, 200, headers)
                self.invoke("07", "lab/speech", ok=False)
                self.assertFalse(list((orkit.OUT / "07/lab-speech").glob("*.mp3")))
        self.server.responses["/audio/speech"] = (b"<html>Service error</html>", 200, {"Content-Type": "text/html"})
        self.invoke("07", "lab/speech", ok=False)
        self.assertFalse(list((orkit.OUT / "07/lab-speech").glob("*.mp3")))
        del self.server.responses["/audio/speech"]
        self.invoke("07", "lab/speech")
        self.assertEqual((orkit.OUT / "07/lab-speech/speech.mp3").read_bytes(), b"ID3fixture")

    def test_image_formats_skip_saved_work_and_survive_force(self):
        self.media_lists()
        tasks = self.edits(self.root / "tasks")
        args = ["--tasks", str(tasks), "--model", "lab/first", "--only", "visor"]
        comparison = ["--model", "a", "b", "c"]
        def return_image(data):
            self.server.responses["/images"] = ({"data": [{"b64_json": base64.b64encode(data).decode()}]}, 200)
        return_image(JPEG)
        self.invoke("03")
        self.assertEqual((orkit.OUT / "03/cover.jpg").read_bytes(), JPEG)
        self.invoke("05", *comparison)
        self.invoke("06", *args)
        self.invoke("07", "lab/plain")
        self.assertIn("image.jpg", (orkit.OUT / "07/lab-plain/receipt.md").read_text())
        posts = len(self.posts())
        self.invoke("05", *comparison)
        self.assertIn("0 edit calls", self.invoke("06", *args))
        self.assertIn("Already saved", self.invoke("07", "lab/plain"))
        self.assertEqual(len(self.posts()), posts)
        return_image(WEBP)
        self.invoke("03")
        self.invoke("06", *args, "--force")
        self.invoke("07", "lab/plain", "--force")
        for stem in ("03/cover", "06/visor/lab-first", "07/lab-plain/image"):
            self.assertFalse((orkit.OUT / stem).with_suffix(".jpg").exists())
            self.assertEqual((orkit.OUT / stem).with_suffix(".webp").read_bytes(), WEBP)

    def test_no_clip_and_image_formats_in_explainer(self):
        cover = orkit.OUT / "03/cover.jpg"
        edit = orkit.OUT / "06/task/model.webp"
        orkit.save(cover, JPEG)
        orkit.save(orkit.OUT / "02/recap.mp3", b"audio")
        orkit.save(orkit.OUT / "04/teaser.mp4", b"clip")
        with patch("shutil.which", return_value="tool"), patch.object(explainer, "duration", return_value=2), \
                patch.object(sys, "argv", ["08", "--dry-run", "--no-clip"]), \
                patch.object(explainer, "arguments", wraps=explainer.arguments) as build, patch("builtins.print"):
            explainer.main()
            self.assertEqual(build.call_args.args[2:4], ([cover], None))
            orkit.save(edit, WEBP)
            explainer.main()
            self.assertEqual(build.call_args.args[2:4], ([edit], None))
        self.assertIn("not allowed", self.invoke("08", "--clip", "a.mp4", "--no-clip", ok=False))

    def test_newest_and_unknown_model(self):
        self.media_lists()
        video = self.server.catalog[orkit.MODELS["video"]][0]
        self.server.catalog[orkit.MODELS["video"]] += [
            {**video, "id": f"v/{i}", "created": video["created"] + i} for i in range(1, 13)]
        lines = self.invoke("07", "--newest").splitlines()
        self.assertEqual(len(lines), 10)
        self.assertEqual([line.split()[-2] for line in lines], [f"v/{i}" for i in range(12, 2, -1)])
        self.server.calls.clear()
        lines = self.invoke("07", "--newest", "image").splitlines()
        self.assertEqual([l.split()[-2] for l in lines], ["lab/plain", "lab/second", "lab/first"])
        days = (datetime.now(timezone.utc).date() - datetime.fromtimestamp(1704326400, timezone.utc).date()).days
        self.assertIn(f"2024-01-04 ({days} days ago)", lines[0])
        self.assertEqual([p for _, p, _ in self.server.calls], ["/images/models"])
        self.assertIn("--newest", self.invoke("07", "missing", ok=False))
        self.assertEqual(self.posts(), [])

    def test_missing_image_capabilities_and_endpoint_prices(self):
        self.media_lists()
        first, second, plain = self.server.catalog[orkit.MODELS["image"]]
        first["supported_parameters"]["input_references"]["max"] = None
        second["endpoints"] = None
        tasks = self.edits(self.root / "edits")
        plan = self.invoke("06", "--dry-run", "--tasks", str(tasks), "--model", first["id"], second["id"])
        self.assertIn("cannot take a reference", plan)
        self.assertIn("price unavailable", plan)
        self.assertIn("price unavailable", self.invoke("07", second["id"], "--dry-run"))
        endpoint = plain["endpoints"].removeprefix("/api/v1")
        for response in [({"endpoints": None}, 200), ({}, 200), ({}, 404), ({}, 500)]:
            self.server.responses[endpoint] = response
            self.assertIn("price unavailable", self.invoke("07", plain["id"], "--dry-run"))
        self.assertFalse(self.posts())
        self.invoke("07", plain["id"])
        self.assertEqual(len(self.posts()), 1)

    def test_launch_ignores_blank_receipt_lines(self):
        self.media_lists()
        orkit.RUNS.write_text("\n \t\n", encoding="utf-8")
        self.invoke("07", "lab/plain")
        self.assertIn("$0.040000", (orkit.OUT / "07/lab-plain/receipt.md").read_text())
        with orkit.RUNS.open("a", encoding="utf-8") as stream:
            stream.write('\n{"recipe":"07","model":"lab/video"}\n  \n')
        orkit.log_run(recipe="07", model="lab/video", method="POST", endpoint="/videos",
                      generation_id="paid", ok=True)
        plan = self.invoke("07", "lab/video", "--dry-run")
        self.assertIn("Resume video paid", plan)
        self.assertEqual(len(self.posts()), 1)

    def test_launch_images_and_saved_receipt(self):
        self.media_lists()
        plan = self.invoke("07", "lab/first", "--dry-run")
        self.assertEqual(plan.count("POST /images"), 2)
        self.assertIn("output_image", plan)
        self.assertFalse(self.posts())
        self.invoke("07", "lab/first")
        root = orkit.OUT / "07/lab-first"
        text = (root / "receipt.md").read_text(encoding="utf-8")
        for expected in ("Lab/First", "lab/first", "2024-01-02", "UTC", "$0.080000",
                         "python 07_new_model.py lab/first", "curl -", "POST /images", "image.png", "reference.png"):
            self.assertIn(expected, text)
        self.assertNotIn(KEY, text)
        first, second = [b for _, b in self.posts()]
        self.assertNotIn("input_references", first)
        self.assertEqual(second["input_references"], [orkit.image_ref(self.root / "sample/video/frame.jpg")])
        self.assertEqual(second["prompt"], orkit.DEFAULTS["launch_prompts"]["reference"])
        for name in ("reference.png", "image.png"):
            self.assertEqual((root / name).read_bytes(), PNG)
        self.invoke("07", "lab/first")
        self.assertIn("Total cost this run: $0.000000.", (root / "receipt.md").read_text(encoding="utf-8"))
        self.assertEqual(len(self.posts()), 2)
        self.invoke("07", "lab/first", "--force")
        self.invoke("07", "lab/plain")
        self.assertEqual(len(self.posts()), 5)
        self.assertNotIn("input_references", self.posts()[-1][1])

    def test_launch_retries_only_the_failed_reference(self):
        self.media_lists()
        self.server.fail_reference = True
        self.assertIn("422", self.invoke("07", "lab/first", ok=False))
        folder = orkit.OUT / "07/lab-first"
        self.assertEqual((folder / "image.png").read_bytes(), PNG)
        self.assertFalse((folder / "reference.png").exists())
        self.assertIn("422", (folder / "receipt.md").read_text(encoding="utf-8"))
        self.server.fail_reference = False
        self.invoke("07", "lab/first")
        self.assertEqual(len(self.posts()), 3)
        self.assertIn("input_references", self.posts()[-1][1])
        self.assertEqual((folder / "reference.png").read_bytes(), PNG)

    def test_transcription_save_failure_resumes_from_raw_reply(self):
        launch = importlib.import_module("07_new_model")
        path = orkit.OUT / "07/lab-ears/transcript.json"
        body = {"model": "lab/ears", "response_format": "json"}
        raw = b'  { "text": "a paid transcript", "usage": {"cost": 0.04} }\n'
        self.server.responses["/audio/transcriptions"] = (raw, 200)
        args = SimpleNamespace(force=False)
        save = orkit.save_json

        def refuse_transcript(target, value):
            if target == path:
                raise PermissionError("busy")
            save(target, value)

        with patch.object(orkit, "save_json", side_effect=refuse_transcript), self.assertRaises(PermissionError):
            launch.try_call("/audio/transcriptions", path, body, args)
        response, = path.parent.glob("*.response.json")
        self.assertEqual(response.read_bytes(), raw)
        launch.try_call("/audio/transcriptions", path, body, args)
        self.assertEqual(json.loads(path.read_bytes())["text"], "a paid transcript")
        self.assertEqual(len(self.posts()), 1)

    def test_launch_audio_and_receipt_curl(self):
        self.media_lists()
        self.invoke("07", "--model", "lab/speech")
        self.assertEqual(self.posts()[0][1], {"model": "lab/speech", "voice": "Ada",
                         "input": orkit.DEFAULTS["launch_prompts"]["speech"], "response_format": "mp3"})
        folder = orkit.OUT / "07/lab-speech"
        self.assertEqual((folder / "speech.mp3").read_bytes(), b"ID3fixture")
        self.assertIn("$0.030000", (folder / "receipt.md").read_text(encoding="utf-8"))
        for preview in (["--dry-run"], []):
            refusal = self.invoke("07", "lab/speech", "--voice", "Bea", *preview, ok=False)
            self.assertIn("The saved speech.mp3 used different inputs. Pass --force", refusal)
            self.assertNotIn("Already saved", refusal)
        self.assertEqual(len(self.posts()), 1)
        self.invoke("07", "lab/speech", "--voice", "Bea", "--force")
        self.assertEqual(self.posts()[-1][1]["voice"], "Bea")
        self.invoke("07", "lab/ears")
        body = self.posts()[-1][1]
        self.assertEqual(base64.b64decode(body["input_audio"]["data"]), b"ID3test")
        folder = orkit.OUT / "07/lab-ears"
        self.assertEqual(json.loads((folder / "transcript.json").read_bytes())["text"], "The light was green.")
        text = (folder / "receipt.md").read_text(encoding="utf-8")
        self.assertIn("$0.010000", text)
        if BASH and shutil.which("curl"):
            cmd = text.split("\x60\x60\x60bash\n")[1].split("\n\x60\x60\x60")[0]
            proc = subprocess.run([BASH, "-c", cmd], cwd=self.root, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(self.posts()[-1][1], body)
            self.assertEqual(json.loads((folder / "transcript.curl.json").read_bytes())["text"], "The light was green.")

    def test_launch_video_estimate_resume_and_guard(self):
        self.media_lists()
        for flags in ([], ["--dry-run", "--yes-video"]):
            plan = self.invoke("07", "lab/video", *flags)
            self.assertIn("$0.040000", plan)
            self.assertIn("python 07_new_model.py lab/video --yes-video", plan)
        self.assertFalse(self.posts())
        for _ in range(10):
            orkit.log_run(method="POST", endpoint="/videos")
        self.assertIn("--yes-more-video", self.invoke("07", "lab/video", "--yes-video", ok=False))
        self.server.statuses = ["pending"]
        self.assertIn("resume", self.invoke("07", "lab/video", "--yes-video", "--yes-more-video",
                                            "--timeout", ".1", ok=False))
        folder = orkit.OUT / "07/lab-video"
        self.assertEqual(json.loads((folder / "job.json").read_bytes())["id"], "clip-id")
        # Even if the state file was interrupted, the submission receipt contains the ID.
        (folder / "job.json").rename(folder / "interrupted.json")
        self.server.blips = 1
        self.server.statuses = ["completed"]
        self.invoke("07", "lab/video", "--yes-video")
        self.invoke("07", "lab/video", "--yes-video")
        post, = self.posts()
        self.assertEqual((post[1]["duration"], post[1]["resolution"]), (2, "480p"))
        self.assertEqual(post[1]["frame_images"][0]["frame_type"], "first_frame")
        self.assertEqual((folder / "video.mp4").read_bytes(), b"MP4fixture")
        text = (folder / "receipt.md").read_text(encoding="utf-8")
        self.assertIn("Total cost across trials: $0.120000", text)
        self.assertNotIn("secret.test", text + (folder / "job.json").read_text())
        self.assertFalse((orkit.OUT / "04").exists())
        self.server.catalog[orkit.MODELS["video"]][0]["supported_frame_images"] = []
        self.invoke("07", "lab/video", "--yes-video", "--yes-more-video", "--force")
        self.assertNotIn("frame_images", self.posts()[-1][1])

    def test_video_deadline_download_failure_and_resume(self):
        self.media_lists()
        body = {"model": "lab/video"}
        path = orkit.OUT / "07/lab-video/video.mp4"
        args = SimpleNamespace(force=False, yes_more_video=False, timeout=.02)
        orkit.save_json(path.with_name("job.json"), {"id": "clip-id", "status": "pending"})
        with patch.object(orkit, "api", side_effect=TimeoutError("socket timed out")), \
                self.assertRaisesRegex(ValueError, "Polling timed out.*Rerun the same command to resume"):
            launch_video.render(body, path, args)
        args.timeout = 10
        polls = [orkit.ApiError(429, "busy"), OSError("dropped"), ({"status": "completed"}, {}, 1),
                 orkit.ApiError(503, "download failed")]
        with patch.object(orkit, "api", side_effect=polls) as api, patch("video_state.time.sleep"), \
                self.assertRaisesRegex(ValueError, "download failed.*Rerun the same command to resume"):
            launch_video.render(body, path, args)
        self.assertEqual([c.args[:2] for c in api.call_args_list], [("GET", "/videos/clip-id")] * 3
                         + [("GET", "/videos/clip-id/content?index=0")])
        launch_video.render(body, path, args)
        self.assertEqual(path.read_bytes(), b"MP4fixture")
        self.assertEqual([p for _, p, _ in self.server.calls], ["/videos/clip-id/content?index=0"])

    def test_video_duration_types_resolution_labels_and_timeout(self):
        self.media_lists()
        model, = self.server.catalog[orkit.MODELS["video"]]
        model["supported_resolutions"] = ["auto", "720p_fast", "480p"]
        for duration, price in [(2.5, "$0.050000"), ("4", "$0.080000")]:
            model["supported_durations"] = [duration, 6]
            self.assertIn(price, self.invoke("07", "lab/video", "--dry-run"))
        model["supported_resolutions"] = ["auto", "720p_fast"]
        self.invoke("07", "lab/video", "--yes-video")
        self.assertEqual(self.posts()[0][1]["resolution"], "auto")
        self.server.calls.clear()
        for timeout in ("nan", "inf", "-inf"):
            refusal = self.invoke("07", "lab/video", "--yes-video", "--force", "--timeout=" + timeout, ok=False)
            self.assertIn("finite", refusal)
            self.assertIn("finite", self.invoke("04", "--timeout=" + timeout, ok=False))
        self.assertFalse(self.server.calls)

    def test_explainer_timing_and_command(self):
        self.assertEqual(explainer.image_durations(6.5, 2), [3.25, 3.25])
        with self.assertRaisesRegex(ValueError, "one image"):
            explainer.image_durations(1, 0)
        self.assertEqual(explainer.captions("abc\n\nx", 2, 1), "WEBVTT\n\n00:00:01.000 --> 00:00:02.500\n"
                         "abc\n\n00:00:02.500 --> 00:00:03.000\nx\n\n")
        self.assertIn('NASA\'s "go" &amp; &lt;wait&gt; --&gt;', explainer.captions('NASA\'s "go" & <wait> -->', 1))
        self.assertEqual(explainer.timestamp(3599.9996), "01:00:00.000")
        cmd = explainer.arguments("ffmpeg", "audio.wav", ["a.png", "b.png"], "before.mp4", "out.mp4",
                                  "1080x1920", 2, 1)
        self.assertEqual([cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-i"],
                         ["before.mp4", "a.png", "b.png", "audio.wav"])
        graph = cmd[cmd.index("-filter_complex") + 1]
        for part in ("scale=1080:1920", "pad=1080:1920", "zoompan", "d=25:", "concat=n=3", "adelay=1000"):
            self.assertIn(part, graph)
        self.assertEqual(cmd[-1], "out.mp4")
        for flag in ("libx264", "aac", "yuv420p", "+faststart"):
            self.assertIn(flag, cmd)

    def test_explainer_selects_eight_stills_or_the_cover(self):
        audio = orkit.OUT / "02/recap.mp3"
        cover = orkit.OUT / "03/cover.png"
        orkit.save(audio, b"audio")
        orkit.save(cover, b"cover")
        def selected():
            with patch("shutil.which", return_value="tool"), patch.object(explainer, "duration", return_value=2), \
                    patch.object(sys, "argv", ["08", "--dry-run"]), \
                    patch.object(explainer, "arguments", wraps=explainer.arguments) as build, patch("builtins.print"):
                explainer.main()
            return build.call_args.args[2]
        self.assertEqual(selected(), [cover])
        frames = [orkit.OUT / "06" / str(i) / "edit.png" for i in range(10)]
        for path in reversed(frames):
            orkit.save(path, b"image")
        self.assertEqual(selected(), frames[:8])
        self.assertFalse(self.server.calls)

    def test_locked_render_keeps_partial_and_prints_final_command(self):
        audio = orkit.OUT / "02/recap.mp3"
        cover = orkit.OUT / "03/cover.png"
        final = orkit.OUT / "08/custom movie.mp4"
        orkit.save(audio, b"audio")
        orkit.save(cover, b"cover")
        orkit.save(final, b"old render")
        rendered = []

        def ffmpeg(cmd):
            partial = Path(cmd[-1])
            self.assertEqual(partial.parent, final.parent)
            self.assertNotEqual(partial, final)
            partial.write_bytes(b"finished")
            rendered.append(partial)
            return SimpleNamespace(returncode=0)

        args = ["08", "--force", "--output", str(final)]
        with patch("shutil.which", return_value="tool"), patch.object(explainer, "duration", return_value=2):
            with redirect_stdout(io.StringIO()) as preview, patch.object(sys, "argv", [*args, "--dry-run"]):
                explainer.main()
            with redirect_stdout(io.StringIO()) as run, redirect_stderr(io.StringIO()) as warning, \
                    patch.object(sys, "argv", args), \
                    patch.object(subprocess, "run", side_effect=ffmpeg), \
                    patch.object(os, "replace", side_effect=PermissionError("open in player")), \
                    self.assertRaises(ValueError) as failure:
                explainer.main()
        partial, = rendered
        self.assertIn(str(partial), warning.getvalue())
        self.assertIn("open in player", str(failure.exception))
        self.assertEqual(partial.read_bytes(), b"finished")
        self.assertEqual(final.read_bytes(), b"old render")
        self.assertEqual(run.getvalue(), preview.getvalue())
        self.assertIn(str(final), run.getvalue())

    def test_explainer_missing_inputs(self):
        with patch("shutil.which", return_value=None), patch.object(sys, "argv", ["08"]):
            with self.assertRaisesRegex(ValueError, "ffmpeg and ffprobe"):
                explainer.main()
        with patch("shutil.which", return_value="tool"), patch.object(sys, "argv", ["08"]):
            with self.assertRaisesRegex(ValueError, "No images"):
                explainer.main()
        with patch("shutil.which", return_value="tool"), patch.object(sys, "argv", ["08", "--images", "a.png"]):
            with self.assertRaisesRegex(ValueError, "recap.mp3"):
                explainer.main()
        self.assertFalse(self.server.calls)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires ffmpeg and ffprobe")
    def test_explainer_renders_and_times_captions(self):
        audio = self.root / "two seconds.wav"
        with wave.open(str(audio), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", ""))
            wav.writeframes(bytes(2 * 2 * 8000))
        images = []
        for i, color in enumerate((b"\xff\x00\x00", b"\x00\xff\x00")):
            ppm = self.root / f"image {i}.ppm"
            ppm.write_bytes(b"P6\n4 2\n255\n" + color * 8)
            images.append(str(ppm))
        script = orkit.OUT / "02/script.txt"
        orkit.save(script, "A\nBBB")
        args = ["--audio", str(audio), "--images", *images]
        self.invoke("08", *args, "--dry-run")
        video = orkit.OUT / "08/explainer.mp4"
        self.assertFalse(video.exists())
        self.invoke("08", *args)
        self.assertTrue(video.is_file())
        self.assertAlmostEqual(explainer.duration(shutil.which("ffprobe"), video, "v:0"), 2, delta=.08)
        self.assertIn("00:00:00.500 --> 00:00:02.000", video.with_suffix(".vtt").read_text())
        self.assertIn("Already saved", self.invoke("08", *args))
        video.with_suffix(".vtt").rename(video.with_suffix(".original.vtt"))
        self.assertNotIn("-filter_complex", self.invoke("08", *args))
        self.assertEqual(video.with_suffix(".vtt").read_bytes(), video.with_suffix(".original.vtt").read_bytes())
        intro = orkit.OUT / "04/teaser.mp4"
        intro.parent.mkdir()
        shutil.copyfile(video, intro)
        self.invoke("08", *args, "--force")
        self.assertAlmostEqual(explainer.duration(shutil.which("ffprobe"), video, "a:0"), 4, delta=.08)
        self.assertIn("00:00:02.000 --> 00:00:02.500", video.with_suffix(".vtt").read_text())
        self.assertFalse(self.server.calls)

    def test_estimates_and_live_models(self):
        self.assertEqual(video_state.estimate({"video_tokens": "9"}, "720p", 6), "see pricing_skus")
        self.assertEqual(video_state.estimate({"duration_seconds_720p": "0.02"}, "720p", 6), "$0.120000")
        self.assertEqual(video_state.estimate({"cents_per_video_output_second_720p": "2"}, "720p", 6), "$0.120000")
        for kind in orkit.MODELS:
            self.assertEqual(orkit.models(kind)[0]["id"], MODEL)


if __name__ == "__main__":
    unittest.main()
