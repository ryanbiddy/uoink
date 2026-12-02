"""Pick a saved line and compare image models on a quote card, thumbnail or story card."""
import marimo

__generated_with = "0.26.0"
app = marimo.App(width="medium", app_title="Launch kit")


@app.cell
def _():
    import os

    import marimo as mo

    import kit
    import orkit
    import uoink_lib as library
    from media_models import error_message, takes_reference

    return error_message, kit, library, mo, orkit, os, takes_reference


@app.cell
def _(mo, os):
    ready = bool(os.getenv("OPENROUTER_API_KEY"))
    mo.md(
        "# Launch kit\n"
        "Uoink saved the video and supplies the exact words with their timestamps. Pick a line, "
        "then compare the same image edit across models on OpenRouter.\n\n"
        + ("Each image request can cost money." if ready else
           "You can try the sample offline. Set `OPENROUTER_API_KEY` and restart to make images.")
    )
    return (ready,)


@app.cell
def _(error_message, library, mo):
    _notice = ""
    try:
        _saved = {f"{(r.get('title') or r['id'])[:80]} ({r['id']})": r["id"] for r in library.saved()}
    except (ValueError, OSError, KeyError, TypeError) as exc:
        _saved = {}
        _notice = f"Could not list saved items. {error_message(exc)}"
    # Open on the newest saved item. The bundled sample is the fallback for a computer with no Uoink library.
    item = mo.ui.dropdown({**_saved, "Bundled sample": ""}, value=next(iter(_saved), "Bundled sample"),
                          label=f"Saved item ({len(_saved)} from your Uoink library)", full_width=True)
    join = mo.ui.slider(1, 4, value=1, show_value=True, label="Join lines")
    mo.vstack([item, mo.md(_notice), join] if _notice else [item, join])
    return item, join


@app.cell
def _(item, library, mo):
    try:
        data = library.transcript(item.value or None, kind="video")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        mo.stop(True, mo.md(f"**Uoink could not read this item.** {exc}"))
    return (data,)


@app.cell
def _(data, join, kit, mo):
    try:
        _id = data["item"]["id"]
        _title = data["item"].get("title") or _id
        _rows = kit.caption_rows(data["cues"], join.value)
    except (ValueError, KeyError, TypeError) as exc:
        mo.stop(True, mo.md(f"**Uoink could not read this item.** {exc}"))
    lines = mo.ui.table(_rows, selection="single", page_size=8, hidden_columns=["start"],
                        label="Pick a line for the asset")
    mo.vstack([mo.md(f"## 1. What was said\n**{_title}** · {len(_rows)} lines"), lines])
    return (lines,)


@app.cell
def _(data, kit, lines, mo):
    picked = lines.value[0] if lines.value else None
    _text = "Pick a line above."
    if picked:
        _link = kit.citation(picked, data["item"].get("source_url"))
        _time = picked["time"]
        _source = f"[{_time}]({_link})" if _link else f"{_time} (no source link)"
        _text = f"“{picked['line']}” · {_source}"
    mo.md(_text)
    return (picked,)


@app.cell
def _(kit, mo):
    asset = mo.ui.dropdown(list(kit.ASSETS), value="Quote card, square", label="Asset")
    photo = mo.ui.file(max_size=kit.PHOTO_LIMIT, label="Photo (optional, PNG, JPEG or WebP, up to 10 MiB)")
    mo.vstack([mo.md("## 2. The asset"), mo.hstack([asset, photo], justify="start")])
    return asset, photo


@app.cell
def _(mo):
    drafts = {}
    last_run, set_last_run = mo.state(None)
    button_slot, set_button_slot = mo.state(0, allow_self_loops=True)
    return button_slot, drafts, last_run, set_button_slot, set_last_run


@app.cell
def _(asset, data, drafts, kit, mo, picked):
    _key = (data["item"]["id"], asset.value, picked["start"], picked["line"]) if picked else None
    _prompt = drafts.get(_key, kit.instruction(asset.value, picked)) if picked else ""
    instruction = mo.ui.text_area(value=_prompt, disabled=not picked, full_width=True, rows=5,
                                  debounce=False, label="Instruction sent to each model",
                                  on_change=lambda text: drafts.update({_key: text}))
    instruction
    return (instruction,)


@app.cell
def _(error_message, mo, orkit, ready, takes_reference):
    _reason = ""
    try:
        _listed = orkit.models("image") if ready else []
    except (OSError, RuntimeError, ValueError, SystemExit) as exc:
        _listed = []
        _reason = f"Could not load the image models. {error_message(exc)}"
    editors = {m["id"]: m for m in _listed if takes_reference(m)}
    models = mo.ui.multiselect(sorted(editors), value=[m for m in orkit.DEFAULTS["edit_models"] if m in editors],
                               label="Models", full_width=True)
    mo.vstack([models, mo.md(_reason)]) if _reason else models
    return editors, models


@app.cell
def _(asset, button_slot, editors, instruction, kit, mo, models, photo, picked, ready, set_button_slot, set_last_run):
    _selected = [editors[mid] for mid in models.value]
    _prompt = instruction.value
    _ratio = kit.ASSETS[asset.value][0]
    _photo = photo.value[0].contents if photo.value else None
    _reason = ""
    if not ready:
        _reason = "Making images needs an OpenRouter key."
    elif not picked:
        _reason = "Pick a transcript line first."
    elif not _selected:
        _reason = "Pick at least one model."
    elif not _prompt.strip():
        _reason = "Enter an instruction first."
    if _photo is not None:
        try:
            kit.photo_suffix(_photo)
        except ValueError as exc:
            _reason = str(exc)

    _slot = button_slot()

    def _submit(clicked):
        if clicked and not _reason and button_slot() == _slot:
            set_button_slot(1 - _slot)
            set_last_run(kit.make_images(_selected, _prompt, _ratio, _photo))

    # Marimo reuses IDs by position. A queued click still targets the previous slot.
    _buttons = [mo.ui.run_button(label="Make the images", disabled=bool(_reason),
                                 on_change=_submit if slot == _slot else None) for slot in range(2)]
    go = _buttons[_slot]
    mo.vstack([go, mo.md(_reason or f"This sends one paid request per model ({len(_selected)} selected).")])
    return


@app.cell
def _(kit, last_run, mo):
    _result = last_run()
    mo.stop(_result is None)
    _out, _rows = _result
    _cards = []
    for _row in _rows:
        _image = mo.image(_out / _row["file"], width=360) if _row["file"] else mo.md(f"**No image.** {_row['error']}")
        _cards.append(mo.vstack([_image, mo.md(f"**{_row['model']}**  \n"
                                               f"{kit.money(_row['cost'])} · {_row['seconds']:.1f} s")]))
    mo.vstack([mo.md(f"## 3. Last run\nReported cost **{kit.reported_total(_rows)}**. Files are in `{_out}`."),
               mo.hstack(_cards, wrap=True, justify="start")])
    return


if __name__ == "__main__":
    app.run()
