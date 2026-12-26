# Changelog

All notable changes to Uoink are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). This project follows [semantic versioning](https://semver.org/spec/v2.0.0.html).

> Releases through 2.0.0 shipped under the product's original name, **Yoink**.
> Those historical entries are left unchanged. The product was renamed to
> **Uoink** in 2.1.0; see below.

## [Unreleased]

### Fixed

- A Windows update finishes while an AI app is connected to Uoink. Setup copies the new
  version next to the installed one, then switches files by renaming them, which Windows
  allows while a program runs from them. It used to stop at the first file in use and
  leave a mix of two versions. Uoink keeps running during the copy and is off for about
  a minute or less at the end.
- If another program has one of Uoink's files open, setup says which program to close before
  it stops anything. If an update stops later, the version you had comes back and starts
  again. That covers a full disk, a cancelled setup and a computer that turns off halfway:
  the next run of setup repairs what was cut off.
- Updating and uninstalling on Windows no longer delete files that setup did not put there.
  Topic folders edited in Settings and Python packages you added to Uoink's own Python stay.
  If a new version needs the name of a file of yours, yours moves to `kept-files` in Uoink's
  folder. This starts with the first update to this version.

### Changed

- A Windows update needs free disk space for a second copy of the program (about 2.5 GB) while
  it runs.
- **Transcribe again** says why it can't replace a transcript when the note differs from the one
  Uoink recorded, which includes the comments Uoink adds after a save. It now stops before
  downloading the audio, and says that nothing was changed. It used to report
  `revision_unavailable` after transcribing.

## [3.22.0] - 2026-12-25

### Added

- Chat apps using `core` can now save X posts, articles, notes and Reddit threads,
  check for saved links and watch playlists. The MCP server offers 100 tools by default,
  42 with `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Changed

- Setup starts with a paste box: save a first video before adding the browser button. It shows
  the save's progress, then offers **Open it** to read the saved video in the dashboard. A 19-second example is one
  click away. The window opens in the middle of the screen. In the corner, its footer sat
  behind the taskbar.
- Setup, the README and the Sources page offer the Chrome Web Store listing first.
  Loading the bundled extension stays available under Advanced.
- Video capture uses yt-dlp 2026.12.06 (was 2026.10.26) with yt-dlp-ejs 0.9.0.
- The installer updates filelock to 4.3.0, which fixes published security advisories.
- The relay uses redis-py 8.2.1.
- Saved and cancelled queue rows are dropped after 30 days. Failed rows stay so you can retry them.
- If you already turned on `keep_media` for Shorts, full and lite saves now
  also keep native X videos [up to the X limit](docs/surface-maps/short-video-capture.md#keeping-the-media-file-e-1-opt-in).
  Connected Library can offer those files to a paired device. The setting
  stays off by default. Unknown lengths, external links, light saves and
  chunked saves don't qualify.
- When a post URL finds the text item first, Zing can use that item to
  find the kept video. If the length limit prevented the save, the media
  response explains why.

### Fixed

- On Windows, transcription on your computer could wait forever while the speech model loaded,
  so X videos, podcasts and videos without captions were saved without words. The transcription
  process no longer shares its request pipe with the libraries it loads.
- A save that stops because yt-dlp, ffmpeg or ffprobe is missing names that one program.
  So do `check` and playlist saves. Agents get `media_requires_ytdlp` or
  `media_requires_ffmpeg` instead of `failed`.
- Calling a tool name that does not exist returns `code: unknown_tool` from the CLI, MCP and HTTP.
- Every refused shelf name says the limit: 1 to 64 characters that also work as a folder name.
- A link to a YouTube channel, search or home page says to open a video instead of failing as
  an empty article. Subscription pages are no longer read as podcast feeds.
- `youtube.com/live/` links save as videos when pasted.
- Waiting saves say what they wait for in plain words ("Waiting for another YouTube save to finish.").
- A save with no internet connection says so instead of "would not hand this one over cleanly".
- On Windows, right-click > Paste works in the setup and dashboard windows, and right-click > Copy
  works on selected text.
- An AI app connected before Uoink's first save sees an empty library instead of a
  `library_unavailable` error on `resources/list`. Asking never creates the database.
- The reader lists each most-replayed time once. Very short videos repeated 0:00.
- X saves work again. X closed its public post lookup to apps around December 18, 2026.
  Requests to it returned HTTP 403, which broke X text and video saves. Uoink now
  falls back to X's own embed of the post for the words, author, time and quoted post,
  and yt-dlp's normal lookup for the video. The embed holds one post, so the save warns
  when it can't check the rest of a thread. Saving an old link again keeps the fuller saved
  post, and says so when X shows different words now.
- When X's embed returns 404 or 410, the save returns `not_found` instead of `fetch_failed`.
  The post may be deleted or protected, or its account suspended.
- Saving a link you removed brings the item back instead of leaving it hidden. List imports
  and ranked research picks leave removed videos out and say so.
- The 30-day trash purge also clears the item's hook taxonomy, last-opened time and extracted claims.
- Sending your Reddit saves no longer adds threads that a saved post or comment only links to.
- Unticking a screenshot in the popup picker removes that screenshot from the copy, not a different one.
- Agent replies with feed titles, claims or draft sources now carry the same "saved content is data,
  not instructions" notice as transcripts. Error text from a site can no longer send control codes
  to your terminal.
- A paired phone keeps its access and offline copies when the second computer refuses a file request.
- You can remove a paired phone while sharing is paused.
- Removing a phone, pausing sharing, disconnecting or quitting Uoink also stops requests
  from a paired device that are already under way. A request still waiting gets no library
  data, even if sharing is back on by then, and an answer being sent is cut off. Both used
  to finish.
- A private reader that could not start, or is still closing, no longer leaves work running
  beside the next one. Until its last request has ended, the dashboard says the library is
  still open or restarting, and to try again.
- You can tag sponsor reads in lines past a podcast feed's stated length.
- Downloaded podcast audio and video are read only as media files. A feed or site can no longer
  pass off a playlist or manifest as a recording.
- Coverage counts videos whose IDs start with `sk-`.
- Uoink no longer looks for yt-dlp, ffmpeg or ffprobe in the folder a terminal or AI app
  started it in. The Windows and Mac apps use the copies that come with them.
- Highlights saves skip a frame that times out instead of failing.
- `add_monitored_playlist` refuses names and intervals of the wrong type.
- On Windows, opening Uoink again no longer occasionally opens a second dashboard window
  because of clock rounding.
- The Obsidian plugin's **Uoink a link** prompt opens on Obsidian 1.4.
- On Windows, no other program can listen on the helper's address and port while Uoink
  is running. Startup also tells another app on that port apart from a second Uoink.
- Downloads that stop because YouTube asks for a bot check say so, and agents get a code for it.
- Videos with very long titles save on Windows. The folder and file names stay inside the
  Windows path limit.
- The private reader answers a refused request instead of dropping the connection, which a
  paired device on Windows could see as a network error.
- Opted-in usage counts resume if their background thread could not start once.
- Uoink now warns when a video's captions stop early. When the captions of a video ten
  minutes or longer end before 90% of it, local readers add `caption_coverage` (state
  `cut_short` under 25%, `ends_early` from 25%, reach, covered and duration seconds, and a
  note such as "The captions stop at 0:39 of 30:00"): saves, `/extract` busy and timestamp
  replies, `has`, lookup, search with `search_details=true`, recent, `get`,
  `get_library_item`, queue receipts, `get_transcript`, timed cues, the dashboard's details
  and research. CLI text output prints the note. Research counts a `cut_short` source as
  partial, not ready ("0 ready; 1 partial (captions stop early)"). A background scan
  checks older saves and records the result in the index, up to 25 rows and 32 MB per pass.
- This is a warning only. Completeness verdicts, `has --complete` exit codes, refetch,
  retry, queue and save behavior are unchanged, and no transcript file is written, backed
  up or restored. A truthful "incomplete" verdict would make existing callers run a full
  save again, which can overwrite transcript edits; that waits for coordinated transcript
  writing. The connected library's documents and choice between copies are unchanged.
- Videos of about an hour or more open in the Reader with their screenshots.
  They fell back to raw text because their details file was over a 2 MB limit.

### Known issues

- With `keep_media` on, a video file kept from X has no sound. The words are not affected:
  Uoink fetches the audio for the transcript separately.
- A Windows update stops half way when another program, such as a connected AI app, is
  using Uoink's files. Close it and run the installer again.
- If you put an older `index.db` back on one of two paired computers, they can stop updating
  each other until you pair them again. 3.21.0 does the same. See
  [Restoring a backup](docs/connected-library.md#restoring-a-backup).
- After installing 3.22.0 on paired computers, don't go back to 3.21.0. An older transcript
  could replace a newer one if both computers saved the same video.

### For contributors

- `python scripts/run_tests.py` runs nearly every test in 5 to 10 minutes, and `--full` runs
  what CI runs. The Windows tests in CI take 20 to 40 minutes. They took about 90.
- `verify.md` and `REVIEW.md` say how to check a change and what blocks a merge.
- GitHub Actions builds the unsigned Windows installer for changes that can affect it.
- CI runs the OpenRouter cookbook tests.
- The Obsidian and Raycast plugins' lint tools and the Tauri prototype's Vite moved to versions
  without published advisories. None of them ship in Uoink.
- `docs/security.md` lists the Python advisories that wait on WhisperX and why each one stays.

See the [3.22 release notes](docs/release/RELEASE-NOTES-3.22.0.md) for what to do first and what still doesn't work.

## [3.21.0] - 2026-12-15

### Added

- **Check coverage** compares a report with a shelf by item ID. You can recover passages from omitted saves and preview which failed captures would retry.
- **Check a script** locates quotes in saved transcripts and checks source links and times. Open the passage to review its context.
- **Compare channels** records views, titles and thumbnail observations. It compares videos from the same channel at similar ages, shows opening lines and groups questions from saved comments.
- **Connected library** lets two computers share searchable copies over Tailscale. You can pair a read-only phone and keep selected text offline. Sharing starts off.
- YouTube saves can use captions only, require the original language or make a sheet of timestamped highlights. You can tag sponsor reads, correct chapter labels and skip tagged ranges in searches and exports.
- `uoink doctor` checks the local setup. `uoink serve doctor` still prints the detailed helper report. Queue status includes active jobs and shows which ones you can cancel.

### Changed

- Agent and CLI video saves use light mode when no preference is stored. Upgrades keep saved settings. Manual saves still default to full.
- Saved search results report what's missing. The default corpus v1 response keeps its existing fields for older clients.
- The MCP server still offers 100 tools. Whole-item reads over 48 KiB require `full=true`. Finished jobs keep item identifiers so you can read a passage without fetching the whole result.
- The library upgrades from schema 44 to 46. Windows builds check the staged database, modules and dashboard files before creating an installer.

### Fixed

- Fixing a cut-off X post while a batch repair was running could process the same repair twice and show the wrong result. Both requests now share the completed repair.
- Retrying a failed YouTube save from another browser could lose the timestamp or download video after you chose captions only. Activity now clears the failure when a retry adds the pin to an existing save.
- A YouTube Short could lose its label on the way to the library. That also prevented a full save from keeping the clip when `keep_media` was on. The Short and its watch link still share one library entry.

See the [3.21 release notes](docs/release/RELEASE-NOTES-3.21.0.md) for examples and upgrade details.

## [3.20.0] - 2026-12-11

### Added

- Check that a batch can write to its output folder with `uoink status --check-output`. A failed write check leaves waiting captures and their retry counts intact.
- Resume a research preview with the same picks and download permissions. `--sources library` uses saved transcripts only, even with `--yes`. On Windows, PowerShell can send JSON through `uoink call --args-file -`.
- Open a citation in a Research report with **Read at** to see the exact line in your saved transcript. Back returns you to that claim.
- Pick a few research sources with **Clear selection**. **Use saved** now skips missing transcripts without starting a download. In a mixed selection, only videos marked new can start downloads. Agents can use `saved_only` for the whole request or `saved_keys` for individual picks in `research_capture`.
- Start a draft from a saved item without connecting a writing agent. The preview, Copy and Save follow your edits. Reloading a saved draft restores its source and format. A name in the byline stays a name instead of turning into a guessed handle.
- Search a saved transcript and open a matching line at its timestamp. **Copy quote** takes the words, title, time and available source link. The Reader also links to replay peaks when the source supplied them.
- Use `--batches` with `pack` or `export --flat` to split a large shelf into numbered folders. One index lists the full export. With `--cues`, audit `cue-coverage.jsonl` to find videos missing timed lines.
- Compare a digest with your shelf using `uoink audit --covered-by`. Missing IDs give exit 3. Use `--videos-only` to check videos and Shorts.
- Use `--audience-sample` to combine each video's 40 most liked and 20 newest saved comments. Known uploader comments stay out. Older saves flag unknown uploader status.
- Add `--cues` or `--comments` to `uoink pack` or `uoink export --flat` for separate files of timed transcript lines and viewer comments.
- Save a link on Research and then on Clocks to keep it on both shelves. A complete save can gain a shelf without another download or copy. Library filters, counts and exports find it on either shelf.
- Export a shelf with `uoink pack --shelf NAME --output DIR` for cited text parts, or `uoink export --shelf NAME --flat --output DIR` for one Markdown file per item. Both include source and completeness indexes and report missing text.
- Audit a shelf with `uoink audit --shelf NAME` to count items with words, incomplete saves, duplicate links and file bytes. `uoink shelves counts --size` adds size and completeness to shelf counts.
- Save a video with `uoink capture URL --light` or `detail=light` over MCP to keep the transcript and up to 20 top comments without screenshots or a raw comments dump.
- Set `agent_default_detail` to `light` to use light video saves by default in the CLI and MCP.
- Single saves report whether the item is complete and which content is missing.
- Use `uoink has --complete` or pass `complete_only: true` to `uoink_has` to find links without a complete save. Older saves Uoink can't judge are reported as `unknown` and are not counted as missing unless you add `--strict` (`strict: true`).
- A queued or failed save reports how complete the link's existing save is, or `none` when nothing is saved yet.
- Add links or a file with `uoink queue add`. Uoink remembers each link, its shelf and its priority after a restart.
- Check progress, pause, resume, cancel or retry queued saves. Use `uoink queue run` on a headless machine. Stop a foreground run from another terminal with `uoink jobs cancel`.
- YouTube requests now share a pace across the helper and CLI. A waiting CLI capture reports the delay.
- During a YouTube pause, adding a video to a session queues it for that session. The extension button shows Queued when the video has to wait.
- Older helpers leave new queue entries for 3.20 to finish. Uoink backs up the index before upgrading an existing queue.
- Use `uoink jobs` to see active captures and cancel work by ID.
- Check YouTube views and channel subscribers with an optional Data API key. Research can use the same counts to find videos with unusually high views for their channel.
- See the most replayed ranges when a video's ordinary metadata includes a heatmap. Captures save those ranges alongside the transcript.
- The MCP server now exposes 100 tools by default, 36 with `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`. The new one is `uoink_has`: check which links are already saved before starting a batch.
- Name a shelf when saving one link from an agent or the CLI. A queued save remembers your choice.
- Check a batch of links with `uoink has` and see how many items each shelf holds with `uoink shelves counts`.
- `uoink check` looks up links before you save them: whether each one is there or gone, its title, channel, views and subscribers, and whether it is already saved. It never changes your library. Without an API key, a video check makes up to three scraper requests. During a shared cooldown, scraper checks return a retry delay. Video and Short checks with a YouTube Data API key can continue.
- Filter YouTube results by subscriber count and views per subscriber in Research, `uoink research` and `uoink check`. Reuse a question and its filters with your current sources and limits.
- An outlier score, views divided by subscribers (counting a channel under 1,000 subscribers as 1,000), shows on `uoink check` results and on research candidates. `uoink research --sort outlier` lists and captures the highest first.
- Single saves report the item ID, shelf and retry status. The [CLI reference](docs/cli.md) documents exit codes and shell quoting.
- A new whole-thread switch in Settings, Capture sends each saved X post ID to FxTwitter. It starts off, including after upgrade, and requires the existing long-post and Article switch. With both on, Uoink looks up the author's own earlier posts (up to 25) and later posts (up to 100), each with its full text. A save says when some were left out. This works the same from agents, the CLI, the dashboard and the extension.
- An X post save says how complete it is: `posts_saved`, `cut_off_reason`, `later_posts_checked` and a plain `notice` that says what is missing and how to get it.
- Web pages you save from the dashboard or the extension now come from any public site without adding the site first. Your site list stays. Agents (MCP, the CLI, the phone inbox, other apps) still save only from listed sites; to let them save any public page, set `agent_page_capture` to `public` in settings. To keep your own saves to the list too, set `page_capture_sites` to `listed`.
- Block sites from page capture with `page_blocked_sites` in settings. A blocked site is refused (`host_blocked`), also when a page redirects to it, for its preview image, and for Hacker News links.

### Fixed

- Uoink checks where saved files point before it opens or replaces them. If you use hard links for backups or link folders inside your library, see the [upgrade notes](docs/release/RELEASE-NOTES-3.20.0.md#upgrading).
- Each redirect gets its own destination check. Uoink also checks the program and arguments before it starts yt-dlp, FFmpeg or FFprobe.
- The Library updates after a page or thread finishes saving, even if you paste the next link while you wait.
- The Reader keeps article text inside some page layouts it mistook for a table of contents. Linked illustrations open from their captions, and code examples keep their punctuation.
- Fixed a freeze when Activity opened alongside podcast suggestions, Writing Studio, Settings or Sources.
- Sources now shows starts and reservations separately. The daily limit applies to each source. Channel links and controls wrap on narrow phones.
- Light video saves with captions say **Transcript ready**. When no comments come back, you can open the details and try again without a failure warning.
- A waiting light save stays light when a research run picks the same video. If a caption request fails, the queue keeps the copy and retries the missing words.
- YouTube caption tracks with rolling lines and a final clear now keep the spoken words without repeating the previous line.
- Outlier ranking now runs before the per-channel limit. An omitted YouTube API result keeps the last saved pair of view and subscriber counts.
- Page saves keep the article when a site uses footer or sidebar names for its page layout, including arXiv and MDN. Hidden text and navigation are still excluded.
- Videos with an empty caption segment and no spoken words now qualify for transcription backfill, including older saves whose transcript shows only timestamps.
- Saving a video from another site again keeps its stored words and comments when the site's captions have none.
- Unlisted pages use the usual web ports. Uoink refuses DNS answers that point to a private address, this computer or its public IPv6 /64. The static fetch checks redirects and preview images. Use the extension for pages that need JavaScript.
- IPv6 site-local addresses (fec0::/10), the PCP and TURN anycast addresses and the old 6to4 relay range are refused like other private addresses, and so is a DNS answer that is not an address.
- A page save stops after 45 seconds and its preview image after 20, however slowly the site answers, and a redirect's body is never downloaded. Agents can run at most 4 page saves at once; the next one is told to try again (`busy`).
- If Uoink cannot read the saved site rules, page capture pauses until the file is repaired. Agents cannot change the owner's settings or site list through the capture tools.
- Single saves report when only the post text landed. The CLI exits 5 if the video failed or 4 if it can be retried.
- On a partial save, `--text` prints the video error message and `video.error` redacts local paths.
- A missing ffmpeg or yt-dlp is named in the capture error when Uoink knows which program it tried to run.
- When YouTube asks for a bot check, Uoink queues the video (`queued: true`, `reason: youtube_bot_check`) or refuses the save (`code: bot_check`). Both exit 4. Wait, then run it again or let Uoink retry a queued video.
- A bot-check or caption rate-limit refusal includes the wait in seconds when the shared YouTube pacer has an active cooldown for this profile.
- A subtitle or bot-check warning no longer hides a video's final error. Region restrictions report `blocked`. Removed or unavailable videos report `not_found`.
- `uoink status` shows when the helper will try YouTube again after a bot check.
- `uoink has --shelf` finds a shelf whose name is typed or stored with repeated spaces.
- A failed save reports an error and releases its shelf choice. `uoink has` counts each saved item once across different spellings of its link.
- `uoink_x` now uses your FxTwitter setting like the dashboard does, so an agent gets the same full text.
- Saving an X post again updates the same item, even if the handle is spelled another way. Text X cut short this time never replaces fuller saved text, and an edited post takes its new words.
- Re-saving an X thread keeps earlier posts if X returns 404 for a parent. A confirmed removal ends the chain.
- X thread saves check the author and clean third-party text and quotes before writing the Markdown.
- A second save of the same X post returns `busy` before fetching. Video downloads can run alongside text saves.
- A temporary X server error, timeout or rate limit can be retried. When X gives a wait time, the CLI and agents include it.
- If a thread omits the pasted post, Uoink can still capture an earlier post's video and skips videos from later posts.
- An X Article link sent to `uoink_x` or `uoink_url` says right away to open it on X and click Uoink this article.
- When Reddit refuses a thread, Uoink explains why. If you can read the thread in your browser, right-click the page and choose 'Uoink this page' to save it.
- Uoink follows redirects on approved sites and keeps the link you pasted. If a page moves to another site that needs approval, Uoink shows the new address so you can copy and save it.
- `uoink capture` and the `uoink_url` tool save an X post's text instead of failing with "This X post has no video to save". A post with a video saves the text and the video, like the dashboard paste box.
- Saving an X thread stops reading earlier posts after a minute and keeps what it has. The saved note says the earlier posts were cut short.
- A save that starts while another save is still downloading or transcribing no longer waits with no answer. It goes into the retry queue right away (`uoink queue` lists it), and the reply names the save that is running and since when. Library and Activity show it as waiting, with that note.
- When a transcription stops making progress, Uoink ends it, keeps the downloaded video and leaves a note in the folder saying what happened. Press **Finish** in Settings, Library health to complete the save from those files.

## [3.19.0] - 2026-12-05

### Added

- Connect Claude Desktop or ChatGPT from setup and copy a question about your latest save once the app reaches Uoink. After an update, the dashboard and menu show which apps need to reopen.
- Setup checks when your browser button connects, when your first save lands and when your AI reaches Uoink. Copy a question about that save to try in your AI. You can skip any step and come back on the next launch.
- The library shows how to save your first link and where to connect your AI. Open **Connect your AI** at the top of Settings to jump to the setup card.
- The Mac menu bar can install the bundled `uoink` command. If it can’t install the command, you can copy the full path to list AI clients in Terminal.
- `uoink queue` lists saves waiting to retry after a rate limit, bot check or live stream, with the next try and the reason. Add `--all` to include finished, failed and cancelled rows.

### Changed

- The MCP server still exposes 99 tools by default, 36 with `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Fixed

- When you move Uoink and reconnect Claude Code, Connect keeps your environment settings and the toolset you picked.
- Connecting an AI app that is already connected no longer rewrites its settings, so the backup still holds your settings from before Uoink was added.
- If you finished setup in 3.18, Uoink remembers that when you upgrade. New installs still show setup until you finish or hide it.
- Connect repairs disabled AI connections and replaces old connection settings while keeping your other preferences.
- On Mac and Linux, Uoink finds the `uoink` and `claude` commands in the usual install folders. The Mac menu can also install `uoink` in one of those folders without replacing an existing command.
- Connect can repair a Claude Code connection after you move Uoink or change toolsets. For example, `uoink connect claude-code --toolset full --write` switches an existing connection to the full toolset. If Claude rejects the replacement, Uoink tries to restore the previous entry and tells you whether it succeeded.
- After an update, the library recognizes AI connections you already set up. You can dismiss a desktop app’s reconnect reminder for that release.
- Saving a link that is already waiting to retry no longer adds a second queue entry. Uoink keeps the original entry and its next try time.
- Pasting an X post with a video into the dashboard captures the video as well as the text, from Sources and from the Library box. Before, only the text was saved. Retrying a failed X video in Activity retries the video.

## [3.18.1] - 2026-11-27

### Added

- Save a Hacker News discussion with nested replies and a link to each comment. Saving a comment link puts that reply first. Open the saved discussion and choose **Save linked story** to capture the article or video too.
- Saving a YouTube video after the first 15 seconds pins the moment you’re watching. A timestamped link can pin an earlier moment too. Each item keeps up to 20 pins. Open it to copy a quote and link or remove a pin. Claude and `uoink get` can read them too. Re-pinning a moment keeps it among your 20 most recent pins.
- When a passage overlaps the 45 seconds on either side of a pin, forgiving keyword search gives it a 2% score boost among the selected results.
- The extension shows the pinned time alongside first-save help, session details and queue updates.
- Paste an Apple Podcasts show link to follow its RSS feed, or paste an episode link to save just that episode. A newly followed show displays its host name while Uoink looks up the title.
- Uoink holds back likely Whisper inventions and non-speech labels from search, citations and transcript exports. Open a saved transcript and choose **Show them** to read the original lines. Run `uoink tidy-transcripts --dry-run` to check older saves, `--apply` to update them, or `--restore ITEM LINE` to put a line back. Lyrics between musical notes, confidently spoken repetitions and a closing “Thank you” on older saves without speech scores stay in the transcript.
- Saved YouTube auto-captions use word timings to produce readable lines when available, and Uoink cleans up repeated display text when several caption windows clearly shift together. To check an older save, run `uoink repair-captions VIDEO_ID --dry-run`. Use `--apply` to update the transcript and search results. The original stays in the save folder. Both repair commands recognize saves written by 3.18.0, including their chapter headings, and keep your own edits.
- Run `uoink connect claude-code --write` to add Uoink through the Claude CLI. For Claude Desktop, Cursor, Cline and other clients with a known JSON file, `--write` previews the edit and backs up existing settings before saving. Use `--yes` in scripts, or omit `--write` to print the recipe.
- Your AI agent can see the 20 newest unfinished captures and how many there are in total. Asking for an interrupted capture by folder name shows whether Finish can reuse the local video, needs a download or is unavailable. This includes captures interrupted on 3.17 or earlier.
- `uoink --text get <id>` also shows the date the video or post first came out and the folder its files are in, next to the source, save date, shelf and the saved text with its timestamps.
- `/health` adds `whisper_model_downloaded`, which says whether the selected transcription model is on this computer. The older `whisperx_model_loaded` stays with the same value but never meant the model was in memory. `transcription_worker` reports that.

### Changed

- The MCP server still exposes 99 tools by default, 36 with `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.
- Transcript links in search, research reports and copied quotes open two seconds before the cited line.
- `npx uoink` checks the copy it will replace and tells you whether it will update, reinstall or downgrade it. Replacing a newer copy or one with an unreadable version requires `--allow-downgrade`. Add `--yes` to skip the confirmation. If the new helper should start, the installer checks its identity and version for up to 90 seconds and reports any launch failure.
- Queuing a podcast transcription from the CLI or MCP returns a job ID right away. Use `get_job_status` to check progress while the helper transcribes.
- Settings shows the same rough transcription time in both places and recommends an English model that fits a ten-minute budget per hour of audio, falling back to the bundled model. `uoink models` now describes how the helper runs transcription.
- Library gives Select and “What's a hook?” more space, hides Select in an empty library, and makes the search clear button and Saved dot easier to see. On a phone-width window the search box shows "Search or paste a link" instead of a cut-off hint.

### Fixed

- Podcast episodes open in the dashboard reader again. In 3.18.0, opening a saved episode showed no transcript because episodes live in Uoink's data folder, outside the library folder the reader allowed.
- **Transcribe again** saves the new transcript. In 3.18.0 it finished transcribing, then reported "The new transcript could not be saved (revision_unavailable)" and kept the old one.
- On a Mac, `uoink connect <client> --write` saves the client's settings. In 3.18.1 builds before this fix it always reported "Couldn't save the settings". On macOS and Linux every settings write, backup and rollback now goes through the folder Uoink checked, so a folder swapped mid-save can't redirect it.
- On a Mac, the library activity report for an AI client no longer comes back "too large" for a normal library. The Mac capability note added after the size check now has room reserved.
- A pinned moment's link opens at the pin, two seconds early, instead of at the start of the quoted lines up to 45 seconds before it. **Copy this moment** names the pin's time.
- On Windows, reopening Uoink from the Start menu or tray brings the dashboard forward and restores it if minimized, instead of opening a second window. Item and tab links keep your unsaved Writing Studio draft. If the dashboard can't come forward, Uoink opens a new window. If the window can't start, the link opens in your browser.
- Podcast episodes appear in release order, even when a show changes its date format. Episodes without a usable date appear last.
- Uoink checks the first 50 entries in large podcast feeds. Older followed shows resume their scheduled checks, Sources and Settings show why a check failed, and removed shows disappear from your feed list. A repeat check restores episodes that an earlier check found but failed to save.
- Episodes with the same title keep separate audio files. Uoink can still use an older download that belongs to one episode.
- Uoink stops reading an entire-show listing or thumbnail when it reaches its download size or time limit.
- If one YouTube caption track times out, a save tries the next available track.
- Hacker News stories keep their own shelves when you save another reply. The reader preserves HTML comments in code samples and the replies that follow them.
- Claude Desktop setup finds the Microsoft Store config on Windows. If the Store and roaming config files both exist, the CLI and dashboard update both.
- When you save a page from its browser tab, Uoink only requests a Library thumbnail from the page's own site. It skips images and redirects hosted elsewhere.

### Security

- Fixes from a full review cover opening Markdown, saves and exports in linked library folders, media links and thumbnails, startup diagnostics, phone pairing and inbox limits, private session names, and dashboard approval for new capture sites.
- Updated HTTPX2 and HTTPCore2 to 2.16.2. The bundled MCP HTTP client now honors wildcard proxy exceptions such as `*.example.com`. Updated Pydantic and python-multipart too, including a fix that keeps each multipart parser’s callbacks separate.

## [3.18.0] - 2026-11-22

### Added

- Finish old saves in **Settings > Library and export > Transcribe saves that have no words**. See which videos are on this computer, which can be downloaded again and which sources are gone. Start with the longest or newest. The run shows the current title, how many are done and a time estimate. Pause and resume any time. It resumes after restart and gives new captures priority.
- Transcript repair waits 5, 20, then 60 minutes when a site refuses requests, longer after a bot check. It can still work on local video. It sets busy saves aside after repeated waits and skips a file that stops Uoink twice. New words appear in keyword and meaning search, corpus Markdown and `get_transcript` without rebuilding the index. Use `uoink backfill status|start|pause|resume` with `--order longest|newest`, or the token-protected `GET /library/transcript-backfill` and `POST /library/transcript-backfill/{start,pause,resume,finish}` routes.
- Library health also lists interrupted first captures. **Finish** reuses the video, captions, thumbnail and screenshots, keeps the topic folder and can transcribe locally even if automatic fallback is off. A `capture-not-finished.txt` marker stays until both the details file and library row are saved. A successful repeat capture clears it too. Repairs start when you ask and keep your files.
- **Save a whole show** in Sources accepts a YouTube channel, playlist, podcast RSS feed or list of links. Preview up to 5,000 episodes, the number of new ones, time and disk space before pressing Start. YouTube saves use captions and skip video, screenshots and comments. Optionally transcribe missing captions locally using temporary audio. Podcast episodes use local transcription and keep audio by default.
- Whole-show runs queue one episode at a time behind your own saves and skip episodes already saved. See when YouTube will allow a retry, pause, resume or cancel a run, and retry failed episodes by reason. Progress survives a restart.
- Save long X posts from the open tab. The extension expands “Show more” and keeps quoted posts, full links and the post text on videos. If the public endpoint returns only the start, the reader flags the cut-off text. **Uoink this article** saves X Articles with headings, lists, quotes, links, code and images.
- For pasted X links, **Get full long posts and Articles through FxTwitter** is off by default in Capture settings. The reader offers this option or a link to open the post and save it with the extension. FxTwitter sees the post ID and your internet address. Switching it off stops requests even during a repair.
- **Fix cut-off X posts** in Library and export counts affected saves and explains both repair options. With FxTwitter enabled, Start checks one post about every 3.5 seconds and slows down when asked. You can pause, stop or resume after a restart. A missing post keeps its original text. Notes, shelves, transcripts, screenshots and open history stay intact.
- **Uoink this page** uses bundled Defuddle 0.19.6 (MIT) to read the text in your tab, including pages that need a sign-in or JavaScript. It sends the text, title, author and date to the local helper. If the page changes or cannot be read, Uoink falls back to fetching the link. The extension needs no extra permissions or remote code and grows by about 100 KB zipped.
- **Tidy Uncategorized** groups suggestions by shelf and gives a reason for each. New shelf names come from words the saves share. Choose a group or individual saves, or leave them in place. Use **Select** to move library items together. Undo survives a dashboard reload and covers the items moved even if part of a batch fails.
- From a terminal, use `uoink shelves tidy`, `uoink shelves apply SHELF`, `uoink shelves move SHELF ID...`, `uoink shelves undo` or `uoink capture --shelf NAME`. The helper exposes tidy, apply, move and undo under `/library/shelves/`.
- Saves now distinguish the original publish date and description from the date saved, and record whether captions came from the creator or were generated. Search by original publish date with `published_from` and `published_to` on `/memory/search`. Library rows include `published_at`.
- Clip tools can list saves by show and publish date with `GET /api/cues/v1/items`. Add `/<id>` for each cue’s start, end and timing source, available word timings, publish date, duration and source link. Both routes appear in OpenAPI. Use `uoink cues <id>` from a terminal. See [timed cues](docs/integrations/timed-cues.md). Existing corpus read contract v1 clients work as before.
- Choose a transcription model in Capture settings. **English, quick** (distil-small.en, 336 MB) and **English, best** (distil-large-v3.5, 1.5 GB) join the bundled offline Balanced model. The chooser lists languages, download size, quality and a speed estimate based on processor cores. It recommends an English model for this computer. The multilingual model checks the language first and takes over for other languages. The transcript records that choice.
- Model downloads from Hugging Face start on request, show progress, resume after a stop and check each file’s pinned size and hash. Cancel or delete a download in Settings. The CLI supports `uoink models [list|download|delete|use] <model>`. The helper exposes `GET /asr/models` and `POST /asr/models/download|cancel|delete|use`.
- Local video and podcast transcripts now keep word timings when available, about 0.5 MB per hour of speech. Older items still open.
- Contributors can run `python scripts/qa_smoke.py` to check the dashboard at phone and desktop sizes in both themes, an extension save, the API, MCP and CLI. The offline check uses a made-up library and a hidden helper on a test port. It reports results and screenshots and is excluded from app and extension builds. See [the smoke test guide](docs/qa-smoke.md).

### Changed

- New saves use post text, quotes, author, transcript, source and past shelf choices to find a shelf locally. Short videos with little text go to Clips. Notes and podcasts also get shelf suggestions. If evidence is thin, a save stays in Uncategorized until more information arrives.
- Shelving compares meaning using the bundled potion-base-8M word vectors (about 30 MB, MIT), locally in milliseconds without a GPU. It prefers EmbeddingGemma vectors when ready and can use words, authors and nearby saves when neither model is available. Linux stages the model unless you pass `--no-model`.
- X bookmark folders, YouTube playlists, CSV folder or playlist columns and Takeout playlists become shelves on import. A shelf you pick survives recapture, re-import, a late transcript, an older Tidy suggestion or an index rebuild. Uoink records the choice in the save’s files. CLI moves use the running helper, which finishes interrupted moves on restart.
- Pasted pages keep code languages, nested code, alt text and lazy-loaded images, figure and table captions, footnotes and math. Table cells retain paragraphs, lists and code. Newsletter layouts read as text, Q&A pages keep the question and answers, and wiki navigation, tracking pixels and site names in titles drop out.
- When a pasted link returns a sign-in, paywall preview, robot check, empty app or too little text, the row explains why nothing was saved and offers **Open page**. A short article ending in a newsletter or account box can still be saved with a preview warning.
- Transcription runs outside the helper. Captures and re-transcriptions share one process, podcasts and backfill another. Each releases its memory after two idle minutes. Two busy processes can hold two models. A crash affects the current job. Settings > Diagnostics and `/health` show whether the engine is working or holding a model.
- Podcasts use faster-whisper unless speaker labels are enabled. WhisperX and PyTorch load only when needed for that path. Local meaning search releases its model after five idle minutes. Set `UOINK_MODEL_IDLE_SECONDS` to change the search timeout.
- Local transcription leaves CPU cores for other apps. Existing Turbo downloads still work after the repository rename. Whisper uses speech detection and checks compression, log probability and silence without feeding earlier text into the next passage. A filter removes repeated phrases that still slip through.
- `uoink --text get <id>` prints the save, shelf and available transcript. Other text commands print their result values. Following a suggested podcast now saves the show name and schedules feed checks. Upgrading resumes checks for untitled shows left unpolled by 3.17. Audio capture needs separate consent.
- The npm installer keeps a newer installed version and explains why. Failed X video captures show the reason when X supplies one.
- The MCP server still exposes 99 tools by default, 36 with `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Fixed

- **Re-transcribe with** the selected model now fetches the audio again and replaces the transcript only after completion. Search updates immediately. The old details file stays in `.media-inputs`, and you can restore a much longer previous transcript from the item. Failure, cancellation, an edited transcript, an empty result or a partial sample leaves the original in place. The helper route is `POST /transcription/retranscribe`.
- Long transcriptions continue while reporting progress or downloading a model, including on Windows systems with worker restrictions. A video capture or re-transcription can run alongside podcast transcription. Both retain progress. Cancellation stops the audio decoder too, and a stalled job no longer blocks the next capture.
- Speaker labels work with the bundled WhisperX version. English-only models check for speech across the recording so they can skip a musical intro or outro.
- X Articles keep the shelf you select from either the article or its post. Checking transcript progress as a repair starts no longer skips an unfinished capture. Whole-show capture honors the latest YouTube retry time across time zones.
- Library search shows a description or matching passage for videos without captions. Short notes count toward Uncategorized and appear in its filter.
- Each library card’s title has a keyboard-accessible Open button. Closing the hook guide, source consent dialog or screenshot handoff returns keyboard focus to its opener.
- Closing the dashboard or popup releases its activity stream promptly. Repeated dashboard loads have a separate token request allowance, and the dashboard waits before retrying when the helper is busy.
- Lite captures explain why comments were skipped. Settings shows podcast audio disk usage and lets you remove downloads after transcription or clean up existing audio with a finished transcript.
- The dashboard and first-run window open the extensions page for the detected browser and explain how to pin Uoink. First-run notices, the empty library, Sources and the TikTok tip point to the Uoink button. The installer describes the first save correctly: you stay on the page and see a notice.
- The Windows tray menu opens after a save, and Recent items picks up new saves within half a minute even if the tray has been idle. Clicking the Start menu or desktop shortcut during startup opens the dashboard when it is ready. An automatic restart after a crash no longer opens it unprompted.
- The first-run window responds to Close and Escape even during startup, instead of leaving a blank window on top. Windows setup now checks that every Uoink program file arrived.

### Security

- Uoink neutralizes raw HTML, unsafe links and broken code fences in one pass before saving page text. Reader links open web pages only. If a page was read but could not be stored, the row reports the failure.
- The extension checks the tab before reading and skips browser, store, extension, file and PDF tabs, including tabs that have navigated away. Large or slow pages fall back to fetching the link.
- Video capture uses yt-dlp 2026.10.26 on Windows, macOS and Linux. The installer updates cryptography to 50.0.2, Starlette to 1.10.0 and python-multipart to 0.0.33 for MCP connections.

## [3.17.0] - 2026-11-12

### Added

- Library: a "Rediscover" shelf above the list (up to 4 saves picked fresh each day: saved
  about a week ago, about a month ago, on this day in an earlier year, or never opened) and up
  to 3 "Idea starters" built from saves that share a topic, with Write from these and Copy
  prompt. Everything is local, with no network or AI calls. A Settings switch turns both off
  and each shelf collapses per browser. Uoink now notes when you last opened an item (new
  `item_opens` table, migration 0034).
- Podcast suggestions in For You, off by default (Settings, Suggest podcasts). When on, Uoink
  sends a few topic words from what you save (never titles, links or transcripts) to Apple's
  podcast search about once a day and shows episodes you might want, each with the reason.
  Recurring two-word phrases are searched first, and an episode must name the search words in
  its own title or description. Save downloads and transcribes just that episode without
  following the show. Follow show and Not interested are separate. The Library shows a small
  teaser that links to For You. With fewer than 5 saved items it says to save a few more and
  sends nothing.
- Phone inbox setup is now three numbered steps in Settings: make your relay (Deploy to
  Render), connect it (with a Connected or Not connected status and the reason, including
  a relay that is asleep), and set up your phone with a QR code. When it all works the card
  collapses to "Phone inbox is on" with the last pickup time. The QR code is drawn on your
  computer (qrcode-generator, MIT) and never goes through an outside service.
- The relay now serves a phone page at `/phone`. The QR code opens it with the push token in
  the URL fragment, so the token never reaches a server log. It has a Paste a link box, adds
  Uoink to the Android share sheet once installed, walks through the one-time iPhone Shortcut,
  and has a Forget this phone button. New relay endpoint `GET /v1/pairing` (pull token
  required) returns the push token so the dashboard can build the QR code. A relay deployed
  before this release answers 404: Uoink says to update it (Render > uoink-relay > Manual
  Deploy) and lets you paste the push token meanwhile.
- `npx uoink`: a zero-dependency npm package (`packaging/npm/`) that downloads the official
  installer, checks its SHA-256 against `SHA256SUMS.txt`, installs Uoink (Windows per user,
  Mac Apple silicon) and points you at `uoink connect`. When Uoink is already installed,
  `npx uoink <command>` runs the installed CLI. It asks before downloading, resumes a dropped
  download, has `--dry-run`, and has no install script. Downloads go through the same counted
  link as uoink.app (`from=npm`), with GitHub as the fallback. Not published yet.
- Chrome Web Store package for 3.17.0 is ready to submit. A store install now opens a setup
  page that says "Uoink needs its free desktop app", names your system, links the right
  download (Windows, or Mac with Apple silicon; Intel Macs and Linux get a plain note),
  waits for the app to start and switches to "Connected" with a first thing to try. Download
  links go through the same counted redirect as uoink.app (`from=extension`). The store docs,
  listing text, permission notes, reviewer steps and 1280x800 screenshots in `docs/store/` are
  refreshed, and `node scripts/store_screenshots.mjs <folder>` regenerates the setup and popup
  shots.
- `scripts/build_cws.py` refuses any test, mock, source map, key or doc file even if added to
  its allowlist, and tests check the zip name, contents, receipt and missing `key` field.

### Changed

- Saving no longer opens a Claude tab or overwrites your clipboard. A new setting, After a
  save, has four choices: Stay on the page (the new default), Copy then open Claude, Copy then
  open ChatGPT, and Copy only. Pick it in the toolbar popup or in dashboard Settings under
  Capture. With the default, the notification says the capture is in your library and offers
  Copy for Claude and Copy for ChatGPT, and the YouTube button turns into "Saved. Copy for
  Claude" for a few seconds. Your very first save offers "See it in Claude". Nothing leaves the
  computer until you click one of those.
- `docs/relay.md` leads with the QR path. The Shortcut, HTTP Shortcuts and curl recipes are
  the manual fallback. The phone inbox status now includes `last_pickup_at`.
- The MCP server still exposes 99 tools by default, 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.
- Isolated test installs keep secrets in a file inside their own profile and never touch the system credential store.

### Fixed

- `npx uoink update` on a Mac quits the running Uoink before replacing it and starts the new version after.
- The browser extension says ⌘V instead of Ctrl+V on a Mac.
- If the system credential store (Keychain or Windows Credential Manager) doesn't answer, saving a relay token now says so instead of freezing Uoink.
- Tray menu Settings opens the dashboard's Settings page, and the command line says "1 result" instead of "1 result(s)".
- One title limit for every source: titles longer than 300 characters (YouTube, podcasts,
  pages, X, Reddit, imports, notes, images) are cut at a safe point, never inside an emoji or
  accent, and end in an ellipsis. Notes used to cap at 200. Saved items are not rewritten.
- Dashboard on a phone: a long error message or source address no longer stretches the
  item page past the screen. Long topic names in the breadcrumb end in an ellipsis with the
  full name on hover.
- Dashboard Library on a phone-width window: the "Write from this" row no longer leaves a
  blank gap under each card on a computer with a mouse. A card title now shows in full on hover.
- Dashboard Library: the sort menu sits on the same row as Filters and All words on wide
  screens. On a card, a long author name is cut with an ellipsis (full name on hover) while
  the platform and age stay visible.
- Dashboard speaker timeline: a long talk now draws across the whole bar instead of only
  its first 120 turns.
- Dashboard Activity no longer says "No transcript" for notes and pages. Activity tables
  stay inside their box on a phone.
- Dashboard reader: very long transcripts show the first 200 paragraphs with a Show more
  button instead of drawing everything at once.
- Dashboard dates in the future read "in 3 days" instead of "just now".
- Dashboard sidebar topics sort by count, then by name the way a person would ("Topic 2"
  before "Topic 10"), stay on one line, and fold into a "+N more" button when the list is long.
- When Library hits the request limit it now shows a Retry button and tries once more by
  itself after a few seconds.
- Browser extension: the YouTube button no longer grows without limit when a research session
  has a long name. The label ends in an ellipsis and the full name shows on hover. A failed
  capture whose stored error is a script error now says "Something went wrong inside Uoink.
  Try again." instead of showing the raw error.
- Browser extension: after a save, the YouTube button's hover text no longer names the folder
  the item went to. YouTube's own page could read that text, and the folder path often holds
  your account name. It now says "Saved to your library."
- Command line: `uoink --help` now describes Uoink instead of internals, every command has a
  help line, `uoink serve --help` prints help instead of starting the helper, and an unknown
  command, an empty search, a missing tool name and a stopped helper each say what to do next.
- AI tool errors no longer show file paths (links are kept), and the common ones (missing url,
  query, job id, playlist link, Anthropic key) say what to pass or where to fix it. A site that
  is not on the allowed list names the dashboard setting instead of an internal route.
- Tray menu: recent items with an ampersand, a line break or a very long title show cleanly
  (ellipsis instead of a hard cut), and the status lines read in plain words.
- First-run window: the start-failure message says what to try. Extension page: the heading
  no longer leaves one word alone on a phone-width line.
- `npx uoink` on a Mac or Linux with a global `npm i -g uoink` no longer starts itself in a
  loop. It skips any `uoink` on PATH that leads back to the npm package (a symlink, another
  copy or a pnpm shim), and a launcher started by another launcher stops with a plain message.
- `npx uoink update` on a Mac moves the old Uoink.app aside, puts the new one in, and only then
  deletes the old one. If the new one can't go in, the old one is put back, so a failed update
  never leaves you without Uoink.
- `npx uoink` on a Mac starts the Uoink.app it just installed. When the `uoink` command it found
  was a link such as `~/.local/bin/uoink`, it used to try to open your home folder instead.
- The relay phone page test reads the inline script and style with an HTML parser, so it finds
  the tags in any case (clears a CodeQL alert).

### Security

- Relay phone page: a link with a different key no longer replaces the phone's pairing without asking.
- The relay phone page no longer sends a shared link by itself. Opening `/phone?url=...` (the
  Android share target) fills the Paste a link box and asks "Shared from another app. Send it
  to Uoink?", and nothing reaches the relay until you tap Send. Before, any page or message
  that opened such a link on a paired phone could add a link to your inbox.
- Podcast suggestions: Save checks that transcription is set up before it downloads anything.
  If it isn't, the card says to set it up in Settings and nothing is downloaded. A save that
  fails for any reason stays on its card with the reason and Try again.
- Podcast suggestions: saving an episode from a show you follow, or following the show after
  saving, keeps one copy of the episode in Podcasts and the Library. The next feed check gives
  the saved episode the feed's own ID instead of adding it a second time.
- Podcast suggestions: a refresh no longer brings back an episode you marked Not interested or
  saved while it was running.
- Podcast suggestions: artwork loads only from Apple's image servers (mzstatic.com). Any other
  artwork is dropped and the card shows its letter tile.

## [3.16.3] - 2026-11-10

### Changed

- The Windows installer opens on one screen with the Uoink icon and an Install button,
  then shows progress, then "Uoink is installed". Ticking **Choose the install folder and
  shortcuts** brings back the folder, options and ready pages. Setup follows Windows light
  and dark mode, says **Update Uoink** over an existing install, and isolated installs keep
  every page.
- The Mac DMG opens to a fixed window with Uoink on the left, Applications on the right and
  an arrow between them, built with dmgbuild. Read Me.txt is gone; its facts are on the
  background. The DMG is smaller from tighter compression; the app inside is unchanged.
- Setup, shortcuts, the uninstaller, notifications, the dashboard window and the Mac app all
  use one app icon, the one on the uoink.app download page (`installer/app_icon.py`).
- The MCP server still exposes 99 tools by default, 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Fixed

- The Windows installer's Next, Install and Finish buttons showed `*` instead of their
  names. The wizard saved the Next caption before Inno had set it and wrote it back on
  every page.
- The Mac app showed the generic app icon in Finder, the Dock and Launchpad. The bundle
  build now makes `Contents/Resources/Uoink.icns`, and the smoke checks require it.

## [3.16.2] - 2026-11-09

### Added

- The Mac app now bundles Deno 2.9.8 (`Contents/Helpers/deno`, Apple Silicon) so yt-dlp
  can solve YouTube's player challenges without you installing anything. It is signed
  with a single extra permission, allow-jit, which Deno needs to run JavaScript under
  macOS's hardened runtime. No other file in the app gets any extra permission.
- The MCP server still exposes 99 tools by default, 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Fixed

- Diagnose now checks that Deno can run JavaScript, not only that it starts. A Deno
  that cannot run code (for example one blocked by macOS code signing) shows as
  a warning.

### Security

- Refreshed the Windows installer's bundled libraries to clear open security alerts: PyJWT 2.15.1, aiohttp 3.14.5, urllib3 2.8.0, setuptools 84.2.1, Mako 1.4.3, multidict 6.9.1, yarl 1.25.1 and the OpenTelemetry packages 1.45.1.
- crawl4ai is no longer installed by default. It was pinned to an old version with open alerts, mostly in a Docker API server Uoink never runs, and neither installer ships it. Uoink uses it only if you install it yourself, and otherwise reads pages with its built-in extractor.
- NLTK moved from a locally patched build to upstream 3.10.4, which includes the path-policy fixes. Uoink does not use NLTK itself; WhisperX does.

## [3.16.1] - 2026-11-08

### Added

- YouTube capture ships its own JavaScript runtime on Windows. The installer now
  includes Deno 2.9.8 (`bin\deno.exe`) and the matching yt-dlp-ejs 0.8.0, so
  yt-dlp can solve YouTube's player challenges, which it now needs for full
  YouTube support, without you installing anything. Deno runs that code in its
  sandbox, with no file or network access. Uoink downloads nothing at runtime
  for it, turns off Deno's own update check, and keeps Deno's small cache in
  the Uoink data folder. The install check runs `deno --version`, and the
  self-check (`js_runtime`) reports it. On Linux and macOS, yt-dlp uses a Deno
  2.3 or newer already on PATH.
- Thesis check, a sixth research playbook. Give it a claim and a selection of
  saved captures (or a topic or creator), and your AI gets a cited packet of
  the clips that match the claim, the opening of each source and the top
  comments. It asks for the assumptions the sources share, the evidence for and
  against, and what your library does not cover, with a citation on every
  point (clip citations carry the timestamp). It is a prompt and a
  `get_playbook_input` playbook, and it is also in the Generate research list.
  No new tool: still 99 tools by default.
- The MCP server still exposes 99 tools by default, 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Changed

- On Windows and Linux, Uoink's yt-dlp now ignores a personal yt-dlp config
  file, as the Mac app already did. Options in that file, such as browser
  cookies or a forced player client, no longer change what Uoink sends.
- A YouTube bot check at the details or media step now pauses the capture
  instead of failing it. Uoink retries after 30 minutes, then 1 hour, then
  4 hours, and never inside the caption cooldown. Library shows the row as
  "Paused" with the retry time. After three attempts the capture fails with
  bot-check wording instead of "HTTP 429", and the message says a bot check
  usually clears within an hour.
- Bundled yt-dlp is now 2026.10.21 (was 2026.08.19).

### Removed

- The "Retry with cookies" control and its `use_cookies` parameter. Uoink never
  signs in or uses browser cookies, so the control had nothing to offer.

### Fixed

- Make a Short with Zing now works when your library is on a mapped network
  drive. If the kept media resolved to a `\\server\share` path, which Zing
  refuses, Uoink now sends the drive-letter path, so Zing reads the kept media
  instead of asking to download it.
- Failed rows you dismiss in Library stay dismissed after a reload.

## [3.16.0] - 2026-11-08

### Added

- Suite capture (`uoink.capture/1`): a sibling local app can save one link into
  your library with `POST /api/suite/v1/capture` and check a queued capture at
  `GET /api/suite/v1/capture/<job_id>`. It uses the helper token, never
  recaptures a link that is already saved, and still asks for the page
  allowlist and podcast consent.
- Make a Short with Zing. When Zing is installed, a button in the reader hands
  the open item to it and opens Zing's review page. Nothing shows if Zing is
  not installed. Zing reads the item's kept video through Uoink (the
  `keep_media` setting, short videos only). If Uoink did not keep it, Zing
  downloads it only after you click Download for that item, and Uoink shows
  the site it comes from. The hand-off runs in the background with download
  progress in the reader.
