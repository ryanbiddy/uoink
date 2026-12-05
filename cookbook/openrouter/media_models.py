"""Shared file names, image capabilities and live prices for recipes 06 and 07."""
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path

import orkit


def slug(model):
    name = re.sub(r"[^a-zA-Z0-9_-]+", "-", model).strip("-")
    if not name:
        raise ValueError(f"Cannot make a file name for {model!r}.")
    return name


def error_message(exc):
    if isinstance(exc, OSError) and exc.filename:
        return orkit.safe_message(f"{Path(exc.filename).name}: {exc.strerror}")
    return orkit.safe_message(str(exc) or type(exc).__name__)


def takes_reference(model):
    params = model.get("supported_parameters") or {}
    return ((params.get("input_references") or {}).get("max") or 0) >= 1


def image_prices(model, recipe):
    try:
        path = model.get("endpoints")
        if not isinstance(path, str) or not path:
            raise ValueError("No endpoint pricing URL listed.")
        body, _, _ = orkit.api("GET", path.removeprefix("/api/v1"), recipe=recipe, model=model["id"])
        endpoints = body.get("endpoints")
        if not endpoints:
            raise ValueError("No endpoint pricing listed.")
    except (KeyError, OSError, RuntimeError, ValueError) as exc:
        print(model["id"], "price unavailable:", error_message(exc))
        return
    print(model["id"], "endpoint pricing")
    for endpoint in endpoints:
        print(endpoint["provider_name"], json.dumps(endpoint.get("pricing", []), ensure_ascii=False))


def editors(selected):
    catalog = {m["id"]: m for m in orkit.models("image", recipe="06")}
    chosen = {}
    for mid in dict.fromkeys(selected):
        if mid not in catalog:
            print(f"Skipping {mid}: unknown image model.")
        elif not takes_reference(catalog[mid]):
            print(f"Skipping {mid}: cannot take a reference image.")
        else:
            chosen[mid] = catalog[mid]
    return chosen


def describe(kind, model):
    for key, value in model.items():
        if key.startswith("supported_") or key.endswith("_modalities") or key == "pricing_skus":
            print(key, json.dumps(value, ensure_ascii=False))
    if kind == "image":
        image_prices(model, "07")
    elif kind != "video":
        print("Read the cost from the receipt.")


@contextmanager
def output_lock(folder):
    """Keep two runs from buying the same missing output at once."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "run.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Another run is writing these outputs. Try again when it finishes.") from exc
        yield
