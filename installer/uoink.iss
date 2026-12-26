; Uoink -- Inno Setup script.
;
; Built by ../build.ps1, which stages all files under installer\staging\
; before invoking ISCC against this script. ISCC writes the final
; Uoink-Setup-<version>.exe into ../build/.
;
; Layout of the installed product (under {app} = %LOCALAPPDATA%\Uoink):
;   python\           Python 3.11 embeddable + Lib\site-packages\yt_dlp
;   bin\              ffmpeg.exe + ffprobe.exe + deno.exe (PATH-prepended by server.py)
;   server.py         The local helper server. pythonw.exe runs it (no console).
;   index.py          SQLite library-index module imported by server.py.
;   migrate_install.py  One-time Yoink->Uoink first-run install migration.
;   migrations\       NNNN_*.sql files applied by index._run_migrations at boot.
;   uoink_mcp.py      MCP stdio entry point for agent clients.
;   uoink_mcp_tools.py  Shared MCP tool registry.
;   yoink_mcp.py      Back-compat shim re-exporting uoink_mcp (removed in v3).
;   yt_extract.py     Helper module imported by server.py.
;   topics.json       Topic-folder routing rules.
;   skills\           Operator Skill + copyable system prompt.
;   assets\dashboard\ Helper-served local dashboard HTML.
;   models\whisper-bundled\<size>\  Pinned faster-whisper model (3.12+),
;                     read-only. Capture ASR and podcast jobs load it when no
;                     downloaded copy of the selected size exists.
;   models\embed-bundled\potion-base-8m\  Pinned static text-embedding model
;                     (3.18+), read-only. Shelf suggestions read it.
;   stop-server.bat  Stops the server via the PID file written at startup.
;   uoink.ico         Used for shortcuts and the uninstaller.

#define AppName       "Uoink"
; build.ps1 rewrites AppVersion from helper/_version.py before compiling.
#define AppVersion    "3.22.0"
#define AppPublisher  "ReplayRyan"
#define AppURL        "https://uoink.app"

