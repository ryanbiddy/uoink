#!/usr/bin/env bash
# Recipe 05 with curl: the same line through three speech models, timed.
# Usage: bash curl/05_three_models.sh ["line to speak"]
# The Python recipe adds three image models and writes the benchmark table with costs.
set -euo pipefail
source "$(dirname "$0")/_env.sh"
line=${1:-This is Tycho crater. It is around 100 million years old.}
out=$HERE/out/05
mkdir -p "$out"

# One "model voice format" line per model, from defaults.json. Not every model returns mp3.
"$PY" - "$HERE/defaults.json" > "$out/pairs.txt" <<'PY'
import json, sys
for v in json.load(open(sys.argv[1], encoding="utf-8"))["bench_tts"]:
    print(v["model"], v["voice"], v.get("format", "mp3"))
PY

tr -d '\r' < "$out/pairs.txt" | while read -r model voice format; do
  file=$out/curl-$(echo "$model" | tr '/.' '--').$format
  "$PY" - "$model" "$voice" "$line" "$format" > "$out/speech.request.json" <<'PY'
import json, sys
print(json.dumps({"model": sys.argv[1], "voice": sys.argv[2], "input": sys.argv[3], "response_format": sys.argv[4]}))
PY
  # -w prints the status code and how long the whole request took.
  call "$API/audio/speech" -H "Content-Type: application/json" \
    --data-binary "@$out/speech.request.json" -o "$file" \
    -w "$model  HTTP %{http_code}  %{time_total}s  %{size_download} bytes\n"
done
