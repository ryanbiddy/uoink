# Uoink Installers — Build Guide

## Quick start (Windows)

```powershell
# From the repo root, on Windows with PowerShell 5.1 or later:
.\build.ps1
```

The script downloads and caches the pinned runtime dependency set under
`build\cache\`, stages the install layout, and compiles
`build\Uoink-Setup-<VERSION>.exe`.

NLTK comes from PyPI at the version pinned in `requirements-installer-lock.txt`
(upstream 3.10.4, which includes the path-policy fixes the earlier local patch
backported). The build no longer uses the wheel under `vendor/nltk-pathsec`; that
folder is kept for reference only.

To wipe everything and rebuild from scratch:

```powershell
.\build.ps1 -Clean
```

## Build an unsigned installer on GitHub

Open **Actions > Windows installer > Run workflow** and select the branch.
Pushing a `v*` tag also starts a build. Pull requests to `main` run it when
they change the workflow, `build.ps1`, files under `installer/`,
`requirements-installer-lock.txt` or the two update checks below.

The Windows runner verifies the [Inno Setup 6.7.3 download](https://github.com/jrsoftware/issrc/releases/tag/is-6_7_3)
by SHA-256 and passes that compiler to `build.ps1 -IsccPath`. The build checks
cached downloads again and compares the staged Python packages with the lock.
Then `scripts/check_windows_update.py` updates the published 3.21.0 on the
runner while an AI app is connected, and `tests/test_update_swap.py` stops an
update at each awkward moment.

`installer/write_payload.py` lists every staged file with its size in
`payload.txt`. Setup checks its copy against that list and saves the names as
`.installed-files`, so an uninstall removes those files and no others.
The job has read access to the repository and needs no signing credentials.
It never creates or updates a release.

Download `uoink-windows-unsigned-<commit>` from the run within 14 days. On a
pull request the commit is GitHub's test merge. Extract the archive and run
this in its folder before testing the installer.

```powershell
$expected, $file = (Get-Content SHA256SUMS.txt -Raw).Trim() -split '  ', 2
if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $expected) {
    throw 'Installer checksum mismatch'
}
```

Compare `dependencies.txt` for package names and versions and
`staged-files.sha256` for relative paths and file contents. Matching lists
alone don't prove two installers are byte-identical. Compare the installer
hashes too. Only test builds from trusted revisions in an isolated install.

## Windows build prerequisites

You need both of these installed on the Windows build machine:

- **Inno Setup 6** — <https://jrsoftware.org/isdl.php>. The default install path (`C:\Program Files (x86)\Inno Setup 6`) is auto-detected, otherwise put `ISCC.exe` on `PATH`.
- **PowerShell 5.1+** — ships with Windows 10/11.

You do *not* need a system Python installed; the build downloads and uses an embeddable Python distribution exclusively.

## macOS status

There is no working macOS build command or `.dmg` artifact. `build-mac.sh` is
an incomplete scaffold: its Mac-only build, signing, notarization, and
packaging steps are marked `TODO(mac)`, and the script finishes by stating
that it produced no artifact. Do not use it to prepare an install.

See [mac-install.md](mac-install.md) for the current user-facing status.
[MAC-BUILD-PLAN.md](MAC-BUILD-PLAN.md) records the verified gaps, required Mac
hardware and signing setup, and the remaining implementation work.

## Architecture: why Python embeddable + Inno Setup

The original packaging review considered two options. The current Windows
installer uses **Option B (Python embeddable + Inno Setup)**.

| Concern | Option A (PyInstaller) | Option B (embeddable) |
|---|---|---|
| Antivirus behavior | Adds a PyInstaller bootloader | No PyInstaller bootloader; the unsigned installer is still subject to SmartScreen and AV checks |
| Build complexity | Spec file tuning, hidden imports | Embeddable-Python bootstrap, pinned pip install, staging, and Inno Setup |
| Hotfix path | Rebuild the frozen package | Rebuild the installer; manual edits inside an installed copy are unsupported |
| Install size | Measure the frozen candidate | Measure `installer\staging` and the compiled installer; the current shape includes local ASR and desktop dependencies |
| Startup time | Requires candidate measurement | Requires candidate measurement |
| Update mechanism | Replace the frozen application | Re-run the installer to replace the staged runtime |

The current Windows candidate is unsigned. Avoiding a PyInstaller bootloader
removes one packaging-specific heuristic surface, but it does not make an
unsigned installer trusted or exempt from SmartScreen and antivirus checks.

Do not copy a fixed install-size claim forward. Measure both
`installer\staging` and the compiled installer for every release candidate;
the local ASR and desktop runtime set makes size sensitive to dependency
changes.

## What gets bundled

The installer lays out `%LOCALAPPDATA%\Uoink\`:

```
python\           Python 3.13 embeddable + the pinned runtime packages listed below
bin\              ffmpeg.exe, ffprobe.exe, deno.exe (PATH-prepended by server.py)
cli\              uoink.cmd, uoink (only this folder goes on User PATH)
bin\torchcodec\   seven LGPL FFmpeg 7.1.5 shared libraries for TorchCodec 0.7
models\whisper-bundled\base\  pinned faster-whisper base model (3.12+), read-only
server.py         The local HTTP helper
uoink_mcp.py      MCP stdio entry point for agent clients
uoink_mcp_tools.py Shared MCP tool registry
requirements.txt  Source-install pins; the installer uses an explicit build.ps1 subset
yt_extract.py     Imported by server.py (parse_srt, slugify, fmt_time)
topics.json       Topic-folder routing rules
stop-server.bat   Reads server.pid and kills the helper
stop-server.ps1   PowerShell variant + defensive command-line sweep
skills\uoink\     Uoink Operator Skill, plugin manifest, and system prompt
uoink.ico         Used for shortcuts and the uninstaller chrome
unins000.exe      Inno Setup writes this; runs the uninstaller
```

Plus, Windows-side:

- Start Menu group `Uoink` with **Uoink Server** (start), **Stop Uoink Server**, **Uoink folder**, **Uninstall Uoink**.
- `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\Uoink` value pointing at `pythonw.exe server.py` so the helper auto-starts on login. Removed cleanly on uninstall (`uninsdeletevalue`).
- Optional **Launch Uoink Server now** checkbox on the finish page (default checked).

The helper runs under `pythonw.exe`, so there's no console window. `server.py` writes `server.pid` on startup and removes it on graceful exit; `stop-server.bat` reads it.

## Where dependencies come from

- **Python embeddable** — `https://www.python.org/ftp/python/3.13.15/python-3.13.15-embed-amd64.zip`. Update the `$PYTHON_VERSION` constant in `build.ps1` to bump.
- **ffmpeg** — BtbN `n8.1.2` Windows static win64 LGPL build:
  `https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-08-31-13-27/ffmpeg-n8.1.2-50-g1a748fe2cd-win64-lgpl-8.1.zip`.
  The build script extracts only `ffmpeg.exe` and `ffprobe.exe`; the rest of
  the archive is discarded.
