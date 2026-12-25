"""Capture one Hacker News discussion through Algolia's public items API."""
from __future__ import annotations

import http.client
import json
import re
import threading
import time
import urllib.error
from datetime import datetime, timezone
from html import unescape
from urllib.parse import parse_qs, urlsplit

import article_extractor as article
import source_subscriptions
from provenance import well_formed
from reddit_extractor import DEFAULT_DEPTH_LIMIT, MAX_COMMENTS, USER_AGENT

SOURCE_TYPE = "hn_thread"
ITEM_URL = "https://news.ycombinator.com/item?id="
API_HOST = "hn.algolia.com"
MAX_BYTES = article.MAX_INPUT
MAX_MARKDOWN_BYTES = article.MAX_MARKDOWN
TIMEOUT = 8
REQUEST_INTERVAL = 1.0
_request_lock = threading.Lock()
_last_request_at = None


def wait_for_algolia(deadline=None):
    """Space requests from research and capture. Capture also bounds time spent waiting."""
    global _last_request_at
    timeout = -1 if deadline is None else source_subscriptions._remaining(deadline)
    if not _request_lock.acquire(timeout=timeout):
        raise TimeoutError
    try:
        if _last_request_at is not None:
            delay = _last_request_at + REQUEST_INTERVAL - time.monotonic()
            if delay > 0:
                if deadline is not None and delay >= source_subscriptions._remaining(deadline):
                    raise TimeoutError
                time.sleep(delay)
        _last_request_at = time.monotonic()
    finally:
        _request_lock.release()


def _id(value):
    text = str(value)
    return str(int(text)) if re.fullmatch(r"[0-9]{1,20}", text) and int(text) else None


def item_id(url):
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        raw = url.strip()
        parsed = urlsplit(raw if "://" in raw else "https://" + raw)
        if (parsed.scheme not in {"https", "http"}
                or parsed.hostname not in {"news.ycombinator.com", "www.news.ycombinator.com"}
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in {None, 443 if parsed.scheme == "https" else 80}
                or parsed.path not in {"/item", "/item/"}):
            return None
        ids = parse_qs(parsed.query, keep_blank_values=True).get("id", [])
        return _id(ids[0]) if len(ids) == 1 else None
    except ValueError:
        return None


def _fetch_item(item):
    import page_extractor as pages

    deadline = source_subscriptions._monotonic() + TIMEOUT
    try:
        wait_for_algolia(deadline)
        try:
            response = source_subscriptions.public_http_open(
                f"https://{API_HOST}/api/v1/items/{item}", method="GET",
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                timeout=TIMEOUT, follow_redirects=False, deadline=deadline,
                check_addresses=pages.PageSitePolicy(None, mode=pages.SITES_PUBLIC).check_with_deadline(deadline))
        except urllib.error.HTTPError as error:
            response = error
        with response as resp:
            if resp.status != 200:
                message = {404: "Algolia could not find this Hacker News item.",
                           429: "Algolia is rate-limiting requests. Try again in a minute."}.get(
                               resp.status, f"Algolia returned HTTP {resp.status} for this Hacker News item.")
                raise source_subscriptions.ServiceError("fetch_failed", message, http_status=resp.status)
            raw = pages._read_limited(resp, MAX_BYTES, deadline)
        if len(raw) > MAX_BYTES:
            raise ValueError("This Hacker News thread exceeds the download limit.")
    except TimeoutError as exc:
        raise ValueError("Algolia took too long to return the Hacker News thread.") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ValueError("Could not reach the Hacker News API at hn.algolia.com.") from exc
    try:
        # No HN integer field needs more than the 20 digits accepted for IDs.
        # Skip oversized numbers without converting them or losing the story.
        return well_formed(json.loads(raw, parse_int=lambda s: int(s) if len(s) <= 20 else None))
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Algolia returned unreadable Hacker News thread data.") from None


