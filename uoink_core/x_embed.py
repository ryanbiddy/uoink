"""One X post read from X's own embed answer. No requests happen here.

X stopped answering its public post lookup (cdn.syndication.twimg.com) for
apps on 2026-12-18. Its documented oEmbed service (publish.x.com/oembed)
still answers without a login: the post's words, its author and its date, as
the HTML of an embedded post. It does not list photos, the quoted post,
earlier posts, or counts. Each t.co link in the words redirects to where it
points, and X's own media links end in /video/1 or /photo/1, so following
them once names the media, the quoted post and any linked X Article.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit

import x_fulltext

PROVIDER = "X embed"
CUT_MIN_WEIGHT = 200
_TCO_RE = re.compile(r"https?://t\.co/[A-Za-z0-9]+")
_STATUS_LINK_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([^/?#\s]+)/status(?:es)?/(\d{1,25})"
    r"(?:/(video|photo)/(\d{1,3}))?/?(?:[?#].*)?", re.IGNORECASE)
_HANDLE_RE = re.compile(r"[A-Za-z0-9_]{1,20}")
_MEDIA_LABEL_RE = re.compile(r"\s*pic\.(?:x|twitter)\.com/", re.IGNORECASE)
# X puts the time of a post into its id (ids made since 2010-11-04).
_SNOWFLAKE_EPOCH_MS = 1288834974657
_FIRST_SNOWFLAKE_ID = 29700859247


class _Post(HTMLParser):
    """The words of the first <p>, and the last link's text (the date)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.words, self.last_link, self.lang = [], "", None
        self.media_links = []
        self._in_text = self._done = False
        self._link = None  # (href, [text]) of the open <a>

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "p" and not self._done and not self._in_text:
            self._in_text, self.lang = True, attrs.get("lang")
        elif tag == "br" and self._in_text:
            self.words.append("\n")
        elif tag == "a" and self._link is None:
            self._link = (attrs.get("href") or "", [])

    def handle_endtag(self, tag):
        if tag == "p" and self._in_text:
            self._in_text, self._done = False, True
        elif tag == "a" and self._link is not None:
            href, parts = self._link
            self._link = None
            shown = "".join(parts)
            if self._in_text:
                # A mention or hashtag reads as its words. A link or a media
                # label ("pic.twitter.com/...") reads as its t.co address, the
                # way X's post text carries it.
                short = _TCO_RE.fullmatch(href)
                self.words.append(href if short else shown)
                if short and _MEDIA_LABEL_RE.match(shown):
                    self.media_links.append(href)
            else:
                self.last_link = shown

    def handle_data(self, data):
        if self._link is not None:
            self._link[1].append(data)
        elif self._in_text:
            self.words.append(data)


def posted_at(post_id: str, shown_date: str = "") -> str:
    """When the post went up: exact from its id, else the day X shows."""
    number = int(post_id)
    if number >= _FIRST_SNOWFLAKE_ID:
        try:
            when = datetime.fromtimestamp(((number >> 22) + _SNOWFLAKE_EPOCH_MS) / 1000, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return ""
        return when.strftime("%Y-%m-%dT%H:%M:%S.") + f"{when.microsecond // 1000:03d}Z"
    try:
        return datetime.strptime(shown_date.strip(), "%B %d, %Y").strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _cut_by_x(text: str) -> bool:
    """X ends a long post it cut with one "…" near 275 weighted characters, at
    a word, then the post's media link. A shorter post that ends on dots was
    written that way (a cut copy seen on 2026-12-25 weighed 263)."""
    words = x_fulltext.strip_trailing_links(text)
    return words.endswith("…") and x_fulltext.post_weight(words, reply=False) >= CUT_MIN_WEIGHT


def parse(answer, post_id: str) -> dict:
    """An oEmbed answer in the shape of X's post payload. Raises ValueError
    when it is not this post or carries no readable post."""
    if not isinstance(answer, dict) or not isinstance(answer.get("html"), str):
        raise ValueError("X's embed answer has no post in it.")
    named = _STATUS_LINK_RE.fullmatch(str(answer.get("url") or ""))
    if not named or int(named.group(2)) != int(post_id):
        raise ValueError("X's embed answer is for another post.")
    page = _Post()
    page.feed(answer["html"])
    page.close()
    if not page._done:
        raise ValueError("X's embed answer has no post text.")
    try:
        handle = urlsplit(str(answer.get("author_url") or "")).path.strip("/")
    except ValueError:
        handle = ""
    if not _HANDLE_RE.fullmatch(handle):
        handle = named.group(1)
        if not _HANDLE_RE.fullmatch(handle) or handle.lower() == "i":
            handle = ""
    text = "".join(page.words).strip()
    return {
        "__typename": "Tweet", "id_str": str(int(post_id)),
        "text": text, "truncated": _cut_by_x(text), "lang": page.lang,
        "created_at": posted_at(post_id, page.last_link),
        "user": {"name": " ".join(str(answer.get("author_name") or "").split()), "screen_name": handle},
        "_uoink_media_links": page.media_links,
    }


def short_links(payload: dict) -> list[str]:
    """The t.co links in the post's words, in order, each once."""
    return list(dict.fromkeys(_TCO_RE.findall(payload.get("text") or "")))


def with_links(payload: dict, found: dict) -> tuple[dict, str | None]:
    """Add what the t.co links point to (``found``: short link -> address).
    Returns the payload and the id of the post it quotes, if any.

    A media link names a video or a photo but gives no file address, so the
    media entry carries only its type. The post's own media links are the ones
    the embed labels pic.twitter.com, or that point back at the post. A link
    someone pasted to another post's video is only a link. X quotes the post
    linked last; an earlier link to a post is just a link."""
    out, urls, media, quoted = dict(payload), [], [], None
    labelled = payload.get("_uoink_media_links") or ()
    for short in short_links(payload):
        address = found.get(short)
        if not address:
            if short not in labelled:
                quoted = None  # this link may be the quote, or the last one
            continue
        post = _STATUS_LINK_RE.fullmatch(address)
        kind = (post.group(3) or "").lower() if post else ""
        if post:
            address = f"https://x.com/{post.group(1)}/status/{post.group(2)}" + (
                f"/{kind}/{post.group(4)}" if kind else "")
        urls.append({"url": short, "expanded_url": address})
        if kind and (short in labelled or post.group(2) == payload["id_str"]):
            media.append({"type": kind})
        elif post and not kind and post.group(2) != payload["id_str"]:
            quoted = post.group(2)
        else:
            quoted = None
    if urls:
        out["entities"] = {"urls": urls}
    if media:
        out["mediaDetails"] = media
    return out, quoted
