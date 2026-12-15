# Submit Uoink 3.21.0 to the Chrome Web Store

Open **Uoink** in the [developer dashboard](https://chrome.google.com/webstore/devconsole).
Use item `jfboebelijdejhffkiklkfpikonmkfhi`. Keeping the same item lets
existing Store users receive an update and keeps the desktop connection
working with the ID it already recognizes.

**Check Status first.** If the same version says **Pending review**, the
submission is already with Google. Leave it there. The public version stays
available while the update is under review.

## 1. Check the package and installer links

Google received the ZIP built from `9467e31`. To reproduce it, run
`python scripts/build_cws.py` from that revision and compare the result
with [the verification receipt](VERIFICATION.md). The extension bundled
with desktop 3.21 points to the 3.21 installers. Rebuilding from the
desktop tag produces a different ZIP. Keep the existing submission.

The extension version is 3.21.0. Setup points to the **published desktop
3.20.0** for Windows and the Apple silicon Mac preview. Both support this
Store ID. Verify the setup links, the GitHub backup downloads and one
capture with the public desktop app. The extension can ship separately.
A later desktop version needs working public installers before it can
replace those links.

## 2. Update the existing draft

1. In **Package**, upload the ZIP. Confirm the detected name is **Uoink**, version **3.21.0**.
   Compare permissions and host access with the published package.
2. In **Store listing**, check the summary and use the
   [detailed description](listing.md). Keep the four
   [screenshots](SCREENSHOTS.md) in order, including the reused YouTube image.
3. Compare **Privacy practices** with the [data disclosures](privacy-practices.md),
   [permissions](permissions-justification.md) and [public policy](https://uoink.app/privacy).
   Keep the listing's distribution and support details unless they need a separate update.
4. In **Test instructions**, paste the short [reviewer paragraph](reviewer-test-instructions.md).
   Save, reopen the fields and check the saved text and images.

## 3. Submit and hold for manual publishing

Click **Submit for review**. In the confirmation dialog clear the option
to publish automatically after review, then submit. Check that the dashboard
shows **Pending review**. Record the package checksum, item ID, public and
draft versions, and the publication setting.

## 4. After approval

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
