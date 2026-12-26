"""X (Twitter) post text + self-thread extractor (U-15, v3.2.6).

Captures the text of an X post, plus the earlier posts in the author's own
reply chain. Since 2026-12-18 X refuses the public syndication endpoint to
apps (HTTP 403), so a refused lookup falls back to X's documented embed
service (fetch_embed_json), which holds the one post and names no parent.
Uoink does not copy the signature X's own widget sends to get past that.

The public syndication endpoint supplies the chain links. It
cuts long posts short (see x_fulltext). The full text then comes from the
open X tab when the extension saves the post the person is looking at
(``dom_post``), or from FxTwitter API v2, a free community service, only
when the person turned on ``fxtwitter_enrichment_enabled`` (off by
default since 3.18.0). Otherwise the save keeps X's copy and is marked
cut off (``metadata.text_cut_off``) so the dashboard can offer both fixes.
No API key or login is required. Renders to markdown and returns an `extract_result` in
page_extractor's shape so page_extractor.persist_page_yoink can land it as
a yoink with source_type='x_thread'.

Honest scope, stated rather than papered over: the syndication endpoint
serves one post at a time and only links UPWARD (each post names its
parent). Starting from the shared URL we walk the author's own chain to
the root; posts BELOW the shared one are not reachable from X's public
endpoint. 3.20: with the additional whole-thread opt-in, one request to FxTwitter's
thread lookup (/2/thread/<id>) returns the author's own thread around the
shared post, so a thread saved from its first post also gets the later
posts, and every post's full text. With the switch off, a thread captured
from its first post yields that post only, and the save says so
(``later_posts_checked`` false). The markdown says what was captured.

fetch is separated from parse/walk/render so everything below the network
is unit-testable against fixtures. Transport (HTTP route + flag gate) is
owned by server.py.
"""
from __future__ import annotations

import copy
import json
import math
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import x_article_extractor
import x_fulltext
from uoink_core import x_embed, x_evidence

SOURCE_TYPE = "x_thread"
SYNDICATION_URL = "https://cdn.syndication.twimg.com/tweet-result"
# X's documented, login-free embed service. It answers when the lookup above
# refuses (HTTP 403 for every post since 2026-12-18).
OEMBED_URL = "https://publish.x.com/oembed"
OEMBED_MAX_BYTES = 256 * 1024
EMBED_LINKS_MAX = 6  # t.co links followed per post, one hop each
EMBED_TIME_BUDGET_SEC = 15  # one post's embed, its links and its quoted post
FXTWITTER_STATUS_URL = "https://api.fxtwitter.com/2/status/{tweet_id}"
# These X page aliases must never fall through to the generic page probe.
X_PAGE_HOSTS = ("x.com", "twitter.com", "fixupx.com", "fxtwitter.com", "vxtwitter.com")
# FxEmbed API v2 "Get unrolled thread": the post plus the author's own
# thread around it, each entry shaped like a /2/status answer.
FXTWITTER_THREAD_URL = "https://api.fxtwitter.com/2/thread/{tweet_id}"
# The endpoint answers this UA reliably; same choice yt-dlp ships.
USER_AGENT = "Googlebot"
DOM_PROVIDER = "X page"  # text the extension read from the person's open X tab


def _app_version() -> str:
    try:
        from helper._version import __version__
        return str(__version__)
    except Exception:  # a stripped install still names itself
        return "3"


# FxTwitter's docs ask callers to name themselves.
FXTWITTER_USER_AGENT = f"Uoink/{_app_version()} (+https://uoink.app)"
EMBED_USER_AGENT = FXTWITTER_USER_AGENT
MAX_THREAD_HOPS = 25  # ancestor cap so a hostile chain can't loop us
MAX_LATER_POSTS = 100  # later posts kept from one FxTwitter thread answer
MAX_THREAD_ENTRIES = 250  # entries read from one FxTwitter thread answer
# The whole walk up a chain gets this long. Each request also has its own
# timeout, but 25 slow hops could otherwise hold a save for many minutes.
CHAIN_TIME_BUDGET_SEC = 60
CHAIN_TIME_LIMIT_REASON = "time limit reached, earlier posts in the chain were cut short"
_chain_clock = time.monotonic  # tests move it forward instead of waiting
# Most a single answer may be. One post's JSON is a few KB; an Article body
# from FxTwitter can be a few hundred KB.
SYNDICATION_MAX_BYTES = 1024 * 1024
FXTWITTER_MAX_BYTES = 2 * 1024 * 1024


def is_post_id(value) -> bool:
    """An X post or Article id: ASCII digits only (``"²".isdigit()`` is True)."""
    text = str(value or "")
    return 0 < len(text) <= 25 and text.isascii() and text.isdigit()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """X and FxTwitter answer in place. A redirect is refused, so a request
    never lands on another host; the 3xx surfaces as an HTTPError."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _urlopen(request, timeout):
    """Every HTTP request this module sends goes through here."""
    return _OPENER.open(request, timeout=timeout)


def _read_body(resp, limit: int, service: str) -> str:
    raw = resp.read(limit + 1)
    if len(raw) > limit:
        raise XFetchError(f"{service} sent a bigger answer than one post needs.", "unavailable")
    return raw.decode("utf-8", errors="replace")

_STATUS_RE = re.compile(
    r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/[^/]+/status(?:es)?/(\d+)",
    re.IGNORECASE,
)

def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z")


def is_x_status_url(url: str) -> bool:
    return bool(_STATUS_RE.match((url or "").strip()))


def is_x_article_url(url: str) -> bool:
    """True for an X long-form Article URL (/<handle>/article/<id> or
    /i/article/<id>). These are NOT posts: the public syndication endpoint
    doesn't serve them, so the caller routes them to a best-effort web-page
    capture with honest copy rather than the /status/ text path.

    A1 (authoritative routing): this delegates to the single canonical
    definition in x_article_extractor so classify (this module, via the
    server capture classifier) and persist (x_article_extractor) can never
    disagree on what an Article is. Do not reintroduce a local regex here."""
    return x_article_extractor.is_x_article_url(url)


def tweet_id_from_url(url: str) -> str | None:
    m = _STATUS_RE.match((url or "").strip())
    return m.group(1) if m else None


# X shows at most four photos and videos in a post and numbers them together:
# /status/<id>/video/3 is the third one. The post's own link stands for its
# first video, so only a later number is a source of its own.
POST_MEDIA_MAX = 4
_LATER_VIDEO_RE = re.compile(r"/status(?:es)?/\d{1,25}/video/([2-4])/?", re.IGNORECASE)


def later_video_number(url) -> int | None:
    """N when an X link names one later video of a post (.../video/N)."""
    text = url.strip() if isinstance(url, str) else ""
    text = text if "://" in text else "https://" + text
    if not is_x_status_url(text):
        return None
    path = urllib.parse.urlsplit(text).path
    match = _LATER_VIDEO_RE.fullmatch(path, max(path.lower().rfind("/status"), 0))
    return int(match[1]) if match else None


def video_args(url) -> list[str]:
    """yt-dlp options that keep one X link to one video. Without them a post
    with several videos is a playlist, whichever link is given."""
    if not isinstance(url, str) or not is_x_status_url(url):
        return []
    return ["--no-playlist"] if later_video_number(url) else ["--playlist-items", "1"]


def video_link(url, number) -> str:
    """The link of one later video of the post ``url`` names."""
    path = urllib.parse.urlsplit(url).path.strip("/").split("/")
    return f"https://x.com/{'/'.join(path[:3])}/video/{number}"


def no_video_there(exc) -> bool:
    """yt-dlp's answer when item N of a post is a photo, a GIF or missing."""
    return isinstance(exc, subprocess.CalledProcessError) and bool(re.search(
        r"(?:media|video) #\d{1,2} is (?:not a video|unavailable)", str(exc.stderr or ""), re.IGNORECASE))


def first_video(metadata, url=None, look=None):
    """The first video of an X post yt-dlp answered as a playlist. Any other
    answer comes back as it is, except that yt-dlp numbers the title of
    .../video/2 "#1", like the first.

    ``x_post_videos`` then lists the post's own videos in order, each with X's
    ``id`` and its ``number``. ``look(link)`` reads one .../video/N link. X
    also lists a GIF or a quoted post's video, which no number of this post
    reaches: ``x_videos_elsewhere`` counts those. A video whose number could
    not be read stays listed, so the save knows it is missing."""
    number = later_video_number(url)
    if number and isinstance(metadata, dict) and isinstance(metadata.get("title"), str):
        return dict(metadata, title=re.sub(r" #\d+$", f" #{number}", metadata["title"]))
    if (not isinstance(metadata, dict) or metadata.get("_type") != "playlist"
            or not str(metadata.get("extractor") or metadata.get("extractor_key") or "").lower().startswith("twitter")):
        return metadata
    entries = [e for e in metadata.get("entries") or [] if isinstance(e, dict) and e.get("id")]
    if not entries:
        return metadata
    first, *waiting = dict.fromkeys(str(e["id"]) for e in entries)
    videos, unread = [{"id": first, "number": 1}], []
    for number in range(2, POST_MEDIA_MAX + 1):
        if not waiting or look is None:
            break
        try:
            found = str((look(video_link(url, number)) or {}).get("id"))
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            if not no_video_there(exc):
                unread.append(number)
            continue
        if found in waiting:
            waiting.remove(found)
            videos.append({"id": found, "number": number})
    while waiting and unread:
        videos.append({"id": waiting.pop(0), "number": unread.pop(0)})
    return dict(entries[0], x_post_videos=videos, x_videos_elsewhere=len(waiting))


def post_videos_field(metadata) -> dict:
    """What a saved video keeps about the other videos of its X post: every
    id, so the library can tell when one of them was never saved
    (library_lookup.mark_missing_videos)."""
    videos = metadata.get("x_post_videos") or ()
    return {"x_post_videos": [video["id"] for video in videos]} if len(videos) > 1 else {}


def _js_base36(val: float) -> str:
    """JS Number.prototype.toString(36) for positive finite doubles.
    Port of yt-dlp's js_number_to_string digit emitter (jsinterp.py,
    Unlicense), radix fixed at 36, because the syndication token must
    match the browser's output digit for digit."""
    if val == 0:
        return "0"
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyz"
    fraction, integer = math.modf(val)
    delta = max(math.nextafter(0.0, math.inf), math.ulp(val) / 2)
    digits: list[int] = []  # fractional digit values
    while fraction >= delta:
        delta *= 36
        fraction, digit = math.modf(fraction * 36)
        digits.append(int(digit))
        needs_rounding = fraction > 0.5 or (fraction == 0.5 and int(digit) & 1)
        if needs_rounding and fraction + delta > 1:
            for index in reversed(range(len(digits))):
                if digits[index] + 1 < 36:
                    digits[index] += 1
                    break
                digits.pop()
            else:
                integer += 1
            break
    int_part = ""
    integer = int(integer)
    while integer:
        integer, r = divmod(integer, 36)
        int_part = alphabet[r] + int_part
    out = int_part or "0"
    if digits:
        out += "." + "".join(alphabet[d] for d in digits)
    return out


def syndication_token(tweet_id: str) -> str:
    """((Number(id) / 1e15) * Math.PI).toString(36).replace(/(0+|\\.)/g, '')"""
    value = (int(tweet_id) / 1e15) * math.pi
    return _js_base36(value).replace("0", "").replace(".", "")