def _markdown(html, url, deadline):
    if not html:
        return "", False
    doc = article.Document(deadline)
    doc.feed(html)
    doc.close()
    # HN supports a small HTML vocabulary. Ignore active content and media,
    # unwrap unknown formatting, and reuse the article reader's safe links,
    # escaping and code fences.
    for node in doc.nodes:
        if node.tag in {"script", "style", "iframe", "svg", "object", "template", "img"}:
            node.excluded = True
        elif node.tag not in {"p", "pre", "code", "a", "i", "em", "b", "strong", "br"}:
            node.tag = "span"
    writer = article.Markdown(url, doc.check)
    rendered = writer.render(doc.root).strip()
    if writer.truncated or len(rendered.encode()) > MAX_MARKDOWN_BYTES // 3:
        # Leave room for both the selected comment and story. Re-escape a
        # plain excerpt so cutting a long body cannot split a link or fence.
        excerpt = article._text(doc.root, limit=MAX_MARKDOWN_BYTES // 3)
        excerpt = excerpt.encode()[:MAX_MARKDOWN_BYTES // 8].decode(errors="ignore")
        return article._escape(excerpt) + " … (text shortened)", True
    return rendered, False


def _visible(node):
    return (not node.get("dead") and not node.get("deleted")
            and (node.get("text") or "").strip() not in {"", "[dead]", "[deleted]", "[removed]"})


def _time(node):
    if node.get("created_at"):
        return str(node["created_at"])[:40]
    if node.get("created_at_i") is not None:
        return datetime.fromtimestamp(node["created_at_i"], timezone.utc).isoformat()
    return ""


def _comment(node, depth, deadline):
    url = ITEM_URL + _id(node["id"])
    author = article._escape((node.get("author") or "[unknown]")[:100])
    stamp = article._escape(_time(node)) or "permalink"
    heading = "#" * min(depth + 3, 6)
    body, shortened = _markdown(node["text"], url, deadline)
    block = f"{heading} {author} · [{stamp}]({url})\n{body}" if body else ""
    return block, shortened


def _comments(parent, depth=0):
    for node in parent.get("children") or ():
        if not isinstance(node, dict) or node.get("type") != "comment":
            continue
        yield node, depth
        # A removed parent can still have public replies.
        if depth < DEFAULT_DEPTH_LIMIT:
            yield from _comments(node, depth + 1)


def _render(story, focus):
    deadline = time.monotonic() + article.MAX_SECONDS
    if story.get("type") != "story" or story.get("dead") or story.get("deleted"):
        raise ValueError("The Hacker News story is unavailable.")
    url = ITEM_URL + _id(story["id"])
    title = " ".join(unescape(story.get("title") or "Untitled Hacker News story").split())[:500]
    author = (story.get("author") or "[unknown]")[:100]
    stamp = _time(story)
    raw_link = story.get("url") or ""
    link = article.safe_link(raw_link, url) if len(raw_link) <= 4096 else None
    points = story.get("points")
    meta = [f"posted by {article._escape(author)}"]
    has_score = type(points) is int and 0 <= points <= 2**31 - 1
    if has_score:
        meta.append(f"{points} points")
    if stamp:
        meta.append(article._escape(stamp))
    parts = []
    count = 0
    truncated = False
    # Reserve space for the footer. Keep complete Markdown blocks.
    remaining = MAX_MARKDOWN_BYTES - 100

    def append(block, shortened=False):
        nonlocal remaining, truncated
        truncated |= shortened
        size = len(block.encode()) + 2
        if size > remaining:
            truncated = True
            return False
        parts.append(block)
        remaining -= size
        return True

    append(f"# {article._escape(title)}")
    append("**Hacker News** · " + " · ".join(meta))
    append(f"**Source:** {url}")
    if link:
        append(f"**Story link:** [Open the story]({link})")
    focus_id = _id(focus["id"]) if focus else None
    if focus:
        append("## Selected comment")
        selected, shortened = _comment(focus, 0, deadline) if _visible(focus) else ("", False)
        if selected:
            if append(selected, shortened):
                count += 1
        else:
            append(f"[This comment]({ITEM_URL}{focus_id}) is unavailable.")
    if story.get("text"):
        append(*_markdown(story["text"], url, deadline))
    append("## Top comments")
    for node, depth in _comments(story):
        if depth == DEFAULT_DEPTH_LIMIT and node.get("children"):
            truncated = True
        if not _visible(node) or not _id(node.get("id")):
            continue
        is_selected = _id(node["id"]) == focus_id
        if is_selected:
            # Keep the selected comment's place in the tree for its replies.
            block = "#" * min(depth + 3, 6) + f" [Selected comment]({ITEM_URL}{focus_id})"
            shortened = False
        else:
            if count >= MAX_COMMENTS:
                truncated = True
                break
            block, shortened = _comment(node, depth, deadline)
            if not block:
                continue
        if not append(block, shortened):
            break
        if not is_selected:
            count += 1
    if truncated:
        parts.append("(Thread shortened to fit the capture limit.)")
    elif not count:
        parts.append("(No public comments.)")
    return {
        "ok": True, "url": url, "title": title, "markdown": "\n\n".join(parts) + "\n",
        "metadata": {"author": author, **({"score": points} if has_score else {}), "created_at": stamp,
                     "source_url": ITEM_URL + focus_id if focus_id else url,
                     "story_url": link, "selected_comment_id": focus_id,
                     "comments_captured": count, "depth_limit": DEFAULT_DEPTH_LIMIT},
        "extraction_engine": "hn-algolia", "extracted_at": datetime.now(timezone.utc).isoformat(),
        "output_truncated": truncated, "comments_captured": count,
        "links": [{"href": link}] if link else [], "images": [], "screenshot_path": None,
    }


def extract_hn_thread(url):
    requested = item_id(url)
    if not requested:
        return {"ok": False, "code": "bad_url", "error": "Expected a Hacker News item link."}

    def fetch(item):
        node = _fetch_item(item)
        if not isinstance(node, dict) or _id(node.get("id")) != item:
            raise ValueError("Algolia returned an unexpected Hacker News item.")
        return node

    try:
        story = fetch(requested)
        focus = None
        if story.get("type") == "comment":
            focus = story
            story_id = _id(focus.get("story_id"))
            if not story_id:
                raise ValueError("Algolia could not identify the story for this comment.")
            story = fetch(story_id)
        kind = story.get("type")
        if kind in ("job", "poll"):
            return {"ok": False, "code": "unsupported_item",
                    "error": f"This Hacker News {kind} cannot be saved as a story thread."}
        return _render(story, focus)
    except article.ExtractionLimit:
        return {"ok": False, "code": "parse_failed", "error": "This thread exceeds the text processing limit."}
    except source_subscriptions.ServiceError as exc:
        return {"ok": False, "code": exc.code, "error": str(exc), **exc.details}
    except ValueError as exc:
        return {"ok": False, "code": "fetch_failed", "error": str(exc),
                **source_subscriptions.capture_network_facts(exc.__cause__)}
    except (TypeError, AttributeError, KeyError, OverflowError, OSError):
        return {"ok": False, "code": "parse_failed", "error": "Algolia returned invalid thread data."}
