# Scoring and sibling selection adapted from Mozilla Readability 0.6.0.
# https://github.com/mozilla/readability/blob/0.6.0/Readability.js
# Copyright (c) 2010 Arc90 Inc. Licensed under Apache-2.0.
# See third-party-notices/mozilla-readability-APACHE-2.0.txt.
# Modified for Uoink: stdlib HTML parsing, bounded work, metadata and Markdown.
"""Extract an article from already-fetched HTML. This module never uses the network.

This is a limited Python adaptation, not a complete browser DOM or a claim of
Mozilla Readability compatibility. A limit returns a failed attempt so the caller
can try another extractor without publishing a partial parse.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
import json
import re
import time
from urllib.parse import quote, urljoin, urlsplit

ENGINE = "readability_stdlib"
# 2 (3.18): code languages, images, figure and table captions, footnotes, math,
# layout tables, Q&A pages, robot checks and paywall teasers.
# 3 (3.20): preserve visible main landmarks inside page-layout wrappers.
# 4 (3.20): keep article columns beside contents panels, omit player prompts.
VERSION = "4"
MAX_INPUT = 8 * 1024 * 1024
MAX_NODES = 40000
MAX_DEPTH = 80
MAX_SECONDS = 2.0
MAX_MARKDOWN = 100000
MIN_TEXT = 200
MIN_BRIEF = 80
_SPACE = re.compile(r"\s+")
_COMMAS = re.compile(r"[,\u060c\ufe50\ufe10\ufe11\u2e41\u2e34\u2e32\uff0c]")
_POSITIVE = re.compile(r"article|body|content|entry|main|post|text|blog|story", re.I)
_NEGATIVE = re.compile(r"banner|comment|footer|masthead|promo|related|share|sidebar|sponsor|widget|advert|(?:^|[-_ ])ads?(?:$|[-_ ])", re.I)
# Keep wall prompts until the chosen content is checked. A wall class elsewhere
# in the document must not decide whether the selected prose is an article.
_UNLIKELY = re.compile(r"breadcrumb|combx|comment|disqus|footer|menu|related|replies|sidebar|social|share|sponsor|advert|popup|cookie|(?:^|[-_ ])(?:ads?|promo|banner)(?:$|[-_ ])"
                       # Wiki contents boxes, navigation boxes, category bars and [edit] links.
                       # A toc-main-content or toc_article_body class labels the
                       # article column in layouts with a table of contents.
                       # A separate toc, sidebar or promo token still excludes it.
                       r"|(?:^|[-_ ])toc(?![-_](?:main|article)[-_](?:content|body)(?:$|[-_ ]))(?:$|[-_ ])"
                       r"|navbox|catlinks|editsection", re.I)
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_HIDDEN = set("script style template noscript svg canvas iframe object".split())
_NOISE = set("header nav footer aside form button input select textarea".split())
_BLOCK = set("article section div p pre blockquote table ul ol li dl h1 h2 h3 h4 h5 h6".split())
_WALL = re.compile(r"(?:sign\s*in|log\s*in|subscribe|subscription|register|create an account)\s+(?:is required|required|to (?:read|continue|view|access|unlock))|(?:subscriber|members?)[- ]only|already a subscriber|unlock (?:this|the|full) article|purchase (?:a )?subscription", re.I)
_JS = re.compile(r"enable javascript|javascript is (?:not available|disabled|required)|requires javascript|please turn on javascript", re.I)
# Robot checks and "keep reading" teasers. A teaser is a few paragraphs and
# then a subscribe prompt: saving it as the article would hide that the rest
# is missing.
_BOT = re.compile(r"checking (?:your browser|if the site connection is secure)|verify(?:ing)? (?:that )?you are (?:a )?human|are you a robot|press (?:and|&) hold|unusual traffic from your|enable javascript and cookies|complete the security check|attention required", re.I)
_TEASER = re.compile(r"(?:subscribe|sign in|log in|register)(?: now)? to (?:continue|keep) reading|keep reading with a (?:subscription|free account)|already a subscriber|this (?:article|story) is (?:only )?(?:for|available to) (?:subscribers|members)|subscribers get (?:every|full|unlimited)|to read the full (?:article|story)", re.I)
MAX_TEASER = 2000
# The prompt says the article goes on behind it (not just "subscribe").
_CONTINUES = re.compile(r"(?:subscribe|sign in|log in|register)(?: now)? to (?:continue|keep) reading|keep reading with a "
                        r"(?:subscription|free account)|to (?:read|see) the (?:full|rest of the) (?:article|story)|"
                        r"this (?:article|story) is (?:only )?(?:for|available to) (?:subscribers|members)|"
                        r"the rest of (?:this|the) (?:article|story)|unlock (?:this|the full) (?:article|story)", re.I)
_LANG = re.compile(r"(?:^|\s)(?:language|lang|highlight-source)-([A-Za-z0-9_+#.-]{1,24})(?=\s|$)")
_GUTTER = re.compile(r"(?:^|\s)(?:linenos|linenodiv|lineno|rouge-gutter|line-numbers-rows|hljs-ln-numbers)(?:\s|$)")
_FN_REF = re.compile(r"^#(?:user-content-)?(?:fn|footnote-?)(?!ref)[:._-]?(\w[\w.-]{0,19})$", re.I)
_FN_ITEM = re.compile(r"^(?:user-content-)?(?:fn|footnote-?)(?!ref)[:._-]?(\w[\w.-]{0,19})$", re.I)
_FN_BACK = re.compile(r"^#(?:user-content-)?(?:fnref|footnote-?ref)", re.I)
_BYLINE = re.compile(r"(?:^|[\s_-])(?:byline|author|writtenby)(?:$|[\s_-])", re.I)
_TITLE_SEPARATOR = re.compile(r" [|\-–—\\/>»] ")
# Lead image sources in preference order. Relative URLs resolve like links.
_IMAGE_KEYS = ("og:image", "og:image:url", "twitter:image", "twitter:image:src", "image_src")
_LOADER = re.compile(r"^(?:loading(?:\s+(?:the\s+)?(?:reader|article|page|content|app|application|data))?|please wait)(?:[.!\u2026 ]|\bplease wait)*$", re.I)


class ExtractionLimit(ValueError):
    pass


@dataclass(eq=False, slots=True)
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    parent: Node | None = None
    children: list = field(default_factory=list)
    excluded: bool = False
    length: int = 0
    links: int = 0
    commas: int = 0
    score: float = 0.0

    @property
    def hint(self):
        return self.attrs.get("class", "") + " " + self.attrs.get("id", "")

    @property
    def density(self):
        return self.links / max(1, self.length)


class Document(HTMLParser):
    def __init__(self, deadline):
        super().__init__(convert_charrefs=True)
        self.root = Node("document")
        self.stack = [self.root]
        self.nodes = [self.root]
        self.deadline = deadline

    def check(self):
        if time.monotonic() > self.deadline:
            raise ExtractionLimit("time limit")

    def handle_starttag(self, tag, attrs):
        self.check()
        if len(self.nodes) >= MAX_NODES or len(self.stack) >= MAX_DEPTH:
            raise ExtractionLimit("HTML structure limit")
        # Common omitted end tags. This is deliberately not an HTML5 DOM.
        if tag in {"p", "li", "tr", "td", "th"} and self.stack[-1].tag == tag:
            self.stack.pop()
        if tag in _BLOCK and self.stack[-1].tag == "p":
            self.stack.pop()
        node = Node(tag, {k: (v or "")[:4096] for k, v in attrs[:80]}, self.stack[-1])
        node.parent.children.append(node)
        self.nodes.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.check()
        self.stack[-1].children.append(data)


def _text(node, *, raw=False, limit=MAX_INPUT, blocks=False):
    parts, size, stack = [], 0, [node]
    while stack and size < limit:
        item = stack.pop()
        if isinstance(item, str):
            parts.append(item[:limit - size])
            size += len(parts[-1])
        elif not item.excluded:
            if blocks and item.tag in _BLOCK:
                stack.append("\n")
            stack.extend(reversed(item.children))
            if blocks and item.tag in _BLOCK:
                stack.append("\n")
    text = "".join(parts)
    return text if raw else _SPACE.sub(" ", text).strip()


def _value(value):
    if isinstance(value, str):
        return _SPACE.sub(" ", unescape(value)).strip()[:500]
    if isinstance(value, dict):
        return _value(value.get("name"))
    if isinstance(value, list):
        return ", ".join(filter(None, (_value(v) for v in value[:10])))[:500]
    return ""


def _similarity(text, title):
    """Readability's _textSimilarity: the share of title words found in text."""
    words = set(filter(None, re.split(r"\W+", text.lower())))
    title_words = list(filter(None, re.split(r"\W+", title.lower())))
    if not words or not title_words:
        return 0
    missing = " ".join(w for w in title_words if w not in words)
    return 1 - len(missing) / len(" ".join(title_words))