class XFetchError(ValueError):
    """A syndication failure with a machine-readable ``kind`` (gone,
    rate_limited, unavailable, network) for callers that pace themselves,
    such as the repair job. Still a ValueError with the same user copy."""

    def __init__(self, message: str, kind: str, retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


def _http_failure_kind(status: int) -> str:
    """Any 5xx is X's trouble and worth another try, never a refusal."""
    return "network" if status == 408 else "busy" if status >= 500 else "unavailable"


def fetch_syndication_json(tweet_id: str, *, timeout: int = 20) -> dict:
    """GET the syndication payload for one post. Raises XFetchError with an
    actionable message on the ways X refuses: the endpoint 404s deleted,
    protected, AND blocked requests alike, so the copy says so instead of
    guessing."""
    if not is_post_id(tweet_id):
        raise XFetchError("That isn't an X post id.", "unavailable")
    query = urllib.parse.urlencode({
        "id": str(int(tweet_id)),
        "token": syndication_token(tweet_id),
        "lang": "en",
    })
    req = urllib.request.Request(f"{SYNDICATION_URL}?{query}", headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    try:
        with _urlopen(req, timeout) as resp:
            raw = _read_body(resp, SYNDICATION_MAX_BYTES, "X")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise XFetchError(
                "X returned 404 for this post. That can mean deleted, "
                "protected account, or X refusing the public endpoint "
                "right now. Nothing was saved.", "unavailable")
        if e.code == 429:
            raise XFetchError("X is rate-limiting (429). Wait a minute and "
                              "try again.", "rate_limited",
                              x_fulltext._retry_after(e.headers))
        raise XFetchError(f"X returned HTTP {e.code}.", _http_failure_kind(e.code))
    except urllib.error.URLError as e:
        raise XFetchError(f"Couldn't reach X: {e.reason}", "network")
    except (TimeoutError, OSError) as e:
        raise XFetchError(f"Couldn't reach X: {e}", "network")
    if not raw.strip():
        raise XFetchError("X answered with an empty body. It blocks this "
                          "endpoint sometimes; try again later.", "unavailable")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise XFetchError("X didn't return JSON (block page or outage).", "unavailable")
    if not isinstance(data, dict):
        raise XFetchError("Unexpected X response shape.", "unavailable")
    if data.get("__typename") == "TweetTombstone":
        raise XFetchError("X served a tombstone: this post is unavailable "
                          "(deleted, restricted, or withheld).", "gone")
    return data


def _fetch_oembed(tweet_id: str, *, timeout: float) -> dict:
    """X's embed answer for one post, as a post payload (x_embed.parse)."""
    query = urllib.parse.urlencode({"url": f"https://x.com/i/status/{tweet_id}", "omit_script": "1",
                                    "dnt": "1", "lang": "en"})
    req = urllib.request.Request(f"{OEMBED_URL}?{query}", headers={
        "User-Agent": EMBED_USER_AGENT, "Accept": "application/json"})
    try:
        with _urlopen(req, timeout) as resp:
            raw = _read_body(resp, OEMBED_MAX_BYTES, "X")
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise XFetchError("X has no public post at this link. It may be deleted, or its account "
                              "may be protected or suspended. Nothing was saved.", "not_found")
        if e.code == 429:
            raise XFetchError("X is rate-limiting (429). Wait a minute and try again.", "rate_limited",
                              x_fulltext._retry_after(e.headers))
        kind = _http_failure_kind(e.code)
        if kind == "busy":
            raise XFetchError(f"X had a server problem (HTTP {e.code}). Nothing was saved. Try again later.", kind)
        raise XFetchError(f"X would not share this post publicly (HTTP {e.code}). Nothing was saved. "
                          "If you can open it on X, use Uoink this post in the extension.", kind)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise XFetchError(f"Couldn't reach X: {getattr(e, 'reason', e)}", "network")
    try:
        return x_embed.parse(json.loads(raw), tweet_id)
    except ValueError as e:  # also a JSONDecodeError
        raise XFetchError(f"X's embed answer could not be read ({e}).", "unavailable")


def _short_link_target(link: str, *, timeout: float) -> str | None:
    """Where a t.co link points: its own redirect, never followed further."""
    req = urllib.request.Request(link.replace("http://", "https://", 1), headers={"User-Agent": EMBED_USER_AGENT})
    try:
        with _urlopen(req, timeout):
            return None
    except urllib.error.HTTPError as e:
        location = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) and e.headers else None
        return x_evidence.safe_url(location)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def fetch_embed_json(tweet_id: str, *, timeout: float = 20, links: bool = True) -> dict:
    """One post from X's embed service, shaped like the syndication payload.

    It holds the post's words, author, time, links, the kind of media and the
    quoted post. X's embed names no parent, no counts and no media files.
    ``links=False`` asks for the words alone and follows no t.co link."""
    if not is_post_id(tweet_id):
        raise XFetchError("That isn't an X post id.", "unavailable")
    deadline = _chain_clock() + min(timeout, EMBED_TIME_BUDGET_SEC)

    def read(post_id):
        payload = _fetch_oembed(post_id, timeout=max(1, deadline - _chain_clock()))
        found, unread = {}, False
        if not links:
            return payload, None
        for link in x_embed.short_links(payload)[:EMBED_LINKS_MAX]:
            found[link] = None
            for _attempt in range(2):
                left = deadline - _chain_clock()
                if left >= 1 and not found[link]:
                    found[link] = _short_link_target(link, timeout=min(5, left))
            unread = unread or not found[link]
        payload, quoted = x_embed.with_links(payload, found)
        payload["_uoink_links_unread"] = unread or len(x_embed.short_links(payload)) > EMBED_LINKS_MAX
        return payload, quoted

    payload, quoted = read(str(int(tweet_id)))
    if quoted:
        try:
            quote, _nested = read(quoted) if deadline - _chain_clock() >= 1 else (None, None)
        except XFetchError:
            quote = None
        payload["quoted_tweet"] = quote or {"id_str": quoted, "text": ""}
    evidence = x_evidence.shape(payload, x_embed.PROVIDER)
    if payload.get("_uoink_links_unread") and not evidence["media"]:
        # A media link reads like any other until it is followed, so say that
        # the post may have a video nobody looked at.
        evidence["media_status"] = "unread links"
    payload["_uoink_x_evidence"] = evidence
    return payload


def fetch_post_json(tweet_id: str, *, timeout: float = 20, links: bool = True) -> dict:
    """One post, from X's public lookup or, when that refuses, X's embed.
    A busy, slow or rate-limiting X is not a refusal: those stay retryable
    failures, because the lookup's answer holds more than the embed's."""
    started = _chain_clock()
    try:
        data = fetch_syndication_json(tweet_id, timeout=timeout)
        if (_clean_post_id(data.get("id_str") or data.get("id")) != str(int(tweet_id))
                or not isinstance(data.get("text"), str)):
            raise XFetchError("X answered without the post.", "unavailable")
        return data
    except XFetchError as refused:
        if refused.kind != "unavailable" or not is_post_id(tweet_id):
            raise
    return fetch_embed_json(tweet_id, timeout=max(1, timeout - (_chain_clock() - started)), links=links)


def fetch_tweet_json(tweet_id: str, *, timeout: int = 20, fxtwitter: bool = False,
                     dom_post: dict | None = None) -> dict:
    """X's payload for a post, completed where X cut it short. ``dom_post``
    is the post text the extension read from the open X tab (stays on the
    computer). ``fxtwitter`` is the user's opt-in third-party lookup."""
    data = fetch_post_json(tweet_id, timeout=timeout)
    return complete_payload(data, tweet_id, timeout=timeout,
                            fxtwitter=fxtwitter, dom_post=dom_post)


def _needs_full_text(evidence: dict) -> bool:
    quote = evidence.get("quote") or {}
    return (evidence.get("text_completeness") == "truncated"
            or quote.get("text_completeness") == "truncated")


def complete_payload(data: dict, tweet_id: str, *, timeout: int = 20, fxtwitter: bool = False,
                     dom_post: dict | None = None, every_embed: bool = False) -> dict:
    """Add full text to one syndication payload. Never loses evidence: a
    failed or refused lookup is recorded in ``provider_status`` and the
    syndication copy stays. Shared by fetched posts and embedded parents.

    ``fxtwitter`` alone asks only about posts X cut short, which is what its
    switch says. ``every_embed`` (the whole-thread switch, which covers every
    saved X post) also completes a post that X's embed served."""
    if not isinstance(data.get("_uoink_x_evidence"), dict):
        data = dict(data, _uoink_x_evidence=x_evidence.shape(data))
    if dom_post and data["_uoink_x_evidence"].get("text_completeness") == "truncated":
        data = merge_dom_post(data, dom_post)
    if fxtwitter and (_needs_full_text(data["_uoink_x_evidence"])
                      or (every_embed and x_evidence.embed_only(data["_uoink_x_evidence"]))):
        try:
            status = fetch_fxtwitter_status(tweet_id, timeout=timeout)
        except XFetchError as exc:
            data = _merge_full_text(data, None, "FxTwitter", failure=_fxtwitter_failure(exc))
        else:
            if not _same_account(status, *_x_author(data)):
                status = None
            data = _merge_full_text(data, status, "FxTwitter")
    return data


def merge_dom_post(data: dict, dom_post: dict) -> dict:
    """Take the text the extension read from the open X tab when it is a
    longer copy of what syndication gave (x_fulltext.extends). The page is
    the person's own logged-in view, so a match counts as the whole post
    unless the page still showed a "Show more" control."""
    evidence = data.get("_uoink_x_evidence") or x_evidence.shape(data)
    text = dom_post.get("text") if isinstance(dom_post, dict) else None
    same_post = (isinstance(dom_post, dict) and is_post_id(dom_post.get("id"))
                 and str(dom_post.get("id")) == str(evidence.get("id") or ""))
    if not isinstance(text, str) or not same_post or not x_fulltext.extends(evidence["text"], text[:100000]):
        evidence = x_evidence.sanitize_urls(evidence)
        evidence["provider_status"][DOM_PROVIDER] = "not used (text didn't match the post)"
        return dict(data, _uoink_x_evidence=evidence)
    page = x_evidence.shape({"id_str": evidence["id"], "text": text[:100000],
                             "user": {"name": evidence["author"].get("name"),
                                      "screen_name": evidence["author"].get("handle")}}, DOM_PROVIDER)
    merged = x_evidence.merge(evidence, page)
    if merged["capture_provider"] == DOM_PROVIDER:
        shown_more = bool(dom_post.get("show_more"))
        merged["text_completeness"] = "unknown" if shown_more else "complete"
        merged["text_completeness_reason"] = (
            "page still showed Show more" if shown_more else "full post text read from the open X tab")
    enriched = dict(data, text=merged["text"], _uoink_x_evidence=merged)
    if merged["capture_provider"] == DOM_PROVIDER:
        enriched["_uoink_full_text_source"] = "x-page"
    return enriched


def post_text_record(tweet_id: str, *, timeout: int = 15, fxtwitter: bool = False,
                     dom_post: dict | None = None, _fetch_syndication=None, _complete=None) -> dict:
    """One post's text for callers that save it outside an x_thread capture
    (a video capture's Description, the cut-off repair). Raises XFetchError
    when syndication refuses (``kind`` gone means deleted or protected).

    ``long_post`` is True when X marked the post as cut off, which is the
    only reliable signal: a post that is simply 270 characters long is not
    a long post. ``complete`` is True when the text is the whole post."""
    data = (_fetch_syndication or fetch_post_json)(tweet_id, timeout=timeout)
    first = data.get("_uoink_x_evidence") or x_evidence.shape(data)
    long_post = first["text_completeness"] == "truncated"
    quote_long = ((first.get("quote") or {}).get("text_completeness") == "truncated")
    data = (_complete or complete_payload)(dict(data, _uoink_x_evidence=first), tweet_id,
                                           timeout=timeout, fxtwitter=fxtwitter, dom_post=dom_post)
    evidence = x_evidence.sanitize_urls(data["_uoink_x_evidence"])
    quote = evidence.get("quote") or {}
    fx_status = (evidence.get("provider_status") or {}).get("FxTwitter")
    return {
        "id": str(tweet_id),
        "long_post": long_post,
        "complete": evidence["text_completeness"] == "complete" or (
            not long_post and evidence["text_completeness"] != "truncated"),
        "quote_long": quote_long,
        "quote_complete": not quote or quote.get("text_completeness") != "truncated",
        "quote_text": x_evidence.expanded_text(quote) if quote.get("text") else "",
        "text": evidence["text"],
        "provider": evidence["capture_provider"],
        "text_completeness": evidence["text_completeness"],
        "description": description_text(evidence),
        "evidence": evidence,
        # Why FxTwitter didn't help, for callers that pace themselves.
        "fxtwitter_status": fx_status,
        "fxtwitter_retry_after": fxtwitter_cooldown_left() if fx_status == "rate limited" else None,
    }


def description_text(evidence: dict) -> str:
    """The saved Description for an X video: the post's text with links
    expanded from the response (no extra request), then the quoted post."""
    body = x_evidence.expanded_text(evidence).strip()
    quote = evidence.get("quote") or {}
    quoted = x_evidence.expanded_text(quote).strip() if quote.get("text") else ""
    if quoted:
        handle = ((quote.get("author") or {}).get("handle") or "").strip()
        who = f"@{handle}" if handle else "another post"
        where = f" ({quote['url']})" if x_evidence.safe_url(quote.get("url")) else ""
        body = (body + "\n\n" if body else "") + f"Quoting {who}{where}:\n{quoted}"
    return body


# ---- FxTwitter (opt-in) ---------------------------------------------------
# A free community service (api.fxtwitter.com, FxEmbed, MIT). It sees the ID
# of the post being saved. Asked only when the person turned it on and X's
# copy is cut off. One request per post, a short cache, and a cool-down
# after it says slow down or fails, so Uoink never floods it.
FXTWITTER_CACHE_SEC = 30 * 60
FXTWITTER_CACHE_MAX = 256
FXTWITTER_COOLDOWN_SEC = (60, 120, 300, 900)
FXTWITTER_SWITCHED_OFF = "FxTwitter is switched off in Settings, Capture."
_fx_lock = threading.Lock()
_fx_state = {"cache": {}, "cooldown_until": 0.0, "strikes": 0}
_fx_clock = time.monotonic  # tests move it forward instead of waiting
# The user's switch, read fresh before every FxTwitter request. The helper
# registers a reader of fxtwitter_enrichment_enabled at import. Unset (or a
# reader that fails) means off, so nothing reaches FxTwitter by accident.
_fxtwitter_gate = None
_fxtwitter_thread_gate = None


def set_fxtwitter_gate(gate, thread_gate=None) -> None:
    global _fxtwitter_gate, _fxtwitter_thread_gate
    _fxtwitter_gate, _fxtwitter_thread_gate = gate, thread_gate


def fxtwitter_allowed(*, thread=False) -> bool:
    gate = _fxtwitter_thread_gate if thread else _fxtwitter_gate
    if gate is None:
        return False
    try:
        return gate() is True
    except Exception:  # a settings read that fails is "off"
        return False


def fxtwitter_cooldown_left() -> float:
    """Seconds until FxTwitter may be asked again (0 when it may now)."""
    with _fx_lock:
        return max(0.0, _fx_state["cooldown_until"] - _fx_clock())


def reset_fxtwitter_state() -> None:
    """Forget cached answers and any cool-down (tests, settings changes)."""
    with _fx_lock:
        _fx_state.update(cache={}, cooldown_until=0.0, strikes=0)


def _fx_backoff(retry_after: float | None = None) -> float:
    with _fx_lock:
        _fx_state["strikes"] += 1
        step = FXTWITTER_COOLDOWN_SEC[min(_fx_state["strikes"], len(FXTWITTER_COOLDOWN_SEC)) - 1]
        wait = min(max(float(retry_after or 0), step), FXTWITTER_COOLDOWN_SEC[-1])
        _fx_state["cooldown_until"] = _fx_clock() + wait
        return wait


def fetch_fxtwitter_status(tweet_id: str, *, timeout: int = 20, thread: bool = False):
    """The FxTwitter v2 ``status`` object for one post. The one place Uoink
    contacts FxTwitter: it reads the user's switch first, every time, so a
    caller that passed ``fxtwitter=True`` a while ago still stops the moment
    the switch goes off. Raises XFetchError: disabled (switch off),
    rate_limited (also while cooling down), gone, unavailable, network.

    ``thread`` (3.20, use fetch_fxtwitter_thread) asks FxTwitter's thread
    lookup instead and answers with the list of status records it gives."""
    if not fxtwitter_allowed() or (thread and not fxtwitter_allowed(thread=True)):
        raise XFetchError(FXTWITTER_SWITCHED_OFF, "disabled")
    if not is_post_id(tweet_id):
        raise XFetchError("That isn't an X post id.", "unavailable")
    tweet_id = str(int(tweet_id))
    key = f"thread:{tweet_id}" if thread else tweet_id
    now = _fx_clock()
    with _fx_lock:
        cached = _fx_state["cache"].get(key)
        if cached and now - cached[0] < FXTWITTER_CACHE_SEC:
            return copy.deepcopy(cached[1])
        if now < _fx_state["cooldown_until"]:
            raise XFetchError("FxTwitter asked Uoink to slow down. Try again in a few minutes.",
                              "rate_limited", _fx_state["cooldown_until"] - now)
    template = FXTWITTER_THREAD_URL if thread else FXTWITTER_STATUS_URL
    req = urllib.request.Request(template.format(tweet_id=tweet_id), headers={
        "User-Agent": FXTWITTER_USER_AGENT, "Accept": "application/json"})
    try:
        with _urlopen(req, timeout) as resp:
            raw = _read_body(resp, FXTWITTER_MAX_BYTES, "FxTwitter")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise XFetchError("FxTwitter couldn't find this post.", "gone")
        if e.code == 429:
            wait = _fx_backoff(x_fulltext._retry_after(e.headers))
            raise XFetchError("FxTwitter asked Uoink to slow down.", "rate_limited", wait)
        if e.code >= 500:
            _fx_backoff()
        raise XFetchError(f"FxTwitter returned HTTP {e.code}.", "unavailable")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        _fx_backoff()
        raise XFetchError(f"Couldn't reach FxTwitter: {getattr(e, 'reason', e)}", "network")
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        raise XFetchError("FxTwitter didn't return JSON.", "unavailable")
    status = payload.get("status") if isinstance(payload, dict) else None
    if not isinstance(payload, dict) or payload.get("code") != 200 or not isinstance(status, dict):
        code = payload.get("code") if isinstance(payload, dict) else None
        raise XFetchError("FxTwitter has no readable copy of this post.",
                          "gone" if code in (401, 404) else "unavailable")
    if status.get("type") == "tombstone":
        raise XFetchError("FxTwitter says this post is unavailable.", "gone")
    if thread:
        # 3.20 review: a thread answer is someone else's data. Only entries
        # with a clean shape are kept, and the list is cached only under its
        # own key. A post joins the shared status cache only after
        # collect_thread checked it against X's own copy (_seed_status_cache).
        posts = _thread_posts(payload, tweet_id)
        if not posts:  # nothing usable: not cached, so a later save asks again
            raise XFetchError("FxTwitter has no readable copy of this thread.", "unavailable")
        with _fx_lock:
            _fx_state["strikes"] = 0
            _fx_cache_put(key, posts)
        return copy.deepcopy(posts)
    clean = _clean_thread_entry(status)
    if clean is None or clean["id"] != tweet_id:
        raise XFetchError("FxTwitter has no readable copy of this post.", "unavailable")
    with _fx_lock:
        _fx_state["strikes"] = 0
        _fx_cache_put(tweet_id, clean)
    return clean


def _fx_cache_put(key: str, value) -> None:
    """Call with _fx_lock held."""
    cache = _fx_state["cache"]
    cache[key] = (_fx_clock(), copy.deepcopy(value))
    while len(cache) > FXTWITTER_CACHE_MAX:
        cache.pop(next(iter(cache)))


def _seed_status_cache(posts: list[dict]) -> None:
    """Cache thread posts collect_thread checked against X's own copy, so
    completing those posts needs no second request."""
    with _fx_lock:
        for post in posts:
            _fx_cache_put(post["id"], post)


MAX_POST_TEXT_CHARS = 30000  # X's longest posts are 25,000 characters
_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")


def _clean_post_id(value) -> str | None:
    text = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    return str(int(text)) if is_post_id(text) and 1 <= len(str(int(text))) <= 20 else None


_BODY_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]")