[Setup]
; v2.1 rename: a NEW AppId is generated so the Uoink product installs as its
; own entry rather than upgrading the old Yoink AppId in place -- the first-run
; helper (migrate_install.py) migrates the user's data, and the old Yoink
; install is left for its 7-day grace cleanup. Keep this fixed from v2.1 on.
AppId={code:GetInstallAppId}
UsePreviousLanguage=no
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
VersionInfoVersion={#AppVersion}.0
DefaultDirName={localappdata}\Uoink
DefaultGroupName=Uoink
DisableProgramGroupPage=no
PrivilegesRequired=lowest
OutputDir=..\build
OutputBaseFilename=Uoink-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
; Logs of versions up to 3.22.0 delete whole folders and topics.json. The first update
; replaces such a log. From then on setup's own list says what uninstall removes.
UninstallLogMode=overwrite
; Modern Windows 11 look that follows the system light/dark setting. The canvas
; matches the uoink.app download page: cream #FFF4EC in light mode, the app
; icon's warm ink #15110D in dark mode. No bevel lines, no gray button band.
WizardStyle=modern dynamic windows11 hidebevels
; The stock Welcome page is the one decision screen (off by default in Inno 6).
DisableWelcomePage=no
WizardBackColor=#FFF4EC
WizardBackColorDynamicDark=#15110D
WizardImageBackColor=#FFF4EC
WizardImageBackColorDynamicDark=#15110D
WizardSmallImageBackColor=#FFF4EC
WizardSmallImageBackColorDynamicDark=#15110D
; The app icon on a transparent ground, regenerated each build by
; ../generate_bitmaps.py into installer/assets/ (PNG, four DPI scales). The
; large image is the Welcome/Finished icon, the small one sits in the header
; of the inner pages. Compile-time only (baked into Setup.exe).
WizardImageFile=staging\installer-assets\wizard-large-100.png,staging\installer-assets\wizard-large-125.png,staging\installer-assets\wizard-large-150.png,staging\installer-assets\wizard-large-200.png
WizardImageFileDynamicDark=staging\installer-assets\wizard-large-dark-100.png,staging\installer-assets\wizard-large-dark-125.png,staging\installer-assets\wizard-large-dark-150.png,staging\installer-assets\wizard-large-dark-200.png
WizardSmallImageFile=staging\installer-assets\wizard-small-100.png,staging\installer-assets\wizard-small-125.png,staging\installer-assets\wizard-small-150.png,staging\installer-assets\wizard-small-200.png
WizardSmallImageFileDynamicDark=staging\installer-assets\wizard-small-dark-100.png,staging\installer-assets\wizard-small-dark-125.png,staging\installer-assets\wizard-small-dark-150.png,staging\installer-assets\wizard-small-dark-200.png
SetupIconFile=staging\uoink.ico
UninstallDisplayIcon={app}\uoink.ico
UninstallDisplayName={code:GetUninstallDisplayName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Ordinary upgrades keep force-close. Isolated mode cannot disable Restart
; Manager by skipping wpPreparing (Inno never calls ShouldSkipPage for that
; page) or by leaving RegisterExtraCloseApplicationsResources empty (that
; callback only adds resources). Isolated setup must pass the documented
; /NOCLOSEAPPLICATIONS /NORESTARTAPPLICATIONS switches and must refuse
; /CLOSEAPPLICATIONS, /FORCECLOSEAPPLICATIONS and /RESTARTAPPLICATIONS.
CloseApplications=force
ChangesEnvironment=yes
#ifdef ReleaseSigning
SignTool=uoinkrelease
SignedUninstaller=yes
SignedUninstallerDir={#ReleaseSigningDir}
SignToolRetryCount=0
#endif

[Messages]
; Plain copy for the stock Inno screens. ASCII-safe punctuation only (no
; em-dashes) so the strings render identically regardless of the .iss code page.
SetupWindowTitle={#AppName} Setup
WelcomeLabel1=Install Uoink
WelcomeLabel2=Save videos, podcasts and posts to a library on your computer. Your AI searches it and cites the minute.
WizardSelectDir=Install folder
SelectDirDesc=Choose where Uoink lives on this PC.
SelectDirLabel3=Uoink installs for your account only, so it doesn't need admin rights.
WizardSelectTasks=Options
SelectTasksDesc=Shortcuts and agent access
SelectTasksLabel2=Pick what Uoink sets up for you.
WizardReady=Ready to install
ReadyLabel1=Ready to install Uoink in:
ReadyLabel2a=Click Install to continue.
ReadyLabel2b=Click Install to continue.
WizardInstalling=Installing Uoink
InstallingLabel=This only takes a minute.
StatusExtractFiles=Copying Uoink files...
ClickFinish=
FinishedHeadingLabel=Uoink is installed
FinishedLabelNoIcons=Uoink opens next. Paste a YouTube link there to save your first video. You can add the browser button after that.
FinishedLabel=Uoink opens next. Paste a YouTube link there to save your first video. You can add the browser button after that.

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
; Optional desktop shortcut (checked by default). The matching [Icons] entry
; below is gated on this task so users who uncheck it get no desktop icon.
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"
Name: "agentpath"; Description: "Add the uoink command to PATH for AI agents"; GroupDescription: "Agent access:"; Check: not IsolatedInstall

[Files]
; These two come first. The archive is solid: setup unpacks all that is before a file
; to get it, which took half a minute each time when they were last.
; v2.2.0 upgrade-prep PowerShell. Flags: dontcopy keeps it out of {app} --
; ExtractTemporaryFile() drops it into {tmp} during PrepareToInstall, runs
; it once, and the wizard's normal {tmp} cleanup deletes it after.
Source: "staging\upgrade_prep.ps1"; Flags: dontcopy
; Every file here with its size, written by write_payload.py.
Source: "staging\payload.txt"; Flags: dontcopy

; ProgramDir is {app} for a first install. An update copies to {app}\.new-version
; and SwapInNewVersion moves the finished copy into place (see [Code]).
; Attribution index and exact supplemental notices (staged with hash checks).
Source: "staging\THIRD-PARTY-NOTICES.md"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\third-party-notices\README.md"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\EmbeddingGemma-NOTICE.md"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\Gemma-Terms-of-Use.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\Gemma-Prohibited-Use-Policy.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\antlr4-python3-runtime-4.9.3-LICENSE.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\proxy-tools-0.1.0-UPSTREAM-LICENSE.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\deno-2.9.8-MIT-LICENSE.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\yt-dlp-ejs-0.9.0-LICENSES.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\scrapecreators-social-media-research-skills-MIT-LICENSE.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\mozilla-readability-APACHE-2.0.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\qrcode-generator-1.4.4-MIT-LICENSE.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\defuddle-0.19.6-MIT-LICENSE.txt"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\faster-whisper-base-NOTICE.md"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion
Source: "staging\third-party-notices\potion-base-8m-NOTICE.md"; DestDir: "{code:ProgramDir}\third-party-notices"; Flags: ignoreversion

; Python embeddable distribution (already includes pythonw.exe + python.exe
; + the stdlib zip). After staging, Lib\site-packages contains yt_dlp,
; WhisperX, and their runtime dependencies.
Source: "staging\python\*"; DestDir: "{code:ProgramDir}\python"; Flags: recursesubdirs ignoreversion createallsubdirs

; Bundled binaries -- prepended to PATH at runtime by server.py.
Source: "staging\bin\*"; DestDir: "{code:ProgramDir}\bin"; Flags: recursesubdirs ignoreversion
; Only agent launchers belong on User PATH. Keep media binaries in bin/.
Source: "staging\cli\uoink.cmd"; DestDir: "{code:ProgramDir}\cli"; Flags: ignoreversion
Source: "staging\cli\uoink"; DestDir: "{code:ProgramDir}\cli"; Flags: ignoreversion

; Server source.
Source: "staging\server.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; System-tray module (Tier 1 v2.1.1) -- imported by server.py at boot on
; installed builds. Optional at runtime (degrades if pystray is unavailable).
Source: "staging\uoink_tray.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_supervisor.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; Tier 2 GUI: pywebview splash + dashboard window subprocess entrypoints. The
; tray's left-click spawns uoink_dashboard.py; server.py spawns uoink_splash.py
; on the first boot. Optional at runtime (graceful degradation if pywebview
; or WebView2 Runtime is unavailable).
Source: "staging\uoink_splash.py";    DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_dashboard.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\index.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\clips.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\provenance.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_cards.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; Living Library Phase 2 work-queue service. uoink_mcp_tools.py imports it
; lazily; the installed helper must find it beside the other modules.
Source: "staging\library_work.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\source_subscriptions.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\source_availability.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\transcript_backfill.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\transcript_review.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_analysis.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_resources.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_prompts.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\research_playbooks.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\discovery_scrapecreators.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_briefs.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_remember.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_mirror.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_mirror_vault_io.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_media.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\caption_repair.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_faithfulness.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\usage_meter.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink.cmd"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_cli.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_connect.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\agent_config_writer.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_agent_runtime.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\scripts\install-watchdog.ps1"; DestDir: "{code:ProgramDir}\scripts"; Flags: ignoreversion
Source: "staging\scripts\recall_hook.py"; DestDir: "{code:ProgramDir}\scripts"; Flags: ignoreversion
; Cross-platform path/OS helpers -- server.py and migrate_install.py import
; this at module top. Omitting it crashes the helper before it binds the port.
Source: "staging\_platform.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_processes.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; Isolated installed-profile configuration. server.py, uoink_mcp.py, the
; splash/dashboard wrappers and the isolated stop command import this before
; opening default data. Must ship or isolated mode cannot start.
Source: "staging\uoink_install_isolation.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_usage.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_setup_status.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_client_apps.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_browser.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_store.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\migrate_install.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\channels.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\workspaces.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\claims.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\scripts.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\voice_dna.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\writing_studio.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\corpus_contract.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\corpus_provider.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\corpus_intelligence.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\writer_peer.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\engagement_contract.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\youtube_metadata.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\media_handoff.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\suite_service.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\page_extractor.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\article_extractor.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; v3.2.1/v3.3 modules imported by server.py at boot. These must be in both
; build.ps1 staging and Inno's installed file list; staging-only coverage is
; not enough because the real helper imports from {app}.
Source: "staging\source_manifest.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\openapi_bridge.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\reddit_extractor.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\hn_extractor.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\taste_scoring.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\suggestions.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\asr_worker.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\asr_models.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; U-15 X text/thread capture. server.py imports x_extractor at module top, so it
; MUST be in Inno's installed file list too -- build.ps1 staging coverage alone is
; not enough. Its absence here is why v3.2.6 shipped without it and the helper
; crashed on launch with ModuleNotFoundError: No module named 'x_extractor'.
Source: "staging\x_extractor.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\x_article_extractor.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\x_fulltext.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\x_text_repair.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\page_dom_capture.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\list_imports.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\show_capture.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\timed_cues.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\moments.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\capture_queue.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\shelf_router.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_lookup.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\library_pack.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\local_embed.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\research.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\research_verify.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\research_report.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; Context-layer item 1: quick notes capture. server.py imports notes at module
; top, so it must be installed too or the helper crashes on launch.
Source: "staging\notes.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; Context-layer item 3: image / meme capture. server.py imports images at
; module top, so it must be installed too or the helper crashes on launch.
Source: "staging\images.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\memory_layer.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\podcasts.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\mobile_playlists.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\whisper_runner.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_mcp.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_mcp_tools.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink_reliability.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; Back-compat shim so existing MCP client configs that still launch
; yoink_mcp.py keep working through the v2.x alias window (removed in v3).
Source: "staging\yoink_mcp.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\requirements.txt"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\yt_extract.py"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
; Settings edits this one, so setup only ever adds it.
Source: "staging\topics.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "staging\helper\*"; DestDir: "{code:ProgramDir}\helper"; Flags: recursesubdirs ignoreversion createallsubdirs
; Sprint 21: uoink_core/ package (modules split out of server.py). server.py
; imports it at module top -- must ship or the helper crashes before binding.
Source: "staging\uoink_core\*"; DestDir: "{code:ProgramDir}\uoink_core"; Flags: recursesubdirs ignoreversion createallsubdirs
Source: "staging\skills\*"; DestDir: "{code:ProgramDir}\skills"; Flags: recursesubdirs ignoreversion createallsubdirs
; v3.2 Writing Studio: ship the canonical Voice DNA doc so voice_dna.py
; can load VOICE_DNA_PROMPT at boot.
Source: "staging\voice_dna\*"; DestDir: "{code:ProgramDir}\voice_dna"; Flags: recursesubdirs ignoreversion createallsubdirs
Source: "staging\assets\dashboard\*"; DestDir: "{code:ProgramDir}\assets\dashboard"; Flags: ignoreversion recursesubdirs createallsubdirs
; Tier 2 GUI assets: splash HTML (served at /splash, wrapped by uoink_splash.py)
; and the shared brand-tokens stylesheet both pages consume.
Source: "staging\assets\splash\*"; DestDir: "{code:ProgramDir}\assets\splash"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "staging\assets\brand\*";  DestDir: "{code:ProgramDir}\assets\brand";  Flags: ignoreversion recursesubdirs createallsubdirs
; v3.1.3: unpacked Chrome extension. Chrome still requires user-controlled
; "Load unpacked"; the first-run splash points at this installed folder.
Source: "staging\extension\*"; DestDir: "{code:ProgramDir}\extension"; Flags: ignoreversion recursesubdirs createallsubdirs
; v2.2.0: canonical rust-U mark loaded by the tray glyph (uoink_tray._image
; reads {app}\assets\logo-mark-color.png at start) so the tray icon and the
; installer .ico render the same artwork from the same source PNG.
Source: "staging\assets\logo-mark-color.png"; DestDir: "{code:ProgramDir}\assets"; Flags: ignoreversion
; Library-index migrations -- index._run_migrations applies these at boot.
; Sprint 19.6 / Fix 1: pre-Sprint-19.6 installers omitted these, causing
; the helper to crash with "no such table: schema_version" on first launch.
Source: "staging\migrations\*"; DestDir: "{code:ProgramDir}\migrations"; Flags: recursesubdirs ignoreversion createallsubdirs
; v3.2.3: curated default style anchors, seeded on first run by
; server._seed_default_style_anchors. Same bundle discipline as the v3.2.1
; module fix -- staging coverage alone is not enough; the file must land in
; {app}\defaults or the seed silently no-ops. verify_install.ps1 asserts it.
Source: "staging\defaults\*"; DestDir: "{code:ProgramDir}\defaults"; Flags: recursesubdirs ignoreversion createallsubdirs
; 3.12: the default transcription model ships with the app, so a fresh install
; transcribes caption-less videos with no download step. build.ps1 stages it
; from scripts\whisper_model_pin.json (pinned revision, SHA-256 per file).
; An update takes the files of the previous version's copy away.
Source: "staging\models\whisper-bundled\*"; DestDir: "{code:ProgramDir}\models\whisper-bundled"; Flags: recursesubdirs ignoreversion createallsubdirs
; 3.18: the static text-embedding model for shelf suggestions, staged from
; scripts\embed_model_pin.json the same way.
Source: "staging\models\embed-bundled\*"; DestDir: "{code:ProgramDir}\models\embed-bundled"; Flags: recursesubdirs ignoreversion createallsubdirs
Source: "staging\stop-server.bat"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\stop-server.ps1"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\verify_install.ps1"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion
Source: "staging\uoink.ico"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion

; VERSION is read by server.py at import (_read_version). build.ps1 stages it
; but the installer must also copy it into {app}, or the helper crashes on a
; clean install before binding the port.
Source: "staging\VERSION"; DestDir: "{code:ProgramDir}"; Flags: ignoreversion

; Keep this entry last. Inno asks for its folder when every other file is copied,
; and the answer swaps in the new version. By then VERSION is there, so nothing
; is copied. (Inno ignores an error in AfterInstall. An error here stops setup.)
Source: "staging\VERSION"; DestDir: "{code:SwappedProgramDir}"; Flags: onlyifdoesntexist

[Icons]
; The launcher entry is plain "Uoink" (not "Uoink Server") -- users don't
; think in servers, and this matches the README + finish-page wording.
Name: "{group}\Uoink"; \
  Filename: "{app}\python\pythonw.exe"; \
  Parameters: """{app}\uoink_supervisor.py"" --show-dashboard"; \
  WorkingDir: "{app}"; \
  IconFilename: "{app}\uoink.ico"; \
  Comment: "Start Uoink"; \
  Check: not IsolatedInstall

Name: "{group}\Uoink Isolated"; \
  Filename: "{app}\python\pythonw.exe"; \
  Parameters: """{app}\server.py"" --isolated-profile ""{param:PROFILE}"" --isolated-port {param:PORT} --show-dashboard"; \
  WorkingDir: "{app}"; \
  IconFilename: "{app}\uoink.ico"; \
  Comment: "Start isolated Uoink"; \
  Check: IsolatedInstall

Name: "{group}\Stop Uoink"; \
  Filename: "{app}\stop-server.bat"; \
  WorkingDir: "{app}"; \
  IconFilename: "{app}\uoink.ico"; \
  Comment: "Stop Uoink"; \
  Check: not IsolatedInstall

Name: "{group}\Stop Uoink Isolated"; \
  Filename: "{app}\python\python.exe"; \
  Parameters: """{app}\uoink_install_isolation.py"" --isolated-stop --isolated-from-install-dir ""{app}"""; \
  WorkingDir: "{app}"; \
  IconFilename: "{app}\uoink.ico"; \
  Comment: "Stop isolated Uoink"; \
  Check: IsolatedInstall

Name: "{group}\Open Uoink folder"; \
  Filename: "{app}"; \
  IconFilename: "{app}\uoink.ico"; \
  Comment: "Open the Uoink install folder"; \
  Check: not IsolatedInstall

Name: "{group}\Open Uoink Isolated folder"; \
  Filename: "{app}"; \
  IconFilename: "{app}\uoink.ico"; \
  Comment: "Open the isolated Uoink install folder"; \
  Check: IsolatedInstall

Name: "{group}\Uninstall Uoink"; \
  Filename: "{uninstallexe}"; \
  Check: not IsolatedInstall

Name: "{group}\Uninstall Uoink Isolated"; \
  Filename: "{uninstallexe}"; \
  Check: IsolatedInstall

; Desktop launcher -- mirrors the {group}\Uoink start-menu entry above, gated on
; the optional "desktopicon" task. v3.2.7: the installer had promised a desktop
; shortcut but never created one.
Name: "{autodesktop}\Uoink"; \
  Filename: "{app}\python\pythonw.exe"; \
  Parameters: """{app}\uoink_supervisor.py"" --show-dashboard"; \
  WorkingDir: "{app}"; \
  IconFilename: "{app}\uoink.ico"; \
  Comment: "Start Uoink"; \
  Tasks: desktopicon; \
  Check: not IsolatedInstall

Name: "{autodesktop}\Uoink Isolated"; \
  Filename: "{app}\python\pythonw.exe"; \
  Parameters: """{app}\server.py"" --isolated-profile ""{param:PROFILE}"" --isolated-port {param:PORT} --show-dashboard"; \
  WorkingDir: "{app}"; \
  IconFilename: "{app}\uoink.ico"; \
  Comment: "Start isolated Uoink"; \
  Tasks: desktopicon; \
  Check: IsolatedInstall

[Run]
; "Open Uoink and save a first video" checkbox on the finish page (default checked).
Filename: "{app}\python\pythonw.exe"; \
  Parameters: """{app}\uoink_supervisor.py"""; \
  WorkingDir: "{app}"; \
  Description: "Open Uoink and save a first video"; \
  Flags: postinstall nowait skipifsilent; \
  Check: not IsolatedInstall
; A silent install has no finish page, so the entry above never runs there.
; Start the helper again when it was running before the upgrade, and on a
; fresh install, matching the default-checked box. --quiet keeps the splash,
; dashboard and ready toast away from an unattended (winget) install.
Filename: "{app}\python\pythonw.exe"; \
  Parameters: """{app}\uoink_supervisor.py"" --quiet"; \
  WorkingDir: "{app}"; \
  Flags: nowait skipifnotsilent; \
  Check: SilentHelperStartWanted

[UninstallRun]
Filename: "powershell.exe"; \
  Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\scripts\install-watchdog.ps1"" -InstallDir ""{app}"" -Mode Unregister"; \
  WorkingDir: "{app}"; \
  Flags: runhidden waituntilterminated; \
  RunOnceId: "UnregisterUoinkRecovery"; \
  Check: not IsolatedInstall
; Stop a running server before file removal so unins doesn't fail on locked
; site-packages files. waituntilterminated gives the process time to exit.
Filename: "{app}\stop-server.bat"; \
  WorkingDir: "{app}"; \
  Flags: runhidden waituntilterminated; \
  RunOnceId: "StopUoink"; \
  Check: not IsolatedInstall

Filename: "{app}\python\python.exe"; \
  Parameters: """{app}\uoink_install_isolation.py"" --isolated-stop --isolated-from-install-dir ""{app}"""; \
  WorkingDir: "{app}"; \
  Flags: runhidden waituntilterminated; \
  RunOnceId: "StopIsolatedUoink"; \
  Check: IsolatedInstall

[UninstallDelete]
Type: files; Name: "{localappdata}\Uoink\setup-status.json"; Check: not IsolatedInstall
Type: files; Name: "{localappdata}\Uoink\setup-status.lock"; Check: not IsolatedInstall
Type: files; Name: "{localappdata}\Uoink\.setup-complete"; Check: not IsolatedInstall
Type: files; Name: "{localappdata}\Uoink\.first-run-done"; Check: not IsolatedInstall
Type: files; Name: "{localappdata}\Uoink\.extension-loaded"; Check: not IsolatedInstall
; Files the running helper makes. No folders here: people keep files of their own in
; them. RemoveInstalledFiles takes the caches Python made for our modules.
Type: files; Name: "{app}\server.log"
Type: files; Name: "{app}\server.pid"
Type: files; Name: "{app}\isolated-install.json"

[Code]
{ Wizard look: a modern one-click installer, built on Inno's own pages.
    * WizardStyle=modern dynamic windows11 hidebevels, with the uoink.app
      canvas colors (cream in light mode, warm ink in dark mode).
    * The stock Welcome page is the only decision screen: the app icon, the
      title ("Install Uoink" or "Update Uoink"), one line of copy, a quiet meta
      line and a "Choose the install folder and shortcuts" box. Unchecked, the
      folder, tasks and ready pages are skipped and the button installs.
      Checked, the usual pages follow.
    * The stock Finished page gets the same layout with the icon on top.
    * A custom "Migrating your previous install" page is shown only when a
      legacy %LOCALAPPDATA%\Yoink\ is detected. The actual migration runs on
      the helper's first boot (copy-not-move, 7-day grace), so this page sets
      expectations rather than tracking live progress.
  Never restore a button caption captured in InitializeWizard: Inno has not
  set one yet at that point (it reads "*"). Inno sets its own captions on every
  page change, so only override them where the design needs it. }

const
  { Inno TColor uses BGR hex (low byte = blue). Custom labels pick their color
    with IsDarkInstallMode; stock labels follow the wizard style on their own. }
  C_INK_TEXT   = $000A0A0A;   { #0A0A0A on the cream canvas }
  C_CREAM_TEXT = $00ECF4FF;   { #FFF4EC on the ink canvas }
  C_MUTED_LIGHT = $00566073;  { #736056, 5.5:1 on #FFF4EC }
  C_MUTED_DARK  = $00A9B6C4;  { #C4B6A9, 9:1 on #15110D }
  ISOLATED_MARKER_MAX = 8192;

var
  MigratePage:  TWizardPage;
  MigrateText:  TNewStaticText;
  CustomizeBox: TNewCheckBox;
  MetaLabel: TNewStaticText;
  CustomizeChosen: Boolean;
  DefaultNextLeft: Integer;
  DefaultNextWidth: Integer;
  IsolatedErrorText: String;
  HelperStartWanted: Boolean;
  UpdatingInstall: Boolean;     { a previous version is in the install folder }
  CopyStarted: Boolean;
  SwapFinished: Boolean;
  SetupFinished: Boolean;
  UpdateFailure: String;
  UpdateLock: TFileStream;
  UpdateLockPath: String;
  StopLock: TFileStream;
  UninstallLogs: array of Integer;
  Payload, PayloadNames: TStringList;
  AppRoot: String;
  UpdateId: String;
  BlockedPath: String;
  MoveRetriesLeft: Integer;
  ExitCode: Integer;

function IsolatedCmdToken(const Param: String; var Name, Value: String; var HasValue: Boolean): Boolean;
var
  S: String;
  Eq: Integer;
begin
  Result := False;
  Name := '';
  Value := '';
  HasValue := False;
  S := Trim(Param);
  if (Length(S) < 2) or (S[1] <> '/') then
    Exit;
  S := Copy(S, 2, Length(S));
  Eq := Pos('=', S);
  if Eq > 0 then
  begin
    Name := Copy(S, 1, Eq - 1);
    Value := RemoveQuotes(Copy(S, Eq + 1, Length(S)));
    HasValue := True;
  end
  else
    Name := S;
  Result := Name <> '';
end;

function IsolatedCountSwitch(const Wanted: String): Integer;
var
  I: Integer;
  Name, Value: String;
  HasValue: Boolean;
begin
  Result := 0;
  for I := 1 to ParamCount do
  begin
    if IsolatedCmdToken(ParamStr(I), Name, Value, HasValue) then
    begin
      if CompareText(Name, Wanted) = 0 then
        Result := Result + 1;
    end;
  end;
end;

function IsolatedCmdSwitchPresent(const Wanted: String): Boolean;
begin
  Result := IsolatedCountSwitch(Wanted) > 0;
end;

function IsolatedSingleSwitch(const Wanted: String; RequireValue: Boolean): Boolean;
var
  I: Integer;
  Name, Value: String;
  HasValue: Boolean;
begin
  Result := False;
  if IsolatedCountSwitch(Wanted) <> 1 then
    Exit;
  for I := 1 to ParamCount do
    if IsolatedCmdToken(ParamStr(I), Name, Value, HasValue) then
      if CompareText(Name, Wanted) = 0 then
      begin
        Result := (HasValue = RequireValue) and ((not RequireValue) or (Value <> ''));
        Exit;
      end;
end;

function IsolatedSetupRequested(): Boolean;
begin
  Result := CompareText(Trim(ExpandConstant('{param:ISOLATED}')), '1') = 0;
end;

function IsolatedRequestPresent(): Boolean;
begin
  Result := IsolatedCmdSwitchPresent('ISOLATED') or
            IsolatedCmdSwitchPresent('PROFILE') or
            IsolatedCmdSwitchPresent('PORT');
end;

function IsolatedMarkerPath(const AppDir: String): String;
begin
  Result := AddBackslash(AppDir) + 'isolated-install.json';
end;

function IsolatedMarkerFileExists(const AppDir: String): Boolean;
begin
  Result := FileExists(IsolatedMarkerPath(AppDir));
end;

function IsolatedPersisted(): Boolean;
var
  Flag: String;
begin
  Result := False;
  if not IsUninstaller() then
    Exit;
  Flag := GetPreviousData('Isolated', '');
  Result := CompareText(Trim(Flag), '1') = 0;
end;

function IsolatedInstall(): Boolean;
begin
  if IsUninstaller() then
    Result := IsolatedPersisted()
  else
    Result := IsolatedSetupRequested();
end;

function GetInstallAppId(Param: String): String;
begin
  (* Ordinary AppId stays 1CCDA47D-2347-43D1-99F4-BD6E7C231288. Isolated
     installs register a distinct uninstall entry. *)
  if IsolatedSetupRequested() then
    Result := '{8F3E1B27-9C6A-4E5D-A2B8-7D4C1E0F93A5}'
  else
    Result := '{1CCDA47D-2347-43D1-99F4-BD6E7C231288}';
end;

function GetUninstallDisplayName(Param: String): String;
begin
  if IsolatedInstall() then
    Result := 'Uoink Isolated'
  else
    Result := '{#AppName}';
end;

function IsolatedProfile(): String;
begin
  Result := RemoveQuotes(Trim(ExpandConstant('{param:PROFILE}')));
end;

function IsolatedPort(): Integer;
begin
  Result := StrToIntDef(Trim(ExpandConstant('{param:PORT}')), -1);
end;

function IsolatedExplicitDir(): String;
begin
  Result := RemoveQuotes(Trim(ExpandConstant('{param:DIR}')));
end;

function JsonEscape(const S: String): String;
begin
  Result := S;
  StringChangeEx(Result, '\', '\\', True);
  StringChangeEx(Result, '"', '\"', True);
end;

function IsolatedNormalizedInput(const Path: String): String;
begin
  Result := RemoveQuotes(Trim(Path));
  StringChangeEx(Result, '/', '\', True);
end;

function IsolatedPathIsAbsolute(const Profile: String): Boolean;
var
  S: String;
begin
  S := IsolatedNormalizedInput(Profile);
  Result := False;
  if Length(S) >= 3 then
    Result := (S[2] = ':') and (S[3] = '\');
end;

function IsolatedPathLooksDeviceOrUnc(const Path: String): Boolean;
var
  S: String;
begin
  S := IsolatedNormalizedInput(Path);
  Result := (Length(S) >= 2) and (S[1] = '\') and (S[2] = '\');
end;

function IsolatedReservedName(const Component: String): Boolean;
var
  Upper, Base: String;
  Dot: Integer;
begin
  Upper := UpperCase(Trim(Component));
  while (Length(Upper) > 0) and ((Upper[Length(Upper)] = '.') or (Upper[Length(Upper)] = ' ')) do
    Upper := Copy(Upper, 1, Length(Upper) - 1);
  Dot := Pos('.', Upper);
  if Dot > 0 then
    Base := Copy(Upper, 1, Dot - 1)
  else
    Base := Upper;
  Result :=
    (Base = 'CON') or (Base = 'PRN') or (Base = 'AUX') or (Base = 'NUL') or
    (Base = 'COM1') or (Base = 'COM2') or (Base = 'COM3') or (Base = 'COM4') or
    (Base = 'COM5') or (Base = 'COM6') or (Base = 'COM7') or (Base = 'COM8') or
    (Base = 'COM9') or
    (Base = 'LPT1') or (Base = 'LPT2') or (Base = 'LPT3') or (Base = 'LPT4') or
    (Base = 'LPT5') or (Base = 'LPT6') or (Base = 'LPT7') or (Base = 'LPT8') or
    (Base = 'LPT9');
end;

function IsolatedPathIsAmbiguous(const Path: String): Boolean;
var
  S, Comp: String;
  I, Start: Integer;
  Ch: String;
begin
  S := IsolatedNormalizedInput(Path);
  Result := True;
  if (S = '') or (Length(S) > 4096) then
    Exit;
  I := 1;
  while I <= Length(S) do
  begin
    Ch := Copy(S, I, 1);
    if (Ch = '*') or (Ch = '?') or (Ch = '<') or (Ch = '>') or (Ch = '|') or (Ch = '"') then
      Exit;
    if (Ch = ':') and (I <> 2) then
      Exit;
    I := I + 1;
  end;
  if (Length(S) >= 3) and (S[2] = ':') and (S[3] = '\') then
    Start := 4
  else
    Exit;
  Comp := '';
  I := Start;
  while I <= Length(S) + 1 do
  begin
    if (I > Length(S)) or (S[I] = '\') then
    begin
      if Comp = '' then
      begin
        if I <= Length(S) then
          Exit;
      end
      else
      begin
        if (Comp[Length(Comp)] = '.') or (Comp[Length(Comp)] = ' ') then
          Exit;
        if IsolatedReservedName(Comp) then
          Exit;
      end;
      Comp := '';
    end
    else
      Comp := Comp + S[I];
    I := I + 1;
  end;
  Result := False;
end;

function IsolatedWinLongPath(ShortPathName, LongPathName: String; cchBuffer: Integer): Integer;
external 'GetLongPathNameW@kernel32.dll stdcall';

function IsolatedWinGetFileAttributes(PathName: String): Integer;
external 'GetFileAttributesW@kernel32.dll stdcall';

function IsolatedWinCreateFile(
  FileName: String;
  DesiredAccess, ShareMode, SecurityAttributes: Integer;
  CreationDisposition, FlagsAndAttributes, TemplateFile: Integer): Integer;
external 'CreateFileW@kernel32.dll stdcall';

function IsolatedWinCloseHandle(Handle: Integer): Integer;
external 'CloseHandle@kernel32.dll stdcall';

function IsolatedWinFinalPath(
  Handle: Integer; FilePath: String; cchFilePath, Flags: Integer): Integer;
external 'GetFinalPathNameByHandleW@kernel32.dll stdcall';

function IsolatedExpandOnly(const Path: String): String;
var
  S: String;
begin
  S := IsolatedNormalizedInput(Path);
  if S <> '' then
    S := ExpandFileName(S);
  Result := RemoveBackslashUnlessRoot(S);
end;

function IsolatedExistingAncestorsHaveReparse(const Path: String): Boolean;
var
  Current: String;
  Attr: Integer;
begin
  Result := False;
  Current := IsolatedExpandOnly(Path);
  while Length(Current) >= 3 do
  begin
    Attr := IsolatedWinGetFileAttributes(Current);
    if Attr <> -1 then
    begin
      if (Attr and FILE_ATTRIBUTE_REPARSE_POINT) <> 0 then
      begin
        Result := True;
        Exit;
      end;
    end;
    if (Length(Current) <= 3) and (Current[2] = ':') then
      Break;
    Current := RemoveBackslashUnlessRoot(ExtractFileDir(Current));
    if Current = '' then
      Break;
  end;
end;

function IsolatedFinalPath(const Path: String): String;
var
  Current, Buf: String;
  Handle, N: Integer;
begin
  Result := '';
  Current := IsolatedExpandOnly(Path);
  while (Current <> '') and (not DirExists(Current)) and (not FileExists(Current)) do
  begin
    if (Length(Current) <= 3) and (Length(Current) >= 2) and (Current[2] = ':') then
      Break;
    Current := RemoveBackslashUnlessRoot(ExtractFileDir(Current));
  end;
  if (Current = '') or ((not DirExists(Current)) and (not FileExists(Current))) then
    Exit;
  Handle := IsolatedWinCreateFile(Current, 0, 7, 0, 3, $02000000, 0);
  if (Handle = 0) or (Handle = -1) then
    Exit;
  try
    SetLength(Buf, 4096);
    try
      N := IsolatedWinFinalPath(Handle, Buf, 4096, 0);
    except
      N := 0;
    end;
    if (N > 0) and (N < 4096) then
      Result := Copy(Buf, 1, N);
  finally
    IsolatedWinCloseHandle(Handle);
  end;
  if CompareText(Copy(Result, 1, 8), '\\?\UNC\') = 0 then
    Result := '\' + Copy(Result, 8, Length(Result))
  else if CompareText(Copy(Result, 1, 4), '\\?\') = 0 then
    Result := Copy(Result, 5, Length(Result));
end;

function IsolatedCanonicalPath(const Path: String): String;
var
  S, Buf: String;
  N: Integer;
begin
  S := IsolatedNormalizedInput(Path);
  if S <> '' then
    S := ExpandFileName(S);
  SetLength(Buf, 4096);
  N := IsolatedWinLongPath(S, Buf, 4096);
  if (N > 0) and (N < 4096) then
    S := Copy(Buf, 1, N);
  Result := UpperCase(RemoveBackslashUnlessRoot(S));
end;

function IsolatedPathIsRootVolume(const Profile: String): Boolean;
var
  S: String;
begin
  S := IsolatedCanonicalPath(Profile);
  Result := (Length(S) = 3) and (S[2] = ':') and (S[3] = '\');
end;

function IsolatedSamePath(const Left, Right: String): Boolean;
var
  A, B, SA, SB: String;
begin
  A := IsolatedCanonicalPath(Left);
  B := IsolatedCanonicalPath(Right);
  Result := CompareText(A, B) = 0;
  if Result then
    Exit;
  SA := GetShortName(A);
  SB := GetShortName(B);
  if (SA <> '') and (SB <> '') then
    Result := CompareText(SA, SB) = 0;
end;

function IsolatedPathIsInside(const Inner, Outer: String): Boolean;
var
  A, B: String;
begin
  if IsolatedSamePath(Inner, Outer) then
  begin
    Result := True;
    Exit;
  end;
  A := IsolatedCanonicalPath(Inner);
  B := AddBackslash(IsolatedCanonicalPath(Outer));
  Result := (Length(A) > Length(B)) and (Copy(A, 1, Length(B)) = B);
end;

procedure IsolatedAbort(const CodeAndMessage: String);
begin
  IsolatedErrorText := CodeAndMessage;
  Log('isolated install refused: ' + CodeAndMessage);
  if not WizardSilent then
    MsgBox(CodeAndMessage, mbError, MB_OK);
end;

procedure IsolatedUninstallAbort(const CodeAndMessage: String);
begin
  IsolatedErrorText := CodeAndMessage;
  Log('isolated uninstall refused: ' + CodeAndMessage);
  if not UninstallSilent then
    MsgBox(CodeAndMessage, mbError, MB_OK);
end;

function IsolatedCloseSwitchesValid(): Boolean;
begin
  Result := False;
  if IsolatedCmdSwitchPresent('CLOSEAPPLICATIONS') or
     IsolatedCmdSwitchPresent('FORCECLOSEAPPLICATIONS') or
     IsolatedCmdSwitchPresent('RESTARTAPPLICATIONS') then
  begin
    IsolatedAbort('isolated-close-applications-forbidden: isolated mode refuses /CLOSEAPPLICATIONS, /FORCECLOSEAPPLICATIONS and /RESTARTAPPLICATIONS');
    Exit;
  end;
  if (not IsolatedSingleSwitch('NOCLOSEAPPLICATIONS', False)) or
     (not IsolatedSingleSwitch('NORESTARTAPPLICATIONS', False)) then
  begin
    IsolatedAbort('isolated-close-applications-required: isolated mode requires /NOCLOSEAPPLICATIONS /NORESTARTAPPLICATIONS');
    Exit;
  end;
  Result := True;
end;

function IsolatedJsonSkipWs(const Body: String; I: Integer): Integer;
begin
  while (I <= Length(Body)) and ((Body[I] = ' ') or (Body[I] = #9) or (Body[I] = #10) or (Body[I] = #13)) do
    I := I + 1;
  Result := I;
end;

function IsolatedJsonParseString(const Body: String; var I: Integer; var Value: String): Boolean;
var
  Escaping: Boolean;
begin
  Result := False;
  Value := '';
  if (I > Length(Body)) or (Body[I] <> '"') then
    Exit;
  I := I + 1;
  Escaping := False;
  while I <= Length(Body) do
  begin
    if Ord(Body[I]) < 32 then
      Exit;
    if Escaping then
    begin
      if (Body[I] <> '\') and (Body[I] <> '"') then
        Exit;
      Value := Value + Body[I];
      Escaping := False;
    end
    else if Body[I] = '\' then
      Escaping := True
    else if Body[I] = '"' then
    begin
      I := I + 1;
      Result := True;
      Exit;
    end
    else
      Value := Value + Body[I];
    I := I + 1;
    if Length(Value) > 4096 then
      Exit;
  end;
end;

function IsolatedJsonParseInt(const Body: String; var I: Integer; var Value: Integer): Boolean;
var
  Digits: String;
  Start: Integer;
begin
  Result := False;
  Value := -1;
  if (I <= Length(Body)) and (Body[I] = '-') then
    Exit;
  if (I > Length(Body)) or (Body[I] < '0') or (Body[I] > '9') then
    Exit;
  if (Body[I] = '0') and (I < Length(Body)) and (Body[I + 1] >= '0') and (Body[I + 1] <= '9') then
    Exit;
  Start := I;
  while (I <= Length(Body)) and (Body[I] >= '0') and (Body[I] <= '9') do
    I := I + 1;
  if (I - Start) > 10 then
    Exit;
  Digits := Copy(Body, Start, I - Start);
  Value := StrToIntDef(Digits, -1);
  if (Value < 0) or (IntToStr(Value) <> Digits) then
    Exit;
  Result := True;
end;

function IsolatedParseMarker(
  const Body: String;
  var Mode, Profile, Host, AppDir: String;
  var Port: Integer): Boolean;
var
  I, Count, SeenMode, SeenProfile, SeenPort, SeenHost, SeenApp: Integer;
  Key, StrVal: String;
  IntVal: Integer;
  NeedComma: Boolean;
begin
  Result := False;
  Mode := '';
  Profile := '';
  Host := '';
  AppDir := '';
  Port := -1;
  if (Length(Body) = 0) or (Length(Body) > ISOLATED_MARKER_MAX) then
    Exit;
  I := IsolatedJsonSkipWs(Body, 1);
  if (I > Length(Body)) or (Body[I] <> '{') then
    Exit;
  I := I + 1;
  Count := 0;
  SeenMode := 0;
  SeenProfile := 0;
  SeenPort := 0;
  SeenHost := 0;
  SeenApp := 0;
  NeedComma := False;
  while True do
  begin
    I := IsolatedJsonSkipWs(Body, I);
    if I > Length(Body) then
      Exit;
    if Body[I] = '}' then
    begin
      I := I + 1;
      Break;
    end;
    if NeedComma then
    begin
      if Body[I] <> ',' then
        Exit;
      I := I + 1;
      I := IsolatedJsonSkipWs(Body, I);
      if (I <= Length(Body)) and (Body[I] = '}') then
        Exit;
    end;
    if not IsolatedJsonParseString(Body, I, Key) then
      Exit;
    I := IsolatedJsonSkipWs(Body, I);
    if (I > Length(Body)) or (Body[I] <> ':') then
      Exit;
    I := I + 1;
    I := IsolatedJsonSkipWs(Body, I);
    if I > Length(Body) then
      Exit;
    if (Body[I] = '{') or (Body[I] = '[') then
      Exit;
    if Body[I] = '"' then
    begin
      if not IsolatedJsonParseString(Body, I, StrVal) then
        Exit;
      if Key = 'mode' then
      begin
        SeenMode := SeenMode + 1;
        Mode := StrVal;
      end
      else if Key = 'profile' then
      begin
        SeenProfile := SeenProfile + 1;
        Profile := StrVal;
      end
      else if Key = 'host' then
      begin
        SeenHost := SeenHost + 1;
        Host := StrVal;
      end
      else if Key = 'app_dir' then
      begin
        SeenApp := SeenApp + 1;
        AppDir := StrVal;
      end
      else
        Exit;
    end
    else
    begin
      if not IsolatedJsonParseInt(Body, I, IntVal) then
        Exit;
      if Key = 'port' then
      begin
        SeenPort := SeenPort + 1;
        Port := IntVal;
      end
      else
        Exit;
    end;
    Count := Count + 1;
    if Count > 5 then
      Exit;
    NeedComma := True;
  end;
  I := IsolatedJsonSkipWs(Body, I);
  if I <= Length(Body) then
    Exit;
  if (SeenMode <> 1) or (SeenProfile <> 1) or (SeenPort <> 1) or
     (SeenHost <> 1) or (SeenApp <> 1) then
    Exit;
  if (Mode <> 'isolated') or (Profile = '') or (Host <> '127.0.0.1') or (AppDir = '') then
    Exit;
  if (Port < 1) or (Port > 65535) or (Port = 5179) then
    Exit;
  Result := True;
end;

function IsolatedJsonExtractString(const Body, Key: String; var Value: String): Boolean;
var
  Mode, Profile, Host, AppDir: String;
  Port: Integer;
begin
  Result := False;
  Value := '';
  if not IsolatedParseMarker(Body, Mode, Profile, Host, AppDir, Port) then
    Exit;
  if Key = 'mode' then
  begin
    Value := Mode;
    Result := True;
  end
  else if Key = 'profile' then
  begin
    Value := Profile;
    Result := True;
  end
  else if Key = 'host' then
  begin
    Value := Host;
    Result := True;
  end
  else if Key = 'app_dir' then
  begin
    Value := AppDir;
    Result := True;
  end;
end;

function IsolatedJsonExtractInt(const Body, Key: String; var Value: Integer): Boolean;
var
  Mode, Profile, Host, AppDir: String;
  Port: Integer;
begin
  Result := False;
  Value := -1;
  if not IsolatedParseMarker(Body, Mode, Profile, Host, AppDir, Port) then
    Exit;
  if Key = 'port' then
  begin
    Value := Port;
    Result := True;
  end;
end;

function IsolatedReadMarkerBody(const AppDir: String; var Body: String): Boolean;
var
  Raw: AnsiString;
begin
  Result := False;
  Body := '';
  if IsolatedPathLooksDeviceOrUnc(AppDir) or IsolatedExistingAncestorsHaveReparse(AppDir) or
     IsolatedExistingAncestorsHaveReparse(IsolatedMarkerPath(AppDir)) then
    Exit;
  if not LoadStringFromFile(IsolatedMarkerPath(AppDir), Raw) then
    Exit;
  if Length(Raw) > ISOLATED_MARKER_MAX then
    Exit;
  Body := Utf8Decode(Raw);
  if Utf8Encode(Body) <> Raw then
    Exit;
  Result := True;
end;

function IsolatedMarkerExact(const AppDir, Profile: String; Port: Integer): Boolean;
var
  Body, Mode, MarkedProfile, Host, AppDirMarked: String;
  MarkedPort: Integer;
begin
  Result := False;
  if not IsolatedReadMarkerBody(AppDir, Body) then
    Exit;
  if not IsolatedParseMarker(Body, Mode, MarkedProfile, Host, AppDirMarked, MarkedPort) then
    Exit;
  Result := IsolatedSamePath(MarkedProfile, Profile) and (MarkedPort = Port) and
            IsolatedSamePath(AppDirMarked, AppDir);
end;

function IsolatedMarkerMatches(const AppDir, Profile: String; Port: Integer): Boolean;
begin
  { Exact JSON field match; substring searches are not ownership. }
  Result := IsolatedMarkerExact(AppDir, Profile, Port);
end;

function IsolatedMarkerWellFormed(const AppDir: String): Boolean;
var
  Body, Mode, MarkedProfile, Host, AppDirMarked: String;
  MarkedPort: Integer;
begin
  Result := False;
  if not IsolatedReadMarkerBody(AppDir, Body) then
    Exit;
  Result := IsolatedParseMarker(Body, Mode, MarkedProfile, Host, AppDirMarked, MarkedPort);
end;

function IsolatedPathIsUnsafe(const Path: String): Boolean;
begin
  Result := IsolatedPathIsInside(Path, ExpandConstant('{win}')) or
            IsolatedPathIsInside(Path, ExpandConstant('{sys}')) or
            IsolatedPathIsInside(Path, ExpandConstant('{pf}')) or
            IsolatedPathIsInside(Path, ExpandConstant('{pf32}'));
end;

function IsolatedPathHitsLibrary(const Path: String; var Code: String): Boolean;
var
  NormalData, LegacyData, DesktopUoink, DesktopYoink: String;
begin
  Result := True;
  NormalData := ExpandConstant('{localappdata}\Uoink');
  LegacyData := ExpandConstant('{localappdata}\Yoink');
  DesktopUoink := ExpandConstant('{userdesktop}\Uoink');
  DesktopYoink := ExpandConstant('{userdesktop}\Yoink');
  if IsolatedPathIsInside(Path, NormalData) or IsolatedPathIsInside(NormalData, Path) then
  begin
    Code := 'isolated-profile-normal-data';
    Exit;
  end;
  if IsolatedPathIsInside(Path, LegacyData) or IsolatedPathIsInside(LegacyData, Path) then
  begin
    Code := 'isolated-profile-legacy-data';
    Exit;
  end;
  if IsolatedPathIsInside(Path, DesktopUoink) or IsolatedPathIsInside(DesktopUoink, Path) or
     IsolatedPathIsInside(Path, DesktopYoink) or IsolatedPathIsInside(DesktopYoink, Path) then
  begin
    Code := 'isolated-profile-normal-data';
    Exit;
  end;
  Result := False;
  Code := '';
end;

function IsolatedGuardPath(const Path, Kind: String): Boolean;
var
  LibraryCode, Resolved: String;
begin
  Result := False;
  if IsolatedPathLooksDeviceOrUnc(Path) then
  begin
    IsolatedAbort('isolated-path-unsupported: isolated ' + Kind + ' cannot be a device or UNC path');
    Exit;
  end;
  if IsolatedPathIsAmbiguous(Path) then
  begin
    IsolatedAbort('isolated-path-unsupported: isolated ' + Kind + ' has an ambiguous Windows path');
    Exit;
  end;
  if IsolatedExistingAncestorsHaveReparse(Path) then
  begin
    IsolatedAbort('isolated-path-reparse: isolated ' + Kind + ' refuses a reparse point in any existing ancestor');
    Exit;
  end;
  Resolved := IsolatedFinalPath(Path);
  if Resolved = '' then
  begin
    IsolatedAbort('isolated-path-unresolved: isolated ' + Kind + ' cannot verify its existing ancestor');
    Exit;
  end;
  if (Resolved <> '') and IsolatedPathLooksDeviceOrUnc(Resolved) then
  begin
    IsolatedAbort('isolated-path-unsupported: isolated ' + Kind + ' resolves to a device or UNC path');
    Exit;
  end;
  if (Resolved <> '') and IsolatedPathHitsLibrary(Resolved, LibraryCode) then
  begin
    IsolatedAbort(LibraryCode + ': isolated ' + Kind + ' resolves through an alias onto ordinary or legacy data');
    Exit;
  end;
  Result := True;
end;

function IsolatedValidateProfile(const Profile: String): Boolean;
var
  LibraryCode: String;
begin
  Result := False;
  if Profile = '' then
  begin
    IsolatedAbort('isolated-profile-missing: isolated mode requires /PROFILE=<absolute directory>');
    Exit;
  end;
  if IsolatedPathLooksDeviceOrUnc(Profile) then
  begin
    IsolatedAbort('isolated-path-unsupported: isolated /PROFILE cannot be a device or UNC path');
    Exit;
  end;
  if not IsolatedPathIsAbsolute(Profile) then
  begin
    IsolatedAbort('isolated-profile-relative: isolated /PROFILE must be an absolute directory');
    Exit;
  end;
  if not IsolatedGuardPath(Profile, '/PROFILE') then
    Exit;
  if IsolatedPathIsRootVolume(Profile) then
  begin
    IsolatedAbort('isolated-profile-root-volume: isolated /PROFILE cannot be a drive root');
    Exit;
  end;
  if IsolatedPathIsUnsafe(Profile) then
  begin
    IsolatedAbort('isolated-profile-unsafe: isolated /PROFILE cannot be a protected system path');
    Exit;
  end;
  if IsolatedPathHitsLibrary(Profile, LibraryCode) then
  begin
    IsolatedAbort(LibraryCode + ': isolated /PROFILE collides with ordinary or legacy data');
    Exit;
  end;
  if not DirExists(Profile) then
  begin
    IsolatedAbort('isolated-profile-not-found: isolated /PROFILE must already exist');
    Exit;
  end;
  Result := True;
end;

function IsolatedValidatePortValue(Port: Integer): Boolean;
begin
  Result := False;
  if Trim(ExpandConstant('{param:PORT}')) = '' then
  begin
    IsolatedAbort('isolated-port-missing: isolated mode requires /PORT=<loopback port>');
    Exit;
  end;
  if Port < 1 then
  begin
    IsolatedAbort('isolated-port-invalid: isolated /PORT must be an integer 1-65535');
    Exit;
  end;
  if Port > 65535 then
  begin
    IsolatedAbort('isolated-port-invalid: isolated /PORT must be an integer 1-65535');
    Exit;
  end;
  if Port = 5179 then
  begin
    IsolatedAbort('isolated-port-forbidden: isolated /PORT cannot be 5179');
    Exit;
  end;
  Result := True;
end;

function IsolatedValidateTargetDir(const AppDir: String): Boolean;
var
  Profile: String;
  Port: Integer;
  LibraryCode: String;
begin
  Result := False;
  if not IsolatedSetupRequested() then
  begin
    if IsolatedMarkerFileExists(AppDir) then
    begin
      IsolatedAbort('isolated-install-ordinary-reuse: ordinary setup refuses an isolated target before preparation');
      Exit;
    end;
    Result := True;
    Exit;
  end;
  Profile := IsolatedProfile();
  Port := IsolatedPort();
  if AppDir = '' then
  begin
    IsolatedAbort('isolated-install-app-relative: isolated /DIR must be an absolute directory');
    Exit;
  end;
  if IsolatedPathLooksDeviceOrUnc(AppDir) then
  begin
    IsolatedAbort('isolated-path-unsupported: isolated /DIR cannot be a device or UNC path');
    Exit;
  end;
  if not IsolatedPathIsAbsolute(AppDir) then
  begin
    IsolatedAbort('isolated-install-app-relative: isolated /DIR must be an absolute directory');
    Exit;
  end;
  if not IsolatedGuardPath(AppDir, '/DIR') then
    Exit;
  if IsolatedPathIsRootVolume(AppDir) then
  begin
    IsolatedAbort('isolated-profile-root-volume: isolated /DIR cannot be a drive root');
    Exit;
  end;
  if IsolatedPathIsUnsafe(AppDir) then
  begin
    IsolatedAbort('isolated-profile-unsafe: isolated /DIR cannot be a protected system path');
    Exit;
  end;
  if IsolatedPathHitsLibrary(AppDir, LibraryCode) then
  begin
    IsolatedAbort('isolated-install-ordinary-reuse: isolated /DIR collides with ordinary or legacy data');
    Exit;
  end;
  if IsolatedSamePath(AppDir, ExpandConstant('{localappdata}\Uoink')) then
  begin
    IsolatedAbort('isolated-install-ordinary-reuse: isolated /DIR cannot be the ordinary install directory');
    Exit;
  end;
  if IsolatedSamePath(AppDir, Profile) or IsolatedPathIsInside(AppDir, Profile) or IsolatedPathIsInside(Profile, AppDir) then
  begin
    IsolatedAbort('isolated-profile-conflict: isolated /PROFILE cannot be the install directory');
    Exit;
  end;
  if IsolatedMarkerFileExists(AppDir) then
  begin
    if not IsolatedMarkerWellFormed(AppDir) then
    begin
      IsolatedAbort('isolated-install-marker-mismatch: existing isolated-install.json is damaged');
      Exit;
    end;
    if not IsolatedMarkerExact(AppDir, Profile, Port) then
    begin
      IsolatedAbort('isolated-install-marker-mismatch: existing isolated-install.json does not match /PROFILE and /PORT');
      Exit;
    end;
  end
  else if FileExists(AddBackslash(AppDir) + 'server.py') then
  begin
    IsolatedAbort('isolated-install-ordinary-reuse: refusing to treat an ordinary installation as isolated');
    Exit;
  end;
  Result := True;
end;

function IsolatedValidateDeclaredInputs(): Boolean;
var
  ExplicitDir: String;
begin
  Result := False;
  if (not IsolatedSingleSwitch('ISOLATED', True)) or
     (not IsolatedSingleSwitch('PROFILE', True)) or
     (not IsolatedSingleSwitch('PORT', True)) or
     (not IsolatedSingleSwitch('DIR', True)) then
  begin
    IsolatedAbort('isolated-argument-invalid: isolated mode requires one value each for /ISOLATED, /PROFILE, /PORT and /DIR');
    Exit;
  end;
  if not IsolatedValidateProfile(IsolatedProfile()) then
    Exit;
  if not IsolatedValidatePortValue(IsolatedPort()) then
    Exit;
  ExplicitDir := IsolatedExplicitDir();
  if ExplicitDir <> '' then
  begin
    if not IsolatedValidateTargetDir(ExplicitDir) then
      Exit;
  end;
  if FileExists(AddBackslash(IsolatedProfile()) + 'runtime-identity.json') then
  begin
    IsolatedAbort('isolated-running-requires-stop: owned isolated helper still recorded as running; run the isolated stop command first');
    Exit;
  end;
  Result := True;
end;

function InitializeSetup(): Boolean;
begin
  Result := False;
  IsolatedErrorText := '';
  if IsolatedRequestPresent() then
  begin
    if not IsolatedSetupRequested() then
    begin
      IsolatedAbort('isolated-argument-invalid: isolated mode requires /ISOLATED=1; missing or contradictory isolated parameters refuse ordinary setup');
      Exit;
    end;
    if IsolatedCountSwitch('ISOLATED') > 1 then
    begin
      IsolatedAbort('isolated-argument-invalid: duplicate /ISOLATED is contradictory');
      Exit;
    end;
    if not IsolatedCloseSwitchesValid() then
      Exit;
    Result := IsolatedValidateDeclaredInputs();
    Exit;
  end;
  Result := True;
end;

function LegacyYoinkPresent(): Boolean;
begin
  Result := DirExists(ExpandConstant('{localappdata}\Yoink'));
end;

function MutedColor(): TColor;
begin
  if IsDarkInstallMode() then Result := C_MUTED_DARK else Result := C_MUTED_LIGHT;
end;

function BodyColor(): TColor;
begin
  if IsDarkInstallMode() then Result := C_CREAM_TEXT else Result := C_INK_TEXT;
end;

function IsUpdateInstall(): Boolean;
begin
  Result := WizardForm.PrevAppDir <> '';
end;

function ActionCaption(): String;
begin
  { Isolated installs never skip the folder, options and ready pages, so the
    Welcome button leads to Next there, like a ticked customize box. }
  if CustomizeChosen or IsolatedInstall() then
    Result := SetupMessage(msgButtonNext)
  else if IsUpdateInstall() then
    Result := 'Update'
  else
    Result := SetupMessage(msgButtonInstall);
end;

procedure SizeNextButtonToCaption(const Cap: String); forward;

procedure CustomizeBoxClick(Sender: TObject);
begin
  CustomizeChosen := CustomizeBox.Checked;
  SizeNextButtonToCaption(ActionCaption());
end;

{ Lay out the stock Welcome page: icon, title, one line of copy, meta line and
  the customize box, all positioned with ScaleX/ScaleY so 125 and 150 percent
  display scaling never clip anything. }
procedure BuildWelcomePage();
var
  Page: TWizardPage;
  W, Left: Integer;
begin
  Left := ScaleX(48);
  W := WizardForm.WelcomePage.ClientWidth - Left * 2;
  WizardForm.WizardBitmapImage.Left := Left;
  WizardForm.WizardBitmapImage.Top := ScaleY(40);
  WizardForm.WizardBitmapImage.Width := ScaleX(80);
  WizardForm.WizardBitmapImage.Height := ScaleY(80);
  WizardForm.WelcomeLabel1.SetBounds(Left, ScaleY(140), W, ScaleY(44));
  WizardForm.WelcomeLabel1.Font.Name := 'Segoe UI';
  WizardForm.WelcomeLabel1.Font.Size := 24;
  WizardForm.WelcomeLabel1.Font.Style := [fsBold];
  WizardForm.WelcomeLabel2.SetBounds(Left, ScaleY(196), W, ScaleY(50));
  WizardForm.WelcomeLabel2.Font.Name := 'Segoe UI';
  WizardForm.WelcomeLabel2.Font.Size := 11;

  MetaLabel := TNewStaticText.Create(WizardForm);
  MetaLabel.Parent := WizardForm.WelcomePage;
  MetaLabel.AutoSize := False;
  MetaLabel.WordWrap := True;
  MetaLabel.SetBounds(Left, ScaleY(254), W, ScaleY(36));
  MetaLabel.Font.Name := 'Segoe UI';
  MetaLabel.Font.Size := 9;
  MetaLabel.Font.Color := MutedColor();
  MetaLabel.Caption := 'Version {#AppVersion}. Installs for your account only. ' +
    'No admin rights needed.';

  CustomizeBox := TNewCheckBox.Create(WizardForm);
  CustomizeBox.Parent := WizardForm.WelcomePage;
  CustomizeBox.SetBounds(Left, ScaleY(300), W, ScaleY(20));
  CustomizeBox.Caption := 'Choose the install folder and shortcuts';
  CustomizeBox.Checked := False;
  CustomizeBox.OnClick := @CustomizeBoxClick;
  { Isolated installs always show every page, so the box would do nothing. }
  CustomizeBox.Visible := not IsolatedInstall();
end;

{ Same layout on the stock Finished page, applied each time it is shown so the
  height of the (word-wrapped) text is measured at the real width. }
procedure LayoutFinishedPage();
var
  Left, W: Integer;
begin
  Left := ScaleX(48);
  W := WizardForm.FinishedPage.ClientWidth - Left * 2;
  WizardForm.WizardBitmapImage2.Left := Left;
  WizardForm.WizardBitmapImage2.Top := ScaleY(40);
  WizardForm.WizardBitmapImage2.Width := ScaleX(80);
  WizardForm.WizardBitmapImage2.Height := ScaleY(80);
  WizardForm.FinishedHeadingLabel.SetBounds(Left, ScaleY(140), W, ScaleY(44));
  WizardForm.FinishedHeadingLabel.Font.Name := 'Segoe UI';
  WizardForm.FinishedHeadingLabel.Font.Size := 24;
  WizardForm.FinishedHeadingLabel.Font.Style := [fsBold];
  WizardForm.FinishedLabel.Left := Left;
  WizardForm.FinishedLabel.Top := ScaleY(196);
  WizardForm.FinishedLabel.Width := W;
  WizardForm.FinishedLabel.Font.Name := 'Segoe UI';
  WizardForm.FinishedLabel.Font.Size := 11;
  WizardForm.RunList.Left := Left;
  WizardForm.RunList.Width := W;
  WizardForm.RunList.Top := WizardForm.FinishedLabel.Top + WizardForm.FinishedLabel.Height + ScaleY(20);
end;

procedure BuildMigratePage();
begin
  // Keep legacy-folder details out of visible installer copy. The real
  // migration source path remains in logs and code, but the wizard text needs
  // to pass the strict user-facing brand audit.
  //
  // IN-12: anchor this after wpSelectDir, not wpReady, so the expectation-
  // setting note appears BEFORE the user commits on Ready. Anchoring it to
  // wpReady put another page of prose after the Install click. The page is
  // pure copy (migration itself runs on the helper's first boot), so its
  // position has no functional effect on the migration.
  MigratePage := CreateCustomPage(wpSelectDir, 'Migrating your previous install',
    'Your videos, settings and API key come with you.');
  MigrateText := TNewStaticText.Create(MigratePage);
  MigrateText.Parent := MigratePage.Surface;
  MigrateText.AutoSize := False;
  MigrateText.Left := 0;
  MigrateText.Top := 0;
  MigrateText.Width := MigratePage.SurfaceWidth;
  MigrateText.Height := MigratePage.SurfaceHeight;
  MigrateText.WordWrap := True;
  MigrateText.Caption :=
    'Uoink found a previous install on this PC.' + #13#10#13#10 +
    'The first time Uoink starts, it copies your saved videos, settings and ' +
    'Anthropic API key from the previous install. Nothing is moved or deleted ' +
    'until a verified copy exists. Your old files stay in place for 7 days as a ' +
    'safety net, then they are removed automatically.' + #13#10#13#10 +
    'If something can''t be copied, nothing is lost. Your old files stay where ' +
    'they are, and you can enter your Anthropic API key again in Uoink Settings ' +
    'any time.';
end;

procedure InitializeWizard();
begin
  { Geometry only. Never capture a button caption here: Inno has not set one yet
    (it reads "*") and restoring it later put "*" on Next, Install and Finish. }
  DefaultNextLeft := WizardForm.NextButton.Left;
  DefaultNextWidth := WizardForm.NextButton.Width;
  BuildWelcomePage();
  BuildMigratePage();
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  { Keep the page hidden while allowing an explicit /GROUP for isolation.
    DisableProgramGroupPage=yes would ignore that command-line argument. }
  if PageID = wpSelectProgramGroup then
    Result := True;
  { One-click install: unless "Choose the install folder and shortcuts" is
    ticked on the Welcome page, skip folder, tasks and ready. The defaults
    apply, the same as clicking through them. Isolated mode keeps every page
    it had. }
  if (not CustomizeChosen) and (not IsolatedInstall()) and
     ((PageID = wpSelectDir) or (PageID = wpSelectTasks) or (PageID = wpReady)) then
    Result := True;
  if (PageID = MigratePage.ID) and ((not LegacyYoinkPresent()) or IsolatedInstall()) then
    Result := True;
  { Skipping wpPreparing does not disable Restart Manager: Inno never calls
    ShouldSkipPage for that page. Isolated mode requires the documented
    /NOCLOSEAPPLICATIONS /NORESTARTAPPLICATIONS switches instead.
    RegisterExtraCloseApplicationsResources only adds resources. }
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  if IsolatedSetupRequested() then
  begin
    if not SetPreviousData(PreviousDataKey, 'Isolated', '1') then
      RaiseException('isolated-persistence-failed: could not persist Isolated');
    if not SetPreviousData(PreviousDataKey, 'Profile', IsolatedProfile()) then
      RaiseException('isolated-persistence-failed: could not persist Profile');
    if not SetPreviousData(PreviousDataKey, 'Port', IntToStr(IsolatedPort())) then
      RaiseException('isolated-persistence-failed: could not persist Port');
    if not SetPreviousData(PreviousDataKey, 'AppDir', ExpandConstant('{app}')) then
      RaiseException('isolated-persistence-failed: could not persist AppDir');
  end;
end;

procedure RegisterExtraCloseApplicationsResources;
begin
  if IsolatedInstall() then
    Exit;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpSelectDir then
    Result := IsolatedValidateTargetDir(WizardDirValue);
end;

function IsolatedOwnedStop(const AppDir: String): Boolean;
var
  PythonExe, Script: String;
  ResultCode: Integer;
  Executed: Boolean;
begin
  Result := False;
  PythonExe := AddBackslash(AppDir) + 'python\python.exe';
  Script := AddBackslash(AppDir) + 'uoink_install_isolation.py';
  if (not FileExists(PythonExe)) or (not FileExists(Script)) then
  begin
    Log('isolated uninstall: owned stop launch failed; python or isolation script missing');
    Exit;
  end;
  Executed := Exec(
    PythonExe,
    '"' + Script + '" --isolated-stop --isolated-from-install-dir "' + AppDir + '"',
    AppDir,
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode);
  if not Executed then
  begin
    Log('isolated uninstall: owned stop Exec failed');
    Exit;
  end;
  if ResultCode <> 0 then
  begin
    Log('isolated uninstall: owned stop exited ' + IntToStr(ResultCode));
    Exit;
  end;
  Result := True;
end;

function UnregisterHelperRecovery(Preview: Boolean): Boolean;
var
  ResultCode: Integer;
  Params: String;
begin
  Params :=
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{app}\scripts\install-watchdog.ps1') + '" -InstallDir "' +
    ExpandConstant('{app}') + '" -Mode Unregister';
  if Preview then Params := Params + ' -WhatIf';
  ResultCode := -1;
  Result := Exec('powershell.exe', Params, ExpandConstant('{app}'),
    SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := Result and (ResultCode = 0);
  if not Result then
    SuppressibleMsgBox('Uoink could not remove login startup. Close Task Scheduler and try uninstalling again.',
      mbInformation, MB_OK, IDOK);
end;

function RepairForUninstall(): Boolean; forward;

function InitializeUninstall(): Boolean;
var
  AppDir, IsolatedFlag, PersistedProfile, PersistedPort, PersistedAppDir: String;
  MarkerExists: Boolean;
begin
  Result := False;
  AppDir := ExpandConstant('{app}');
  IsolatedFlag := GetPreviousData('Isolated', '');
  PersistedProfile := GetPreviousData('Profile', '');
  PersistedPort := GetPreviousData('Port', '');
  PersistedAppDir := GetPreviousData('AppDir', '');
  MarkerExists := IsolatedMarkerFileExists(AppDir);

  if (CompareText(Trim(IsolatedFlag), '1') <> 0) and (not MarkerExists) then
  begin
    (* Read-only preflight. Declining confirmation must leave startup intact. *)
    if UnregisterHelperRecovery(True) then
      Result := RepairForUninstall();
    Exit;
  end;

  (* Isolated or ambiguous uninstall: never fall back to ordinary stop-server.bat.
     UninstallRun nonzero exit does not gate deletion, so owned stop runs here. *)
  if IsolatedExistingAncestorsHaveReparse(AppDir) or IsolatedPathLooksDeviceOrUnc(AppDir) then
  begin
    IsolatedUninstallAbort('isolated-path-reparse: isolated uninstall refuses a reparse, device or UNC app directory before stop or deletion');
    Exit;
  end;

  if CompareText(Trim(IsolatedFlag), '1') <> 0 then
  begin
    IsolatedUninstallAbort('isolated-install-ordinary-reuse: refusing to adopt an ordinary uninstall as isolated, and refusing ordinary stop against an isolated marker');
    Exit;
  end;

  if (PersistedProfile = '') or (PersistedPort = '') or (PersistedAppDir = '') then
  begin
    IsolatedUninstallAbort('isolated-install-marker-mismatch: persisted isolated uninstall evidence is incomplete');
    Exit;
  end;

  if not IsolatedSamePath(PersistedAppDir, AppDir) then
  begin
    IsolatedUninstallAbort('isolated-install-marker-mismatch: persisted app directory differs; refusing deletion');
    Exit;
  end;

  if not MarkerExists then
  begin
    IsolatedUninstallAbort('isolated-install-marker-missing: isolated-install.json disappeared; refusing deletion');
    Exit;
  end;

  if not IsolatedMarkerWellFormed(AppDir) then
  begin
    IsolatedUninstallAbort('isolated-install-marker-mismatch: isolated-install.json is damaged; refusing deletion');
    Exit;
  end;

  if not IsolatedMarkerExact(AppDir, PersistedProfile, StrToIntDef(PersistedPort, -1)) then
  begin
    IsolatedUninstallAbort('isolated-install-marker-mismatch: isolated-install.json does not match persisted profile and port');
    Exit;
  end;

  if not RepairForUninstall() then
    Exit;

  if not IsolatedOwnedStop(AppDir) then
  begin
    IsolatedUninstallAbort('isolated-stop-failed: owned isolated stop failed or returned nonzero; refusing deletion');
    Exit;
  end;

  Result := True;
end;

(* Updating without a half-installed result.

   Copying over the installed files one by one stops half way when a program
   has one of them open, and Inno's rollback does not bring back files it has
   already replaced. AI apps restart uoink_mcp.py from the installed Python as
   soon as it stops, so that is common. An update works like this instead:

   1. [Files] copies the new version to {app}\.new-version. The installed
      version is untouched and keeps running, whatever stops the copy.
   2. After the last file, setup checks the copy, looks for a program that is in
      the way, and writes {app}\.update-journal: every file that will move. Only
      then does it stop the helper.
   3. Each old file moves to {app}\.old-version\<n>, each new file to its place.
      Windows allows a rename while a program runs from the file or has it loaded.
      Files that start Uoink leave first and come back last.
   4. Renaming the journal to .update-finished is the commit. Until then, any stop
      is undone, by this run or by the next one. After it, any stop is completed.

   {app} is also the data folder, so files move one at a time, by name, and folders
   never do. Setup's own files are the ones the last install put there: its
   .installed-files list, or Inno's uninstall log for older versions. A file that
   is not on it but has the name of a new one belongs to a person. It moves to
   {app}\kept-files\<n> and nothing ever deletes it. So where a file lies always
   says whose it is, even if setup is ended half way.

   A journal line is a kind and a name: "=" replaces one of setup's files, "K" one
   that is not, "+" is a new name and "-" goes away. "|" adds the new file's size and
   time, which a rename keeps and which tell it from any other file. *)
const
  JOURNAL = '.update-journal';       { the swap has begun }
  UNDOING = '.update-undo';          { it is being undone, and may not stop anything any more }
  FINISHED = '.update-finished';     { the new version is in place }
  RESTART = '.update-restart';       { an update stopped the helper, and it has not answered since }
  OWN_FOLDER = '\.made-by-setup';
  RESTORED = 0;
  FILES_MISSING = 1;                 { a file is gone, most likely removed by a security program }
  FILES_STUCK = 2;                   { run setup again when no program uses them }
  JOURNAL_DAMAGED = 3;

procedure StartInstalledHelper(); forward;

function AppPath(const Name: String): String;
begin
  if AppRoot = '' then
    Result := ExpandConstant('{app}\') + Name
  else
    Result := AppRoot + Name;
end;

function ProgramDir(Param: String): String;
begin
  if UpdatingInstall then
    Result := ExpandConstant('{app}\.new-version')
  else
    Result := ExpandConstant('{app}');
end;

function FlushFileBuffers(Handle: Integer): Integer;
external 'FlushFileBuffers@kernel32.dll stdcall';

function MoveFileEx(Source, Dest: String; Flags: Integer): Boolean;
external 'MoveFileExW@kernel32.dll stdcall';

type
  TWindowsMessage = record
    Window, Kind, WParam, LParam, Time, X, Y: Integer;
  end;

function PeekMessage(var Found: TWindowsMessage; Window, First, Last, Remove: Integer): Integer;
external 'PeekMessageW@user32.dll stdcall';

{ Windows calls a window that does not look for messages for 5 seconds "not responding". }
procedure StillAlive(Step: Integer);
var
  Found: TWindowsMessage;
begin
  if Step mod 200 = 0 then
    PeekMessage(Found, 0, 0, 0, 0);
end;

{ Text files setup relies on end in a line with the hash of everything before it. }
function ReadCheckedFile(const Path: String; Lines: TStringList): Boolean;
var
  Saved, Body, Last: AnsiString;
  I: Integer;
begin
  Lines.Clear;
  Result := LoadStringFromFile(Path, Saved);
  if not Result then
    Exit;
  I := Length(Saved) - 2;
  while (I > 0) and (Saved[I] <> #10) do
    I := I - 1;
  Body := Copy(Saved, 1, I);
  Last := Copy(Saved, I + 1, Length(Saved));
  Result := Last = 'end ' + GetSHA256OfString(Body) + #13#10;
  if Result then
    Lines.Text := Utf8Decode(Body)
  else
    Log('Update: ' + Path + ' is damaged');
end;

{ False when the file is not on disk in full. }
function WriteCheckedFile(const Path: String; Lines: TStringList): Boolean;
var
  Body: AnsiString;
  Back: TStringList;
  Handle: Integer;
begin
  Body := Utf8Encode(Lines.Text);
  Result := SaveStringToFile(Path + '.tmp', Body + 'end ' + GetSHA256OfString(Body) + #13#10, False);
  if Result then
  begin
    Handle := IsolatedWinCreateFile(Path + '.tmp', $40000000, 7, 0, 3, 0, 0);  { GENERIC_WRITE, open existing }
    Result := Handle <> -1;
    if Result then
    begin
      Result := FlushFileBuffers(Handle) <> 0;
      IsolatedWinCloseHandle(Handle);
    end;
  end;
  if Result then
  begin
    Back := TStringList.Create;
    Result := ReadCheckedFile(Path + '.tmp', Back) and (Back.Text = Lines.Text);
    Back.Free;
  end;
  Result := Result and MoveFileEx(Path + '.tmp', Path, 9);  { replace it, and wait for the disk }
  if not Result then
  begin
    DeleteFile(Path + '.tmp');
    Log('Update: could not write ' + Path);
  end;
end;

{ Names in lists are relative to the install folder and stay inside it. }
function PlainName(const Name: String): Boolean;
begin
  Result := (Name <> '') and (Copy(Name, 1, 1) <> '\') and (Pos(':', Name) = 0) and (Pos('/', Name) = 0) and
    (Pos('..\', Name) = 0) and (CompareText(Name, 'topics.json') <> 0);
end;

function BeforeBar(const Line: String): String;
begin
  Result := Line;
  if Pos('|', Line) > 0 then
    Result := Copy(Line, 1, Pos('|', Line) - 1);
end;

function AfterBar(const Line: String): String;
begin
  Result := '';
  if Pos('|', Line) > 0 then
    Result := Copy(Line, Pos('|', Line) + 1, Length(Line));
end;

{ The parts of a journal line. }
function LineKind(const Line: String): String;
begin
  Result := Copy(Line, 1, 1);
end;

function LineName(const Line: String): String;
begin
  Result := BeforeBar(Copy(Line, 2, Length(Line)));
end;

function ParentFolder(const Name: String): String;
begin
  Result := RemoveBackslashUnlessRoot(ExtractFilePath(Name));
end;

{ Size and time. Empty when it is not a file. }
function FileIdentity(const Path: String): String;
var
  Found: TFindRec;
  Size: Int64;
begin
  Result := '';
  if FindFirst(Path, Found) then
  begin
    if (Found.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then
    begin
      Size := Found.SizeHigh;
      Size := Size * 65536 * 65536 + Found.SizeLow;
      Result := IntToStr(Size) + ',' + IntToStr(Found.LastWriteTime.dwHighDateTime) + ',' +
        IntToStr(Found.LastWriteTime.dwLowDateTime);
    end;
    FindClose(Found);
  end;
end;

{ A link in a program folder would lead setup to somebody else's files. }
function IsLink(const Folder: String): Boolean;
var
  Attributes: Integer;
begin
  Attributes := IsolatedWinGetFileAttributes(Folder);
  Result := (Attributes <> -1) and ((Attributes and $400) <> 0);
end;

{ True when the folder and those above it, up to the install folder, are no links. }
function PlainFolder(Name: String): Boolean;
begin
  Result := True;
  while Result and (Name <> '') do
  begin
    Result := not IsLink(AppPath(Name));
    Name := ParentFolder(Name);
  end;
end;

procedure RemoveEmptyFolders(Name: String);
begin
  while (Name <> '') and RemoveDir(AppPath(Name)) do
    Name := ParentFolder(Name);
end;

{ Rename, waiting while a program has the file open without sharing. One swap or
  undo waits 15 seconds in total. Never replaces a file. }
function MoveFile(const Source, Dest: String): Boolean;
begin
  ForceDirectories(ExtractFileDir(AppPath(Dest)));
  Result := RenameFile(AppPath(Source), AppPath(Dest));
  while (not Result) and (MoveRetriesLeft > 0) do
  begin
    MoveRetriesLeft := MoveRetriesLeft - 1;
    Sleep(250);
    Result := RenameFile(AppPath(Source), AppPath(Dest));
  end;
  if not Result then
  begin
    if BlockedPath = '' then
      BlockedPath := AppPath(Source);
    Log('Update: could not move ' + AppPath(Source));
  end;
end;

{ True when it is gone. A program can keep it for a moment. }
function Discard(const Name: String): Boolean;
var
  I: Integer;
begin
  I := 0;
  while FileExists(AppPath(Name)) and not DeleteFile(AppPath(Name)) and (I < 20) do
  begin
    Sleep(250);
    I := I + 1;
  end;
  Result := not FileExists(AppPath(Name));
end;

{ For a file that is not one setup knows. }
function KeepFile(const Name, Number: String): Boolean;
var
  Dest: String;
begin
  Dest := 'kept-files\' + Number + '\' + Name;
  while FileExists(AppPath(Dest)) do
    Dest := Dest + '~';
  Result := MoveFile(Name, Dest);
  if Result then
    Log('Update: kept ' + AppPath(Dest));
end;

{ These can start Uoink's code. The launchers fall back to another Python. }
function StartsUoink(const Name: String): Boolean;
begin
  Result := (CompareText(Name, 'python\python.exe') = 0) or (CompareText(Name, 'python\pythonw.exe') = 0) or
    (CompareText(Name, 'uoink') = 0) or (CompareText(Name, 'uoink.cmd') = 0) or
    (CompareText(Name, 'cli\uoink') = 0) or (CompareText(Name, 'cli\uoink.cmd') = 0);
end;

function BackupOf(const Kind, Name, Number: String): String;
begin
  if Kind = 'K' then
    Result := 'kept-files\' + Number + '\' + Name
  else
    Result := '.old-version\' + Number + '\' + Name;
end;

function JournalValue(Lines: TStringList; const Name: String): String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to 3 do
    if (I < Lines.Count) and (Pos(Name + '=', Lines[I]) = 1) then
      Result := Copy(Lines[I], Length(Name) + 2, Length(Lines[I]));
end;

{ The first 4 lines are the format, id, number and "files". }
function ReadJournal(const Name: String; Lines: TStringList): Boolean;
var
  I: Integer;
begin
  Result := ReadCheckedFile(AppPath(Name), Lines) and (Lines.Count >= 4);
  if Result then
    Result := (Lines[0] = 'uoink-update 1') and (Lines[3] = 'files') and
      (StrToIntDef(JournalValue(Lines, 'number'), 0) > 0);
  for I := 4 to Lines.Count - 1 do
    if Result then
      Result := (Lines[I] <> '') and (Pos(LineKind(Lines[I]), '=K+-') > 0) and PlainName(LineName(Lines[I]));
end;

{ The new file leaves the place of an old one. Never into staging: Inno's rollback
  empties that. }
function UndoNewFile(const Name, Number: String): Boolean;
var
  Dest: String;
begin
  Dest := '.old-version\' + Number + '\.undone\' + Name;
  while FileExists(AppPath(Dest)) do
    Dest := Dest + '~';
  Result := MoveFile(Name, Dest);
end;

{ Reads only what lies where, so it can be stopped and run again at any point. }
function UndoLine(const Line, Number: String): Integer;
var
  Kind, Name, Backup, Expected, Installed: String;
begin
  Result := RESTORED;
  Kind := LineKind(Line);
  Name := LineName(Line);
  Expected := AfterBar(Line);
  Backup := BackupOf(Kind, Name, Number);
  if StartsUoink(Name) and (Expected <> '') and (FileIdentity(AppPath(Name + '.new')) = Expected) then
    if not UndoNewFile(Name + '.new', Number) then
      Result := FILES_STUCK;
  if Kind = '+' then
  begin
    if FileIdentity(AppPath(Name)) = Expected then
      if not UndoNewFile(Name, Number) then
        Result := FILES_STUCK;
    Exit;
  end;
  if not FileExists(AppPath(Backup)) then
  begin
    { No backup copy: the installed file is still, or again, the old one. }
    if not FileExists(AppPath(Name)) then
    begin
      Log('Update: nothing left to restore ' + Name);
      Result := FILES_MISSING;
    end;
    Exit;
  end;
  Installed := FileIdentity(AppPath(Name));
  if Installed <> '' then
  begin
    if (Kind <> '-') and (Installed = Expected) then
    begin
      if not UndoNewFile(Name, Number) then
        Result := FILES_STUCK;
    end
    else if not KeepFile(Name, Number) then
      Result := FILES_STUCK;
  end;
  if Result = RESTORED then
  begin
    if not MoveFile(Backup, Name) then
      Result := FILES_STUCK
    else if Kind = 'K' then
      RemoveEmptyFolders(ParentFolder(Backup));
  end;
end;

{ Files that start Uoink come back only when everything they need did. }
function UndoSwap(Lines: TStringList): Integer;
var
  I, Pass, One: Integer;
  Number: String;
begin
  Result := RESTORED;
  Number := JournalValue(Lines, 'number');
  MoveRetriesLeft := 60;
  for Pass := 1 to 2 do
    if (Pass = 1) or (Result <> FILES_STUCK) then
      for I := 4 to Lines.Count - 1 do
      begin
        StillAlive(I);
        if StartsUoink(LineName(Lines[I])) = (Pass = 2) then
        begin
          One := UndoLine(Lines[I], Number);
          if One > Result then
            Result := One;
        end;
      end;
end;

{ .new-version and .old-version hold copies of setup's own files. OWN_FOLDER inside says
  that setup made them. Someone can have a folder of their own with that name. }
procedure RemoveOwnFolder(const Name: String);
begin
  if not FileExists(AppPath(Name + OWN_FOLDER)) then
    Exit;
  DelTree(AppPath(Name), True, True, True);
  { A program can still use a file in it. A later run removes the rest. }
  if DirExists(AppPath(Name)) then
    SaveStringToFile(AppPath(Name + OWN_FOLDER), 'uoink', False);
end;

function MakeOwnFolder(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := True;
  if DirExists(AppPath(Name)) and not FileExists(AppPath(Name + OWN_FOLDER)) then
  begin
    I := 1;
    while DirExists(AppPath('kept-files\' + IntToStr(I))) do
      I := I + 1;
    ForceDirectories(AppPath('kept-files\' + IntToStr(I)));
    Result := RenameFile(AppPath(Name), AppPath('kept-files\' + IntToStr(I) + '\' + Name));
    Log('Update: moved a folder that setup did not make to kept-files');
  end;
  if Result then
    Result := ForceDirectories(AppPath(Name)) and SaveStringToFile(AppPath(Name + OWN_FOLDER), 'uoink', False);
end;

{ The list of setup's files replaces the old one. False while a program holds it: the
  new version works, and the record stays so that the next run of setup tries again. }
function PublishList(): Boolean;
var
  I: Integer;
begin
  Result := not FileExists(AppPath('.installed-files.new'));
  for I := 1 to 20 do
    if not Result then
    begin
      Result := MoveFileEx(AppPath('.installed-files.new'), AppPath('.installed-files'), 9);
      if not Result then
        Sleep(250);
    end;
  if not Result then
    Log('Update: a program holds .installed-files');
end;

{ The record of a finished update goes when nothing is left to do. Without one, the
  new list belongs to an update that never began. }
function DiscardFinished(): Boolean;
begin
  if FileExists(AppPath(FINISHED)) then
    Result := PublishList()
  else
    Result := Discard('.installed-files.new');
  if Result then
    Result := Discard(FINISHED);
end;

{ After the commit. Running it again completes what is left. }
function FinishSwap(Lines: TStringList): Integer;
var
  I: Integer;
  Name: String;
  Missing: Boolean;
begin
  Result := RESTORED;
  Missing := False;
  MoveRetriesLeft := 60;
  for I := 4 to Lines.Count - 1 do
  begin
    Name := LineName(Lines[I]);
    if StartsUoink(Name) and (LineKind(Lines[I]) <> '-') then
      if FileIdentity(AppPath(Name + '.new')) = AfterBar(Lines[I]) then
      begin
        if FileExists(AppPath(Name)) then
          if not KeepFile(Name, JournalValue(Lines, 'number')) then
            Result := FILES_STUCK;
        if not MoveFile(Name + '.new', Name) then
          Result := FILES_STUCK;
      end
      else if not FileExists(AppPath(Name)) then
      begin
        Log('Update: the new ' + Name + ' is gone');
        Missing := True;
      end;
  end;
  PublishList();
  if (Result = RESTORED) and Missing then
    Result := FILES_MISSING
  else if Result = RESTORED then
  begin
    RemoveOwnFolder('.new-version');
    RemoveOwnFolder('.old-version');
    if DirExists(AppPath('.old-version')) then
      Log('Update: a program still uses files of the old version. A later update removes them.');
  end;
end;

procedure ReleaseStopLock();
begin
  if StopLock = nil then
    Exit;
  StopLock.Free;
  StopLock := nil;
  DeleteFile(AppPath('.update-stopping'));
end;

{ upgrade_prep.ps1 holds this while it stops programs, even when setup is gone. }
function TakeStopLock(): Boolean;
var
  I: Integer;
begin
  I := 0;
  while (StopLock = nil) and (I < 120) do
  begin
    try
      StopLock := TFileStream.Create(AppPath('.update-stopping'), fmCreate);
    except
      Sleep(500);
    end;
    I := I + 1;
  end;
  Result := StopLock <> nil;
end;

{ Brings the folder back to one whole version: the old one before the commit, the new
  one after it. Only for the setup or uninstaller that holds the update lock. }
function RecoverUpdate(): Integer;
var
  Lines: TStringList;
begin
  Result := RESTORED;
  Lines := TStringList.Create;
  try
    if FileExists(AppPath(FINISHED)) then
    begin
      if not ReadJournal(FINISHED, Lines) then
        Result := JOURNAL_DAMAGED
      else
      begin
        Result := FinishSwap(Lines);
        if Result = RESTORED then
          Log('Update: the new version is in place');
      end;
    end
    else if FileExists(AppPath(JOURNAL)) or FileExists(AppPath(UNDOING)) then
    begin
      if not TakeStopLock() then
      begin
        Result := FILES_STUCK;
        Exit;
      end;
      { From here on a stop script that is still starting has no permission. }
      if FileExists(AppPath(JOURNAL)) then
        if not RenameFile(AppPath(JOURNAL), AppPath(UNDOING)) then
        begin
          Result := FILES_STUCK;
          Exit;
        end;
      if not ReadJournal(UNDOING, Lines) then
        Result := JOURNAL_DAMAGED
      else
      begin
        Result := UndoSwap(Lines);
        if Result <> FILES_STUCK then
        begin
          Log('Update: the previous version is back in place');
          DeleteFile(AppPath('.installed-files.new'));
          RemoveOwnFolder('.old-version');
        end;
      end;
    end;
  finally
    Lines.Free;
  end;
end;

{ Runs upgrade_prep.ps1 in one of its extra modes. -1: it did not run. }
function RunPrepScript(const Params: String): Integer;
begin
  Result := -1;
  try
    if not FileExists(ExpandConstant('{tmp}\upgrade_prep.ps1')) then
      ExtractTemporaryFile('upgrade_prep.ps1');
    if not Exec('powershell.exe', '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
      ExpandConstant('{tmp}\upgrade_prep.ps1') + '" -InstallDir "' + ExpandConstant('{app}') + '" ' + Params,
      ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, Result) then
      Result := -1;
  except
    Log('Update: could not run upgrade_prep.ps1 ' + Params);
  end;
end;

function StopPermission(): String;
begin
  Result := ' -StopLock "' + AppPath('.update-stopping') + '" -Record "' + AppPath(JOURNAL) + '" -UpdateId ' + UpdateId;
end;

{ Isolated setups never stop a process. }
function StopInstalledPython(): Boolean;
begin
  Result := IsolatedInstall();
  if not Result then
    Result := RunPrepScript('-SweepOnly' + StopPermission()) = 0;
end;

{ Who, apart from Uoink itself, has one of these files open? Empty: nobody, or unknown. }
function WhoHolds(Paths: TStringList): String;
var
  Answer: AnsiString;
begin
  Result := '';
  if SaveStringToFile(ExpandConstant('{tmp}\held-files.txt'), Utf8Encode(Paths.Text), False) then
    if RunPrepScript('-HoldersOf "' + ExpandConstant('{tmp}\held-files.txt') + '" -OutFile "' +
      ExpandConstant('{tmp}\file-holders.txt') + '"') = 0 then
      if LoadStringFromFile(ExpandConstant('{tmp}\file-holders.txt'), Answer) then
        Result := Utf8Decode(Answer);
  if Pos(#13#10, Result) > 0 then
  begin
    BlockedPath := Copy(Result, 1, Pos(#13#10, Result) - 1);
    Result := Trim(Copy(Result, Pos(#13#10, Result) + 2, Length(Result)));
  end;
end;

function BlockedMessage(Who: String): String;
begin
  if Who = '' then
    Who := 'Claude, Codex, Cursor and any other app connected to Uoink';
  Result := 'Another program is using one of Uoink''s files:' + #13#10 + BlockedPath + #13#10#13#10 +
    'Close ' + Who + ', then run the update again.';
end;

procedure ReleaseUninstallLogs();
var
  I: Integer;
begin
  for I := 0 to GetArrayLength(UninstallLogs) - 1 do
    IsolatedWinCloseHandle(UninstallLogs[I]);
  SetArrayLength(UninstallLogs, 0);
end;

{ An uninstaller opens its log for itself alone. While setup reads it, none can start. }
function HoldUninstallLogs(): Boolean;
var
  Found: TFindRec;
  Handle: Integer;
begin
  Result := True;
  ReleaseUninstallLogs();
  if FindFirst(AppPath('unins???.dat'), Found) then
  try
    repeat
      Handle := IsolatedWinCreateFile(AppPath(Found.Name), $80000000, 1, 0, 3, 0, 0);
      if Handle = -1 then
        Result := False
      else
      begin
        SetArrayLength(UninstallLogs, GetArrayLength(UninstallLogs) + 1);
        UninstallLogs[GetArrayLength(UninstallLogs) - 1] := Handle;
      end;
    until not FindNext(Found);
  finally
    FindClose(Found);
  end;
end;

procedure ReleaseUpdateLock();
begin
  ReleaseStopLock();
  ReleaseUninstallLogs();
  if UpdateLock = nil then
    Exit;
  DeleteFile(AppPath('.update-stopping'));  { upgrade_prep.ps1 leaves it }
  UpdateLock.Free;
  UpdateLock := nil;
  DeleteFile(UpdateLockPath);
end;

{ Windows gives this file to one setup or uninstaller at a time and frees it if that dies. }
function TakeUpdateLock(): Boolean;
begin
  ReleaseUpdateLock();
  AppRoot := ExpandConstant('{app}\');
  UpdateLockPath := AppPath('.update-lock');
  try
    UpdateLock := TFileStream.Create(UpdateLockPath, fmCreate);
  except
    UpdateLock := nil;
  end;
  Result := UpdateLock <> nil;
end;

function RecoveryMessage(State: Integer): String;
begin
  if State = JOURNAL_DAMAGED then
    Result := 'An earlier update was cut off and its record in ' + ExpandConstant('{app}') +
      ' is damaged. Setup changed nothing. Your library is not affected.'
  else
    Result := 'An earlier update was cut off and setup cannot complete the repair while a program uses Uoink''s files. ' +
      'Restart Windows, then run setup again. Your library is not affected.';
end;

{ payload.txt: every file this setup installs, and its size. }
function LoadPayload(): Boolean;
var
  I: Integer;
begin
  if Payload = nil then
  begin
    Payload := TStringList.Create;
    try
      ExtractTemporaryFile('payload.txt');
      ReadCheckedFile(ExpandConstant('{tmp}\payload.txt'), Payload);
    except
      Log('Update: could not read payload.txt');
    end;
    PayloadNames := TStringList.Create;
    PayloadNames.Sorted := True;
    for I := 0 to Payload.Count - 1 do
      PayloadNames.Add(BeforeBar(Payload[I]));
  end;
  Result := Payload.Count > 0;
end;

function AnyProgramFile(): Boolean;
var
  I: Integer;
begin
  Result := False;
  if DirExists(ExpandConstant('{app}')) then
    for I := 0 to PayloadNames.Count - 1 do
      if not Result then
        Result := FileExists(AppPath(PayloadNames[I]));
end;

{ Returns the message to stop with, or an empty string when the way is clear. }
function PrepareUpdate(): String;
var
  State: Integer;
begin
  Result := '';
  ReleaseUpdateLock();  { a second try, perhaps for another folder }
  AppRoot := ExpandConstant('{app}\');
  BlockedPath := '';
  if not LoadPayload() then
  begin
    Result := 'This copy of setup is damaged. Download it again.';
    Exit;
  end;
  UpdatingInstall := FileExists(AppPath(JOURNAL)) or FileExists(AppPath(UNDOING)) or
    FileExists(AppPath(FINISHED)) or AnyProgramFile();
  if not UpdatingInstall then
    Exit;
  if not TakeUpdateLock() then
  begin
    Result := 'Another Uoink setup is already updating this folder, or setup cannot write to it. ' +
      'Let the other setup finish, then try again.';
    Exit;
  end;
  State := RecoverUpdate();
  if State >= FILES_STUCK then
  begin
    Result := RecoveryMessage(State);
    Exit;
  end;
  { A version that is back whole can run during the copy. }
  if FileExists(AppPath(RESTART)) and (State = RESTORED) then
    StartInstalledHelper();
  ReleaseStopLock();
  { An old record next to a new one would describe the wrong files. }
  if not (Discard(UNDOING) and DiscardFinished()) then
  begin
    Result := RecoveryMessage(FILES_STUCK);
    Exit;
  end;
  RemoveOwnFolder('.new-version');
  RemoveOwnFolder('.old-version');
  if DirExists(AppPath('.new-version')) or not MakeOwnFolder('.new-version') or not MakeOwnFolder('.old-version') then
    Result := 'A program is using files in ' + AppPath('.new-version') + ' or .old-version, or setup cannot write there. ' +
      'Restart Windows, then run setup again.'
  else if not HoldUninstallLogs() then
    Result := 'Uoink''s uninstaller is open. Close it, then run setup again.';
end;

(* Stop the old helper so the new one can bind its port. Keep setup markers
   across upgrades. The helper uses the old splash marker to recognize an
   established install.

   Note: this block + the ones below use Pascal's other comment delimiter
   instead of the house brace style because Inno's Pascal Script does NOT
   nest comments, and the bodies below need to reference literal Inno
   constants whose names embed brace characters. *)
function StopPreviousHelper(): String;
var
  ScriptPath: string;
  RestartMarker: string;
  FreshInstall: Boolean;
  ResultCode: Integer;
  Executed: Boolean;
  AppDir: String;
  Params: String;
begin
  Result := '';
  AppDir := ExpandConstant('{app}');
  (* No helper files yet: a fresh install. The silent start treats it like
     the default-checked finish page box. *)
  FreshInstall := (not FileExists(AppDir + '\uoink_supervisor.py')) and (not FileExists(AppDir + '\server.py'));
  RestartMarker := ExpandConstant('{tmp}\uoink-helper-restart.txt');
  (* In an update the note outlives setup, until the helper answers again. *)
  if UpdatingInstall then
    Params := StopPermission() + ' -RestartMarker "' + AppPath(RESTART) + '"'
  else
    Params := ' -RestartMarker "' + RestartMarker + '"';

  (* dontcopy file -- ExtractTemporaryFile pulls it into {tmp} the first
     time we call it. ScriptPath then resolves to that {tmp} location. *)
  try
    ExtractTemporaryFile('upgrade_prep.ps1');
  except
    Log('PrepareToInstall: ExtractTemporaryFile(upgrade_prep.ps1) failed');
    Result := 'Uoink setup could not prepare the upgrade. Close Uoink and run setup again.';
    Exit;
  end;

  ScriptPath := ExpandConstant('{tmp}\upgrade_prep.ps1');
  if FileExists(ScriptPath) then
  begin
    ResultCode := -1;
    Executed := Exec(
      'powershell.exe',
      '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + ScriptPath + '" -InstallDir "' + ExpandConstant('{app}') + '"' + Params,
      ExpandConstant('{tmp}'),
      SW_HIDE,
      ewWaitUntilTerminated,
      ResultCode);
    Log('PrepareToInstall: upgrade_prep.ps1 exited with code ' + IntToStr(ResultCode));
    if (not Executed) or (ResultCode <> 0) then
    begin
      Result := 'Uoink setup could not stop the previous helper. Close Uoink or restart Windows, then run setup again. Details are in your Temp folder as uoink-upgrade-prep.log.';
      Exit;
    end;
  end else
  begin
    Result := 'Uoink setup is missing its upgrade preparation script. Download setup again.';
    Exit;
  end;

  (* The script writes the marker only when the old helper was answering
     before the script stopped it. An earlier update that was cut off can
     have left one too. A first install that was cut off counts as fresh. *)
  if UpdatingInstall then
    HelperStartWanted := FreshInstall or FileExists(AppPath(RESTART))
  else
    HelperStartWanted := FreshInstall or FileExists(RestartMarker);
  if HelperStartWanted then
    Log('PrepareToInstall: a silent install starts the helper after setup');
end;

function NewPythonStarts(const Name: String): Boolean;
var
  ResultCode: Integer;
begin
  Result := Exec(AppPath('.new-version\python\' + Name), '-B -c "import ssl, sqlite3"',
    ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0);
  if not Result then
    Log('Update: the new ' + Name + ' did not start');
end;

{ The files the last install put here. Empty when nothing says so: then none are setup's. }
function InstalledFiles(): TStringList;
var
  Lines: TStringList;
  I: Integer;
  FromLog: Boolean;
begin
  Result := TStringList.Create;
  Result.Sorted := True;
  Lines := TStringList.Create;
  FromLog := not ReadCheckedFile(AppPath('.installed-files'), Lines);
  for I := 0 to Lines.Count - 1 do
    if PlainName(Lines[I]) then
      Result.Add(Lines[I]);
  Lines.Clear;
  { "*" marks Inno's own logs. They move away with the version they would remove. }
  if RunPrepScript('-InstalledNames "' + GetInstallAppId('') + '" -OutFile "' + ExpandConstant('{tmp}\installed-names.txt') + '"') = 0 then
    ReadCheckedFile(ExpandConstant('{tmp}\installed-names.txt'), Lines)
  else
    Log('Update: Inno''s uninstall log could not be read');
  for I := 0 to Lines.Count - 1 do
    if (Copy(Lines[I], 1, 1) = '*') or (FromLog and PlainName(Lines[I])) then
      Result.Add(Lines[I]);
  Lines.Free;
  Log('Update: ' + IntToStr(Result.Count) + ' installed files are setup''s');
end;

function BundledModelFile(const Name: String): Boolean;
begin
  Result := (Pos('models\whisper-bundled\', Lowercase(Name)) = 1) or
    (Pos('models\embed-bundled\', Lowercase(Name)) = 1);
end;

{ Lists every file that will move, and the files that are setup's afterwards. }
function PlanSwap(Lines, NewList: TStringList): Boolean;
var
  Owned: TStringList;
  I: Integer;
  Name, Folder, LastFolder, Identity, Kind: String;
begin
  Result := False;
  Owned := InstalledFiles();
  try
    for I := 0 to Owned.Count - 1 do
      if Copy(Owned[I], 1, 1) = '*' then
        Lines.Add('-' + Copy(Owned[I], 2, Length(Owned[I])));
    LastFolder := '?';
    for I := 0 to Payload.Count - 1 do
    begin
      StillAlive(I);
      Name := BeforeBar(Payload[I]);
      Identity := FileIdentity(AppPath('.new-version\' + Name));
      if Copy(Identity, 1, Pos(',', Identity) - 1) <> AfterBar(Payload[I]) then
      begin
        Log('Update: not copied in full: ' + Name);
        UpdateFailure := 'The new version was not copied in full (' + Name + '). The disk may be full, or a security ' +
          'program may have removed a file. Check both, then run the update again.';
        Exit;
      end;
      Folder := ParentFolder(Name);
      if DirExists(AppPath(Name)) or
         ((Folder <> LastFolder) and (FileExists(AppPath(Folder)) or not PlainFolder(Folder))) then
      begin
        UpdateFailure := 'Something else is in the place of one of Uoink''s files or folders: ' + AppPath(Name) + #13#10 +
          'Move it away, then run the update again.';
        Exit;
      end;
      LastFolder := Folder;
      if not FileExists(AppPath(Name)) then
        Kind := '+'
      else if Owned.IndexOf(Name) >= 0 then
        Kind := '='
      else
        Kind := 'K';
      Lines.Add(Kind + Name + '|' + Identity);
      NewList.Add(Name);
    end;
    { A bundled model is replaced, never merged: another revision must not leave its
      files. Setup leaves other files that Uoink no longer has, as it always did. }
    for I := 0 to Owned.Count - 1 do
      if (Copy(Owned[I], 1, 1) <> '*') and (PayloadNames.IndexOf(Owned[I]) < 0) and FileExists(AppPath(Owned[I])) then
      begin
        if BundledModelFile(Owned[I]) and PlainFolder(ParentFolder(Owned[I])) then
          Lines.Add('-' + Owned[I])
        else
          NewList.Add(Owned[I]);
      end;
    Result := True;
  finally
    Owned.Free;
  end;
end;

{ Opening with DELETE access is what a rename needs. }
function CanMove(const Path: String): Boolean;
var
  Handle: Integer;
begin
  Handle := IsolatedWinCreateFile(Path, $00010000, 7, 0, 3, 0, 0);
  Result := Handle <> -1;
  if Result then
    IsolatedWinCloseHandle(Handle);
end;

{ Before anything stops: is a program other than Uoink's own in the way? }
function NobodyInTheWay(Lines: TStringList): Boolean;
var
  Held: TStringList;
  I: Integer;
  Name, Who: String;
begin
  Held := TStringList.Create;
  if FileExists(AppPath('.installed-files')) then
    if not CanMove(AppPath('.installed-files')) then
      Held.Add(AppPath('.installed-files'));
  for I := 4 to Lines.Count - 1 do
  begin
    StillAlive(I);
    Name := LineName(Lines[I]);
    if (LineKind(Lines[I]) <> '+') and (Pos('unins', Name) <> 1) then
      if not CanMove(AppPath(Name)) then
        Held.Add(AppPath(Name));
    if LineKind(Lines[I]) <> '-' then
      if not CanMove(AppPath('.new-version\' + Name)) then
        Held.Add(AppPath('.new-version\' + Name));
  end;
  { Many are only open for a moment. }
  if Held.Count > 0 then
    Sleep(1000);
  for I := Held.Count - 1 downto 0 do
    if CanMove(Held[I]) then
      Held.Delete(I);
  Who := '';
  if Held.Count > 0 then
    Who := WhoHolds(Held);
  Result := Who = '';
  if not Result then
    UpdateFailure := BlockedMessage(Who);
  Held.Free;
end;

{ One old file out of the way. }
function MoveOldFile(const Line, Number: String): Boolean;
var
  Name: String;
begin
  Name := LineName(Line);
  Result := (LineKind(Line) = '+') or not FileExists(AppPath(Name));
  if not Result then
    Result := MoveFile(Name, BackupOf(LineKind(Line), Name, Number));
end;

{ One new file into place. }
function MoveNewFile(const Line, Number: String): Boolean;
var
  Name, Dest: String;
begin
  Result := True;
  if LineKind(Line) = '-' then
    Exit;
  Name := LineName(Line);
  Dest := Name;
  if StartsUoink(Name) then
    Dest := Name + '.new';
  { Someone can have saved a file there since setup looked. }
  if FileExists(AppPath(Dest)) then
    Result := KeepFile(Dest, Number);
  if Result then
    Result := MoveFile('.new-version\' + Name, Dest);
end;

{ Moves every old file out and every new one in. False: UpdateFailure or BlockedPath says why. }
function MoveFiles(Lines: TStringList; const Number: String): Boolean;
var
  I, Pass: Integer;
  Name: String;
begin
  Result := True;
  MoveRetriesLeft := 60;
  { Inno's logs first: an uninstaller that opened one in this moment stops the update here. }
  ReleaseUninstallLogs();
  for I := 4 to Lines.Count - 1 do
    if Result and (Pos('-unins', Lines[I]) = 1) then
      Result := MoveOldFile(Lines[I], Number);
  if not Result then
    Exit;
  if not IsolatedInstall() then
  begin
    UpdateFailure := StopPreviousHelper();
    Result := UpdateFailure = '';
  end;
  { Nothing can start Uoink again after the first pass. uoink_mcp.py keeps files of
    the bundled Python open, so stop what still runs before the rest. }
  for Pass := 1 to 2 do
  begin
    for I := 4 to Lines.Count - 1 do
    begin
      StillAlive(I);
      if Result and (StartsUoink(LineName(Lines[I])) = (Pass = 1)) then
        Result := MoveOldFile(Lines[I], Number);
    end;
    if Result and (Pass = 1) then
    begin
      Result := StopInstalledPython();
      if not Result then
        UpdateFailure := 'Setup could not stop Uoink. Restart Windows, then run the update again.';
    end;
  end;
  for I := 4 to Lines.Count - 1 do
  begin
    StillAlive(I);
    if Result then
      Result := MoveNewFile(Lines[I], Number);
  end;
  { The last look before the commit. After it there is no way back. }
  for I := 4 to Lines.Count - 1 do
  begin
    StillAlive(I);
    Name := LineName(Lines[I]);
    if StartsUoink(Name) then
      Name := Name + '.new';
    if Result and (LineKind(Lines[I]) <> '-') then
      if FileIdentity(AppPath(Name)) <> AfterBar(Lines[I]) then
      begin
        UpdateFailure := 'The new ' + LineName(Lines[I]) + ' disappeared. If a security program removed it, allow Uoink, ' +
          'then run the update again.';
        Result := False;
      end;
  end;
end;

procedure TrySwap();
var
  Lines, NewList, Held: TStringList;
  I: Integer;
begin
  WizardForm.StatusLabel.Caption := 'Checking the new version...';
  Lines := TStringList.Create;
  NewList := TStringList.Create;
  try
    NewList.Sorted := True;
    { A security program can remove or block a new python.exe. }
    if not (NewPythonStarts('python.exe') and NewPythonStarts('pythonw.exe')) then
    begin
      UpdateFailure := 'The new version''s Python did not start. If a security program blocked it, allow Uoink, ' +
        'then run the update again.';
      Exit;
    end;
    I := 1;
    while DirExists(AppPath('.old-version\' + IntToStr(I))) or DirExists(AppPath('kept-files\' + IntToStr(I))) do
      I := I + 1;
    UpdateId := GetDateTimeString('yyyymmddhhnnss', #0, #0) + IntToStr(Random(1000000000));
    Lines.Add('uoink-update 1');
    Lines.Add('id=' + UpdateId);
    Lines.Add('number=' + IntToStr(I));
    Lines.Add('files');
    if not PlanSwap(Lines, NewList) then
      Exit;
    if not NobodyInTheWay(Lines) then
      Exit;
    if not (WriteCheckedFile(AppPath('.installed-files.new'), NewList) and WriteCheckedFile(AppPath(JOURNAL), Lines)) then
    begin
      UpdateFailure := 'Setup could not write to ' + ExpandConstant('{app}') + '. The disk may be full. ' +
        'Check it, then run the update again.';
      Exit;
    end;

    WizardForm.StatusLabel.Caption := 'Switching to the new version...';
    if not MoveFiles(Lines, IntToStr(I)) then
    begin
      if UpdateFailure = '' then
      begin
        Held := TStringList.Create;
        Held.Add(BlockedPath);
        UpdateFailure := BlockedMessage(WhoHolds(Held));
        Held.Free;
      end;
      Exit;
    end;
    { The commit. No new code could run before it. }
    if MoveFileEx(AppPath(JOURNAL), AppPath(FINISHED), 8) then
      SwapFinished := RecoverUpdate() = RESTORED;
  finally
    Lines.Free;
    NewList.Free;
  end;
end;

{ Leaving with Abort makes Inno remove what it copied. DeinitializeSetup brings back
  the installed version. Any other error would let Inno offer to skip this step. }
procedure SwapInNewVersion();
begin
  try
    TrySwap();
  except
    Log('Update: ' + GetExceptionMessage);
  end;
  if not SwapFinished then
    Abort;
end;

{ Folder of the last [Files] entry. Setup also asks for it before the copy. }
function SwappedProgramDir(Param: String): String;
begin
  if UpdatingInstall and CopyStarted and not SwapFinished then
    SwapInNewVersion();
  Result := ExpandConstant('{app}');
end;

{ An uninstall starts with one whole version, not the two a cut-off update leaves. }
function RepairForUninstall(): Boolean;
var
  Failure: String;
  State: Integer;
begin
  Failure := '';
  if not TakeUpdateLock() then
    Failure := 'Uoink''s setup is running. Let it finish, then uninstall again.'
  else
  begin
    State := RecoverUpdate();
    if State >= FILES_STUCK then
      Failure := RecoveryMessage(State)
    else if not (Discard(UNDOING) and DiscardFinished()) then
      Failure := RecoveryMessage(FILES_STUCK);
    ReleaseStopLock();
  end;
  Result := Failure = '';
  if not Result then
  begin
    ReleaseUpdateLock();
    Log(Failure);
    SuppressibleMsgBox(Failure, mbInformation, MB_OK, IDOK);
  end;
end;

procedure DeinitializeUninstall();
begin
  ReleaseUpdateLock();
  { Someone answered No after a repair. }
  if FileExists(AppPath(RESTART)) and FileExists(AppPath('uoink_supervisor.py')) then
    StartInstalledHelper();
end;

{ The end of the names Python gives its caches here, such as .cpython-313.pyc. }
function CacheEnding(Names: TStringList): String;
var
  I: Integer;
  Name: String;
begin
  Result := '';
  for I := 0 to Names.Count - 1 do
  begin
    Name := Lowercase(Names[I]);
    if (Pos('python\python3', Name) = 1) and (Name <> 'python\python3.dll') and (ExtractFileExt(Name) = '.dll') then
      Result := '.cpython-' + Copy(Name, 14, Length(Name) - 17) + '.pyc';
  end;
end;

{ Uninstall: the files on setup's own list, what Python cached for them, and folders
  that are empty then. Nothing else, wherever it lies. }
procedure RemoveInstalledFiles();
var
  Names: TStringList;
  I: Integer;
  Name, Cache: String;
begin
  Names := TStringList.Create;
  if ReadCheckedFile(AppPath('.installed-files'), Names) then
  begin
    Cache := CacheEnding(Names);
    for I := 0 to Names.Count - 1 do
    begin
      Name := Names[I];
      if PlainName(Name) and PlainFolder(ParentFolder(Name)) then
      begin
        DeleteFile(AppPath(Name));
        if (Cache <> '') and (CompareText(ExtractFileExt(Name), '.py') = 0) and
           not IsLink(AppPath(ExtractFilePath(Name) + '__pycache__')) then
        begin
          DeleteFile(AppPath(ExtractFilePath(Name) + '__pycache__\' + ChangeFileExt(ExtractFileName(Name), '') + Cache));
          RemoveDir(AppPath(ExtractFilePath(Name) + '__pycache__'));
        end;
        RemoveEmptyFolders(ParentFolder(Name));
      end;
    end;
  end;
  Names.Free;
  DeleteFile(AppPath('.installed-files'));
  DeleteFile(AppPath(RESTART));
  RemoveOwnFolder('.new-version');
  RemoveOwnFolder('.old-version');
  ReleaseUpdateLock();
  RemoveDir(ExpandConstant('{app}'));
end;

procedure StartInstalledHelper();
var
  ResultCode: Integer;
  Params: String;
  Script: AnsiString;
begin
  if IsolatedInstall() then
    Exit;
  { An undone update can have brought back a version from before the supervisor (3.11)
    or before --quiet (3.13), which refuses to start with it. }
  Params := '"' + AppPath('uoink_supervisor.py') + '"';
  if not LoadStringFromFile(AppPath('uoink_supervisor.py'), Script) then
    Params := '"' + AppPath('server.py') + '"'
  else if Pos('--quiet', Script) > 0 then
    Params := Params + ' --quiet';
  Log('Update: pythonw.exe ' + Params);
  if Exec(AppPath('python\pythonw.exe'), Params, ExpandConstant('{app}'), SW_HIDE, ewNoWait, ResultCode) then
    Log('Update: started the installed helper again')
  else
    Log('Update: could not start the installed helper again');
end;

{ The version of the helper that answers now. Empty when none does. }
function HelperVersion(): String;
var
  Request: Variant;
begin
  Result := '';
  try
    Request := CreateOleObject('WinHttp.WinHttpRequest.5.1');
    Request.SetTimeouts(1000, 1000, 2000, 3000);
    Request.Open('GET', 'http://127.0.0.1:5179/health', False);
    Request.Send('');
    Result := Request.ResponseText;
    if Pos('"version": "', Result) = 0 then
      Result := ''
    else
    begin
      Result := Copy(Result, Pos('"version": "', Result) + 12, 40);
      Result := Copy(Result, 1, Pos('"', Result) - 1);
    end;
  except
    Result := '';
  end;
end;

{ True once the installed version answers. }
function HelperAnswers(Seconds: Integer): Boolean;
var
  Installed: AnsiString;
  I: Integer;
begin
  Result := IsolatedInstall();
  if Result or not LoadStringFromFile(AppPath('VERSION'), Installed) then
    Exit;
  for I := 1 to Seconds do
    if not Result then
    begin
      Result := HelperVersion() = Trim(String(Installed));
      { An old supervisor can have been in the way the first time. }
      if (I = 20) and not Result then
        StartInstalledHelper();
      if not Result then
        Sleep(1000);
      StillAlive(0);
    end;
  if Result then
    Log('Update: Uoink answers')
  else
    Log('Update: Uoink does not answer');
end;

{ The files are in place. Is the new version running? }
procedure CompleteUpdate();
var
  Copied: TStringList;
  I: Integer;
  Identity: String;
begin
  if not UpdatingInstall then
  begin
    AppRoot := ExpandConstant('{app}\');
    Copied := TStringList.Create;
    for I := 0 to Payload.Count - 1 do
    begin
      { Someone can have chosen to skip a file. }
      Identity := FileIdentity(AppPath(BeforeBar(Payload[I])));
      if Copy(Identity, 1, Pos(',', Identity) - 1) = AfterBar(Payload[I]) then
        Copied.Add(BeforeBar(Payload[I]));
    end;
    WriteCheckedFile(AppPath('.installed-files'), Copied);
    Copied.Free;
    Exit;
  end;
  if FileExists(AppPath(RESTART)) then
  begin
    { With a window, the box on the last page decides. }
    if not WizardSilent then
      Discard(RESTART)
    else if HelperAnswers(120) then
      Discard(RESTART)
    else
    begin
      ExitCode := 10;
      UpdateFailure := 'Uoink was updated, but it has not started yet. Open Uoink from the Start menu. ' +
        'If it does not open, run setup again.';
    end;
  end;
  DiscardFinished();
end;

function GetCustomSetupExitCode(): Integer;
begin
  Result := ExitCode;
end;

{ Inno's own MsgBox closes by itself here, before anyone can read it: it is a
  window of setup's, and setup is already quitting. }
function WindowsMessageBox(Owner: Integer; Text, Caption: String; Flags: Integer): Integer;
external 'MessageBoxW@user32.dll stdcall';

{ Runs on every way out of setup, after Inno has removed a stopped copy. A setup that
  does not hold the lock changes nothing: another one is at work here. }
procedure DeinitializeSetup();
var
  Failure: String;
  State: Integer;
  Prepared, Updated, Answers: Boolean;
begin
  Prepared := UpdateLock <> nil;
  State := RESTORED;
  Answers := True;
  Updated := False;
  if Prepared and not SetupFinished then
  begin
    Updated := FileExists(AppPath(FINISHED));
    State := RecoverUpdate();
    if State < FILES_STUCK then
    begin
      if FileExists(AppPath(RESTART)) then
      begin
        StartInstalledHelper();
        Answers := HelperAnswers(60);
        if Answers then
          Discard(RESTART);
      end;
      Discard(UNDOING);
      DiscardFinished();
      RemoveOwnFolder('.new-version');
      RemoveOwnFolder('.old-version');
    end;
  end;
  ReleaseUpdateLock();

  Failure := UpdateFailure;
  if SetupFinished then
  begin
    if ExitCode = 0 then
      Exit;
  end
  else if State >= FILES_STUCK then
    Failure := RecoveryMessage(State)
  else if Updated and (State = FILES_MISSING) then
    Failure := 'Some of Uoink''s new files disappeared. If a security program removed them, allow Uoink, then run setup again.'
  else if Updated then
    Failure := 'Uoink was updated, but setup stopped before its last steps. Run setup again to finish them.'
  else if Prepared and CopyStarted then
  begin
    if Failure = '' then
      Failure := 'Setup stopped before the new files were in place. If you did not cancel it, the disk may be full ' +
        'or a security program may have blocked a file. Check both, then run the update again.';
    Failure := 'Uoink was not updated. Your current version is still installed.' + #13#10#13#10 + Failure;
    if State = FILES_MISSING then
      Failure := Failure + #13#10#13#10 + 'Some of its files are missing, so it may not work until the update runs.'
    else if not Answers then
      Failure := Failure + #13#10#13#10 + 'It has not started yet. Open Uoink from the Start menu.';
  end
  else if not WizardSilent then
    Failure := '';  { the setup window already showed it }
  if Failure = '' then
    Exit;
  Log(Failure);
  { Update now runs setup with /SILENT /SUPPRESSMSGBOXES while someone watches,
    so this must show even then. npx and winget read the exit code: npx uses
    /VERYSILENT, winget that or /SP- /SILENT. }
  if not (IsolatedCmdSwitchPresent('VERYSILENT') or IsolatedCmdSwitchPresent('SP-')) then
    WindowsMessageBox(0, Failure, '{#AppName} Setup', $50010);  { OK, error icon, in front }
end;

function PrepareToInstallFiles(): String;
var
  AppDir: String;
begin
  Result := '';
  AppDir := ExpandConstant('{app}');
  (* Final chosen directory is valid here. InitializeSetup must not treat the
     default {app} as the target. Ordinary setup against an isolated target
     refuses before ordinary preparation. *)
  if not IsolatedValidateTargetDir(AppDir) then
  begin
    if IsolatedErrorText <> '' then
      Result := IsolatedErrorText
    else
      Result := 'isolated install refused: target directory failed validation';
    Exit;
  end;
  (* Isolated installs never probe 5179 or stop a helper by name/prefix.
     Revalidate close switches, declared inputs and path ancestors here. *)
  if IsolatedInstall() then
  begin
    if not IsolatedCloseSwitchesValid() then
    begin
      if IsolatedErrorText <> '' then
        Result := IsolatedErrorText
      else
        Result := 'isolated-close-applications-required: isolated mode requires /NOCLOSEAPPLICATIONS /NORESTARTAPPLICATIONS';
      Exit;
    end;
    if not IsolatedValidateDeclaredInputs() then
    begin
      if IsolatedErrorText <> '' then
        Result := IsolatedErrorText
      else
        Result := 'isolated install refused: declared inputs failed PrepareToInstall revalidation';
      Exit;
    end;
    Log('PrepareToInstall: isolated mode skips upgrade_prep.ps1');
    Result := PrepareUpdate();
    Exit;
  end;
  (* This also repairs an update that was cut off. *)
  Result := PrepareUpdate();
  (* An update leaves the helper running during the copy. SwapInNewVersion stops it. *)
  if (Result = '') and not UpdatingInstall then
    Result := StopPreviousHelper();
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  NeedsRestart := False;
  Result := PrepareToInstallFiles();
  UpdateFailure := Result;
end;

{ Agent PATH ownership is deliberately independent of the desktop task.
  /ISOLATED=1 and persisted isolated uninstalls NEVER read/write User PATH.
  Store raw entries, including empty ones, and query the value's type so an
  existing REG_EXPAND_SZ remains expandable and REG_SZ remains REG_SZ. }
function AgentRegOpenKey(Root: Integer; SubKey: String; Options, Access: Integer;
  var Key: Integer): Integer;
external 'RegOpenKeyExW@advapi32.dll stdcall';
function AgentRegQueryType(Key: Integer; ValueName: String; Reserved: Integer;
  var ValueType: Integer; Data: Integer; var Size: Integer): Integer;
external 'RegQueryValueExW@advapi32.dll stdcall';
function AgentRegCloseKey(Key: Integer): Integer;
external 'RegCloseKey@advapi32.dll stdcall';

function AgentReadPath(var Value: String; var ValueType: Integer): Boolean;
var
  Key, Size, Status: Integer;
begin
  Result := False;
  Value := '';
  ValueType := 2; { new PATH values use REG_EXPAND_SZ }
  Status := AgentRegOpenKey(HKCU, 'Environment', 0, $0001, Key);
  if Status = 2 then begin Result := True; Exit; end;
  if Status <> 0 then Exit;
  try
    Size := 0;
    Status := AgentRegQueryType(Key, 'Path', 0, ValueType, 0, Size);
    if Status = 2 then begin ValueType := 2; Result := True; Exit; end;
    if (Status <> 0) or ((ValueType <> 1) and (ValueType <> 2)) then Exit;
    Result := RegQueryStringValue(HKCU, 'Environment', 'Path', Value);
  finally
    AgentRegCloseKey(Key);
  end;
end;

function AgentWritePath(const Value: String; ValueType: Integer): Boolean;
begin
  if ValueType = 2 then
    Result := RegWriteExpandStringValue(HKCU, 'Environment', 'Path', Value)
  else
    Result := RegWriteStringValue(HKCU, 'Environment', 'Path', Value);
end;

function AgentExpandEnvironmentStrings(Source, Dest: String; Size: Integer): Integer;
external 'ExpandEnvironmentStringsW@kernel32.dll stdcall';

function AgentExpandedEntry(const Value: String): String;
var
  Size, Written: Integer;
begin
  Result := RemoveBackslash(RemoveQuotes(Trim(Value)));
  Size := AgentExpandEnvironmentStrings(Result, '', 0);
  if Size = 0 then RaiseException('Could not expand User PATH entry safely.');
  SetLength(Result, Size);
  Written := AgentExpandEnvironmentStrings(
    RemoveBackslash(RemoveQuotes(Trim(Value))), Result, Size);
  if (Written = 0) or (Written > Size) then
    RaiseException('Could not expand User PATH entry safely.');
  SetLength(Result, Written - 1);
end;

function AgentSameEntry(const Entry, Target: String): Boolean;
begin
  Result := CompareText(RemoveBackslash(RemoveQuotes(Trim(Entry))),
                        RemoveBackslash(RemoveQuotes(Trim(Target)))) = 0;
end;

function AgentFilterPath(const Value, Target: String; Remove: Boolean;
  var Found: Boolean): String;
var
  Start, I: Integer;
  Entry: String;
  First, Drop: Boolean;
begin
  Result := '';
  Found := False;
  First := True;
  Start := 1;
  for I := 1 to Length(Value) + 1 do
  begin
    if (I > Length(Value)) or (Value[I] = ';') then
    begin
      Entry := Copy(Value, Start, I - Start);
      { Only remove one owned exact entry, never a substring or prefix. }
      Drop := (not Found) and AgentSameEntry(Entry, Target);
      if Drop then Found := True;
      if not (Remove and Drop) then
      begin
        if not First then Result := Result + ';';
        Result := Result + Entry;
        First := False;
      end;
      Start := I + 1;
    end;
  end;
end;

procedure RemoveAgentPath(); forward;

procedure AddAgentPath();
var
  Value, Target, Marker, Ignored: String;
  Saved: AnsiString;
  ValueType: Integer;
  Found: Boolean;
begin
  if IsolatedInstall() then Exit;
  Marker := ExpandConstant('{app}\.uoink-agent-path');
  { Pre-release 3.10 builds owned bin. Remove that exact owned entry before
    replacing its marker with cli, even when the PATH task is deselected.
    Without a matching marker, a user's bin entry must stay untouched. }
  if LoadStringFromFile(Marker, Saved) then
    if AgentSameEntry(AgentExpandedEntry(Utf8Decode(Saved)), ExpandConstant('{app}\bin')) then
      RemoveAgentPath();
  if not WizardIsTaskSelected('agentpath') then Exit;
  if not AgentReadPath(Value, ValueType) then
    RaiseException('Could not read User PATH safely.');
  Target := ExpandConstant('{app}\cli');
  Ignored := AgentFilterPath(Value, Target, False, Found);
  if Found then Exit; { pre-existing entries are not owned by this installer }
  { Persist ownership before mutation; a failed registry write removes it. }
  if not SaveStringToFile(Marker, Utf8Encode(Target), False) then
    RaiseException('Could not record Uoink PATH ownership.');
  if Value = '' then Value := Target else Value := Value + ';' + Target;
  if not AgentWritePath(Value, ValueType) then
  begin
    DeleteFile(Marker);
    RaiseException('Could not add Uoink to User PATH.');
  end;
end;

procedure RemoveAgentPath();
var
  Value, Target, Marker, Updated: String;
  Saved: AnsiString;
  ValueType: Integer;
  Found: Boolean;
begin
  if IsolatedInstall() then Exit;
  if IsolatedMarkerFileExists(ExpandConstant('{app}')) then Exit;
  Marker := ExpandConstant('{app}\.uoink-agent-path');
  if not LoadStringFromFile(Marker, Saved) then Exit;
  Target := Utf8Decode(Saved);
  { Expand only to validate ownership. Filter with the raw marker so another
    entry with an equivalent environment-variable spelling stays untouched. }
  if not (AgentSameEntry(AgentExpandedEntry(Target), ExpandConstant('{app}\cli')) or
          AgentSameEntry(AgentExpandedEntry(Target), ExpandConstant('{app}\bin'))) then Exit;
  if not AgentReadPath(Value, ValueType) then
    RaiseException('Could not read User PATH safely for removal.');
  Updated := AgentFilterPath(Value, Target, True, Found);
  if Found and not AgentWritePath(Updated, ValueType) then
    RaiseException('Could not remove Uoink from User PATH.');
  DeleteFile(Marker);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    (* Confirmation has completed. Abort before deleting files if startup
       cannot be removed; UninstallRun exit codes alone cannot enforce this. *)
    if not IsolatedInstall() then
      if not UnregisterHelperRecovery(False) then Abort;
    RemoveAgentPath();
  end;
  if CurUninstallStep = usPostUninstall then
    RemoveInstalledFiles();
end;

procedure VerifyInstalledHelper();
var
  ResultCode: Integer;
  VerifyScript: String;
  VerifyParams: String;
  VerifyOk: Boolean;
begin
  Log('Post-install verification: checking bundled files without starting helper');
  VerifyScript := ExpandConstant('{app}\verify_install.ps1');
  VerifyParams :=
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    VerifyScript + '" -ExpectedVersion "{#AppVersion}"';
  VerifyOk := Exec(
    'powershell.exe',
    VerifyParams,
    ExpandConstant('{app}'),
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode);

  if (not VerifyOk) or (ResultCode <> 0) then
  begin
    Log('Post-install verification warning: files-only check failed with exit code ' + IntToStr(ResultCode));
    if UpdatingInstall then
    begin
      { Update now hides the box below. DeinitializeSetup shows this one. }
      ExitCode := 10;
      UpdateFailure := 'Uoink was updated, but setup could not verify every file. If a security program removed one, ' +
        'allow Uoink, then run setup again.';
      Exit;
    end;
    SuppressibleMsgBox(
      'Uoink is installed, but setup could not verify every bundled file.' +
      Chr(13) + Chr(10) + Chr(13) + Chr(10) +
      'You can still start Uoink. Details are in your Temp folder as uoink-install-verify.log.',
      mbInformation,
      MB_OK,
      IDOK);
    Exit;
  end;

  Log('Post-install verification: bundled files verified for {#AppVersion}');
end;

function WriteIsolatedMarker(): Boolean;
var
  MarkerPath, Body, AppDir: String;
begin
  AppDir := ExpandConstant('{app}');
  if IsolatedExistingAncestorsHaveReparse(AppDir) or IsolatedPathLooksDeviceOrUnc(AppDir) or
     IsolatedExistingAncestorsHaveReparse(IsolatedMarkerPath(AppDir)) then
  begin
    Result := False;
    Log('Post-install: refused isolated-install.json write through a reparse, device or UNC path');
    Exit;
  end;
  MarkerPath := IsolatedMarkerPath(AppDir);
  Body :=
    '{' + #13#10 +
    '  "mode": "isolated",' + #13#10 +
    '  "profile": "' + JsonEscape(IsolatedProfile()) + '",' + #13#10 +
    '  "port": ' + IntToStr(IsolatedPort()) + ',' + #13#10 +
    '  "host": "127.0.0.1",' + #13#10 +
    '  "app_dir": "' + JsonEscape(AppDir) + '"' + #13#10 +
    '}' + #13#10;
  if not SaveStringToFile(MarkerPath, Utf8Encode(Body), False) then
  begin
    Result := False;
    Log('Post-install: failed to write isolated-install.json');
    Exit;
  end;
  Result := IsolatedMarkerWellFormed(AppDir) and
            IsolatedMarkerExact(AppDir, IsolatedProfile(), IsolatedPort());
  if Result then
    Log('Post-install: wrote and verified isolated-install.json')
  else
    Log('Post-install: isolated-install.json persistence verification failed');
end;

(* [Run] Check for the silent-only helper start. Isolated installs never
   start an ordinary helper, and PrepareToInstall leaves the flag unset. *)
function SilentHelperStartWanted(): Boolean;
begin
  Result := HelperStartWanted and (not IsolatedInstall());
end;

procedure RegisterHelperRecovery();
var
  ResultCode: Integer;
begin
  if IsolatedInstall() then Exit;
  if not Exec('powershell.exe',
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{app}\scripts\install-watchdog.ps1') + '" -InstallDir "' +
    ExpandConstant('{app}') + '"', ExpandConstant('{app}'), SW_HIDE,
    ewWaitUntilTerminated, ResultCode) then
    ResultCode := -1;
  if ResultCode <> 0 then
    SuppressibleMsgBox('Uoink could not register crash recovery. Your previous login startup was retained. ' +
      'Run setup again to enable recovery.', mbInformation, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    CopyStarted := True;
  if CurStep = ssPostInstall then
  begin
    SetupFinished := True;
    if IsolatedInstall() then
    begin
      if not WriteIsolatedMarker() then
        RaiseException('isolated-install-marker-write-failed: could not write isolated-install.json');
    end;
    VerifyInstalledHelper();
    CompleteUpdate();
    RegisterHelperRecovery();
    AddAgentPath();
  end;
end;

{ Size the Next button to a caption we set ourselves (Install, Update, Next on
  the Welcome page).

  IN-04 hardening (button DPI/glyph safety):
    * The caption is plain ASCII, so it renders in every font at every code
      page with zero glyph or encoding risk.
    * The button auto-sizes to its caption via SizeNextButtonToCaption
      instead of a hand-computed ScaleX(112) magic width. Measuring the
      real caption in the real button font at the real DPI means the label
      can never be clipped at 125%/150% Windows display scaling, and the
      button never carries dead padding. It is anchored by its right edge so
      the layout matches Inno's stock Next placement. }
procedure SizeNextButtonToCaption(const Cap: String);
var
  Meas: TNewStaticText;
  W: Integer;
begin
  WizardForm.NextButton.Caption := Cap;
  { Measure the caption in the button's own font so the width is correct at
    whatever DPI the wizard is running under. TNewStaticText.AutoSize gives us
    the rendered run width without guessing. }
  Meas := TNewStaticText.Create(WizardForm);
  try
    Meas.Parent := WizardForm;
    Meas.Visible := False;
    Meas.AutoSize := True;
    Meas.Font.Name := WizardForm.NextButton.Font.Name;
    Meas.Font.Size := WizardForm.NextButton.Font.Size;
    Meas.Font.Style := WizardForm.NextButton.Font.Style;
    Meas.Caption := Cap;
    W := Meas.Width + ScaleX(28);   { room for the button's internal padding }
  finally
    Meas.Free;
  end;
  if W < DefaultNextWidth then
    W := DefaultNextWidth;          { never narrower than Inno's stock Next }
  WizardForm.NextButton.Width := W;
  { Keep the right edge where Inno's stock Next button sits. }
  WizardForm.NextButton.Left := (DefaultNextLeft + DefaultNextWidth) - W;
end;

function UpdateReadyMemo(
  Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  (* v2.2.1 fix, kept compiler-compatible for v3.0.0: ReadyLabel1 ends with
     "...dependencies in:" and [Messages] cannot expand {app}. The Ready page
     exposes this hook for runtime memo text, so put the chosen install path
     there instead of reaching into a compiler-specific WizardForm label. *)
  Result := ExpandConstant('{app}');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpWelcome then
  begin
    if IsUpdateInstall() then
      WizardForm.WelcomeLabel1.Caption := 'Update Uoink'
    else
      WizardForm.WelcomeLabel1.Caption := 'Install Uoink';
    SizeNextButtonToCaption(ActionCaption());
    WizardForm.BackButton.Visible := False;
  end else
  begin
    { Inno sets the caption for every other page itself. Only the geometry we
      changed on the Welcome page goes back. }
    WizardForm.NextButton.Width := DefaultNextWidth;
    WizardForm.NextButton.Left := DefaultNextLeft;
    if (CurPageID = MigratePage.ID) and (not CustomizeChosen) and (not IsolatedInstall()) then
      SizeNextButtonToCaption(ActionCaption());
    if CurPageID = wpInstalling then
      WizardForm.FilenameLabel.Visible := False;
    if CurPageID = wpFinished then
      LayoutFinishedPage();
  end;
end;
