# Uoink Privacy Policy

**Repository draft, not yet effective. Last reviewed 2026-12-14.**

This policy explains exactly what Uoink does and does not do with your
data. It is written to be read, not to be skimmed past. If anything here
is unclear, email us (see *Contact* below).

> Uoink was previously named Yoink. The magnet logo was always a U. Nothing
> about how your data is handled changed in the rename.

## The short version

Uoink sends no usage data by default. If you turn on "Share anonymous usage counts", it sends daily counts to usage.uoink.app: calls by tool name, known MCP clients, stdio or HTTP calls, captures by source and result, and library searches. It also says once when you have saved something, and once when you have saved again on another day. Reports include a random install ID, app version, operating system and major version, processor type, install type and hours counted. They never include content, URLs, titles, paths, search text, usernames, IP addresses or account details.

Uoink has no account or cloud library. It runs on your own machine. It contacts a source service when you ask it to capture
or check that source, the GitHub release API only when you click **Check now** or turn
on the daily update check (off by default), and
Anthropic only with your own API key: for automatic AI analysis you turn on,
a key test, or an AI action that you or a connected agent start on demand.
Optional ScrapeCreators discovery sends your search terms or creator identifier
with your key only after you enable it and authorize the call. The optional
phone inbox contacts only the relay address you set, on your own Render
account, after you turn it on. Optional podcast suggestions (off by default)
send a few topic words to Apple's podcast search about once a day after you
turn them on. The optional FxTwitter setting sends post IDs for cut-off text
and Articles. A second switch sends each saved X post ID for whole-thread
lookup. Both default off. The optional connected library (off by default)
shares the text of your saves only with one computer and one phone you pair,
over your own Tailscale network. The rest of
this document names those requests, browser visits from dashboard links,
and the local data they create.

## 1. What Uoink collects about you

Sharing is off by default. If enabled, reports contain only the counts and
app details listed above. The random UUID4 is made only when sharing is enabled.
It is not derived from hardware, an account, a path or a token. Turning sharing
off deletes it, the local counts and the local sent history. Turning sharing
on again creates a new ID.

The local helper writes a diagnostic log to
`%LOCALAPPDATA%\Uoink\server.log` on your own computer to help you
troubleshoot; that log never leaves your machine and is never sent
anywhere.

## 2. What leaves your computer, and when

Uoink makes these outbound requests:

- **Anonymous usage counts, only if you turn sharing on.** At most once every
  24 hours, the helper posts the report described above to
  `https://usage.uoink.app/v1/ping`. No report includes an IP address. As with
  any HTTPS request, the receiving service can see the connection IP address;
  this client does not control that service's access logs. The repository
  implementation makes no promise about server log retention. An offline
  attempt is silent and can be retried once in the next daily window.
  Isolated installs never send. `UOINK_USAGE_SHARING=0` forces sharing off.

- **Source capture — when you ask for it.** A YouTube capture downloads
  public video data, thumbnails, transcripts, comments, and metadata from
  YouTube and its delivery hosts. A pasted Reddit thread uses Reddit's public
  JSON endpoint. Saving a Hacker News thread sends the item ID to Algolia's
  public API at `hn.algolia.com`. For a comment link, Uoink also requests
  the parent story by ID. The linked article or video is a separate save.
  A pasted X post uses X's public syndication endpoint at
  `cdn.syndication.twimg.com`, and an X video's post text comes from the same
  endpoint. When X refuses that request, Uoink asks X's embed service at
  `publish.x.com` for the post and any post it quotes, and asks `t.co`, X's
  link shortener, where the links in those posts point. It does not open the
  linked pages. When you save a post from an open X tab with the extension, it
  also reads that post's text from the page and sends it only to Uoink on
  your computer. A web-page or podcast capture requests the
  user-supplied web page or podcast feed. When you paste an Apple Podcasts link,
  Uoink sends the show ID to `itunes.apple.com` to find the publisher's feed.
  For an episode link, it also requests the show's latest 200 episode listings
  and matches the episode on your computer. A web-page capture also requests
  the preview image the page names for its thumbnail, which can be on another
  host. For page saves, the site rules apply to the page, redirects and its
  preview image. The dashboard and extension can open public sites by
  default. Agents and queued page saves use the agent setting, which starts
  with listed sites only. A blocked site is refused in either mode.
  Import a list reads the list you paste from its source: HackerTube's
  public API at `hackertube.org`, the Algolia Hacker News API at
  `hn.algolia.com`, Reddit's public JSON, or YouTube through yt-dlp; it sends
  only the list's address. Those services receive the ordinary
  request metadata needed to answer, such as your IP address and Uoink's user
  agent, and may redirect the request to their own CDN.
