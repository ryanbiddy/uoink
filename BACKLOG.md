# Uoink backlog

Ideas that are open, ruled out or recently shipped. [CHANGELOG.md](./CHANGELOG.md) is the full record of what shipped and [ROADMAP.md](./ROADMAP.md) covers what comes next.

This file was last checked against the code on 2026-12-23, after 3.21.0. The older version sorted ideas into v2.1, v2.5, v3 and v4. Those labels are gone because the product passed them. An open idea has a reason and, where one was set, a trigger. No open idea has a date.

## Shipped

These were on the list and now exist. The version is the changelog entry that covers the item. A dash means no clear entry was found.

| Idea | Version | Where |
|---|---|---|
| Right-click a video link to save it | 1.0.0 | `rebuildContextMenus` in `extension/background.js` |
| Keyboard shortcut, now `Alt+U` (`Command+Shift+U` on a Mac) | - | `commands` in `extension/manifest.json` |
| System tray app on Windows | 2.1.1 | `uoink_tray.py` |
| Open the saved Markdown in the default editor | - | `/yoinks/<id>/open-markdown` in `server.py` |
| Custom output folder picker | 3.2.5 | Settings, `assets/dashboard/index.html` |
| Editable `topics.json`, stored outside the install folder | - | `TOPICS_PATH` and `_write_topics` in `server.py` |
| Save X posts, then X Articles | 3.3.0, 3.4.0 | `x_extractor.py`, `x_article_extractor.py` |
| Save TikTok and Instagram Reels | 3.6.0 | `uoink_url` in `uoink_mcp_tools.py` |
| Save podcast episodes with local transcription | 3.8.0 | `podcasts.py`, `whisper_runner.py` |
| Per-item data version, needed before any multi-video feature | - | `CURRENT_YOINK_SCHEMA` in `index.py` |
| Critique a draft against saved examples | - | `critique_against_corpus` in `workspaces.py` |
| Library charts of saves over time, shelves, sources and creators | - | Insights, `assets/dashboard/index.html` |
| Pin the extension IDs the helper trusts | - | `_allowed_extension_ids` in `server.py` |
| Semantic search beside keyword search | 3.11.0 | `local_embed.py`, `uoink_core/local_search.py` |
| Opt-in anonymous usage counts | 3.11.0 | `uoink_usage.py` |
| Obsidian plugin, not yet in Obsidian's directory | 3.12.1 | `integrations/obsidian` |
| Niche corpus from a playlist or list you supply | 3.13.0 | `list_imports.py` |
| Niche corpus an agent finds and Uoink saves | 3.14.0 | `research.py` |
| Headless Linux install | 3.14.0 | `scripts/linux/install.sh`, `docs/linux.md` |
| Update check and in-app installer download | 3.15.1 | `/update/check` in `server.py` |
| Transcription in 99 languages, with a choice of model | 3.18.0 | `asr_models.py` |
| Move several saves to a shelf at once | 3.18.0 | `moveSelectedSaves` in `assets/dashboard/index.html` |
| Compare videos within one channel | 3.21.0 | `uoink_core/channel_history.py` |
| Light and captions-only saves for agents and the CLI | 3.20.0, 3.21.0 | `uoink_core/capture_options.py` |

Fixed after 3.21.0 and not released yet:

- The 30-day trash purge also clears the item's hook taxonomy, last-opened time and extracted claims. Rows orphaned by earlier purges stay, because they look the same as entries imported from an old `taxonomy.json`.
- Saving a removed item again brings it back. Followed sources, playlist jobs and list imports still leave it removed.
- Finished queue rows go after 30 days. Failed rows stay for the retry button in Activity.
- Unticking a screenshot in the popup picker removes that screenshot from the copy, not a different one.

## Open

### Saving

**Full-range screenshot picker in the popup.** The popup's picker offers only the screenshots embedded in the clipboard copy, four by default (`refreshPicker` in `extension/popup.js`). The Writing screen can list every screenshot through `/yoinks/<id>/screenshots`, so the helper side exists.

**Per-video quality choice in the popup.** One control for how much a save keeps, to shorten the wait on quick lookups. The saving modes exist for agents and the CLI. The popup has no such control.

**Per-channel rate limits.** YouTube refusals tend to follow a burst from one channel. All YouTube requests now share one pace (`YoutubePacer` in `capture_queue.py`), which covers most of the need. Nothing tracks channels separately.

**More video sites.** Vimeo, Twitch VODs and conference talks are the preferred next steps. yt-dlp reads many sites, and the hard part is the quality of what gets saved. A generic "any video" mode risks diluting the product. *Trigger:* clear demand for a named site.

### Library

**Bulk delete, re-capture and export.** Selecting several saves works, but the only action is moving them to a shelf. *Trigger:* people managing dozens or hundreds of saves.

**Saved filter views.** Named views such as "Tech talks 2026" for filters people set again and again. *Trigger:* feedback that people keep re-entering the same filters.

**Favorite an item.** Keep reference saves at the top of `list_recent_uoinks` whatever their age. The pins that exist today mark a moment in a video or lock an item to a shelf.

**Hook taxonomy viewer and CSV export.** `/taxonomy` and `get_taxonomy` return the rows. There is no viewer, export button or retention control.

**Topic setup on first run.** Ask about interests during setup and write a personal `topics.json`. Learning from the first few saves may work better than asking up front. *Trigger:* several reports of bad shelves in the first week.

### Entities and citations

All of these build on `find_mentions` and entity extraction, which exist.

