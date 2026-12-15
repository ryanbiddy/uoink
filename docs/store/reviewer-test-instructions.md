# Reviewer test instructions

## Test instructions field

Copy just the paragraph in this block.

```text
No login, payment or API key needed. Add the extension on Windows 10/11 or an Apple silicon Mac with macOS 15+. Close setup. With the desktop app off, open the popup and click Set up the desktop app. Install Uoink from there or https://uoink.app/install and open it. Keep only this extension. When setup says Connected, paste a captioned YouTube link you can save. Click Uoink this video. Open Library, search for a spoken phrase and click its timestamp to read the line.
```

## Reproduce the first save

1. In a clean Chrome profile, add Uoink once. With the desktop app closed,
   check that the setup tab offers the Windows or Mac download. Close it.
2. Open Uoink from the toolbar. The offline popup offers **Set up the desktop
   app**. Use Tab and Enter to reopen setup. Library and Settings become
   available after the desktop app starts.
3. Install the desktop app and open it. The extension checks again while
   setup is open. Keep the Store extension if the desktop app also offers
   instructions for loading a bundled copy.
4. When the page says **Connected**, paste the
   [OpenStax Moon lecture](https://www.youtube.com/watch?v=V9w3Fhh9BkM).
   Select **Uoink this video**. Leave the desktop app running.
5. Choose **Open Library** and search for `giant impact`. The saved example
   has a match at 3:40. Click the result time to read the line. A timestamp
   in the reader opens YouTube with a short lead-in. If setup offers **Read
   capture** instead, it can open the saved item directly.

The Mac preview requires Apple silicon and macOS 15 or later. Intel Mac
and ChromeOS visitors see supported computers and a sample. Linux visitors
get a link to the command-line guide. These screens offer no desktop installer.

## How the connection works

The extension contacts the desktop app on `127.0.0.1:5179`. The app checks
the local host, the extension origin and a per-install token for protected
requests. It accepts the Store ID in [store-config.json](../../extension/store-config.json).
It returns data to the extension. The extension runs the code in the package.

## After publication

Use a clean profile to check the signed Store build. Also check an existing
Store installation after Chrome updates it. Confirm one extension, saved
preferences, no repeat setup tab and one searchable capture. Record the
extension version and desktop version separately. See [verification](VERIFICATION.md)
for the limits of the unpacked test.