- The MCP server still exposes 99 tools by default, 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Fixed

- YouTube's "confirm you're not a bot" check no longer hides behind a quiet
  fallback. When captions are blocked, the capture still finishes with local
  Whisper, but the Library note and Activity row now say "YouTube asked for a
  bot check, so Uoink transcribed this locally", the saved capture records
  captions_skipped_reason (also returned by uoink_video), and server.log names
  the category instead of just "CalledProcessError".
- After three bot checks in 15 minutes, Uoink stops asking YouTube for captions
  for 30 minutes and transcribes locally, so a burst of saves does not keep
  hammering the block. The dashboard shows a notice you can dismiss, and
  /health and get_uoink_health report youtube_bot_check. Uoink never adds
  browser cookies on its own.

## [3.15.1] - 2026-11-07

### Added

- Update notices. A Settings switch, "Check for new versions once a day", is
  off by default. When it is on, or when you press Check now, a banner says
  when a newer Uoink is out, and the Windows tray and Mac menu bar show
  "Update available". The tray and menu bar never contact GitHub themselves.
- Update now (Windows) and Download update (Mac). Uoink downloads the new
  installer from the GitHub release, checks it against the release's
  SHA256SUMS.txt, and only then runs it (Windows) or opens the DMG (Mac).
  It never downloads anything unless you press the button.