def _thread_body(value):
    if isinstance(value, str) and len(value) <= MAX_POST_TEXT_CHARS:
        return _BODY_CONTROLS.sub("", value)
    return None


def _thread_label(value, limit):
    if not isinstance(value, str):
        return ""
    return _BODY_CONTROLS.sub("", x_evidence._one_line(value[:limit]))


def _thread_url(value):
    url = x_evidence.safe_url(value)
    return url if url and not _BODY_CONTROLS.search(url) else None


def _thread_media(media):
    """Keep the bounded descriptors used to render photos and select videos."""
    clean = {}
    for group in ("photos", "videos", "all"):
        values = media.get(group)
        if not isinstance(values, list):
            continue
        items = []
        for item in values[:16]:
            if not isinstance(item, dict):
                continue
            out = {}
            if item.get("type") in ("photo", "video", "gif", "animated_gif"):
                out["type"] = item["type"]
            for key in ("url", "thumbnail_url", "poster", "media_url_https"):
                url = _thread_url(item.get(key))
                if url:
                    out[key] = url
            for key in ("alt_text", "altText", "alt"):
                if isinstance(item.get(key), str):
                    out["alt_text"] = _thread_label(item[key], 1000)
                    break
            variants = item.get("variants") or item.get("formats")
            if isinstance(variants, list):
                out["variants"] = [{"url": url} for v in variants[:32] if isinstance(v, dict)
                                   and (url := _thread_url(v.get("url") or v.get("src")))]
            if out:
                items.append(out)
        if items:
            clean[group] = items
    return clean


