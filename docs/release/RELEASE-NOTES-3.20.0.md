# Uoink 3.20.0 brings the research queue into your library

## What's new

The hard part of saving hundreds of videos was finding out which ones never made it into the research. In 3.20 you can queue a list, use the transcripts you already have and check a finished export against the shelf it came from.

### Find videos from smaller channels

Suppose you want videos with at least three views per subscriber from channels with fewer than 250,000 subscribers. Try this on your own library.

```sh
uoink research "Claude Code" --sources library --sort outlier --under-subscribers 250000 --min-views-per-subscriber 3
```

The filter uses the reported subscriber count. A video with 1,200 views and 400 subscribers qualifies. For ranking, the outlier score divides views by at least 1,000 subscribers, so that video scores 1.2. Missing counts show up separately. You can use the same filters in Research and `uoink check`.

With `--sources library`, even `--yes` uses only saved transcripts. In the dashboard, **Use saved** tells you if a transcript is missing. You decide whether to capture it. Open **Read at** under a claim to check the passage, then go Back to return to the report. **Copy quote** keeps the source and timestamp. You can write a draft from that source in Writing Studio without connecting an agent.

### Save a list and pick up where you left off

```sh
uoink status --check-output
uoink queue add --file links.txt --shelf Research --light
uoink queue
```

- The first command checks that Uoink can write to the output folder. If the check fails when the worker starts, waiting captures keep their place and retry counts.
- Light saves skip screenshots and keep the transcript and up to 20 top comments when available. If a caption request fails, the queue can retry the missing words without downloading a full video.
- The helper and command line share a YouTube cooldown. A dashboard or extension click skips the usual gap between requests. During a bot check or rate limit, the save can go into the queue. Activity shows the reason and when Uoink will try again.
- `uoink has --complete --file links.txt` finds missing and incomplete saves. Add `--strict` to include older saves whose completeness is unknown. Saving the same link to another shelf keeps it on both.

### Check the evidence

```sh
uoink pack --shelf Research --output ./evidence --cues --audience-sample
uoink audit --shelf Research --videos-only --covered-by ./evidence/cues.jsonl
```

For a large shelf, add `--batches`. Each folder has its own index. Check
the top-level `index.json` for skipped items. Use
`--covered-by ./evidence/cue-coverage.jsonl` to check timed lines across all
the folders.

The pack includes timecoded lines and a separate file of comments. For each video the sample combines up to 40 most liked and 20 newest comments already saved, counts overlaps once and leaves out known uploader comments. Older saves can have unknown uploader status.

The audit compares the video IDs on the shelf with those in the cue file. It exits 3 for gaps or an empty selection. You can also supply a list of IDs from your own digest. A match tells you the video is represented. You still need to check the quote.

### Other changes

