"""Animate a frame, follow its status and download the silent clip."""
import argparse
import json
import os

import orkit
import uoink_lib as library
import video_state as video


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    library.source_args(parser, frame=True)
    parser.add_argument("--model", help="video model ID (default from defaults.json)")
    parser.add_argument("--duration", type=int, default=6, help="clip length in seconds")
    parser.add_argument("--resolution", default="720p")
    parser.add_argument("--prompt", default="Keep the scene recognizable. Slow, steady camera push in.",
                        help="what should move")
    parser.add_argument("--timeout", type=video.positive_timeout, default=600, help="seconds to spend polling")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", metavar="ID", help="poll an existing submission")
    mode.add_argument("--dry-run", action="store_true", help="preview the request; with a key, look up its price")
    parser.add_argument("--yes-more-video", action="store_true", help="allow submission after ten attempts")
    return parser.parse_args()


def start(args):
    if args.resume:
        return video.restore(args.resume, args.model)
    args.model = args.model or orkit.DEFAULTS["video_model"]
    body = {"model": args.model, "duration": args.duration, "resolution": args.resolution,
            "generate_audio": False, "prompt": args.prompt}
    if args.dry_run:
        if args.frame:
            orkit.image_ref(args.frame)  # check the file, but keep the preview short
        body["frame_images"] = [{"type": "image_url", "image_url": {"url": "<frame data URL>"},
                                 "frame_type": "first_frame"}]
        print(json.dumps(body, indent=2))
        if not os.getenv("OPENROUTER_API_KEY"):
            print("Estimated cost: see pricing_skus (offline). Run orkit.py models video for live rates.")
            return None
    rows = orkit.models("video", recipe="04", model=args.model)
    model = next((m for m in rows if m["id"] == args.model), None)
    if model is None:
        raise ValueError("Unknown video model. Run orkit.py models video.")
    durations, sizes = model.get("supported_durations") or [], model.get("supported_resolutions") or []
    if args.duration not in durations:
        raise ValueError(f"Choose a supported duration: {durations}")
    if args.resolution not in sizes:
        raise ValueError(f"Choose a supported resolution: {sizes}")
    if "first_frame" not in (model.get("supported_frame_images") or []):
        raise ValueError("Choose a video model that supports first_frame.")
    skus = model.get("pricing_skus") or {}
    print("pricing_skus", json.dumps(skus))
    print("Estimated cost:", video.estimate(skus, args.resolution, args.duration), flush=True)
    if args.dry_run:
        return None
    second = args.at
    if second is None and args.item and not args.frame:
        second = library.moment(args.item, path=args.cues)["seconds"]
    frame = library.frame_for(args.item, args.frame, second or 0)
    body["frame_images"] = [{**orkit.image_ref(frame), "frame_type": "first_frame"}]
    out = orkit.OUT / "04" / "job.json"
    with video.submission_slot(args.yes_more_video):
        first, _, _ = orkit.api("POST", "/videos", body, model=args.model, recipe="04", output=out)
    job = {"id": first["id"], "model": args.model, "history": []}
    print(f"Video ID {job['id']}. To continue later, pass --resume {job['id']}.", flush=True)
    video.record(job, first, 0)
    return job


def poll(job, timeout, interval=5):
    offset = job["history"][-1]["elapsed"] if job["history"] else 0
    folder = orkit.OUT / "04"
    video.poll(job["id"], job["model"], timeout, recipe="04", status_file=folder / "job.json",
               output=folder / "teaser.mp4", hint=f"Continue with --resume {job['id']}.", interval=interval,
               record_status=lambda status, elapsed: video.record(job, status, offset + elapsed))


def main():
    args = arguments()
    job = start(args)
    if job:
        poll(job, args.timeout)


if __name__ == "__main__":
    orkit.run(main)
