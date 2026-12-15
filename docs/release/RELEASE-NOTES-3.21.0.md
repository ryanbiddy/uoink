# Uoink 3.21.0

Which videos did your report leave out? Open **Research → Check coverage** to see the missing titles. You can also trace a line in a draft back to the moment a speaker said it, compare channels and read a saved transcript on a paired device.

[Download Uoink 3.21.0](https://github.com/ryanbiddy/uoink/releases/tag/v3.21.0) for Windows 10 or 11 or the Mac preview for Apple silicon on macOS 15 or later. The Windows installer is unsigned. Check your file against `SHA256SUMS.txt` before opening it. [Linux instructions](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/linux.md) cover the headless CLI.

If you already have Uoink in Chrome, keep one copy and open the desktop app. To start without the extension, paste a link into the app.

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

Sharing is off by default. **Settings → Library and export → Manage devices** lets you pair another computer and a read-only phone over your private Tailscale network. You set up Tailscale Serve yourself. Uoink does not open a public endpoint.

The connected library keeps searchable copies of text, notes and shelves. Open a media file to fetch it from the computer holding it. Edits in the connected library stay separate from your original captures. Pause sharing to keep the pairing. Disconnecting archives local edits and removes connected copies on this computer. Other devices can retain copies, including text you chose to keep offline. Read the [pairing and removal guide](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/connected-library.md) before connecting.

## Upgrading and using agents

- The database moves from schema 44 to 46. The new tables hold sponsor tags and connected-library data. Back up your library before upgrading.
- Agents and the CLI use light video saves when no setting is stored. A 3.20 settings file may already say `full` even if you never changed that option. Uoink honors it. Dashboard saves still default to full. Both light and full can use the media runtime. Run `uoink doctor` to see your settings and check the installation.
- `uoink queue status` shows active jobs with the waiting saves. Check whether a job can be cancelled before using `uoink queue cancel --job`.
- The [MCP server](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/v2-mcp.md) keeps 100 tools, with 36 in core, 9 in search and 7 in research. Saved searches report completeness and missing content. The [corpus v1 API](https://github.com/ryanbiddy/uoink/blob/v3.21.0/docs/corpus-read-contract-v1.md) keeps its exact default fields. Pass `search_details=true` for the extra fields.
- Whole-item reads over 48 KiB require `full=true` on `get_uoink_corpus`, `get_citation_map` or `get_job_status`. The stdio reply limit is still 60 KiB. Use the returned item ID or slug to read a passage when you only need part of the text. A completed job with a shortened result does not need another capture.
