# Installer And First-Run Surface Map

The Windows installer is built from `installer/uoink.iss` through `build.ps1`. The build script stages the app under `installer/staging`, regenerates wizard images (`generate_bitmaps.py`, PNG from `installer/app_icon.py`) and `uoink.ico` (`generate_icon.py`, same icon), rewrites `#define AppVersion`, then runs Inno Setup. After install, first-run setup moves through the local helper, splash window, tray, and dashboard.

## Installer Pages

Welcome:

- This is the stock Inno welcome page (`DisableWelcomePage=no`), laid out by `BuildWelcomePage()`: the app icon, the title ("Install Uoink", or "Update Uoink" when `WizardForm.PrevAppDir` is set), one line of copy, a quiet meta line with the version, and an unchecked "Choose the install folder and shortcuts" box.
- Everything is positioned with `ScaleX()` and `ScaleY()` so 125 percent and 150 percent display scaling do not clip it.
- The wizard follows the Windows light/dark setting (`WizardStyle=modern dynamic windows11 hidebevels`). Light mode uses the download page cream `#FFF4EC`, dark mode uses the app icon ink `#15110D`. Custom labels pick their color with `IsDarkInstallMode()`.
- The primary button reads Install (or Update). With the box unticked, `ShouldSkipPage()` skips the folder, tasks and ready pages, so the button goes straight to installing with the default tasks. Ticking the box turns the button into Next and the usual pages follow. Isolated mode keeps all of its pages.
- Back is hidden on this page. The Next button is sized from its measured caption (`SizeNextButtonToCaption`).
- Never restore a Next caption saved in `InitializeWizard`: Inno has not set one yet (it reads `*`), and restoring it put `*` on Next, Install and Finish. Inno sets its own caption on every other page.

Directory and Ready:

- These are stock Inno pages with Uoink copy from `[Messages]`, shown only when the customize box is ticked.
- `UpdateReadyMemo()` prints the chosen install path on the Ready page.

Migration:

- `BuildMigratePage()` creates a legacy-install note for machines with the old local folder. In the one-click flow its button reads Install (or Update) because the ready page is skipped.
- The page is anchored after `wpSelectDir`, so it appears before the Ready commit click, not after Install. Order for an upgrader: Welcome, Select dir, Migrate, Ready, Install.
- `ShouldSkipPage()` hides it on clean installs.
- The page is expectation-setting copy only. The migration itself runs on the helper's first boot, so the page position has no functional effect.

Finish:

- `LayoutFinishedPage()` gives the stock finish page the same layout as Welcome: icon, "Uoink is installed", two plain sentences, then the checkbox.
- The finish copy says what the setup window asks for first: a YouTube link. The browser button comes after.
- The checkbox reads `Open Uoink and save a first video`.
- The checked finish action starts `server.py` without `--show-dashboard`.
- The dashboard is not forced open from the installer finish page.

## Verification

`CurStepChanged(ssPostInstall)` calls `VerifyInstalledHelper()`.

That procedure runs `installer/verify_install.ps1` as a files-only check. It does not launch `pythonw.exe`, does not start `server.py`, and does not probe `/health` unless a caller passes `-ProbeHealth` to the PowerShell script.

Verification checks:

- `VERSION` matches the expected installer version.
- Required top-level modules exist in the installed app folder.
- Required defaults exist under `defaults`.

Failure state:

- Setup logs the warning.
- The user may see an informational warning with the log location.
- Setup never raises after files are already copied.

## First Run After Finish

When the user keeps `Open Uoink and save a first video` checked, Inno starts the helper once the wizard reaches the finish step.

Runtime order:

1. `server.py` starts the loopback helper.
2. The tray starts if pystray is available.
3. On a normal launch, the helper opens setup if the profile has no `.setup-complete` marker.
4. While that splash is visible, the regular ready toast is skipped.
5. The window takes the first library save, then checks the browser button and the AI connection. Open dashboard takes the user to the library.

This keeps first run to one primary window after the wizard closes.

## Splash Wrapper

`uoink_splash.py` hosts the local `/splash` page in a separate process, centered on the main display. The window stays available while the user works in the browser or AI client. When the button first reaches the helper while setup is waiting, the native host restores and shows the window once.

Closing the window or choosing **Skip for now** leaves unfinished setup available on the next normal launch. The helper writes `.setup-complete` after all three checks pass or the user chooses **Don't show setup again**. This marker survives version upgrades.

pywebview turns the WebView2 context menu off, so right-click > Paste did nothing in the first box a new person meets. `uoink_browser.allow_text_menu()` turns it back on before the first page loads, for this window and the dashboard. The pages keep it to text fields and selected text.