- **Link the same point across sources.** "This point also appears in video Y at 12:34."
- **Sentiment per mention.** Answers "how do creators talk about X?"
- **Trends and co-occurrence.** How often a name comes up over time and with what. *Trigger:* about 100 mentions in a typical library.
- **Correct a wrong entity.** Automatic grouping confuses "Claude" the model with "Claude" the person.
- **Who cites whom.** Creators referring to each other. It needs reliable creator identity first, which is a project of its own.

### Hooks and corrections

**A reason field for hook corrections.** The helper accepts `user_reason` and uses it as an example for the classifier. The popup always sends it empty. *Trigger:* enough corrections that the reasons would improve results.

**Corrections for other labels.** The same "wrong? pick the right one" step for topics, entity types or screenshot quality. Chapter labels gained one in 3.21.0. *Trigger:* people use the hook corrections and results improve.

**A shared hook dataset.** Patterns over time from everyone's classifications. Each library is private, so this needs an opt-in contribution design first.

### Analysis

**Channel patterns (Channel Decoder).** Hook frequencies, structure and topic clusters for one channel. Compare channels covers views, titles, thumbnails and opening lines, but not these.

**Thumbnail patterns.** What works in a channel's thumbnails. This needs a vision model. Compare channels already records thumbnail changes.

**Script structure parser.** Label the intro, setup, payoff and call to action across many scripts. The value grows with the number of labeled scripts.

**Trends within a niche.** This needs a time index. Hook type with upload date was the recommended start.

**How an idea spreads between creators (lineage).** Novel, hard to do well and in need of a lot of data.

**Creator style as a skill (creator clone).** Extract a creator's voice and structure into something an agent can imitate. It is ethically gray and needs careful positioning. *Trigger:* a deliberate decision, not a feature request.

### Connections

**Send to a Claude or ChatGPT Project.** Pick a Project, and Uoink opens it for you to drag the file in. When this was written, neither product had a public API for adding files, and Projects held too few files to mirror a library. Check both again before starting. This ranked ahead of more video sites because it closes a real gap in the workflow.

**Notion.** Each integration costs auth, a schema and upkeep, and MCP already covers many agents. *Trigger:* people outside those agents say pasting is not enough.

### Extension and setup

**Editable prompts.** The popup shows the starter prompts packaged in `extension/prompts.json`. A Chrome Web Store install cannot edit that file. An editor could keep personal prompts in `chrome.storage.local`.

**"What's new" after an extension update.** One line the first time the popup opens on a new version.

**Browser test matrix.** Chrome is tested. Edge, Brave, Opera GX, Vivaldi, Arc and Comet are not tested regularly. Comet needed fallbacks in v1.

### Support

**Copy diagnostic details.** One button that puts the version, platform, settings without secrets and recent errors on the clipboard. `uoink doctor` and `/diagnose` cover the checks. Nothing builds a report to paste into an issue.

**Crash report, opt-in.** Write a local file on an unhandled error and offer to email it. No server needed.

**Install success signal.** Whether setup finished. Usage counts come from a running helper that opted in, so they cannot show an install that never started.

**Windows installer matrix.** Test an upgrade, an uninstall followed by a reinstall, and a clean install of each release. CI builds the installer and tests cover library migrations. No recorded pass covers all three paths.

### Platforms

**Linux desktop package.** The headless install works from a checkout. There is no `.deb`, `.rpm` or AppImage, and no tray or dashboard window. *Trigger:* demand from Linux users.

**Silent updates on a Mac.** The app downloads and checks a new version, then opens the DMG for you to install. Sparkle or similar would finish the job. Homebrew users can upgrade with `brew`.

### Code

**Split `server.py`.** It was about 5,000 lines when this was written and is now about 31,900. It holds the HTTP routes, extraction, workers and queue. `uoink_core/` and modules such as `capture_queue.py` hold some of what moved out. The plan was separate extraction, worker, HTTP and storage modules, with the HTTP and MCP contracts unchanged. *Trigger:* user feedback showing which code paths cause the most trouble.

## Hosted ideas

Each of these gives up the local-only promise, so they wait for a decision to run a hosted service.

- **Accounts and payments.** *Trigger:* paid use reaches $5k a month.
- **Public HTTPS API.** Four to six weeks of work plus running costs. *Trigger:* that decision and three unsolicited requests from other products.
- **Leaderboard of the most-saved videos.** It could help people find Uoink and needs shared data.

## Ruled out

- **Mobile app with sync.** Four months of work for something people do by texting themselves a link. The phone inbox and the read-only paired phone cover part of it. *Reopen at:* 50 unsolicited requests.
- **Video editor.** A different product.
- **Automatic short clips.** Opus Clip and Submagic own this and have funding. Uoink can export cited ranges for a clip tool to use.
- **Live monitoring.** Most analysis happens afterward, and live capture adds running costs.
- **Choosing Claude or ChatGPT on the in-page button.** It slows the most-used path. The popup's "After a save" setting covers the choice. *Reopen at:* five unsolicited requests.
- **Mirroring shelves into Projects automatically.** Project limits are small, so content would be dropped without notice. Sending one item is the open idea above.
- **Localized interface.** Separate from transcribing other languages, which works. *Reopen at:* 100 installs by people who don't speak English, with clear demand.
- **Formal accessibility audit.** Eight to twelve hours of focused work. The 3.2.5 release added keyboard and label fixes, and `tests/e2e/a11y.spec.mjs` checks names and focus. *Reopen at:* the first accessibility report or contributed fix.

Closed as no longer needed:

- **Only one `MOCK_FORCE_RECOVERY_*` flag at a time.** `jobsList` in `extension/lib/mock-api.js` already returns the first one set, in a fixed order. The file is for development, and the Chrome Web Store package leaves it out.
- **A `yoink_` prefix for `chrome.storage` keys.** Only this extension can read its storage, so a prefix prevents no collision. Renaming keys now would need a migration.
