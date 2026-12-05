#!/usr/bin/env bash
# Recipe 04 with curl: video is an async job. Submit, poll, download.
# Usage: bash curl/04_teaser_clip.sh [frame.jpg]          submit a new job (this costs money)
#        bash curl/04_teaser_clip.sh --resume JOB_ID      keep polling a job you already paid for
# The Python recipe also checks the model's limits, prints an estimate and stops after ten jobs.
set -euo pipefail
source "$(dirname "$0")/_env.sh"
out=$HERE/out/04
mkdir -p "$out"

if [[ ${1:-} == --resume ]]; then
  job=${2:?Pass the job id after --resume}
else
  frame=${1:-$HERE/sample/video/frame.jpg}
  "$PY" - "$frame" "$(default video_model)" "$(mime "$frame")" > "$out/video.request.json" <<'PY'
import base64, json, sys
data = base64.b64encode(open(sys.argv[1], "rb").read()).decode()
print(json.dumps({"model": sys.argv[2], "prompt": "Keep the scene recognizable. Slow, steady camera push in.",
                  "duration": 6, "resolution": "720p", "generate_audio": False,
                  "frame_images": [{"type": "image_url", "frame_type": "first_frame",
                                    "image_url": {"url": "data:" + sys.argv[3] + ";base64," + data}}]}))
PY
  # 1. Submit. The reply is HTTP 202 with a job id, not a video.
  call --fail-with-body "$API/videos" \
    -H "Content-Type: application/json" --data-binary "@$out/video.request.json" -o "$out/submit.curl.json"
  job=$(field "$out/submit.curl.json" 'd["id"]')
  echo "submitted $job (resume with: bash curl/04_teaser_clip.sh --resume $job)"
fi

# 2. Poll every 5 seconds until the job leaves pending / in_progress. Give up after TIMEOUT
#    seconds (default 600) without submitting again: the job keeps running and can be resumed.
start=$SECONDS
while true; do
  # The status carries signed download urls. Drop them before the reply is saved.
  call --fail-with-body "$API/videos/$job" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); d.pop("urls", None); d.pop("unsigned_urls", None); json.dump(d, sys.stdout)' > "$out/status.curl.json"
  status=$(field "$out/status.curl.json" 'd["status"]')
  echo "$((SECONDS - start))s $status $(field "$out/status.curl.json" 'd.get("status_detail") or ""')"
  case $status in
    completed) break ;;
    pending|in_progress) ;;
    *) field "$out/status.curl.json" 'd.get("error")'; exit 1 ;;
  esac
  if (( SECONDS - start >= ${TIMEOUT:-600} )); then
    echo "Still $status. Continue with: bash curl/04_teaser_clip.sh --resume $job" >&2
    exit 1
  fi
  sleep "${POLL_SECONDS:-5}"
done
echo "cost: \$$(field "$out/status.curl.json" '(d.get("usage") or {}).get("cost")')"

# 3. Download the MP4 through the API. This needs the key; the signed urls in the status expire.
call --fail-with-body "$API/videos/$job/content?index=0" -o "$out/teaser.curl.mp4"
echo "$out/teaser.curl.mp4"
