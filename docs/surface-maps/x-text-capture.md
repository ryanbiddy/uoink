# Surface map: X text/thread capture (U-15, shipped V-2b)

Captures the TEXT of an X post plus the author's own earlier chain as a
yoink. X used to be video-only (through yt-dlp);
this adds the text path over the same public endpoint. **V-2b ships it on
by default**: a single X post now captures its words, and its video too
when it has one -- no longer video-only.

## The flag

`x_text_capture_enabled` (boolean settings key, **default `True`** as of
V-2b; `_default_settings()` / `_normalize_settings`).

- Server side: `POST /extract/x` answers
  `{ok: false, code: "disabled", error: "...x_text_capture_enabled..."}`
  before touching the network when a user has explicitly set the key
  `False`.
- Extension side: the primary "Uoink this post" button drives the capture
  (see below). A user who opts out (`False`) falls back to the video-only
  path automatically, so nothing breaks.

## Backend: `x_extractor.py`

House pattern of `reddit_extractor.py`: fetch separated from parse/render,
`_fetch` injection for tests, `extract_result` shaped for
`page_extractor.persist_page_yoink`.

- **Endpoint**: `https://cdn.syndication.twimg.com/tweet-result?id=<id>&
  token=<t>&lang=en`, UA `Googlebot` (the combination yt-dlp ships).
- **Token**: `((Number(id)/1e15)*Math.PI).toString(36)` with all `0`s and
  `.`s stripped. `_js_base36` is a port of yt-dlp's `js_number_to_string`
  digit emitter (jsinterp.py, Unlicense) so the Python output matches the
  browser digit for digit; `test_u15_x_capture.py` pins 4 node-generated
  reference tokens.
- **When X refuses** (`fetch_post_json`): X has answered 403 to apps at that
  endpoint since 2026-12-18. A 403, 404 or unreadable answer falls back to
  X's documented oEmbed service, `https://publish.x.com/oembed`
  (`fetch_embed_json`, parsed by `uoink_core/x_embed.py`), and so does an
  answer without the post in it. A timeout, 429 or
  5xx does not: those stay retryable. Uoink does not send the signature and
  `Origin` X's own widget now sends, because X added that check on purpose.
  - The embed gives the words, author and day. The exact time comes from the
    post ID. It gives no parent, counts or media files.
  - Up to 6 `t.co` links per post are followed one hop. `/video/1` or
    `/photo/1` names the media, the last link to another post is the quoted
    post (read the same way, once), and an Article link is recognised.
  - Media links are the ones the embed labels `pic.twitter.com`, or that
    point back at the post. A pasted link to another post's video is a link.
  - Each saved post is one record from one copy of X's answer. Saving again
    never mixes two (`_pick`): the embed cannot say whether a field it lacks
    is gone, edited or just not given. A record from the lookup, the page or
    FxTwitter leaves only for one that holds everything in it (`_holds`).
    Between two bare embeds the newer stands, unless X cut it and the saved
    one is whole, or the words are the same and a link or the quote did not
    load. The save says when X's words differ, and `embed_copy` in the saved
    metadata lets a second shelf say it again.
  - FxTwitter's record replaces the embed's whole, and only when it matches
    the embed's words, links, media and quote (`_completes`). An older copy
    of an edited post does not.
  - An embed counts as cut off when it ends on one "…" and weighs 200 or
    more. A short post that ends on dots was written that way.
  - The first FxTwitter switch still asks only about cut-off posts and
    Articles. With the whole-thread switch on too, every embed copy is
    completed, which brings the parent and so the earlier posts back.
- **X video**: yt-dlp's default lookup. Uoink forced
  `twitter:api=syndication` from v3.2 to 3.21, and that is the closed
  endpoint.
- **Thread walk** (`collect_thread`): fetch the shared post, then follow
  `in_reply_to_status_id_str` upward while the parent is the same author,
  using the embedded `parent` payload when present (zero extra fetches for
  chains the endpoint inlines), hop-capped at 25. A deleted ancestor stops
  the walk but keeps the partial capture.
- **Honest scope**: the public endpoint serves one post at a time and only
  links upward. Posts BELOW the shared one are unreachable without
  authenticated GraphQL. The rendered markdown says exactly that, and the
  metadata carries `capture_scope`.
- **Failure copy** (all `ValueError` -> `{ok:false, code, error}`): 404 from
  X's embed (`not_found`: deleted, protected or suspended), 429
  rate limit, empty body, non-JSON block page, `TweetTombstone`. A
  text-less video post returns `code: "empty"` and points at the regular
  Uoink button.

## X Articles are a different shape (v3.3.3)

X's long-form **Article** format (`x.com/<handle>/article/<id>` and
`x.com/i/article/<id>`) is NOT a post. The syndication endpoint above only
serves `/status/` posts, so `x_extractor.extract_x_thread` can't pull an
Article (`tweet_id_from_url` returns `None` -> `code: "bad_url"`). On
v3.3.2 an Article URL pasted into the dashboard box fell through
`_normalize_twitter_url` (no `/status/`) to the generic web-page path, and
because reading X needs a logged-in browser, a plain fetch got X's
"JavaScript is not available" login/nojs wall -- which `/extract/page`
saved as a **junk uoink** (title `None`, body = the wall text).

v3.3.3 makes this honest end to end:

