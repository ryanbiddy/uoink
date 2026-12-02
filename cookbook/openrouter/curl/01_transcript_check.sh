#!/usr/bin/env bash
# Recipe 01 with curl: upload audio to /audio/transcriptions as a multipart file.
# Usage: bash curl/01_transcript_check.sh [audio file] [model]
set -euo pipefail
source "$(dirname "$0")/_env.sh"
audio=${1:-$HERE/sample/episode/audio.mp3}
model=${2:-$(default stt_model)}
out=$HERE/out/01
mkdir -p "$out"

call --fail-with-body "$API/audio/transcriptions" \
  -F "file=@\"$audio\"" \
  --form-string "model=$model" \
  --form-string "response_format=json" \
  -o "$out/cloud.curl.json"

field "$out/cloud.curl.json" '"cost $%s for %s seconds of audio" % ((d.get("usage") or {}).get("cost"), (d.get("usage") or {}).get("seconds"))'
field "$out/cloud.curl.json" 'd["text"][:300]'
# The word error rate against Uoink's saved transcript is computed in 01_transcript_check.py.