def _thread_article(article):
    """Keep just the Draft.js fields used by the Article renderer."""
    if not isinstance(article, dict) or not isinstance(article.get("content"), dict):
        return None
    content = article["content"]
    blocks = content.get("blocks")
    if not isinstance(blocks, list) or len(blocks) > 4096:
        return None
    clean_blocks = []
    for block in blocks:
        if not isinstance(block, dict) or (text := _thread_body(block.get("text"))) is None:
            return None  # an incomplete Article must not be saved as whole
        ranges = block.get("entityRanges")
        clean_ranges = []
        if isinstance(ranges, list):
            for span in ranges[:256]:
                if not isinstance(span, dict) or _clean_post_id(span.get("key")) is None:
                    continue
                if all(type(span.get(k)) is int and 0 <= span[k] <= 65536 for k in ("offset", "length")):
                    clean_ranges.append({"key": _clean_post_id(span["key"]), "offset": span["offset"],
                                         "length": span["length"]})
        clean_blocks.append({"type": _thread_label(block.get("type"), 32), "text": text, "entityRanges": clean_ranges})
    entities = {}
    raw = content.get("entityMap")
    if isinstance(raw, list):
        raw = {str(e["key"]): e.get("value") for e in raw if isinstance(e, dict)
               and _clean_post_id(e.get("key")) is not None}
    for key, value in raw.items() if isinstance(raw, dict) else ():
        key = _clean_post_id(key)
        if key is None or not isinstance(value, dict):
            continue
        kind = value.get("type")
        data = value.get("data")
        data = data if isinstance(data, dict) else {}
        if kind == "LINK" and (url := _thread_url(data.get("url"))):
            fields = {"url": url}
        elif kind == "TWEET" and (post_id := _clean_post_id(data.get("tweetId"))):
            fields = {"tweetId": post_id}
        elif kind == "MEDIA" and isinstance(data.get("mediaItems"), list):
            fields = {"mediaItems": [{"mediaId": ident} for item in data["mediaItems"][:32]
                                     if isinstance(item, dict) and (ident := _clean_post_id(item.get("mediaId")))]}
        elif kind == "DIVIDER":
            fields = {}
        else:
            continue
        entities[key] = {"type": kind, "data": fields}
    media = []
    source = article.get("media_entities")
    for item in source[:256] if isinstance(source, list) else ():
        if not isinstance(item, dict) or not (ident := _clean_post_id(item.get("media_id"))):
            continue
        info = item.get("media_info")
        if not isinstance(info, dict):
            continue
        photo = _thread_url(info.get("original_img_url"))
        preview = info.get("preview_image")
        if not photo and isinstance(preview, dict):
            photo = _thread_url(preview.get("original_img_url"))
        descriptor = {"__typename": "ApiVideo" if info.get("__typename") == "ApiVideo" else "ApiImage",
                      "original_img_url": photo}
        variants = info.get("variants")
        if isinstance(variants, list):
            descriptor["variants"] = []
            for variant in variants[:32]:
                if not isinstance(variant, dict) or variant.get("content_type") != "video/mp4":
                    continue
                url = _thread_url(variant.get("url"))
                if url:
                    rate = variant.get("bit_rate") or variant.get("bitrate")
                    descriptor["variants"].append({"url": url, "content_type": "video/mp4",
                                                   "bit_rate": rate if type(rate) is int and 0 <= rate < 2**63 else 0})
        media.append({"media_id": ident, "media_info": descriptor})
    return {"rest_id": _clean_post_id(article.get("rest_id") or article.get("id")),
            "title": _thread_label(article.get("title"), 200), "created_at": _thread_label(article.get("created_at"), 64),
            "preview_text": _thread_label(article.get("preview_text"), 1000),
            "content": {"blocks": clean_blocks, "entityMap": entities}, "media_entities": media}


def _clean_thread_entry(entry, *, include_quote=True) -> dict | None:
    """Build one status from validated fields. Nested records never pass through."""
    if not isinstance(entry, dict) or entry.get("type") not in (None, "status"):
        return None
    post_id = _clean_post_id(entry.get("id"))
    if post_id is None or ("id_str" in entry and _clean_post_id(entry["id_str"]) != post_id):
        return None
    author = entry.get("author")
    if not isinstance(author, dict):
        return None
    handle = author.get("screen_name")
    if not isinstance(handle, str) or not _HANDLE_RE.fullmatch(handle):
        return None
    identity = {"screen_name": handle, "name": _thread_label(author.get("name"), 200)}
    if author.get("id") is not None:
        account_id = _clean_post_id(author["id"])
        if account_id is None:
            return None
        identity["id"] = account_id
    text = _thread_body(entry.get("text"))
    if text is None:
        return None
    clean = {"id": post_id, "id_str": post_id, "text": text, "author": identity,
             "url": f"https://x.com/{handle}/status/{post_id}", "replying_to": None}
    replying = entry.get("replying_to")
    if replying is not None:
        if not isinstance(replying, dict):
            return None
        parent = _clean_post_id(replying.get("status"))
        parent_handle = replying.get("screen_name", "")
        if parent is None or not isinstance(parent_handle, str) or (parent_handle and not _HANDLE_RE.fullmatch(parent_handle)):
            return None
        clean["replying_to"] = {"status": parent, "screen_name": parent_handle}
    for key in ("raw_text", "note_tweet"):
        value = entry.get(key)
        body = _thread_body(value.get("text")) if isinstance(value, dict) else None
        if body is not None:
            clean[key] = {"text": body}
        elif key == "raw_text" and value is not None:
            return None
    raw = entry.get("raw_text") or {}
    if isinstance(raw.get("facets"), list):
        facets = []
        for facet in raw["facets"][:100]:
            if not isinstance(facet, dict):
                continue
            original = _thread_url(facet.get("original"))
            replacement = _thread_url(facet.get("replacement"))
            if original and replacement:
                facets.append({"original": original, "replacement": replacement})
        if facets:
            clean["raw_text"]["facets"] = facets
    if entry.get("truncated") is True:
        clean["truncated"] = True
    if created := _thread_label(entry.get("created_at"), 64):
        clean["created_at"] = created
    for key in x_evidence.METRICS:
        count = entry.get(key)
        if type(count) is int and 0 <= count < 2**63:
            clean[key] = count
    if isinstance(entry.get("media"), dict):
        clean["media"] = _thread_media(entry["media"])
    if article := _thread_article(entry.get("article")):
        clean["article"] = article
    if include_quote:
        quote = _clean_thread_entry(entry.get("quote") or entry.get("quoted_tweet"), include_quote=False)
        if quote:
            clean["quote"] = quote
    return clean


def _thread_posts(payload: dict, tweet_id: str) -> list[dict]:
    """The clean X status records of a thread answer, each once, the
    answer's own status first (so no entry can stand in for it)."""
    entries = payload.get("thread")
    focal = _clean_thread_entry(payload.get("status"))
    if not focal or focal["id"] != tweet_id or not isinstance(entries, list):
        return []
    # A real answer lists the post itself, even when it stands alone. Without
    # it, the answer says nothing about the author's other posts.
    if not any(isinstance(entry, dict) and _clean_post_id(entry.get("id")) == tweet_id for entry in entries):
        return []
    posts, seen = [focal], {tweet_id}
    for entry in entries[:MAX_THREAD_ENTRIES]:
        clean = _clean_thread_entry(entry)
        if clean is None or clean["id"] in seen:
            continue
        seen.add(clean["id"])
        posts.append(clean)
    return posts


def fetch_fxtwitter_thread(tweet_id: str, *, timeout: int = 20) -> list[dict]:
    """The author's own thread around one post, from FxTwitter's thread
    lookup (FxEmbed API v2 /2/thread): the X status records it lists, the
    post itself included. One request through fetch_fxtwitter_status, so
    the same switch, cache and cool-down apply. Raises XFetchError."""
    return fetch_fxtwitter_status(tweet_id, timeout=timeout, thread=True)


def fetch_fxtwitter_status_json(tweet_id: str, *, timeout: int = 20) -> dict | None:
    """Best-effort wrapper: the v2 envelope {code, status} or None."""
    try:
        return {"code": 200, "status": fetch_fxtwitter_status(tweet_id, timeout=timeout)}
    except (XFetchError, ValueError):
        return None


def _fxtwitter_failure(exc: XFetchError) -> str:
    return {"gone": "post unavailable", "rate_limited": "rate limited",
            "network": "request failed", "disabled": "switched off"}.get(
                exc.kind, "unavailable or invalid response")


def _merge_fxtwitter_full_text(syndication: dict,
                               fxtwitter: dict | None) -> dict:
    """Retain all available evidence, including on a failed supplement."""
    status = fxtwitter.get("status") if isinstance(fxtwitter, dict) else None
    valid = (isinstance(status, dict) and fxtwitter.get("code") == 200
             and status.get("type") != "tombstone")
    return _merge_full_text(syndication, status if valid else None, "FxTwitter")


_FULL_TEXT_SOURCE = {"FxTwitter": "fxtwitter-v2"}


def _merge_full_text(syndication: dict, status: dict | None, provider: str, *,
                     failure: str = "unavailable or invalid response") -> dict:
    """Merge one provider's record of the same post into the syndication
    evidence. The longer text wins (x_evidence.merge); a missing, invalid or
    mismatched record only adds a provider_status note."""
    evidence = syndication.get("_uoink_x_evidence") or x_evidence.shape(syndication)
    expected_id = str(syndication.get("id_str") or syndication.get("id") or "")
    status_id = str((status or {}).get("id_str") or (status or {}).get("id") or "")
    if isinstance(status, dict) and is_post_id(expected_id) and status_id == expected_id:
        more = x_evidence.shape(status, provider)
        if x_evidence.from_embed(evidence):
            status_note = dict(evidence["provider_status"])
            if _completes(more, evidence):
                evidence = dict(more, created_at=evidence.get("created_at") or more.get("created_at"),
                                providers=[x_embed.PROVIDER, provider],
                                provider_status={**status_note, provider: "captured"})
            else:
                evidence = dict(evidence, provider_status={
                    **status_note, provider: "not used (it didn't match X's own copy)"})
        else:
            evidence = x_evidence.merge(evidence, more)
    else:
        evidence = x_evidence.sanitize_urls(evidence)
        evidence["provider_status"][provider] = failure
    enriched = dict(syndication)
    enriched["text"] = evidence["text"]
    enriched["_uoink_x_evidence"] = evidence
    if evidence["capture_provider"] in _FULL_TEXT_SOURCE:
        enriched["_uoink_full_text_source"] = _FULL_TEXT_SOURCE[evidence["capture_provider"]]
    return enriched


def _tweet_from_evidence(evidence: dict, *, full_text_source=None, parent_payload=None) -> dict:
    return {
        "id": evidence["id"],
        "author_name": evidence["author"]["name"] or "Unknown",
        "author_handle": evidence["author"]["handle"] or "",
        "text": evidence["text"],
        "created_at": evidence.get("created_at") or "",
        "in_reply_to_id": evidence["in_reply_to_id"],
        "in_reply_to_handle": (evidence["in_reply_to_handle"] or "").strip(),
        "photo_count": sum(m["type"] == "photo" for m in evidence["media"]),
        "has_video": any(m["type"] in {"video", "gif"} for m in evidence["media"]),
        "evidence": evidence,
        "full_text_source": full_text_source,
        "parent_payload": parent_payload,
    }


