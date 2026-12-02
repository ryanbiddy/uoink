"""Play the recap over still images, with an optional opening clip."""
import argparse
import html
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import orkit
import uoink_lib as library

FPS = 25


def duration(probe, path, stream):
    cmd = [probe, "-v", "error", "-select_streams", stream, "-show_entries",
           "stream=duration:format=duration", "-of", "json", str(path)]
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode:
        raise ValueError(f"ffprobe could not read {path.name}.")
    data = json.loads(result.stdout)
    if not data["streams"]:
        raise ValueError(f"No matching stream in {path.name}.")
    value = data["streams"][0].get("duration")
    length = float(data["format"]["duration"] if value in (None, "N/A") else value)
    if not math.isfinite(length) or length <= 0:
        raise ValueError(f"Cannot read a positive duration for {path.name}.")
    return length


def image_durations(length, count):
    if count < 1 or length <= 0:
        raise ValueError("Use at least one image and a positive audio length.")
    return [length / count] * count


def timestamp(seconds):
    minutes, ms = divmod(round(seconds * 1000), 60000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{ms // 1000:02}.{ms % 1000:03}"


def captions(script, length, offset=0):
    lines = [line.strip() for line in script.splitlines() if line.strip()]
    total = sum(map(len, lines))
    used = 0
    cues = ["WEBVTT", ""]
    for line in lines:
        start = offset + length * used / total
        used += len(line)
        cues.extend([f"{timestamp(start)} --> {timestamp(offset + length * used / total)}", html.escape(line, quote=False), ""])
    return "\n".join(cues) + "\n"


def arguments(ffmpeg, audio, images, clip, output, size, length, intro=0):
    width, height = size.split("x")
    fit = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
           f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    paths = ([clip] if clip else []) + list(images)
    for path in [*paths, audio]:
        cmd.extend(["-i", str(path)])
    graph = []
    first = int(bool(clip))
    if clip:
        graph.append(f"[0:v:0]setpts=PTS-STARTPTS,fps={FPS},{fit}[v0]")
    frames = 0
    for index, share in enumerate(image_durations(length, len(images))):
        end = max(frames + 1, math.ceil((index + 1) * share * FPS - 1e-9))
        stream = index + first
        zoom = (f"zoompan=z='min(1+on*0.0008,1.08)':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':"
                f"d={end - frames}:s={size}:fps={FPS}")
        graph.append(f"[{stream}:v:0]{fit},{zoom},setsar=1[v{stream}]")
        frames = end
    labels = "".join(f"[v{i}]" for i in range(len(paths)))
    graph.append(f"{labels}concat=n={len(paths)}:v=1:a=0[v]")
    graph.append(f"[{len(paths)}:a:0]asetpts=PTS-STARTPTS,adelay={round(1000 * intro)}:all=1[a]")
    return cmd + ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-t", f"{intro + length:.6f}",
                  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(output)]


def main():
    out = orkit.OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio", type=Path, default=out / "02" / "recap.mp3")
    parser.add_argument("--images", nargs="+", type=Path)
    opening = parser.add_mutually_exclusive_group()
    opening.add_argument("--clip", type=Path)
    opening.add_argument("--no-clip", action="store_true", help="start on the first image, with no opening clip")
    parser.add_argument("--captions", type=Path)
    parser.add_argument("--output", type=Path, default=out / "08" / "explainer.mp4")
    parser.add_argument("--size", choices=("1280x720", "1080x1920"), default="1280x720")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    ffmpeg, probe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not probe:
        raise ValueError("Install ffmpeg and ffprobe and put both on PATH.")
    images = args.images or sorted(p for p in (out / "06").rglob("*")
                                   if p.suffix.lower() in orkit.IMAGE_SUFFIXES and p.is_file())[:8]
    if not images:
        images = [p for p in (out / "03").glob("cover.*")
                  if p.stem == "cover" and p.suffix.lower() in orkit.IMAGE_SUFFIXES and p.is_file()][:1]
    if not images:
        raise ValueError("No images found. Pass --images or run recipe 03 or 06.")
    clip = None if args.no_clip else args.clip or next((out / "04").glob("teaser.mp4"), None)
    script = args.captions or next((out / "02").glob("script.txt"), None)
    sidecar = args.output.with_suffix(".vtt")
    for path in filter(None, [args.audio, *images, clip, script]):
        if path.resolve() in (args.output.resolve(), sidecar.resolve()):
            raise ValueError("Choose an output name different from the input files.")
        if not path.is_file():
            raise ValueError(f"Missing input file: {path.name}")
    cached = args.output.is_file() and not (args.force or args.dry_run)
    if cached and not (script and not sidecar.exists()):
        print("Already saved", args.output)
        return
    length = duration(probe, args.audio, "a:0")
    intro = round(duration(probe, clip, "v:0") * FPS) / FPS if clip else 0
    vtt = captions(script.read_text(encoding="utf-8"), length, intro) if script else None
    if cached:
        orkit.save(sidecar, vtt)
        print("Saved", sidecar)
        return
    cmd = arguments(ffmpeg, args.audio, images, clip, args.output, args.size, length, intro)
    print(subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd), flush=True)
    if args.dry_run:
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=args.output.parent, prefix=args.output.stem + ".",
                                     suffix=".partial" + args.output.suffix, delete=False) as tmp:
        partial = Path(tmp.name)
    if subprocess.run([*cmd[:-1], str(partial)]).returncode:
        partial.unlink(missing_ok=True)
        raise ValueError("ffmpeg could not render the clip.")
    try:
        os.replace(partial, args.output)
    except OSError as exc:
        print("Finished render saved at", partial, file=sys.stderr)
        raise ValueError(f"Could not replace {args.output}: {exc}") from None
    if vtt is not None:
        orkit.save(sidecar, vtt)
    print(args.output, library.mmss(length + intro))


if __name__ == "__main__":
    orkit.run(main)