- **Checking links before a save.** Running `uoink check` asks each source
  about the links you supplied. The requests carry your IP address and the
  request headers needed by the site.
  - For an X post, Uoink sends the post ID, a public token calculated from
    that ID and the language code `en` to `cdn.syndication.twimg.com`. When X
    refuses, it sends the post's address to `publish.x.com`.
    For Reddit, it requests the thread path as JSON from `www.reddit.com`.
    For Hacker News, it sends the item ID to `hn.algolia.com`. Blocking
    either the Hacker News site or Algolia also blocks this check.
  - For a web page, Uoink sends a HEAD request to the supplied address only
    if its site is listed and allowed. It does not follow redirects.
    Unreadable site settings suspend both page and Hacker News checks.
  - For playlists and channels, yt-dlp asks YouTube for the first page by
    list ID or channel address. For videos and Shorts without an API key,
    it requests the watch page by video ID. A video
    check can make up to two additional requests to YouTube for missing
    metadata. The shared scraper cooldown applies.
- **Followed YouTube channels and playlists.** When you follow a channel or
  playlist, Uoink checks its public feed at `www.youtube.com/feeds/videos.xml`
  using the channel or playlist ID. A later check can send the feed's previous
  ETag or modification date so YouTube can tell whether it has changed. These
  requests share the YouTube scraper cooldown.
- **Optional YouTube Data API.** If you set `UOINK_YOUTUBE_API_KEY`, video
  and Short checks send up to 50 video IDs per batch to
  `youtube.googleapis.com/youtube/v3/videos`. Uoink requests subscriber
  counts by channel ID from `youtube.googleapis.com/youtube/v3/channels`.
  Both requests carry your key in the `X-Goog-Api-Key` header. Research
  discovery uses the same requests for YouTube search results only when
  you have also allowed YouTube in `research_network_sources` and run a
  YouTube search.
- **Channel history YouTube check: only when you start it.** Reports and
  snapshots read only saves on your computer. Check YouTube for updates
  (`uoink channels refresh`) sends the IDs of up to 10 saved videos by default
  (100 at most in the CLI) to YouTube for current titles, views and dates. It
  uses the YouTube Data API requests above when `UOINK_YOUTUBE_API_KEY` is set,
  and otherwise one watch-page request per video through yt-dlp, with the
  shared YouTube pacing. Hidden saves and saves Uoink can't confirm are skipped
  and sent nowhere. Only if you also tick "Check YouTube thumbnails too"
  (`--thumbnails`, off by default) does Uoink request each video's
  `i.ytimg.com/vi/<video ID>/hqdefault.jpg` image. It keeps the image's
  SHA-256 hash and address in the video's local history, not the image.
