"""Compare the cost and time of the same image edits across models."""
import argparse
import base64
import json
import time
from contextlib import nullcontext
from pathlib import Path, PureWindowsPath

import orkit
import uoink_lib as library
from media_models import editors, error_message, image_prices, output_lock, slug

PREFIX = "Edit the reference image. Change only what is asked and keep everything else the same. "


def benchmark(rows, models):
    lines = ["# Image edit benchmark", "", "Judge quality by eye. The tables measure only cost and time."]
    for task in dict.fromkeys(r["task"] for r in rows):
        lines += ["", f"## {task}", "", "| Model | Seconds | Cost | Bytes | Result |",
                  "|---|---:|---:|---:|---|"]
        for row in (r for r in rows if r["task"] == task):
            result = (row["error"] or row["file"] or "error").replace("|", r"\|").replace("\n", " ")
            lines.append(f"| {row['model']} | {row['seconds']:.2f} | {orkit.money(row['cost'])} | "
                         f"{row['bytes']} | {result} |")
    lines += ["", "## Totals", "", "Relative cost compares the mean receipt cost per saved image.",
              "Each pair contributes its latest result. An unreported charge makes the model's total unknown.",
              "", "| Model | Calls OK | Total cost | Mean cost per image | Relative cost | Mean seconds |",
              "|---|---:|---:|---:|---:|---:|"]
    baseline = None
    for model in models:
        trials = [r for r in rows if r["model"] == model]
        good = [r for r in trials if r["ok"]]
        total = sum(float(r["cost"]) for r in trials) if all(r["cost"] is not None for r in trials) else None
        mean = None
        if good and all(r["cost"] is not None for r in good):
            mean = sum(float(r["cost"]) for r in good) / len(good)
        if model == models[0]:
            baseline = mean
        ratio = "n/a"
        if baseline is not None and baseline > 0:
            ratio = f"{mean / baseline:.1f}x" if mean is not None else "unknown"
        seconds = f"{sum(r['seconds'] for r in good) / len(good):.2f}" if good else "unknown"
        lines.append(f"| {model} | {len(good)} | {orkit.money(total)} | {orkit.money(mean)} | {ratio} | {seconds} |")
    return "\n".join(lines) + "\n"


def aspect(task, model):
    values = ((model.get("supported_parameters") or {}).get("aspect_ratio") or {}).get("values") or []
    return {"aspect_ratio": task["aspect_ratio"]} if task.get("aspect_ratio") in values else {}


def edit(task, model, image, path, previous, force, extra=None):
    start = time.monotonic()
    row = dict(task=task["id"], model=model, file=None, cost=None, bytes=0, ok=False, error=None)
    response = path.with_suffix(".response.json")
    seconds = None
    try:
        if response.is_file() and not force:
            seconds = previous.get("seconds")
            body = json.loads(response.read_bytes())
        else:
            payload = {"model": model, "prompt": PREFIX + task["instruction"],
                       "input_references": [orkit.image_ref(i) for i in image], "response_format": "b64_json", **(extra or {})}
            body, _, seconds = orkit.api("POST", "/images", payload, recipe="06", output=path.parents[1] / "results.json", response_path=response)
        row["cost"] = (body.get("usage") or {}).get("cost")
        data = orkit.image_bytes(body)
        path = path.with_suffix(orkit.image_suffix(data))
        row.update(ok=True, bytes=len(data), file=f"{task['id']}/{path.name}")
    except Exception as exc:
        row["error"] = error_message(exc)
    row["seconds"] = seconds if seconds is not None else time.monotonic() - start
    return row, data if row["ok"] else None


def finish_edit(out, rows, *, preview=False):
    # Keep the image and its receipt together until both files are on disk.
    checkpoint = out / "pending.json"
    saved = json.loads(checkpoint.read_bytes())
    row = saved["row"]
    rows[row["task"], row["model"]] = row
    if not preview:
        if row["ok"]:
            path = out / row["file"]
            path = orkit.save_image(path, base64.b64decode(saved["image"], validate=True))
            row["file"] = path.relative_to(out).as_posix()
            path.with_suffix(".response.json").unlink(missing_ok=True)
        orkit.save_json(out / "results.json", list(rows.values()))
        checkpoint.unlink()
    return row["file"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=Path, default=library.SAMPLE / "edits" / "tasks.json")
    parser.add_argument("--model", nargs="+", default=orkit.DEFAULTS["edit_models"])
    parser.add_argument("--only", metavar="TASK_ID")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    tasks = [t for t in json.loads(args.tasks.read_bytes())["tasks"] if not args.only or t["id"] == args.only]
    ids = [t["id"] for t in tasks]
    if not ids:
        raise ValueError("No matching edit tasks.")
    if any(PureWindowsPath(i).name != i or i in ("", ".", "..") for i in ids):
        raise ValueError("Use a single folder name for each task ID.")
    if len({i.casefold() for i in ids}) != len(ids):
        raise ValueError("Each task needs a different ID.")
    models = editors(args.model)
    out = orkit.OUT / "06"
    with (nullcontext() if args.dry_run and not out.exists() else output_lock(out)):
        results = out / "results.json"
        rows = {(r["task"], r["model"]): r for r in json.loads(results.read_bytes())} if results.exists() else {}
        staged = finish_edit(out, rows, preview=args.dry_run) if (out / "pending.json").exists() else None
        order = list(dict.fromkeys([*models, *(model for _, model in rows)]))
        if len({slug(m).casefold() for m in order}) != len(order):
            raise ValueError("Two model IDs have the same output file name.")
        pending = []
        calls = 0
        for task in tasks:
            for model in models:
                path = out / task["id"] / (slug(model) + ".png")
                row = rows.get((task["id"], model), {})
                cached = path.with_suffix(".response.json").is_file()
                if row.get("ok") and not args.force:
                    if row["file"] == staged or ((out / row["file"]).is_file() and not cached):
                        continue
                pending.append((task, model, path))
                calls += int(args.force or not cached)
        noun = "call" if calls == 1 else "calls"
        print(f"{calls} edit {noun} planned.", flush=True)
        if args.dry_run:
            for model in models.values():
                image_prices(model, "06")
            return
        if not models:
            raise ValueError("No selected model can edit a reference image.")
        for task, model, path in pending:
            previous = rows.get((task["id"], model), {})
            row, data = edit(task, model, [args.tasks.parent / i for i in ([task["image"]] if isinstance(task["image"], str) else task["image"])], path, previous, args.force,
                             {**orkit.png_if_supported(models[model]), **aspect(task, models[model])})
            orkit.save_json(out / "pending.json", {"row": row, "image": base64.b64encode(data or b"").decode()})
            finish_edit(out, rows)
            print(task["id"], model, row["error"] or row["file"], flush=True)
        orkit.save(out / "benchmark.md", benchmark(list(rows.values()), order))
        print(out / "benchmark.md")
        if all(not rows[i, m]["ok"] for i in ids for m in models):
            raise ValueError("All selected edits failed. See benchmark.md.")


if __name__ == "__main__":
    orkit.run(main)
