#!/usr/bin/env bash
# Recipe 03 with curl: a real frame goes to /images as a reference image.
# Usage: bash curl/03_cover_art.sh [frame.jpg] ["what is being said at this moment"]
set -euo pipefail
source "$(dirname "$0")/_env.sh"
frame=${1:-$HERE/sample/video/frame.jpg}
quote=${2:-This is Tycho crater. It is around 100 million years old.}
out=$HERE/out/03
mkdir -p "$out"

# The reference image travels inside the JSON body as a base64 data URL.
"$PY" - "$frame" "$quote" "$(default image_model)" "$(mime "$frame")" > "$out/image.request.json" <<'PY'
import base64, json, sys
data = base64.b64encode(open(sys.argv[1], "rb").read()).decode()
prompt = ("Turn the reference frame into a striking 16:9 cover image. Keep the subject and framing "
          "recognizable. Do not add text or lettering.\nWhat is being said at this moment: " + sys.argv[2])
print(json.dumps({"model": sys.argv[3], "prompt": prompt, "aspect_ratio": "16:9",
                  "response_format": "b64_json",
                  "input_references": [{"type": "image_url",
                                        "image_url": {"url": "data:" + sys.argv[4] + ";base64," + data}}]}))
PY
call --fail-with-body "$API/images" \
  -H "Content-Type: application/json" --data-binary "@$out/image.request.json" -o "$out/image.curl.json"

# The image comes back as base64 in data[0].b64_json.
cd "$HERE"
"$PY" - "$out/image.curl.json" "$out/cover.curl.png" <<'PY'
import base64, json, sys
from pathlib import Path
from orkit import save_image
d = json.load(open(sys.argv[1], encoding="utf-8"))
image = d["data"][0].get("b64_json")
if not image:
    sys.exit("No b64_json in the reply. The Python recipe also handles replies that carry a url.")
print(save_image(Path(sys.argv[2]), base64.b64decode(image, validate=True)))
print("cost $%s" % (d.get("usage") or {}).get("cost"))
PY
