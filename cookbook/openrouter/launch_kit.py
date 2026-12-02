"""A marimo notebook: pick a line Uoink saved, pick a photo, and compare image models on one marketing asset.

Run it with:  pip install marimo  &&  marimo edit launch_kit.py
The numbered recipes need nothing installed. This notebook is the interactive way in.
"""
import marimo

__generated_with = "0.26.0"
app = marimo.App(width="medium", app_title="Launch kit: one saved video, five image models")


@app.cell
def _():
    import base64
    import json
    import os
    import time
    from pathlib import Path

    import marimo as mo

    import orkit
    import uoink_lib as library
    return Path, base64, json, library, mo, orkit, os, time


@app.cell
def _(mo, os):
    ready = bool(os.getenv("OPENROUTER_API_KEY"))
    mo.md(
        "# Launch kit\n"
        "One saved video in, marketing assets out. Uoink supplies the exact words and their timestamps. "
        "OpenRouter runs the same job through several image models so you can compare the results and the cost.\n\n"
        + ("`OPENROUTER_API_KEY` is set. Model lists are free. Each image costs a few cents."
           if ready else "**Set `OPENROUTER_API_KEY` and restart to make images.** Saved results below still load.")
    )
    return (ready,)


@app.cell
def _(library, mo):
    # Your library, newest first, read with `uoink recent`. Without the Uoink CLI the bundled sample still works.
    try:
        saved = {row["title"][:90]: row["slug"] for row in library.recent()}
    except (ValueError, OSError, KeyError):
        saved = {}
    item = mo.ui.dropdown({"Bundled sample": "", **saved}, value="Bundled sample",
                          label=f"Saved item ({len(saved)} recent from your Uoink library)", full_width=True)
    item
    return (item,)


@app.cell
def _(item, library, mo):
    # Step 1. Uoink: every spoken line with its start time. `uoink cues ITEM_ID` does the work.
    data = library.transcript(item.value or None, kind="video")
    cues = [c for c in data["cues"] if c["text"].strip()]
    rows = [{"time": library.mmss(c["start"]), "line": " ".join(c["text"].split())} for c in cues]
    lines = mo.ui.table(rows, selection="single", page_size=8, label="Pick the line to put on the asset")
    mo.vstack([mo.md(f"## 1. What was said\n**{data['item']['title']}** · {len(cues)} lines from Uoink"), lines])
    return cues, data, lines


@app.cell
def _(cues, data, library, lines, mo):
    picked = lines.value[0] if lines.value else None
    start = next((c["start"] for c in cues if picked and library.mmss(c["start"]) == picked["time"]), None)
    link = library.citation_link(data["item"].get("source_url"), start) if picked else None
    mo.md(f"Selected: “{picked['line']}” [{picked['time']}]({link})" if picked else "No line selected yet.")
    return link, picked


@app.cell
def _(mo):
    photo = mo.ui.file(filetypes=[".jpg", ".jpeg", ".png", ".webp"], label="Your photo (optional)")
    job = mo.ui.dropdown(
        {"Quote card, square": ("1:1", "Make a square social quote card from this photo. Keep the main subject exactly the same and "
                                       "place it in the lower right. Use a dark charcoal background. At the top left, in large white "
                                       "type, put this exact quote in quotation marks: \"{line}\" Under it in small yellow type: {time}. "
                                       "No other text."),
         "YouTube thumbnail, 16:9": ("16:9", "Make a YouTube thumbnail from this photo. Keep the main subject exactly the same and "
                                             "place it on the right. Use a bold yellow background. On the left add this exact "
                                             "headline in huge black capital letters: {line} No other text."),
         "Story card, 9:16": ("9:16", "Make a vertical story card from this photo. Keep the main subject exactly the same in the "
                                      "lower half. In the upper half, on a dark background, put this exact text in large white "
                                      "type: \"{line}\" No other text.")},
        value="Quote card, square", label="Asset")
    mo.vstack([mo.md("## 2. The asset"), mo.hstack([job, photo], justify="start")])
    return job, photo


@app.cell
def _(mo, orkit, ready):
    # Step 2. OpenRouter: only models that accept a reference image can edit a photo.
    listed = orkit.models("image") if ready else []
    editors = {m["id"]: m for m in listed if ((m.get("supported_parameters") or {}).get("input_references") or {}).get("max")}
    default = [m for m in orkit.DEFAULTS["edit_models"] if m in editors]
    models = mo.ui.multiselect(sorted(editors), value=default, label="Models", full_width=True)
    go = mo.ui.run_button(label="Make the images", disabled=not ready)
    mo.vstack([models, go])
    return editors, go, models


@app.cell
def _(job, mo, picked):
    ratio, template = job.value
    words = picked["line"] if picked else "Pick a line above."
    instruction = mo.ui.text_area(value=template.format(line=words[:160], time=picked["time"] if picked else ""),
                                  label="Instruction sent to every model", full_width=True, rows=5)
    instruction
    return instruction, ratio


@app.cell
def _(Path, editors, go, instruction, library, mo, models, orkit, photo, ratio, time):
    mo.stop(not go.value, mo.md("Press **Make the images** to spend a few cents per model."))
    out = orkit.OUT / "kit" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    if photo.value:
        source = out / ("photo" + Path(photo.value[0].name).suffix.lower())
        source.write_bytes(photo.value[0].contents)
    else:
        source = library.SAMPLE / "video" / "frame.jpg"
    made = []
    for model_id in mo.status.progress_bar(models.value, title="Calling OpenRouter"):
        model = editors[model_id]
        allowed = ((model.get("supported_parameters") or {}).get("aspect_ratio") or {}).get("values") or []
        # Some models follow a shape written in the prompt. Others only follow the parameter. Send it where it is listed.
        payload = {"model": model_id, "prompt": instruction.value, "input_references": [orkit.image_ref(source)],
                   "response_format": "b64_json", **orkit.png_if_supported(model),
                   **({"aspect_ratio": ratio} if ratio in allowed else {})}
        target = out / (model_id.replace("/", "-").replace(".", "-") + ".png")
        row = {"model": model_id, "file": None, "cost": None, "seconds": None, "error": None}
        try:
            body, _, row["seconds"] = orkit.api("POST", "/images", payload, recipe="kit", model=model_id, output=target,
                                                response_path=target.with_suffix(".response.json"))
            row["cost"] = (body.get("usage") or {}).get("cost")
            orkit.save(target, orkit.image_bytes(body))
            row["file"] = target
        except Exception as exc:  # one model failing should not hide the others
            row["error"] = str(exc) or type(exc).__name__
        made.append(row)
    orkit.save_json(out / "results.json", [{**r, "file": r["file"] and r["file"].name} for r in made])
    return made, out


@app.cell
def _(made, mo, orkit, out):
    cards = [mo.vstack([mo.image(r["file"], width=360) if r["file"] else mo.md(f"**No image.** {r['error']}"),
                        mo.md(f"**{r['model']}**  \n{orkit.money(r['cost'])} · {r['seconds']:.1f} s" if r["file"] else f"**{r['model']}**")])
             for r in made]
    spent = sum(r["cost"] or 0 for r in made)
    mo.vstack([mo.md(f"## 3. Compare\nJudge quality by eye. This run cost **{orkit.money(spent)}**. Files are in `{out}` "
                     "and every call is in `runs.jsonl`."),
               mo.hstack(cards, wrap=True, justify="start")])
    return


if __name__ == "__main__":
    app.run()
