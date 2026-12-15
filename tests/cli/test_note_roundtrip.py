"""Save, search and reopen a note through separate offline CLI processes."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def test_same_title_notes_keep_their_own_ids_and_text(tmp_path):
    profile = tmp_path / "profile"
    profile.mkdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    assert port != 5179
    env = {k: v for k, v in os.environ.items() if not k.startswith("UOINK_")}
    env.update(
        UOINK_ISOLATED_PROFILE=str(profile), UOINK_ISOLATED_PORT=str(port),
        UOINK_DISABLE_AVAILABILITY_CHECK="1", UOINK_USAGE_SHARING="0",
        APPDATA=str(tmp_path), LOCALAPPDATA=str(tmp_path), XDG_DATA_HOME=str(tmp_path),
        USERPROFILE=str(tmp_path), HOME=str(tmp_path), PYTHONUTF8="1",
    )

    def cli(*args):
        proc = subprocess.run(
            [sys.executable, "-B", "uoink_cli.py", *args], cwd=ROOT, env=env,
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert proc.returncode == 0, (proc.stdout, proc.stderr)
        result = json.loads(proc.stdout)
        assert result["ok"] is True, result
        return result

    first_text = "alderquartz91 first library note"
    second_text = "betajuniper42 different library note"
    first = cli("note", first_text, "--title", "Shared")
    second = cli("note", second_text, "--title", "Shared")
    assert first["item_id"] != second["item_id"]

    for saved, text in ((first, first_text), (second, second_text)):
        hits = cli("search", text.split()[0])["hits"]
        assert {hit["item_id"] for hit in hits} == {saved["item_id"]}
        assert hits[0]["passage"]["text"] == text
        item = cli("get", hits[0]["item_id"])
        assert item["item_id"] == saved["item_id"]
        assert item["card"]["title"] == "Shared"
        assert item["card"]["summary_hint"] == text