- Check now on podcast feed cards and in the Settings feed list. A manual
  check skips the hourly wait once the feed has gone 2 minutes unchecked, and
  still respects backoff and a poll already in progress.
- Whisper gets a short hint built from the feed and episode titles (or the
  channel and video titles), so niche names transcribe more accurately.

### Changed

- MCP tool replies are trimmed to fit the 64 KiB reply frame, with a note
  pointing at the full record. `uoink_x` returns post text, author, counts and
  one best MP4 per video; full evidence stays in the sidecar.
- The Library search box says whether it is using keyword or meaning search.
- Insights leads with its numbers; date inputs and caveats move below.
- For You waits for 10 library items before naming a corpus gap.
- The "Uoink anything" paste box is first on Sources.
- Research shows "Use saved" for any candidate already in the library.
- Podcast feed artwork is cached locally once per feed, so episode cards show
  it without the dashboard loading remote images.
- The MCP server still exposes 99 tools by default, 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Fixed

- One large capture reply could leave a Claude Code session unusable with
  "Inbound request exceeds protocol limits".
- Failed capture rows appeared in every search.
- Back-catalog podcast episodes showed as web pages with a grey placeholder.
- After podcast consent the card stopped at "0 enrolled" instead of showing
  the first check.
- X video captures logged a failed channel-context fetch every time.
- X thumbnails failed with 403.
- Capture Markdown printed dashes for unknown fields.
- Search highlighted matches inside words.
- Research reports said "1 channels".
- `--text` CLI output crashed on a cp1252 console.

## [3.15.0] - 2026-11-06

### Changed

- Library search matches all words by default, sorts by relevance with a
  query, and shows the matching line with a timestamp link into the reader.
- Capture status uses plain stages and a stable "Ready"; comments no longer
  hold a capture back.
- Research has one control per source, with "Use saved" and "Capture new".
- Sources puts the paste box first and asks for web site permission inline.
- Copy as Markdown leads with the transcript and drops empty sections.
- The sidebar footer reads "Running on this PC" or "Running on this Mac".
- The MCP server still exposes 99 tools by default, 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Fixed

- The reader and Generate picker used black frames as screenshots, and
  screenshots could appear out of time order with the transcript.
- Podcast episodes showed "Untitled podcast" instead of the feed title.
  Titles are fixed when shown; saved files are not rewritten.
- Activity listed podcast episodes twice and the sidebar count disagreed with
  failures.
- Failure messages led with raw downloader output.
- Uoink read a podcast feed before standing consent; now only consent or a
  manual Check now reads it.
- Mac: Claude Desktop in /Applications was not detected before first launch.
- For You paired items through the Uncategorized bucket, and short notes were
  sorted into topics.

## [3.14.1] - 2026-11-05

### Changed