## Browser Guidance

Uoink is built and tested for Chrome. Edge and Brave may work, but are not tested.

To add the Uoink button in Chrome:

1. Open `chrome://extensions/` and turn on **Developer mode**.
2. Click **Load unpacked** and select the installed `extension` folder.
3. Open the puzzle-piece **Extensions** menu in the toolbar and pin **Uoink** so its button stays visible.

The native wrapper detects the default HTTPS browser on Windows through the `UrlAssociations\https\UserChoice` registry key. It maps common Chromium browsers to their extension pages:

- Microsoft Edge, `edge://extensions/`
- Chrome, `chrome://extensions/`
- Brave, `brave://extensions/`
- Vivaldi, `vivaldi://extensions/`
- Opera GX, `opera://extensions/`
- Arc, `arc://extensions/`

On macOS, setup asks NSWorkspace for the default HTTPS handler. If the default browser is unsupported, setup offers an installed Chromium browser. If none is detected, the user can copy the store link or extensions address.

## Splash HTML

The page gets a local token and polls `GET /setup/status` every two seconds. Its own same-origin token request leaves the extension check pending. Only a successful request from an allowed extension origin counts. Once verified, setup writes `.extension-loaded` and advances.

The first step is a paste box, so a first save needs no browser button. **Save it** asks `GET /detect` what the link is, then posts it to the route `/detect` names. Playlists and feeds are sent to the dashboard, because one paste there can mean many saves. While a save runs, the page reads its phase from `GET /jobs` (`live_captures`, matched by `capture_ref`). A failed save keeps the link in the box and says why. A queued save is followed by `GET /queue/status?pending_id=N`, which answers for that one row however it ended. The item it opens is the `item_id` in the save's own reply, or in its row's receipt, never one found by title or link. If the helper goes away mid-save, or the queue row is gone or names no item, setup looks for the video it asked for with `GET /setup/status?item=<id>`, which reads the index only. It says what it waits for and offers another link. Another save's progress or success never counts as this one's, and a link being typed or an error being read stays put while other saves run. When the first save lands, from the box, the browser button or the dashboard, the step holds on "It's in your library" with **Open it**, which opens the dashboard at `#item/<id>` and leaves setup open.

The save check reads the library index. Existing saves count, and skip the step. The AI step offers the installed clients, their setup actions and a question that names the latest save. Writing a configuration shows restart instructions. A successful client handshake over HTTP or stdio earns the connection check.

Local connection receipts live in `setup-status.json` alongside settings. The extension receipt contains its last-seen time and browser family. AI receipts contain the client name and last-seen time. Setup leaves optional Anthropic features in Settings.

## Tray Menu

`uoink_tray.py` owns the Windows tray menu.

The stop action appears once as `Quit Uoink`. It calls `_on_stop()`, hides the icon, stops pystray, and asks the helper to shut down.

## Wizard Art

`installer/generate_bitmaps.py` draws the wizard images from `installer/app_icon.py` (the uoink.app download-page icon) as transparent RGBA PNGs at 100, 125, 150 and 200 percent scale, in a light set and a dark set:

- `wizard-large-{100,125,150,200}.png` and `wizard-large-dark-{...}.png`: the icon on the Welcome and Finished pages.
- `wizard-small-{100,125,150,200}.png` and `wizard-small-dark-{...}.png`: the icon in the header of the inner pages.

The dark set gives the ink plate a thin rim so it doesn't vanish on the ink canvas. `installer/uoink.iss` references the light set in `WizardImageFile` and `WizardSmallImageFile` and the dark set in their `DynamicDark` twins. The PNGs are ignored in git because `build.ps1` regenerates them before Inno compiles.

## Regression Checks

`tests/test_u11_installer_overhaul.py` guards:

- post-install verification does not spawn UI
- verification is files-only by default
- install verification is non-fatal
- finish launch does not force the dashboard
- welcome labels are DPI-safe
- the fake step tracker stays gone
- first-run splash suppresses the ready toast
- multi-scale wizard art (light and dark PNGs) is referenced and generated from the app icon
- no button caption captured in `InitializeWizard` is ever restored (the shipped `*` bug)
- the one-click flow skips folder, tasks and ready unless the customize box is ticked, and never in isolated mode

`tests/test_u12_first_run_polish.py` guards:

- browser detection data includes per-browser extension URLs
- extension status returns browser metadata
- the window restores and receives focus once when the button connects
- closing unfinished setup leaves it available on the next launch
- splash HTML has no Chrome-only setup copy
- the tray menu has one quit action and no duplicate stop row