def _matches_title(text, title):
    # Readability compares with the <title> minus its site part: the text before
    # the last separator, or after the first when that leaves under three words.
    forms = [title]
    separators = list(_TITLE_SEPARATOR.finditer(title))
    if separators:
        main = title[:separators[-1].start()]
        forms.append(main if len(main.split()) >= 3 else title[separators[0].end():])
    return any(_similarity(text, form) > .75 for form in forms)


def _ld_title(headline, name, title):
    # Some sites put a description or their own name in one of the two. As in
    # Readability, the headline wins only when it matches the page <title> and
    # the name does not; Wikipedia's headline is the article's short description.
    if headline and name and headline != name:
        return headline if _matches_title(headline, title) and not _matches_title(name, title) else name
    return name or headline


def _metadata(doc, base):
    meta, ld, images = {}, {}, {}
    budget = 128000
    for node in doc.nodes:
        if node.tag == "meta":
            key = (node.attrs.get("property") or node.attrs.get("name") or "").lower()
            if key and len(meta) < 100:
                meta[key] = _value(node.attrs.get("content"))
            # The first lead image of each kind, from the raw attribute so a
            # long CDN URL is not cut at the display-value limit.
            if key in _IMAGE_KEYS and not images.get(key) and node.attrs.get("content", "").strip():
                images[key] = safe_link(node.attrs["content"], base)
        if (node.tag == "link" and "image_src" in node.attrs.get("rel", "").lower().split()
                and not images.get("image_src") and node.attrs.get("href", "").strip()):
            images["image_src"] = safe_link(node.attrs["href"], base)
        if node.tag == "title":
            meta.setdefault("html_title", _text(node, limit=500))
        if node.tag == "script" and node.attrs.get("type", "").lower() == "application/ld+json" and budget > 0:
            text = _text(node, raw=True, limit=budget + 1)
            budget -= len(text)
            if budget < 0:
                continue
            try:
                pending = [json.loads(text)]
                for _ in range(500):
                    if not pending:
                        break
                    value = pending.pop()
                    if isinstance(value, list):
                        pending.extend(value[:100])
                    elif isinstance(value, dict):
                        types = value.get("@type", [])
                        types = [types] if isinstance(types, str) else types
                        if isinstance(types, list) and any(str(t).endswith(("Article", "Posting", "Report", "Recipe", "HowTo", "Review"))
                                                           for t in types):
                            ld.setdefault("names", (_value(value.get("headline")), _value(value.get("name"))))
                            ld.setdefault("author", _value(value.get("author")))
                            ld.setdefault("published_date", _value(value.get("datePublished")))
                            ld.setdefault("site_name", _value(value.get("publisher")))
                        if "@graph" in value:
                            pending.append(value["@graph"])
            except (ValueError, RecursionError, TypeError):
                pass
    def first(*keys):
        return next((meta[k] for k in keys if meta.get(k)), None)
    result = {
        "title": (_ld_title(*ld.get("names", ("", "")), meta.get("html_title", ""))
                  or first("og:title", "twitter:title", "title", "html_title")),
        "author": ld.get("author") or first("author", "article:author", "byl", "byline", "dc.creator"),
        "published_date": ld.get("published_date") or first("article:published_time", "datepublished", "date", "pubdate", "dc.date", "dcterms.created"),
        "site_name": ld.get("site_name") or first("og:site_name", "application-name"),
        "image": next((images[k] for k in _IMAGE_KEYS if images.get(k)), None),
    }
    bylines, headings = [], []
    for node in doc.nodes:
        if (not result["author"] and node.tag not in {"html", "body", "main", "article"}
                and node.tag not in _HIDDEN and _BYLINE.search(node.hint)):
            text = _text(node, limit=201)
            if text and len(text) <= 200:
                bylines.append(text)
        if node.tag == "h1" and len(headings) < 10:
            headings.append(_text(node, limit=500))
    if not result["title"]:
        result["title"] = next(filter(None, headings), None)
    if bylines:
        result["author"] = min(bylines, key=len)
    _split_site_from_title(result, headings)
    return {k: v for k, v in result.items() if v}


