# Uoink 3.21.0

Which videos did your report leave out? Open **Research → Check coverage** to see the missing titles. You can also trace a line in a draft back to the moment a speaker said it, compare channels and read a saved transcript on a paired device.

[Download Uoink 3.21.0](https://github.com/ryanbiddy/uoink/releases/tag/v3.21.0) for Windows 10 or 11 or the Mac preview for Apple silicon on macOS 15 or later. The Windows installer is unsigned. Check your file against `SHA256SUMS.txt` before opening it. [Linux instructions](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/linux.md) cover the headless CLI.

Already have Uoink in Chrome? Keep that extension and install the desktop app from this release, even if Chrome offers an older version. You can also paste a link straight into the desktop app.

## Check what a report missed

In **Research**, open **Check coverage** and compare a shelf with the IDs in a report. Two lists can have the same number of videos and still differ by a source. Uoink shows which saves are missing, which lack timed text and which captures are waiting or failed. If a scan reaches its limit, the remaining items are marked unchecked.

Select the passages you want and preview the result. Reading saved words costs no new capture. A retry can contact the original site. Uoink shows the selected retries before you confirm and keeps the existing report intact.

```sh
uoink coverage --shelf Editing --covered-by digest-ids.txt --text
uoink verify-script draft.md --shelf Editing --text
```

**Check a script** also works with a saved note or a draft in the writing editor. A quote can match across several lines. Uoink understands its own playback links, which start two seconds early. A typed timestamp has to fall in the quoted passage. Review ambiguous matches, check the recording for transcription errors and decide whether the surrounding words support your claim.

## See how a video performed at the same age

In **Research**, choose **Compare channels**. Save a snapshot from your library or ask Uoink to check YouTube for updates. A snapshot uses the counts your saves already contain. Only a refresh asks YouTube for new counts. Image checks are optional.

```sh
uoink channels snapshot --shelf Editing
uoink channels report --shelf Editing --text
```

An outlier needs at least three comparable videos and at least twice their median views. Uoink compares known ages within 10%. It marks date-only comparisons as estimates and withholds the outlier label for estimates through day three, an unknown channel ID or an unconfirmed format. A historical comparison shows the title at the time of that measurement. Local renames and changes to saved image files appear separately.

You can read the opening lines and recurring questions from saved comments alongside the counts. Those observations can suggest what to investigate. They cannot explain what caused a change in views.

## Choose what to save

- **Captions only** gets YouTube captions without downloading audio or video, running local transcription or fetching comments. If no usable captions qualify, the save stops.
- **Original language** requires evidence identifying the original track. An ambiguous track can leave a gap. A full save with this option takes frames from silent video.
- **YouTube Shorts** keep their label when saved from a `/shorts/` link, even after a retry. Full saves keep the clip only if you enabled `keep_media`. With Original language on, that clip is silent.
- **Highlights** uses a full save to make a contact sheet with timestamps. Uoink skips frames it cannot extract.
- **Tag sponsor reads** marks time ranges. You can keep a chapter the automatic rule got wrong and restore the tag later. Choose `--skip-sponsors` in a supported search or export to leave out those lines. The source transcript and timing stay intact.

**Retry now** keeps the timestamp and save options from a failed YouTube capture. If another save has already added the video to your library, retrying an ordinary pin adds it to that copy.

Older Chrome extensions send the same request for a fresh save and a retry. When the video and timestamp match a failed capture, Uoink uses that capture's options. To choose different options, use the dashboard or the extension bundled with 3.21.

For options, result codes and examples, see the [CLI guide](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/cli.md#save-a-video-for-research).

## Read your library on another device

Sharing is off by default. **Settings → Library and export → Manage devices** lets you pair another computer and a read-only phone over your private Tailscale network. You set up Tailscale Serve yourself. Requesting an HTTPS certificate puts your computer’s full Tailscale name in a permanent public log. The log contains no library content. Anyone on your Tailscale network with the invitation link can claim it. Each link works once and expires after five minutes.

The connected library keeps searchable copies of text, notes and shelves. Open a media file to fetch it from the computer holding it. Edits in the connected library stay separate from your original captures. Pause sharing to keep the pairing. Disconnecting archives local edits and removes connected copies on this computer. Other devices can retain copies, including text you chose to keep offline. Read the [pairing and removal guide](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/connected-library.md) before connecting.

## Upgrading and using agents

- The database moves from schema 44 to 46. The new tables hold sponsor tags and connected-library data. Back up your library before upgrading.
- Agents and the CLI use light video saves when no setting is stored. A 3.20 settings file may already say `full` even if you never changed that option. Uoink honors it. Dashboard saves still default to full. Both light and full can use the media runtime. Run `uoink doctor` to see your settings and check the installation.
- `uoink queue status` shows active jobs with the waiting saves. Check whether a job can be cancelled before using `uoink queue cancel --job`.
- The [MCP server](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/v2-mcp.md) keeps 100 tools, with 36 in core, 9 in search and 7 in research. Saved searches report completeness and missing content. The [corpus v1 API](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/corpus-read-contract-v1.md) keeps its exact default fields. Pass `search_details=true` for the extra fields.
- For `get_uoink_corpus` and `get_citation_map`, request `full=true` to read more than 48 KiB at once. The same limit applies to `get_job_status` when the job result includes combined Markdown. A completed job can return item IDs and a `corpus_refusal`. Use an ID or slug to read a passage without repeating the capture. The stdio reply limit remains 60 KiB.
- On a Mac, unattended setup checks give Python and yt-dlp more time to start. Run `uoink doctor` to check a computer that runs Uoink in the background.

## Before installing on Windows

Download `SHA256SUMS.txt` from this release and find the line for `Uoink-Setup-3.21.0.exe`. Open PowerShell in the folder where you saved the installer and run this command.

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath './Uoink-Setup-3.21.0.exe').Hash
```

Compare all 64 characters with the checksum on that line. Uppercase and lowercase letters mean the same thing. If the values differ, do not open the file.

The Windows media runtime still uses Torch 2.8.0 and Transformers 4.57.6 for compatibility with WhisperX 3.8.6. See the [dependency advisories](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/security.md#advisories-that-wait-on-whisperx).

## Checksums

| File | Size | SHA-256 |
| --- | --- | --- |
| `Uoink-Setup-3.21.0.exe` | 578,050,731 B | `42addee58c147c9ce24f6ad994ea9dec7079ba2b8e9a19aafa181e752d1bd6af` |
| `uoink-3.21.0.mcpb` | 127,229 B | `e2cc92de3e403cda77c4b40f190416fcb5a9e909ef38877885782f509814d8c3` |
| `Uoink-3.21.0-macos-arm64.dmg` | 543,404,961 B | `4c7372e0a3779fdbc7859da7c61c914f4ae7d69534aaf69b93d3516bba422a8b` |
| `uoink-3.21.0-macos.mcpb` | 124,865 B | `2529d954fdd12cbb70b9b6da6ae70e247935ab8606536d1d9a15bf8832fbb4b1` |
