"""Check the notebook inputs without marimo or a key."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kit
import orkit
import uoink_lib as library


class Kit(unittest.TestCase):
    def test_join_uses_each_clean_start_even_after_page_one(self):
        cues = [{"start": i, "text": str(i)} for i in range(8)]
        cues += [{"start": 12.1, "text": "&gt;&gt; Hello [music]"},
                 {"start": 12.2, "text": " Hello "}, {"start": 12.4, "text": "[Music]"},
                 {"start": 12.9, "text": "world &amp; sky"}, {"start": 13, "text": "Goodbye"}]
        rows = kit.caption_rows(cues, 2)
        self.assertEqual(rows[8], {"time": "00:12", "start": 12.1, "line": "Hello world & sky"})
        self.assertEqual(rows[9], {"time": "00:12", "start": 12.9, "line": "world & sky Goodbye"})
        self.assertEqual(rows[-1]["line"], "Goodbye")
        self.assertEqual(kit.caption_rows(cues)[8]["line"], "Hello")
        self.assertEqual(kit.caption_rows(cues, 4)[7]["line"], "7 Hello world & sky Goodbye")
        with patch.object(library, "citation_link", wraps=library.citation_link) as link:
            self.assertEqual(kit.citation(rows[9], "https://example.test/source"), "https://example.test/source#t=10")
            link.assert_called_once_with("https://example.test/source", 12.9)
        self.assertIsNone(kit.citation(rows[9], None))
        self.assertEqual(kit.caption_rows([{"text": "[music]", "start": 0}]), [])

    def test_prompt_preserves_all_selected_words(self):
        row = {"line": "some words " * 25 + "{last}", "time": "01:20"}
        for asset in kit.ASSETS:
            with self.subTest(asset=asset):
                self.assertIn(row["line"], kit.instruction(asset, row))
        self.assertIn(row["time"], kit.instruction("Quote card, square", row))

    def test_payload_sends_only_listed_image_options(self):
        reference = {"type": "image_url", "image_url": {"url": "data:image/png;base64,fixture"}}
        model = {"id": "lab/test", "supported_parameters": {"output_format": {}, "aspect_ratio": {"values": ["1:1"]}}}
        expected = {"model": "lab/test", "prompt": "hello", "input_references": [reference],
                    "response_format": "b64_json"}
        self.assertEqual(kit.payload(model, "hello", "1:1", reference), {**expected, "aspect_ratio": "1:1", "output_format": "png"})
        self.assertEqual(kit.payload(model, "hello", "9:16", reference), {**expected, "output_format": "png"})
        self.assertEqual(kit.payload({"id": "lab/test"}, "hello", "1:1", reference), expected)

    def test_png_respects_the_models_format_values(self):
        for spec, expected in [({}, True), ({"values": ["jpeg", "png"]}, True),
                               ({"values": ["webp", "jpeg"]}, False), ({"values": []}, False)]:
            with self.subTest(spec=spec):
                model = {"id": "test", "supported_parameters": {"output_format": spec}}
                body = kit.payload(model, "make it", "1:1", {})
                self.assertEqual(body.get("output_format"), "png" if expected else None)
        for params in (["output_format"], {"output_format": {"values": None}}):
            with self.subTest(params=params):
                self.assertEqual(orkit.png_if_supported({"supported_parameters": params}), {})

    @patch.object(library.shutil, "which", return_value="uoink")
    @patch.object(library.subprocess, "run")
    def test_cli_rejects_non_object_json(self, run, which):
        for stdout in ("null", "[]", "1"):
            with self.subTest(stdout=stdout), self.assertRaisesRegex(ValueError, "Uoink CLI"):
                run.return_value = subprocess.CompletedProcess([], 0, stdout, "")
                library.cli("cues", "one")
        for items in (None, {}, [None]):
            body = {"ok": True, "data": {"items": items}}
            with self.subTest(items=items), self.assertRaises(ValueError):
                run.return_value = subprocess.CompletedProcess([], 0, json.dumps(body), "")
                library.saved()

    def test_model_names_are_distinct_portable_file_stems(self):
        ids = ["a/b.c", "a-b/c", "A/B.C", "../a:b*?", "CON", "!", "m" * 256]
        names = [kit.target_name(mid) for mid in ids]
        self.assertEqual(len({name.casefold() for name in names}), len(ids))
        for mid, name in zip(ids, names):
            self.assertRegex(name, r"^model[-a-zA-Z0-9_]{1,80}$")
            self.assertEqual(name, kit.target_name(mid))

    def test_invalid_inputs_stop_before_files_or_requests(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "out"
            with patch.object(orkit, "OUT", out), patch.object(orkit, "api") as api:
                for models, prompt, photo in [([], "make it", None), ([{}], " ", None),
                                              ([{}], "make it", b"RIFF1234WAVE"),
                                              ([{}], "make it", bytes(kit.PHOTO_LIMIT + 1))]:
                    with self.assertRaises(ValueError):
                        kit.make_images(models, prompt, "1:1", photo)
                self.assertFalse(out.exists())
                api.assert_not_called()

    def test_money(self):
        for cost, text in [(0.037126, "$0.037"), (0.01, "$0.010"), (0.009125, "$0.009125"), (None, "unknown")]:
            self.assertEqual(kit.money(cost), text)
        self.assertEqual(kit.reported_total([{"cost": None}]), "unknown")
        self.assertEqual(kit.reported_total([{"cost": .037126}, {"cost": None}]), "$0.037 (some costs unreported)")
        self.assertEqual(kit.reported_total([{"cost": .01}, {"cost": .02}]), "$0.030")

    @patch.object(library.shutil, "which", return_value="uoink")
    @patch.object(library.subprocess, "run")
    def test_saved_items_and_limits(self, run, which):
        items = [{"id": "two", "title": "Newest"}, {"id": "one"}]
        for limit, values in [(3, items), (20, [])]:
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "data": {"items": values}}), "")
            self.assertEqual(library.saved(3) if limit == 3 else library.saved(), values)
            self.assertEqual(run.call_args.args[0], ["uoink", "cues", "--limit", str(limit)])

    @patch.object(library.shutil, "which", return_value="uoink")
    @patch.object(library.subprocess, "run")
    def test_cli_reads_the_error_message(self, run, which):
        for error, stderr, expected in [({"message": "Unknown ID"}, "", "Unknown ID"),
                                        ("No cues", "", "No cues"),
                                        ({"code": 7}, "Try later", "Try later"),
                                        ({"message": None}, "", "Uoink could not read this item.")]:
            run.return_value = subprocess.CompletedProcess([], 1, json.dumps({"ok": False, "error": error}), stderr)
            with self.assertRaises(ValueError) as exc:
                library.cli("cues", "missing")
            self.assertEqual(str(exc.exception), expected)
