# Uoink 3.20.0: build a research library without a script

## What's new

This release is for people who save a lot at once, and for the agents doing it for them. It came from one real research run: about 600 YouTube videos and 280 posts saved over three days by agents through the command line.

- **Queue a list and walk away.** `uoink queue add --file links.txt --shelf Research` remembers every link, its shelf and its priority, survives a restart, retries what can be retried, and says why anything failed. `uoink queue` shows what is waiting, running and done, with an estimate. `uoink jobs` shows what is running now and cancels it.
- **One pace for YouTube.** Every YouTube request, from the helper and from the command line, shares one pace, so separate jobs cannot trip YouTube's bot check together. A save that has to wait says so. Saves you start yourself in the dashboard or the extension are never held back.
- **Light saves.** `uoink capture <link> --light` keeps the transcript and the top 20 comments and skips the video download, screenshots and the raw comment dump. Agents can make light saves their default.
- **Know what is complete.** Every save says whether it is complete, partial or empty, and what is missing. `uoink has --complete` finds links whose save is missing words or posts, so a script retries only those.
- **Ask before you save.** `uoink has` tells you which links are already saved, however they are written. `uoink check` tells you whether a link is real, what it is, its views and its channel's subscribers, without saving anything. An outlier score (views over subscribers) shows on `check` and in research.
- **One link, several shelves.** Saving a link to a second shelf keeps it on the first. Filters, counts and exports find it on both.
- **Whole X threads.** With the FxTwitter setting on, saving any post of a thread saves the author's earlier and later posts with their full text. With it off, the save says what is missing.
- **Public pages without a site list.** Pages you save from the dashboard or the extension now come from any public site. Agents still save only from listed sites until you turn that on in Settings. Local and private network addresses are always refused.
- **Pages that failed before now save.** arXiv abstracts, MDN and other pages that use layout names like "footer" no longer lose their article.
- **Audit and export a shelf.** `uoink audit --shelf NAME` counts words, incomplete saves, duplicates and disk use. `uoink pack` and `uoink export --flat` write a shelf as clean text files with source links for another tool or agent.
- **Optional YouTube Data API key.** Views and subscriber counts can come from the official API instead of the page. Videos that carry most-replayed ranges keep them.
- **Honest answers.** One result shape for every save, documented exit codes (0 worked, 1 failed, 2 usage, 3 not saved, 4 try later, 5 partly saved), a distinct `bot_check` code, and the missing program named when ffmpeg or yt-dlp is not found. The [CLI reference](https://github.com/ryanbiddy/uoink/blob/v3.20.0/docs/cli.md) lists them all.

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

Scripts that read save results keep working: every field they read before is still there. Agents that saved web pages from any site before must now have that turned on: Settings, Capture, Pages agents save.

## Known limits

- Reddit threads can't be saved by link from networks Reddit refuses. Use **Uoink this page** in your browser.
- An X Article link needs your signed-in browser: open it on X and use **Uoink this article**.
- `uoink_has` is in the full toolset. Apps that connect with the 36 core tools don't list it.
- The Windows installer is unsigned. The Mac preview requires Apple Silicon and macOS 15 or later. Linux runs headless.

## Checksums

| File | Size | SHA-256 |
| --- | --- | --- |
| `Uoink-Setup-3.20.0.exe` | TBD | `TBD` |
| `uoink-3.20.0.mcpb` | TBD | `TBD` |
| `Uoink-3.20.0-macos-arm64.dmg` | TBD | `TBD` |
| `uoink-3.20.0-macos.mcpb` | TBD | `TBD` |
