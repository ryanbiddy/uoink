# Connecting the website and the Chrome extension

Visitors can paste a link into the desktop app and search their first
transcript without Chrome. Show the desktop download first. Give visitors
who already have the extension a short instruction.

> Keep your Chrome extension. Install and open the desktop app, then go
> back to your video and click Uoink.

The submitted Chrome 3.21.0 setup page offers desktop 3.20.0. Check the public
listing and both installer destinations after publication. Until those
checks pass, leave `addToChrome` off in the site's `content/flags.json`.
The site checks the **desktop version** offered by the Store setup page.
Keep the verified version and URL in the site configuration together.

On supported computers, show **Add to Chrome** beside the desktop app
requirement once the link is verified. Keep the bundled **Load unpacked**
instructions under Advanced setup. On a phone, offer to share the desktop link.

## Bundled app and README

`extension/store-config.json` controls the app's Store URL separately
from the website. After verifying that URL, update `chrome_web_store_url`
in a future build, run `python scripts/sync_store_links.py` and check
`python scripts/sync_store_links.py --check`. It updates the README and
the fallback instructions below. Keep the item ID unchanged.

<!-- store-install:start -->
Primary extension button: [Add to Chrome](https://chromewebstore.google.com/detail/uoink/jfboebelijdejhffkiklkfpikonmkfhi).

Install the Uoink helper app, add Uoink to Chrome, then pin Uoink from the Extensions menu. Keep the helper running to save sources.

Advanced fallback: On the one-time setup splash, click **Open extensions page** to open your browser's extensions page. If you get a blank tab, enter the address shown on the splash. Click **Copy path** on the splash to copy the installed extension path. Turn on **Developer mode**, click **Load unpacked**, and select that folder. Pin **Uoink** from the browser's Extensions menu.
<!-- store-install:end -->

## Public privacy page

Check [the live policy](https://uoink.app/privacy) for opt-in usage sharing
and the Limited Use statement in [privacy-practices.md](privacy-practices.md)
before updating the listing.
