# Uoink × OpenRouter cookbook

Turn a saved podcast into a one-minute audio recap. Open the Markdown beside the MP3 and click a timestamp to hear the source. Four more recipes compare transcripts, make cover art, animate a frame and compare models.

## 60-second quickstart

From the repository root, run `cd cookbook/openrouter`. Use Python 3.11 or later. If your interpreter is named `python3`, substitute it in the commands below.

Set your OpenRouter key for this terminal. Bash can read it without echoing it.

```bash
read -rsp 'OpenRouter key: ' OPENROUTER_API_KEY
echo
export OPENROUTER_API_KEY
```

PowerShell can prompt for the key too.

```powershell
$env:OPENROUTER_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'OpenRouter key' -AsSecureString)).Password
```

```sh
python 02_cited_recap.py
```

Open `out/02/recap.mp3` and `out/02/recap.md`. The command prints the chat and speech costs. With no item ID the recipes read the two saved items in `sample/`: a podcast episode (`episode/cues.json`, `episode/audio.mp3`) and a video with a pinned moment (`video/cues.json`, `video/pin.json`, `video/frame.jpg`). These runs need no Uoink installation. See [sample/SOURCE.md](sample/SOURCE.md) for where the sample comes from. To preview the video request, run `python 04_teaser_clip.py --dry-run`. With a key it reads the live price list. Without one it prints the request offline.

## Recipes

| Run with Python | What it sends | What to open |
|---|---|---|
| [01_transcript_check.py](01_transcript_check.py) | Audio for transcription. The word comparison runs locally. | `out/01/report.md` and `cloud.json` |
| [02_cited_recap.py](02_cited_recap.py) | Timed cues for the writer, then the checked script for speech | `out/02/recap.md`, `script.txt`, `recap.mp3`, plus `model_reply.txt` and `dropped.txt` |
| [03_cover_art.py](03_cover_art.py) | A frame and the words around a pin. Add `--with-text` to allow lettering. | `out/03/cover` with a PNG, JPG or WebP suffix, and `prompt.txt` |
| [04_teaser_clip.py](04_teaser_clip.py) | A first frame and a motion prompt for a silent clip | `out/04/teaser.mp4` and the status history in `job.json` |
| [05_three_models.py](05_three_models.py) | One image prompt and frame for three models, then one spoken line for three voices | `out/05/benchmark.md`, `benchmark.json` and the media files |
| [06_edit_bench.py](06_edit_bench.py) | The same edit and reference image to each image model | `out/06/benchmark.md`, `results.json` and the images |
| [07_new_model.py](07_new_model.py) | A sample chosen for the model's media type | `receipt.md` and the media in `out/07/<model slug>/` |
| [08_explainer.py](08_explainer.py) | Runs ffmpeg on the saved audio, stills and optional opening clip | `out/08/explainer.mp4` and `explainer.vtt` when a script is present |

Each script supports `--help`.

## Compare image editors

Run `python 06_edit_bench.py --only visor --dry-run` to see which models can take a reference image, their prices and how many edits are left. Remove `--dry-run` to buy one edit per eligible model for that task. Pass `--tasks PATH` to use your own tasks file. Put the images beside it, as in [the sample task list](sample/edits/tasks.json).

Open the images in `out/06/visor/` to judge the edits. The tables in `out/06/benchmark.md` use receipt costs and elapsed seconds. Rerun after a decode or download fails to recover the edit from its saved reply. If the service rejected the request, a rerun tries that pair again. Use `--force` to repeat a paid comparison.

## Try a newly listed model

Run `python 07_new_model.py --newest` to see the ten newest media models for free. Add a kind such as `speech` to narrow the list. Copy an ID and run `python 07_new_model.py MODEL_ID --dry-run` to see the test and its pricing. Remove `--dry-run` to try it. An image model gets one text prompt and, if supported, one reference edit. Speech and transcription each get one call.

Video prints an estimate and waits for `--yes-video`. An interrupted run picks up from its saved submission ID. Open `receipt.md` beside the output in `out/07/<model slug>/` for the calls, times, costs and commands.

## Make a voiced explainer

Run `python 08_explainer.py` after making the recap and at least one image. It uses up to eight benchmark images in file name order, or the cover from 03. The teaser from 04 plays first when present. Pass `--no-clip` to skip it. Narration and captions start with the first still. The source links for the narration are in `out/02/recap.md`.

Open `out/08/explainer.mp4` and load the adjacent VTT as a subtitle track. Use `--images` to choose the stills in order, or `--size 1080x1920` for portrait video. The render needs ffmpeg and ffprobe on PATH and makes no API calls. Use `--dry-run` to print the command or `--force` to replace an existing render.

## The same calls with curl

Each of the first six recipes has a plain [curl version](curl/) that makes the same API calls, so you can read the raw requests. Run one with `bash curl/01_transcript_check.sh`. They need Bash, curl and Python, which they use only to build and read JSON. Recipes 01 to 04 take a file as their first argument and fall back to the sample; 05 takes the line to speak. Their outputs sit beside the Python outputs with `curl` in the name. The scripts hand the key to curl on standard input (`-K -`) so it does not show in the process list; the usual `-H "Authorization: Bearer $OPENROUTER_API_KEY"` works the same way.

