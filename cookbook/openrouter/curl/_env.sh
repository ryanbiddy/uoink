# Shared by the curl examples: the key check, paths, and two tiny JSON helpers.
# The examples need bash, curl and python (used only to read and build JSON).
: "${OPENROUTER_API_KEY:?Set OPENROUTER_API_KEY first}"
API=${OPENROUTER_BASE_URL:-https://openrouter.ai/api/v1}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# Python prints transcripts and model text. Keep that UTF-8 on Windows too.
export PYTHONUTF8=1

# call <curl arguments>: curl with the OpenRouter headers.
# The usual form is  -H "Authorization: Bearer $OPENROUTER_API_KEY".  Here the key is read
# from standard input instead (-K -), so it never shows up in the process list.
call() {
  curl -sS -K - -H "HTTP-Referer: https://uoink.app" -H "X-Title: Uoink Cookbook" "$@" \
    <<< "header = \"Authorization: Bearer $OPENROUTER_API_KEY\""
}
# mime <image file>: the content type for a data URL
mime() { case "${1##*.}" in png|PNG) echo image/png ;; webp|WEBP) echo image/webp ;; *) echo image/jpeg ;; esac; }
# On Windows "python3" can be a Store stub that does nothing, so test that it runs.
if python3 -c "" >/dev/null 2>&1; then PY=python3; else PY=python; fi

# default <key>: read one value from defaults.json
default() { "$PY" -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))[sys.argv[2]])' "$HERE/defaults.json" "$1" | tr -d '\r'; }
# field <file> <python expression over d>: print one value from a JSON file
field() { "$PY" -c 'import json,sys; d=json.load(open(sys.argv[1], encoding="utf-8")); print(eval(sys.argv[2]))' "$1" "$2" | tr -d '\r'; }