- Cleaner `--text` output for search, recent and research.
- The MCP server still exposes 99 tools by default, 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`.

### Fixed

- Deep research found no excerpts in videos captured outside a research run.
- Research Markdown reports use Markdown escapes instead of HTML entities.
  Report and share text use singular claim and source labels when the count is one.
- Research MCP tools describe `run_id` as coming from `research_start`.
- Saves import headers show matching source labels and list titles only once
  in the CLI and dashboard.

## [3.14.0] - 2026-11-04

### Added

- **Deep research.** Ask a question and Uoink finds relevant talks, videos and
  podcast episodes, captures the transcripts you pick, and gives your agent
  bounded evidence. The agent writes the claims; Uoink checks their quotes and
  timestamps before it saves a report. See [docs/research.md](docs/research.md).
  - `research_start` saves a question, source choices and budgets in a local
    run. `research_discover` merges library, YouTube, Hacker News, HackerTube
    and podcast results, ranks them with score explanations, and limits each
    channel to three candidates. Network discovery needs the user's
    `research_network_sources` setting, which defaults to `[]`; research tools
    cannot grant that consent themselves.
  - `research_capture` queues selected sources through the existing capture
    worker, reserves the run's ASR budget and reuses saved or already queued
    sources. `transcript_only` defaults to lite mode: full transcript, sparse
    screenshots, no comments. Unknown durations reserve an assumed 15 ASR
    minutes. `research_status` reports queue progress, transcript provenance,
    ready counts and estimated ASR use. Active runs can drain captioned
    sources serially with a 2-second pause, up to 10 captures before normal
    pacing resumes; failures and rate limits always keep normal backoff.
  - `research_evidence` searches only ready sources in a saved run and returns
    fenced, cue-aligned excerpts with revision bindings and ASR doubt spans.
    `research_publish` checks quotes and timestamps, records judge and
    counter-evidence results, enforces quotation caps, and saves Markdown,
    HTML and a verification ledger.
  - The `deep-research` prompt guides discovery through a separate judge
    pass and local publishing. `UOINK_MCP_TOOLSET=research` serves the six
    research tools plus `uoink_url`.
  - `uoink research` discovers candidates, asks before capture, waits for
    progress and prints an agent prompt; status, list, publish and local
    report opening are subcommands. The dashboard's Research tab adds source
    consent, candidate selection, capture estimates, verified claim chips and
    report exports. The portable agent skill includes the research prompt
    and tools.
- **Import your saves.** Collect YouTube Watch Later, X bookmarks and Reddit
  saved posts from open browser pages with the extension's Uoink panel.
  Auto-scroll starts on click; up to 5,000 saves go to Uoink in batches of 50
  with visible progress. The extension adds content-script matches only, with
  no new permissions.
- Import YouTube Watch Later from a Google Takeout playlist CSV, Reddit saved
  posts and comments from Reddit export CSVs, and X bookmarks from status links.
  Captures get the tags `watch later`, `reddit saved`, and `x bookmarks`.
  Use **Import a saves file** in the dashboard or `uoink import <file>`; agents
  can pass `file`, `items`, and `source` to the existing `import_list` tool.
  Preview and import up to 50 items at a time, then reuse the staged list token
  with `next_offset`. Already-saved items are skipped. X and Reddit posts
  capture one at a time, at least 15 seconds apart; X posts wait in the
  queue while X text capture is off.
- **Know when a saved source goes offline.** Saved sources get polite weekly
  availability checks from your own machine: YouTube, X, Reddit, podcasts and
  web pages. Two matching checks confirm a source is gone. Runs make at most 25
  requests, no more than once an hour, with a 7-day recheck and 2 seconds
  between requests to the same host. HTTP 429/503 responses trigger backoff
  honoring `Retry-After`. Checks are on by default; turn them off in **Check if
  saved sources go offline**. Library badges, a **Gone from the web** filter
  and a dismissible monthly notice show which sources are still saved after
  going offline. MCP `search_uoinks` and `search_clips` return `source_status`
  and `source_last_checked` per result. Migration
  `0033_source_availability.sql` stores availability separately from saved
  content.
- `get_transcript`: a YouTube transcript that doesn't fail silently. It reads
  the saved library copy first (no network), then fetches captions on your own
  connection, then transcribes the audio with the bundled local Whisper model
  when YouTube answers 429, asks for a bot check or has no captions. Every
  result says where the words came from (`source`: library, captions,
  auto_captions or whisper), the `language`, and on any fallback a plain `why`.
  It is a drop-in for the popular YouTube transcript MCP servers: same tool
  name, `url` and `lang`, plus `include_timestamps` and `next_cursor` paging.
  See "Switching from a YouTube transcript MCP server" in
  docs/connect-your-agent.md.
- `UOINK_MCP_TOOLSET=search` serves a 9-tool set for clients with a tool
  limit, and `uoink connect <client> --toolset {full,core,search}` writes it
  into the client's config. Defaults are unchanged.
- **Linux (headless).** `scripts/linux/install.sh` installs Uoink with no tray
  or GUI into a venv, stages and verifies the pinned Whisper base model, and
  links `uoink`; re-running it upgrades in place. An agent in Docker,
  Codespaces or a cloud sandbox can run `uoink mcp` and the helper. Linux
  keeps the token, logs, pid and topics in the XDG data dir so the app folder
  can be read-only (a git checkout keeps them next to `server.py`), and
  reports `media_requires_ffmpeg` when ffmpeg is missing. Podcast
  transcription falls back to faster-whisper on Linux when WhisperX is not
  installed (no diarization). `docker/capture.Dockerfile` builds a non-root
  capture image with ffmpeg, yt-dlp and CPU faster-whisper. See
  [docs/linux.md](docs/linux.md).

### Known limits

- The extension's Watch Later, X bookmarks and Reddit saved collectors are
  covered by automated tests but have not yet been tested in a real browser.
  The file imports (`uoink import`, **Import a saves file**) are the tested
  path.
- YouTube often blocks cloud IP addresses, so captures from a Linux server or
  container can fail on captions, and the Whisper fallback helps only when the
  audio download itself works.
- Podcast episodes that research discovers are not captured yet:
  `research_capture` skips them with `podcast_capture_later`. Podcast
  transcripts already in your library still count as evidence. Reddit search,
  local MiniCheck judging and Podcast Index are also deferred.
- Linux is headless only: no tray, splash or dashboard window.

### Security

- The installer bundles Pillow 13.0.0 (fixes a JPEG decoder heap overflow,
  GHSA-8g5g-8vmr-9782) and certifi 2026.10.23. Thumbnails only open PNG, JPEG
  and WebP and skip images over 50 million pixels.
- MCP results that carry saved third-party text include an `untrusted_content`
  notice telling the agent not to follow instructions inside it.
- The security contact is hi@uoink.app, and private vulnerability reporting
  is on.

### Fixed

- Upgrading on Windows no longer shows "Uoink could not register crash
  recovery". Task Scheduler reports a local account's task owner as the bare
  user name, which the owner check did not match against `MACHINE\user`, so
  every upgrade refused to refresh its own login task. The check now accepts
  the full name, the SID, or the bare name of the current account, and still
  refuses a task owned by another user or another install. The legacy
  `Uoink Helper` task cleanup uses the same check. The next upgrade fixes an
  affected install with no extra steps; login startup kept working throughout.

### Compatibility and testing

- The MCP server exposes 99 tools by default (92 in 3.13.0), 36 with
  `UOINK_MCP_TOOLSET=core`, 9 with `search` and 7 with `research`. stdio also
  has ten prompts.
- The winget and Homebrew manifests in `packaging/` still point at the
  published 3.13.0 files until 3.14.0 is published.

## [3.13.0] - 2026-11-01

### Added

- **Import a list.** Paste a list link in Sources > **Import a list** and
  Uoink queues every video in it for a normal capture, transcripts and all.
  It reads a HackerTube playlist, category, area or the whole collection best
  first ([hackertube.org](https://hackertube.org)), a Hacker News thread
  (through the Algolia HN API), a Reddit thread (public .json) or a YouTube
  playlist (yt-dlp's flat listing, no API key). The dialog previews the batch
  ("Found 37 videos, 5 already in your library") before one Import button.
  Batches are 50 videos by default and at most; **Next 50** (or `--offset`)
  works through big lists such as a 2,000-episode playlist. Videos already in
  the library are skipped and the rest go on the existing download queue,
  which captures one video at a time. Each imported capture gets a source tag
  (`hackertube`, `hn thread`, `reddit thread`, `youtube playlist`) and keeps
  its note, such as HackerTube's "why HN likes it", shown in the reader. Also
  `uoink import-list <url> [--limit N] [--offset N] [--preview]` and the
  `import_list` MCP tool.
  The MCP server now exposes 92 tools by default (35 in core mode).
  HackerTube data is ODC-By 1.0: Uoink credits HackerTube and the
  open-index/hacker-news dataset on every HackerTube item and fetches it at
  import time; none of it is bundled.
- For You has a **From lists you imported** panel: imported videos you
  haven't opened yet, ranked against your own taste (your saved channels,
  anchors and engagement; the imports themselves don't vote), with
  HackerTube's quality score breaking ties.
- **Card image** setting (Settings > Library and export): Library and For You
  cards for saved videos show a screenshot from the middle of the video by
  default, or the original thumbnail. Existing captures switch only when a
  screenshot near the halfway mark is already saved; nothing is downloaded
  again, and videos without one keep their thumbnail.

### Fixed

- A silent Windows install or upgrade, such as a winget upgrade, now starts the
  helper again when it was running before, and starts it on a fresh install like
  the default-checked finish page box. It starts with no splash, dashboard or
  ready toast. The stop file setup leaves behind no longer holds back the next
  login start, while a real Quit is still honored.
- The Linux container build creates an empty library before it serves MCP, so
  a fresh container answers `resources/list` and `search_library` with empty
  results instead of a `library_unavailable` error.

### Changed

- The winget manifests and the Homebrew cask in `packaging/` point at the
  published 3.12.1 files.

### Compatibility and testing

- The MCP server exposes 92 tools by default (91 in 3.12.1) and still 35 with
  `UOINK_MCP_TOOLSET=core`; `import_list` is the new one.
- The Windows installer is about 519 MB, the same as 3.12.1, and the Mac DMG
  about 716 MB, 4 MB more than 3.12.1.
- The winget and Homebrew manifests in `packaging/` still point at the
  published 3.12.1 files until 3.13.0 is published.

## [3.12.1] - 2026-11-01

### Added

- **Phone inbox (Uoink Relay)**, off by default. Deploy a small relay to your
  own Render account with the Deploy to Render button in
  [docs/relay.md](docs/relay.md), share links to it from an iOS Shortcut or an
  Android share target, and Uoink captures each one with the same tool
  `uoink capture` uses, then deletes it from the relay. A link Uoink can't
  capture is saved as a note instead, so nothing shared is lost. It stores only
  the link and an optional note, with a 7-day expiry, and separates the
  phone's push token from the desktop's pull token. Set it up in
  Settings > Capture > **Phone inbox**; the pull token stays in the system
  credential store. New helper routes: `GET /relay/status` and
  `POST /relay/check`.
- A Raycast extension in `integrations/raycast` for macOS and Windows.
  Search Library copies a Markdown citation that links to the timestamp,
  Uoink This URL saves the copied link (or the active browser tab on macOS),
  Recent Saves lists the last 20 items, and Save Note saves text. With a
  Raycast plan that includes AI, Raycast AI gets `@uoink` tools for search,
  item excerpts, recent captures and confirmed saves, and AI Chat can mention
  a saved item. The extension runs the installed `uoink` CLI with argument
  arrays and no shell; on Windows it starts the bundled Python directly
  instead of `uoink.cmd`. It is not in the Raycast Store yet.
- A Flow Launcher plugin (`integrations/flow-launcher`, Windows), an Alfred
  workflow (`integrations/alfred`, macOS) and an Obsidian plugin
  (`integrations/obsidian`, desktop) with the same no-shell CLI approach.
  Flow and Alfred search the library with `uk`, open results at their
  timestamp, copy citations and uoink pasted links; Obsidian inserts
  timestamped citations into notes. None is in its store yet. All four quote
  saved transcript and article text, mark a cut-short quote with "…", and
  cite title or metadata matches as a plain link.
- winget manifests and a Homebrew cask for 3.12.0 in `packaging/`, and a
  submission kit with paste-ready text for each directory and store in
  `docs/submissions/`.
- The agent-kit plugin folder has the README and license that the Claude
  plugin directory requires.
- `uoink mcp` starts the stdio MCP server from the `uoink` command on PATH, so
  any client can launch Uoink with `"command": "uoink", "args": ["mcp"]` and
  no install path. On Windows, clients that cannot start `.cmd` files use
  `cmd /c uoink mcp`. It runs the same server as `uoink_mcp.py`, honors
  `UOINK_MCP_TOOLSET`, and keeps stdout for JSON-RPC only. The root
  `uoink.cmd` and `uoink` launchers route `mcp` to the CLI as well, and the
  dashboard counts a client entry that runs `uoink mcp` as connected.

### Changed

- One button system across the dashboard, the extension popup, the setup
  page and the in-page Uoink buttons: primary, secondary, ghost, danger, link
  and icon variants share one height, padding, pill shape and 600 weight, with
  visible hover, press, keyboard focus, disabled and loading states in light
  and dark. Primary buttons now respond to the pointer, disabled buttons look
  disabled, and Stop Uoink reads as destructive. Each view keeps one primary
  action: "Open YouTube" is a link, Sources keeps "Uoink it", For You keeps
  the top recommendation's "Write from this", and Settings > Agents keeps the
  first Connect button. The setup page moves its primary to the current step.
- The paste box status ("Paste a link") is plain helper text, and the
  "Learn: ..." pills are underlined help links.
- The Windows tray menu uses the Mac menu's words: Open dashboard, Open
  folder, Recent items, Settings, and "No recent items yet" (was "yoinks").
- On a Mac, Settings says "Open at Login" and "notification" instead of the
  Windows "Autostart on login" and "balloon".

### Fixed

- The in-page Uoink button on YouTube, Reddit and X shows a keyboard focus
  ring on light and dark pages, and its hover no longer puts white text on
  bright orange.
- Generate's "Newsletter" output no longer breaks mid-word.
- The sidebar no longer shows two selected pages after you leave Settings
  by a link or the address bar.
- The article reader shows `*italic*` and `_italic_` text as italics instead
  of raw asterisks.
- Wikipedia articles capture instead of failing as an "empty JavaScript
  page". The wiki skin puts feature flags such as `main-menu-pinned-disabled`
  on the `<html>` element, the menu filter matched them, and the whole page
  was dropped before the text was measured. Class names on `<html>` and
  `<body>` no longer hide the page; empty JavaScript pages still fail.
- Wikipedia captures are titled with the article name instead of its short
  description. When a page's structured data gives a different `name` and
  `headline`, Uoink now uses the headline only if it matches the page title
  and the name does not, as Readability does. Before, the headline always
  won, and Wikipedia's headline is the short description.
- Captured web pages show a thumbnail in the Library. Uoink saves the page's
  `og:image` (else `twitter:image`, else `image_src`) as `thumbnail.jpg`,
  where video captures keep theirs, through the same public-network checks,
  10 MB cap and image type check as saved images. A missing or broken image
  leaves the page saved without a thumbnail.
- An X post with a video shows the video's poster on its Library row instead
  of a grey "post" block. Capturing the post saves the poster as its
  thumbnail; a poster that can't be fetched never fails the capture. Text
  and photo posts look as before.
- An X or Reddit post with a video opens in the reader as a video: a timed
  transcript, **Watch on X**, and the same transcript notes a YouTube video
  gets, including why there is no transcript.
- The Sources page's paste box offers **Allow <site>** when the site
  allowlist turns a page away, like a Library capture row, instead of a
  toast that sent you to Settings.
- The model status gives no download size for the bundled Whisper model
  (`estimated_download_mb` is `null` while the bundled copy runs).
- Opening Settings at a section from another page (such as "Download it in
  Settings") lands on the section. It used to stop short by the height of
  the lists that load above it, leaving the heading under the one-time usage
  card or, in the Mac app, below the window.
- Newest first is newest first in a library that mixes videos with pages,
  posts or notes. Videos store their save time as local time and the rest
  as UTC, and the two were compared as text, so west of UTC a page saved in
  the morning outranked a video saved that afternoon. The Library list and
  sort control, date filters, `uoink recent` and the MCP recent and facet
  tools now compare both as local time. Stored times are unchanged.
- Topic keywords match whole words. A page that says "average" or "storage"
  no longer files under AI and ML for containing "RAG", and a keyword like
  "AI" no longer matches inside "said". Links, and description lines that
  are only a short label and a link ("Facebook - https://..."), no longer
  count, so a lecture's social link list doesn't file it under Social Media
  Research. A plural "s" still matches ("creators", "LLMs").
- The Mac `.mcpb` no longer describes itself as reading a library "on
  Windows" in Claude Desktop.

### Compatibility and testing

- The MCP server still exposes 91 tools by default and 35 with
  `UOINK_MCP_TOOLSET=core`. `uoink mcp` starts the same server.
- The Windows installer is about 519 MB and the Mac DMG about 711 MB, the
  same as 3.12.0 within 3 MB.
- The winget and Homebrew manifests in `packaging/` still point at the
  published 3.12.0 files until 3.12.1 is published.

## [3.12.0] - 2026-10-30

### Added

- Every download ships the Whisper transcription model, so a fresh install
  transcribes videos that have no captions with no download step. The
  Windows installer and the Mac app carry the default **base** model (OpenAI
  Whisper, MIT, in SYSTRAN's faster-whisper conversion), pinned to one
  Hugging Face revision and SHA-256 checked when the installer is built.
  The Windows installer grows by about 129 MB. A model you downloaded
  yourself still takes precedence, and other sizes still download only when
  you ask. Podcast transcription uses the same copy.
- Settings > App > **Appearance**: Match Windows (Match system on a Mac),
  Light or Dark. The helper keeps the choice, so the Uoink window and a
  browser tab agree, and the page opens in the chosen theme with no flash.
- The needs-attention badge names the problem (`No transcript`,
  `Comments failed`, `2 issues`...). Clicking it opens a drawer that says
  why for each item and offers **Re-uoink**, which refreshes the item in
  place.
- A page the site allowlist turned away gets **Allow <site>** on its Library
  row. One click adds the site and saves the page.

### Changed

- Health checks only count what a source can have. Web pages, X and Reddit
  text posts and images are no longer flagged for a missing transcript,
  screenshots or comments, and comments the uploader turned off no longer
  count as missing. X and Reddit posts with a video keep their transcript
  and screenshot checks. Existing items are corrected on the next Library
  load, with no re-capture.
- A row reads **Done** only when nothing is outstanding. A row with a badge
  reads **Saved**.
- The sidebar's Generate and Sources counts now count saved drafts and
  subscribed sources, and hide at zero. **Clear filters** shows only while a
  filter, search or type is on.
- Videos with nothing to transcribe are not problems. A video with no audio
  reads "no audio", and one where Whisper heard no speech (music, silence)
  reads **Done · no speech found**. The note says "No transcript: captions
  unavailable, and Whisper found no speech" instead of reporting missing
  captions.
- Video posts on X and Reddit say how their transcript came out ("transcript
  by Whisper", "no captions") instead of "post and thread".
- Reading an item, the Back row stays at the top while you scroll. Esc
  closes the reader, and Back (the button, the browser's or the mouse's)
  returns to the same place in the Library.
- Settings no longer offers to download a model that is already on the
  device. Items saved before the model was there say to Re-uoink instead
  of to download it, and when a model really is missing, the
  needs-attention drawer's "Download it in Settings" opens Settings at the
  transcription-model control.
- Settings > "Sites Uoink works on": Enter adds the site, and a pasted link
  saves its host instead of the whole URL, which could never match.
- The dashboard and setup splash are fetched fresh on every load, so a tab
  left open across an upgrade shows the new version instead of the old one
  for up to five minutes.
- From a source checkout, `./uoink status`, `./uoink tools` and the other
  agent subcommands run the agent CLI instead of starting the helper.
  `doctor`, `rebuild-index`, `search` and `clips` still go to the helper.
- The agent skill no longer calls the Mac build private, and says Claude
  Code passed Mac acceptance.

### Fixed

- Screenshots are taken at the times their labels say. Each one used to be
  half an interval late (the `[00:00:00]` shot was about 15 s in), and a
  clip shorter than half the interval got no screenshots at all, so
  re-capturing a short X clip failed with "Screenshot generation produced no
  images".
- Linux: an exited process that hasn't been reaped yet (a zombie) no longer
  counts as running in the liveness checks for subscriptions, the library
  mirror, writer peers and install receipts.
- The one-time usage-sharing card leaves a gap above the content that
  scrolls under it.

### Compatibility and testing

- The MCP server still exposes 91 tools by default and 35 with
  `UOINK_MCP_TOOLSET=core`.
- The Windows installer is about 519 MB (390 MB in 3.11.2) and the Mac DMG
  about 709 MB (580 MB), because both now carry the Whisper base model.
- The IPv6 refusal test skips on machines that cannot bind `[::1]`, and says
  why.

## [3.11.2] - 2026-10-25

### Added

- A Mac build for Apple Silicon (macOS 15 or later), released as a preview.
  `Uoink-3.11.2-macos-arm64.dmg` is signed with a Developer ID, and Apple has
  notarized both the app and the DMG, with tickets stapled. It opens after
  macOS's standard "downloaded from the internet" prompt, with no security
  override. The setup page offers **Download for Mac** and the steps to drag
  Uoink to Applications.
- macOS: opening Uoink.app while Uoink is running shows the dashboard.
  Before, a second open did nothing, and the menu-bar icon (which the
  MacBook notch can hide) was the only way back in.
- macOS: the dashboard and the setup splash open on the display under the
  pointer instead of the main display.
- macOS: the Desktop access prompt says why Uoink asks ("Uoink saves your
  captures in the Uoink folder on your Desktop.").
- Chrome Web Store build. `scripts/build_cws.py` writes an allowlisted store
  zip with no manifest key, mock API or source maps. The helper trusts the
  store item ID from `extension/store-config.json` (exact origin match) next
  to the pinned developer ID. Setup keeps the unpacked-extension flow until
  the listing is approved; `scripts/sync_store_links.py` then switches the
  splash, setup page and README to "Add to Chrome".

### Changed

- Extension onboarding knows which OS it's on. On a Mac, the dashboard's
  "Get the extension" card shows `~/Library/Application Support/Uoink/extension`
  (then the real path once the helper answers), and **Open extension folder**
  reveals it in Finder and copies the path. Chrome's **Load unpacked** picker
  hides `~/Library`, so the card explains pressing ⌘⇧G and pasting. The setup
  page, dashboard and extension popup no longer say Windows-only things on a
  Mac; when Uoink isn't running, the popup says to open it from Applications
  or Spotlight.
- The extension no longer requests the unused youtu.be, mobile.twitter.com
  and localhost:5179 host permissions.
- macOS: desktop alerts are kept for capture results and helper failures
  only. The "Uoink is ready" banner is gone, because a launch already opens a
  window. A notifier app of Uoink's own is planned for 3.12; until then macOS
  credits these alerts to Script Editor.
- macOS: dashboard copy says "this Mac" instead of "this PC".
- Setup splash: Chrome is listed first and Comet is detected. When a browser
  won't open its extensions page from the splash (Comet ignores it), Uoink
  copies the address and the steps say to paste it in the address bar.

### Fixed

- YouTube captures save their transcript again. Uoink asked for every
  caption track starting with "en", which includes YouTube's
  auto-translated tracks (en-de, en-ja...). YouTube rate-limits those
  separately, and one refusal there stopped the whole caption download, so
  captures said "YouTube refused captions". Uoink now asks for en, en-US,
  en-GB and en-orig by name, and prefers uploaded English captions over
  auto-captions.
- A failed index write no longer wedges the helper. A write that raised
  (for example a duplicate folder name during the startup backfill) left its
  SQLite transaction open, and every later save on that helper failed until a
  restart. Upserts, deletes and the other 22 older write paths now roll back
  their own failures. `write_transaction()` and `read_snapshot()` still refuse
  to start over an open transaction instead of committing or discarding it.
- Re-capturing an item saved by an older version refreshes it in place
  instead of creating a second folder. Duplicate folder names no longer fail
  the startup backfill; each is skipped with one warning and `uoink doctor`
  lists them. The backfill stays incremental: known items are not re-indexed
  on each start.
- An MCP stdio request over 64 KiB (for example a long `uoink_note`) is
  refused with its own request ID instead of `id: null`, so the client no
  longer waits forever.
- Captions longer than the video are cut at the video's end, and YouTube's
  `\h` hard spaces and `[\h__\h]` censor markers are cleaned out of
  transcripts.
- The supervisor writes the helper's output to `helper-output.log` as it
  arrives. Before, short output sat in the pipe until 4 KiB had built up or
  the helper exited.
- Setup splash: no white corners, the bottom button is no longer clipped,
  and the footnote no longer overlaps a button.
- macOS: if the menu-bar icon can't be loaded, the menu bar shows "Uoink" as
  text instead of failing to start.

### Compatibility and testing

- The MCP server still exposes 91 tools by default and 35 with
  `UOINK_MCP_TOOLSET=core`.
- macOS qualification signs with Developer ID, notarizes and staples the app
  and DMG in CI, then launches the quarantined DMG without an override and
  collects an installed receipt from the final signed bytes. It also checks
  the real LaunchAgent contract (`--helper --startup`,
  `KeepAlive.SuccessfulExit=false`, `ThrottleInterval` 30) and no longer
  depends on reverse DNS on CI runners.

## [3.11.1] - 2026-10-25

### Added

- Web articles are extracted by a built-in port of Mozilla Readability's
  main-content algorithm (Apache-2.0). Saved Markdown keeps headings, lists,
  quotes, code, simple tables and links, and reads the title, author, date and
  site from JSON-LD, OpenGraph and meta tags. Crawl4AI, where installed, and
  the old regex path remain fallbacks, and the engine used is recorded.
- Saved X posts keep quote posts, media descriptors (photo alt text, video and
  GIF variants, posters), expanded links and real counts. Every capture says
  whether its text is complete, truncated or unknown, and which provider
  supplied it. Missing thread parents and tombstoned quotes are disclosed.
- A per-user supervisor restarts the helper after a crash (3 restarts per 10
  minutes, with backoff), honors Quit until the next login or a manual start,
  and reports crash loops. On Windows it is a per-user Scheduled Task that
  replaces the Run entry. A port conflict stops after one launch.

### Changed

- Tool, server, `.mcpb`, extension and agent-kit descriptions were rewritten
  for search and for agents. All 91 tool definitions were rewritten against
  Glama's tool-definition rubric, and a Linux container build was added for
  directory listings.

### Fixed

- Caption-less X videos now get a local Whisper transcript. The fallback was
  handed the screenshot download, which on X is a video-only stream, so every
  attempt failed with "tuple index out of range" and the note said "No
  captions available." Uoink now checks the captured media for audio and,
  when there is none, downloads the source audio once (cut to the same ranges
  for long videos). When no audio exists, the note says so and the library
  labels it "no audio". Model loading stays cache-only.
- Paywalls, login walls and empty JavaScript pages are labeled failed
  captures instead of saved as successful articles.
- 22 helper write paths never committed. Saving claims, style anchors,
  writing pieces and drafts, workspaces, channels, allowed sites, scripts,
  tags and playlist poll failures returned success, kept the SQLite write
  lock, and lost the row when the process exited. Meanwhile other processes
  got "database is locked", and later transactions on the helper failed.
  Every one now goes through `Index.write_transaction()`, which commits, or
  rolls back on error. Return values and errors are unchanged.
- Opening the bare helper address (`http://127.0.0.1:5179/`) in a browser
  redirects to `/dashboard` instead of returning "missing or invalid token".
  The Host check still runs first.