- `x_extractor.is_x_article_url` (regex `_ARTICLE_RE`) detects the Article
  shape. `_classify_capture_url` checks it right before the generic
  web-page fallback and returns the `x_article` source: label "X Article",
  route `/extract/page` (best effort for a *pasted* link), and an up-front
  honest note that the reliable capture is the extension's **Uoink this
  article** button and that a pasted link is best-effort because X often
  login-walls it. (V-2c adds the real capture -- see
  `x-article-capture.md`.)
- `page_extractor._is_x_login_wall(url, result)` recognises X's wall
  (host is x/twitter **and** the markdown leads with "JavaScript is not
  available" **and** there is no real `<title>`). `extract_page` turns that
  into `{ok: false, code: "x_login_wall", error}` instead of returning
  `ok: true` with the wall as content, so `persist_page_yoink` never lands
  a junk uoink. The check covers both engines (Crawl4AI and the stdlib
  fallback). A genuine x.com page that actually renders is untouched.
- The dashboard (`runUniversalCapture`) shows the `x_login_wall` error copy
  verbatim rather than routing it through the "retry with cookies" mapping,
  which doesn't apply to the page path.

Best-effort caveat, stated plainly: on a build without a JS renderer /
logged-in session (the shipped desktop helper uses the stdlib fetch), the
*pasted-URL* Article path will essentially always hit the wall and return the
honest failure. The reliable X Article capture ships in V-2c as an extension
content script that reads the Article from your logged-in page and persists it
via `POST /extract/x-article` -- see `x-article-capture.md`. This section owns
only the pasted-URL fallback and its honest login-wall handling.

## Route: `POST /extract/x` (token-gated)

`{url}` -> flag gate -> `x_extractor.extract_x_thread` ->
`page_extractor.persist_page_yoink(source_type="x_thread",
subfolder="X", slug_prefix="x", data_root=DESKTOP_ROOT)`.

**Storage root** (fixed after the v3.3.1 capture test): the corpus lands
under the configured output root (`DESKTOP_ROOT` /
`UOINK_OUTPUT_DIR`) at `<output_root>/X/<url-digest>/x.md` — the same root
video captures, the corpus scan (`_iter_corpus_folders`), and the stale-path
heal all use. It previously passed `data_root=DATA_ROOT`, so X (and the
sibling Reddit / universal-page routes, which shared the same pattern) wrote
their corpus into `%LOCALAPPDATA%\Uoink\` instead, splitting a user's corpus
off their chosen output drive and leaving files the heal couldn't see. All
three page-shaped persist callers (`/extract/x`, `/extract/reddit`,
`/extract/page`, plus the `uoink_page` / `uoink_reddit_thread` MCP tools) now
use `DESKTOP_ROOT`.

| Case | Status | Body |
|---|---|---|
| Flag off | 200 | `{ok: false, code: "disabled", error}` |
| Saved | 200 | `{ok: true, video_id, title, tweets_captured, metadata}` |
| X refused / bad URL / empty post | 200 | `{ok: false, code, error}` (extractor's copy) |
| Persist failed | 500 | `{ok: false, error}` |
| No/bad token | 403 | |

Title shape: `@handle: <first 60 chars of the root post>`. Markdown:
`# Author (@handle) on X`, source link, capture-scope line, then each post
as `## n/N` with text + date + photo/video notes.

## Extension (V-2b: one button, text + video)

- `STC.postExtractX(url)` in `lib/extract.js`: POST `/extract/x`, 60s
  timeout, relays the server JSON.
- Popup (`popup.html` / `popup.js`): the source-aware primary button
  ("Uoink this post" on an X status tab) routes through **`captureXPost`**.
  The standalone text button is retired.
  - Calls `postExtractX` first (text/thread, synchronous).
  - If the post also carries video (`metadata.has_video`), queues the
    video through the same `/extract` path YouTube uses ->
    "Saved N posts + queued the video."
  - Text-only post -> "Saved N post(s) to your library."
  - `code: "empty"` (video-only, no text) or `code: "disabled"` (user
    opted out) -> falls back to the `/extract` video path
    (`handleCorpusCapture`), so a video post never dead-ends.
  - Any other `ok: false` (404 / 429 / tombstone / block) -> the server's
    honest copy via `showToast`; nothing is queued, no half-saved uoink.

## Tests / proof

`tests/test_u15_x_capture.py`: URL matcher, token-vs-JS pin, single post,
embedded-parent walk with zero refetches, refetch walk, other-author stop,
deleted-ancestor survival, honest failure copy, disabled-when-off route,
token gate, full persist-through-index round trip, **default-flag-on**
(`test_default_flag_on`), extension wiring (primary button owns X, old
button retired), **output-root storage**
(`test_capture_lands_under_output_root` — corpus lands under the configured
output root, not `%LOCALAPPDATA%`), and **current popup copy/version**
(`test_popup_x_copy_and_version_current` — text-first X note, no hardcoded
version). Live X traffic is not exercised in CI.

Live verification (V-2b, from the build IP): `x/jack/status/20` -> 1 post
captured; `x/naval/status/...` mid-thread -> 2 posts walked up root-first;
`x/SpaceX/status/...` -> `has_video: True` (combined flow queues the
video); tombstone + deleted posts -> honest `fetch_failed` copy; full
`POST /extract/x` round trip persisted `source_type: x_thread` into the
corpus.
