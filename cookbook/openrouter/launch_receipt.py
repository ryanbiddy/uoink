"""Write the launch receipt from the calls already logged by orkit."""
import json
import shlex
from pathlib import Path
from urllib.parse import quote

import orkit


def command(args, mid, kind):
    words = ["python", "07_new_model.py", mid]
    if args.voice:
        words.extend(["--voice", args.voice])
    if kind == "video":
        words.append("--yes-video")
        if args.yes_more_video:
            words.append("--yes-more-video")
        if args.timeout != 600:
            words.extend(["--timeout", str(args.timeout)])
    if args.force:
        words.append("--force")
    return shlex.join(words)


def charges(calls, since=""):
    costs = []
    videos = {}
    for row in calls:
        path, cost = row["endpoint"], row["cost"]
        if path == "/videos" and row["ok"]:
            videos[row["generation_id"]] = (row["timestamp"], cost)
        elif path.startswith("/videos/") and cost is not None:
            gen = row["generation_id"]
            if gen not in videos or videos[gen][1] is None:
                videos[gen] = (row["timestamp"], cost)
        elif row["timestamp"] >= since and row["method"] == "POST" and (row["ok"] or cost is not None):
            costs.append(cost)
    costs.extend(cost for stamp, cost in videos.values() if stamp >= since)
    known = sum(float(cost) for cost in costs if cost is not None)
    return orkit.money(known) + (" plus unreported charges" if None in costs else "")


def write(folder, model, listed, started, command, requests, errors):
    calls = []
    with orkit.RUNS.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("recipe") == "07" and row.get("model") == model["id"]:
                calls.append(row)
    lines = [f"# {model['name']}", "", f"Model ID `{model['id']}`", f"\nListed {listed}",
             f"\nRun started {started} (UTC)", "", "## Calls", "",
             "| UTC | Request | Seconds | Reported cost | Output | Result |", "|---|---|---:|---:|---|---|"]
    for row in calls:
        name = Path(row["output_path"]).name if row["output_path"] else ""
        lines.append(f"| {row['timestamp']} | {row['method']} {row['endpoint']} | {row['seconds']:.4f} | "
                     f"{orkit.money(row['cost'])} | {name} | {'OK' if row['ok'] else 'error'} |")
    lines += ["", f"Total cost this run: {charges(calls, started)}.", "", f"Total cost across trials: {charges(calls)}.",
              "", "Files: " + ", ".join(p.name for _, p, _ in requests if p.is_file())]
    if errors:
        lines += ["", *errors]
    endpoint, output, _ = requests[0]
    payload = output.with_suffix(".request.json").relative_to(orkit.ROOT).as_posix()
    result = output.with_suffix(".curl.mp3" if endpoint == "/audio/speech" else ".curl.json")
    data = f"--data-binary {shlex.quote('@' + payload)} "
    if endpoint == "/videos":
        # Fetch the paid clip again. The Python command handles new submissions and the limit.
        state = folder / "job.json"
        endpoint = "/videos/models"
        data = ""
        if state.is_file():
            job = json.loads(state.read_bytes())
            endpoint = "/videos/" + quote(job["id"], safe="")
            if job["status"] == "completed":
                endpoint += "/content?index=0"
                result = output.with_suffix(".curl.mp4")
    lines += ["", "## Run it yourself", "", "From the cookbook folder:", "", "```sh", command, "```",
              "", "One request with Bash and curl:", "", "```bash",
              'api=${OPENROUTER_BASE_URL:-https://openrouter.ai/api/v1}',
              f'curl -sS --fail-with-body -K - "$api{endpoint}" -H "Content-Type: application/json" '
              '-H "HTTP-Referer: https://uoink.app" -H "X-Title: Uoink Cookbook" '
              f"{data}-o {shlex.quote(result.relative_to(orkit.ROOT).as_posix())} "
              '<<< "header = \\"Authorization: Bearer $OPENROUTER_API_KEY\\""',
              "```"]
    orkit.save(folder / "receipt.md", "\n".join(lines) + "\n")
