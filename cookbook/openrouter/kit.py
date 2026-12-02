"""Build launch kit images from a saved line and a reference photo."""
import hashlib
import html
import re
import tempfile
import time
from pathlib import Path

import orkit
import uoink_lib as library
from media_models import error_message, slug

PHOTO_LIMIT = 10 * 1024 * 1024
ASSETS = {
    "Quote card, square": (
        "1:1", 'Make a square quote card. Keep the subject in the lower right on dark charcoal. '
        'Set the exact quote "{line}" in large white type at the top left. '
        'Below it, put {time} in small yellow type. No other text.'),
    "YouTube thumbnail, 16:9": (
        "16:9", 'Make a wide YouTube thumbnail. Place the subject on the right on a yellow background. '
        'Set this exact headline in large black capitals on the left: "{line}". No other text.'),
    "Story card, 9:16": (
        "9:16", 'Make a vertical story card. Place the subject in the lower half. '
        'In the upper half, set these exact words in white on a dark background: "{line}". No other text.'),
}


def caption_rows(cues, join=1):
    if not isinstance(join, int) or not 1 <= join <= 4:
        raise ValueError("Join one to four lines.")
    clean = []
    for cue in cues:
        words = re.sub(r"\[[^\]]*\]", " ", html.unescape(cue["text"])).replace(">>", " ")
        words = " ".join(words.split())
        if words and (not clean or clean[-1][1] != words):
            clean.append((cue["start"], words))
    return [{"start": start, "time": library.mmss(start),
             "line": " ".join(text for _, text in clean[i:i + join])}
            for i, (start, _) in enumerate(clean)]


def citation(row, url):
    try:
        return library.citation_link(url, row["start"])
    except ValueError:
        return None


def instruction(asset, row):
    return ASSETS[asset][1].format(**row) + " Keep the main subject the same as in the photo."


def payload(model, prompt, ratio, reference):
    params = model.get("supported_parameters") or {}
    body = {"model": model["id"], "prompt": prompt, "input_references": [reference],
            "response_format": "b64_json", **orkit.png_if_supported(model)}
    if ratio in ((params.get("aspect_ratio") or {}).get("values") or []):
        body["aspect_ratio"] = ratio
    return body


def target_name(model_id):
    name = slug("model-" + model_id)[:64]
    digest = hashlib.sha256(model_id.encode()).hexdigest()[:12]
    return f"{name}-{digest}"


def photo_suffix(data):
    if len(data) > PHOTO_LIMIT:
        raise ValueError("Choose a photo of 10 MiB or less.")
    return orkit.image_suffix(data)


def money(cost):
    if cost is not None and float(cost) >= .01:
        return f"${float(cost):.3f}"
    return orkit.money(cost)


def reported_total(rows):
    costs = [float(row["cost"]) for row in rows if row["cost"] is not None]
    if not costs:
        return "unknown"
    total = money(sum(costs))
    return total if len(costs) == len(rows) else total + " (some costs unreported)"


def make_images(models, prompt, ratio, photo=None):
    if not models or not prompt.strip():
        raise ValueError("Pick a model and enter an instruction.")
    suffix = photo_suffix(photo) if photo is not None else None
    root = orkit.OUT / "kit"
    root.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=root))
    source = library.SAMPLE / "video" / "frame.jpg"
    if suffix:
        source = out / ("photo" + suffix)
        orkit.save(source, photo)
    reference = orkit.image_ref(source)
    rows = []
    for model in models:
        stem = out / target_name(model["id"])
        response = stem.with_suffix(".response.json")
        row = dict(model=model["id"], file=None, cost=None, seconds=None, error=None)
        started = time.monotonic()
        try:
            body, _, row["seconds"] = orkit.api(
                "POST", "/images", payload(model, prompt, ratio, reference),
                recipe="kit", output=response, response_path=response)
            row["cost"] = (body.get("usage") or {}).get("cost")
            row["file"] = orkit.save_image(stem, orkit.image_bytes(body)).name
        except Exception as exc:
            row["error"] = error_message(exc)
            if row["seconds"] is None:
                row["seconds"] = time.monotonic() - started
        rows.append(row)
        orkit.save_json(out / "results.json", rows)
    return out, rows
