"""Pure X response shaping. No requests or media downloads happen here.

Field patterns: FxEmbed API v2 api-schemas.ts and react-tweet api/types.
Provider records are merged without discarding longer text or supplied entities.
"""
from __future__ import annotations

from copy import deepcopy
import math
import re
import unicodedata
from urllib.parse import quote as quote_url, urlsplit

SCOPE = "shared post + earlier same-author chain"
METRICS = {
    "likes": ("likes", "favorite_count"),
    "reposts": ("reposts", "retweet_count"),
    "quotes": ("quotes", "quote_count"),
    "replies": ("replies", "reply_count", "conversation_count"),
    "views": ("views", "view_count"),
    "bookmarks": ("bookmarks", "bookmark_count"),
}


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _one_line(value):
    """Collapse line breaks and control characters so a field cannot start a new markdown line."""
    text = str(value) if value is not None else ""
    return " ".join("".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in text).split())


def safe_url(value):
    """Accept only intact HTTP(S) destinations, before trimming or parsing."""
    if not isinstance(value, str) or not value or len(value) > 2048 or "\\" in value:
        return None
    if any(ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None
        if parsed.username is not None or parsed.password is not None:
            return None
        parsed.port  # Reject malformed ports too.
    except ValueError:
        return None
    return value


def _url_field(key, record):
    if key == "display_url":  # A label, often a shortened hostname, not a destination.
        return False
    if key in {"url", "src", "href", "poster"} or key.endswith(("_url", "_url_https")):
        return True
    return key in {"original", "replacement"} and (
        record.get("type") in {"url", "media"}
        or any(isinstance(record.get(k), str) and re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", record[k])
               for k in ("original", "replacement")))


def url_fields(value):
    """Yield destinations even inside raw facets, attachments and source media."""
    if isinstance(value, dict):
        for key, child in value.items():
            if _url_field(key, value):
                yield child
            else:
                yield from url_fields(child)
    elif isinstance(value, list):
        for child in value:
            yield from url_fields(child)


def sanitize_urls(value, *, markdown=False):
    """Copy evidence with invalid destinations removed and the loss disclosed."""
    rejected = False

    def visit(node):
        nonlocal rejected
        if isinstance(node, dict):
            out = {}
            for key, child in node.items():
                if _url_field(key, node):
                    cleaned = safe_url(child)
                    if child is not None and cleaned is None:
                        rejected = True
                    # URL punctuation must not create Markdown links in prose.
                    out[key] = quote_url(cleaned, safe=":/?#@!$&'*+,;=%~-._") if cleaned and markdown else cleaned
                else:
                    out[key] = visit(child)
            return out
        if isinstance(node, list):
            return [visit(child) for child in node]
        return deepcopy(node)

    out = visit(value)
    if rejected and isinstance(out, dict):
        out["url_warnings"] = union(_list(out.get("url_warnings")), [
            "Some supplied URLs were omitted because they were not valid HTTP or HTTPS links."])
    return out


def union(left, right):
    out = deepcopy(left)
    for value in right:
        if value not in out:
            out.append(deepcopy(value))
    return out


def _retain(left, right):
    """Union lists and fill missing values; never shorten supplied strings."""
    out = deepcopy(left)
    for key, value in right.items():
        old = out.get(key)
        if isinstance(old, dict) and isinstance(value, dict):
            out[key] = _retain(old, value)
        elif isinstance(old, list) and isinstance(value, list):
            out[key] = union(old, value)
        elif old is None or old == "" or (isinstance(old, str)
                                          and isinstance(value, str) and len(value) > len(old)):
            out[key] = deepcopy(value)
    return out


def _media(payload):
    container = _dict(payload.get("media"))
    entries = []
    for key, kind in (("photos", "photo"), ("videos", "video"), ("all", "unknown")):
        entries += [(v, kind) for v in _list(container.get(key))]
    entries += [(v, "photo") for v in _list(payload.get("photos"))]
    entries += [(v, "unknown") for v in _list(payload.get("mediaDetails"))]
    for entity in _list(_dict(payload.get("entities")).get("media")):
        if isinstance(entity, dict) and (entity.get("media_url_https") or entity.get("video_info")):
            entries.append((entity, "unknown"))
    if isinstance(payload.get("video"), dict):
        entries.append((payload["video"], "video"))
    out = []
    for value, fallback in entries:
        if not isinstance(value, dict):
            continue
        kind = _text(value.get("type")) or fallback
        if kind == "animated_gif":
            kind = "gif"
        variants = union(_list(value.get("formats")), _list(value.get("variants")))
        variants = union(variants, _list(_dict(value.get("video_info")).get("variants")))
        variants = [dict(v, url=v.get("url") or v.get("src"))
                    for v in variants if isinstance(v, dict)]
        variant_url = next((v["url"] for v in variants if v.get("url")), None)
        is_photo = kind == "photo"
        url = value.get("media_url_https") if is_photo else None
        url = url or (variant_url if value.get("video_info") else value.get("url"))
        url = url or value.get("url") or variant_url
        # Keep the original descriptor too (dimensions, format, duration, etc.).
        descriptor = dict(deepcopy(value), type=kind, url=url,
                          source_descriptors=[deepcopy(value)],
                          alt_text=next((value[k] for k in ("altText", "ext_alt_text", "alt", "alt_text")
                                         if value.get(k) is not None), None),
                          poster=(value.get("thumbnail_url") or value.get("poster")
                                  or (value.get("media_url_https") if not is_photo else None)),
                          variants=variants)
        out = merge_media(out, [descriptor])
    return out


def merge_media(left, right):
    out = deepcopy(left)
    for value in right:
        match = next((i for i, old in enumerate(out)
                      if old.get("type") == value.get("type") and
                      ((old.get("url") and old.get("url") == value.get("url")) or
                       (old.get("id") and old.get("id") == value.get("id")) or
                       (old.get("poster") and old.get("poster") == value.get("poster")))), None)
        if match is None:
            out.append(deepcopy(value))
        else:
            out[match] = _retain(out[match], value)
    return out


def _ends_with_ellipsis(text):
    # X puts the post's media, quote and card links after its last word.
    while not text.endswith(("…", "...")):
        text = text.rstrip()
        link = re.search(r"https?://t\.co/[^\s/]+$", text[-200:])
        if not link:
            return text.endswith(("…", "..."))
        text = text[:len(text) - (link.end() - link.start())]
    return True


def shape(payload, provider="syndication"):
    """Normalize one post, including quotes, without trimming display ranges."""
    payload = sanitize_urls(_dict(payload))
    author = _dict(payload.get("author") or payload.get("user"))
    post_id = str(payload.get("id_str") or payload.get("id") or "")
    text = _text(payload.get("text"))
    raw = _dict(payload.get("raw_text"))
    raw_text = _text(raw.get("text"))
    if len(raw_text) > len(text):
        text = raw_text
    note = _dict(payload.get("note_tweet"))
    note_result = _dict(_dict(note.get("note_tweet_results")).get("result"))
    note_text = note.get("text") or note_result.get("text")
    if isinstance(note_text, str) and len(note_text) > len(text):
        text = note_text.strip()
    truncated = bool(payload.get("truncated") or (note and not note_text))
    truncated = truncated or _ends_with_ellipsis(text)
    completeness = "truncated" if truncated else (
        "complete" if provider == "FxTwitter" and (isinstance(payload.get("text"), str) or raw_text) else "unknown")
    reason = ("response marks omitted text" if payload.get("truncated") or (note and not note_text)
              else "text ends with an ellipsis" if truncated
              else "full status text supplied by FxTwitter" if completeness == "complete"
              else "response does not verify full text")
    entities = deepcopy(_dict(payload.get("entities")))
    entities = _retain(entities, _dict(note.get("entity_set") or note.get("entities")))
    entities = _retain(entities, _dict(note_result.get("entity_set") or note_result.get("entities")))
    facets = _list(raw.get("facets"))
    links = []
    for entity in _list(entities.get("urls")) + _list(entities.get("media")):
        if isinstance(entity, dict):
            links = union(links, [dict(deepcopy(entity), url=_text(entity.get("url")) or None,
                                      expanded_url=_text(entity.get("expanded_url")) or None)])
    for facet in facets:
        if isinstance(facet, dict) and (safe_url(facet.get("original")) or safe_url(facet.get("replacement"))):
            links = union(links, [dict(deepcopy(facet), url=_text(facet.get("original")) or None,
                                       expanded_url=_text(facet.get("replacement")) or None,
                                       display_url=facet.get("display"))])
    media = _media(payload)
    metrics = {}
    for key, aliases in METRICS.items():
        metrics[key] = next((payload[a] for a in aliases
                             if type(payload.get(a)) in (int, float) and math.isfinite(payload[a])
                             and payload[a] >= 0), None)
    if metrics["views"] is None:
        views = _dict(payload.get("video")).get("viewCount")
        if type(views) in (int, float) and math.isfinite(views) and views >= 0:
            metrics["views"] = views
    replying = _dict(payload.get("replying_to"))
    quote = payload.get("quote") or payload.get("quoted_tweet")
    if not isinstance(quote, dict) and payload.get("quoted_status_id_str"):
        quote = {"id": payload["quoted_status_id_str"], "type": "tombstone"}
    result = {
        "id": post_id,
        "url": payload.get("url") or (f"https://x.com/{author.get('screen_name') or 'i'}/status/{post_id}" if post_id else None),
        "author": {"name": _text(author.get("name")) or None, "handle": _text(author.get("screen_name")) or None},
        "created_at": payload.get("created_at") or None,
        "text": text, "text_completeness": completeness, "capture_provider": provider,
        "text_completeness_reason": reason,
        "providers": [provider], "provider_status": {provider: "captured"},
        "quote": shape(quote, provider) if isinstance(quote, dict) else None,
        "quote_status": "captured" if isinstance(quote, dict) else "unknown",
        "expanded_links": links, "entities": entities, "raw_text": deepcopy(raw),
        "media": media, "media_status": "captured" if media else "unknown",
        "engagement": metrics,
        "in_reply_to_id": str(payload.get("in_reply_to_status_id_str") or replying.get("status") or ""),
        "in_reply_to_handle": _text(payload.get("in_reply_to_screen_name") or replying.get("screen_name")),
        "missing_parent": None,
        "attachments": {k: deepcopy(payload[k]) for k in ("poll", "card", "article", "community_note") if k in payload},
        "media_extra": {k: deepcopy(v) for k, v in _dict(payload.get("media")).items()
                        if k not in {"photos", "videos", "all"}},
    }
    if payload.get("url_warnings"):
        result["url_warnings"] = payload["url_warnings"]
    if payload.get("type") == "tombstone" or payload.get("__typename") == "TweetTombstone":
        result["text_completeness"] = "unknown"
        result["unavailable_reason"] = payload.get("reason") or "unavailable"
    result["quote_status"] = quote_status(result.get("quote"))
    return sanitize_urls(result)


def quote_status(quote):
    if not quote:
        return "unknown"
    if quote.get("unavailable_reason") and not quote.get("text"):
        return "unavailable"
    return "captured" if quote["text_completeness"] == "complete" else "partial"


def merge(left, right):
    """Combine matching posts, keeping text and completeness from the fuller one."""
    left, right = sanitize_urls(left), sanitize_urls(right)
    if left.get("id") and right.get("id") and right["id"] != left["id"]:
        out = deepcopy(left)
        out["provider_status"][right["capture_provider"]] = "post ID mismatch"
        return out
    out = _retain(left, right)
    out["engagement"] = {}
    for key in METRICS:
        counts = [p.get("engagement", {}).get(key) for p in (left, right)]
        counts = [v for v in counts if type(v) in (int, float) and math.isfinite(v) and v >= 0]
        out["engagement"][key] = max(counts) if counts else None
    for key in ("id", "url", "in_reply_to_id", "in_reply_to_handle"):
        out[key] = left.get(key) or right.get(key)
    out["author"] = {key: left["author"].get(key) or right["author"].get(key)
                     for key in ("name", "handle")}
    if len(right["text"]) > len(left["text"]) or (
            right["text"] == left["text"] and right["text_completeness"] == "complete"):
        for key in ("text", "text_completeness", "text_completeness_reason", "capture_provider"):
            out[key] = right[key]
    else:
        for key in ("text", "text_completeness", "text_completeness_reason", "capture_provider"):
            out[key] = left[key]
    out["media"] = merge_media(left["media"], right["media"])
    for key in ("quote",):
        if left.get(key) and right.get(key):
            out[key] = merge(left[key], right[key])
    out["quote_status"] = quote_status(out.get("quote"))
    out["media_status"] = "captured" if out["media"] else "unknown"
    out["provider_status"].update(right["provider_status"])
    return out


def _sources(post):
    providers = post.get("providers") if isinstance(post, dict) else None
    return {p for p in providers if isinstance(p, str)} if isinstance(providers, list) else set()


def from_lookup(post):
    """True for a post X's full public lookup answered for."""
    return "syndication" in _sources(post)


def from_embed(post):
    """True for a post that came through X's embed (x_embed), whatever
    completed it later. Something missing from it says nothing about the post."""
    sources = _sources(post)
    return "X embed" in sources and "syndication" not in sources


def embed_only(post):
    """True for a post known only from X's embed: one post, with no word on
    its parent, its counts or its media files."""
    return from_embed(post) and "FxTwitter" not in _sources(post)


def _media_kind(value):
    kind = value.get("type")
    return "video" if kind in {"video", "gif", "animated_gif"} else kind


def _same_media(left, right):
    def address(value, key):
        return str(value.get(key) or "").split("?", 1)[0]
    return _media_kind(left) == _media_kind(right) and any(
        address(left, key) and address(left, key) == address(right, key) for key in ("url", "id", "poster"))


def combine_media(new, old):
    """The media of one post from two records, ``new`` first. The same file
    is one entry with every detail either has. A list shorter than the other
    is topped up. The embed names a kind but no file, so its entry stays only
    while neither record has a file of that kind."""
    named = [m for m in old if m.get("url")]
    out = [deepcopy(m) for m in new if m.get("url")]
    rest = []
    for value in named:
        match = next((i for i, mine in enumerate(out) if _same_media(mine, value)), None)
        if match is None:
            rest.append(value)
        else:
            out[match] = _retain(out[match], value)
    def count(values, kind):
        return sum(_media_kind(m) == kind for m in values)
    for value in rest:
        if count(out, _media_kind(value)) < count(named, _media_kind(value)):
            out.append(deepcopy(value))
    for value in [*new, *old]:
        if not value.get("url") and not count(out, _media_kind(value)):
            out.append(deepcopy(value))
    return out


def expanded_text(post):
    links = {}
    for link in post["expanded_links"]:
        original, expanded = safe_url(link.get("url")), safe_url(link.get("expanded_url"))
        if original and expanded and len(expanded) > len(links.get(original, "")):
            links[original] = expanded
    links = {k: quote_url(v, safe=":/?#@!$&'*+,;=%~-._") for k, v in links.items()}
    return re.sub(r"https?://t\.co/[A-Za-z0-9]+", lambda m: links.get(m[0], m[0]), post["text"])


def disclosures(post):
    notes = [f"Text: {post['text_completeness']}. Provider: {post['capture_provider']}."]
    notes.extend(post.get("url_warnings", []))
    if post["text_completeness"] == "truncated":
        notes.append(f"Text completeness signal: {post['text_completeness_reason']}.")
    for provider, status in post["provider_status"].items():
        if status != "captured":
            notes.append(f"{provider} supplement: {status}. Saved available evidence.")
    if post.get("missing_parent"):
        parent = post["missing_parent"]
        notes.append(f"Parent {_one_line(parent['id'])} not captured: {_one_line(parent['reason'])}.")
    if post.get("unavailable_reason"):
        notes.append(f"Post unavailable: {post['unavailable_reason']}.")
    if not post.get("quote"):
        notes.append("Quoted-post availability is unknown.")
    else:
        quote = post["quote"]
        notes.append(f"Quoted post {_one_line(quote['id'])}: text {quote['text_completeness']}. "
                     f"Provider: {quote['capture_provider']}.")
        if quote.get("unavailable_reason"):
            notes.append(f"Quoted post {_one_line(quote['id'])} unavailable: {_one_line(quote['unavailable_reason'])}.")
    if not post["media"]:
        notes.append("Media availability is unknown.")
    kinds = sorted({str(m.get("type")) for m in post["media"] if not m.get("url")})
    if kinds:
        notes.append(f"X's embed says the post has a {' and a '.join(kinds)} but gives no file address.")
    if any(m.get("url") for m in post["media"]):
        notes.append("Media URLs saved as descriptors. Media files were not downloaded by this capture.")
        if any(m["type"] == "photo" and m.get("alt_text") is None for m in post["media"]):
            notes.append("Some photo alt text is unavailable.")
        if any(m["type"] in {"video", "gif"} and not m.get("variants") for m in post["media"]):
            notes.append("Some video or GIF variants are unavailable.")
        if any(m["type"] in {"video", "gif"} and not m.get("poster") for m in post["media"]):
            notes.append("Some video or GIF posters are unavailable.")
    unresolved = set(re.findall(r"https?://t\.co/[A-Za-z0-9]+", expanded_text(post)))
    if unresolved:
        notes.append("Some shortened links could not be expanded from the response.")
    if embed_only(post):
        notes.append("X's embed does not name earlier or later posts in the thread.")
    missing_metrics = [key for key, value in post["engagement"].items() if value is None]
    if missing_metrics:
        notes.append("Engagement unavailable: " + ", ".join(missing_metrics) + ".")
    return notes


def _slim_disclosures(post):
    notes = []
    if post.get("text_completeness"):
        notes.append(f"Text: {_one_line(post['text_completeness'])}.")
    parent = post.get("missing_parent")
    if isinstance(parent, dict):
        notes.append(f"Parent {_one_line(parent.get('id'))} not captured: {_one_line(parent.get('reason'))}.")
    if post.get("unavailable_reason"):
        notes.append(f"Post unavailable: {_one_line(post['unavailable_reason'])}.")
    return notes


def summary_lines(evidence):
    """Disclosures for bounded cards and CLI text, including nested quotes."""
    lines = ["Capture scope: " + evidence.get("scope", "unknown") + "."]
    lines.extend(evidence.get("limits", []))
    def visit(post, prefix=""):
        # A tool reply carries slim_post() records, which keep only some fields.
        notes = post.get("disclosures") or (disclosures(post) if "capture_provider" in post
                                            else _slim_disclosures(post))
        lines.extend(prefix + note for note in notes)
        if post.get("quote"):
            visit(post["quote"], f"Quoted post {_one_line(post['quote']['id'])}: ")
    for post in evidence.get("posts", []):
        visit(post, f"Post {_one_line(post['id'])}: ")
    if evidence.get("summary"):
        for key, value in evidence["summary"].items():
            lines.append(f"{key.replace('_', ' ').capitalize()}: {value}")
    if evidence.get("details_omitted"):
        lines.append("Card details were shortened. Full evidence is in the saved X sidecar.")
    return lines


def compact_summary(evidence):
    """Keep a long thread's limits visible even in a small library card."""
    states = {"complete": 0, "truncated": 0, "unknown": 0}
    providers = []
    missing = []
    for post in evidence.get("posts", []):
        states[post["text_completeness"]] += 1
        providers = union(providers, [post["capture_provider"]])
        missing.extend(note for note in post.get("disclosures", []) if note.startswith("Parent "))
    return {
        "scope": evidence.get("scope"), "limits": evidence.get("limits"),
        "details_omitted": True, "detail_location": "Saved X sidecar metadata.x_capture",
        "posts": [],
        "summary": {"post_count": len(evidence.get("posts", [])), "text_completeness": states,
                    "capture_providers": providers, "missing_parents": missing,
                    "omitted_details": "Per-post text, quotes, links, media, metrics and provider failures are in the saved sidecar."},
    }


# 3.20: with the FxTwitter opt-in, a save also reads the author's later posts.
THREAD_SCOPE = "shared post + same-author thread, earlier and later posts"
THREAD_LIMITS = ["The shared post and the author's own earlier and later posts in the thread are captured.",
                 "Other authors' replies are outside this capture."]


def capture(posts, scope=SCOPE):
    limits = (list(THREAD_LIMITS) if scope == THREAD_SCOPE else
              ["Only the shared post and earlier same-author posts are captured.",
               "Replies below the shared post and other authors' replies are outside this capture."])
    return {"schema_version": 1, "scope": scope, "posts": [sanitize_urls(p) for p in posts],
            "limits": limits}


def _is_mp4(variant):
    if not isinstance(variant, dict):
        return False
    kind = str(variant.get("content_type") or variant.get("container") or "").lower()
    url = str(variant.get("url") or "").lower().split("?")[0]
    return bool(variant.get("url")) and ("mp4" in kind or url.endswith(".mp4")) and not url.endswith(".m3u8")


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _slim_media(media):
    """One entry per attachment; a video keeps just its best MP4."""
    out = {"type": media.get("type"), "url": media.get("url")}
    if media.get("type") in {"video", "gif"}:
        mp4s = [v for v in media.get("variants", []) if _is_mp4(v)]
        best = max(mp4s, key=lambda v: _number(v.get("bitrate")) or 0, default=None)
        info = _dict(media.get("video_info"))
        original = _dict(media.get("original_info"))
        duration = _number(media.get("duration"))
        if duration is None and _number(info.get("duration_millis")) is not None:
            duration = info["duration_millis"] / 1000
        out.update(
            url=(best or {}).get("url") or media.get("url"),
            width=_number(media.get("width") or (best or {}).get("width") or original.get("width")),
            height=_number(media.get("height") or (best or {}).get("height") or original.get("height")),
            duration=duration,
        )
        if media.get("poster"):
            out["poster"] = media["poster"]
    elif media.get("alt_text") is not None:
        out["alt_text"] = media["alt_text"]
    return {k: v for k, v in out.items() if v is not None}


def slim_post(post):
    """Post text, author, counts and media for a tool reply; the rest stays in the sidecar."""
    out = {"id": post.get("id"), "url": post.get("url"), "author": post.get("author"),
           "created_at": post.get("created_at"), "text": post.get("text"),
           "text_completeness": post.get("text_completeness"),
           "text_completeness_reason": post.get("text_completeness_reason"),
           "quote_status": post.get("quote_status"), "media_status": post.get("media_status"),
           "unavailable_reason": post.get("unavailable_reason"),
           "missing_parent": post.get("missing_parent"),
           "engagement": {k: v for k, v in _dict(post.get("engagement")).items() if v is not None},
           "media": [_slim_media(m) for m in _list(post.get("media")) if isinstance(m, dict)]}
    quote = post.get("quote")
    if isinstance(quote, dict):
        out["quote"] = {k: quote.get(k) for k in ("id", "url", "author", "text", "unavailable_reason")
                        if quote.get(k)}
    return {k: v for k, v in out.items() if v not in (None, "", [], {})}


def slim_capture(capture):
    """Compact view of capture(): drops descriptors, variant and format lists."""
    capture = _dict(capture)
    out = {k: capture[k] for k in ("schema_version", "scope", "limits") if k in capture}
    out["posts"] = [slim_post(p) for p in _list(capture.get("posts")) if isinstance(p, dict)]
    out["note"] = "Every other media detail is in the saved sidecar."
    return out


def has_content(post):
    attachments = post.get("attachments")
    return bool(post.get("text") or post.get("media") or post.get("quote")
                or (isinstance(attachments, dict) and any(attachments.values())))


def marker_cut_off(marker):
    """An X video save's ``x_text`` marker says its text was cut off: X marked
    the post long and its full text was not read, or the quote was cut."""
    return isinstance(marker, dict) and bool(
        (marker.get("long_post") and marker.get("text_completeness") != "complete")
        or marker.get("quote_complete") is False)


def _attachment_lines(value, label):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _attachment_lines(child, label + " " + key.replace("_", " "))
    elif isinstance(value, list):
        for i, child in enumerate(value, 1):
            yield from _attachment_lines(child, f"{label} {i}")
    elif value is not None and value != "":
        yield f"{label}: {value}"


def render_post(post):
    body = expanded_text(post)
    original_quote = post.get("quote")
    post = sanitize_urls(post, markdown=True)
    lines = [body or "(no text)", "", *disclosures(post)]
    for media in post["media"]:
        lines.append(f"{media['type'].capitalize()}: {media.get('url') or 'URL unavailable'}")
        if media.get("alt_text") is not None:
            lines.append(f"Alt text: {_one_line(media['alt_text'])}")
        if media.get("poster"):
            lines.append(f"Poster: {media['poster']}")
        for variant in media.get("variants", []):
            lines.append(f"Variant: {variant.get('url') or 'URL unavailable'}")
    seen_links = set()
    for link in post["expanded_links"]:
        expanded = link.get("expanded_url") or link.get("url")
        if expanded and expanded not in seen_links:
            lines.append(f"Link: {expanded}")
            seen_links.add(expanded)
    available = [f"{k}: {v}" for k, v in post["engagement"].items() if v is not None]
    if available:
        lines.append("Engagement: " + ", ".join(available) + ".")
    for kind, value in post.get("attachments", {}).items():
        lines.extend(_attachment_lines(value, kind.replace("_", " ").capitalize()))
    if post.get("quote"):
        quote = post["quote"]
        lines += ["", f"Quoted post {_one_line(quote['id'])} by @{_one_line(quote['author'].get('handle')) or 'unknown'}: {quote['url'] or 'URL unavailable'}",
                  *render_post(original_quote)]
    return lines