def _shape_tweet(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Unexpected X response shape.")
    evidence = x_evidence.sanitize_urls(payload.get("_uoink_x_evidence")) or x_evidence.shape(payload)
    tweet = _tweet_from_evidence(
        evidence, full_text_source=payload.get("_uoink_full_text_source"),
        parent_payload=payload.get("parent") if isinstance(payload.get("parent"), dict) else None)
    tweet["created_at"] = payload.get("created_at") or ""
    return tweet


def _thread_tweet(status: dict) -> dict:
    """A post from FxTwitter's thread answer, shaped like a walked post."""
    return _shape_tweet(dict(status, _uoink_x_evidence=x_evidence.shape(status, "FxTwitter"),
                             _uoink_full_text_source=_FULL_TEXT_SOURCE["FxTwitter"]))


# Why an upward walk stopped that the thread answer can make up for.
_THREAD_FILLS = frozenset({CHAIN_TIME_LIMIT_REASON, "unavailable or request failed",
                           "unavailable or invalid response"})
# With whole-thread consent, callers can still restrict lookup to cut posts and Articles.
THREAD_LOOKUP_ON_EVERY_SAVE = True
# X cuts a long post near 275 weighted characters (real cut copies measured
# 276 and 278). A parent X embeds without its long-post marker is asked for
# by id only inside this narrow band, so most finished posts cost nothing.
EMBEDDED_CUT_MIN_WEIGHT = 268


def _x_author(payload: dict) -> tuple[str, str]:
    """(handle, account id) exactly as X's own copy names the author."""
    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    return str(user.get("screen_name") or ""), str(user.get("id_str") or user.get("id") or "")


def _same_account(post: dict, handle: str, account_id: str) -> bool:
    """A thread entry is by the author X named: the same handle, spelled the
    same way, and the same account id when X gives one."""
    author = post.get("author") if isinstance(post, dict) else None
    if not isinstance(author, dict) or not handle or author.get("screen_name") != handle:
        return False
    other = _clean_post_id(author.get("id")) if author.get("id") is not None else None
    return not account_id or (other is not None and other == _clean_post_id(account_id))


def _embedded_parent_may_be_cut(payload: dict) -> bool:
    """X embeds a parent without its long-post marker. True when it or the
    post it quotes may still be X's cut copy, so it is worth asking for."""
    quote = payload.get("quoted_tweet") if isinstance(payload.get("quoted_tweet"), dict) else None
    if quote and (quote.get("note_tweet") or x_fulltext.looks_cut_off(str(quote.get("text") or ""), reply=False)):
        return True
    text = str(payload.get("text") or "")
    reply = bool(payload.get("in_reply_to_status_id_str"))
    return (x_fulltext.looks_cut_off(text, reply=reply)
            and x_fulltext.post_weight(text, reply=reply) >= EMBEDDED_CUT_MIN_WEIGHT)


def collect_thread(tweet_id: str, *, timeout: int = 20, _fetch=None, _supplement=None,
                   fxtwitter: bool = False, dom_post: dict | None = None,
                   report: dict | None = None) -> list[dict]:
    """Fetch the shared post, then walk the author's own reply chain upward
    to the root (or MAX_THREAD_HOPS). Returns tweets in reading order,
    root first. Uses the embedded `parent` payload when the endpoint
    includes it, refetching by id otherwise. A missing ancestor stops the
    walk without failing the capture: you still get everything below it.
    ``dom_post`` (the open tab's text) only ever applies to the shared post.

    With enrichment and whole-thread lookup on, one FxTwitter thread lookup for
    the shared post adds the author's later posts in the thread, fills in
    earlier posts X would not serve in time, and gives the full text of
    every post. Only entries by the account X names are used.
    ``report`` (a dict) receives ``later_posts_checked``, ``later_posts_left_out``,
    ``fxtwitter_thread`` (what the thread lookup did) and ``time_left``."""
    deadline = _chain_clock() + CHAIN_TIME_BUDGET_SEC
    thread = {"posts": None, "status": None}

    def left(cap=timeout):
        """Seconds the next request may take: never past the chain budget."""
        return min(cap, max(1, int(deadline - _chain_clock())))

    def read_thread(data):
        """One FxTwitter thread lookup, after X answered for the shared post.
        Entries not by the account X names are dropped; the rest are cached."""
        if thread["status"] is not None:
            return
        shared = x_evidence.shape(data)
        if not fxtwitter_allowed(thread=True) or (
                not THREAD_LOOKUP_ON_EVERY_SAVE and not (_needs_full_text(shared) or linked_article(shared))):
            thread["status"] = "not needed"
            return
        if deadline - _chain_clock() < 1:
            thread["status"] = "time limit reached"
            return
        try:
            posts = fetch_fxtwitter_thread(tweet_id, timeout=left())
        except XFetchError as exc:
            thread["status"] = _fxtwitter_failure(exc)
            return
        except (ValueError, OSError, TypeError, KeyError):
            thread["status"] = "request failed"
            return
        handle, account_id = _x_author(data)
        mine = [post for post in posts if _same_account(post, handle, account_id)]
        if not any(post["id"] == str(tweet_id) for post in mine):
            thread["status"] = "unavailable or invalid response"
            return
        # A text-only focal record must not shadow a separate Article lookup.
        needs_article = linked_article(shared)
        _seed_status_cache([post for post in mine if post.get("article") or
                            not (needs_article and post["id"] == str(tweet_id))])
        thread["posts"], thread["status"] = mine, "captured"

    if _fetch is None:
        def fetcher(post_id, **kwargs):
            # Syndication and the FxTwitter supplement each get what is left,
            # so one hop never takes twice its share.
            page = dom_post if str(post_id) == str(tweet_id) else None
            data = fetch_post_json(post_id, timeout=kwargs.get("timeout", timeout))
            if fxtwitter and str(post_id) == str(tweet_id):
                read_thread(data)
            return complete_payload(data, post_id, timeout=left(), dom_post=page,
                                    fxtwitter=fxtwitter and deadline - _chain_clock() >= 1,
                                    every_embed=fxtwitter and fxtwitter_allowed(thread=True))

        def complete_parent(payload, post_id):
            return complete_payload(payload, post_id, timeout=left(),
                                    fxtwitter=fxtwitter and deadline - _chain_clock() >= 1)
    else:
        # An injected fetcher never unexpectedly opens a live supplement request.
        fetcher, complete_parent = _fetch, None
    if _supplement is not None:
        # Test injection: an FxTwitter-shaped record for an embedded parent.
        def complete_parent(payload, post_id):
            try:
                extra = _supplement(post_id, timeout=left())
            except (ValueError, OSError):
                extra = None
            return _merge_fxtwitter_full_text(payload, extra)
    first = fetcher(tweet_id, timeout=timeout)
    if _fetch is not None and dom_post and isinstance(first, dict):
        evidence = first.get("_uoink_x_evidence") or x_evidence.shape(first)
        if evidence.get("text_completeness") == "truncated":
            first = merge_dom_post(dict(first, _uoink_x_evidence=evidence), dom_post)
    start = _shape_tweet(first)
    chain = [start]
    hops = 0
    current = start
    seen = {start["id"]}
    in_thread = {post["id"] for post in thread["posts"] or []}
    while current["in_reply_to_id"]:
        parent_id = current["in_reply_to_id"]
        def missing(reason, gone=False):
            current["evidence"]["missing_parent"] = {"id": parent_id, "reason": reason, **({"gone": True} if gone else {})}
        if not current["in_reply_to_handle"]:
            missing("author unknown")
            break
        if current["in_reply_to_handle"].lower() != start["author_handle"].lower():
            missing("outside same-author scope")
            break
        if hops >= MAX_THREAD_HOPS or parent_id in seen:
            missing("ancestor limit reached" if hops >= MAX_THREAD_HOPS else "cycle detected")
            break
        if deadline - _chain_clock() < 1:
            missing(CHAIN_TIME_LIMIT_REASON)
            break
        hop_timeout = left()
        hops += 1
        parent_payload = current["parent_payload"]
        embedded = None
        if (_fetch is None and parent_payload and not parent_payload.get("_uoink_x_evidence")
                and not parent_payload.get("note_tweet") and parent_id not in in_thread
                and _embedded_parent_may_be_cut(parent_payload)):
            # 3.20: X embeds a parent without its long-post marker, so a cut
            # copy would pass as whole. Ask for that post by its id, and keep
            # the embedded copy in case X does not answer.
            embedded, parent_payload = parent_payload, None
        try:
            if parent_payload and str(parent_payload.get("id_str") or "") == current["in_reply_to_id"]:
                if complete_parent and not parent_payload.get("_uoink_x_evidence"):
                    parent_payload = complete_parent(parent_payload, parent_id)
                parent = _shape_tweet(parent_payload)
            else:
                try:
                    parent = _shape_tweet(fetcher(current["in_reply_to_id"], timeout=hop_timeout))
                except (ValueError, OSError) as exc:
                    if isinstance(exc, XFetchError) and exc.kind == "gone":
                        raise
                    if not (embedded and str(embedded.get("id_str") or "") == parent_id):
                        raise
                    parent = _shape_tweet(complete_parent(embedded, parent_id) if complete_parent else embedded)
        except (ValueError, OSError) as exc:
            # A request cut off by the chain budget is a time limit, not a gone post.
            gone = isinstance(exc, XFetchError) and exc.kind == "gone"
            missing(CHAIN_TIME_LIMIT_REASON if deadline - _chain_clock() < 1 and not gone
                    else "unavailable or request failed", gone=gone)
            break  # ancestor gone; keep what we have
        if parent["id"] != parent_id or not x_evidence.has_content(parent["evidence"]):
            missing("unavailable or invalid response")
            break
        if parent["author_handle"].lower() != start["author_handle"].lower():
            missing("outside same-author scope")
            break
        chain.append(parent)
        seen.add(parent["id"])
        current = parent
    fill = {"left_out": False}
    later = _thread_fill(chain, seen, thread["posts"] or [], start["author_handle"], fill)
    chain.reverse()
    chain.extend(later)
    if report is not None:
        report["shared_author"] = _x_author(first)
        report["later_posts_checked"] = thread["status"] == "captured"
        report["later_posts_left_out"] = fill["left_out"]
        report["fxtwitter_thread"] = thread["status"]
        report["time_left"] = max(1, int(deadline - _chain_clock()))
    return chain


def _thread_fill(chain: list[dict], seen: set, posts: list[dict], handle: str,
                 fill: dict | None = None) -> list[dict]:
    """Use the FxTwitter thread answer (entries already checked to be by
    the author X names): the full text of walked posts it continues,
    earlier posts the walk above could not get from X (appended to
    ``chain``, which runs newest first), then the author's later posts
    below the shared one, returned in reading order. Only posts that reply
    to the post before them count. The same boundaries as the walk apply:
    another author's post, a cycle and the hop cap stop it and are named.
    ``fill["left_out"]`` turns true when later posts were left out (a
    second reply to one post, or the cap)."""
    fill = fill if fill is not None else {}
    handle_key = (handle or "").lower()
    by_id = {post["id"]: post for post in posts}

    def shaped(status):
        try:
            return _thread_tweet(status)
        except (ValueError, KeyError, TypeError, AttributeError):
            return None

    for tweet in chain:
        # A post X served whole-looking but shorter than the thread's copy
        # (an embedded parent carries no long-post marker) gets the full text.
        status = by_id.get(tweet["id"])
        fuller = shaped(status) if status is not None else None
        if fuller and x_fulltext.extends(tweet["evidence"]["text"], fuller["evidence"]["text"]):
            merged = _merge_full_text(dict(tweet["evidence"], id_str=tweet["id"],
                                           _uoink_x_evidence=tweet["evidence"]), status, "FxTwitter")
            if merged["_uoink_x_evidence"]["capture_provider"] == "FxTwitter":
                tweet["evidence"] = merged["_uoink_x_evidence"]
                tweet["text"] = tweet["evidence"]["text"]
                tweet["full_text_source"] = _FULL_TEXT_SOURCE["FxTwitter"]
    current = chain[-1]
    stop = (current["evidence"].get("missing_parent") or {}).get("reason")
    while (by_id and stop in _THREAD_FILLS and current["in_reply_to_id"]
           and not (current["evidence"].get("missing_parent") or {}).get("gone")):
        parent_id = current["in_reply_to_id"]

        def boundary(reason):
            current["evidence"]["missing_parent"] = {"id": parent_id, "reason": reason}
        if not current["in_reply_to_handle"]:
            boundary("author unknown")
            break
        if current["in_reply_to_handle"].lower() != handle_key:
            boundary("outside same-author scope")
            break
        if parent_id in seen:
            boundary("cycle detected")
            break
        if len(chain) - 1 >= MAX_THREAD_HOPS:
            boundary("ancestor limit reached")
            break
        parent = shaped(by_id[parent_id]) if parent_id in by_id else None
        if (parent is None or parent["id"] != parent_id
                or parent["author_handle"].lower() != handle_key
                or not x_evidence.has_content(parent["evidence"])):
            boundary(stop)  # the answer has no copy of it: the gap stays as it was
            break
        current["evidence"]["missing_parent"] = None
        chain.append(parent)
        seen.add(parent["id"])
        current = parent
    replies: dict = {}
    for post in posts:
        replying = post.get("replying_to") if isinstance(post.get("replying_to"), dict) else {}
        if replying.get("status"):
            replies.setdefault(replying["status"], []).append(post)
    later, current_id = [], chain[0]["id"]
    while handle_key:
        options = []
        for status in replies.get(current_id, []):
            post = shaped(status)
            if (post and is_post_id(post["id"]) and post["id"] == status["id"] and post["id"] not in seen
                    and post["author_handle"].lower() == handle_key and x_evidence.has_content(post["evidence"])):
                options.append(post)
        if not options:
            break
        if len(later) >= MAX_LATER_POSTS:
            fill["left_out"] = True
            break
        if len(options) > 1:
            fill["left_out"] = True  # the author answered one post twice: one branch is kept
        post = min(options, key=lambda item: int(item["id"]))
        later.append(post)
        seen.add(post["id"])
        current_id = post["id"]
    return later


_VIDEO_POST_URL_RE = re.compile(r"^https://(?:x|twitter)\.com/[A-Za-z0-9_]+/status/\d+$")


def video_post_url(metadata: dict, url: str) -> str:
    """The post to capture as a video after its text is saved: the pasted
    post when it has the video, else the latest earlier post in the chain
    that does. Later posts in a saved thread never count. "" when nothing
    captured has a video. Same rule as the dashboard paste box
    (xPostVideoUrl) and the extension (UoinkUI.xVideoPostUrl)."""
    metadata = metadata if isinstance(metadata, dict) else {}
    capture = metadata.get("x_capture") if isinstance(metadata.get("x_capture"), dict) else {}
    posts = capture.get("posts") if isinstance(capture.get("posts"), list) else []

    def has_video(post):
        return (isinstance(post, dict) and isinstance(post.get("media"), list)
                and any(isinstance(m, dict) and m.get("type") in ("video", "gif") for m in post["media"]))
    pasted = tweet_id_from_url(url) or ""
    # 3.20: a thread save can hold the author's later posts too. Only the
    # pasted post and the posts before it decide the video, as before.
    at = next((i for i, post in enumerate(posts)
               if isinstance(post, dict) and str(post.get("id")) == pasted), None)
    if pasted and posts and at is None:
        if not is_post_id(pasted):
            return ""
        posts = [post for post in posts if isinstance(post, dict) and is_post_id(post.get("id"))
                 and int(post["id"]) < int(pasted)]
        if not posts:
            return ""
    if at is not None:
        posts = posts[:at + 1]
    with_video = [post for post in posts if has_video(post)]
    if not metadata.get("has_video") or (posts and not with_video):
        # A video in the post it quotes: the video pipeline (yt-dlp) saves it
        # from the pasted link, as /extract/any always did.
        shared = posts[-1] if posts else {}
        return url if isinstance(shared, dict) and has_video(shared.get("quote")) else ""
    if not with_video or any(str(post.get("id")) == pasted for post in with_video):
        return url
    holder = with_video[-1]
    link = str(holder.get("url") or "")
    if _VIDEO_POST_URL_RE.match(link):
        return link
    return f"https://x.com/i/status/{holder['id']}" if is_post_id(holder.get("id")) else url


def _snippet(text: str, limit: int = 60) -> str:
    flat = re.sub(r"\s+", " ", (text or "")).strip()
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def render_markdown(tweets: list[dict], source_url: str, *, later_posts_checked: bool = False,
                    later_posts: int = 0) -> str:
    root = tweets[0]
    handle = f"@{root['author_handle']}" if root["author_handle"] else "unknown account"
    title = f"{root['author_name']} ({handle}) on X"
    lines = [f"# {title}", ""]
    count = len(tweets)
    lines.append(f"**Source:** {source_url}")
    lines.append("")
    if later_posts_checked and later_posts:
        scope = (f"{count} post{'s' if count != 1 else ''} captured: the shared "
                 "post and the author's own earlier and later posts in this "
                 "thread. Other people's replies are not included.")
    elif later_posts_checked:
        scope = (f"{count} post{'s' if count != 1 else ''} captured: the shared "
                 "post and the earlier posts in the author's own chain. Uoink "
                 "checked for the author's later posts and found no later posts.")
    elif count == 1 and x_evidence.embed_only(root["evidence"]):
        scope = ("1 post captured, from X's own embed of it. Uoink could not check "
                 "for other posts in the same thread.")
    else:
        scope = (f"{count} post{'s' if count != 1 else ''} captured: the shared "
                 "post and the earlier posts in the author's own chain. Replies "
                 "below the shared post aren't served by X's public endpoint.")
    lines += [f"*{scope}*", ""]
    if (root["evidence"].get("missing_parent") or {}).get("reason") == CHAIN_TIME_LIMIT_REASON:
        lines += [f"*Earlier posts in this chain were cut short: X took longer than "
                  f"{CHAIN_TIME_BUDGET_SEC} seconds to answer, so Uoink saved the posts it had.*", ""]
    for index, tweet in enumerate(tweets, start=1):
        lines.append(f"## {index}/{count}")
        lines.extend(x_evidence.render_post(tweet["evidence"]))
        extras = []
        if tweet["photo_count"]:
            extras.append(f"{tweet['photo_count']} photo{'s' if tweet['photo_count'] != 1 else ''}")
        if tweet["has_video"]:
            extras.append("video (capture it with the regular Uoink button)")
        meta = " · ".join(filter(None, [tweet["created_at"], ", ".join(extras)]))
        if meta:
            lines.append("")
            lines.append(f"*{meta}*")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


_ARTICLE_LINK_RE = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/(?:i|[A-Za-z0-9_]{1,15})/article/(\d+)",
                              re.IGNORECASE)


