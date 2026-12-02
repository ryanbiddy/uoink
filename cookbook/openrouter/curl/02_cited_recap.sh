#!/usr/bin/env bash
# Recipe 02 with curl: a chat model writes a cited recap, then /audio/speech reads it.
# Usage: bash curl/02_cited_recap.sh [cues.json from `uoink cues ITEM_ID`]
# This shows the API calls. The Python recipe also checks every [mm:ss] against the cues.
set -euo pipefail
source "$(dirname "$0")/_env.sh"
cues=${1:-$HERE/sample/episode/cues.json}
out=$HERE/out/02
mkdir -p "$out"

# 1. Build the chat request: every cue becomes "[mm:ss] text".
"$PY" - "$cues" "$(default chat_model)" > "$out/chat.request.json" <<'PY'
import json, sys
cues = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["cues"]
lines = "\n".join("[%02d:%02d] %s" % (c["start"] // 60, c["start"] % 60, c["text"]) for c in cues)
system = ("Write a spoken recap of about 150 words from the cues. One factual sentence per line. "
          "End each line with its supporting [mm:ss] cue starts. Use only the supplied times. No heading.")
print(json.dumps({"model": sys.argv[2], "max_tokens": 8000, "reasoning": {"effort": "low"},
                  "messages": [{"role": "system", "content": system},
                                                      {"role": "user", "content": lines}]}))
PY
call --fail-with-body "$API/chat/completions" \
  -H "Content-Type: application/json" --data-binary "@$out/chat.request.json" -o "$out/chat.curl.json"
field "$out/chat.curl.json" 'd["choices"][0]["message"].get("content") or ""' > "$out/recap.curl.txt"
echo "chat cost: \$$(field "$out/chat.curl.json" '(d.get("usage") or {}).get("cost")')"

# 2. Strip the [mm:ss] marks and voice the script. Ask for mp3: the default format is raw PCM.
"$PY" - "$out/recap.curl.txt" "$(default tts_model)" "$(default tts_voice)" > "$out/speech.request.json" <<'PY'
import json, re, sys
script = re.sub(r"\s*\[\d+:\d\d\]", "", open(sys.argv[1], encoding="utf-8").read())
print(json.dumps({"model": sys.argv[2], "voice": sys.argv[3], "input": script, "response_format": "mp3"}))
PY
call --fail-with-body "$API/audio/speech" \
  -H "Content-Type: application/json" --data-binary "@$out/speech.request.json" \
  -D "$out/speech.headers.txt" -o "$out/recap.curl.mp3"

# 3. Speech returns bytes, so the cost comes from the generation record.
#    The record can take a few seconds to appear, so try a few times.
gen=$(tr -d '\r' < "$out/speech.headers.txt" | awk -F': *' 'tolower($1) == "x-generation-id" { print $2; exit }')
if [[ -n $gen ]]; then
  for _ in 1 2 3 4 5 6 7 8; do
    sleep 3
    if call -f "$API/generation?id=$gen" -o "$out/speech.generation.json" 2>/dev/null; then
      echo "speech cost: \$$(field "$out/speech.generation.json" '(d.get("data") or {}).get("total_cost")')"
      break
    fi
  done
fi
echo "$out/recap.curl.mp3"
