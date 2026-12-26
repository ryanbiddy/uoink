<p align="center">
  <a href="https://uoink.app"><img src="assets/brand/app-icon-1024.png" width="96" height="96" alt="Uoink logo"></a>
</p>

<h1 align="center">Uoink</h1>

<p align="center"><b>Save what you watch. Your AI cites it to the minute.</b></p>

<p align="center">
  A free desktop app that saves YouTube and podcast transcripts on your computer as Markdown files.<br>
  Search a few words to find the timestamp, or ask Claude, Cursor or Codex to find it for you.<br>
  Full YouTube saves can include screenshots. It saves X posts, Reddit threads and web pages too.
</p>

<p align="center">
  <a href="https://uoink.app/get"><b>Download</b></a> ·
  <a href="https://uoink.app">Website</a> ·
  <a href="docs/connect-your-agent.md">Connect your AI</a> ·
  <a href="https://uoink.app/developers">Developers</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <a href="https://github.com/ryanbiddy/uoink/releases/latest"><img src="https://img.shields.io/github/v/release/ryanbiddy/uoink?color=C2410C&label=release" alt="Latest release"></a>
  <a href="https://uoink.app/get"><img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-0A0A0A.svg" alt="Windows, macOS and Linux"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0A0A0A.svg" alt="MIT license"></a>
  <a href="https://glama.ai/mcp/servers/ryanbiddy/uoink"><img src="https://glama.ai/mcp/servers/ryanbiddy/uoink/badges/score.svg" alt="Glama MCP server score"></a>
</p>

<p align="center">
  <a href="https://www.youtube.com/watch?v=V9w3Fhh9BkM&amp;t=230s">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/find-a-line-dark.png">
      <img src="docs/screenshots/find-a-line-light.png" width="900" alt="Searching for size of Mars in Uoink opens the saved Moon lecture at 3:50, with the matching words highlighted beside the search result.">
    </picture>
  </a>
</p>