def linked_article(post: dict) -> dict | None:
    """The X Article a post consists of, when its only content is a link to
    one: {id, url, title, preview}. None for posts with their own words."""
    attachment = (post.get("attachments") or {}).get("article")
    attachment = attachment if isinstance(attachment, dict) else {}
    article_id = str(attachment.get("rest_id") or "")
    for link in post.get("expanded_links") or []:
        match = _ARTICLE_LINK_RE.match(str(link.get("expanded_url") or ""))
        if match and not article_id:
            article_id = match.group(1)
    if not is_post_id(article_id):
        return None
    words = re.sub(r"https?://\S+", " ", post.get("text") or "").strip()
    if words:
        return None
    return {"id": article_id, "url": f"https://x.com/i/article/{article_id}",
            "title": str(attachment.get("title") or "").strip(),
            "preview": str(attachment.get("preview_text") or "").strip()}


def _article_from_fxtwitter(post: dict, article: dict, fetch, identity) -> dict | None:
    """FxTwitter (opt-in) returns the Article's Draft.js body; shape it as
    an x_article extract_result. None when it has no body to offer."""
    try:
        payload = fetch(post["id"])
    except (ValueError, OSError):
        payload = None
    status = payload.get("status") if isinstance(payload, dict) else None
    if not _same_account(status, *identity):
        return None
    return article_from_status(post, article, status)


def article_from_status(post: dict, article: dict, status) -> dict | None:
    """An x_article extract_result from FxTwitter's record of the post that
    links to the Article. None when it has no body for it."""
    if (not isinstance(status, dict) or not is_post_id(post.get("id"))
            or str(status.get("id") or "") != post["id"]):
        return None
    body = status.get("article") if isinstance(status.get("article"), dict) else None
    if not body:
        return None
    markdown, images = x_fulltext.article_markdown(body)
    author = status.get("author") if isinstance(status.get("author"), dict) else {}
    return x_article_extractor.build_full_text_result({
        "url": article["url"], "title": str(body.get("title") or article["title"]),
        "author_name": str(author.get("name") or post["author"].get("name") or ""),
        "author_handle": str(author.get("screen_name") or post["author"].get("handle") or ""),
        "markdown": markdown, "images": images, "post_url": post.get("url"),
        "published": body.get("created_at"),
    }, provider="FxTwitter")


def cut_off_help(tweets: list[dict], article: dict | None, canonical: str) -> dict | None:
    """What the dashboard needs to offer the two fixes for a save that
    holds X's cut-off copy: {reason, open_url, title?}. None when whole.
    Only cut text and Article links: the reader's and the extension's fixes
    (FxTwitter, the open tab) are for those. Posts left out of a chain are
    named in ``cut_off_reason`` instead (see save_gap)."""
    if article:
        return {"reason": "article", "open_url": article["url"], "title": article.get("title") or ""}
    for tweet in tweets:
        evidence = tweet["evidence"]
        quote = evidence.get("quote") or {}
        if evidence.get("text_completeness") == "truncated" or quote.get("text_completeness") == "truncated":
            return {"reason": "long_post", "open_url": canonical}
    return None


def save_gap(tweets: list[dict], help_: dict | None, *, later_posts_left_out: bool = False) -> str | None:
    """The one ``cut_off_reason`` of a save: long_post or article (cut text,
    as text_cut_off says), time_limit (X answered too slowly for some
    earlier posts), later_posts (some of the author's later posts were left
    out: a second reply to one post, or the cap), or None."""
    if help_:
        return help_["reason"]
    if tweets and (tweets[0]["evidence"].get("missing_parent") or {}).get("reason") == CHAIN_TIME_LIMIT_REASON:
        return "time_limit"
    return "later_posts" if later_posts_left_out else None


SWITCH_NAME = "Get full long posts and Articles through FxTwitter in Settings, Capture"


def cut_off_notice(reason: str | None, *, fxtwitter: bool, later_posts_checked: bool,
                   fxtwitter_thread: str | None = None, may_have_later: bool = True,
                   embed: str | None = None, links_unread: bool = False) -> str | None:
    """One plain sentence or two for the answer of a save that is not the
    whole thread, saying what is missing and how to get it. None when the
    save holds everything the sources offer."""
    if reason == "article":
        text = ("This post links to an X Article, so only the link and its preview were saved. "
                "Open the Article on X and click Uoink this article in the extension to save its text.")
        return text if fxtwitter else text + f" Or turn on {SWITCH_NAME}."
    if reason == "long_post":
        text = "X sent a shortened copy of a post, so only the start of its text was saved."
        if fxtwitter:
            return (text + " FxTwitter could not fill it in this time. Save it again later, or open "
                    "the post on X and click Uoink this post in the extension.")
        return (text + f" To save all of it, turn on {SWITCH_NAME}, or open the post on X and click "
                "Uoink this post in the extension.")
    if reason == "time_limit":
        text = (f"X took longer than {CHAIN_TIME_BUDGET_SEC} seconds, so some earlier posts in this "
                "thread were not saved. Save the link again later to add them.")
        return text
    if reason == "later_posts":
        return ("Some of the author's later posts were left out: they answered one post more than once, "
                "or the thread is longer than Uoink keeps in one save. Save the link to a later post "
                "to keep its part of the thread.")
    if embed in ("kept", "edited"):
        return ("X sent less than before, so Uoink kept the fuller copy it already had"
                + ("." if later_posts_checked else " and did not check for other posts in the thread.")
                + (" X shows different words now. To take those instead, remove this item and save the link again."
                   if embed == "edited" else ""))
    if embed:
        text = ("X no longer answers Uoink's usual post lookup, so this copy comes from X's own embed of the "
                "post. It holds this one post. If it is part of a thread, the other posts were not saved. "
                + ("FxTwitter could not add them this time. Save it again later."
                   if fxtwitter and fxtwitter_thread != "switched off" else
                   "To save them too, turn on both FxTwitter settings in Settings, Capture, or save each post."))
        return text + (" Some of its links did not answer, so Uoink can't say whether the post has a "
                       "video. Save it again later to check." if links_unread else "")
    if later_posts_checked or not may_have_later:
        return None
    if fxtwitter and fxtwitter_thread is None:
        return None  # the thread lookup was not part of this save
    if fxtwitter and fxtwitter_thread == "not needed":
        return ("If the author continued the thread below this post, those posts were not saved, "
                "because whole-thread lookup is off. Save the link to the "
                "thread's last post, which brings the earlier posts with it.")
    if fxtwitter and fxtwitter_thread != "switched off":
        why = f" ({fxtwitter_thread})" if fxtwitter_thread and fxtwitter_thread != "captured" else ""
        return (f"FxTwitter could not list the author's later posts this time{why}. If the author "
                "continued the thread below this post, those posts were not saved. Save it again "
                "later, or save the link to the thread's last post, which brings the earlier posts with it.")
    return ("X's public copy does not list later posts. If the author continued the thread below this "
            "post, those posts were not saved. To save them too, turn on both FxTwitter settings "
            "in Settings, Capture, or save the link to the thread's last post, which brings the earlier posts with it.")


