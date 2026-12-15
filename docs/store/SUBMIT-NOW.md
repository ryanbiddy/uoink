# Publish the approved Chrome 3.21.0 update

Open **Uoink** in the [developer dashboard](https://chrome.google.com/webstore/devconsole).
Use item `jfboebelijdejhffkiklkfpikonmkfhi`. Keeping the same item lets
existing Store users receive an update and keeps the desktop connection
working with the ID it already recognizes.

**Check Status first.** If the same version says **Pending review**, the
submission is already with Google. Leave it there. The public version stays
available while the update is under review.

## Identify the submitted package

The submitted `uoink-extension-3.21.0-cws.zip` came from `9467e31`.
Its setup page offers the public desktop 3.20.0 installers for Windows
and Apple silicon Macs. To reproduce that ZIP, run `python scripts/build_cws.py`
at that revision and compare the result with [the receipt](VERIFICATION.md).

Desktop 3.21 bundles a copy with different installer links. Its setup page
offers desktop **3.21.0**. A build from the desktop tag produces a different
ZIP with the same extension version. **Do not upload it over this submission.**

## Check the existing item

Google received the package, [listing](listing.md), four
[screenshots](SCREENSHOTS.md) and [test instructions](reviewer-test-instructions.md).
Automatic publication was off when submitted. Compare **Package** and
**Status** with the receipt. If 3.21.0 is already public, go straight to
[verification](SUBMISSION-CHECKLIST.md#after-approval).

## After approval

For this submission Google gave a 30-day window **from approval** to
publish a staged item. Check the dashboard for the actual expiry. When
ready, publish the approved update on this same listing. Check the
[public listing](https://chromewebstore.google.com/detail/uoink/jfboebelijdejhffkiklkfpikonmkfhi)
and run the [post-publication checks](SUBMISSION-CHECKLIST.md#after-approval).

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
