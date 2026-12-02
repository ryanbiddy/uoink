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
"$PY" - "$frame" "$instruction" "$model" "$(mime "$frame")" > "$request" <<'PY'
import base64, json, sys
data = base64.b64encode(open(sys.argv[1], "rb").read()).decode()
prompt = "Edit the reference image. Change only what is asked and keep everything else the same. " + sys.argv[2]
print(json.dumps({"model": sys.argv[3], "prompt": prompt, "output_format": "png", "response_format": "b64_json",
                  "input_references": [{"type": "image_url", "image_url": {"url": "data:" + sys.argv[4] + ";base64," + data}}]}))
PY
id=$("$PY" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest()[:20])' "$request" | tr -d '\r')
out=$out/$id
mkdir -p "$out"
mv "$request" "$out/edit.request.json"
reply=$out/edit.curl.json
# A completed transfer may still have the temporary name after an interruption.
if [[ -s $reply.tmp ]]; then
  if "$PY" -m json.tool "$reply.tmp" >/dev/null; then
    mv "$reply.tmp" "$reply"
  elif [[ $force == 0 ]]; then
    echo "Incomplete reply at $reply.tmp. Use --force to retry." >&2
    exit 1
  fi
fi
if [[ $force == 1 || ! -s $reply ]]; then
  call --fail "$API/images" -H "Content-Type: application/json" \
    --data-binary "@$out/edit.request.json" -o "$reply.tmp"
  mv "$reply.tmp" "$reply"
fi

cd "$HERE"
"$PY" - "$reply" "$out/edit.curl.png" <<'PY'
import base64, json, sys
from pathlib import Path
from orkit import image_bytes, save, save_json

reply, output = map(Path, sys.argv[1:])
body = json.loads(reply.read_bytes())
image = image_bytes(body)
save(output, image)
if any("url" in row for row in body["data"]):
    for row in body["data"]:
        row.pop("url", None)
    body["data"][0]["b64_json"] = base64.b64encode(image).decode()
    save_json(reply, body)
print("cost $%s" % (body.get("usage") or {}).get("cost"))
PY
echo "$out/edit.curl.png"