def article_capture(tweet_id: str, *, timeout: int = 15) -> dict | None:
    """For the cut-off repair: the x_article result for a saved post that
    only links to an X Article, or None when FxTwitter has no body for it.
    Unlike extract_x_thread this raises XFetchError with its ``kind``
    (gone, also for a tombstone; rate_limited; disabled; unavailable;
    network), so the job can pace itself and keep a gone post as it is."""
    data = fetch_post_json(tweet_id, timeout=timeout)
    evidence = x_evidence.sanitize_urls(data.get("_uoink_x_evidence") or x_evidence.shape(data))
    article = linked_article(evidence)
    if not article:
        raise XFetchError("The post no longer links only to an X Article.", "not_article")
    status = fetch_fxtwitter_status(tweet_id, timeout=timeout)
    if not _same_account(status, *_x_author(data)):
        return None
    return article_from_status(evidence, article, status)


def extract_x_thread(url: str, *, timeout: int = 20, _fetch=None, _supplement=None,
                     fxtwitter: bool = False, dom_post: dict | None = None, _fx_article=None) -> dict:
    """Fetch + walk + render an X post chain into an extract_result dict
    shaped for page_extractor.persist_page_yoink. `_fetch` is the test
    injection point. Returns {ok: False, code, error} on any failure.

    ``dom_post`` is the post text the extension read from the open X tab.
    A post whose only content is a link to an X Article is the Article:
    with ``fxtwitter`` on, its body comes back as an x_article result
    (``source_type`` key set). Otherwise the post is saved with what X gave
    and ``metadata.text_cut_off`` names the fix (cut_off_help).

    3.20: every answer also says how complete it is, for people and agents
    alike: ``posts_saved``, ``cut_off_reason`` (null, long_post, article,
    time_limit or later_posts), ``later_posts_checked`` and a plain
    ``notice`` when something is missing. A refusal X may lift soon
    answers ``rate_limited`` or ``network`` so a caller can retry."""
    tweet_id = tweet_id_from_url(url)
    if not tweet_id:
        return {"ok": False, "code": "bad_url",
                "error": "Not an X post URL (expected x.com/<user>/status/<id>)."}
    report: dict = {}
    try:
        tweets = collect_thread(tweet_id, timeout=timeout, _fetch=_fetch, _supplement=_supplement,
                                fxtwitter=fxtwitter, dom_post=dom_post, report=report)
    except XFetchError as e:
        code = e.kind if e.kind in ("rate_limited", "network", "busy", "not_found") else "fetch_failed"
        out = {"ok": False, "code": code, "error": str(e)}
        if code == "rate_limited" and e.retry_after:
            out["retry_after_seconds"] = max(1, int(math.ceil(e.retry_after)))
        return out
    except ValueError as e:
        return {"ok": False, "code": "fetch_failed", "error": str(e)}
    except Exception as e:  # defensive: malformed payloads
        return {"ok": False, "code": "parse_failed",
                "error": f"Couldn't parse the X response: {e}"}
    if not tweets:
        return {"ok": False, "code": "parse_failed",
                "error": "X answered but no post came back."}
    shared = _shared_tweet(tweets, tweet_id)
    article = linked_article(shared["evidence"])
    if article and (fxtwitter or _fx_article):
        left = max(1, min(timeout, report.get("time_left", timeout)))  # never past the 60 second budget
        fetch = _fx_article or (lambda post_id: fetch_fxtwitter_status_json(post_id, timeout=left))
        found = _article_from_fxtwitter(shared["evidence"], article, fetch, report["shared_author"])
        if found:
            return found
    if len(tweets) == 1 and not x_evidence.has_content(tweets[0]["evidence"]):
        return {"ok": False, "code": "empty",
                "error": "That post has no text to capture. For a video "
                         "post, use the regular Uoink button."}
    return _thread_result(tweets, tweet_id, later_posts_checked=report.get("later_posts_checked", False),
                          fxtwitter_thread=report.get("fxtwitter_thread"), fxtwitter=bool(fxtwitter),
                          later_posts_left_out=report.get("later_posts_left_out", False))


def _shared_tweet(tweets: list[dict], tweet_id: str) -> dict:
    return next((t for t in tweets if t["id"] == str(tweet_id)), tweets[-1])


def _thread_result(tweets: list[dict], tweet_id: str, *, later_posts_checked: bool,
                   fxtwitter_thread: str | None, fxtwitter: bool,
                   later_posts_left_out: bool = False, kept: str | None = None) -> dict:
    """The extract_result for posts in reading order (see extract_x_thread)."""
    root = tweets[0]
    shared = _shared_tweet(tweets, tweet_id)
    article = linked_article(shared["evidence"])
    full_text_sources = sorted({tweet["full_text_source"] for tweet in tweets
                                if tweet.get("full_text_source")})
    full_text_posts = sum(1 for tweet in tweets if tweet.get("full_text_source"))
    # The shared post's handle comes from X itself, so the item id (a hash
    # of this link) never moves with an earlier post's source.
    handle_text = shared["author_handle"] or root["author_handle"]
    canonical = (f"https://x.com/{handle_text}/status/{tweet_id}"
                 if handle_text else f"https://x.com/i/status/{tweet_id}")
    later_count = sum(1 for t in tweets if is_post_id(t["id"]) and is_post_id(tweet_id)
                      and int(t["id"]) > int(tweet_id))
    markdown = render_markdown(tweets, canonical, later_posts_checked=later_posts_checked,
                               later_posts=later_count)
    handle = f"@{root['author_handle']}" if root["author_handle"] else "X post"
    help_ = cut_off_help(tweets, article, f"https://x.com/{shared['author_handle'] or 'i'}/status/{tweet_id}")
    reason = save_gap(tweets, help_, later_posts_left_out=later_posts_left_out)
    replies = (shared["evidence"].get("engagement") or {}).get("replies")
    embed = kept or ("only" if x_evidence.embed_only(shared["evidence"]) else None)
    notice = cut_off_notice(reason, fxtwitter=fxtwitter, later_posts_checked=later_posts_checked,
                            fxtwitter_thread=fxtwitter_thread,
                            may_have_later=shared is tweets[-1] and replies != 0,
                            embed=embed, links_unread=shared["evidence"].get("media_status") == "unread links")
    scope = x_evidence.THREAD_SCOPE if later_posts_checked else x_evidence.SCOPE
    return {
        "ok": True,
        "url": canonical,
        "title": (f"{handle}: {article['title']}" if article and article.get("title")
                  else f"{handle}: {_snippet(root['text']) or 'X post'}"),
        "markdown": markdown,
        "metadata": {
            "author_name": root["author_name"],
            "author_handle": root["author_handle"],
            "tweets_captured": len(tweets),
            "capture_scope": scope,
            "photo_count": sum(t["photo_count"] for t in tweets),
            "has_video": any(t["has_video"] for t in tweets),
            "full_text_posts": full_text_posts,
            "text_cut_off": help_,
            "posts_saved": len(tweets),
            "cut_off_reason": reason,
            "later_posts_checked": bool(later_posts_checked),
            "fxtwitter_thread": fxtwitter_thread,
            # What `notice` says about the copy, so a later answer from the
            # library can say it again (library_lookup.reuse_for_shelf).
            "embed_copy": embed,
            "x_capture": x_evidence.capture([t["evidence"] for t in tweets], scope),
        },
        "extraction_engine": "+".join([
            "x-embed" if x_embed.PROVIDER in shared["evidence"].get("providers", ()) else "x-syndication",
            *full_text_sources]),
        "extracted_at": _now_iso(),
        "links": [dict(link, href=x_evidence.safe_url(link.get("expanded_url")) or x_evidence.safe_url(link.get("url")))
                  for t in tweets for link in t["evidence"]["expanded_links"]
                  if x_evidence.safe_url(link.get("expanded_url")) or x_evidence.safe_url(link.get("url"))],
        # This route persists descriptors; it has never downloaded post photos.
        "images": [{"src": m["url"], "alt": m["alt_text"]}
                   for t in tweets for m in t["evidence"]["media"]
                   if m["type"] == "photo" and x_evidence.safe_url(m["url"])],
        "screenshot_path": None,
        "tweets_captured": len(tweets),
        "text_cut_off": help_,
        "posts_saved": len(tweets),
        "cut_off_reason": reason,
        "later_posts_checked": bool(later_posts_checked),
        "notice": notice,
    }


# ---- re-saving: never lose text a save already has (3.20) --------------------
_TEXT_KEYS = ("text", "text_completeness", "text_completeness_reason", "capture_provider")
# Why a fresh walk stopped above its first post that says nothing about the
# earlier posts: a slow or failed answer. Earlier posts a save already holds
# stay then. A gone post (deleted or protected) or another author never does.
_KEEP_EARLIER_ON = frozenset({CHAIN_TIME_LIMIT_REASON, "unavailable or request failed",
                              "unavailable or invalid response", "ancestor limit reached"})


def _saved_post(post) -> dict | None:
    """A post from an earlier save's sidecar, checked to render like a fresh
    one (id normalized), or None for anything malformed."""
    if not isinstance(post, dict):
        return None
    post_id = _clean_post_id(post.get("id"))
    if post_id is None or not isinstance(post.get("text"), str):
        return None
    try:
        post = x_evidence.sanitize_urls(dict(post, id=post_id))
        record = post
        while isinstance(record, dict):
            record.setdefault("in_reply_to_id", "")
            record.setdefault("in_reply_to_handle", "")
            record.setdefault("provider_status", {})
            record.setdefault("url", None)
            record.setdefault("text_completeness_reason", "")
            if not isinstance(record.get("expanded_links"), list):
                record["expanded_links"] = []
            record = record.get("quote")
        _tweet_from_evidence(post)
        x_evidence.render_post(post)
        x_evidence.disclosures(post)
    except Exception:  # an odd or hand-edited sidecar never breaks a re-save
        return None
    return post


def _continues(fresh: dict, saved: dict) -> bool:
    """A very short edit can also be the first word of a much older post."""
    text = fresh.get("text") or ""
    if fresh.get("text_completeness") != "truncated" and len(x_fulltext.normalize(text)) < 20:
        return False
    return x_fulltext.extends(text, saved.get("text") or "")


