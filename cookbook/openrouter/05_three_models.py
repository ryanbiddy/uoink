"""Compare three covers and three voices using the same source material."""
import argparse
import hashlib
import json
import sys
import time

import orkit
import uoink_lib as library
from media_models import error_message, output_lock, slug


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    library.source_args(parser, frame=True)
    parser.add_argument("--model", nargs=3, metavar="IMAGE", help="three image model IDs")
    parser.add_argument("--tts-model", nargs=3, metavar="SPEECH", help="three speech model IDs")
    parser.add_argument("--voice", nargs=3, metavar="VOICE", help="one voice for each speech model")
    parser.add_argument("--force", action="store_true", help="repeat saved comparisons")
    args = parser.parse_args()
    pin = library.moment(args.item, args.at, args.cues)
    frame = library.frame_for(args.item, args.frame, pin["seconds"])
    line = library.quote(pin)
    prompt = ("Turn the reference frame into a striking cover image without lettering. Keep the subject "
              "recognizable. What is being said at this moment: " + line)
    images = args.model or orkit.DEFAULTS["bench_image_models"]
    voices = orkit.DEFAULTS["bench_tts"]
    models = args.tts_model or [v["model"] for v in voices]
    names = args.voice or [v["voice"] for v in voices]
    trials = [("image", m, None) for m in images] + [("speech", m, v) for m, v in zip(models, names)]
    ref = orkit.image_ref(frame)
    out = orkit.OUT / "05"
    with output_lock(out):
        compare(out, trials, prompt, ref, line, args.force)


def compare(out, trials, prompt, ref, line, force):
    benchmark = out / "benchmark.json"
    prior = json.loads(benchmark.read_bytes()) if benchmark.exists() else []
    saved = {(r["kind"], r["model"], r["voice"]): r for r in prior}
    for index, trial in enumerate(trials, 1):
        kind, model, voice = trial
        inputs = [prompt, ref] if kind == "image" else [line]
        digest = hashlib.sha256(json.dumps([trial, inputs]).encode()).hexdigest()
        old = saved.get(trial)
        suffix = "png" if kind == "image" else orkit.audio_format(model)
        if kind == "speech" and old and old.get("file") and not old["file"].endswith("." + suffix):
            old = None  # saved in a format this model no longer returns: make it again
        if old and not force and old.get("input_hash", digest) == digest:
            if not old["ok"] or (out / old["file"]).is_file():
                print("Already recorded", model, voice or "", flush=True)
                continue
        filename = old["file"] if old and old["file"] else f"{index}-{slug(model)}.{suffix}"
        path = out / filename
        if any(r["file"] and (out / r["file"]).stem.casefold() == path.stem.casefold()
               for key, r in saved.items() if key != trial):
            path = path.with_stem(f"{path.stem}-{digest[:12]}")
        start = time.monotonic()
        row = {"model": model, "voice": voice, "kind": kind, "file": path.name,
               "input_hash": digest, "cost": None, "bytes": 0, "ok": False, "error": None}
        try:
            if kind == "image":
                payload = {"model": model, "prompt": prompt, "input_references": [ref],
                           "response_format": "b64_json"}
                body, _, seconds = orkit.api("POST", "/images", payload, recipe="05", model=model, output=benchmark)
                row["cost"] = (body.get("usage") or {}).get("cost")
                path = orkit.save_image(path, orkit.image_bytes(body))
                row["file"] = path.name
            else:
                seconds, row["cost"] = orkit.speech(model, voice, line, path, "05")
            row.update(ok=True, bytes=path.stat().st_size, seconds=seconds)
        except Exception as exc:
            # Keep the other trials even if one provider returns an unexpected body.
            row.update(file=None, error=error_message(exc), seconds=time.monotonic() - start)
        saved[trial] = row
        orkit.save_json(benchmark, list(saved.values()))
        print(f"{model}: {row['error'] or path.name}", flush=True)
    rows = [saved[trial] for trial in trials]
    table = ["| Model | Voice | Seconds | USD | Bytes | Result |", "|---|---|---:|---:|---:|---|"]
    for row in rows:
        result = (row["error"] or row["file"] or "error").replace("|", r"\|").replace("\n", " ")
        table.append(f"| {row['model']} | {row['voice'] or ''} | {row['seconds']:.2f} | "
                     f"{orkit.money(row['cost'])} | {row['bytes']} | {result} |")
    orkit.save(out / "benchmark.md", "\n".join(table) + "\n")
    print(out / "benchmark.md")
    if not any(row["ok"] for row in rows):
        sys.exit("All six calls failed. See benchmark.md.")


if __name__ == "__main__":
    orkit.run(main)
