"""Compare a cloud transcript with saved Uoink cues for the same audio."""
import argparse
import base64
import difflib
import re
from pathlib import Path

import orkit
import uoink_lib as library


def words(text):
    return re.findall(r"[^\W_]+", text.casefold().replace("'", "").replace("’", ""))


def wer(reference, hypothesis):
    """Levenshtein distance divided by the number of reference words."""
    ref, hyp = words(reference), words(hypothesis)
    if not ref:
        if hyp:
            raise ValueError("WER is undefined for an empty reference.")
        return 0.0
    # Matching ends need no edits. Keep just two rows of the distance table.
    total = len(ref)
    while ref and hyp and ref[-1] == hyp[-1]:
        ref.pop()
        hyp.pop()
    prefix = next((i for i, (a, b) in enumerate(zip(ref, hyp)) if a != b), min(len(ref), len(hyp)))
    ref, hyp = ref[prefix:], hyp[prefix:]
    previous = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        row = [i]
        for j, b in enumerate(hyp, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (a != b)))
        previous = row
    return previous[-1] / total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    library.source_args(parser)
    parser.add_argument("--audio", type=Path, help="audio matching the saved transcript")
    parser.add_argument("--start", type=float, default=0, help="source time where this audio begins")
    parser.add_argument("--seconds", type=float, help="audio length if the provider omits it")
    parser.add_argument("--model", default=orkit.DEFAULTS["stt_model"])
    args = parser.parse_args()
    if args.start < 0 or (args.seconds is not None and args.seconds <= 0):
        parser.error("--start must be nonnegative and --seconds must be positive")
    if args.cues and not (args.item or args.audio):
        parser.error("--cues needs --audio (or --item) so the audio matches the transcript")
    data = library.transcript(args.item, args.cues)
    audio = args.audio or (library.episode_audio(args.item) if args.item else library.SAMPLE / "episode" / "audio.mp3")
    payload = {"model": args.model, "response_format": "json", "input_audio": {
        "format": audio.suffix[1:].lower(), "data": base64.b64encode(audio.read_bytes()).decode("ascii")}}
    out = orkit.OUT / "01"
    cloud, _, seconds = orkit.api("POST", "/audio/transcriptions", payload, recipe="01", model=args.model,
                                  output=out / "cloud.json")
    orkit.save_json(out / "cloud.json", cloud)
    usage = cloud.get("usage") or {}
    length = args.seconds if args.seconds is not None else cloud.get("duration") or usage.get("seconds")
    if length is None:
        # Without a length the whole saved transcript would be scored against a short clip.
        raise ValueError("The model did not report the audio length. Pass --seconds.")
    end = args.start + float(length)
    reference = " ".join(c["text"] for c in data["cues"] if c["start"] < end and
                         (c["end"] > args.start or c["start"] == args.start))
    text = cloud["text"]
    rows = [f"# Transcript check\n\nWER {wer(reference, text):.2%} | {seconds:.2f} s | "
            f"Cost {orkit.money(usage.get('cost'))}\n", "| Uoink | OpenRouter |", "|---|---|"]
    a, b = words(reference), words(text)
    for tag, i, j, k, m in difflib.SequenceMatcher(None, a, b).get_opcodes():
        if tag != "equal":
            before = " ".join(a[i:min(j, i + 12)]) or "(none)"
            after = " ".join(b[k:min(m, k + 12)]) or "(none)"
            rows.append(f"| {before} | {after} |")
        if len(rows) >= 15:
            break
    report = "\n".join(rows) + "\n"
    orkit.save(out / "report.md", report)
    print(report)


if __name__ == "__main__":
    orkit.run(main)
