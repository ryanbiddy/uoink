# Store screenshots for Chrome 3.21.0

Use these four 1280 × 800 PNGs in this order. The first shows the result
of a save. The next three show how to get there.

| Slot | File | What to check |
|---|---|---|
| 1 | [321-find.png](screenshots/321-find.png) | The search for “giant impact” finds the Moon lecture at 3:40. The reader shows the line and the words around it. |
| 2 | [01-uoink-button-on-youtube.png](screenshots/01-uoink-button-on-youtube.png) | Uoink appears beside the YouTube controls. Keep the existing image in this slot. |
| 3 | [321-download.png](screenshots/321-download.png) | Setup offers the free Windows desktop download and a GitHub backup. |
| 4 | [321-connected.png](screenshots/321-connected.png) | The app is running. A visitor can paste a video link and start a save. |

The new screenshots use the desktop 3.20.0 interface and the unpacked
3.21.0 extension. The second image is the original watch page capture from
2026-10-31. Preserve the credits in [the listing](listing.md) when reusing it.
See [sources and licenses](screenshots/SOURCES.md).

## Earlier captures

These filenames belong to earlier releases. Their numbers describe the
old set. Use the table above for this update.

- `02-your-local-library.png`, `03-read-a-saved-source.png` and
  `10-search-your-corpus.png` show the 3.12.0 demonstration library.
- `04-popup-connected-3.17.0-2026-11-12.png` and
  `09-popup-offline-3.17.0-2026-11-12.png` show the earlier popup.
- `05-setup-needs-app-3.17.0-2026-11-12.png`,
  `06-setup-connecting-3.17.0-2026-11-12.png`,
  `07-setup-connected-3.17.0-2026-11-12.png` and
  `08-setup-intel-mac-3.17.0-2026-11-12.png` show the earlier setup flow.

`node scripts/store_screenshots.mjs <output-folder>` made the 3.17.0
images with example data and simulated extension APIs. For current setup
images use an isolated Chrome profile, the candidate extension and the
public desktop version. Check the screen for personal information before
uploading it.

## Other images

The three promo tiles in `tiles/` contain brand copy. The 440x280 small tile and 1400x560 marquee are optional artwork.
The 920x680 large tile is a spare. Use `extension/icons/icon128.png` for the
store icon. See Google's [image requirements](https://developer.chrome.com/docs/webstore/images).
