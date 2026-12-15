"""Drive the actual dashboard and helper routes against a disposable saved library."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

import pytest

from tests.mcp_wire import StdioClient, isolated_env, unused_port


def _seed(root):
    import index
    import notes
    from PIL import Image
    from uoink_core.channel_history import dispatch
    from types import SimpleNamespace

    output = root / "output"
    backend = SimpleNamespace(DATA_ROOT=root, DESKTOP_ROOT=output)
    with index.Index.open(root / "index.db") as idx:
        for n, views in enumerate([220, 230, 240, 250, 1200, 2080], 1):
            key = f"reel{n:07}"
            titles = ["Window light", "Focus pulls", "Soft shadows", "Amber at dusk",
                      "Night skies", "How to photograph a lighthouse"]
            title = titles[n-1]
            folder = output / "Cameras" / key
            folder.mkdir(parents=True)
            corpus = folder / (key + ".md")
            sidecar = folder / (key + ".json")
            url = "https://www.youtube.com/watch?v=" + key
            lines = [
                {"start": 2.25, "end": 6, "text": "What makes a lighthouse blink?" if n == 6
                 else f"Today we are filming {title.lower()}."},
                {"start": 8, "end": 14, "text": "This video is sponsored by Sample Voucher."},
                {"start": 21, "end": 25, "text": f"Take {n} begins."},
            ]
            text = "\n".join(c["text"] for c in lines)
            doc = dict(video_id=key, title=title, topic="Cameras", channel="Harbor Films",
                       channel_url="https://www.youtube.com/channel/UC" + "c" * 22,
                       source_type="video", platform="youtube", url=url,
                       view_count=views, duration_seconds=400,
                       published_at="2026-02-01T10:00:00Z", upload_date="20260201",
                       yoinked_at="2026-02-05T10:00:00Z",
                       transcript=lines, has_transcript_words=True, transcript_source="captions",
                       comments=[{"id": "q" + str(n), "text": "Which camera do you use?",
                                  "author_is_uploader": False}])
            if n == 6:
                doc.update(source_chapters=[{"start_time":20, "end_time":25,
                                             "title":"Ads - why they work"}],
                           contact_sheet="highlights.jpg",
                           highlight_frames=[{"seconds":0, "reason":"opening"},
                                             {"seconds":8, "reason":"replay"}])
                Image.new("RGB", (320, 180), "#824125").save(folder / "highlights.jpg")
            sidecar.write_text(json.dumps(doc), encoding="utf-8")
            corpus.write_text(text, encoding="utf-8")
            idx.upsert_yoink(dict(doc, slug=key, sidecar_path=str(sidecar), corpus_path=str(corpus),
                                  metadata_json=json.dumps({"url": url, "has_transcript_words": True}),
                                  shelf_by_hand=True), content=text)
            idx.insert_citations(key, [{"kind": "transcript_chunk", "seq": 0,
                                        "timestamp_start": 2.25, "timestamp_end": 25, "text": text}])
        assert dispatch("report", {}, backend=backend)["total"] == 6
        note_id = notes.persist_note(idx, notes.build_note(
            '“What makes a lighthouse blink?” https://youtu.be/reel0000006?t=0s', title="Draft to read"),
            data_root=output)
        assert note_id
        return note_id


@pytest.mark.parametrize("width, theme", [(1280, "light"), (390, "dark"), (320, "light"), (1440, "dark")])
def test_offline_study_with_dashboard_and_helper(tmp_path, width, theme):
    if not os.environ.get("UOINK_PLAYWRIGHT_PATH") or not shutil.which("node"):
        pytest.skip("Set UOINK_PLAYWRIGHT_PATH for local dashboard acceptance.")
    port = unused_port()
    env = isolated_env(tmp_path, port=port)
    # The diagnostic launches the real CLI with --isolated-from-install-dir.
    # Give the disposable app the same profile marker as an installed sandbox.
    import uoink_install_isolation as isolation
    binding = isolation.resolve_from_process([], env)
    assert binding.profile == tmp_path / "profile" and binding.app_dir == tmp_path / "app"
    isolation.write_install_marker(binding.app_dir, binding)
    note_id = _seed(tmp_path / "profile")
    base = Path(__file__).parent
    with StdioClient([sys.executable, "-B", str(base / "study_http_server.py")], tmp_path, env) as child:
        assert child.receive()["params"] == {"port": port}
        args = json.dumps(dict(origin=f"http://127.0.0.1:{port}", width=width, theme=theme, noteId=note_id))
        result = subprocess.run(["node", str(base / "js" / "study_browser.mjs")], input=args,
                                timeout=90, capture_output=True, encoding="utf-8", text=True, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode == 77:
            pytest.skip("Browser unavailable.")
        assert result.returncode == 0, result.stderr[-2800:]
    assert child.proc.returncode == 0
    assert not any("Unexpected network access" in line for line in child.stderr_lines)
