# 3.21.0 submission checklist

Use [the existing item](https://chromewebstore.google.com/detail/uoink/jfboebelijdejhffkiklkfpikonmkfhi)
for every Chrome update. Keep this checklist with the package receipt.
Google already has the 3.21.0 package built from `9467e31`. Use the
[receipt](VERIFICATION.md) to identify it and resume at **After approval**.
The checks below document how the submission was prepared.

## Before upload

- [ ] Build the ZIP with `python scripts/build_cws.py` and save its checksum
  and file inventory. Check the name, version, manifest permissions, allowed
  hosts and absence of the development key and mock API.
- [ ] Compare the Store ID with the ID the public desktop app accepts.
  Check both setup download buttons and both GitHub backups against the
  [public desktop release](https://github.com/ryanbiddy/uoink/releases/tag/v3.20.0).
- [ ] Try a clean installation and an upgrade in disposable profiles.
  Close setup, reopen it from the offline popup and start the desktop app.
  Check automatic detection, a first save, search and timestamp navigation.
- [ ] Check Windows, Apple silicon, Intel Mac, ChromeOS and Linux messages.
  Users without a supported computer should see useful alternatives.
- [ ] Compare the live privacy page, permissions and data disclosures with
  the extension. Check the support URL and contact details.

## Before submission

- [ ] Match the ZIP, summary, description, reviewer instructions and four
  screenshots to the same build. Check the attribution for both lectures.
- [ ] Save and reopen the Store fields. Check screenshot order and compare
  package permissions against the published version.
- [ ] Clear automatic publishing in the review dialog. Submit once. Record
  the draft version and the public version separately.

## After approval

- [ ] Check the deadline in the dashboard and publish manually when approved
  for release. Confirm the public version and item ID.
- [ ] Check a signed Store install in a fresh profile and an in-place Store
  update. Verify the local connection, one copy of the extension, retained
  preferences, a first save and **Copy Markdown**.
- [ ] Verify the public installers again. Follow the
  [website handoff](website-copy-notes.md) before enabling **Add to Chrome**.