### Compatibility and testing

- The MCP server still exposes 91 tools by default and 35 with
  `UOINK_MCP_TOOLSET=core`. This is a Windows release; the Mac preview is
  not part of 3.11.1.

## [3.11.0] - 2026-10-22

### Added

- Forgiving keyword search is the default. Search drops common English words,
  matches any remaining word and ranks results in groups: an exact title first
  (ignoring case and punctuation), then results with every useful word, then
  partial matches, with BM25 ordering inside each group. `match: "strict"`
  keeps the previous every-word search; the dashboard calls it **Exact words**.
  This covers `search_library`, `search_uoinks`, `search_clips`,
  `find_mentions`, `/memory/search`, `/api/corpus/v1/search`, `uoink search`
  and the dashboard, which selects **Best match** order when a query starts.
- Optional local semantic search in Settings > Semantic search. After the user
  accepts the Gemma Terms of Use and Prohibited Use Policy, Uoink downloads
  EmbeddingGemma from Hugging Face once (about 330 MB, pinned and hash
  checked), builds a vector index in the background, keeps it current as
  captures change and works offline after that. Settings has Pause, Resume and
  Remove; Remove deletes the model, its vectors and the acceptance record.
  The model is not bundled in the installer, `.mcpb` or DMG, and a build check
  fails if it is. No MCP tool can accept the terms or start the download.
  The installer includes the EmbeddingGemma notice and both Gemma documents.
- `search_uoinks`, `search_clips` and `search_library` take an optional `mode`:
  `auto` (default; hybrid when the semantic index is ready, keyword
  otherwise), `keyword`, `semantic` or `hybrid` (reciprocal rank fusion, k=60,
  over the top 100 of each). Responses name the mode that ran in
  `search_mode` and give a `fallback_reason` when search fell back to keywords.
- Quotable citations. Search results carry the source ID and, only when the
  passage really contains the match, the passage text with its clip ID and
  start and end seconds or its character span, plus the timestamp where one
  exists. Otherwise `passage_verified` is false and `citation_reason` says
  why. `find_mentions` keeps its stored `timestamp` and `deep_link` and adds
  verified timing in `timestamp_seconds` and `passage`. `/api/corpus/v1/search`
  keeps its exact v1 response unless the caller sends `search_details=true`.
- **Share anonymous usage counts** in Settings > App > Usage sharing, off by
  default, with a one-time dashboard card whose default is **No thanks**. When
  on, the helper sends at most one report a day to `usage.uoink.app`: counts
  of tool calls by tool name, stdio and HTTP calls, AI apps from a fixed list
  (others count as `other`), captures by source and result, and searches, plus
  a random install ID, a report ID, app version, operating system and major
  version, processor type, install type and hours covered. Reports never
  include content, URLs, titles, paths, search text, usernames, IP addresses
  or account details. **See what is sent** shows the next report and the last
  ten sent. Turning sharing off deletes the install ID, counts and sent
  history. Isolated installs and tests never send, and `UOINK_USAGE_SHARING=0`
  set for the helper stops sending. See [usage sharing](docs/usage-sharing.md).
  Release notes before 3.11.0 that say Uoink has no telemetry describe those
  releases.
- `uoink connect` adds 10 clients: Kiro, Copilot CLI, Auggie, Factory Droid,
  Qwen Code, Crush, Antigravity, Chatbox, Dive and Perplexity (Mac). It now
  has 48 recipes. 45 are checked against each client's official documentation,
  with sources and check dates in `docs/integrations-verification-2026-10-21.md`,
  and `uoink connect` prints each recipe's verification status.
- Linux in the client tables. Recipes carry a Linux location where the client
  has one, and the tables in `docs/connect-your-agent.md` and the agent kit
  list Linux. A Linux location without its own Linux doc source is labeled as
  reusing the POSIX spelling. Clients with no Linux build (Claude Desktop,
  Raycast, AnythingLLM, Obsidian) refuse on Linux instead of printing a macOS
  path, and Mac-only recipes refuse on Windows.
- The dashboard detects Continue. It reads Continue's `config.yaml` (and the
  legacy `config.json`) read-only and shows Continue as connected when an MCP
  entry launches this install.

### Changed

- The MCP server moved from the Python SDK 1.28.1 to the official SDK 2.3.0,
  which implements the stateless 2026-07-28 protocol. Stdio serves both eras:
  clients that send a legacy `initialize` (protocol versions 2024-11-05,
  2025-03-26, 2025-06-18 and 2025-11-25) connect as before, and 2026-07-28
  clients can use `server/discover` or an inline first request. HTTP
  `/mcp/v1` keeps its existing contract and is not advertised as 2026-07-28
  HTTP. The SDK move changes no tool names or schemas.
- Installer dependencies: `mcp` 2.3.0, `mcp-types` 2.3.0, `httpx2` 2.16.0,
  `httpcore2` 2.16.0 and `truststore` 0.10.5 join; `httpx`, `httpcore`,
  `httpx-sse`, `pydantic-settings` and `python-dotenv` leave. The locked graph
  has 139 packages, with about 172 KB more wheels.
- Dashboard connection status for Claude Desktop, Cursor and Cline now checks
  whether any MCP entry launches this install, not whether a key named
  `uoink` exists. An entry that points at an old or moved install, or at a dev
  checkout, now shows **Connect**, which rewrites it and keeps a backup. A
  renamed entry that launches this install counts as connected. A bundle
  missing its launcher reads as not connected instead of failing the scan.
- Continue is manual only. Its current config is YAML, so the dashboard's
  Connect returns 409 with instructions and writes nothing;
  `uoink connect continue` prints a standalone
  `.continue/mcpServers/uoink.yaml` entry.
- Third-party notices prefer a package's PEP 639 `License-Expression` over its
  license classifier.
- Library search uses separate read connections with per-request deadlines,
  so up to four library reads run at once (previously two). The two-second
  deadline and rate limit are unchanged. Large forgiving clip searches rank a
  bounded shortlist of sources (`max(32, limit)`) before ranking their clips,
  so clip results are a ranked selection, not an exhaustive listing.

### Fixed

- MCP stdio error replies follow the specification: an unknown method returns
  -32601, malformed JSON returns -32700 with a null id, a request with a null
  id returns -32600, and an accepted cancellation gets no response.

### Compatibility and testing

- The MCP server exposes 91 tools by default and 35 with
  `UOINK_MCP_TOOLSET=core`. No tool is added or removed, and consent gates
  are unchanged.
- Search schema changes are additive optional parameters (`match`, `mode`,
  and `search_details` on corpus v1).
- Upgrading keeps the library and saved captures. Migration 0031 adds a clip
  metadata index, and migration 0032 rebuilds the derived keyword search
  indexes once on first start. On a 3,000-source test library with 180,000
  clips, the rebuild took 2.8 seconds and the index file grew from 154 MB to
  231 MB, 34 MB of it reusable free space. Source, clip and mention data were
  unchanged (hashes compared).
- Frozen 30-query benchmark on a copy of a 693-source library, top 5:
  strict (the previous behavior) 10/30, forgiving keyword 24/30, semantic
  27/30 and hybrid 28/30. All 10 keyword queries were found in every mode.
  p95 latency was 7 ms, 46-52 ms, 106 ms and 333 ms. Exact titles came first
  for 692 of 693 sources; the miss is two captures with the same title. The
  first semantic index build took about 40 minutes for 693 sources on CPU,
  in the background.
- On a synthetic 3,000-source library with 180,000 clips, every measured
  search call stayed within 1.5 times the previous search code's time or
  under 150 ms, and batches of two and four concurrent library searches all
  succeeded.
- Real clients against the SDK 2 server, run from source with an isolated
  profile: Claude Code 2.1.307 listed 91 tools (35 in core mode) and called a
  tool, also with `MCP_PROTOCOL_NEGOTIATION=auto`; Codex 0.153.4 called a tool
  with its default settings and with `CODEX_MCP_PROTOCOL_VERSION=2026-07-28`.
  The installed 3.11.0 build, in an isolated profile: Claude Code 2.1.308
  listed 91 tools and called one; Codex 0.153.4 called two tools.
  Characterization recordings from SDK 1 cover all
  four legacy protocol versions, and 66 adversarial cases pass in both eras.
- Client recipes: 45 of 48 are checked against official docs. The connect
  docs still mark client acceptance as "not yet tested" for every recipe.
- No usage report was sent during verification; tests mock the request.

## [3.10.0] - 2026-10-19

### Added

- The `uoink` command lets agents search saved sources, read evidence, capture
  URLs, save notes, and call registry tools from a shell. For example:
  `uoink search "working memory" --limit 5`, `uoink recent --limit 10`, and
  `uoink note "A useful thought" --title "Research note"`. Local reads work
  without a running helper. Capture and paid tools keep their existing gates.
  The installer adds the command to User PATH by default through the checked
  **Add the uoink command to PATH for AI agents** checkbox. Open a new terminal
  after installation, then run `uoink status`.
- A portable Uoink skill for Claude Code, Codex, pi, Hermes Agent, and OpenClaw
  covers finding evidence, citing sources, and using MCP tools or the CLI.
  `uoink skill path` locates it; `uoink skill install --to <skills-directory>`
  copies the skill and its references into the agent's skills directory.
- The Claude Code plugin marketplace at `ryanbiddy/uoink-agent-kit` is
  published with this release. It bundles the skill and MCP connection for a default install.
- `uoink connect` provides setup recipes for 38 clients and integrations.
  Run `uoink connect --list`, then `uoink connect <client>` for config or
  instructions and where to put them. It does not edit client settings.
  The dashboard has **Add to Cursor** and **Add to VS Code** buttons that open
  the client's review flow.
- [Connect your agent](docs/connect-your-agent.md) documents the CLI, skill
  paths, client recipes, and known limits. [Agent installation](llms-install.md)
  gives Windows download, checksum, silent install, and connection steps.

### Compatibility and testing

- The MCP server exposes 91 tools by default. Consent gates are unchanged.
- No data or settings changes besides the optional PATH entry. No index or
  migration is added; existing libraries and saved captures stay in place.
- Tested on a clean isolated install: Claude Code 2.1.302 (MCP: 91 tools, a note
  saved and listed; skill plus `uoink` command with no MCP: note saved and listed),
  Codex CLI 0.153.4 (MCP: note saved and listed), and the `uoink` command itself
  (`status`, `note`, `recent`, `connect`). The Claude Code plugin loads its skill
  and starts its MCP server; its tool calls were not run end to end because the
  test install is isolated. Gemini CLI and pi were not tested (no sign-in on the
  test machine). Every other recipe is marked "not yet tested".

## [3.9.3] - 2026-10-19

### Added

- Uoink is listed in the official MCP registry as `io.github.ryanbiddy/uoink`.
  Each published release updates the listing through a GitHub Actions job
  (`.github/workflows/mcp-registry.yml`) that first checks `server.json`
  against the tag and the release checksums.

### Fixed

- The three tool schemas with a top-level `oneOf` (`claim_library_work`,
  `apply_reshelving`, `set_source_consent`) are now flattened on the HTTP MCP
  connection too. HTTP MCP clients that pass tool schemas to a model no longer
  drop Uoink's tools because of those schemas. The server still checks the
  exact frozen schema for every call. The MCP server exposes 91 tools by default
  on both transports.
- Activity and Phase 5 measurement reads are faster on large libraries. In
  seven local runs per size, median read time fell from 40.3 to 30.8 ms for
  548 items (23% less time), and from 461.4 to 285.5 ms for 10,000 items
  (38% less time). Responses are byte-identical; the 2-second deadline stays.
- No data or settings changes. No new index or migration. Installing over
  3.9.2 keeps your library and saved captures.

## [3.9.2] - 2026-10-18

### Changed

- The MCP server exposes 91 tools over the standard connection used by Claude
  Desktop (.mcpb), Claude Code and Cursor, up from 35. Every Uoink tool is included.
- `UOINK_MCP_TOOLSET=core` keeps the previous 35-tool set for clients that cap
  tool counts. Full mode keeps those tools first in their original order.
- Consent gates are unchanged.
- Three tools whose input schemas used a top-level `oneOf` (`claim_library_work`,
  `apply_reshelving`, `set_source_consent`) are advertised over stdio as one object
  with the variants' fields, so Claude Code and Claude Desktop load every tool.
  The server still validates the exact schema.

## [3.9.1] - 2026-10-18

The MCP server still exposes 35 tools over stdio.

### Changed

- Writing warnings now use "canned-phrase" wording. Voice DNA remains the
  voice spec's name.

### Fixed

- Fixed the Windows/Ubuntu CI test baseline. Windows-only Library mirror
  and installer-receipt tests skip on other systems, and portable tests
  now pass on both. A few timing-sensitive measurement tests can still
  miss their budget on slow CI runners.
- Linux isolated-install stop recognizes exited processes, including
  unreaped children, instead of reporting their liveness as unknown.
- Made the YouTube pacing test deterministic by checking process event order
  independently of the operating system's clock resolution.

## [3.9.0] - 2026-10-18

### Added

- Settings → Connected services and Sources → Discover: write-only
  ScrapeCreators key controls, the disclosure gate, credit plans, balance
  testing, daily caps and separate agent consent. Each Run and queue click
  obtains a fresh intent; results sort by lift and up to ten picks can be
  queued without loading third-party thumbnails.
  Failed local saves retain paid results and offer a save-only retry.
  Local library or ledger errors also preserve fetched candidates.
  Deleted, unavailable and cancelled captures have distinct states; real
  failed capture attempts remain failed.
- Generate → Research: five playbooks with creator, capture, or topic scopes,
  cited reports, inline citation warnings, draft saving, and Tweet/Thread
  follow-ups. Runs use a connected agent first, then your Anthropic key, or
  prepare a free prompt to copy into Claude. Run stays disabled until the
  request settles; provider and library errors never trigger a paid retry.
  Packet refusals show the server's message, reason, and recovery step.
- Discovery tools on stdio and HTTP: `discover_candidates` plans and spends
  confirmed credits; `queue_discovered` sends up to ten picks through the
  existing capture queue, with intent/agent gates and duplicate protection.
  The MCP server now exposes 35 tools over stdio, with 91 HTTP registry tools
  and nine prompts.
  Token-gated `GET /discovery/runs/<run_id>` reconciles capture state without
  spending or queueing. Picks are due immediately in the retry worker's local
  clock. Local playbooks use the target-filtered 24-file reader and newest
  snapshots, including YouTube channel IDs from saved channel URLs and keyword
  Shorts. Playbook authors remain local display names. Late key errors cannot
  invalidate a replacement key.
  Source, privacy, security and MCP docs describe these flows.
  A newer rerun that failed or was refused before keeping any row does not
  replace an older snapshot or block keyword fallback; partial runs and
  successful empty runs still count as the newest snapshot.
  Creator snapshots take precedence over newer keyword hits. Mixed YouTube
  results report baselines per content group. Failed or cancelled picks can
  be explicitly queued again without duplicating active captures.
  Empty failed receipts now carry a filename marker so repeated failures
  cannot consume the 24-file packet budget or hide keyword fallback. SQLite
  makes active-URL deduplication exclusive across helper and stdio processes;
  both run receipts reconcile to the same pending capture. Argument errors on
  `/tools/discover_candidates`, `/tools/queue_discovered` and
  `/tools/get_playbook_input` return HTTP 400 with the standard error envelope.
  Storage docs now disclose the submitted query, handle or channel_id, run
  identity, accounting, coverage and error envelopes, including failed runs,
  alongside candidates, metrics and queue state. The daily purge removes all
  these run records once older than 90 days. Intent docs clarify that an HTTP
  client holding the helper token can omit Origin and fetch metadata to mint
  an intent; browser checks do not prove a human click. No MCP tool can mint an intent.
