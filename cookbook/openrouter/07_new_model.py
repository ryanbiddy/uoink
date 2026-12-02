"""Find a new media model by listing date or run a small test by ID."""
import argparse
import base64
import hashlib
import json
from datetime import datetime, timezone

import orkit
import uoink_lib as library
import launch_receipt
import launch_video
import video_state as video
from media_models import describe, error_message, output_lock, slug, takes_reference

KINDS = ("image", "speech", "transcription", "video")


def listing(model, today):
    listed = datetime.fromtimestamp(model["created"], timezone.utc).date()
    return f"{listed} ({(today - listed).days} days ago)"


def requests_for(kind, model, voice, out):
    prompts = orkit.DEFAULTS["launch_prompts"]
    mid = model["id"]
    if kind == "image":
        body = dict(model=mid, prompt=prompts["image"], response_format="b64_json", **orkit.png_if_supported(model))
        calls = [("/images", out / "image.png", body)]
        if takes_reference(model):
            frame = orkit.image_ref(library.frame_for(None, None, 0))
            calls.append(("/images", out / "reference.png", {**body, "prompt": prompts["reference"],
                                                             "input_references": [frame]}))
        return calls
    if kind == "speech":
        voices = model["output_modalities"][0]["supported_parameters"]["voice"]["values"]
        if not voices or (voice and voice not in voices):
            raise ValueError(f"Choose a listed voice: {voices}")
        body = dict(model=mid, voice=voice or voices[0], input=prompts["speech"], response_format=orkit.audio_format(model))
        return [("/audio/speech", out / ("speech." + body["response_format"]), body)]
    if kind == "transcription":
        audio = library.SAMPLE / "episode" / "audio.mp3"
        body = dict(model=mid, response_format="json", input_audio={
            "format": "mp3", "data": base64.b64encode(audio.read_bytes()).decode("ascii")})
        return [("/audio/transcriptions", out / "transcript.json", body)]
    return [("/videos", out / "video.mp4", launch_video.request(model, prompts["video"]))]


def response_path(path, body):
    # A failed forced replacement can coexist with the output from the previous inputs.
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:20]
    suffix = path.suffix if path.suffix in (".mp3", ".wav", ".pcm") else ".json"
    return path.with_suffix(f".{digest}.response{suffix}")


def saved_path(endpoint, path):
    if endpoint == "/images":
        for suffix in orkit.IMAGE_SUFFIXES:
            candidate = path.with_suffix(suffix)
            if candidate.is_file():
                return candidate
    return path


def next_step(endpoint, path, body, force):
    path = saved_path(endpoint, path)
    if endpoint == "/videos":
        return launch_video.action(launch_video.saved_submission(path, body["model"], force), path, force)
    if force:
        return f"POST {endpoint}"
    if response_path(path, body).exists():
        return "Read saved response"
    request = path.with_suffix(".request.json")
    if path.is_file() and (not request.exists() or json.loads(request.read_bytes()) == body):
        return "Already saved"
    if path.is_file() or any(path.parent.glob(path.stem + ".*.response.*")):
        raise ValueError(f"The saved {path.name} used different inputs. Pass --force to replace it.")
    return f"POST {endpoint}"


def try_call(endpoint, path, body, args):
    if endpoint == "/videos":
        return launch_video.render(body, path, args)
    step = next_step(endpoint, path, body, args.force)
    if step == "Already saved":
        return
    request = path.with_suffix(".request.json")
    response = response_path(path, body)
    if not saved_path(endpoint, path).exists():
        orkit.save_json(request, body)
    speech = endpoint == "/audio/speech"
    if step.startswith("POST"):
        reply, _, _ = orkit.api("POST", endpoint, body, raw=speech, recipe="07",
                                output=request if endpoint == "/images" else path,
                                response_path=response)
    else:
        content = response.read_bytes()
        reply = content if speech else json.loads(content)
    if endpoint == "/images":
        orkit.save_image(path, orkit.image_bytes(reply))
    elif endpoint == "/audio/transcriptions":
        orkit.save_json(path, reply)
    else:
        orkit.save(path, reply)
    orkit.save_json(request, body)
    response.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", nargs="?", metavar="MODEL_ID")
    parser.add_argument("--model", dest="model_flag", help="same as the positional model ID")
    parser.add_argument("--newest", nargs="?", const="all", choices=(*KINDS, "all"))
    parser.add_argument("--voice")
    parser.add_argument("--yes-video", action="store_true")
    parser.add_argument("--yes-more-video", action="store_true")
    parser.add_argument("--timeout", type=video.positive_timeout, default=600, help="seconds to wait for a video")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    mid = args.model or args.model_flag
    if bool(mid) == bool(args.newest) or (args.model and args.model_flag):
        parser.error("Choose a MODEL_ID or --newest.")
    now = datetime.now(timezone.utc)
    kinds = [args.newest] if args.newest in KINDS else KINDS
    catalog = ((k, m) for k in kinds for m in orkit.models(k, recipe="07", model=mid))
    if args.newest:
        for kind, model in sorted(catalog, key=lambda entry: entry[1]["created"], reverse=True)[:10]:
            print(listing(model, now.date()), kind, model["id"], model["name"])
        return
    match = next(((k, m) for k, m in catalog if m["id"] == mid), None)
    if not match:
        raise ValueError(f"Unknown media model {mid}. Run with --newest to see the current lists.")
    kind, model = match
    listed = listing(model, now.date())
    print(mid, model["name"], kind, listed)
    describe(kind, model)
    folder = orkit.OUT / "07" / slug(mid)
    calls = requests_for(kind, model, args.voice, folder)
    command = launch_receipt.command(args, mid, kind)
    for endpoint, path, body in calls:
        print(next_step(endpoint, path, body, args.force), "->", saved_path(endpoint, path).name)
    print(command)
    if args.dry_run or (kind == "video" and not args.yes_video):
        return
    errors = []
    with output_lock(folder):
        record = folder / "model.json"
        if record.is_file() and json.loads(record.read_bytes())["id"] != mid:
            raise ValueError("A different model has the same output folder name.")
        orkit.save_json(record, model)
        for endpoint, path, body in calls:
            try:
                try_call(endpoint, path, body, args)
            except Exception as exc:
                errors.append(f"{path.name}: {error_message(exc)}")
            outputs = [(ep, saved_path(ep, p), b) for ep, p, b in calls]
            launch_receipt.write(folder, model, listed, now.isoformat(), command, outputs, errors)
    print(folder / "receipt.md")
    if errors:
        raise ValueError("\n".join(errors))


if __name__ == "__main__":
    orkit.run(main)