- **Tailscale setup.** Requesting an HTTPS certificate for a computer puts
  its full Tailscale name in a permanent public log, even if you never pair a
  device. The log contains no library content. See
  [Tailscale's certificate guidance](https://tailscale.com/docs/how-to/set-up-https-certificates).
- **Connected library: only if you turn it on and pair a device.** It is off
  by default. Your devices connect over your own Tailscale network through
  Tailscale Serve. Uoink has no server in between and never changes your
  Tailscale settings. A paired computer receives a copy of each save's title,
  channel, type, save time, public source link, completeness, transcript lines
  or text body, comment text without author names, shelves, pins and notes,
  and a list of media files by label, type and size. Local paths,
  transcript lines held for review, the queue, settings and keys are not sent.
  Thumbnails, screenshots, video and audio stay on the computer that saved
  them and are sent only in pieces when someone on a paired device opens them.
  The read-only phone sees the same text through the computer it paired with
  and keeps text offline only for saves you choose. Tailscale carries this
  traffic under its own policy. See [docs/connected-library.md](connected-library.md).
- **Hacker News availability checks.** When source checks are enabled, Uoink
  sends the saved story ID to `hn.algolia.com` to check whether the story
  is still public. A save made from a comment link uses its parent story ID.
- **Anthropic API requests — only with your own key.** Uoink has no
  Anthropic key of its own and calls Anthropic's API only with your key
  (the one you saved, or one you type to test it), in these cases:
  - *Automatic AI analysis you turn on* (each is off by default): Comment
    Intelligence sends a capture's comments; Hook Type classification sends
    its title, channel, description, transcript opening and top comment,
    plus up to 8 of your past hook corrections (other captures' titles and
    channels with your reasons) as examples; Entity Extraction sends its
    title, channel and transcript. Each runs after a capture.
  - *On-demand AI actions that you or a connected agent start*: Comment
    Intelligence or Hook Type analysis requested through Uoink's MCP tools
    (these run even when the automatic options are off); Writing Studio
    generation that uses your saved key, from the dashboard when no agent is
    connected or when an agent asks for it (up to 8,000 characters of the
    chosen transcript or corpus text plus its grounding); and research
    playbook runs through authenticated `POST /playbooks/run` requests
    (including connected-agent requests using the saved key), which
    send the playbook instructions and a bounded packet from your library
    relevant to that playbook, such as titles, channel and creator names,
    URLs, chapters, transcript excerpts, top comments, earlier analysis
    summaries and metrics, including saved discovery rows when available,
    plus active writing style anchors for repurposing.
  - *A key test* when you choose to test your key (it sends only a short
    test message, no library text).

  Each on-demand action makes its own paid request (Comment Intelligence and
  Writing Studio may retry once, so one action can make two); a saved key
  starts nothing by itself. Local MCP playbook packets and copying a prompt make no
  Anthropic request from Uoink. Generate → Research uses a connected agent
  first, your saved Anthropic key otherwise, or prepares a prompt to copy
  when neither is available.
- **ScrapeCreators discovery: only if you turn it on and add your own key.**
  Discovery sends the creator handle, YouTube channel ID or search words you
  type, your key in the `x-api-key` header, and the Uoink user agent to
  `api.scrapecreators.com`. It sends no library content, transcripts or
  comments. Each confirmed request uses credits, with a default daily cap of
  25. Connected agents can spend only if you separately enable agent discovery;
  dashboard calls require an intent token from that click. Results are saved
  on this PC without third-party thumbnails. Picking results puts their URLs
  into the normal capture queue, which then contacts the source service.
- **Speaker labeling (diarization): when requested.** WhisperX uses pyannote
  to label speakers in local audio. Its alignment and speaker-model loaders
  may download model files, including from Hugging Face. The pyannote loader
  receives a Hugging Face token if supplied through `HF_TOKEN`,
  `HUGGINGFACE_TOKEN` or `HUGGING_FACE_HUB_TOKEN`, when the installed WhisperX
  supports it. These model-loading requests
  are separate from Anthropic analysis and the cached-only transcription-model
  check; Uoink passes the local audio path to the speaker-labeling pipeline.
- **Phone inbox (Uoink Relay): only if you turn it on.** It is off by
  default. When on, the helper contacts only the relay address you set,
  sending your pull token in the `Authorization` header, to list waiting links
  and delete each one after it captures it. Uoink sends nothing else to the
  relay: no library content, transcripts or settings. The relay runs on your
  own Render account, not a Uoink server. It holds a shared link and an
  optional note, with an ID, the time it arrived and a hash of the link that
  stops duplicates, until Uoink picks it up, or for 7 days at most, and its own
  log lines record only method, route, status and duration. To slow down
  token guessing, it also keeps the network address and time of failed
  sign-in attempts in memory for its 10-minute limit. Render, as the
  host, handles those requests under its own policy. Capturing a picked-up
  link then contacts its source service as above. To draw the phone setup QR
  code, the dashboard also asks your relay for its push token
  (`GET /v1/pairing`, with the pull token). The QR code is drawn on your
  computer, and the push token rides in the part of the link after `#`, so
  opening the link never puts it in a server log. The phone page then keeps
  the push token in the phone browser's local storage and sends it to your
  relay only to authorize each link you send. An Android share opens the
  phone page with the shared link in its address, so the relay receives it
  then (its own log records only method, route, status and duration, not the
  link). The link is saved only when you
  tap Send. See [docs/relay.md](relay.md).
- **Podcast suggestions: only if you turn them on.** They are off by default
  (Settings, Suggest podcasts). When on, Uoink picks up to 4 topic words or
  short phrases that recur in the titles of your saves and of podcast shows
  in your library, and sends each one as
  a search to Apple's podcast search at `itunes.apple.com`. It never sends
  titles, links, transcripts or notes, and with fewer than 5 saved items it
  sends nothing. It refreshes about once a day (an hour later if a try
  fails), or when you press Refresh (at most every 10 minutes). Episode
  artwork loads from Apple's image servers. If a result has no feed address,
  Save or Follow show asks `itunes.apple.com` for it by the show ID Apple
  returned. Save then captures the episode like any podcast capture. Apple receives the normal request metadata, such as
  your IP address and Uoink's user agent.
- **FxTwitter for long X posts and Articles: only if you turn it on.** It is
  off by default (Settings, Capture, "Get full long posts and Articles
  through FxTwitter"). X's public endpoint cuts long posts short and does not
  give Article bodies or the author's later posts in a thread. With the switch
  on, Uoink sends post IDs to FxTwitter, a free community service, in the
  following cases.
  - Only if you also turn on "Get whole X threads through FxTwitter"
    (`fxtwitter_thread_lookup`), every X post you save from the dashboard,
    extension, CLI or connected agent sends its ID to `api.fxtwitter.com/2/thread/<post ID>`
    for the author's thread. This second switch stays off on upgrade.
  - a post in that save that X cut short or that only links to an Article,
    when the thread lookup is off or its answer did not include that post: one request to
    `api.fxtwitter.com/2/status/<post ID>` for that post. With whole-thread
    lookup on, this also covers a post that X's embed service supplied.
  - an X video you save whose post text X cut short: one request to
    `api.fxtwitter.com/2/status/<post ID>`.
  - the "Fix cut-off X posts" job in Settings, Library and export: one
    request per older save that X cut short, one at a time, only after you
    press Start.
  Answers are kept in memory for 30 minutes, so saving the same post again
  soon asks nothing. FxTwitter sees only the post IDs, your IP address and
  Uoink's user agent, never your library, notes or sign-ins. With the switch
  off, Uoink never contacts it.
- **GitHub release check — only when you click `Check now` or turn on the
  daily check.** The daily check is off by default. When on, the dashboard
  asks at most once a day. Either way it requests the latest Uoink release
  record from `api.github.com`. It sends no corpus content or usage event.
  GitHub receives the normal request metadata.
- **Update download — only when you press `Update now` (`Download update` on
  a Mac).** Uoink then downloads that release's installer and
  `SHA256SUMS.txt` from `github.com` (and GitHub's release file hosts), checks
  the installer against the published checksum, and runs it only if it
  matches. Nothing downloads an update on its own.

The dashboard and extension use bundled Inter, Bungee and JetBrains Mono
fonts. They make no Google Fonts requests to `fonts.googleapis.com` or
`fonts.gstatic.com`.

The dashboard makes no features-manifest request to
`https://uoink.app/api/features-manifest`, on load or when switching views.
The Features view, remote loader, and bundled fallback catalogue have been
removed.

Dashboard links open when you click them. The dashboard checks three kinds
of external link before opening a browser:

1. **Remote or server-supplied URLs**, except captured source links, must use
   HTTPS and have the host `uoink.app` or a subdomain of it. Uoink help links
   use this same restriction.
2. **Fixed product links** must match an exact origin and path: the repository
   at `https://github.com/ryanbiddy/uoink`, its `/blob/main/CHANGELOG.md`,
   `/blob/main/docs/relay.md`, `/releases`, and `/issues` pages; `https://claude.ai/new`;
   `https://claude.ai/download`; `https://twitter.com/intent/tweet`; or
   `https://youtube.com`. Queries and fragments are blocked, except the
   tweet intent's dashboard-built `text` and/or `url` parameters, each at
   most once. Opening X sends the draft in that query. Send to Claude copies
   the Markdown locally and opens a new chat; you paste it there yourself.
3. **Captured-content source links** include Watch on the source, Markdown
   links, reader timestamps, and Activity source names. They may use HTTP
   or HTTPS, but cannot contain credentials or a non-default port. All
   IP-literal hosts are blocked, including loopback (`127.0.0.0/8`, `::1`),
   `0.0.0.0`, private ranges (`10/8`, `172.16/12`, `192.168/16`, `fc00::/7`),
   and link-local ranges (`169.254/16`, `fe80::/10`). `localhost`,
   `*.localhost`, `.local`, and `.internal` hosts are also blocked, including
   trailing-dot forms. This checks the URL, not DNS resolutions or redirects.

All three kinds reject embedded credentials, control characters, backslashes,
and malformed URLs. A refused link shows a blocked message and calls neither
the native URL opener nor the browser opener. A copy action cannot replace
that message with a success toast. The local Startup action is a separate,
narrow exception: the exact `/splash` URL on the dashboard's own loopback
origin, without a query or fragment. Open YouTube uses the fixed product
link through the same check, with no helper-side open or focus request.
Allowed visits send the destination site ordinary browser request metadata.

Uoink sends nothing to its usage service by default. Optional usage reports
contain only the fields listed above. Uoink sends no crash reports. The
extracted corpus, screenshots, and files stay on your computer, except what
the connected library shares with devices you pair.

Dashboard > Settings > App > Usage sharing includes "See what is sent".
It shows the next report with current counts and the exact last ten reports
sent successfully, each with its UTC date. The first dashboard visit offers
a one-time choice with "No thanks" as the default. Dismissing it keeps sharing
off; it does not appear on the splash screen.

### Local data persistence

On a Mac (the Apple Silicon preview, from 3.11.2), Uoink keeps the same items
in macOS locations:

- captures, including `_yoink-trash`, in `~/Desktop/Uoink/`;
- the library index, settings, helper state, discovery runs, optional usage
  counts and the extension copy in `~/Library/Application Support/Uoink/`;
- the Anthropic and ScrapeCreators keys in the macOS Keychain, via `keyring`,
  under the same service and usernames as on Windows;
- login-startup logs in `~/Library/Logs/Uoink/`.

The paths below are the Windows locations.

Uoink stores the following on your Windows machine:

- **Uoinked corpora** — `%USERPROFILE%\Desktop\Uoink\<topic>\<slug>\` (an upgraded install may keep a pre-rename `%USERPROFILE%\Desktop\Yoink\` until you opt in to move it). Plain markdown + JSON + screenshots. Yours to read, edit, delete.
- **Library index** — `%LOCALAPPDATA%\Uoink\index.db`. SQLite database with FTS5 search index, taxonomy classifications, entity graph, queue, and corrections. The file itself is never transmitted. With the connected library on, separate tables in it also hold the shared text copies and connected-library edits that sync with the paired computer.
- **Connected library pairing.** `connected\device.json` beneath the local
  data folder, readable only by your account where the system supports it.
  It holds this computer's device ID, private address and pairing keys.
  Disconnect removes the connected copies on this computer and first writes
  your connected-library edits to `connected\my-edits-<device>.jsonl`. The
  other computer keeps its copies until you disconnect there too. A phone keeps
  the text you chose to keep offline in its browser until you choose Forget
  phone on it.
- **Channel history.** `channel-history\` beneath the local data folder,
  one file per saved YouTube video with dated titles, views, publish dates and
  thumbnail addresses and hashes. It holds no transcript or comment text.
- **Anthropic API key** — Windows Credential Manager, via Python `keyring`. Service `Uoink` (migrated from the legacy `Yoink` service on first launch), username `anthropic_key`. Never stored in plaintext in any settings file.
- **ScrapeCreators API key** — Windows Credential Manager, via `keyring`,
  username `scrapecreators_key` in the same service.
- **Phone inbox pull token** — when you save one, Windows Credential Manager
  via `keyring`, username `relay_pull_token` in the same service.
  `settings.json` keeps only the relay address, the on/off choice and the
  check interval.
- **Isolated test profiles** — keep all three of these in `credentials.json`
  inside the profile folder, readable only by your account where the system
  supports it, and never touch Credential Manager. There is no fallback to the
  normal profile. Before 3.17.0 they used the Credential Manager service
  `Uoink-isolated-<hash>`. Uoink no longer reads those entries, and you can
  delete them.
- **Discovery runs** — `discovery\runs\<YYYY-MM>\<run_id>.json` beneath the
  local data folder. These store the submitted query, handle or channel_id;
  run identity, provider, endpoint, mode, platform and fetch time; credit counts,
  daily cap and page/item coverage; normalized candidates (URLs, IDs, author,
  caption, publication time, duration and metrics), computed baselines, queue
  receipts and capture state. Standard error envelopes are also stored for
  partial and failed runs. Raw vendor responses, thumbnails and API keys are
  not stored in run files. All these run records are removed by the daily purge
  once older than 90 days. Local playbooks may reuse eligible snapshots up to
    30 days old. Local library lookup or credit-summary errors do not discard
    fetched candidates. If saving a fetched run fails, its normalized results are
  returned to the dashboard and retained in helper memory until a local save
  succeeds or the helper exits. The dashboard shows the save failure and can
  retry saving without another provider request. Deleted and unavailable
  captures are shown separately from failed capture attempts.
- **Soft-deleted uoinks** — when you delete a uoink from the Memory page, the folder moves to `%USERPROFILE%\Desktop\Uoink\_yoink-trash\<topic>\<slug>__deleted-<timestamp>\`. The content remains readable on disk for 30 days, then is automatically purged by the helper on startup or every 24 hours thereafter. To delete immediately, manually remove the folder from `_yoink-trash`.
- **Optional usage counts**: `usage-counts.sqlite3` in the local data folder.
  The helper and stdio process use SQLite transactions to record counts safely.
  The database holds the active random ID, bounded counts, the daily send gate,
  any pending retry and the last ten successful reports. Disabling sharing
  erases the ID, counts, pending report and sent history; the send gate remains
  so toggling cannot cause more than one attempt in 24 hours.
- **Helper state** — `server.log`, `token.txt`, `server.pid`, the v2.1 migration markers (`.migration-complete`, `.migrated-from-yoink`), and migrated legacy files (`jobs.json.migrated`, `taxonomy.json.migrated`) live alongside `index.db` under `%LOCALAPPDATA%\Uoink\`.

Library text leaves your machine through Uoink's Anthropic integration only
with your saved key, for the automatic analysis you turn on or an on-demand
AI action that you or a connected agent start, and through the connected
library only to devices you pair (see section 2).

## 3. Your API keys

Optional AI features use your own Anthropic key; optional discovery uses your
own ScrapeCreators key. Uoink stores both in **Windows Credential Manager**,
the operating system's encrypted credential store. Neither key is kept in
plaintext, written into `settings.json`, or returned by `GET /settings`.

Your Anthropic key goes only to `api.anthropic.com` in the request header for
automatic analysis you enable, a key test, or an on-demand AI action that you
or a connected agent start. Turning off automatic analysis does not disable
those agent-requested calls with the saved key. Your ScrapeCreators key goes
only to `api.scrapecreators.com` in the `x-api-key` header for a confirmed,
authorized discovery call or balance test. There is no Uoink cloud server
that receives either key.

## 4. Your control over your data

- **Turn usage sharing off at any time** in Settings > App > Usage sharing.

- **Clear your API key at any time** from dashboard Settings > AI features. If
  Anthropic rejects the key (for example, an expired key), Uoink also
  clears it automatically.
- **Disable automatic AI analysis at any time** from dashboard Settings > AI features.
  Key tests and on-demand AI actions (agent-requested Comment Intelligence or
  Hook Type analysis, Writing Studio saved-key generation and research
  playbook runs) remain separate actions. Clear your saved key to prevent
  any of them from using Uoink's Anthropic route.
- **Clear the ScrapeCreators key and turn discovery off** in settings to stop
  paid discovery. Agent discovery has its own off-by-default setting. A
  ScrapeCreators 401/403 marks the key invalid but keeps it until you replace
  or clear it. Previously saved candidates can still be queued with a new
  dashboard intent or enabled agent consent; that action uses no SC credits.
- **Pause or disconnect the connected library at any time** in Settings >
  Library and export > Connected library. Remove phone ends a phone's access.
  On a phone, Forget phone clears its key and offline copies.
- **Uninstall Uoink at any time.**
  To fully remove Uoink and its data:
  1. Remove the extension from `chrome://extensions/`.
  2. Uninstall the helper from Windows Settings → Apps.
  3. Optionally delete `%LOCALAPPDATA%\Uoink\` and
     `%USERPROFILE%\Desktop\Uoink\` to remove all Uoink-managed data,
     including the index, trash, and uoinked corpora. (A pre-rename install
     may also leave `Yoink` copies for up to 7 days before the helper removes
     them.)

  On a Mac, close AI clients that use Uoink, then run
  `bash /Applications/Uoink.app/Contents/Resources/scripts/mac/uninstall.sh /Applications/Uoink.app --remove`.
  It removes the app and its login item and keeps your data. Then optionally
  delete `~/Library/Application Support/Uoink/` and `~/Desktop/Uoink/`, and the
  `Uoink` entries in Keychain Access.

## 5. Third parties

Uoink contains no data brokers, analytics SDKs, advertising networks, or
third-party trackers. The third parties it can contact are the source service
you ask it to capture (for example YouTube, Reddit, X, or a supplied web/feed
host), Anthropic for enabled automatic analysis, key tests or AI actions that
you or a connected agent start with your key, ScrapeCreators for authorized
discovery or balance checks after you enable it, the relay you deploy to your
own Render account if you turn on the phone inbox, Apple when you paste an
Apple Podcasts link or turn on podcast suggestions, Google for the optional
YouTube Data API, FxTwitter for text or whole threads when you enable those lookups,
Hugging Face for model
loading during requested speaker labeling, and GitHub when you request an
update check. Their handling of request data is governed by their own
policies and, where applicable, the terms of your account. The connected
library contacts no third-party service itself. Your own Tailscale network
carries it.

## 6. Children

Uoink is a productivity tool for capturing and analyzing source material. It is
not directed at children under 13. Uoink has no age gate because it
collects no personal information from anyone — there is nothing to
age-gate.

## 7. Changes to this policy

This repository copy is a draft and is not yet effective. Before a policy
update takes effect, its header will name the version and effective date. A
material change to how Uoink handles data will also be communicated through an
in-app notice or the release notes of the extension update that introduces it.

## 8. Contact

Questions, concerns, or corrections: **hi@uoink.app**

---

*Uoink is free and open source (MIT-licensed). You can read exactly what
it does in the source code at https://github.com/ryanbiddy/uoink.*
