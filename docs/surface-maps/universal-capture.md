# Surface map: universal capture (V-2a)

Capture used to be scattered. The in-page button injected only on YouTube
and Reddit, the popup captured the current tab, right-click covered YouTube
and X, and playlist and RSS URLs lived in separate settings boxes. There
was no single "paste any URL, detect the source, uoink it" entry point.

V-2a adds one: a prominent "Uoink anything" box at the top of the Sources
tab, reachable from the Library empty state. You paste a link, Uoink detects
the source and shows a chip, and one "Uoink it" button routes to the correct
existing capture route. No capture logic was reimplemented.

## The detection brain: `_classify_capture_url`

`server._classify_capture_url(raw)` is the one place that decides what a URL
is. It composes the validators that already ship, so detection can never
drift from what the capture routes actually accept:

| Check (in order) | Reused function | Source | Route | Payload key |
|---|---|---|---|---|
| YouTube video | `_normalize_youtube_url` | `youtube_video` | `/extract` | `url` |
| YouTube playlist | `_normalize_playlist_url` | `youtube_playlist` | `/playlist/start` | `url` |
| X post/thread | `_normalize_twitter_url` | `x_video` | `/extract/x` | `url` |
| X Article | `x_extractor.is_x_article_url` | `x_article` | `/extract/page` | `url` |
| Reddit thread | `reddit_extractor.is_reddit_thread_url` | `reddit_thread` | `/extract/reddit` | `url` |
| Podcast feed | `_looks_like_feed_url` (shape heuristic) | `podcast_feed` | `/podcasts/feeds` | `feed_url` |
| Web page | `_normalize_any_url` | `web_page` | `/extract/page` | `url` |
| anything else | (none accept it) | `unsupported` | none | none |

`_detect_platform_from_url` rides along as the `platform` field.

Precedence notes:

- Video wins over playlist. A `watch?v=...&list=...` URL is a single video
  (you're watching one), so it routes to `/extract`, not a playlist add. A
  bare `playlist?list=...` (no `v=`) is the playlist.
- Podcast detection is shape-only (`.rss`/`.xml`, a `/feed|/rss|/podcast`
  path segment, a `feeds.` host, or `format=rss|xml`). Feeds are just
  http(s) URLs, so there is no certain signal. When the shape isn't there,
  the URL falls through to the web-page path instead of a wrong guess.

The returned dict is what both `/detect` and the dashboard render:

```json
{
  "ok": true,
  "source": "x_video",
  "label": "X post",
  "endpoint": "/extract/x",
  "payload_key": "url",
  "canonical": "https://x.com/handle/status/123",
  "note": "Captures the post text and the author's thread, plus the video if the post has one.",
  "platform": "twitter"
}
```

## Honest states

- **X post** routes to `/extract/x` -- the same text + thread path the
  extension's "Uoink this post" uses (shipped v3.3.0). The `note` says
  "Captures the post text and the author's thread, plus the video if the
  post has one." When the reply has `metadata.has_video`, the box sends a
  second `/extract` request for the post that holds the video (the pasted
  post, or an earlier post of the thread named in `metadata.x_capture.posts`).
  The Library paste box does the same, and Activity's Retry sends a failed X
  row back to `/extract`. No "not supported yet" copy on a shipped
  feature: the dashboard box and the extension now agree on what an X link
  does. (`/extract/x` still answers `code: "disabled"` when the user turns
  `x_text_capture_enabled` off, and `code: "empty"` when it finds nothing
  to save as text. In both cases the box tries the link through `/extract`,
  which reports honestly if there is no video either.)
- **X Article** (X's long-form `/**/article/**` format, detected by
  `x_extractor.is_x_article_url`) is its own `x_article` source, checked
  right before the generic web-page fallback so the chip reads "X Article",
  not a plain "Article / web page". Articles **are** supported (V-2c): the
  reliable capture is the extension's in-page **Uoink this article** button,
  which reads the rendered Article DOM from your logged-in session and
  persists it via `POST /extract/x-article` (see `x-article-capture.md`).
  Articles aren't served by the syndication endpoint the post/thread path
  uses, so a *pasted* URL can only route a best-effort `/extract/page` fetch.
  The classifier canonicalises the link to `x.com/<handle>/article/<id>` via
  `x_article_extractor.canonical_article_url`. The note is honest up front:
  "Long-form X article. For a reliable capture, open it and use the
  extension's Uoink this article button, which reads the article from your
  logged-in page. A pasted link is a best-effort web-page fetch and X often
  login-walls it." When X's login/nojs wall is what comes back,
  `page_extractor._is_x_login_wall` returns `code: "x_login_wall"` (the single
  login-wall implementation, see `x-text-capture.md`) instead of persisting
  the wall as a junk uoink, and the dashboard shows that honest copy verbatim
  rather than a misleading "retry with cookies".
- **Unsupported** answers `ok: false` with the plain label "Not a supported
  source yet" and a note that lists what does work. It is a valid answer,
  not an error: the button stays disabled instead of failing weird.
- **Web page** note is honest that `/extract/page` is allowlist-gated. If
  the capture returns `host_not_allowed`, the box tells you to add the site
  in Settings.

## GET /detect (token-gated)

See `docs/surface-maps/helper-http-api.md`. Thin wrapper over
`_classify_capture_url`. Always 200. Token-gated like the rest of the
dashboard-read surface; the dashboard sends the `/token` handshake token.

## Dashboard wiring (`assets/dashboard/index.html`)

- The box is `#universalCapture` in the Sources tab: `#universalCaptureInput`
  (URL), `#universalCaptureChip` (the detection chip), `#universalCaptureNote`
  (honest per-source note, rendered verbatim from the server), and
  `#universalCaptureButton` ("Uoink it").
- Detection runs on `input` (debounced 220ms), `paste`, `blur`, and Enter,
  via `GET /detect`. A redundant re-detect on an unchanged value is skipped,
  so a blur firing right as you click the button never disables it mid-click.
- The capture POSTs to `universalState.endpoint` (the route the server
  handed back), with the payload key the server named, so the dashboard can
  never route somewhere detection didn't sanction. `/extract` and
  `/playlist/start` also get `interval: 30`; the others ignore it.
- On success the job shows in Activity (`refreshActivity()`) and the result
  lands in Library, same as any other capture.
- The Library empty state has "Paste a URL to uoink" (`#emptyPasteUrl`)
  which jumps to the box and focuses it.

## What was deliberately not done

- Capture logic was not reimplemented. Every route (`/extract`,
  `/extract/reddit`, `/extract/page`, `/playlist/start`, `/podcasts/feeds`)
  is the same one the extension and settings boxes already use.
- The Sources source-map cards keep their per-source capture copy; the
  universal box is the one capture entry point, so no per-card URL inputs
  were added (that would re-clutter the P5 "one clean flow" work).

## Tests

`tests/test_v2a_universal_capture.py`: classifier precedence and routing,
the video-over-playlist rule, X honesty, unsupported honesty, the `/detect`
route (classifies + 200 for unsupported + token gate), and the dashboard
wiring (box present, routes off the detected endpoint, honest note rendered,
no em dashes in the new copy).
