"""The dashboard paste box saves the video of an X post, not only its text."""
from pathlib import Path
import shutil
import subprocess

import pytest

import server

ROOT = Path(__file__).resolve().parents[1]


def test_x_post_note_says_the_video_is_saved():
    route = server._classify_capture_url("https://x.com/example/status/1790000000000000000")
    assert route["source"] == "x_video" and route["endpoint"] == "/extract/x"
    assert "plus the video if the post has one" in route["note"]
    assert "extension" not in route["note"]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_paste_box_queues_the_video_in_node():
    result = subprocess.run(["node", str(ROOT / "tests/js/universal_capture_x_video_test.mjs")],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr or result.stdout
