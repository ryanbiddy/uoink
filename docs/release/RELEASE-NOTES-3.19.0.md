# Uoink 3.19.0: the first five minutes

## What's new

Setup now checks three things as you go. It sees your browser button connect, shows the title of your first save, and tells you when your AI reaches Uoink. Then you can copy a question about the video you just saved and ask it in your own chat.

- **Pick up where you left off.** Choose **Skip for now** on any step and come back on the next launch. In the library, you can paste your first link or open **Connect your AI** in Settings.
- **Connect a desktop app.** One click adds Uoink to the settings for Claude Desktop or ChatGPT desktop. If you already use the Uoink extension for Claude Desktop, setup recognizes it. After an update, the dashboard and the Uoink menu show which apps need to reopen.
- **Use Uoink in Terminal on a Mac.** Choose **Install the uoink command** in the menu bar. If another command already has that name, you can copy the full command to list your AI clients.
- **See which saves will retry.** Run `uoink queue` to see why a save is waiting and when Uoink will try again. If you save a link that’s already waiting, it keeps its original retry time. To include finished, failed and cancelled saves, add `--all`.
- **Keep the video in an X post.** Paste the link in Library or Sources to capture the video along with the text. If the video fails, you can retry it from Activity.

The MCP server still exposes 99 tools by default, 36 with `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`. The Claude Desktop bundle starts with the 36 core tools.

## Install or update

**Update from 3.15.1 or later.** Open **Settings → Updates**. Choose **Update now** on Windows or **Download update** on a Mac. Uoink checks the download against `SHA256SUMS.txt` before running the installer or opening the disk image. For a new install or an older version, use the steps below.

**Windows 10/11**

1. Download `Uoink-Setup-3.19.0.exe` and check its SHA-256 against `SHA256SUMS.txt`.
2. Run the installer. If SmartScreen warns about the unsigned file, choose **More info → Run anyway**.
3. Press **Install**. To change the folder or shortcuts, tick **Choose the install folder and shortcuts** first. Launch Uoink and follow the setup steps below.

**Mac preview (Apple Silicon, macOS 15 or later)**

1. Download `Uoink-3.19.0-macos-arm64.dmg` and check its SHA-256 against `SHA256SUMS.txt`.
2. Open the disk image, drag Uoink to Applications and eject the disk. Open Uoink from Applications to start setup.

For login startup, logs and uninstalling, see the [Mac install guide](https://github.com/ryanbiddy/uoink/blob/v3.19.0/docs/mac/INSTALL.md).

**First launch on Windows or Mac**

1. **Add the button.** In setup, open your browser’s extensions page and choose **Copy path**. Turn on **Developer mode**, select **Load unpacked** and choose the folder from setup. On a Mac, press Command-Shift-G in the file picker to paste the path. Pin Uoink from the Extensions menu. Setup shows **Button connected** when the extension checks in.
2. **Save something.** Open a YouTube video and click **Uoink** below the player. When the save reaches your library, setup shows its title.
3. **Connect your AI.** Click **Connect** beside your desktop app. For Claude Desktop, Uoink adds an entry to `claude_desktop_config.json`. For ChatGPT desktop, it writes to the file ChatGPT shares with Codex, usually `~/.codex/config.toml`. Open or restart the app as prompted. Once setup shows that the app reached Uoink, choose **Copy question** and paste it into a chat.

If you prefer the Claude Desktop extension, install `uoink-3.19.0.mcpb` on Windows or `uoink-3.19.0-macos.mcpb` on a Mac, then restart Claude Desktop. For Claude Code, you can run `uoink connect claude-code --write` and start a new session.

**Linux (headless)**

```sh
git clone --branch v3.19.0 https://github.com/ryanbiddy/uoink && sh uoink/scripts/linux/install.sh
```

For paths, the capture image and agent setup, see the [Linux install guide](https://github.com/ryanbiddy/uoink/blob/v3.19.0/docs/linux.md).

## Upgrading

Your library stays in place. If you finished setup in 3.18, Uoink remembers. Reload the browser extension on your extensions page. If the dashboard lists an AI app that needs to reconnect, quit and reopen it. You can also dismiss its reminder for this release.

## Known limits

- ChatGPT Classic, browser chats and phones can use **Copy for Claude** or **Copy for ChatGPT** on a saved item. Paste the text into your chat.
- The Windows installer is unsigned. The Mac preview requires Apple Silicon and macOS 15 or later. Linux runs headless.

## Checksums

| File | Size | SHA-256 |
| --- | --- | --- |
| `Uoink-Setup-3.19.0.exe` | 577,894,945 B | `df7cd542d8839ab770050a4047c879e74facf60ff66925e4eeeaf589d9203adc` |
| `uoink-3.19.0.mcpb` | 116,265 B | `be1d96d91d5726ce573ff925b1a6231aa0b5adbfbb380ee89e99f603c1011920` |
| `Uoink-3.19.0-macos-arm64.dmg` | 542,904,435 B | `dc36c96f088b0c5fc3c48f62d7cafd061c6ccc4d0ef9c866ee5c28e441355600` |
| `uoink-3.19.0-macos.mcpb` | 114,182 B | `ec2d56fa8a35c05c9aae8bd97e2237b96f5a40513167d3dd2d032826e5f04030` |
