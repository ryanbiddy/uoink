#!/usr/bin/env bash
# Make one edit. Usage: bash curl/06_edit_bench.sh [--force] [image] ["instruction"] [model]
set -euo pipefail
source "$(dirname "$0")/_env.sh"
force=0
if [[ ${1:-} == --force ]]; then force=1; shift; fi
tasks=$HERE/sample/edits/tasks.json
frame=${1:-$HERE/sample/edits/$(field "$tasks" 'd["tasks"][0]["image"]')}
instruction=${2:-$(field "$tasks" 'd["tasks"][0]["instruction"]')}
model=${3:-$(field "$HERE/defaults.json" 'd["edit_models"][0]')}
out=$HERE/out/06/curl
mkdir -p "$out"

# Use the request contents to find the same edit on a second run.
request=$(mktemp "$out/request.XXXXXX")
id=$("$PY" - "$request" "$frame" "$instruction" "$model" "$(mime "$frame")" <<'PY' | tr -d '\r'
import base64, hashlib, json, os, sys
from pathlib import Path
request, frame, instruction, model, mime = sys.argv[1:]
data = base64.b64encode(Path(frame).read_bytes()).decode()
prompt = "Edit the reference image. Change only what is asked and keep everything else the same. " + instruction
body = {"model": model, "prompt": prompt, "response_format": "b64_json",
        "input_references": [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}]}
# Keep the old folder ID so saved edits still resume. The POST uses the model's default format.
legacy = {"model": model, "prompt": prompt, "output_format": "png", **body}
print(hashlib.sha256((json.dumps(legacy) + os.linesep).encode()).hexdigest()[:20])
Path(request).write_text(json.dumps(body) + "\n", encoding="utf-8")
PY
)
out=$out/$id
mkdir -p "$out"
mv "$request" "$out/edit.request.json"
reply=$out/edit.curl.json
cd "$HERE"
# Older versions saved curl's transfer here before moving it to the cache.
if [[ -s $reply.tmp ]]; then
  if "$PY" -m json.tool "$reply.tmp" >/dev/null 2>&1; then
    mv "$reply.tmp" "$reply"
  else
    if [[ -s $reply ]]; then
      rm -f "$reply.tmp"
    elif [[ $force == 0 ]]; then
      echo "Incomplete transfer" > "$reply.tmp"
      echo "Incomplete transfer. Use --force to buy this edit again." >&2
      exit 1
    fi
  fi
fi

if [[ -s $reply ]]; then
  # Finish or scrub a saved transfer even if a forced replacement later fails.
  status=0
  "$PY" -m curl.image_reply "$out/edit.curl.png" "$reply" --resume || status=$?
  if [[ $force == 0 ]]; then exit "$status"; fi
fi
# A crash during the POST leaves a warning without saving a partial signed URL.
echo "Incomplete transfer" > "$reply.tmp"
call --fail "$API/images" -H "Content-Type: application/json" --data-binary "@$out/edit.request.json" |
  "$PY" -m curl.image_reply "$out/edit.curl.png" "$reply"
rm -f "$reply.tmp"
