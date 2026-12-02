"""Keep the video receipt and limit submissions across cookbook processes."""
import argparse
import json
import math
import os
import time
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import orkit


def positive_timeout(value):
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("must be finite and positive")
    return seconds


def estimate(skus, resolution, duration):
    # The recipes ask for a silent clip, so a "without_audio" rate wins when the model has one.
    for prefix, divisor in (("duration_seconds_without_audio_", 1), ("duration_seconds_", 1),
                            ("cents_per_video_output_second_", 100)):
        try:
            rate = Decimal(str(skus[prefix + resolution]))
            if rate.is_finite() and rate >= 0:
                return orkit.money(rate * Decimal(str(duration)) / divisor)
        except (KeyError, InvalidOperation, TypeError):
            pass
    return "see pricing_skus"


@contextmanager
def submission_slot(override):
    # The OS releases the lock even if the process stops during the POST.
    orkit.OUT.mkdir(parents=True, exist_ok=True)
    with (orkit.OUT / "video.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        count = 0
        if orkit.RUNS.exists():
            with orkit.RUNS.open(encoding="utf-8") as file:
                for line in file:
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    if row.get("method", "POST") == "POST" and row.get("endpoint") == "/videos":
                        count += 1
        if count >= 10 and not override:
            raise ValueError("10 video submissions recorded. Pass --yes-more-video to submit again.")
        yield


def restore(job_id, model):
    path = orkit.OUT / "04" / "job.json"
    if path.exists():
        job = json.loads(path.read_text(encoding="utf-8"))
        if job["id"] == job_id:
            return job
    if model is None and orkit.RUNS.exists():
        with orkit.RUNS.open(encoding="utf-8") as file:
            for line in file:
                row = json.loads(line) if line.strip() else {}
                if row.get("generation_id") == job_id and row.get("model"):
                    model = row["model"]
                    break
    return {"id": job_id, "model": model, "history": []}


def record(job, status, elapsed):
    event = {key: status[key] for key in ("status", "status_detail", "progress", "usage") if key in status}
    if status.get("error"):
        event["error"] = orkit.safe_message(status["error"])
    prev = job["history"][-1] if job["history"] else {}
    if (event["status"], event.get("status_detail")) != (prev.get("status"), prev.get("status_detail")):
        print(f"{elapsed:.1f}s {event['status']} {event.get('status_detail') or ''}".rstrip(), flush=True)
    job["history"].append({"elapsed": round(elapsed, 3), **event})
    orkit.save_json(orkit.OUT / "04" / "job.json", job)


def state(status):
    value = status["status"]
    if value in {"pending", "in_progress", "completed"}:
        return value
    raise ValueError(f"Video {value}: {orkit.safe_message(status.get('error') or 'see job.json')}")


def poll(job_id, model, timeout, *, recipe, status_file, output, record_status, hint, interval=5, initial=None):
    endpoint = "/videos/" + quote(job_id, safe="")
    info = dict(recipe=recipe, model=model, generation_id=job_id)
    start = time.monotonic()
    deadline = start + timeout
    status = initial or {"status": "pending"}
    while state(status) != "completed":
        left = deadline - time.monotonic()
        if left <= 0:
            raise ValueError(f"Polling timed out for {job_id}. {hint}")
        try:
            status, _, _ = orkit.api("GET", endpoint, timeout=left, output=status_file, **info)
        except orkit.ApiError as exc:
            if exc.status < 500 and exc.status != 429:
                raise ValueError(f"{exc}. {hint}") from None
        except (RuntimeError, OSError):
            pass  # keep polling the paid job after a connection or socket timeout
        else:
            record_status(status, time.monotonic() - start)
            if state(status) == "completed":
                break
        time.sleep(max(0, min(interval, deadline - time.monotonic())))
    try:
        clip, _, _ = orkit.api("GET", endpoint + "/content?index=0", raw=True, output=output, **info)
        orkit.save(output, clip)
    except (RuntimeError, OSError) as exc:
        raise ValueError(f"The clip is ready but the download failed: {exc}. {hint}") from None
    print(output, flush=True)
