# Verify a Uoink change

Follow the changed action through to the saved result. Record the commit, OS,
[CLI exit code](docs/cli.md), JSON outcome and what a fresh process could reopen.
Keep source, installed and live results separate. Report any gap to the
[reviewer](REVIEW.md).

## Start in a disposable library

Run `python scripts/run_tests.py` first. It sets up its own Python, library and
port. [AGENTS.md](AGENTS.md) says when to add `--full` and lists focused tests.
Follow the [CI workflow](.github/workflows/ci.yml) for the other jobs your change
affects (`backend-static`, `doc-accuracy`). Keep automated tests offline.

For the live test below, or any server import outside that command, use a clean
Python 3.11 with `requirements-test.txt` installed. Run this Windows PowerShell
setup from the checkout root and repeat it for each separate run.

```powershell
git rev-parse HEAD
$env:PYTHONOPTIMIZE = '0'
$env:UOINK_ISOLATED_PROFILE = python -c "import tempfile; print(tempfile.mkdtemp())"
$env:UOINK_ISOLATED_PORT = python -c "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])"
if (!$env:UOINK_ISOLATED_PROFILE -or !$env:UOINK_ISOLATED_PORT -or $env:UOINK_ISOLATED_PORT -eq 5179) { throw 'Check isolation' }
$env:UOINK_USAGE_SHARING = '0'
$env:UOINK_DISABLE_AVAILABILITY_CHECK = '1'
$root = $env:UOINK_ISOLATED_PROFILE
$status = python uoink_cli.py status | ConvertFrom-Json
if (!$status.ok -or $status.data_dir -ne $root) { throw 'Wrong library' }
```

## Interrupt a long capture and recover both shelves

Tested on Windows PowerShell 5.1 with Python 3.13. The live test adds
yt-dlp to the CI dependencies. This run used 2026.12.12, newer than the
[installer pin](requirements-installer-lock.txt) at `034d5108`. Keep this
shell open through the retry. The block stops the new worker when the
course title appears.

```powershell
python -m pip install yt-dlp==2026.12.12
$url = 'https://www.youtube.com/watch?v=rfscVS0vtbw'
python uoink_cli.py queue add $url --captions-only --shelf Proof
python uoink_cli.py queue add $url --captions-only --shelf Second
$p = Start-Process python -ArgumentList uoink_cli.py,queue,run -WindowStyle Hidden -PassThru `
    -RedirectStandardError "$root/run.log" -RedirectStandardOutput "$root/result.json"
$until = (Get-Date).AddSeconds(60)
while (!$p.HasExited -and (Get-Date) -lt $until) {
    if (Select-String 'Uoinking .*Learn Python' "$root/run.log" -Quiet) { break }
    Start-Sleep -Milliseconds 100
}
if ($p.HasExited -or (Get-Date) -ge $until) { throw 'Missed interruption' }
$p.Kill()
$p.WaitForExit()
python uoink_cli.py has $url --complete
$LASTEXITCODE
(python uoink_cli.py queue --all | ConvertFrom-Json).queue | Format-List pending_id,status,shelves,result
```

Expect `queued` then `already_queued` with the same pending ID. After the
stop, `has` should exit 3 with no saved item. The queue should still show one
`running` row with both shelves. If the save finished first, start over
in a fresh profile. Otherwise restart the worker and let it wait if
YouTube requests are paced.

```powershell
python uoink_cli.py queue run
$LASTEXITCODE
(python uoink_cli.py queue --all | ConvertFrom-Json).queue | Format-List pending_id,status,shelves,result
python uoink_cli.py has $url --complete
python uoink_cli.py get rfscVS0vtbw | ConvertFrom-Json | Select-Object item_id,source_link
(python uoink_cli.py search 'constructive criticism' | ConvertFrom-Json).hits | Format-List item_id,{$_.passage.end}
```

Expect `queue run` to exit 0 and one `succeeded` row with the original
pending ID. In the `has` output, look for one complete item with `Proof`
and `Second` in `results[0].items[0].shelves`. Check that `get` returns the
requested URL and the search hit names `rfscVS0vtbw` with end time 16012.

## Check the words through the last cue

Compare the saved JSON with a separate download of this course's English
track. A `complete` flag alone can miss a cutoff. This comparison is specific
to this track. Silence in another video can be legitimate.

```powershell
python -m yt_dlp --ignore-config --skip-download --write-subs --sub-langs en --sub-format vtt -o "$root/source.%(ext)s" $url
@'
import json, os
from pathlib import Path
p = Path(os.environ["UOINK_ISOLATED_PROFILE"])
f, = (p / "output").rglob("Learn*.json")
j = json.loads(f.read_text(encoding="utf8"))
def sec(t):
    h,m,s = t.split(":")
    return int(h)*3600 + int(m)*60 + float(s)
v = (p / "source.en.vtt").read_text(encoding="utf8")
src = []
for block in v.strip().split("\n\n"):
    if " --> " in block:
        times, *words = block.splitlines()
        a,b = map(sec, times.split(" --> "))
        src.append((a, min(b,j["duration_seconds"]), " ".join(words)))
saved = [(c["start"],c["end"],c["text"]) for c in j["transcript"]]
assert j["video_id"] == "rfscVS0vtbw" and j["duration_seconds"] == 16012
assert saved == src and len(saved) == 2935 and saved[0][0] == 0 and saved[-1][1] == 16012
print(len(saved), saved[0][0], saved[-1][1])
'@ | python -
if ($LASTEXITCODE) { throw 'Check caption differences' }
```

At `034d5108` the result was `2935 0.0 16012.0` (4:26:52). The source's
last cue ended at 16012.32, so the comparison caps cue ends at the stored
duration. If the source changes, inspect the difference before updating
the example.

## Known failing or unverified

- **False completion reproduced on `034d5108`.** An offline downloader
  fixture returned success with four cues ending at 39 seconds for a
  1,800-second source. Re-adding gave `already_saved` and `queue retry 1`
  returned `changed: 0`. After a direct light save, `has --complete` exited
  0 with `completeness: complete` and `missing: []`. The saved JSON and
  search still ended at 39 seconds.
- At `034d5108`, `python uoink_cli.py capture https://x.com/SpaceX/status/2108825295310475381 --full --shelf Flight`
  exited 1 with `ok: false`, `code: fetch_failed`, `X returned HTTP 403.`
  The shelf lookup returned `saved: false`, `items: []`. The post fetch
  failed before video capture. No video or transcript was verified.
  A text save with `partial: true` would also leave video unproven.
  With the X embed fallback and yt-dlp's default X lookup, the same link saves
  its post and its 26-second video (`ok: true`, `partial: false`). That run was
  a light save without `--full`, on Windows only.
- On unchanged `034d5108`, Windows Python 3.13 in a virtual environment
  gave `4 failed, 14118 passed, 248 skipped, 1 xfailed`. The helper PID
  differed from the launcher PID, two `whole_helper_relaunch` checks failed
  and `registered_child_lifetime` reported an occupied port. Those four
  tests passed on a standalone Python 3.11 rerun. The full suite wasn't
  rerun on 3.11.