- **Deno** — the official `denoland/deno` Windows release,
  `https://github.com/denoland/deno/releases/download/v2.9.8/deno-x86_64-pc-windows-msvc.zip`
  (`$DENO_VERSION`, `$DENO_URL`, `$DENO_SHA256` in `build.ps1`; the hash is
  the release's own `.zip.sha256sum`). The zip holds only `deno.exe`, staged
  to `bin\deno.exe`. It is yt-dlp's JavaScript runtime for YouTube. yt-dlp
  needs 2.3 or newer. `server.py` passes `--js-runtimes deno:<path>` when the
  file exists. The matching `yt-dlp-ejs` pip package (`$YTDLP_EJS_VERSION`)
  must equal the version in yt-dlp's `pyproject.toml` at the pinned tag, so
  bump the two together.
- **get-pip.py** — PyPA `get-pip` commit
  `5e84c8360eaf92009551b3eec69d734137f31cec` (the upstream 26.1.2 update),
  fetched through that immutable GitHub revision rather than the mutable
  `bootstrap.pypa.io/get-pip.py` alias. Used once during the build to
  bootstrap pip into the embeddable.

- **Whisper model** — `Systran/faster-whisper-base` on Hugging Face at the
  revision in `scripts\whisper_model_pin.json`, which also records each
  file's size and SHA-256. `scripts\stage_whisper_model.py` downloads from
  that revision (never `main`), refuses any mismatch, and stages
  `installer\staging\models\whisper-bundled\base\`. The macOS bundle build
  stages the same pin into `Contents/Resources/models/whisper-bundled/`.

These direct downloads are cached under `build\cache\` (the model under
`build\cache\whisper-model\`). Delete the cache or pass `-Clean` to force a
refresh. The remaining runtime packages are installed into the embeddable
Python with the exact pip versions below.

## Current pin snapshot

| Component | Version | SHA256 | Notes |
|---|---|---|---|
| Python embeddable | 3.13.15 (amd64) | Locked in `build.ps1` | Current embedded runtime; any bump requires a clean installer build and smoke test. |
| ffmpeg | n8.1.2 BtbN win64 LGPL | Locked in `build.ps1` | Pinned to one versioned BtbN archive and SHA256. |
| FFmpeg shared runtime | n7.1.5 BtbN win64 LGPL shared | Locked in `build.ps1` | Seven DLLs in `bin/torchcodec`; required by TorchCodec 0.7's FFmpeg 7 ABI. |
| yt-dlp | 2026.12.06 | (pip) | Pinned via `pip install yt-dlp==2026.12.06`. Bump after compatibility-testing a new release. |
| yt-dlp-ejs | 0.9.0 | (pip, wheel hash in the lock) | Scripts yt-dlp runs in Deno. Must match yt-dlp's `pyproject.toml` at the pinned tag. |
| Deno | 2.9.8 win-x64 | Locked in `build.ps1` | Official release zip; only `deno.exe` ships, in `bin`. yt-dlp's JavaScript runtime for YouTube. |
| Pillow | 13.0.0 | (pip) | Drives the multimodal paste-corpus generator (resize + JPEG-recompress + base64-encode screenshots for clipboard embedding). Pinned via `pip install Pillow==13.0.0`. |
| MCP Python SDK | 2.3.0 | (pip) | Official Model Context Protocol Python SDK. Powers the dual-era stdio server. The SDK, mcp-types and transport dependencies are pinned in `requirements.txt` and the installer lock. |
| keyring | 25.7.0 | (pip) | Stores the BYO Anthropic API key in Windows Credential Manager. Pinned via `pip install keyring==25.7.0` and `requirements.txt`. |
| pystray | 0.19.5 | (pip) | Windows tray integration. |
| pywebview | 5.4 | (pip) | Local desktop shell. |
| pythonnet | 3.0.5 | (pip) | Runtime bridge used by the Windows desktop shell. |
| faster-whisper | 1.2.1 | (pip) | Local transcript reliability backend. |
| whisperx | 3.8.6 | (pip) | Optional local transcription and diarization runtime. |
| Whisper base model | `Systran/faster-whisper-base` @ `ebe41f70d5b6` | Locked in `scripts/whisper_model_pin.json` | Ships so caption-less videos transcribe with no download (about 129 MB of installer growth). Notice: `third-party-notices/faster-whisper-base-NOTICE.md`. |

### SHA256 hashes

The `Confirm-Hash` helper in `build.ps1` verifies SHA256 for the directly-downloaded artifacts (Python embeddable + ffmpeg + Deno + get-pip.py). The `$..._SHA256` constants are locked in source, which means:

- A normal build prints `<component> hash OK`.
- A compromised mirror or silent upstream change fails the build with `SHA256 mismatch`.
- `Confirm-Hash` deletes the bad cached file so a re-run pulls fresh after you intentionally update the hash.

When bumping a directly-downloaded component:

1. Run `.\build.ps1` once on a network-connected machine.
2. If the version changed, copy the computed hash from the warning/error output after verifying the artifact source.
3. Paste them into the matching `$PYTHON_SHA256`, `$FFMPEG_SHA256`,
   `$DENO_SHA256`, `$GETPIP_COMMIT`, and `$GETPIP_SHA256` constants in `build.ps1`. For
   `get-pip.py`, use the reviewed upstream commit that generated the desired
   pip bootstrap rather than the mutable bootstrap alias.
4. Re-run `.\build.ps1` -- it should now print `<component> hash OK` instead of the warnings.
5. Commit the version bump and matching hash update together.

The direct pip dependencies (`yt-dlp`, `yt-dlp-ejs`, `Pillow`, `mcp`, `keyring`, `pystray`,
`pywebview`, `pythonnet`, `faster-whisper`, and `whisperx`) and their complete
Windows/CPython 3.13 transitive graph are exact-version constrained by
`requirements-installer-lock.txt`. After build-only tooling is removed,
`scripts/verify_installer_lock.py` compares the final installed inventory to
that lock and fails on a missing, unexpected, or changed package. Distribution
artifacts are not hash-locked yet; a future `--require-hashes` control must be
generated and reviewed separately.

Pip, setuptools, wheel, and packaging are separately pinned build tooling.
The build does not reuse pip's wheel cache, and runtime sdists build without
isolated floating tools. The final staging pass removes unused console
launchers, their dead RECORD rows, bytecode caches, and the temporary token
created by staged smoke. It also normalizes compiler-input timestamps to
`SOURCE_DATE_EPOCH`, the Git commit time, or a fixed source-archive fallback,
so checkout times do not change the installer wrapper.

## Updating versions

| Component | Where to change |
|---|---|
| Python | `$PYTHON_VERSION` in `build.ps1`, and the `python*._pth` glob in stage step 2b — Python 3.12 would be `python312._pth` (no other code change needed). |
| yt-dlp | Update `$YTDLP_VERSION` in `build.ps1`. |
| MCP Python SDK | Update `$MCP_VERSION` in `build.ps1` and the matching `mcp==...` pin in `requirements.txt`. |
| keyring | Update `$KEYRING_VERSION` in `build.ps1` and the matching `keyring==...` pin in `requirements.txt`. |
| Pillow, pystray, pywebview, pythonnet | Update `$PILLOW_VERSION`, `$PYSTRAY_VERSION`, `$PYWEBVIEW_VERSION`, or `$PYTHONNET_VERSION` in `build.ps1` and the matching `requirements.txt` pin. |
| faster-whisper, whisperx | Update `$FASTER_WHISPER_VERSION` or `$WHISPERX_VERSION` in `build.ps1` and the matching `requirements.txt` pin; verify their shared dependency resolution together. |
| ffmpeg | Update `$FFMPEG_VERSION`, `$FFMPEG_URL`, and `$FFMPEG_SHA256` together after verifying the replacement is still a BtbN win64 LGPL build. |
| Whisper model | Update `revision` and every file's `size` and `sha256` in `scripts/whisper_model_pin.json` together, after checking the model card's license. Changing `model` also needs the settings default (`whisper_model` in `server.py`), `installer\verify_install.ps1`, and the matching notice in `third-party-notices/`. Re-run `build.ps1` so `THIRD-PARTY-NOTICES.md` regenerates from the pin. |
| Uoink itself | Update `helper\_version.py`, then mirror the same value into the repo-root `VERSION` file and `extension\manifest.json`. `build.ps1` rewrites `installer\uoink.generated.iss`, stages `VERSION` from the helper constant, and fails if any version value drifts. |

## How `server.py` finds bundled binaries

`server.py` calls `subprocess.run(["ffmpeg", ...])` with no path. To make that work post-install, the top of `server.py` prepends `<install dir>\bin` to the process `PATH`:

```python
_BIN_DIR = HERE / "bin"
if _BIN_DIR.is_dir():
    os.environ["PATH"] = str(_BIN_DIR) + os.pathsep + os.environ.get("PATH", "")
```

In dev mode (running from the repo) `bin\` doesn't exist and the line is a no-op — `ffmpeg` resolves via the user's existing PATH like before.

`whisper_runner.py` registers the app-relative `bin/torchcodec` directory with
`os.add_dll_directory` before any lazy WhisperX import and retains its handle.
It rejects redirected directories and missing or redirected DLLs. This shared
runtime is pinned separately from the standalone CLI; updating it requires
keeping TorchCodec's supported ABI and checking real audio decoding. The retained
archive URL and SHA256 are `$FFMPEG_SHARED_URL` and `$FFMPEG_SHARED_SHA256` in
`build.ps1`. No model download is needed for the generated-WAV decoder check.

yt-dlp is invoked as `[sys.executable, "-P", "-m", "yt_dlp"]`, so the right interpreter (the embeddable) drives the right `yt_dlp` package automatically.

### Dev mode output root override

By default, Uoink writes extracted videos under the user's Desktop output root (`Desktop\Uoink`, honoring Windows known-folder / OneDrive Desktop redirection). In dev mode, that can be awkward if the repo itself lives on the Desktop: personal yoinks may appear inside or next to the worktree.

Set `UOINK_OUTPUT_DIR` to an existing writable directory before starting `server.py` to override the output root:

```powershell
New-Item -ItemType Directory -Force C:\TestYoinkOut | Out-Null
$env:UOINK_OUTPUT_DIR = 'C:\TestYoinkOut'
python server.py
```

If the env var is missing, points at a non-existent path, or is not writable, Uoink falls back to the normal Desktop root. The installed Start Menu shortcut does not set this variable; it is intended for local development and support smoke tests.

## Known issues

### Antivirus warnings on unsigned builds

`Uoink-Setup-<VERSION>.exe` is currently unsigned. SmartScreen or antivirus
software may warn, block, or quarantine an unsigned candidate; behavior varies
by machine, policy, reputation, and scanner.

`build.ps1 -ReleaseSigned` adds an optional signing path. It requires three
explicit parameters: `-SigningCertificateThumbprint` (40 hex characters),
`-TimestampUrl` (an HTTPS RFC 3161 service), and `-SignToolPath` (the absolute
Windows SDK signtool.exe path). Ryan must choose the publisher certificate and
service before an actual signed build. No certificate is created or purchased
by this workflow, and actual signing has not yet been observed.

The selected certificate must already exist in CurrentUser/My, have an available
private key, be within its validity dates, include code-signing usage and pass
Windows certificate trust-chain verification. The
build passes its thumbprint, never a private key or password. Preflight failure
stops before downloads or staging. Signing arguments without `-ReleaseSigned`
are rejected, so a misspelled mode cannot silently produce an unsigned release.

Inno signs Setup and its uninstaller through a fixed callback and uses a fresh
uninstaller cache for each signed build. The callback requests SHA256 for both
file and timestamp, rejects every nonzero SignTool result, and verifies the
signature, timestamp and selected publisher. Before compilation, the build saves
the previous installer and receipt in a fresh `build/signing-attempts/<id>/`
directory and atomically marks the current receipt pending and unverified.
Each callback saves its verification or error there, even when Inno hides its
console output. Failed compilation records failure; unsigned success remains
unverified. A signed build reverifies Setup and every fresh cached uninstaller,
requires matching callback hashes, and records both in
`build/Uoink-Setup-<VERSION>.exe.signature.json`. Keep the attempt directory with
the release evidence. A pending or failed receipt never approves an artifact.
Signing does not clear dependency or acceptance failures; the receipt therefore
retains `release_ready=false`. Bundled third-party executables still require
their separate provenance and security review.

The callback uses Windows PowerShell even when the build starts in PowerShell 7.
Digest algorithms are explicit signing arguments. The verifier checks Windows
trust, publisher, timestamps and artifact hashes; it does not use a certificate's
own signature algorithm as evidence of the executable's digest algorithm.

These commands follow [Microsoft's SignTool reference](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool)
and Inno's [SignTool](https://jrsoftware.org/ishelp/topic_setup_signtool.htm) and
[SignedUninstaller](https://jrsoftware.org/ishelp/topic_setup_signeduninstaller.htm)
options. A certificate does not guarantee that every security warning disappears.
Test the exact candidate on the supported Windows matrix and record the result.

### Pip bootstrap pulls files we don't ship

`get-pip.py` installs pip + setuptools + wheel into the embeddable. We strip
those after runtime packages are installed (see step 2e in `build.ps1`) so the
shipped install only contains the reviewed runtime inventory. If a future
package adds or removes a transitive dependency, the final lock verification
fails instead of silently shipping a different graph.

### Installed prompts have no in-product editor

The popup ships with 11 starter prompts loaded from `extension/prompts.json`
inside the browser-extension package. The Windows installer copies that
package to `%LOCALAPPDATA%\Uoink\extension`, so the installed prompt file is
`%LOCALAPPDATA%\Uoink\extension\prompts.json`. When that directory is loaded as
an unpacked extension, the popup reads the file each time it opens.

There is no in-product prompt editor. The helper's `/open-prompts` endpoint can
open the installed JSON file but is not surfaced in the current UI. Manual
edits are local power-user changes and may be overwritten by a later installer;
this guide does not promise a portable editor for a specific release.

### `topics.json` is read-only after install

`topics.json` ships with the installer and lives in `%LOCALAPPDATA%\Uoink\`. Users can edit it (the path is user-writable) but there's no UI for it; today this is a power-user knob. Treat it as configuration that the next installer version will overwrite.

## Launch checklist

Before updating the extension's download button for a new release:

1. **Build the approved signed artifact:** set `$signingThumbprint`, `$timestampUrl`
   and `$signToolPath` to the certificate/service/tool chosen for this release,
   then run `.\build.ps1 -ReleaseSigned -SigningCertificateThumbprint $signingThumbprint -TimestampUrl $timestampUrl -SignToolPath $signToolPath`.
   Require exit zero and verify the resulting `.exe.signature.json` names the
   exact installer hash and has `signature_verified=true`. The separate security,
   acceptance and owner release gates still apply. Plain `.\build.ps1` produces
   an unsigned review artifact.
2. **Smoke-test on a clean Windows VM** (see Testing matrix below). Before that,
   run the one-command QA smoke from the source tree,
   `python scripts/qa_smoke.py` (see [qa-smoke.md](qa-smoke.md)), and require
   `RESULT: PASS`.
3. **Set the approved version from the repository:** in PowerShell, run
   `$version = (Get-Content VERSION -Raw).Trim()` and confirm the approved
   release tag will be `v$version`. Tagging and pushing happen only after the
   release owner approves the build.
4. **Prepare the GitHub release as a draft:**
   - Create a new release at `https://github.com/ryanbiddy/uoink/releases/new`.
   - Tag: `v$version`. Title: `Uoink v$version`.
   - Attach `build\Uoink-Setup-$version.exe`.
   - Keep the release in draft until the release owner approves publication.
5. **After the non-draft release asset exists, update the extension link:**
   - Set `PUBLISHED_INSTALLER_VERSION` in `extension/setup.js` to the published
     version.
   - Reload the extension, visit `setup.html`, and verify the Windows button
     resolves to
     `https://github.com/ryanbiddy/uoink/releases/download/v$version/Uoink-Setup-$version.exe`.
6. **Publish the extension** only as a separate, explicit release-owner action.

There is no separate boolean publication switch. The versioned asset URL is
the control: update it only after that exact public asset exists, so the
shipped extension never points users at a draft or missing installer.

## Testing matrix

After `build.ps1` finishes, smoke-test by:

1. **Fresh install** — run `Uoink-Setup-<VERSION>.exe` on a Windows VM that doesn't have Uoink. Confirm:
   - Default install path is `%LOCALAPPDATA%\Uoink`.
   - "Launch Uoink Server now" is checked by default on the finish page.
   - After finish, `Get-Process pythonw` shows a process whose path is inside the install dir.
   - The browser extension's popup turns green within ~3 seconds.
2. **Auto-start** — restart Windows (or sign out and back in). Confirm the helper is running again from the registry Run key.
3. **Stop and restart** — Start Menu → Uoink → Stop Uoink Server. Extension popup goes orange. Start Menu → Uoink → Uoink Server. Goes green again.
4. **Uninstall** — Settings → Apps → Uoink → Uninstall. After completion verify:
   - `%LOCALAPPDATA%\Uoink` is gone (or close to gone — log files may remain if the server was hard-killed).
   - The HKCU `Run\Uoink` value is gone (`reg query HKCU\Software\Microsoft\Windows\CurrentVersion\Run`).
   - The Start Menu group is gone.
