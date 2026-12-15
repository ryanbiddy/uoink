"""Read saved cues, pins, podcast audio and frames through the installed CLI."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from orkit import ROOT

SAMPLE = ROOT / "sample"


def cli(*args):
    executable = shutil.which("uoink") or shutil.which("uoink.cmd")
    if not executable:
        raise ValueError("Install the Uoink CLI or run with sample files.")
    if os.name == "nt" and executable.lower().endswith((".cmd", ".bat")):
        if any(not re.fullmatch(r"[\w./:=+-]+", arg) for arg in args):
            raise ValueError("Use a Uoink item ID or slug with shell-safe characters.")
    result = subprocess.run([executable, *args], capture_output=True, encoding="utf-8",
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    if not result.stdout.strip():
        raise ValueError(result.stderr.strip() or "No reply from the Uoink CLI.")
    body = json.loads(result.stdout)
    if not isinstance(body, dict):
        raise ValueError("Unexpected reply from the Uoink CLI.")
    if result.returncode or not body.get("ok"):
        error = body.get("error")
        if isinstance(error, dict):
            error = error.get("message")
        raise ValueError(error or result.stderr.strip() or "Uoink could not read this item.")
    return body


def cues(item_id):
    data = cli("cues", item_id, "--limit", "5000")["data"]
    offset = 0
    page = data["page"]
    if not isinstance(data["cues"], list):
        raise ValueError("Expected a list of transcript cues.")
    while page["next_offset"] is not None:
        if page["next_offset"] <= offset:
            raise ValueError("Uoink returned a repeated cue page.")
        offset = page["next_offset"]
        chunk = cli("cues", item_id, "--limit", "5000", "--offset", str(offset))["data"]
        data["cues"].extend(chunk["cues"])
        page = chunk["page"]
    data.update(cue_count=len(data["cues"]), page={**data["page"], "next_offset": None})
    return data


def recent():
    return cli("recent")["yoinks"]


def saved(limit=20):
    """Newest items that have a timed transcript. Their IDs are the ones `uoink cues` reads."""
    items = cli("cues", "--limit", str(limit))["data"]["items"]
    if not isinstance(items, list) or any(not isinstance(row, dict) for row in items):
        raise ValueError("Expected a list of saved items from the Uoink CLI.")
    return items


def episode_audio(item_id):
    rows = cli("call", "list_podcast_episodes", "limit=1000")["episodes"]
    for row in rows:
        if row.get("yoink_video_id") == item_id:
            audio = row.get("audio_local_path")
            if audio and Path(audio).is_file():
                return Path(audio)
            downloaded = cli("call", "download_podcast_episode", f"episode_id={row['id']}")
            return Path(downloaded["local_path"])
    raise ValueError("No matching podcast in the latest 1000 episodes. Pass --audio.")


def citation_link(url, start):
    parts = urlsplit(url if isinstance(url, str) else "")
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        raise ValueError("The saved item needs a source URL for citations.")
    second = max(0, int(start) - 2)
    if parts.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if k not in {"t", "start"}]
        return urlunsplit(parts._replace(query=urlencode([*query, ("t", f"{second}s")]), fragment=""))
    return urlunsplit(parts._replace(fragment=f"t={second}"))


def mmss(seconds):
    minutes, remainder = divmod(max(0, int(seconds)), 60)
    return f"{minutes:02}:{remainder:02}"


def load_sample(path=None, kind="episode"):
    """The bundled sample has two saved items: a podcast episode and a video."""
    return json.loads((path or SAMPLE / kind / "cues.json").read_bytes())["data"]


def transcript(item_id=None, path=None, kind="episode"):
    data = cues(item_id) if item_id and not path else load_sample(path, kind)
    if not data["cues"]:
        raise ValueError("This item has no timed transcript.")
    return data


def moment(item_id=None, at=None, path=None):
    if item_id and path is None and at is None:
        card = cli("call", "get_evidence_card", f"video_id={item_id}")
        for pin in card.get("pins", []):
            if pin.get("lines"):
                return pin
    if not item_id and path is None and at is None:
        return json.loads((SAMPLE / "video" / "pin.json").read_bytes())
    data = transcript(item_id, path, "video")
    second = at if at is not None else data["cues"][0]["start"]
    lines = [c for c in data["cues"] if c["start"] <= second + 45 and c["end"] >= second - 45]
    if not lines:
        raise ValueError("No cues within 45 seconds of --at.")
    try:
        link = citation_link(data["item"].get("source_url"), second)
    except ValueError:
        link = None  # a local file has no link; the image and video recipes do not need one
    return {"seconds": second, "lines": lines, "deep_link": link}


def quote(pin, span=12):
    """The words spoken within a few seconds of the pin, as one line."""
    near = [c for c in pin["lines"] if c["start"] <= pin["seconds"] + span and c["end"] >= pin["seconds"] - span]
    return " ".join(" ".join(c["text"] for c in near or pin["lines"]).split())


def frame_for(item_id, frame, second):
    if frame or not item_id:
        return frame or SAMPLE / "video" / "frame.jpg"
    card = cli("call", "get_evidence_card", f"video_id={item_id}")
    slug = card["slug"]
    shots = cli("call", "get_citation_map", f"slug={slug}", "full=true")["screenshot_citations"]
    folder = None
    for shot in sorted(shots, key=lambda s: abs((s.get("timestamp") or 0) - second)):
        if shot.get("file_path"):
            path = Path(shot["file_path"])
            if not path.is_absolute():
                if folder is None:
                    folder = Path(cli("call", "get_uoink_corpus", f"slug={slug}", "full=true")["folder"])
                path = folder / path
            if path.is_file():
                return path
    raise ValueError("This item has no saved frame. Pass --frame or extract one with frame.py.")


def source_args(parser, *, frame=False):
    parser.add_argument("--item", help="saved Uoink item ID (default: sample)")
    parser.add_argument("--cues", type=Path, help="use this uoink cues JSON file")
    if frame:
        parser.add_argument("--frame", type=Path, help="use this JPEG, PNG or WebP frame")
        parser.add_argument("--at", type=float, help="choose a moment in seconds")
