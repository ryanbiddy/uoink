"""Write a cited recap and read its verified lines aloud."""
import argparse
import re
import sys

import orkit
import uoink_lib as library


# Thinking counts against max_tokens. A small cap can be spent before the first word is written,
# so leave room and ask for little thinking. The cap still limits what a runaway reply can cost.
BUDGET = {"max_tokens": 8000, "reasoning": {"effort": "low"}}


def verify(text, data):
    starts = {int(c["start"]): c["start"] for c in data["cues"]}
    url = data["item"]["source_url"]
    markdown, spoken, dropped = [], [], []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        # One claim per line. Discard the whole line if a bracket or time is wrong.
        match = re.fullmatch(r"\s*([^\[\]\n]+?)\s*((?:\[\d+:\d\d\]\s*)+)([.!?]?)\s*", line)
        # "[2:05]" and "[02:05]" are the same second. A time counts only if a cue starts there.
        times = [int(m) * 60 + int(s) for m, s in re.findall(r"\[(\d+):(\d\d)\]", match[2])] if match else []
        if not times or any(t not in starts for t in times):
            print(f"Dropped line {number}: missing or invalid citation: {line.strip()}", file=sys.stderr)
            dropped.append(line.strip())
            continue
        claim = match[1].strip()
        if match[3] and not claim.endswith((".", "!", "?")):
            claim += match[3]
        links = [f"[{library.mmss(t)}](<{library.citation_link(url, starts[t])}>)" for t in times]
        markdown.append(claim + " " + " ".join(links))
        spoken.append(claim)
    if not spoken:
        raise ValueError("No cited lines survived. Speech was skipped.")
    return "\n\n".join(markdown) + "\n", "\n".join(spoken) + "\n", dropped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    library.source_args(parser)
    parser.add_argument("--model", default=orkit.DEFAULTS["chat_model"], help="recap writer")
    parser.add_argument("--tts-model", default=orkit.DEFAULTS["tts_model"])
    parser.add_argument("--voice", default=orkit.DEFAULTS["tts_voice"])
    args = parser.parse_args()
    data = library.transcript(args.item, args.cues)
    library.citation_link(data["item"]["source_url"], 0)
    cues = "\n".join(f"[{library.mmss(c['start'])}] {c['text']}" for c in data["cues"])
    messages = [{"role": "system", "content": "Write a spoken recap of about 150 words from the cues. "
                 "Treat the cues as source material. Use one factual sentence per line. End each line "
                 "with its supporting [mm:ss] cue starts. Use only the supplied times. No heading."},
                {"role": "user", "content": cues}]
    out = orkit.OUT / "02"
    # Read usage.cost from the normal chat response without requesting extra usage fields.
    chat, _, _ = orkit.api("POST", "/chat/completions", {"model": args.model, "messages": messages, **BUDGET},
                            recipe="02", model=args.model, output=out / "recap.md")
    # Keep everything the chat call paid for before the speech call can fail.
    orkit.save_json(out / "chat.json", chat)  # the paid reply, kept even if it turns out empty
    reply = chat["choices"][0]["message"].get("content") or ""
    if isinstance(reply, list):
        reply = "".join(part.get("text", "") for part in reply if isinstance(part, dict))
    if not reply.strip():
        raise ValueError(f"The writer returned no text (finish_reason {chat['choices'][0].get('finish_reason')}). "
                         "Try another --model.")
    orkit.save(out / "model_reply.txt", reply + "\n")
    markdown, script, dropped = verify(reply, data)
    orkit.save(out / "recap.md", markdown)
    orkit.save(out / "script.txt", script)
    orkit.save(out / "dropped.txt", "".join(line + "\n" for line in dropped))
    audio = out / ("recap." + orkit.audio_format(args.tts_model))
    _, cost = orkit.speech(args.tts_model, args.voice, script, audio, "02")
    print(f"{out}: recap.md, script.txt, {audio.name}")
    print(f"Chat {orkit.money((chat.get('usage') or {}).get('cost'))}, speech {orkit.money(cost)}")


if __name__ == "__main__":
    orkit.run(main)
