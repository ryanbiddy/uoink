"""Save one frame from a video as an image."""
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from orkit import OUT, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--at", type=float, required=True, help="seconds from the start")
    parser.add_argument("--output", type=Path, default=OUT / "frame.jpg")
    args = parser.parse_args()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        parser.exit(1, "Install ffmpeg and put it on PATH to extract a frame.\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as directory:
        frame = Path(directory) / args.output.name
        result = subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-ss", str(args.at),
                                 "-i", str(args.video), "-frames:v", "1", str(frame)])
        if result.returncode or not frame.is_file() or not frame.stat().st_size:
            raise ValueError("Could not extract a frame. Check the video and --at time.")
        frame.replace(args.output)
    print(args.output)


if __name__ == "__main__":
    run(main)