- ScrapeCreators discovery adapter with default-off settings, profile-scoped
  keyring storage, five-minute dashboard intents, a 25-credit daily default cap,
  and a UTC credit ledger. Requests use a pinned host, refuse redirects, and
  stop on errors without retrying. Normalized runs retain at most 60 candidates
  and expire after 90 days. The installer stages and includes the adapter.
  Endpoint paths and fields are pinned to the OpenAPI examples fetched October 16,
  including `/v1/youtube/channel-videos` and `/v1/credit-balance` (`creditCount`).
  Run records and filenames identify the requested mode, platform and target.
  TikTok picks use the row's video ID, correcting URLs that point to another post.
  The bounded reader filters by target before its 24-file limit.
- Token-gated `POST /playbooks/run` for explicit research generation with a
  saved Anthropic key, metered per playbook, with citation warnings and refs.
  Reports save through the existing draft route. Privacy and security docs
  describe the library text sent to Anthropic; dashboard controls are pending.
- Shared core transcript chapter limits for prompts, MCP tools and HTTP runs.
  Overflowed metric medians become null so extreme data remains renderable.
- Five local research playbooks on MCP as prompts and a shared
  `get_playbook_input` tool: 9 prompts, 33 stdio tools and 89 HTTP registry
  tools. The tool returns cited packets without model or network calls;
  unexpected adapter failures return a structured `internal_error`. Transcript
  packets cap chapters per capture and count omissions before response trimming.
- Local research packet builders for outlier posts, transcript intelligence,
  comment mining, creator teardowns and repurposing, with deterministic metrics,
  citation checks and bounded reads of saved discovery snapshots. Adapted
  ScrapeCreators documentation carries its MIT attribution and license.
  Mixed-platform reports exclude X from metrics, topic selection keeps search
  relevance order, and author matching accepts Unicode joiners. Unsafe comment
  and clip text is omitted and counted in packet coverage.
  The installer includes the playbook module and the MIT license linked from
  the generated notices.
- Video captures now retain comment and follower counts in their sidecars and
  index metadata. Generic captures also index views, likes and upload dates;
  shaped comments retain yt-dlp IDs and timestamps.
- Existing captures gain missing engagement fields from local sidecars and
  cached metadata in batches of up to 25 rows and 32 MB per tick. The backfill
  updates only index metadata and preserves existing values and source files.

### Changed

- Merged the dashboard and extension re-haul into 3.9. Offline regressions now
  load the live-capture wrapper, supply the setup worker's sender identity,
  exercise the current diagnostic renderer and derived article-button label,
  and read the stdio tool inventory without opening a Windows event-loop socket.
  Phase 3 acceptance fixtures keep their scratch files in the OS temp directory.
- To import a backup with `POST /corpus/import` or CLI `--import-corpus <file>`,
  copy it into the active output folder's `_exports` directory first and supply
  its absolute path. Both reject relative paths and files outside `_exports`.
  Invalid, missing or unreadable imports return HTTP 400 (or CLI JSON with
  `ok: false`) without exposing local paths.
  Local index rebuilds still restore exports from their explicitly selected root.
- Dashboard and extension error details now show `<path>`, `<url>` and `[redacted]`
  placeholders. Spaces and tabs within each line are compacted; line breaks stay
  intact so extension notifications can still show the last tool error.
  Ordinary diagnostics such as "This video requires a GVS PO Token which was not
  provided." remain readable. Redaction happens before the existing detail length
  limits, with input capped at 65,536 characters before regex processing to keep
  oversized tool output from stalling error handling. Timeout details show separate
  `Command:` and `Timeout:` lines. Unquoted paths keep separate placeholders,
  and retry diagnostics keep their trailing text within the existing
  200-character limit.
  Full diagnostics remain in the local `server.log`.
