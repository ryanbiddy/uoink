"""Choose a small video request and keep its submission ID beside the clip."""
import json
import re

import orkit
import uoink_lib as library
import video_state as video


def pixels(resolution):
    size = resolution.lower()
    if match := re.fullmatch(r"(\d+)x(\d+)", size):
        return int(match[1]) * int(match[2])
    if match := re.fullmatch(r"(\d+)p", size):
        return int(match[1]) ** 2 * 16 / 9
    if match := re.fullmatch(r"(\d+)k", size):
        return (int(match[1]) * 540) ** 2 * 16 / 9
    return float("inf")  # prefer a known size, or keep the first listed label


def request(model, prompt):
    if not model.get("supported_durations") or not model.get("supported_resolutions"):
        raise ValueError("The model lists no duration or resolution for the video test.")
    duration = min(model["supported_durations"], key=float)
    size = min(model["supported_resolutions"], key=pixels)
    print("Estimated cost:", video.estimate(model.get("pricing_skus") or {}, size, duration))
    body = dict(model=model["id"], duration=duration, resolution=size, generate_audio=False, prompt=prompt)
    if "first_frame" in (model.get("supported_frame_images") or []):
        body["frame_images"] = [{**orkit.image_ref(library.frame_for(None, None, 0)), "frame_type": "first_frame"}]
    return body


def saved_submission(path, model, force=False):
    response = path.with_name("submission.response.json")
    if response.is_file():
        try:
            first = json.loads(response.read_bytes())
            return {"id": first["id"], "status": first.get("status", "pending")}
        except (ValueError, KeyError, TypeError):
            if force:
                return {}
            raise ValueError(f"No readable video ID in {response}. Pass --force to submit again.") from None
    state = path.with_name("job.json")
    job = json.loads(state.read_bytes()) if state.exists() else {}
    # The POST receipt survives an interruption before the submission ID reaches job.json.
    latest = None
    if orkit.RUNS.exists():
        with orkit.RUNS.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                if (row.get("recipe") == "07" and row.get("model") == model and row.get("ok")
                        and row.get("method") == "POST" and row.get("endpoint") == "/videos"):
                    latest = row["generation_id"]
    if latest and latest != job.get("id"):
        return {"id": latest, "status": "pending"}
    return job


def action(job, path, force):
    if job.get("saved") and path.is_file() and not force:
        return "Already saved"
    if not job or (force and (job.get("saved") or job["status"] in ("failed", "cancelled", "expired"))):
        return "POST /videos"
    return "Resume video " + job["id"]


def render(body, path, args):
    state_file = path.with_name("job.json")
    response = path.with_name("submission.response.json")
    job = saved_submission(path, body["model"], args.force)
    step = action(job, path, args.force)
    if step == "Already saved":
        return
    if step == "POST /videos":
        with video.submission_slot(args.yes_more_video):
            first, _, _ = orkit.api("POST", "/videos", body, recipe="07", output=state_file, response_path=response)
        job = {"id": first["id"], "status": first.get("status", "pending")}
    if response.is_file():
        orkit.save_json(state_file, job)
        orkit.save_json(path.with_suffix(".request.json"), body)
        response.unlink()
    hint = "Rerun the same command to resume."
    print(f"Video ID {job['id']}. {hint}", flush=True)

    def record_status(status, elapsed):
        job["status"] = status["status"]
        if status.get("error"):
            job["error"] = orkit.safe_message(status["error"])
        orkit.save_json(state_file, job)
        print(job["status"], flush=True)

    video.poll(job["id"], body["model"], args.timeout, recipe="07", status_file=state_file,
               output=path, record_status=record_status, hint=hint, initial=job)
    orkit.save_json(state_file, {**job, "saved": True})