- 01 uploads the audio as a multipart file. The Python version sends base64 in JSON.
- 02 shows the chat call, the speech call and the cost lookup. Only the Python version checks the citations.
- 04 shows the submit, the polling loop and the download, with `--resume JOB_ID`. It stops polling after `TIMEOUT` seconds (default 600) and prints the resume command. It does not have the ten-job guard.
- 05 times three speech models. The Python version adds the image models and the cost table.
- 06 makes one edit. Run `bash curl/06_edit_bench.sh frame.jpg "Change the visor to silver." MODEL_ID`. Its default image and instruction come from the first sample task. It saves the response and image under `out/06/curl/`. Rerun to finish saving an image from its cached bytes. If the provider sent only a signed link and the download failed, the script discards the link. Put `--force` first to buy the edit again.
- The curl versions do not write receipts to `runs.jsonl`.

## Read a saved item

Run `uoink cues --limit 10` and copy an item ID. You can also browse with `uoink recent` or search with `uoink search "your words"`. Pass the ID to any recipe with `--item`.

```sh
python 02_cited_recap.py --item ITEM_ID
python 03_cover_art.py --item ITEM_ID --at 93
python 04_teaser_clip.py --item ITEM_ID --duration 6 --resolution 720p --prompt "Slow orbit around the subject."
```

The cover uses the first saved pin. Without a pin, it starts at the first cue. Use `--at` to choose another second. The prompt quotes the words spoken within about 12 seconds of that moment. The frame comes from the nearest saved screenshot. To extract one yourself, run `python frame.py source.mp4 --at 93 --output frame.jpg` and pass `--frame frame.jpg`. For recipes 01 to 07, only frame extraction needs ffmpeg on PATH.

`--cues`, `--audio` and `--frame` select files directly in recipes that use them. A cues file uses the JSON envelope printed by `uoink cues ITEM_ID`. Reading by ID follows every page. Recipe 01 reuses the saved podcast audio. If its episode row exists but the file is missing, Uoink's download tool fetches it again.

For an excerpt, give 01 its starting second in the original recording and its length. For example, `--audio excerpt.mp3 --start 90 --seconds 20` compares the file with cues that overlap seconds 90 through 110. Cut at cue boundaries when possible. Word error rate counts substitutions, deletions and insertions against the saved words. Both transcripts can contain errors.

Recipe 02 drops a line if its citation is missing or if any timestamp on the line fails to match a cue start. Dropped lines are printed and saved to `out/02/dropped.txt`, and the files are written before the speech call so a failed speech call does not waste the chat call. Times use whole seconds. Links open two seconds early. Click through to check that the cue supports the wording. The [agent skill](agent/SKILL.md) and [paste-in prompt](agent/PROMPT.md) apply that check to the latest saved podcast.

## Choose a model

```sh
python orkit.py models speech
python orkit.py models transcription
python orkit.py models image --json
python orkit.py models video
python orkit.py models chat
```

Each command reads the current OpenRouter list. Speech records include voices, transcription records list supported output formats, and video records include durations, resolutions and price keys. Speech lists omit prices. For image prices, use the endpoint path in the image model record.

[defaults.json](defaults.json) holds the starting choices. Pass an ID from today's list with `--model`. For 02, this selects the writer. Use `--tts-model` and `--voice` for its voice. For 05, pass three image IDs after `--model`, three speech IDs after `--tts-model` and their matching names after `--voice`. Recipe 05 writes each result to `benchmark.json` before the next trial, including failures. A rerun skips recorded pairs with the same inputs. If a successful row has lost its media file, the recipe buys that output again. Pass `--force` to repeat the selected comparisons, including failed calls.

## Costs and video limits

Every OpenRouter request adds a receipt to `runs.jsonl`, including model reads, polls and failed requests. The receipt records wall time, the endpoint, model, output path, generation ID and cost in USD when known. Speech returns MP3 bytes. The cookbook looks up the generation ID for up to 20 seconds. A missing price appears as `null`. The request time for speech excludes the price lookup.

Video prints the model's price keys and an estimate before submitting. When the units or resolution do not match, it prints `see pricing_skus`. The guard counts video POST attempts in this cookbook's receipt file. After ten, another submission requires `--yes-more-video`. Use the printed ID to resume polling a clip you have already submitted.

```sh
python 04_teaser_clip.py --resume VIDEO_ID --timeout 600
```

Polling runs every five seconds. The final poll carries the reported video cost. If you resume a completed clip, the same cost can appear again under its generation ID.

## Offline tests

From the repository root, run `python -m unittest discover -s cookbook/openrouter/tests -v`. The tests set `OPENROUTER_BASE_URL` to a temporary loopback server. This variable is a test hook.

## What differs by model

The recipes read each model's live record before they send a request, because the same field is not accepted everywhere.

- The Python image recipes ask for PNG only when the model lists `output_format` and its advertised values allow PNG. The curl examples use the model's default format.
- Speech: the recipes ask for MP3 where the model lists it and WAV where it does not. With no `response_format` the reply is raw PCM.
- Chat: thinking counts against `max_tokens`. Recipe 02 leaves room and asks for low reasoning effort, and it stops with a clear message if the reply is empty.
- Video: start from a frame without lettering. Text in the first frame tends to come back changed.

## Interactive notebook

1. Install marimo with `pip install marimo` from the cookbook folder.
2. `marimo run launch_kit.py` opens the app. `marimo edit launch_kit.py` shows the code.
3. Pick a saved item or try the sample offline. Use **Join lines** to pick up to four caption lines at once.
4. Choose a quote card, thumbnail or story card. Edit the instruction and use your photo or the sample frame.
5. Pick models and press **Make the images** to pay for one request per model. Compare the images, times and costs below.
