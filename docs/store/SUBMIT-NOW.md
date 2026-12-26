# Chrome 3.21.0 is live

The [public listing](https://chromewebstore.google.com/detail/uoink/jfboebelijdejhffkiklkfpikonmkfhi)
updated on December 15, 2026. Existing Store users can keep their copy.
See [the delivery checks](VERIFICATION.md) before preparing another update.

Open **Uoink** in the [developer dashboard](https://chrome.google.com/webstore/devconsole).
Use item `jfboebelijdejhffkiklkfpikonmkfhi`. Keeping the same item lets
existing Store users receive an update and keeps the desktop connection
working with the ID it already recognizes.

For a future update, check **Status** first. If it says **Pending review**,
Google has the submission. The current version stays available during review.

## Prepare the next submission

Build `uoink-extension-3.22.0-cws.zip` with `python scripts/build_cws.py`.
Check the package and its installer links before uploading it.

## Identify the published package

Google published Chrome 3.21.0 from `9467e31`. Its setup page offers the
desktop 3.20.0 installers for Windows and Apple silicon Macs. To reproduce
that ZIP, run `python scripts/build_cws.py` at that revision and compare the
result with [the receipt](VERIFICATION.md).

Desktop 3.21 bundles a copy with different installer links. Its setup page
offers desktop **3.21.0**. A build from the desktop tag produces a different
ZIP with the same extension version. **Do not upload it over this submission.**

## Check the existing item

Google received the package, [listing](listing.md), four
[screenshots](SCREENSHOTS.md) and [test instructions](reviewer-test-instructions.md).
Use the **Published** tab
under **Status** to distinguish the public version from any new draft.

## After approval

For a future update, check the deadline in the dashboard, publish to the
same listing and run the [post-publication checks](SUBMISSION-CHECKLIST.md#after-approval).

A Store install can update in place. For a bundled extension, update the
desktop app, reload the unpacked copy at `chrome://extensions` and refresh
open video tabs. People who already have the Chrome button only need
one copy.

## If Google asks for changes

Read the reason and reproduce the issue. Correct the relevant code or
disclosure and retest the same item. A replacement package needs a higher
version. For a mistaken finding, use the dashboard appeal with the source
paths and steps to reproduce it. See [the policy audit](POLICY-AUDIT.md).

## Other browser stores

A separate store assigns its own ID. Keep the Chrome and development IDs
intact. Verify each additional store's origin, clipboard, notifications,
shortcuts and capture behavior separately. This checklist covers Chrome.