You remember “size of Mars.” Which video was it in? In this library, those three words lead to [3:50 in The Origin of the Moon](https://www.youtube.com/watch?v=V9w3Fhh9BkM&t=230s). **Copy quote** copies the passage, title, time and link. Uoink starts the copied link two seconds early so you can hear the lead-in.

*Lecture by Introduction to Astronomy, [CC BY](docs/store/screenshots/SOURCES.md). The screenshots show the 3.20 preview.*

**[Download for Windows or Mac](https://uoink.app/get)** or use these commands on a Mac to install Uoink with Homebrew and connect Claude Code.

```sh
brew install --cask ryanbiddy/uoink/uoink
uoink connect claude-code --write
```

Installed from the Mac DMG? In the Uoink menu bar, choose **Install the uoink command**, or run `/Applications/Uoink.app/Contents/Helpers/uoink connect claude-code --write` in Terminal.

## Try it on a video you know

1. **Save the link.** Click Uoink under the video, press `Alt+U` or paste the link into Library. Uoink saves captions when available. If a video has none, a full save transcribes the audio on your computer, as long as YouTube lets it download. You can turn that off in Settings.
2. **Find a few words.** Try a phrase someone said. Click the time to read the surrounding lines. Click the time in the transcript to play the original.
3. **Use the source.** Save the quote as a note, open **Write from this** to draft a post or ask a connected AI to compare two talks and link to the moments where they disagree.

Uoink is free and open source (MIT). The Markdown and JSON files stay on your disk. You can search without an account or an AI connection. If you use Uoink as a YouTube transcript MCP server, your AI client can send retrieved material to its provider.

## Research a batch of videos

Looking for videos with at least three views per subscriber on channels under 250,000 subscribers? Check a list of links first. Missing counts stay unknown. For videos you’ve saved to a shelf, you can check for gaps and export viewer comments separately from the speaker’s words.

```sh
uoink check --file links.txt --under-subscribers 250000 --min-views-per-subscriber 3
uoink audit --shelf Research --text
uoink pack --shelf Research --output ./research-evidence --cues --comments
```

The [CLI guide](docs/cli.md) covers saving a list, resuming a paused queue and checking what’s missing. The [research guide](docs/research.md) covers finding candidates and checking citations.

### Check a draft against saved videos

In **Research**, choose **Check coverage** to see which videos a report left out. Choose **Check a script** to find a quote in your saved transcripts and play the passage at the cited time. The checker can find matching words. You still have to decide whether the source supports the claim.

**Compare channels** shows how a video's views compare with earlier observations of other videos on that channel at a similar age. The [3.21 release notes](docs/release/RELEASE-NOTES-3.21.0.md) also cover captions-only saves, sponsor tags and the optional [connected library](docs/connected-library.md).

## Quick start

1. **Install.** Download from **[uoink.app/get](https://uoink.app/get)**, or on a Mac run `brew install --cask ryanbiddy/uoink/uoink`. For Linux, see [the Linux guide](docs/linux.md).
2. **Connect your AI.** Choose your desktop app in Uoink setup and click **Connect**. Reopen the app. When it reaches Uoink, setup gives you a question about your latest save. For terminal clients, run `uoink connect --list`.
3. **Ask.** Try *“Find ‘size of Mars’ in my astronomy lectures and link to the exact passage.”* Use a phrase from a video you’ve saved.

Good to know: the Windows installer is unsigned, so SmartScreen asks first (choose **More info → Run anyway**). The Mac app is signed and notarized. If you already have Uoink in Chrome, keep that copy. Otherwise you can add the browser button from the app’s setup screen.

## What you can save

| Source | What Uoink keeps |
|---|---|
| **YouTube** | A timed transcript, top comments and channel details when available. Full captures can include screenshots. |
| **Podcasts** | A transcript made on your computer, from an Apple Podcasts episode link or a show's back catalog. Following a feed only lists episodes until you choose **Turn On Standing Capture** for it, which starts with up to 25 recent ones |
| **X posts and videos** | By default, one public post per link: its text, author and link, and a transcript if it has one video with speech. A post with two or more videos gets no transcript, and a GIF post saves its words only. The save says when X cut the text short or the rest of a thread wasn't checked. For a long post, open it in Chrome and save it from the extension's popup, which can read the full text. Save an X Article with **Uoink this article**. Needs 3.22.0; earlier versions stop with "X returned HTTP 403" |
| **Reddit** | The thread and its top comments |
| **Hacker News** | The story and its comment thread |
| **Web pages** | Readable article text, including pages that need a sign-in when you save from the open tab |
| **Whole shows** | A YouTube channel, playlist or podcast feed, up to 5,000 episodes, with the time and disk space shown first |

You can also import YouTube Watch Later, X bookmarks and Reddit saves, and [share links from your phone](docs/relay.md).

<p align="center">
  <img src="docs/store/screenshots/01-uoink-button-on-youtube.png" width="410" alt="The Uoink button under a YouTube video">
  <img src="docs/store/screenshots/10-search-your-corpus.png" width="410" alt="Searching the Uoink library for a word and getting the matching videos and pages">
</p>

## Works with your AI

| Client | How to connect |
|---|---|
| **Claude Desktop** | Click **Connect** in setup, or run `uoink connect claude-desktop --write`. The [Claude bundle](docs/mcpb-bundle.md) is available under **More options**. |
| **ChatGPT desktop and Codex** | Click **Connect** in setup, or run `uoink connect codex --write`. Restart the app to load your local library tools. |
| **Claude Code** | `uoink connect claude-code --write`, or the plugin: `claude plugin marketplace add ryanbiddy/uoink-agent-kit` |
| **Cursor** | `uoink connect cursor --write` uses the 42-tool core set. |
| **VS Code and more** | `uoink connect --list` lists 48 clients and integrations. Use `uoink connect <client>` to preview a recipe. |
| **Any agent with a shell** | The `uoink` command: `uoink search "working memory" --limit 5` |
| **Web chats and phones** | Use **Copy for Claude** or **Copy for ChatGPT** on a save, then paste into your chat. |

On Windows, the stdio transport is tested with **Claude Desktop and Cursor**. Claude Code also passed Mac acceptance. Cline and Continue are standard-stdio compatibility paths, not individually smoke-tested. Full list, config files and limits: [Connect your agent](docs/connect-your-agent.md).

## For agents and developers

- **MCP server:** a local MCP server with 100 tools over stdio, five library resource templates and eleven prompts. Set `UOINK_MCP_TOOLSET=core` for 42 tools or `research` for the 7 research tools. [Tool reference](docs/v2-mcp.md)
- **One launch line for any MCP client:** `"command": "uoink", "args": ["mcp"]`. [Setup by client](docs/connect-your-agent.md#one-launch-command-for-any-mcp-client)
- **HTTP and OpenAPI:** the same tools at `http://127.0.0.1:5179/mcp/v1` (send the `X-Uoink-Token` header) and an OpenAPI 3.1 surface. Local OpenAPI-capable agents and scripts can drive the same tools through `/openapi/v1/spec.json` and `POST /tools/<name>`.
- **CLI:** `uoink status`, `uoink search`, `uoink recent`, `uoink note`, `uoink cues <id>`. Local reads work without the app running. [CLI commands and exit codes](docs/cli.md).
- **Skill:** a [portable skill](skills/uoink/SKILL.md) for finding saved evidence, citing timestamps and capturing links. Clients that support Agent Skills can load the same file next to the MCP tools or use its CLI commands (Claude Code, Codex, pi, Hermes Agent and OpenClaw).
- **Research:** [video deep research](docs/research.md) finds sources, checks quotes and timestamps, and publishes a cited report. Six playbooks run over saved captures with no API key and no network calls: `outlier-posts`, `transcript-intel`, `comment-mining`, `creator-teardown`, `repurpose-pack` and `thesis-check`.
- **Agents installing Uoink for someone:** follow [llms-install.md](llms-install.md).

## Install, step by step

Already added Uoink from the Chrome Web Store? Keep that copy. Install or update the desktop app, open it and skip step 3. You can also paste a video link straight into the desktop app.

1. **Download the installer.** Download `Uoink-Setup-3.22.0.exe` from the [v3.22.0 release](https://github.com/ryanbiddy/uoink/releases/tag/v3.22.0). For Windows 10 or 11. The installer is unsigned. Before opening it, check the SHA-256 against the release page. If the values differ or Windows reports malware, stop. If SmartScreen says “Windows protected your PC”, choose **More info -> Run anyway** only if you trust the source and the file matches.
2. **Run it.** Defaults install to `%LOCALAPPDATA%\Uoink\` (no admin required). The finish page can launch the helper immediately, and an autostart entry runs it on each login.
<!-- store-install:start -->
3. **[Add to Chrome](https://chromewebstore.google.com/detail/uoink/jfboebelijdejhffkiklkfpikonmkfhi).** Open the store page and click **Add to Chrome**, then pin **Uoink** from Chrome's Extensions menu. Keep the Uoink helper app running.

<details>
<summary>Advanced: load the bundled extension</summary>

On the one-time setup splash, click **Open extensions page** to open your browser's extensions page. If you get a blank tab, enter the address shown on the splash. Click **Copy path** on the splash to copy the installed extension path. Turn on **Developer mode**, click **Load unpacked**, and select that folder. Pin **Uoink** from the browser's Extensions menu. Use one copy of Uoink at a time.

</details>
<!-- store-install:end -->

**On a Mac** (Apple Silicon, macOS 15 or later; preview): download `Uoink-3.22.0-macos-arm64.dmg` from the same release, drag Uoink to Applications, eject the disk and open Uoink from Applications. The app is signed and notarized, so macOS only asks its usual question about apps downloaded from the internet. If you want the browser button and don’t already have the Chrome extension, load it from the setup window. In the Uoink menu bar, choose **Install the uoink command**. You can also run `/Applications/Uoink.app/Contents/Helpers/uoink connect claude-code --write` directly. See [docs/mac/INSTALL.md](docs/mac/INSTALL.md).

The Chrome Web Store and the desktop app update separately. If Chrome offers an older desktop installer, use the release linked above. The desktop setup screen uses [store-config.json](extension/store-config.json) to decide whether to show **Add to Chrome**. Release maintainers can [check the submitted package](docs/store/SUBMIT-NOW.md).

On Linux, including Docker and headless agent sandboxes, see [docs/linux.md](docs/linux.md).

```sh
git clone https://github.com/ryanbiddy/uoink && sh uoink/scripts/linux/install.sh
```

For developers running from source, see [REQUIREMENTS.md](./REQUIREMENTS.md). Build the installer locally with `./build.ps1` (see [docs/build-installer.md](./docs/build-installer.md)).

## Phone inbox (optional)

Share a link from your phone's share sheet and Uoink captures it on your
computer, with no phone app. Three steps in **Settings > Capture > Phone
inbox**: deploy a small relay to your own (free) Render account, connect it,
then scan a QR code with your phone. The relay holds only the link and an
optional note, until Uoink picks it up or for 7 days at most.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/ryanbiddy/uoink)

Setup, the manual Shortcut fallback and the free-plan tradeoffs are in
[docs/relay.md](docs/relay.md).

## Privacy

Your saved corpora, screenshots, podcast audio, transcripts, library index and
diagnostic logs stay on your computer. Uoink has no account or cloud library.

Uoink sends no usage data by default. If you turn on "Share anonymous usage counts", it sends daily counts to usage.uoink.app: calls by tool name, known MCP clients, stdio or HTTP calls, captures by source and result, and library searches. It also says once when you have saved something, and once when you have saved again on another day. Reports include a random install ID, app version, operating system and major version, processor type, install type and hours counted. They never include content, URLs, titles, paths, search text, usernames, IP addresses or account details.

Sharing is off by default. In Dashboard > Settings > App > Usage sharing,
"See what is sent" shows the next report and the last ten sent reports with
their dates. Turning sharing off deletes the random ID, local counts and
sent history. UOINK_USAGE_SHARING=0 forces it off.

See the [usage payload and counting design](docs/usage-sharing.md).

Capture fetches the source you ask for. Podcast watches poll feeds you enable;
Auto-ingest can also download new episodes. An X post is read from X's own embed
service (`publish.x.com`). Long X posts and Articles that X cuts short use
FxTwitter only if you turn that switch on (off by default).
Transcription can download models with
your consent, and **Check now** (or the daily update check, off by default) contacts GitHub
for release information.

Optional AI features send relevant source text to Anthropic only with your own
API key. Comment Intelligence, Hook Type classification and entity extraction
are off by default; agent-requested analysis also requires your key. The key is
stored in the OS credential store. Content you pass to an AI client is handled
under that client's policy.

Read the [Uoink privacy policy](https://uoink.app/privacy).

## Docs

| Guide | What's in it |
|---|---|
| [Connect your agent](docs/connect-your-agent.md) | Setup for every client, toolsets and limits |
| [MCP tool reference](docs/v2-mcp.md) | All 100 tools, both transports, playbooks and discovery |
| [Video deep research](docs/research.md) | Find, capture, verify and publish |
| [Linux and Docker](docs/linux.md) | Headless installs for agents and sandboxes |
| [Mac install](docs/mac/INSTALL.md) | The signed app, the extension and the `uoink` command |
| [Phone inbox](docs/relay.md) | Share links from your phone |
| [Notifications](docs/notifications.md) | Keep background captures quiet |
| [Usage sharing](docs/usage-sharing.md) | The opt-in counts, field by field |
| [Security](SECURITY.md) | How to report a problem |

## Contributing

Bug reports and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md). To run from source, see [REQUIREMENTS.md](./REQUIREMENTS.md).

Ideas and questions go in [Discussions](https://github.com/ryanbiddy/uoink/discussions); bugs go in [Issues](https://github.com/ryanbiddy/uoink/issues).

## Disclaimer & Terms of Use

Uoink is designed and built for personal research, study, and original creator drafting. Users are solely responsible for ensuring that their use of captured media (transcript text, screenshots, and comments) complies with the Terms of Service, copyright policies, and API guidelines of YouTube, Reddit, X (Twitter), and any other source platforms. Uoink does not host, share, or claim ownership over third-party media.

## License

MIT. See [LICENSE](./LICENSE). Third-party components and their licenses are listed in [THIRD-PARTY-NOTICES.md](./THIRD-PARTY-NOTICES.md).

## Changelog & roadmap

See [CHANGELOG.md](./CHANGELOG.md) for version history and [ROADMAP.md](./ROADMAP.md) for what's next.

---

*Built by [Ryan Biddy](https://github.com/ryanbiddy).*