- A failed podcast transcription's job error and episode transcript error, and a
  deferred podcast publish error, now read like `CalledProcessError: exit status 1`
  or `TimeoutExpired: timed out after 30 seconds` for subprocess failures; other
  exceptions keep their sanitized message. For subprocess errors the podcast job's
  `error_detail` still carries the redacted command line (and a failed
  subprocess's redacted output).
- Local, intranet and IP-address sources now fail through these fetch paths;
  blocked thumbnails are omitted. Existing downloaded podcast audio remains
  usable. Podcast downloads and generic yt-dlp extraction make an additional
  checked GET before starting, using the podcast or page fetcher's User-Agent
  on every redirect hop. Hosts that reject it cannot be captured through
  these paths. These fetches connect directly and no longer use system or
  environment proxy settings. `/extract/any` reports admission refusals and preflight failures,
  including response timeouts and HTTP protocol errors, as HTTP 400 errors.
  Fixed YouTube hosts, including YouTube Music, and strict
  X/Twitter, TikTok and Instagram capture retain their existing yt-dlp flow;
  other URLs on those hosts, such as relaxed `/live/status` probes, take the
  checked GET. YouTube keeps its original URL and shared rate limiter without
  an extra GET.
  See [the network policy and its limits](docs/security.md#url-and-identifier-validation).
- Existing unpacked-extension users must reload the extension once after this
  update. If the old ID differs from `bkcapfidedhfcjpmjabeopfbcjcbmdmi`, extension
  storage starts fresh under the new ID: reapply extension preferences as needed;
  the helper token is fetched again. The helper's library and captures stay in
  place. See [the security model](docs/security.md) for additional trusted IDs.
- The setup page's Helper status panel and the dashboard's Settings > Local app
  status line no longer show Anthropic key checks; key status stays in the
  dashboard's own key section. The tray no longer reports Degraded only for an
  invalid key. The setup page's Installation folder row shows the standard
  `%LOCALAPPDATA%\Uoink` location instead of the real path, and its Open folder
  button no longer opens the folder.

### Security

- Restrict `POST /corpus/import` and CLI `--import-corpus` to resolved files inside
  the active output folder's `_exports` directory. Reject relative paths, parent
  traversal and symlinks or junctions that escape that directory before reading a file.
- Sanitize machine error details before returning them or saving them in jobs:
  redact local paths, URL credentials, API keys and labelled credentials.
  A credential's whole value is redacted, including commas, escaped quotes and
  apostrophes inside it, for prefixed flags such as `--video-password`, the
  `--flag=value` form and argument lists such as `'--token', 'value'`.
  Failed and timed-out subprocesses redact whole credential arguments before
  quoting them, including values containing spaces or line breaks.
  Preserve full path redaction for apostrophes, colons and repeated separators,
  including doubled backslashes, while supporting spaces in directory names.
  Quoted paths also redact names such as `James' O'Brien`; unquoted spaced
  directory names can include colons, as in `james' smith:family`.
  Quoted paths redact through the end of their line unless the last closing
  quote follows a filename with an extension and a complete diagnostic phrase
  follows it, such as `wasn't found`. Ambiguous words after an apostrophe are
  removed even without separators or dots, along with later paths on that line.
  This applies to POSIX, Windows drive and UNC paths, including paths cut off
  by the input cap. It can hide the rest of a command or diagnostic line after
  a quoted path. Redaction never crosses a line break.
  Whole URLs become `<url>`; words such as "download/network" are not paths.
  The failure handlers that record these details (extraction, playlists,
  sessions, the retry queue and podcast transcription) write the raw command
  line and tool output only to `server.log` and log fixed or sanitized text to
  the console; podcast failures no longer store raw exception text in the job
  or episode. A podcast transcription or deferred publish error that comes from
  a subprocess is stored and logged to the console as its type and exit status
  (or timeout) only, never its command line. Other helper log lines still go to
  both the console and `server.log`.
- Optional subtitle-fetch and comments-worker failures now send raw exceptions
  and yt-dlp output only to `server.log`. The console shows sanitized summaries;
  comments failures no longer print yt-dlp's last stderr line. Subtitle-refusal
  detection and comments status updates are unchanged.
- Apply the standing-source public-network checks to podcast feed polls,
  stdlib page fetches and thumbnail downloads, and to the redirect chain
  checked before podcast enclosures and generic URLs reach yt-dlp. Reject
  IP literals and non-public DNS answers on the initial URL and every
  redirect hop, including when a saved feed's destination changes. IPv6
  answers that carry a non-public IPv4 (IPv4-mapped, NAT64 or 6to4) and
  hostnames that cannot be IDNA-encoded are refused too. Percent-encoded
  hosts are refused on the initial URL and every redirect, and DNS is checked
  for the exact host name the connection is made for. Each connection then
  dials only the addresses that passed that hop's check and never resolves
  the name again, so DNS rebinding cannot move it; the Host header, SNI and
  certificate checks keep the host name. Requests made inside yt-dlp and the
  Crawl4AI renderer resolve names themselves and are not covered.
- Check the initial page URL and DNS answers before starting Crawl4AI,
  including Writing Studio captures that bypass the site allowlist. This
  check does not cover redirects or subresources inside the browser renderer.
- Pin the extension's Chromium ID to `bkcapfidedhfcjpmjabeopfbcjcbmdmi` with a
  public manifest key. The helper now grants extension token bootstrap and CORS
  only to this ID and IDs explicitly added through `UOINK_EXTENSION_IDS` or
  `settings.extension_ids`. Previously, a nonempty environment variable replaced
  the settings list; now both sources are unioned with the pinned ID.
- Use a bodyless `POST /token` in the extension so Chromium sends its extension
  Origin and the helper checks the pinned or explicitly configured ID.
  Keep the client header, omitted credentials and `no-store` fetch policy.
  Without Origin, `/token` now requires `Sec-Fetch-Site: same-origin` and a
  present, allowed loopback Host. `Sec-Fetch-Site: none` and missing fetch
  metadata receive HTTP 403, closing the extension-worker GET bypass.
  Helper-served dashboard and WebView pages keep their same-origin GET path;
  update/reload the extension with the helper so token refresh uses POST.
  Older WKWebView clients that send neither header remain unable to bootstrap;
  open the dashboard in a browser that sends same-origin fetch metadata.
- Drop extension runtime messages whose sender ID differs from Uoink's own ID.
- Public `/diagnose` responses no longer include local paths, raw tool output
  or credential-store errors. Saved-key flags are omitted except for
  `anthropic_key_valid`: clients passing the existing splash metadata check receive
  it without a token, because the first-run splash needs it. The field is `true`
  for a saved key not marked invalid, `false` whenever `anthropic_key_invalid`
  is set, even if a 401 cleared the saved key, and absent only when no key is
  saved and the invalid flag is off.
  This diagnostic-only check requires no Origin header, `Sec-Fetch-Site:
  same-origin` or `none`, and a present loopback Host allowed on the helper's
  port. It does not authorize token bootstrap. `/health` and `/ping`
  carry none of these details; the console doctor keeps the full detail.
  The dashboard and splash cannot be framed by other pages
  (`frame-ancestors 'none'`, `X-Frame-Options: DENY`).
- In-page Uoink buttons on YouTube, Reddit and X articles ignore scripted clicks,
  so other extensions, userscripts or page scripts cannot start a capture.
  YouTube in-page copy goes only through the extension's offscreen document
  (no page clipboard call, no DOM textarea); a failed copy shows "Copy blocked"
  with a Try again notification. Content-script `openTab` requests open only
  Uoink pages, claude.ai, chatgpt.com and the local dashboard.
- Check dashboard external links by kind: remote/server URLs require HTTPS
  on `uoink.app` or its subdomains; fixed GitHub, Claude, X intent, and
  YouTube actions use an exact allowlist; captured source links require
  HTTP(S) and reject IP literals, local hosts, credentials, and non-default
  ports. Keep the exact local Startup URL working. Route Open YouTube
  through this check without a helper-side browser open. Block malformed
  links and keep blocked-link messages visible after copying Markdown.
- Document that the dashboard makes no features-manifest request. Add
  regression checks for the removed loader and catalogue, dashboard startup,
  and the URL allowlist in both browser and native-shell paths.

### Fixed

- Recover a corrupt library index by preserving the damaged database and
  sidecars before rebuilding from saved captures. Other storage errors stop
  recovery without deleting files.
- Give video capture folders a source-specific suffix and verify ownership
  before reusing a folder, so matching titles cannot overwrite another capture.
- Keep live-stream captures waiting for the recording by default and honor cancellation
  while waiting or running.
- Rotate `server.log` at 5 MB and keep three backups.
- Handle YouTube caption HTTP 429 refusals separately from video rate limits,
  allowing local transcription fallback with a visible caption-refusal note.

## [3.8.1] - Not released (these changes ship in 3.9.0)

### Added

- Titles and explicit read-only, destructive, idempotent and open-world hints
  for all 32 stdio tools, with matching HTTP metadata and a documented
  per-tool audit. The real stdio handshake test verifies the advertised hints.
- The privacy-policy link in the MCPB manifest and a README Privacy section
  covering local storage, source fetches, feed polling, FxTwitter and optional
  Anthropic calls.

### Fixed

- Updated bundled yt-dlp from 2026.07.04 to 2026.08.19.
- On a fresh install the dashboard's Library activity panel collapses to one
  line ("Library activity appears here after your first few captures.")
  instead of a wall of "Unavailable" tiles; with history it is unchanged.
- The `.mcpb` packer writes the bundled manifest without a UTF-8 BOM. Windows
  PowerShell 5.1 added one, and the official `mcpb validate` rejected the
  bundle as invalid JSON (the 3.8.0 bundle is affected).
- Windows-only process-authority tests are skipped on other platforms before
  they can change `os.name` and break pytest's path handling.
- Model-readiness fixtures resolve temporary paths, including Windows runner
  paths using `RUNNER~1`, before testing cache containment.
- Source version fields advance to 3.8.1; the setup page and install instructions
  point to the published 3.8.0 installer.

## [3.8.0] - 2026-09-15

### Added

- **Living Library media depth (Phase 6, contract `phase6-v1`).**
  The MCP server now exposes 32 tools over stdio (31 → 32: the read-only
  `export_cited_range`, which quotes stored cues with speaker labels,
  provenance, chapters and revision pins after validating every original
  artifact by bytes); the HTTP/OpenAPI registry grows to 88. Publication is
  fenced by a per-item ownership ledger, commits one coherent snapshot with
  Phase 2 invalidation, prunes obsolete owned `.media-inputs` artifacts after
  settlement, and podcast items record `seek_kind: "none"` until a player
  path exists.
- **Living Library reach, activity and standing capture (Phases 3 to 5).** The
  stdio surface grew from 25 to 31 at this point (`search_library`,
  `get_library_item`, `read_library_resource`, `get_library_activity`, and the
  client-run brief pair `get_library_brief_input` / `publish_library_brief`,
  the latter a local write under `reach/briefs`), five `uoink://library/v1/`
  resource templates and four prompts; the HTTP/OpenAPI registry grows to 87
  with the four source-subscription tools and the same additions.
  Contracts `phase3-v1`, `phase4-v1` and `phase5-v1` (internal design notes).
- **`search_clips` and `get_evidence_card` on stdio.** The two Phase 1 clip
  tools join the curated stdio MCP surface (23 → 25 tools); they call the
  same handlers as the HTTP/OpenAPI registry and return the same shapes.
- **Real model-usage meter.** Every Anthropic response's `usage` block is
  now accumulated per feature, model, and month into the local index
  (`usage.anthropic.<feature>.<model>.<YYYY-MM>`); `GET /settings/pricing`
  gains an `actual` block beside the estimate (D-17 "metered").
- **Scheduler heartbeat.** `/health` and `uoink doctor` gain a `heartbeat`
  block that separates tick completion, last successful poll, last ingest
  completion, and freshness. A failed feed poll no longer advances the
  success timestamp; a stale scheduler fails `doctor`.

### Changed

- **Captures notify instead of opening Explorer.** Finishing a uoink (and
  closing a session) now shows a branded toast with the title and destination
  folder instead of popping a File Explorer window per capture — batch grabs
  no longer bury the desktop in open folders. Opening the folder stays one
  click away via the tray menu, the Recent list, and the dashboard.

- **Entity extraction is now opt-in (D-17).** The background entity
  extraction call gets a named `entity_extraction_enabled` setting, default
  off, beside Comment Intelligence and Hook Type. A saved Anthropic key alone
  no longer starts it; turn it on under Settings → Entity extraction.
  Existing installs start with it off.

### Security

- **Recall hook hardening (SEC-02).** `scripts/recall_hook.py` now wraps
  library text in an explicit untrusted-data boundary with a
  data-not-instructions preface, strips control characters, neutralises
  fence-breaking markup, bounds its output, opens the index read-only with a
  1 s timeout under a 1.5 s wall-clock budget, de-duplicates hits per
  session, honours `UOINK_RECALL_DISABLED=1`, and never prints file paths.


Podcast subscriptions can now keep themselves current and publish selected
episodes into the local corpus. The helper also gained controls for keeping
background work quiet without losing its history.

### Added

- **Podcast episodes can enter the shared corpus.** After an on-demand local
  transcription completes, `episode_to_corpus` writes deterministic Markdown
  and a sidecar, indexes the transcript for search, adds source-aware timestamp
  citations, and links the episode to its stable `episode_<hash>` corpus ID.
- **Podcast transcription now runs as durable background work.** One local
  worker processes jobs sequentially at below-normal priority on Windows;
  `get_job_status` reports progress, and interrupted jobs queue again when the
  helper restarts. Model downloads still require explicit consent.
- **Podcast feeds update automatically.** A lightweight scheduler checks due
  RSS and Atom subscriptions for new episode metadata. Audio stays off by
  default; each feed has a separate Auto-ingest switch for downloading,
  transcribing, and publishing one new episode at a time.
- **Desktop notifications can be silenced.** A Local app setting disables
  balloons without discarding the event from Activity. Uoink also suppresses
  notifications while a foreground window covers its monitor, including
  borderless and exclusive-fullscreen apps.

### Changed

- **The stdio MCP surface now has 23 tools.** Podcast feed, episode, WhisperX,
  transcription-job, and corpus-publishing operations join the curated stdio
  surface. The full HTTP/OpenAPI registry now has 65 tools.
- **Citations are source-aware.** Podcast citations use the retained episode
  page URL with `#t=<seconds>` instead of inventing YouTube watch URLs. Legacy
  YouTube citation fields remain available for compatibility.
- **Podcast state survives helper restarts.** Feed polling, downloads,
  transcription progress, and corpus links are committed as state changes
  happen. Interrupted transcription jobs return to the queue, and completed
  transcripts are reused instead of running again.
- **Background captures stay in the background.** Successful unattended work
  remains available from the dashboard and tray menu instead of opening File
  Explorer.

### Fixed

- **Interrupted podcast publishing can be repaired without retranscription.**
  Startup recovery finishes pending corpus publication, `--doctor` reports
  incomplete episode links, and `--reconcile-podcast-corpus` repairs them
  through the deterministic bridge.

## [3.7.0] - 2026-07-24

A hardening and polish release. The Library and Sources surfaces got quieter and
easier to scan, video extraction picked up current site fixes, and a focused
security pass tightened every place Uoink accepts a URL or hands one to another
product in the suite.

### Changed

- **Refreshed video extraction.** The bundled yt-dlp moved from 2026.03.17 to 2026.07.04, picking up current Instagram and YouTube extractor fixes.
- **Quieter Library health.** Healthy cards no longer carry five status dots. A card now shows a labeled "Still working" or "Needs attention" exception only when extraction has unfinished or missing sections.
- **Capture-ready Sources first.** The Sources page now leads with source types Uoink can save today. Planned integrations stay available as a collapsed reference list instead of receiving equal card weight.
- **One clear detail action.** A saved uoink now keeps "Write from this" primary and moves folder, transcript, retry, transcription, and evidence controls into a More actions menu.
- **Reading stays primary on Library cards.** "Write from this" remains available as a compact secondary action instead of filling the card width.
- **A shorter Library filter row.** Search, source, author, topic, and sort stay visible. Video-analysis and date controls now sit behind Filters, and every applied filter appears as a removable chip.
- **The stdio MCP surface is exactly 14 canonical tools.** The six deprecated
  `yoink_*` aliases reached the removal point announced for Uoink v3 and are
  no longer listed or accepted. Clients must use the corresponding `uoink_*`
  names.

### Fixed

- **OpenAPI calls now enforce their published input schemas.** Missing required
  fields, unknown fields, wrong types, and out-of-range values return HTTP 400
  before a tool runs. Human-readable errors now say "uoink"; the legacy
  response keys `yoinks` and `yoinked_at` remain unchanged for compatibility.
- **Engagement from Writer and Zing now ages correctly.** Their RFC 3339 UTC
  timestamps follow the same 30-day half-life as Uoink's native engagement
  events instead of remaining at full weight forever.
- **Cross-product source links now enforce the suite contract.** Corpus and
  kept-media responses reject file URLs, filesystem paths, and non-HTTP
  schemes instead of passing them to Writer or Zing.
- **Capture URLs are checked against their real authority.** Generic page,
  article, and podcast-feed captures now reject malformed or ambiguous URL
  authorities instead of trusting the string they were handed, closing a class
  of requests that could point a capture somewhere other than where it looked.
- **Peer UI paths must be same-origin.** Writer UI paths offered by a peer are
  rejected when they cross origin, so a misconfigured or hostile peer cannot
  steer Uoink's UI at another host.
- **MCP slug handling no longer accepts traversal.** Corpus slugs that try to
  escape their directory are refused at the boundary.
- **The health surface stops over-sharing.** Public health output and the docs
  that describe it now agree, and the response no longer discloses more about
  the local environment than the endpoint is meant to expose.
- **MCP clients can see what they're talking to.** The stdio server now reports
  the Uoink version in its `initialize` response.
- **Setup points at the published installer.** The extension's setup page
  resolves the installer version that actually exists publicly, separated from
  the in-repo source version, so it can never link at a draft or missing asset.

### Documentation

- **macOS status is stated honestly.** The fictional macOS install guide and
  the imaginary macOS security posture are gone. `mac-install.md` now records
  the real status: there is no working macOS build or `.dmg`, and
  `MAC-BUILD-PLAN.md` records the verified gaps and remaining work.

## [3.6.0] - 2026-07-08

Three new kinds of things you can save, all first-class uoinks in the same corpus: your own notes, short videos (TikTok / Reels / Shorts), and images. The first steps of the context-layer vision, so more of what you want to remember lives in one place your AI can read.

### Added

- **Jot a note.** A new "Jot a note" compose box on the Sources tab (title optional, markdown body, Ctrl/Cmd+Enter to save) writes a note straight into your corpus as a first-class uoink: source type "note", author "You", with a classified topic. It shows up in your Library right away and filters by platform / source type = Note, like anything else. Notes are queryable by your AI over MCP and by you via search, with no special-casing. Behind it: `POST /notes` (token-gated) and a standalone `notes.py` module, persisting under your output root at `Notes/<slug>/`. First step of the context-layer vision (musings you write to yourself).
- **Save short videos from TikTok, Instagram Reels, and YouTube Shorts.** Paste a TikTok (including `vm.`/`vt.` short links), an Instagram Reel, or a YouTube Short, or use the extension, and it captures as a first-class uoink: source type "short video" on platform TikTok / Instagram / YouTube, the creator as author, video plus thumbnail plus caption and transcript when available, with a classified topic. It filters by platform and source type like everything else, and when a platform blocks the fetch, nothing half-saves. Reuses the same yt-dlp pipeline as YouTube. Second step of the context-layer vision.
- **Save an image.** A new "Save an image" surface on the Sources tab lets you drop, paste, or pick a meme, screenshot, or diagram. It lands in your corpus as a first-class uoink: source type "image", author "You", with a classified topic and a real preview on its Library card. It filters by platform / source type = Image and is searchable by its caption, filename, and source. Your AI reads the image itself when you ask about it: `get_uoink_corpus` hands a vision-capable MCP client the image path and a `/file` URL. Everything stays local, so there is no cloud vision and no cloud OCR (text-inside-image OCR is deferred until a local path ships). Behind it: `POST /images` (token-gated, raw bytes) and a standalone `images.py` module, persisting under your output root at `Images/<slug>/`. Third step of the context-layer vision.

## [3.5.0] - 2026-07-08

A categorization overhaul: X Articles capture from every entry point, and the whole Library is now source-first. The data model was YouTube-shaped, so every non-YouTube capture showed its hostname (x.com, reddit.com) as the "who" and there was no way to filter by platform, source type, or author.

### Added

- **Filter your Library by platform, source type, and author.** The filter row now leads with Platform (YouTube / X / Reddit / Web), Source type (video / post / article / thread / page), and Author, then Topic. The old "channel" picker that listed `x.com` and `reddit.com` next to real creators is gone. The video-only filters (hook, format, performance, length) only show up when you're looking at YouTube, so the row stays clean for everything else.
- **Every uoink shows where it came from.** Each card carries its platform, source type, and the real author (an X post reads "X · post · Boardy (@boardyai)", not "x.com"). A Reddit thread shows "r/<subreddit>"; a YouTube video shows the channel.
- **New captures from X, Reddit, and the web get readable folders** (`X\boardyai-<id>`, `Reddit\r-python-<id>`) instead of opaque hashes, matching how YouTube captures already land on disk.

### Changed

- **The real author is now stored and searchable for every source.** New `platform` and `author` columns on the yoinks table (migration 0020, additive and idempotent) hold the source network and the real "who". A one-time backfill fills them for existing captures from their sidecars and corrects the old hostname values (`x.com` becomes "Boardy (@boardyai)"), also runnable as `python server.py --backfill-authors`. Topics are now classified for X, Reddit, and web captures too, not only videos.

### Fixed

- **Every way you reach an X Article now captures it, instead of some paths saving "Uoink this page."** The right-click menu used to be a static "Uoink this page (article)" that skipped detection and hit the login-walled page fetch; it now detects an X Article, reads it from your logged-in page, and its label reads "Uoink this article" on an article tab. The popup now recognises an article even when you got there via its announcing post, a t.co link, or a still-loading page (it checks the page itself, not just the address bar), so an actual article never quietly falls back to "Uoink this page." Article detection is now a single shared definition, so the label and the capture can't disagree.
- **A blocked X Article capture tells you what happened and what to do, and stays put.** When X blocks a logged-out link fetch, Uoink now shows a persistent, plain message ("X blocks logged-out link fetches; open the article and click Uoink this article on the page") in the popup and as a sticky notification, instead of a toast that vanishes or a generic "Uoink failed." It never saves an empty or junk uoink. A stale-token error on the page path now refreshes the token and retries so it doesn't dead-end.

## [3.4.1] - 2026-07-07

Two UX fixes from using v3.4.0 on a real install.

### Fixed

- **The extension popup's primary action is always reachable.** The popup content used to scroll as one long page inside Chrome's ~600px cap, so with More options open (or a busy Recent/last-uoink state) the "Uoink this ..." button scrolled off the top and every action needed the awkward popup arrow-scroll. The popup now has a pinned header and a single clean scroll region, with the primary "Uoink this ..." button pinned in view; the secondary panels scroll beneath it.
- **Thumbnails in the Generate flow are legible.** The source picker's video thumbnails were a cramped 58px, and text sources (X posts, articles) showed a dead grey square. Source thumbnails are now larger and clearer, text sources get an honest "no preview" tile, and the writing screenshot picker uses larger, better-framed tiles so you can actually recognise what you're picking.

## [3.4.0] - 2026-07-07

Real X Article capture, plus three fixes from using v3.3.2 on a real install.

### Added

- **Capture X (Twitter) Articles.** Open a long-form X Article and click the extension's **Uoink this article** button: the content script reads the rendered Article from your logged-in page and saves it as a proper uoink (`source_type: x_article`) under your output folder, sidestepping X's login wall the same way the Reddit capture does. A pasted Article link still works as a best-effort web-page fetch and reports honestly when X login-walls the logged-out request.

### Fixed

- **X Articles no longer save junk, and now capture for real.** Pasting an X *Article* link (X's long-form format, `x.com/<handle>/article/...`) used to quietly save X's "JavaScript is not available" login wall as an empty, untitled uoink. Uoink now recognises an X Article, captures it properly via the extension's in-page button, and for a pasted link says plainly when X login-walls the fetch rather than pretending it captured something.
- **Clearer Activity copy when an X link has no video.** An X post with no downloadable video no longer shows a confusing failed "download". Activity now says X returned no capturable video and points you at capturing the post or thread as text (and a long-form Article at the extension's article button).
- **Every button on the uoink screen is reachable.** The action buttons (Open folder, transcript, Re-capture, Re-transcribe, Evidence, Write from this) used to crowd into the top-right corner and get cut off on a scaled-up display. They now sit in a full-width row that wraps cleanly, so all of them are reachable at the standard window size and smaller.

## [3.3.2] - 2026-07-07

Tool fixes from testing v3.3.1 on a real install.

### Fixed

- **Captures now save where you told them to.** X, Reddit, and article captures were writing to the app's own folder instead of your configured output folder, so they landed apart from the rest of your library. All capture paths now use your output folder, matching YouTube.
- **The extension popup tells the truth about X.** It now says it captures the post text and the author's thread (plus the video if there is one), matching what the feature actually does.
- **The popup shows the real version** instead of a stale "v2.1" label.
- Developer setup: the site's config snippet now emits the working MCP command (it previously pointed at a file that doesn't exist), the tool count reads a consistent 64 (14 over stdio) everywhere, and the published MCP card reports the current version.

## [3.3.1] - 2026-07-07

A cleanup pass from a full review of the 3.3.0 work.

### Fixed

- **Auto-uoink no longer skips videos it should keep.** The taste scan used to move the shared "already seen" marker past every video it looked at, including the ones it declined. That quietly did two bad things: it burned your current backlog if you scanned before Uoink had learned your taste, and it made the plain "capture everything" watch skip videos it was supposed to grab. The scan now only advances that marker past videos it actually captured.
- **The dashboard's paste box tells the truth about X.** It now captures X post text and threads (the same path the extension uses) instead of claiming text "isn't supported yet."
- The one-click MCP bundle now stamps the real release version at build time, and CI checks it alongside the other version surfaces.
- Playlist watch commits its progress durably; an X post with a video says so when the queue is full instead of hiding it; the discovery digest no longer lists the same item twice.

## [3.3.0] - 2026-07-07

Capture the whole web, and let your corpus surface what's worth writing about. X is no longer video-only.

### Added

- **Uoink an X post's words, not just its video.** "Uoink this post" now captures the tweet's text and the author's own earlier thread, and queues the video too when the post has one. A text-only post finally saves instead of dead-ending. Uses X's public syndication endpoint (no login, no paid API), so it's the same source path the video capture already used.
- **Taste-aware auto-uoink (opt-in, off by default).** Turn it on and Uoink scores new videos from the playlists you already monitor against your local taste, then captures the strong matches for you, clearly labelled. No crawler, no accounts, no AI spend. It only watches sources you already track, and every auto-saved item is an ordinary uoink you can delete.
- **Discovery digest.** A calm "worth your attention" view that blends resurfaced corpus items with fresh taste-matched captures, each one click from a draft. Private, local, yours.
- **One-click MCP bundle.** A `.mcpb` package so you can add Uoink to Claude Desktop without hand-editing config.

### Changed

- The X text/thread capture that shipped dark is now on by default (`x_text_capture_enabled`). One button does it all; the separate "Save post text + thread" button is gone. Turn the setting off and X posts fall back to video-only capture as before.

### Fixed

- When X rate-limits or walls a post, capture says so plainly (deleted, protected, rate-limited, or blocked) and saves nothing, instead of leaving a broken uoink.

## [3.2.8] - 2026-07-06

Capture from anywhere, and a reason to come back.

### Added

- **Uoink any source from the popup.** The extension popup now reads whatever tab you're on and offers one button that fits it: "Uoink this video" on YouTube, "this thread" on Reddit, "this post" on X, "this podcast" on a feed page, "this page" on an article, "this playlist" on a YouTube playlist. No more "open a YouTube tab" when you're somewhere else.
- **Paste a URL to uoink.** A universal capture box in the dashboard: drop any link, it detects the source and captures it. Unsupported links say so plainly.
- **Corpus Digest.** The For You surface now turns idle, high-value uoinks into action. Each resurfaced item has a "Write from this" button that opens Generate with the source already picked, so a video you saved weeks ago is one click from a draft.
- **Resume where you left off.** A card at the top of the app on launch: continue your last draft, or write from your last saved source.

### Changed

- X video capture works from the popup on its own, no longer tied to the text-capture toggle.
- Blocked article captures now offer a one-click "Allow this site and retry."

### Fixed

- Screenshots and thumbnails render again after a moved corpus folder: the app serves files from wherever your output folder points, so the Library, the writing screenshot picker, and Open Folder all show real images.

## [3.2.7] - 2026-07-05

A hotfix for a broken 3.2.6 installer.

### Fixed

- Fixed a startup crash in 3.2.6 where the installer did not bundle the X-capture module, so the helper failed silently on launch. Added the desktop shortcut the installer promised.

## [3.2.6] - 2026-07-05

Two waves in one release. The first is a top-to-bottom UX overhaul: Generate, the source picker, the Library, and the install page all got rebuilt around what you're actually trying to do. The second is the brand-critical trust pass: the headline agentic path (stdio MCP) now works, your corpus is durable and portable, a moved output folder heals itself instead of silently breaking, and the disclosures and developer docs finally say the true thing.

### Added

- **Reddit capture.** The extension now grabs Reddit threads (old and new layouts) the same way it grabs YouTube and X. The helper maps `reddit.com` to a real platform, and capture buttons show up on comment pages.
- **X text and thread capture.** The extension can pull X posts and threads behind a flag, so a source doesn't have to be a video to become a uoink.
- **In-app hooks explainer.** A short, honest walkthrough of what hooks are and which ones fire, reconciled against the actual hook taxonomy instead of a marketing list.
- **Topics overview.** A topics summary sits above the Library grid so you can see what your corpus is made of before you dig in.
- **Write from this.** Every Library card and Uoink detail view now has a direct "Write from this" call to action, so you go from a source to a draft in 1 click.
- **Get the extension, in app.** The dashboard's Sources and empty Library states now include a path to install the browser extension, instead of assuming you already had it.
- **stdio MCP that actually runs.** The agentic path had never worked on a real install: the bundled Python couldn't import `server`, so Claude Desktop logged 22 crashes and 0 successes. `uoink_mcp.py` now pins its own directory onto the path before importing, `--doctor` gains an `mcp_stdio` check that walks a real handshake, and CI runs it so it can't regress.
- **Corpus export and import.** New `--export-corpus` / `--import-corpus` (and `/corpus/export` + `/corpus/import`) back up and restore the SQLite-only tables with a conservative merge. `--rebuild-index` rebuilds from on-disk sidecars and restores the newest export, so a dead index no longer comes back empty.
- **Stale-path heal.** `--heal-paths` and a boot pass relink corpus rows that point at a moved output folder, matching by path tail and only ever relinking files it actually finds.
- **Third-party notices.** `THIRD-PARTY-NOTICES.md` is generated from the real shipped bundle at build time, and a new Disclaimer and Terms of Use section spells out that Uoink is for personal research and that you're responsible for each platform's terms.

### Changed

- **Generate, rebuilt.** One screen with a single Advanced disclosure instead of a wall of fields. The common path is short; the power options are there when you open for them.
- **Source picker, rebuilt.** Picking what you write from is now a real picker with corpus counts, not a raw input you have to guess at.
- **Install page, rebuilt.** The download button leads the hero, a SmartScreen note sits right under it, sideloading steps are laid out above the fold, and the dead release-zip link is gone. Chrome, Edge, and Brave instructions are unified.
- **Navigation hygiene.** Dead and duplicate nav entries are cleaned up so the sidebar and top nav point only at things that exist.
- **License compliance.** Transcript reliability is rebuilt on faster-whisper (MIT), dropping whisper-timestamped (AGPL) and dtw-python (GPL). ffmpeg is now BtbN's win64-LGPL build instead of the GPL essentials build, so the whole bundle is MIT-clean.
- **Honest health.** `/health`, `/diagnose`, and `--doctor` now surface path-integrity failures instead of reporting green while every content action fails.
- **Honest disclosures.** The dashboard's update check now states plainly that "Check now" queries `api.github.com` and sends no telemetry, and the website's privacy and terms pages distinguish basic site analytics from the local app's zero-telemetry status.
- **Accurate developer docs.** The docs drop the fake `uoink_mcp.exe` / "14 tools" claims, list all 64 tools, and give a working stdio config plus the HTTP transport details (`http://localhost:5179/mcp/v1`, `X-Uoink-Token`, token at `%LOCALAPPDATA%\Uoink\token.txt`).
- **First-run polish.** The installer shows the migration note before Ready instead of after Install, and the splash is brand-correct with offline-safe fonts.

### Fixed

- **DNS-rebinding hardening.** A Host-header allowlist is now the first check on every request, so a rebinding attacker's Host is rejected before the token or body is ever read. The bound port is validated too, and `/token` can pin the extension ID once the store listing is live.
- **Durability.** Four writes that never committed (engagement logging, facets, tags, and taste anchors) now commit for real, proven by independent readers that only see committed data, the way a process would after a crash.
- **Stale output folder.** Moving your output folder used to leave every row pointing at a dead root while health stayed green. On one real index that was 31 of 31 dead; the heal pass relinked all 31.

## [3.2.5] - 2026-07-04

This one's about trust. Every surface that used to fake it (silent saves, phantom retries, "0 uoinks" on a failed request) now does the real thing or says plainly that it can't.

### Added

- **Real draft saving.** New `POST /writing/draft` and `GET /writing/draft/<id>` endpoints (migration 0018). Writing Save now stores your draft and a reload gets it back. Before this, Save quietly did nothing.
- **Captions-only retry for long videos.** When a long source keeps failing, "Retry, captions only" runs a lite pass: transcript kept, screenshots capped at roughly 1 per 5 minutes, comments skipped.
- **Smart Generate inputs.** Topic and channel pickers with corpus counts, hook chips, target-length presets with units, CTA and style-anchor pickers. They pull from your actual corpus instead of asking for raw values.
- **`/resurface` and `/taste/anchors` routes.** The dashboard's For You tab and the extension popup/setup called endpoints the helper never served (silent 404 on every load). The helper now serves `GET /resurface`, `/resurface/today`, and `/taste/anchors`.
- **Source-first recovery actions.** Detail and Evidence expose Open folder, Open transcript file, Re-capture, Re-transcribe, and Run claim scan where they help, so dead-end empty states have a way out.
- **Newsletter output mode**, and BYO thread mode now prompts as an actual thread instead of a single tweet.

### Changed

- **Library overhaul.** Fits inside the shipped 1280x800 window with per-tab scroll. No matches, empty corpus, and "Library temporarily unavailable" render as 3 distinct states (a request failure never shows "0 uoinks"). Filters populate from corpus-wide facets, impossible date ranges are rejected, and enum labels read like words (`screen_recording` shows as "Screen recording").
- **Copy overhaul, dashboard + extension.** Contractions across ~45 toasts, machine-voiced errors rewritten plain, jargon tucked behind advanced disclosures, and 50 mojibake strings in the extension popup (double-encoded dashes, dots, check marks) repaired.
- **Accessibility pass.** Keyboard activation on card controls, modal focus traps with Esc to close, real labels on placeholder-only inputs, labeled sidebar count badges, source-card semantics.
- **Stop Uoink asks first.** Stopping the helper now takes a confirmation and shows explicit stopped-state copy. The one-click kill is gone.
- **Settings polish.** Output folder picker instead of a raw path box, topic delete with undo, plain-language model and key status.
- **Chrome Web Store listing rebranded.** Listing copy and promo tiles redone for Uoink's multi-source framing.

### Fixed

- **Picker attribution.** A no-match source search clears the stale hidden pick and disables Generate until you pick for real, so output can't get attributed to the wrong source.
- **Manual drafts count.** Typing or pasting a draft into Generate enables Save and Copy, matching what the placeholder invites you to do.
- **Honest retry exhaustion.** Jobs that burn their last retry say they gave up instead of showing "Retrying..." forever, and the retry worker stops logging a phantom "retry at ..." after the final attempt.
- **Activity dedupe.** Failed single-video jobs coalesce by source URL, so one failure doesn't render as 2 rows with competing states.
- **Workspace validation.** Generate no longer silently POSTs a workspace right after source pick; blank forms are rejected before anything is written.
- **Draft endpoints return 404** for ids beyond SQLite's rowid range (they used to crash with a 500).
- **Facets with zero tagged sources** render a labeled empty state instead of an "all"-only dropdown that looks broken.
- **No-op controls removed.** Blank-draft Copy is disabled, the style-anchor `Keep` dead button is gone, and the fake window chrome (inert traffic-light dots) is off the dashboard.

## [2.1.1] - 2026-05-26

### Added

- **Helper-served `/dashboard` endpoint** (Codex PR <TBD>) — serving a local web interface with connection health status pills and a list of recent uoinks.
- **System tray icon via `pystray`** (CC PR <TBD>) — provides ambient status in the system tray with context menu options to Open Dashboard, Open Uoink Folder, view Recent Uoinks, and Stop Helper.
- **Branded installer bitmaps & startup toast** (CC PR <TBD>) — adds `WizardImageFile` and `WizardSmallImageFile` assets to Inno Setup, and triggers a "Uoink is running ✓" notification balloon on first launch.
- **Brand v3.1 contrast rules doc** (`BRAND-CONTRAST-RULES.md`) — introduces `--rust-bright #F97316` as a canonical token for standard text on dark grounds where `--rust` fails WCAG AA.

### Fixed

- **Orphan Yoink autostart Registry key** (CC PR <TBD>) — sweeps the legacy `Yoink` autostart value in `HKCU\...\Run` under `_is_installed_layout` guards.
- **Stale branding & broken Windows CTA** (AG PR #3) — re-applies direct Windows CTA installer link and renames remaining user-visible "Yoink" setup references in `extension/setup.js` and `extension/setup.html`.

## [2.1.0] - 2026-XX-XX <!-- TODO: fill on tag -->

### The rename

Yoink is Uoink. The magnet logo was always a U — the name finally matches it.
New home: uoink.video. This release is backward-compatible: existing v2.0
installs migrate themselves on first launch, and old MCP tool names keep working.

### Added

- **macOS packaging remains planned, not shipped.** Sprint 19.5 Stage 2 added
  scaffolding only; no `.dmg` pipeline or macOS artifact shipped in this
  release.
- **Automatic install migration.** On first launch the helper copies
  `%LOCALAPPDATA%\Yoink\` → `\Uoink\`, migrates the autostart entry, moves the
  Anthropic key in Credential Manager, and leaves a `MIGRATED_TO_UOINK.txt`
  breadcrumb. The old folder is kept for a 7-day grace period, then removed.
- **One-time post-migration notification** confirming the rename and where your
  files went.

### Changed

- **Renamed Yoink → Uoink across the product:** brand strings, install path
  (`%LOCALAPPDATA%\Yoink\` → `\Uoink\`), Start Menu entries, autostart key,
  keyring service name, installer (`Uoink-Setup-2.1.0.exe`), and assets.
- **MCP tools renamed** (`yoink_video` → `uoink_video`, `list_recent_yoinks` →
  `list_recent_uoinks`, `search_yoinks` → `search_uoinks`, `get_yoink_corpus` →
  `get_uoink_corpus`, `get_yoink_health` → `get_uoink_health`, `yoink_playlist` →
  `uoink_playlist`). The 6 brand-neutral tools are unchanged.
- **Domain + support:** `ryanbiddy.com/yoink` → `uoink.video`; support email →
  `hi@uoink.video`.

### Deprecated

- The `yoink_*` MCP tool names. They alias to `uoink_*` and emit a
  `DeprecationWarning` to stderr. They work through v2.5 and are removed in v3.

### Migration notes

- Nothing is lost. The Desktop corpus (`Desktop\Yoink\`) migrates via a separate,
  opt-in prompt because external tools may link to those paths.
- If the keyring migration fails, re-enter your Anthropic key on the setup page;
  `/diagnose` will flag it.

## [2.0.0] - 2026-05-20

The "YouTube layer for any AI agent" release. Three adoption funnels: Chrome extension for creators, MCP server for developers and agents, and the Yoink Operator Skill for clients that support portable skills or system prompts.

### Added

- **macOS Stage 1 portability prep only.** Helper code gained cross-platform
  path resolution, but Stage 2 remained planned; no `.dmg` pipeline or macOS
  artifact shipped.
- **/diagnose adds `platform` field** — UIs can render platform-appropriate hints and status checks.
- **Platform-aware extension setup page** — install instructions dynamically adjust based on `chrome.runtime.getPlatformInfo` to show Windows- or macOS-specific commands and files.
- **Entity Extraction disclosures (store listing + README).** Added clear disclosures detailing opt-in Entity Extraction calling the Anthropic API via user-provided API key stored securely in Credential Manager. Touched `docs/store-listing.md` and `README.md`.

- **Rate-limit queue + retry (C4).** YouTube rate limits no longer cause terminal failures. Single-video yoinks queue automatically in a SQLite queue and retry with exponential backoff (60s, scaling up to a 15-minute cap, up to 3 attempts). A popup banner displays active queue counts and offers manual cancel or retry-now actions.
- **Queue management API.** Token-gated endpoints `/queue/status`, `/queue/cancel`, and `/queue/retry-now` power the queue UI.
- **Helper failure diagnosis (C3).** A new public `/diagnose` API endpoint plus a "Helper status" panel in `setup.html` that runs checks (Anthropic key, FFmpeg, yt-dlp, and output path) with context-specific recovery buttons for each failure mode.
- **`LOCALAPPDATA` output fallback.** The helper automatically falls back to writing outputs to `%LOCALAPPDATA%\Yoink\output` if `DESKTOP_ROOT` is read-only or unwritable.
- **`pending_yoinks` schema (migration 0005).** Adds a new table in `index.db` to track rate-limited yoinks, attempts, and errors.

- **MCP server** with 32 tools. The current curated surface includes the original video/library tools plus clip search, evidence cards, library search, activity, briefs, cited-range export, podcast feed, episode, local transcription, and corpus-publishing operations. Stdio transport is officially tested with Claude Desktop and Cursor. Local HTTP JSON-RPC transport is available and marked experimental.
- **Library Index (SQLite FTS5).** `%LOCALAPPDATA%\Yoink\index.db` replaces scan-based search/recent/get-taxonomy code paths where indexed consumers need fast library access. First boot backfills existing corpora; subsequent yoinks update incrementally.
- **Migration framework.** `schema_version` table plus numbered `migrations/NNNN_*.sql` scripts for future schema changes.
- **Yoink Memory page.** New corpus gallery at `chrome-extension://<id>/yoink-memory.html`, opened from the popup's "View all yoinks" link. Filters by search text, channel, topic, Hook Type, and date range, with pagination at 50 results/page.
- **Soft delete with 30-day trash.** Deleting from Yoink Memory marks `yoinks.deleted_at`, moves the folder to `_yoink-trash/`, hides it from normal reads, and keeps it restorable until the scheduled hard purge.
- **Memory HTTP endpoints.** New token-gated `/memory/search`, `/memory/delete`, and `/memory/restore` routes power the Memory page. Sprint 18 adds no MCP tools; the MCP tool count stays at 13.
- **Memory schema migration.** Migration 0004 adds `yoinks.deleted_at` plus `idx_yoinks_deleted_at` to support Memory-page soft delete and trash purge lookups.
- **Citation map.** Pre-computed at extraction/index time; new MCP tool `get_citation_map(slug)` returns transcript and screenshot citations with YouTube deep links.
- **Health score.** Sidecar/index health snapshot for transcript, screenshots, comments, Hook Type, and Comment Intelligence; new MCP tool `get_yoink_health(slug)` returns the dict used by popup Recent health icons.
- **Entity extraction from transcripts.** Optional BYO-Anthropic-key worker extracts people, tools, products, topics, companies, and other named entities from new yoinks when AI features are enabled.
- **Entity graph tables.** Migration 0002 adds `entities` and `entity_mentions` tables to `index.db`, keyed by normalized entity name/type and linked back to `yoinks.video_id`.
- **MCP `find_mentions(entity, limit)` tool.** Agents can ask where a person/tool/product/topic/company appears across the local corpus; results include title, channel, timestamp, context, and YouTube deep link.
- **Yoink Operator Skill** - drop-in `SKILL.md` (agentskills.io open standard) covering identity, default chat, hook-autopsy tweet mode, and citation discipline. Distributed via Claude Code plugin, OpenClaw ClawHub, Hermes URL install, and copyable system prompt for everywhere else.
- **Playlist Mode.** Paste a YouTube playlist URL, yoink up to 10 videos per job. Async job system with live progress, cancellation, and partial-failure tolerance. Combined corpus (text-only) to clipboard; per-video corpora with screenshots on disk.
- **Comment Intelligence.** Optional Anthropic-powered analysis of comment threads. Three structured sections appended per video: top themes, mentioned products/tools, notable disagreements.
- **Hook Type classification.** Optional Anthropic-powered classification of each video's opening style across 9 categories: curiosity gap, question, contrarian, story open, promise/list, demo, authority, stakes, other.
- **Self-calibrating Hook Type classifier (A3).** User corrections are stored in `taxonomy_corrections`; future classifications inject similarity-matched past corrections as few-shot anchors. `classify_hook` now returns `confidence` (1-5) and `similar_corrections_used`.
- **Hook Type correction endpoint.** New token-gated `POST /taxonomy/correct` records user corrections and promotes the corrected category to canonical taxonomy.
- **Hook Type correction UI.** Popup adds a compact `wrong?` affordance with category dropdown; setup.html adds a "Hook Type calibration" list for recent corrections.
- **Smart Screenshot Picker.** Opt-in post-extraction grid for selecting which screenshots make the clipboard.
- **Setup page** (`setup.html`) with BYO Anthropic API key flow, feature toggles, and MCP config snippet generator for Claude Desktop, Cursor, and generic stdio clients.
- **Anthropic API key encryption.** Keys stored via Windows Credential Manager (`keyring` library), never plaintext. Migrates any plaintext anthropic_key from settings.json into Windows Credential Manager on first run.
- **Job persistence across helper restarts.** `/jobs` state survives helper restart via `%LOCALAPPDATA%\Yoink\index.db`. In-flight jobs are marked failed with `error="server restarted"`; users restart them manually.
- **Hook Type taxonomy capture.** Every successful classification upserts into the local `taxonomy` table in `index.db` (deduplicated by video ID) for v2.0 dataset queries via `GET /taxonomy` and the `get_taxonomy` MCP tool.
- **jobs.json / taxonomy.json migration.** Existing file-based persistence is imported into `index.db` on first boot and the old files are renamed with `.migrated` suffixes.
- **Lazy entity backfill policy.** Existing yoinks do not receive retroactive entity rows; re-yoink an older video to populate entities for it.
- **Entity graph scope guard.** Mention sentiment, temporal trends, co-occurrence, and cross-creator citation graph are deferred to Sprint 16.5+.
- **MCP tool count remains 13.** Sprint 17 modifies `classify_hook`; it does not add a new MCP tool.
- **Job recovery on popup reopen.** If you close the popup mid-playlist, reopening it resumes from the running job state via `GET /jobs`.
- **Polling resilience.** Helper-disconnect banner appears after 5 seconds of failed polls. After 30 seconds, the setup guide auto-opens in a new tab (rate-limited to once per 5 minutes across popup sessions). Recovery is automatic when the helper comes back.
- **Active-playlist pill.** When a playlist is running and the user switches to single-video mode, a persistent pill shows playlist progress. Click to return to the playlist view.
- **"Last yoink completed" affordance.** Popup boot surfaces recently completed yoinks (within 30 minutes) with an Open Folder button. Works for both single-video and playlist jobs.
- **`GET /jobs` API** with `?kind=playlist|single` filtering and `updated_at` desc sorting.
- **`/file` endpoint** for sandboxed thumbnail serving to the popup.
- **MCP `yoink_video` job logging.** Agent-triggered single-video yoinks now appear in `/jobs` and the recent-yoinks surface, matching the extension flow.
- **`docs/security.md`** rewritten to cover v2 reality: keyring, token-gated endpoints, `/file` sandbox, MCP HTTP, `index.db` persistence, and the v2 threat model.
- **`docs/v2-smoke-test.md`** - 108-checkpoint pre-launch smoke checklist.
- **Banner-link accessibility.** Disconnect-banner setup link announces "Opens setup guide in a new tab" to screen readers.

### Fixed

- **Windows installer packaging (CC).** Staged `index.py` and `migrations/*` in the Inno Setup script to support fresh database creation and migrations on clean installs. Touched `installer/yoink.iss` and `build.ps1`.
- **Migration atomicity (CC).** Wrapped database migration logic in a transaction block to ensure partial migration failures roll back cleanly. Touched `server.py`.
- **Memory page clickjacking protection (Codex).** Set `Content-Security-Policy: frame-ancestors 'none'` headers to prevent the Yoink Memory tab from being embedded in unauthorized frames. Touched `server.py` and `extension/manifest.json`.
- **Hook Type few-shot prompt injection (CC).** Sanitized corrected Hook Type category strings used in few-shot templates to prevent prompt injection. Touched `server.py`.
- **Privacy policy storage and Mac Keychain disclosures.** Disclosed local SQLite persistence (`index.db`), soft-delete folder retention (`_yoink-trash/`), and Python `keyring` storage on macOS. Touched `docs/privacy-policy.md` and `docs/store-listing.md`.
- **Memory page thumbnail blob URL leak (Codex).** Implemented LRU eviction for generated blob URLs to prevent browser memory leaks during extensive search/scroll sessions. Touched `extension/lib/ui.js` and `extension/yoink-memory.js`.
- **Delete confirm dialog rename (Codex).** Renamed "Delete" confirmation action to "Move to trash" in the delete confirmation dialog to align with the 30-day retention behavior. Touched `extension/yoink-memory.html`.
- **Version verification in build validation.** Fixed script `verify-launch-readiness.py` to correctly parse model version numbers. Touched `scripts/verify-launch-readiness.py`.
- **Popup queue rendering exception.** Fixed reference error in queue status rendering within the extension popup when queue state is empty. Touched `extension/popup.js`.
- **Index batch enrichment optimization.** Optimized `Index.enrich_yoinks(rows)` to fetch taxonomy and health status in batches rather than per-row queries. Touched `server.py`.
- **MCP index lookup path traversal guard.** Ensured `Index.get_by_slug` resolves paths safely and rejects parent directory references. Touched `server.py`.
- **Legacy index regeneration overhead.** Offloaded legacy `_all-yoinks-index.md` regeneration from the hot path to a background worker to prevent server blocking. Touched `server.py`.

### Changed

- **Consolidated extension helpers (Codex).** Unified duplicate storage and formatting helper functions across popup, setup, and memory scripts into `extension/lib/ui.js` to improve maintainability and ensure ESLint compliance. Touched `extension/lib/ui.js`, `extension/popup.js`, `extension/setup.js`, and `extension/yoink-memory.js`.
- **Changelog and backlog version alignment.** Updated roadmap and backlog items to consistently reference minor version `v2.1` instead of legacy `v1.1`. Touched `README.md` and `BACKLOG.md`.
- **Clipboard budget preview in popup (C1).** Shows a dynamic token and screenshot count preview ("N screenshots · ~Nk tokens") adjacent to the Send buttons to help users estimate context window consumption before pasting.
- **Popup progressive disclosure (C2).** Optimizes first-run UI by collapsing advanced settings and secondary panels under a "More options" expander. First-day users see a single clear URL input and Yoink CTA.
- **Confidence display in popup chips.** Hook chips now display the category alongside the model's confidence rating (e.g., "Contrarian · confidence 5/5") rather than just the category name.
- **POST `/extract` response.** Returns `queued: true` along with a `pending_id` and a `retry_after` timestamp when YouTube rate limits are hit instead of returning an application error.
- **`/health` response.** Adds `output_root_fallback: bool` indicating whether the helper has fallen back to writing in `%LOCALAPPDATA%`.
- **MCP tool count remains 13.** (Unchanged — Sprint 19 is HTTP and UI only).

- **Anthropic API key storage moved from plaintext `settings.json` to Windows Credential Manager.** Existing keys are migrated automatically on first v2.0 startup.
- **`get_yoink_corpus` MCP tool** now returns `video_id` and `video_url` alongside `corpus_md` and `folder` for downstream tool composition.
- **HTTP MCP transport reframed as experimental.** Stdio remains the officially tested and supported transport. Setup page and docs updated accordingly.
- **Single-video job records in `/jobs`** no longer persist the multimodal clipboard payload (`corpus_md_paste`), preventing job-table bloat. Full corpus remains available via `get_yoink_corpus` and the on-disk session folder. Legacy bloated records are stripped during migration.
- **Corpus and sidecar writes** now use atomic tmp-then-rename pattern (already used for settings, jobs, taxonomy), eliminating partial-file risk on crash.
- **JSON-RPC `notifications/initialized`** now returns 202 with no body, aligning with HTTP semantics for fire-and-forget notifications.
- **`build.ps1`** SHA256 hash constants are locked. Comments and build-installer.md narrative updated to reflect locked state.

### Security

- **`docs/security.md` rewritten** to accurately describe the v2 threat model. Includes keyring-backed key storage, complete token-gated endpoint inventory, `/file` sandbox semantics, and persistence file locations.
- Chrome Web Store extension ID pinning deferred until the published listing ID is stable (planned for v2.1).

### Documentation

- New: `docs/v2-api.md`, `docs/v2-mcp.md`, `docs/v2-comment-intelligence.md`, `docs/v2-hook-type.md`, `docs/v2-smoke-test.md`, `docs/v2-prelaunch-review.md`, `docs/setup-copy-revisions.md`, `docs/backlog-review-notes.md`, `CHANGELOG.md`.
- Updated: `README.md`, `docs/security.md`, `docs/build-installer.md`, `docs/store-listing.md`, `BACKLOG.md`.

## [1.0.0] — 2026-04-XX (originally shipped before v2 development cycle; baseline)

The first public release. Single-video extraction with creator-research-grade output, local-first, no accounts, fully open source.

### Added

- **One-click "Yoink" button** under every YouTube video.
- **Right-click context menu** to yoink any YouTube thumbnail without opening the video.
- **Full timestamped transcript** with chapter awareness.
- **Timestamped screenshots** throughout the video.
- **Top 50 comments** with author and like count.
- **Full video metadata** (views, likes, tags, description, upload date).
- **Thumbnail image** included in the corpus.
- **Channel context** — subscriber count + recent videos from the same channel.
- **Auto topic-classification** into folders on disk via `topics.json` keyword rules.
- **Built-in prompt library** (11 starter prompts: "Decode the hook," "Outline the structure," etc.).
- **Two destination buttons** — Send to Claude, Send to ChatGPT.
- **Windows installer** (Inno Setup, Python embeddable, ~120 MB) with auto-start on login and clean uninstall.
- **Multimodal clipboard format** — text + up to 12 base64-inlined screenshots, fits in Claude/ChatGPT in one paste.
- **Research sessions** for multi-video corpora (v1.0 manual-session flow; v2.0 introduces Playlist Mode).
- **Local helper server** on `127.0.0.1:5179` with token-based extension auth.
- **Master `_all-yoinks-index.md`** at the Desktop\Yoink root tracking every yoink.

### Compatibility and testing

- v1.0 was Windows-only. Mac installer is on the v1.1 roadmap.
- v1.0 shipped without telemetry; opt-in install-success telemetry is on the v1.1 roadmap.