# ---- one post, two records: choose one whole ---------------------------------
# Since 2026-12-18 X gives apps only its embed of a post: the words, where its
# links go, and that a photo or video exists. Nothing in it says that an older
# field is gone. Mixing two records field by field kept losing or inventing
# something (#497), so a record is used whole or not at all, and a saved one
# leaves only for a record that holds everything it holds.
_LEADING_HANDLES_RE = re.compile(r"^(?:@\w+\s+)+")
_RANK = {"complete": 2, "unknown": 1}


def _same_words(left: dict, right: dict) -> bool:
    """The same words, give or take the @handles X puts before a reply when
    only one of the two records shows them."""
    a, b = (x_fulltext.normalize(p.get("text") or "") for p in (left, right))
    if a == b:
        return True
    bare_a, bare_b = _LEADING_HANDLES_RE.sub("", a), _LEADING_HANDLES_RE.sub("", b)
    return bool(bare_a) and bare_a == bare_b and (bare_a == a or bare_b == b)


def _addresses(post: dict) -> set:
    """Every address the post's links are known by, as given."""
    found = {str(link.get(key)) for link in post.get("expanded_links") or [] if isinstance(link, dict)
             for key in ("url", "expanded_url") if link.get(key)}
    return found | set(x_fulltext._URL_RE.findall(post.get("text") or ""))


def _has_links(record: dict, other: dict) -> bool:
    """``record`` knows every link of ``other``, by its short or full address."""
    known = _addresses(record)
    listed = [{str(link.get(key)) for key in ("url", "expanded_url") if link.get(key)}
              for link in other.get("expanded_links") or [] if isinstance(link, dict)]
    loose = _addresses(other) - set().union(*listed) if listed else _addresses(other)
    return all(names & known for names in listed if names) and loose <= known


def _media_counts(post: dict) -> dict:
    counts: dict = {}
    for item in post.get("media") or []:
        kind = "video" if item.get("type") in {"video", "gif", "animated_gif"} else item.get("type")
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _holds(record: dict, other: dict) -> bool:
    """True when ``record`` has everything ``other`` has about one post."""
    if other.get("text_completeness") == "truncated":
        words = _continues(other, record) or _same_words(record, other)
    else:
        words = _same_words(record, other) and (
            _RANK.get(record.get("text_completeness"), 0) >= _RANK.get(other.get("text_completeness"), 0))
    counts, had = _media_counts(record), _media_counts(other)
    details = [{str(item.get("alt_text")) for item in post.get("media") or [] if item.get("alt_text")}
               for post in (record, other)]
    files = [sum(bool(item.get("url")) for item in post.get("media") or []) for post in (record, other)]
    if not (words and _has_links(record, other) and all(counts.get(kind, 0) >= n for kind, n in had.items())
            and details[1] <= details[0] and files[0] >= files[1]):
        return False
    for group in ("engagement", "attachments"):
        mine, theirs = record.get(group) or {}, other.get(group) or {}
        if any(value is not None and mine.get(key) is None for key, value in theirs.items()):
            return False
    if other.get("in_reply_to_id") and not record.get("in_reply_to_id"):
        return False
    quote, old_quote = record.get("quote"), other.get("quote")
    if not isinstance(old_quote, dict):
        return True
    return (isinstance(quote, dict) and str(quote.get("id")) == str(old_quote.get("id"))
            and (not old_quote.get("text") or _holds(quote, old_quote)))


def _completes(full: dict, embed: dict) -> bool:
    """True when another service's record is this post as X's embed shows it
    now, and more. An older copy of an edited post, or a copy without the
    video or the quoted post, is not."""
    return _holds(full, dict(embed, engagement={}, attachments={},
                             media=[{"type": item.get("type")} for item in embed.get("media") or []]))


def _lost_links(fresh: dict, saved: dict) -> bool:
    """True when both records show a link and only the saved one knows where
    it goes. Two embeds list links the same way, so every link counts. Another
    source may name the media and the quoted post without listing their links."""
    known = _addresses(fresh)
    followed = {str(link.get("url")) for link in fresh.get("expanded_links") or [] if isinstance(link, dict)
                and link.get("expanded_url") and link.get("expanded_url") != link.get("url")}
    quote_id = str((fresh.get("quote") or {}).get("id"))
    counts = _media_counts(fresh)
    media = all(counts.get(kind, 0) >= n for kind, n in _media_counts(saved).items())
    for link in saved.get("expanded_links") or []:
        target = str(link.get("expanded_url") or "") if isinstance(link, dict) else ""
        short = str(link.get("url")) if target else ""
        if target in ("", short) or target in known or short in followed or short not in known:
            continue
        if x_evidence.bare_embed(fresh):
            return True
        post = x_embed._STATUS_LINK_RE.fullmatch(target)
        if not post or not (media if post.group(3) else post.group(2) == quote_id):
            return True
    return False


def _did_not_load(fresh: dict, saved: dict) -> bool:
    """True for the same words with a part missing this time: where a link
    goes, the media, the quoted post, or the same inside the quoted post."""
    if not _same_words(fresh, saved):
        return False
    old, new = saved.get("quote") or {}, fresh.get("quote") or {}
    cut = new.get("text_completeness") == "truncated" and old.get("text_completeness") != "truncated"
    return _lost_links(fresh, saved) or bool(old.get("text") and (
        not new.get("text") or cut or _did_not_load(new, old)))


def _pick(fresh: dict, saved: dict) -> dict:
    """The one record a re-save keeps for a post, whole."""
    if not x_evidence.bare_embed(saved):
        # The bare embed never holds what another source gave.
        whole = not x_evidence.bare_embed(fresh) and _holds(fresh, saved) and not _did_not_load(fresh, saved)
        return fresh if whole else saved
    # The saved record is only X's embed, so the newer one stands (an edit),
    # unless X cut it or it is the same words with a part that did not load.
    if fresh.get("text_completeness") == "truncated" and saved.get("text_completeness") != "truncated":
        return saved
    return saved if _did_not_load(fresh, saved) else fresh


def _with_saved_text(fresh: dict, saved: dict) -> dict | None:
    """``fresh`` with the saved text where the saved copy is the fuller one:
    it continues the fresh words (a post X cut short this time), or has the
    same words already marked complete. None when the fresh copy stands (an
    edited post takes its new words)."""
    if (fresh.get("providers") and not x_evidence.from_lookup(fresh)) or x_evidence.from_embed(saved):
        return copy.deepcopy(saved) if _pick(fresh, saved) is saved else None
    out, changed = copy.deepcopy(fresh), False
    if _continues(fresh, saved) or (
            x_fulltext.normalize(fresh.get("text") or "") == x_fulltext.normalize(saved.get("text") or "")
            and saved.get("text_completeness") == "complete" and fresh.get("text_completeness") != "complete"):
        for key in _TEXT_KEYS:
            out[key] = saved.get(key)
        out["expanded_links"] = x_evidence.union(out.get("expanded_links") or [], saved.get("expanded_links") or [])
        out["provider_status"] = {**(saved.get("provider_status") or {}), **(out.get("provider_status") or {})}
        changed = True
    old_q, new_q = saved.get("quote"), out.get("quote")
    if (isinstance(old_q, dict) and isinstance(new_q, dict) and str(old_q.get("id")) == str(new_q.get("id"))
            and _continues(new_q, old_q)):
        out["quote"] = copy.deepcopy(old_q)
        out["quote_status"] = saved.get("quote_status") or out.get("quote_status")
        changed = True
    return out if changed else None


def keep_fuller(result: dict, saved: dict | None) -> dict:
    """A fresh x_thread result for a link that was saved before, combined
    with that save (its sidecar) so nothing it rightly holds is lost:
    - a post keeps its saved text when that continues the fresh words (X
      cut it short this time); when the words differ, the fresh copy wins;
      after X's embed, a post keeps its whole saved record unless the fresh
      one holds everything in it (_pick);
    - earlier posts stay when this walk stopped short for a slow or failed
      answer, never when X says the post is gone;
    - later posts stay only when this save did not check for later posts,
      so a post the author deleted is not brought back;
    - ``later_posts_checked`` is never lowered.
    Same item: the caller keeps the item's link. Returns ``result``
    unchanged when the earlier save adds nothing."""
    if not isinstance(result, dict) or not result.get("ok") or result.get("source_type"):
        return result
    old_meta = (saved or {}).get("metadata") if isinstance(saved, dict) else None
    old_meta = old_meta if isinstance(old_meta, dict) else {}
    old_capture = old_meta.get("x_capture") if isinstance(old_meta.get("x_capture"), dict) else {}
    old_posts = old_capture.get("posts")
    meta = result.get("metadata") or {}
    new_posts = (meta.get("x_capture") or {}).get("posts")
    tweet_id = tweet_id_from_url(result.get("url") or "")
    if not isinstance(old_posts, list) or not isinstance(new_posts, list) or not tweet_id:
        return result
    fresh = {}
    for post in new_posts:
        post_id = _clean_post_id(post.get("id")) if isinstance(post, dict) else None
        if post_id:
            fresh[post_id] = post
    if not fresh:
        return result
    ids = sorted(fresh, key=int)
    root = fresh[ids[0]]
    stop = root.get("missing_parent") if isinstance(root.get("missing_parent"), dict) else {}
    # A post never gets a different parent. After X's embed, which names none,
    # only a gone post or another author's says the earlier posts don't belong.
    keep_earlier = not stop.get("gone") and (
        stop.get("reason") in _KEEP_EARLIER_ON
        or (x_evidence.from_embed(root) and stop.get("reason") != "outside same-author scope"))
    checked = bool(meta.get("later_posts_checked"))
    merged, changed, kept = dict(fresh), False, None
    for raw in old_posts:
        old = _saved_post(raw)
        if old is None:
            continue
        new = merged.get(old["id"])
        if new is not None:
            better = _with_saved_text(new, old)
            if better is not None:
                merged[old["id"]] = better
                changed = True
                if old["id"] == tweet_id and (x_evidence.from_embed(old) or (
                        new.get("providers") and not x_evidence.from_lookup(new))):
                    same = _same_words(new, old) or any(
                        a.get("text_completeness") == "truncated" and _continues(a, b)
                        for a, b in ((new, old), (old, new)))
                    kept = "kept" if same else "edited"
        elif (int(old["id"]) < int(ids[0]) and keep_earlier) or (int(old["id"]) > int(ids[-1]) and not checked):
            merged[old["id"]] = old
            changed = True
    raise_flag = bool(old_meta.get("later_posts_checked")) and not checked
    if not changed and not raise_flag:
        return result
    posts = sorted(merged.values(), key=lambda p: int(p["id"]))
    present = {p["id"] for p in posts}
    tweets = []
    for post in posts:
        if (post.get("missing_parent") or {}).get("id") in present:
            post = dict(post, missing_parent=None)
        provider = post.get("capture_provider")
        source = _FULL_TEXT_SOURCE.get(provider) or ("x-page" if provider == DOM_PROVIDER else None)
        tweets.append(_tweet_from_evidence(post, full_text_source=source))
    rebuilt = _thread_result(
        tweets, tweet_id, later_posts_checked=checked or bool(old_meta.get("later_posts_checked")),
        fxtwitter_thread=meta.get("fxtwitter_thread"), fxtwitter=meta.get("fxtwitter_thread") is not None,
        later_posts_left_out=(meta.get("cut_off_reason") == "later_posts" or
                              (not checked and old_meta.get("cut_off_reason") == "later_posts")),
        kept=kept)
    rebuilt["url"] = result["url"]  # same item: the link it was saved under
    return rebuilt