- If you set `UOINK_YOUTUBE_API_KEY`, `uoink check` uses the YouTube Data API for videos and Shorts, even when scraping is paused. If the API returns an error, Uoink reports it without trying to scrape the video.
- Uoink keeps replay peaks when a video supplies them.
- The article reader keeps text that some sites put in the same layout as their table of contents. In Settings, **Pages you save** and **Pages agents save** have separate permissions. Agents start with listed sites.
- To look for later posts in an X thread, turn on both FxTwitter options in Settings. This sends saved post IDs to FxTwitter. Both options start off. Check the save result for missing posts.
- The [CLI reference](https://github.com/ryanbiddy/uoink/blob/v3.20.0/docs/cli.md) covers save results, exit codes, `bot_check`, and passing JSON with `uoink call --args` or `--args-file -`.

The MCP server now exposes 100 tools by default, 36 with `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`. The Claude Desktop bundle starts with the 36 core tools.

## Install or update

**Update from 3.15.1 or later.** Open **Settings → Updates**. Choose **Update now** on Windows or **Download update** on a Mac. Uoink checks the download against `SHA256SUMS.txt` before running the installer or opening the disk image. For a new install or an older version, use the steps below.

**Windows 10/11**

1. Download `Uoink-Setup-3.20.0.exe` and check its SHA-256 against `SHA256SUMS.txt`.
2. Run the installer. If SmartScreen warns about the unsigned file, choose **More info → Run anyway**.
3. Press **Install**. To change the folder or shortcuts, tick **Choose the install folder and shortcuts** first. Launch Uoink and follow the setup steps below.

**Mac preview (Apple Silicon, macOS 15 or later)**

1. Download `Uoink-3.20.0-macos-arm64.dmg` and check its SHA-256 against `SHA256SUMS.txt`.
2. Open the disk image, drag Uoink to Applications and eject the disk. Open Uoink from Applications to start setup.

For login startup, logs and uninstalling, see the [Mac install guide](https://github.com/ryanbiddy/uoink/blob/v3.20.0/docs/mac/INSTALL.md).

**First launch on Windows or Mac**

1. **Add the button.** In setup, open your browser’s extensions page and choose **Copy path**. Turn on **Developer mode**, select **Load unpacked** and choose the folder from setup. On a Mac, press Command-Shift-G in the file picker to paste the path. Pin Uoink from the Extensions menu. Setup shows **Button connected** when the extension checks in.
2. **Save something.** Open a YouTube video and click **Uoink** below the player. When the save reaches your library, setup shows its title.
3. **Connect your AI.** Click **Connect** beside your desktop app. For Claude Desktop, Uoink adds an entry to `claude_desktop_config.json`. For ChatGPT desktop, it writes to the file ChatGPT shares with Codex, usually `~/.codex/config.toml`. Open or restart the app as prompted. Once setup shows that the app reached Uoink, choose **Copy question** and paste it into a chat.

If you prefer the Claude Desktop extension, install `uoink-3.20.0.mcpb` on Windows or `uoink-3.20.0-macos.mcpb` on a Mac, then restart Claude Desktop. For Claude Code, you can run `uoink connect claude-code --write` and start a new session.

**Linux (headless)**

```sh
git clone --branch v3.20.0 https://github.com/ryanbiddy/uoink && sh uoink/scripts/linux/install.sh
```

For paths, the capture image and agent setup, see the [Linux install guide](https://github.com/ryanbiddy/uoink/blob/v3.20.0/docs/linux.md).

## Upgrading

Your library stays in place. Uoink backs up its index before upgrading the queue. Reload the browser extension on your extensions page. If the dashboard lists an AI app that needs to reconnect, quit and reopen it.

If your backup tool creates hard links to files in your library, use independent copies for the backup. Uoink can skip files with more than one hard link. It also refuses to follow symbolic links or Windows junctions inside saved research and podcast folders. If an older run stops opening, check the folder and its files before you start the research again.

If you want an agent to save public pages beyond your site list, open **Settings → Capture → Pages agents save** and review the options.

## Known limits

- Reddit threads can't be saved by link from networks Reddit refuses. Use **Uoink this page** in your browser.
- To save an X Article, sign in to X, open the article and use **Uoink this article**.
- `uoink_has` is in the full toolset. Apps that connect with the 36 core tools don't list it.
- The Windows installer is unsigned. The Mac preview requires Apple Silicon and macOS 15 or later. Linux runs headless.

## Checksums

| File | Size | SHA-256 |
| --- | --- | --- |
| `Uoink-Setup-3.20.0.exe` | 577,916,351 B | `d0c4b6d8f12c66861f052e71daa291ea4dc00f7e679a3f868fa9a9d7ca466606` |
| `uoink-3.20.0.mcpb` | 122,728 B | `36208dd52ae489f416383815ffc0525b6fa16f9ca822ed7d6adb5a773ef9e9a5` |
| `Uoink-3.20.0-macos-arm64.dmg` | 543,236,497 B | `7cfae54b304dc840f996cc80fb0076010a84978864f0e356447aefbb157837be` |
| `uoink-3.20.0-macos.mcpb` | 120,630 B | `05b77e47144631ef57641b1ed465d351c8f03e5cbc255bfa29e3463f1521c1d8` |