def _split_site_from_title(result, headings):
    # "Alder Bend | Valleypedia": drop the site part when it is the known site
    # name, or when an <h1> is exactly the rest (then the rest is the title and
    # the part after the separator names the site).
    title, site = result.get("title") or "", (result.get("site_name") or "").casefold()
    separators = list(_TITLE_SEPARATOR.finditer(title))
    if not separators:
        return
    head, tail = title[:separators[-1].start()].strip(), title[separators[-1].end():].strip()
    lead, rest = title[:separators[0].start()].strip(), title[separators[0].end():].strip()
    if site and head and tail.casefold() == site:
        result["title"] = head
    elif site and rest and lead.casefold() == site:
        result["title"] = rest
    elif (not site and head and 0 < len(tail.split()) <= 5
          and any(h.casefold() == head.casefold() for h in headings if h)):
        result["title"], result["site_name"] = head, tail


def _prepare(doc):
    for node in doc.nodes:
        a = node.attrs
        hidden = ("hidden" in a or a.get("aria-hidden") == "true" or
                  re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", a.get("style", ""), re.I))
        noise = (node.tag in _NOISE or a.get("role") in {"navigation", "complementary", "menu", "contentinfo"}
                 # Line numbers beside highlighted code are not part of the code.
                 or _GUTTER.search(a.get("class", "")) is not None
                 or "vjs-no-js" in a.get("class", "").split()
                 or (node.tag == "td" and "gutter" in a.get("class", "").split()))
        node.excluded = bool((node.parent and node.parent.excluded) or hidden or noise or node.tag in _HIDDEN or node.tag == "head")

    # Layout wrappers can mention "footer" or "sidebars" while containing the
    # whole page. Preserve a visible main landmark and its ancestors from the
    # class-name heuristic. Hidden content and semantic chrome still win.
    main_containers = set()
    for node in reversed(doc.nodes):
        if not node.excluded and (node.tag == "main" or node.attrs.get("role") == "main" or node in main_containers):
            main_containers.add(node)
            if node.parent is not None:
                main_containers.add(node.parent)
    for node in doc.nodes:
        # Root classes carry skin and feature flags ("main-menu-pinned-disabled"),
        # not a content role. Readability never strips <body> as unlikely either.
        unlikely = (node.tag not in {"html", "body"} and node not in main_containers
                    and _UNLIKELY.search(node.hint))
        node.excluded = bool(node.excluded or (node.parent and node.parent.excluded) or unlikely)
    for node in reversed(doc.nodes):
        if node.excluded:
            continue
        for child in node.children:
            if isinstance(child, str):
                text = _SPACE.sub(" ", child).strip()
                node.length += len(text)
                node.commas += len(_COMMAS.findall(text))
            elif not child.excluded:
                node.length += child.length
                node.links += child.links
                node.commas += child.commas
        if node.tag == "a":
            node.links = node.length


def _choose(doc):
    candidates = set()
    for node in doc.nodes:
        if node.excluded or node.length < 25:
            continue
        is_text = node.tag in {"p", "pre", "td", "li", "blockquote"}
        if node.tag == "div":
            is_text = not any(isinstance(c, Node) and c.tag in _BLOCK for c in node.children)
        if not is_text:
            continue
        score = (2 + node.commas + min(node.length // 100, 3)) * (1 - node.density)
        parent = node.parent
        for divisor in (1, 2):
            if parent is None:
                break
            if parent not in candidates:
                parent.score = (5 if parent.tag in {"div", "article", "main"} else 0)
                parent.score += 25 * bool(_POSITIVE.search(parent.hint))
                parent.score -= 25 * bool(_NEGATIVE.search(parent.hint))
                candidates.add(parent)
            parent.score += score / divisor
            parent = parent.parent
    # Document order breaks ties, independent of object hashes.
    ranked = [n for n in doc.nodes if n in candidates and n.tag not in {"document", "html"} and n.density < 0.6]
    for node in ranked:
        node.score *= 1 - node.density
    if not ranked:
        return []
    best = max(ranked, key=lambda n: n.score)
    # As in Readability: when other top candidates score close to the best one
    # (a question and its answers, a body split into posts), use the nearest
    # ancestor that holds the best one and at least two of them.
    top = sorted(ranked, key=lambda n: -n.score)[1:6]
    alternatives = [n for n in top if n.score >= best.score * .75 and not _contains(n, best) and not _contains(best, n)]
    if len(alternatives) >= 2:
        parent = best.parent
        while parent is not None and parent.tag not in {"document", "html", "body"}:
            if sum(_contains(parent, n) for n in alternatives) >= 2:
                best = parent
                break
            parent = parent.parent
    # Lift one-child wrappers to recover adjacent headings and later sections.
    while best.parent and best.parent.tag not in {"document", "html", "body"}:
        siblings = [n for n in best.parent.children if isinstance(n, Node) and not n.excluded and n.length]
        if len(siblings) != 1:
            break
        best = best.parent
    siblings = best.parent.children if best.parent else [best]
    threshold = max(10, best.score * .2)
    chosen = []
    for node in siblings:
        if not isinstance(node, Node) or node.excluded:
            continue
        bonus = best.score * .2 if node.attrs.get("class") and node.attrs.get("class") == best.attrs.get("class") else 0
        prose = node.tag == "p" and node.length > 80 and node.density < .25
        heading = node.tag in {"h1", "h2"} and node.density == 0
        figure = node.tag in {"figure", "picture"} and node.density < .5
        if node is best or node.score + bonus >= threshold or prose or heading or figure:
            chosen.append(node)
    return chosen


def _contains(ancestor, node):
    while node is not None:
        if node is ancestor:
            return True
        node = node.parent
    return False


def safe_link(href, url):
    if not href or any(ord(c) < 32 for c in href) or "\\" in href:
        return None
    try:
        target = urljoin(url, href.strip())
        parsed = urlsplit(target)
        if (parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            return None
        return quote(target, safe=":/?#@!$&'*+,;=%")
    except ValueError:
        return None


def _descendants(node):
    stack = list(reversed(node.children))
    while stack:
        item = stack.pop()
        if isinstance(item, Node):
            yield item
            stack.extend(reversed(item.children))


def _layout_table(table, inside, rows):
    # Close to Readability's data-table test: a caption, a header row or <th>
    # cells mean data; nested tables, headings, lists or a single column mean
    # layout.
    if table.attrs.get("role") in {"presentation", "none"}:
        return True
    if any(isinstance(c, Node) and c.tag in {"caption", "thead"} for c in table.children):
        return False
    if any(n.tag in {"table", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "blockquote"} for n in inside):
        return True
    if any(n.tag == "th" for n in inside):
        return False
    return max(map(len, rows), default=0) <= 1


def _code_language(pre):
    # language-x / lang-x / highlight-source-x, or data-lang, on the <pre>, its
    # <code>, or a highlighter wrapper a few levels up.
    nodes = [pre] + [c for c in pre.children if isinstance(c, Node) and c.tag == "code"][:1]
    parent = pre.parent
    for _ in range(5):
        if parent is None or parent.tag in {"article", "main", "body", "document"}:
            break
        nodes.append(parent)
        parent = parent.parent
    for node in nodes:
        lang = node.attrs.get("data-lang") or node.attrs.get("data-language") or ""
        match = _LANG.search(node.attrs.get("class", ""))
        lang = (lang or (match[1] if match else "")).strip().lower()
        if re.fullmatch(r"[a-z0-9_+#.-]{1,24}", lang) and lang not in {"none", "plaintext", "nohighlight"}:
            return lang
    return ""


# Tracking pixels and beacons: never saved as images (a viewer that loads them
# tells a third party the page was opened).
_PIXEL_SIZE = re.compile(r"^\s*[01](?:\.0*)?\s*(?:px)?\s*$", re.I)
_BEACON = re.compile(
    r"^https?://(?:[^/?#]*\.)?(?:google-analytics\.com|doubleclick\.net|googletagmanager\.com|"
    r"scorecardresearch\.com|quantserve\.com|bat\.bing\.com)(?:[/?#:]|$)"
    r"|^https?://(?:[^/?#]*\.)?facebook\.com/tr(?:[/?#]|$)"
    r"|/(?:pixel|beacon|1x1|spacer|blank|clear|transparent|track|tracking|open)"
    r"(?:\.(?:gif|png|jpe?g|webp))?(?:[?#]|$)", re.I)


def is_pixel(attrs, src):
    return bool(_PIXEL_SIZE.match(attrs.get("width", "x")) or _PIXEL_SIZE.match(attrs.get("height", "x"))
                or _BEACON.search(src or ""))


def _image_source(attrs, url):
    # Lazy loaders keep the real image in data-src (or a srcset) and a 1px
    # placeholder in src.
    for key in ("data-src", "data-lazy-src", "data-original", "src", "data-srcset", "srcset"):
        value = attrs.get(key, "").strip()
        if key.endswith("srcset"):
            value = re.split(r",\s+", value)[0].strip().split(" ")[0]
        if value and not value.lower().startswith("data:"):
            link = safe_link(value, url)
            if link:
                return None if is_pixel(attrs, link) else link
    return None


def _escape(text):
    text = _SPACE.sub(" ", text)
    return re.sub(r"([\\`*_[\]])", r"\\\1", text).replace("<", "&lt;").replace(">", "&gt;")


class Markdown:
    def __init__(self, url, check, roots=()):
        self.url, self.check = url, check
        self.roots = set(roots)
        self.links = []
        self.truncated = False

    def clutter(self, node):
        # Inside the chosen content, as in Readability's conditional cleaning:
        # a box that is mostly one link ("Read next: ...") and a short byline
        # (already in the metadata) are not the article.
        # A span is inline: a name inside a sentence stays in the sentence.
        if node in self.roots or node.tag not in {"div", "section", "aside", "p"}:
            return False
        if node.tag in {"div", "section", "aside"} and node.length and node.density > .6 and node.length < 300 and not any(
                n.tag in {"img", "pre", "table", "ul", "ol"} for n in _descendants(node)):
            return True
        return node.length < 100 and _BYLINE.search(node.hint) is not None

    def cap(self, text):
        if len(text) > MAX_MARKDOWN:
            self.truncated = True
        return text[:MAX_MARKDOWN]

    def render(self, node):
        self.check()
        if isinstance(node, str):
            return _escape(node)
        if node.excluded or self.clutter(node):
            return ""
        tag = node.tag
        if tag == "pre":
            code = _text(node, raw=True, limit=MAX_MARKDOWN).strip("\n")
            fence = "`" * max(3, 1 + max((len(m[0]) for m in re.finditer(r"`+", code)), default=0))
            return self.cap(f"\n\n{fence}{_code_language(node)}\n{code}\n{fence}\n\n")
        if tag == "img":
            src = _image_source(node.attrs, self.url)
            if not src:
                return ""
            return f"![{_escape(node.attrs.get('alt', '')).strip()}]({src})"
        if tag == "math":
            # MathML: keep the TeX source when the page carries it.
            note = next((n for n in _descendants(node) if n.tag == "annotation"
                         and "tex" in n.attrs.get("encoding", "").lower()), None)
            tex = (_text(note, raw=True) if note else node.attrs.get("alttext", "") or _text(node)).strip()
            # "<" in TeX is \lt: a bare "<" could open an HTML tag in a Markdown app.
            tex = tex.replace("<", "\\lt ")
            if not tex:
                return ""
            if node.attrs.get("display") == "block":
                # Display math keeps its line breaks (aligned equations), never a blank line.
                lines = [re.sub(r"[ \t]+", " ", line).strip() for line in tex.splitlines()]
                body = "\n".join(line for line in lines if line)
                return f"\n\n$${body}$$\n\n" if "\n" not in body else f"\n\n$$\n{body}\n$$\n\n"
            return f"${_SPACE.sub(' ', tex)}$"
        if tag == "table":
            inside = [n for n in _descendants(node) if not n.excluded]
            pres = [n for n in inside if n.tag == "pre" and not any(_contains(p, n) for p in inside if p.tag == "pre" and p is not n)]
            if pres and sum(n.length for n in pres) >= node.length * .9:
                # A table around highlighted code (line numbers in one cell).
                return self.cap("".join(self.render(n) for n in pres))
            caption = next((c for c in node.children if isinstance(c, Node) and c.tag == "caption" and not c.excluded), None)
            caption = self.render(caption).strip() if caption else ""
            trs, stack = [], list(reversed(node.children))
            while stack:
                child = stack.pop()
                if not isinstance(child, Node) or child.excluded:
                    continue
                if child.tag == "tr":
                    trs.append([c for c in child.children if isinstance(c, Node) and c.tag in {"th", "td"} and not c.excluded])
                elif child.tag != "table":
                    stack.extend(reversed(child.children))
            if _layout_table(node, inside, trs):
                # Email and old-site layout tables: the cells are the page, in order.
                blocks = (self.render(c).strip() for cells in trs for c in cells)
                return self.cap("".join(f"\n\n{b}\n\n" for b in blocks if b))
            rows = [cells for cells in ([self.render(c).strip().replace("|", "\\|").replace("\n", " ") for c in tr]
                                        for tr in trs) if cells]
            if not rows:
                return ""
            width = min(20, max(map(len, rows)))
            if any(len(r) > width for r in rows):
                self.truncated = True
            lines = ["| " + " | ".join((r + [""] * width)[:width]) + " |" for r in rows]
            lines.insert(1, "| " + " | ".join(["---"] * width) + " |")
            return self.cap("\n\n" + (caption + "\n\n" if caption else "") + "\n".join(lines) + "\n\n")
        parts, size = [], 0
        for child in node.children:
            if (isinstance(child, str) and child.isspace() and
                    tag in {"article", "main", "section", "div", "body", "ul", "ol", "header"}):
                continue
            part = self.render(child)
            if not part:
                continue
            if parts and parts[-1].endswith("\n\n") and part.startswith("\n"):
                part = part.lstrip("\n")
            parts.append(part)
            size += len(part)
            if size > MAX_MARKDOWN:
                self.truncated = True
                break
        inner = self.cap("".join(parts))
        if tag == "a":
            raw_href = node.attrs.get("href", "").strip()
            ref = _FN_REF.match(raw_href)
            if ref and len(_text(node).strip()) <= 6:  # the words shown ("[100]"), not escaped Markdown
                return f"[^{ref[1]}]"
            if _FN_BACK.match(raw_href) or "backref" in node.attrs.get("class", "") or inner.strip() in {"↩", "↩︎", "^"}:
                return ""
            href = safe_link(node.attrs.get("href"), self.url)
            if href and inner.strip():
                if len(self.links) < 50 and {"href": href} not in self.links:
                    self.links.append({"href": href})
                return self.cap(f"[{inner.strip()}]({href})")
        if tag == "code":
            text = _text(node, limit=MAX_MARKDOWN)
            fence = "`" * (1 + max((len(m[0]) for m in re.finditer(r"`+", text)), default=0))
            padding = " " if text.startswith("`") or text.endswith("`") else ""
            return self.cap(f"{fence}{padding}{text}{padding}{fence}")
        if tag in {"strong", "b", "em", "i"}:
            mark = "**" if tag in {"strong", "b"} else "*"
            return self.cap(mark + inner.strip() + mark)
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            return self.cap("\n\n" + "#" * int(tag[1]) + " " + inner.strip() + "\n\n")
        if tag == "blockquote":
            return self.cap("\n\n" + "\n".join("> " + line for line in inner.strip().splitlines()) + "\n\n")
        if tag == "li":
            note = _FN_ITEM.match(node.attrs.get("id", "")) if node.parent and node.parent.tag == "ol" else None
            if note:
                return self.cap(f"\n[^{note[1]}]: " + inner.strip().replace("\n", "\n    ") + "\n")
            marker = "1. " if node.parent and node.parent.tag == "ol" else "- "
            return self.cap("\n" + marker + inner.strip().replace("\n", "\n   ") + "\n")
        if tag in _BLOCK or tag in {"main", "header", "figure", "figcaption", "caption"}:
            return self.cap("\n\n" + inner.strip() + "\n\n")
        if tag == "br":
            return "\n"
        if tag == "hr":
            return "\n\n---\n\n"
        return inner


def _solid_prose(text):
    return (len(text) >= MIN_BRIEF and len(text.split()) >= 12
            and sum(c.isalpha() for c in text) >= len(text) * .6
            and bool(re.search(r"[.!?]", text)))


def _units(text):
    # Count distinct sentences/blocks so repeated account copy cannot drown out
    # a wall prompt. Keep block boundaries for headings and Markdown fallbacks.
    units = {}
    for part in re.split(r"(?<=[.!?…])\s+|[\r\n]+", text or ""):
        part = _SPACE.sub(" ", part).strip(" \t#>*-_").casefold()
        if part:
            units[part] = units.get(part, 0) + 1
    return units


def _teaser(units):
    """"preview" when a short body ends in two or more subscribe prompts and
    says the article goes on (a continue-reading prompt, or text cut off with
    an ellipsis); "maybe" for the same ending without that evidence (a short
    article with a newsletter box: saved, and labeled); else None."""
    ordered = list(units)
    tail = ordered[-6:]
    prompts = [u for u in tail if sum(len(m[0]) for m in _TEASER.finditer(u)) >= len(u) * .35
               or sum(len(m[0]) for m in _WALL.finditer(u)) >= len(u) * .35]
    other = sum(len(u) for u in ordered if u not in prompts)
    if len(prompts) < 2 or other >= MAX_TEASER:
        return None
    cut = any(u.endswith(("…", "...")) for u in tail if u not in prompts)
    return "preview" if cut or any(_CONTINUES.search(u) for u in prompts) else "maybe"


def maybe_paywall_preview(text):
    """A saved short page that ends like a paywall preview, for its label."""
    return _teaser(_units(text)) == "maybe"


def text_diagnostic(text, *, script_backed=False, allow_short=False):
    """Judge chosen prose, not page chrome. Never echo page data in diagnostics."""
    units = _units(text)

    def substance(pattern):
        # A mention inside a report is not a prompt. Measure phrase coverage,
        # with no length ceiling, including prompts repeated without punctuation.
        prompts = {u for u in units if sum(len(m[0]) for m in pattern.finditer(u)) >= len(u) * .35}
        other = sum(len(u) for u in units if u not in prompts)
        return prompts and other < MIN_TEXT and (len(prompts) >= 2 or sum(map(len, prompts)) >= other * .5)

    text = _SPACE.sub(" ", text or "").strip()
    if substance(_WALL) or _teaser(units) == "preview":
        return "article body not found: login or paywall page"
    if substance(_BOT):
        return "article body not found: robot check page"
    if substance(_JS):
        return "article body not found: empty JavaScript page"
    if script_backed:
        total = sum(len(u) * count for u, count in units.items())
        repeated = any(count >= 3 and len(u) <= 160 and len(u) * count >= total * .8
                       for u, count in units.items())
        loader = bool(units) and all(_LOADER.fullmatch(u) for u in units)
        if len(text) < 40 or repeated or loader:
            return "article body not found: empty JavaScript page"
    if len(text) < MIN_TEXT and not (allow_short and _solid_prose(text)):
        return "article body not found: too little main text"
    return None


def extract(html: bytes | str, url: str) -> dict:
    """Return bounded Markdown and attribution; accept HTML, never a URL fetch."""
    result = {"ok": False, "extraction_engine": ENGINE, "extraction_version": VERSION,
              "url": url, "markdown": "", "metadata": {}, "links": [], "images": [],
              "screenshot_path": None, "article_status": "not_found"}
    doc = Document(time.monotonic() + MAX_SECONDS)
    try:
        if len(html) > MAX_INPUT:
            raise ExtractionLimit("input size limit")
        if isinstance(html, bytes):
            # Honor common HTML charset declarations without third-party sniffers.
            declaration = re.search(br'charset\s*=\s*["\x27]?([a-zA-Z0-9_-]+)', html[:4096])
            encoding = declaration[1].decode("ascii") if declaration else "utf-8-sig"
            try:
                html = html.decode(encoding, errors="replace")
            except (LookupError, UnicodeError):
                html = html.decode("utf-8", errors="replace")
        # HTML input preprocessing normalizes newlines, including inside pre/code.
        html = html.replace("\r\n", "\n").replace("\r", "\n")
        for offset in range(0, len(html), 16384):
            doc.check()
            doc.feed(html[offset:offset + 16384])
        doc.close()
        base = next((n.attrs["href"] for n in doc.nodes if n.tag == "base" and "href" in n.attrs), None)
        base = safe_link(base, url) or url
        result["metadata"] = _metadata(doc, base)
        result["title"] = result["metadata"].get("title")
        _prepare(doc)
        chosen = _choose(doc)
        length = sum(n.length for n in chosen)
        result["article_text_length"] = length
        text = "\n".join(_text(n, raw=True, blocks=True) for n in chosen)
        # A titled brief needs a prose paragraph, not just a heading or menu.
        brief = False
        if length < MIN_TEXT and result["title"]:
            chosen_set = set(chosen)
            in_content = set()
            for node in doc.nodes:
                if not node.excluded and (node in chosen_set or node.parent in in_content):
                    in_content.add(node)
            brief = any(n.tag == "p" and n.density < .25 and _solid_prose(_text(n)) for n in in_content)
        diagnostic = text_diagnostic(text, script_backed=any(n.tag == "script" for n in doc.nodes),
                                     allow_short=brief)
        if diagnostic:
            result.update(code="article_body_not_found", diagnostic=diagnostic, error=diagnostic)
            return result
        renderer = Markdown(base, doc.check, chosen)
        markdown = renderer.cap("".join(renderer.render(n) for n in chosen)).strip()
        doc.check()
        result.update(ok=True, markdown=markdown, links=renderer.links,
                      article_status="short_article" if length < MIN_TEXT else "found",
                      output_truncated=renderer.truncated)
        if length < MIN_TEXT:
            result["diagnostic"] = "short article"
        if maybe_paywall_preview(text):
            # Saved, since it may be the whole article, and labeled in case it is not.
            result.update(preview_hint=True, diagnostic="short article: may be a paywall preview")
        return result
    except ExtractionLimit as exc:
        diagnostic = "article body not found: " + str(exc)
        result.update(code="article_extraction_limit", diagnostic=diagnostic, error=diagnostic)
        return result
