"""Shelf routing: pick a shelf for a save from what is already on this computer.

Everything here is local. A save's own words (title, post text, a quoted post,
tags, the transcript once it exists), its author, the user's folder from an
import, and the shelves the user already has all count as evidence. The
optional local embedding model adds a nearest-shelf vote when it is installed;
the lexical nearest-shelf vote works without it. Nothing calls a remote model.

A wrong shelf is worse than Uncategorized, so a decision needs either one
strong signal or two that agree. Short videos with little text get a default
"Clips" shelf instead of Uncategorized when nothing better is known.

The module is standalone (stdlib, plus numpy only when vectors are passed in)
so tests and the CLI can use it without the helper running.
"""
from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlsplit

FALLBACK = "Uncategorized"
CLIPS_SHELF = "Clips"
SHORT_CLIP_SECONDS = 90
THIN_TEXT_WORDS = 25
SHELF_NAME_MAX = 64
SHELF_NAME_RULE = f"a name of 1 to {SHELF_NAME_MAX} characters that also works as a folder name"
MOVE_LOG_BATCHES = 50
HINT_CAP = 5000
HINT_TTL_SECONDS = 45 * 24 * 3600
MAX_MOVES = 5000

# Keyword evidence: a confident topic needs this much weighted evidence and
# this lead over the runner-up. A specific keyword in the title is 2, in the
# body 1; a word with everyday meanings counts half.
KEYWORD_CONFIDENT = 2.0
KEYWORD_MARGIN = 1.0
KEYWORD_WEAK = 1.0
TRANSCRIPT_WEIGHT = 0.5

# Lexical nearest shelf (k nearest saves already on a shelf).
KNN_K = 7
KNN_FLOOR = 0.12
KNN_STRONG_SIM = 0.30
KNN_STRONG_SHARE = 0.70
KNN_TWIN_SIM = 0.50
KNN_TWIN_SHARE = 0.85
KNN_WEAK_SIM = 0.18
KNN_WEAK_SHARE = 0.55
MIN_SHELF_ITEMS = 3

# Author habit: enough of this author's saves sit on one shelf.
AUTHOR_MIN_ITEMS = 2
AUTHOR_STRONG_SHARE = 0.80
AUTHOR_STRONG_ITEMS = 3

# Embedding nearest shelf (cosine against shelf profiles). Each model has
# its own scale. "gemma" is the optional EmbeddingGemma search model; its
# numbers are conservative and were not calibrated on the real model.
# "static" is the bundled potion-base-8M table (local_embed.py), calibrated
# on tests/fixtures/shelves. Below "weak" the save stays where it is.
EMBED_STRONG = 0.55
EMBED_MARGIN = 0.06
EMBED_WEAK = 0.45
EMBED_TIERS = {
    "gemma": {"strong": EMBED_STRONG, "margin": EMBED_MARGIN, "weak": EMBED_WEAK},
    "static": {"strong": 0.55, "margin": 0.04, "weak": 0.45},
}
# A shelf's profile is the mean of its saves plus this much of its name
# (and topic words). A shelf with too few saves is matched on its name
# alone, which must clear a higher bar.
NAME_WEIGHT = 0.5
NAME_ONLY_BONUS = 0.08

# New shelf proposals during Tidy.
CLUSTER_MIN = 4
CLUSTER_MAX_SHELVES = 6

# Words that also have everyday meanings: they count half as keyword
# evidence, so "interview" in a music interview is not a job-hunt signal.
GENERIC_KEYWORDS = frozenset("""
interview promotion focus schedule calendar habit threads shorts reels
transformer notion claude gemini rag dx founder investor creator
engagement viral follower workflow automation resume copilot subscribers
productivity obsidian
""".split())

# Hashtags that say where a post was meant to travel, not what it is about.
_FORMAT_HASHTAGS = re.compile(
    r"(?<!\w)#(?:shorts?|fyp|foryou|foryoupage|reels?|viral|trending|explore|tiktok|"
    r"youtubeshorts|instagood|reelsinstagram|xyzbca)\b", re.IGNORECASE)

_STOPWORDS = frozenset("""
a about above after again against all almost also always am an and any are
around as at away back be because been before being below between both but by
came can cannot could did do does doing done down during each either else
even ever every few for from further get gets getting got had has have having
he her here hers herself him himself his how however i if in into is it its
itself just let lets like likes made make makes many may me might more most
much must my myself never new next no nor not now of off often on once one
only or other our ours ourselves out over own per put quite rather really
same see seen she should since so some something still such than that the
their theirs them themselves then there these they thing things this those
though through to too two under until up upon us use used using very via
want was way we well were what when where which while who whom why will
with within without would yet you your yours yourself yourselves
im ive dont doesnt didnt cant wont isnt arent youre thats theres
today day days week weeks year years time times first last best better good
great big little lot lots kind sort part look looks looking going go goes
know think thought say says said tell told show shows showing watch watched
watching video videos clip clips post posts thread reply replies tweet tweets
channel subscribe subscribed follow followed following link links bio comment
comments share shared click full check checked here's heres www http https
com org net html amp via ft feat official episode ep vs part
minute minutes hour hours second seconds month months
talk talks talked talking thank thanks listen listening listened guys folks
okay yeah yes um uh gonna wanna
learn learned learning lesson lessons mistake mistakes problem problems honest
honestly nobody small win wins note notes version thought thoughts wild
curious spent weekend bookmark bookmarking saving save saved underrated
surprise surprised changed change start starts started end ends ending
somewhere explained explain simply ignoring ignore matter matters tried try
trying stop rethinking worth while long short quick read reading start
zero three four five six seven eight nine ten hundred thousand went gone
come came put
""".split())

# Words that say what form a save takes, not what it is about. They never
# name a new shelf on their own.
_FORMAT_WORDS = frozenset("""
tip tutorial guide review new update top explained intro introduction beginner
step easy quick simple ultimate complete live stream vlog reaction compilation
highlight trailer short reel lesson thread story edit podcast interview
people world life idea stuff free how why what minute hour second
""".split())

_SHORT_TOKENS = frozenset({"ai", "ml", "ux", "ui", "js", "vr", "ar", "3d", "tv", "dj", "uk", "us", "eu"})

_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_HANDLE_RE = re.compile(r"(?<![\w@])@[A-Za-z0-9_]{1,30}")
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:['+][a-z0-9]+)*")
_BOILERPLATE_RE = re.compile(
    r"\b(?:follow (?:me|us)|subscribe|turn on (?:post )?notifications|hit the bell|"
    r"link in (?:my )?bio|links? below|join (?:my|our|the) (?:newsletter|discord|community|patreon)|"
    r"support (?:me|the channel|this channel)|patreon|ko-fi|buy me a coffee|"
    r"business (?:inquiries|enquiries|email|contact)|for business|sponsored by|"
    r"this video is sponsored|use (?:my )?code|affiliate|merch|my gear|gear i use|"
    r"music by|music:|timestamps|chapters:|#ad\b|paid partnership|[0-9][0-9,.]*\s*[km]?\+? subscribers|"
    r"(?:instagram|twitter|tiktok|threads|facebook|linkedin|discord|website|email|"
    r"contact|youtube|x|snapchat|twitch)\s*[:\-|])",
    re.IGNORECASE)
_TOPIC_LINE_RE = re.compile(r"^\*\*Topic:\*\* .*$", re.MULTILINE)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_FORBIDDEN_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED_NAMES = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                             *(f"COM{n}" for n in "123456789¹²³"),
                             *(f"LPT{n}" for n in "123456789¹²³")})


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def is_fallback(topic: Any, fallback: str = FALLBACK) -> bool:
    """None, empty and any spelling of the fallback all mean 'no shelf yet'."""
    value = str(topic or "").strip().lower()
    return not value or value == str(fallback or FALLBACK).strip().lower()


def _tidy_name_text(value: str) -> str:
    """NFC, controls as spaces, runs of whitespace as one space, trimmed."""
    return " ".join(_CONTROL_RE.sub(" ", unicodedata.normalize("NFC", value)).split())


def _name_char_ok(ch: str) -> bool:
    # Letters, marks, numbers, punctuation, symbols and the plain space.
    # Format, private-use and unassigned characters (bidi overrides, for
    # one) are out; the zero width joiner stays for emoji sequences.
    return ch == " " or ch == "‍" or unicodedata.category(ch)[0] in "LMNPS"


def clean_shelf_name(value: Any) -> str | None:
    """A shelf name a user can type: 1 to 64 visible characters that also
    make a safe folder name on Windows, macOS and Linux. No path separators
    or other characters Windows refuses, no trailing dot, no reserved device
    name (CON, NUL, COM1...). Returns the cleaned name (NFC) or None."""
    if not isinstance(value, str):
        return None
    name = _tidy_name_text(value)
    if not name or len(name) > SHELF_NAME_MAX:
        return None
    if _FORBIDDEN_PATH_CHARS.search(name) or name.endswith("."):
        return None
    if name.split(".")[0].strip().upper() in _RESERVED_NAMES:
        return None
    if not all(_name_char_ok(ch) for ch in name):
        return None
    return name


def folder_shelf_name(value: Any) -> str | None:
    """A shelf name from someone else's folder name (an X bookmark folder, a
    playlist title). Characters a shelf can't hold become spaces, so
    "AI/ML: notes" lands on "AI ML notes" instead of being lost. None when
    nothing usable is left."""
    if not isinstance(value, str):
        return None
    text = "".join(ch if _name_char_ok(ch) or ch.isspace() else " " for ch in _tidy_name_text(value))
    text = " ".join(_FORBIDDEN_PATH_CHARS.sub(" ", text).split()).rstrip(". ")
    if len(text) > SHELF_NAME_MAX:
        text = text[:SHELF_NAME_MAX].rstrip(". ")
    return clean_shelf_name(text)


def shelf_key(name: Any) -> str:
    """Two spellings that mean one shelf ("cooking", "Cooking", NFD "Café")
    share this key."""
    return unicodedata.normalize("NFC", str(name or "")).strip().casefold()


def display_shelf_sql(column, fallback="?"):
    """The primary shelf shown by the Library, including old blank topics."""
    whitespace = ("char(9,10,11,12,13,32,160,5760,8192,8193,8194,8195,8196,8197,8198,"
                  "8199,8200,8201,8202,8232,8233,8239,8287,12288,65279)")
    return f"COALESCE(NULLIF(TRIM({column}, {whitespace}), ''), {fallback})"


# Count and route shelves without returning every item's transcript metadata.
CAPTURE_MEMBERSHIP_METADATA = """CASE WHEN instr(metadata_json, '"capture_other_shelves"') > 0
    THEN metadata_json END AS metadata_json"""


def shelf_names(primary, others=()):
    """Primary first, with a single display spelling for each capture shelf."""
    names = {}
    for raw in (primary, *(others if isinstance(others, (tuple, list)) else ())):
        # Old display topics may predate folder-name validation. Memberships
        # are labels and are never used to construct a filesystem path.
        name = _tidy_name_text(raw) if isinstance(raw, str) else None
        if name:
            names.setdefault(shelf_key(name), name)
    return list(names.values())


def capture_shelves(primary, metadata):
    if isinstance(metadata, str):
        if '"capture_other_shelves"' not in metadata:
            return shelf_names(primary)
        try:
            metadata = json.loads(metadata)
        except ValueError:
            metadata = None
    others = metadata.get("capture_other_shelves") if isinstance(metadata, dict) else None
    return shelf_names(primary, others)


def has_capture_shelf(primary, metadata, wanted):
    key = shelf_key(_tidy_name_text(wanted)) if isinstance(wanted, str) else ""
    return any(shelf_key(name) == key for name in capture_shelves(primary, metadata))


def canonical_shelf(name: str, known: Iterable[str]) -> str:
    """The spelling of an existing shelf that matches name (any case, any
    Unicode form), else name itself."""
    key = shelf_key(name)
    for shelf in known:
        if shelf and shelf_key(shelf) == key:
            return shelf
    return name


def _stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def tokens(text: str) -> list[str]:
    """Lower-case content words, URLs and handles removed, plurals folded."""
    if not text:
        return []
    text = _FORMAT_HASHTAGS.sub(" ", _HANDLE_RE.sub(" ", _URL_RE.sub(" ", str(text)))).lower()
    out = []
    for raw in _TOKEN_RE.findall(text):
        raw = raw.replace("'", "")
        if raw.isdigit() and raw not in _SHORT_TOKENS:
            continue
        if len(raw) < 3 and raw not in _SHORT_TOKENS:
            continue
        if raw in _STOPWORDS:
            continue
        out.append(_stem(raw))
    return out


def strip_boilerplate(text: str) -> str:
    """Drop the lines of a description that say where a creator posts or how
    to support them. They describe the creator, not the save."""
    kept = []
    for line in str(text or "").splitlines():
        bare = _URL_RE.sub(" ", line)
        words = bare.split()
        if _URL_RE.search(line) and len(words) <= 3:
            continue
        if _BOILERPLATE_RE.search(line):
            continue
        if words and all(w.startswith(("@", "#")) for w in words):
            continue
        kept.append(line)
    return "\n".join(kept)


def content_word_count(text: str) -> int:
    """Words a reader would call content: no links, handles or hashtags."""
    text = _HANDLE_RE.sub(" ", _URL_RE.sub(" ", str(text or "")))
    return sum(1 for w in text.split() if not w.startswith("#") and re.search(r"[A-Za-z]", w))


def _as_seconds(value: Any) -> float | None:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def _x_posts(metadata: dict) -> list[dict]:
    capture = metadata.get("x_capture")
    posts = capture.get("posts") if isinstance(capture, dict) else None
    return [p for p in posts or [] if isinstance(p, dict)]


def _x_duration(posts: list[dict]) -> float | None:
    for post in posts:
        for media in post.get("media") or []:
            if not isinstance(media, dict) or media.get("type") not in ("video", "gif"):
                continue
            info = media.get("video_info") if isinstance(media.get("video_info"), dict) else {}
            for value in (media.get("duration"), media.get("duration_seconds"),
                          (_as_seconds(media.get("duration_millis")) or 0) / 1000 or None,
                          (_as_seconds(info.get("duration_millis")) or 0) / 1000 or None):
                seconds = _as_seconds(value)
                if seconds:
                    return seconds
    return None


# ---------------------------------------------------------------------------
# Signals: everything a save says about itself
# ---------------------------------------------------------------------------

@dataclass
class Signals:
    title: str = ""
    body: str = ""
    quoted: str = ""
    tags: list[str] = field(default_factory=list)
    author: str = ""
    transcript: str = ""
    duration: float | None = None
    is_video: bool = False
    source_type: str = ""
    url: str = ""

    def text_words(self) -> int:
        return content_word_count(" ".join([self.title, self.body, self.quoted]))

    def lexical_text(self) -> str:
        # The title counts twice; the transcript is capped so a long talk
        # does not drown its own title.
        transcript = " ".join(self.transcript.split()[:1500])
        return " ".join([self.title, self.title, self.body, self.quoted,
                         " ".join(self.tags), transcript])


def signals_from_metadata(metadata: dict, *, transcript: str | None = None,
                          source_type: str | None = None, url: str | None = None) -> Signals:
    """Read a yt-dlp info dict, a page/X/Reddit classifier dict or a library
    row (with ``text``) into one shape."""
    metadata = metadata if isinstance(metadata, dict) else {}
    inner = metadata.get("metadata") if isinstance(metadata.get("metadata"), dict) else {}
    posts = _x_posts(inner) or _x_posts(metadata)
    body_parts, quoted_parts = [], []
    for post in posts:
        if post.get("text"):
            body_parts.append(str(post["text"]))
        quote = post.get("quote")
        if isinstance(quote, dict) and quote.get("text"):
            quoted_parts.append(str(quote["text"]))
    description = metadata.get("description") or metadata.get("text") or ""
    body = "\n".join(body_parts) if body_parts else str(description)
    if body_parts and description and not str(description).startswith("# "):
        body = body + "\n" + str(description)
    duration = (_as_seconds(metadata.get("duration")) or _as_seconds(metadata.get("duration_seconds"))
                or _x_duration(posts))
    stype = str(source_type or metadata.get("source_type") or "")
    has_video = bool(inner.get("has_video") or metadata.get("has_video"))
    if not has_video and duration:
        # yt-dlp info and video library rows carry a length; podcasts and
        # notes say what they are in source_type.
        has_video = stype in ("", "video", "short", "youtube") or metadata.get("vcodec") not in (None, "none")
    tags = metadata.get("tags") if isinstance(metadata.get("tags"), list) else []
    author = (metadata.get("author") or metadata.get("channel") or metadata.get("uploader")
              or inner.get("author_handle") or inner.get("author_name") or "")
    return Signals(
        title=str(metadata.get("title") or ""),
        body=strip_boilerplate(_strip_capture_scaffold(body)),
        quoted="\n".join(quoted_parts),
        tags=[str(t) for t in tags if isinstance(t, (str, int))][:40],
        author=str(author or ""),
        transcript=str(transcript or metadata.get("transcript") or ""),
        duration=duration,
        is_video=has_video,
        source_type=stype,
        url=str(url or metadata.get("url") or metadata.get("webpage_url") or ""),
    )


def _strip_capture_scaffold(text: str) -> str:
    """Remove the lines Uoink itself writes around an X/Reddit capture: the
    title heading, post numbers, the Source line and italic notes."""
    lines = []
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(("# ", "## ", "**Source:**")):
            continue
        if len(stripped) > 1 and stripped[0] == "*" and stripped[-1] == "*" and not stripped.startswith("**"):
            continue
        lines.append(line)
    return "\n".join(lines)


def is_short_clip(sig: Signals) -> bool:
    """A short video that is mostly picture and little text. An X video
    whose length X did not report counts only when its text is very thin."""
    if not sig.is_video:
        return False
    words = sig.text_words()
    if sig.duration is None:
        return sig.source_type == "x_thread" and words < THIN_TEXT_WORDS * 0.6
    return sig.duration <= SHORT_CLIP_SECONDS and words < THIN_TEXT_WORDS


# ---------------------------------------------------------------------------
# Keyword evidence
# ---------------------------------------------------------------------------

def _keyword_pattern(keyword: str):
    words = str(keyword).lower().split()
    if not words:
        return None
    return re.compile(r"(?<![^\W_])" + r"\s+".join(map(re.escape, words)) + r"s?(?![^\W_])")


class Topics:
    """topics.json, compiled once per load."""

    def __init__(self, cfg: dict | None):
        cfg = cfg if isinstance(cfg, dict) else {}
        self.fallback = (str(cfg.get("fallback") or FALLBACK).strip() or FALLBACK)
        self.entries: list[tuple[str, list[tuple[str, Any, bool]]]] = []
        for topic in cfg.get("topics") or []:
            if not isinstance(topic, dict):
                continue
            name = str(topic.get("name") or "").strip()
            keywords = []
            for kw in topic.get("keywords") or []:
                pattern = _keyword_pattern(kw) if kw else None
                first = re.findall(r"[a-z0-9]+", str(kw).lower())
                if pattern is not None and first:
                    keywords.append((str(kw), pattern, str(kw).lower() in GENERIC_KEYWORDS, first[0]))
            if name and keywords:
                self.entries.append((name, keywords))
        self.names = [name for name, _ in self.entries]

    @staticmethod
    def _field(text: str) -> tuple[str, set]:
        text = _FORMAT_HASHTAGS.sub(" ", _HANDLE_RE.sub(" ", _URL_RE.sub(" ", text))).lower()
        chunks = set(re.findall(r"[a-z0-9]+", text))
        chunks |= {c[:-1] for c in chunks if c.endswith("s")}
        return text, chunks

    def scores(self, sig: Signals) -> list[tuple[str, float, list[str]]]:
        fields = [
            (2.0, sig.title),
            (1.0, sig.body),
            (1.0, sig.quoted),
            (1.0, " ".join(sig.tags)),
            (1.0, sig.author),
            (TRANSCRIPT_WEIGHT, " ".join(sig.transcript.split()[:3000])),
        ]
        fields = [(w, *self._field(text)) for w, text in fields if text and text.strip()]
        out = []
        for name, keywords in self.entries:
            score, hits = 0.0, []
            for keyword, pattern, generic, first in keywords:
                # The word set is a cheap precheck before the real pattern.
                weight = max((w for w, text, chunks in fields
                              if first in chunks and pattern.search(text)), default=0.0)
                if weight:
                    score += weight * (0.5 if generic else 1.0)
                    hits.append(keyword)
            if score:
                out.append((name, score, hits))
        out.sort(key=lambda row: (-row[1], self.names.index(row[0])))
        return out


# ---------------------------------------------------------------------------
# The user's library: lexical neighbours, author habits, optional vectors
# ---------------------------------------------------------------------------

def _doc_text(row: dict) -> Signals:
    return signals_from_metadata({
        "title": row.get("title") or "",
        "text": row.get("text") or "",
        "author": row.get("author") or row.get("channel") or "",
        "tags": row.get("tags") or [],
        "duration_seconds": row.get("duration_seconds"),
        "source_type": row.get("source_type") or "",
        "transcript": row.get("transcript") or "",
    })


def _author_key(author: str) -> str:
    return re.sub(r"\s+", " ", str(author or "").strip().lstrip("@").lower())


class Library:
    """What is already shelved, as evidence for new saves.

    ``rows`` are dicts with video_id, topic, title, text (a short excerpt),
    author, tags, source_type, duration_seconds. ``vectors`` optionally maps
    video_id to a unit vector from a local embedding model, ``names`` maps a
    shelf to the vector of its name, and ``tier`` says which model made them
    (a key of EMBED_TIERS)."""

    def __init__(self, rows: Iterable[dict], *, fallback: str = FALLBACK,
                 vectors: dict | None = None, names: dict | None = None,
                 tier: str = "gemma"):
        self.fallback = fallback
        self.docs: dict[str, dict[str, float]] = {}
        self.topic_of: dict[str, str] = {}
        self.shelf_sizes: Counter = Counter()
        self.author_shelves: dict[str, Counter] = defaultdict(Counter)
        self.postings: dict[str, list[str]] = defaultdict(list)
        df: Counter = Counter()
        raw: dict[str, Counter] = {}
        for row in rows:
            vid = row.get("video_id")
            topic = (row.get("topic") or "").strip()
            if not vid or is_fallback(topic, fallback) or topic == CLIPS_SHELF:
                continue
            sig = _doc_text(row)
            self.topic_of[vid] = topic
            self.shelf_sizes[topic] += 1
            if sig.author:
                self.author_shelves[_author_key(sig.author)][topic] += 1
            counts = Counter(tokens(sig.lexical_text()))
            if counts:
                raw[vid] = counts
                df.update(counts.keys())
        self.n = len(raw)
        self.idf = {term: math.log((1 + self.n) / (1 + count)) + 1.0 for term, count in df.items()}
        for vid, counts in raw.items():
            vec = self._weigh(counts)
            if vec:
                self.docs[vid] = vec
                for term in vec:
                    self.postings[term].append(vid)
        self.shelves = sorted(self.shelf_sizes)
        self.tier = tier if tier in EMBED_TIERS else "gemma"
        self._vectors = vectors or {}
        self._names = {k: _unit(list(v)) for k, v in (names or {}).items()
                       if v is not None and not is_fallback(k, fallback) and k != CLIPS_SHELF}
        self._centroids = self._build_centroids() if (self._vectors or self._names) else {}

    def _weigh(self, counts: Counter) -> dict[str, float]:
        vec = {term: (1.0 + math.log(c)) * self.idf.get(term, math.log(1 + self.n) + 1.0)
               for term, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values()))
        return {t: v / norm for t, v in vec.items()} if norm else {}

    def vector_for(self, sig: Signals) -> dict[str, float]:
        return self._weigh(Counter(tokens(sig.lexical_text())))

    # -- lexical k nearest neighbours ------------------------------------
    def nearest(self, sig: Signals, *, exclude: str | None = None):
        """(shelf, top_sim, share, n_support, neighbours) or None."""
        query = self.vector_for(sig)
        if not query or not self.docs:
            return None
        scores: dict[str, float] = defaultdict(float)
        for term, weight in query.items():
            for vid in self.postings.get(term, ()):
                if vid != exclude:
                    scores[vid] += weight * self.docs[vid][term]
        ranked = sorted(((s, vid) for vid, s in scores.items() if s >= KNN_FLOOR), reverse=True)[:KNN_K]
        if not ranked:
            return None
        votes: dict[str, float] = defaultdict(float)
        support: Counter = Counter()
        best: dict[str, float] = {}
        for sim, vid in ranked:
            shelf = self.topic_of[vid]
            # The save being routed does not count toward its own shelf.
            own = 1 if exclude is not None and self.topic_of.get(exclude) == shelf else 0
            if self.shelf_sizes[shelf] - own < MIN_SHELF_ITEMS:
                continue
            votes[shelf] += sim
            support[shelf] += 1
            best[shelf] = max(best.get(shelf, 0.0), sim)
        if not votes:
            return None
        shelf = max(votes, key=lambda s: (votes[s], best[s], s))
        share = votes[shelf] / sum(votes.values())
        return shelf, best[shelf], share, support[shelf], [vid for _, vid in ranked]

    def author_habit(self, author: str):
        """(shelf, count, share) when this author's saves mostly sit on one shelf."""
        counts = self.author_shelves.get(_author_key(author))
        if not counts:
            return None
        total = sum(counts.values())
        shelf, count = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
        if total < AUTHOR_MIN_ITEMS or count < AUTHOR_MIN_ITEMS:
            return None
        return shelf, count, count / total

    # -- optional embedding centroids -------------------------------------
    def _build_centroids(self):
        groups: dict[str, list] = defaultdict(list)
        for vid, topic in self.topic_of.items():
            vec = self._vectors.get(vid)
            if vec is not None:
                groups[topic].append(vec)
        out = {}
        for topic in set(groups) | set(self._names):
            vecs = groups.get(topic) or []
            name = self._names.get(topic)
            if len(vecs) >= MIN_SHELF_ITEMS:
                mean = _unit(_mean(vecs))
                if name is not None:
                    mean = _unit([a + NAME_WEIGHT * b for a, b in zip(mean, name)])
                out[topic] = (mean, False)
            elif name is not None:
                out[topic] = (name, True)
        return out

    def embedding_nearest(self, vector):
        """(shelf, score, margin, name_only) against shelf profiles, or None.
        Items on the fallback shelf are never in a profile, so Tidy needs no
        leave-one-out."""
        if vector is None or not self._centroids:
            return None
        query = _unit(list(vector))
        if not any(query):
            return None
        scored = []
        for topic, (centroid, name_only) in self._centroids.items():
            if len(centroid) != len(query):
                continue  # a vector from another model never scores
            scored.append((sum(a * b for a, b in zip(query, centroid)), topic, name_only))
        if not scored:
            return None
        scored.sort(reverse=True)
        top, shelf, name_only = scored[0]
        second = scored[1][0] if len(scored) > 1 else -1.0
        return shelf, top, top - second, name_only

    def has_vectors(self) -> bool:
        return bool(self._centroids)

    def thresholds(self) -> dict:
        return EMBED_TIERS[self.tier]


def meaning_text(sig: Signals) -> str:
    """What an embedding model reads for a save: its words, not its author,
    links or handles. The transcript is capped so the title still counts."""
    transcript = " ".join(sig.transcript.split()[:300])
    text = " ".join(part for part in (sig.title, sig.body, sig.quoted, " ".join(sig.tags), transcript)
                    if part)
    return " ".join(_HANDLE_RE.sub(" ", _URL_RE.sub(" ", text)).split())


def row_meaning_text(row: dict) -> str:
    return meaning_text(_doc_text(row))


def shelf_name_texts(shelves: Iterable[str], topics: "Topics | dict | None" = None) -> dict[str, str]:
    """Text for each shelf's name vector: the name, plus its topic words
    when topics.json defines it."""
    topics = topics if isinstance(topics, Topics) else Topics(topics)
    words = {name: [kw for kw, *_ in keywords] for name, keywords in topics.entries}
    out = {}
    for shelf in list(shelves) + topics.names:
        if not shelf or is_fallback(shelf, topics.fallback) or shelf == CLIPS_SHELF or shelf in out:
            continue
        extra = words.get(shelf) or []
        out[shelf] = shelf + (": " + ", ".join(extra[:16]) if extra else "")
    return out


def _mean(vecs):
    try:
        import numpy as np
        return np.asarray(vecs, dtype=float).mean(axis=0).tolist()
    except ImportError:  # pragma: no cover - numpy ships with the app
        return [sum(values) / len(vecs) for values in zip(*vecs)]


def _unit(values):
    values = [float(v) for v in values]
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values] if norm > 1e-12 else values


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

@dataclass
class Decision:
    shelf: str
    source: str           # hint | custom | keywords | library | author | embedding | clip | fallback
    reason: str
    confidence: float = 0.0

    def to_dict(self) -> dict:
        return {"shelf": self.shelf, "source": self.source, "reason": self.reason,
                "confidence": round(float(self.confidence), 3)}


def _quote_list(words: list[str], limit: int = 3) -> str:
    shown = [f'"{w}"' for w in words[:limit]]
    return ", ".join(shown)


def route(metadata: dict, *, topics: Topics | dict | None, library: Library | None = None,
          keyword_topic: str | None = None, hint: str | None = None,
          transcript: str | None = None, vector=None, exclude: str | None = None,
          source_type: str | None = None, url: str | None = None,
          allow_clips: bool = True) -> Decision:
    """Pick a shelf, or the fallback when the evidence is thin.

    ``keyword_topic`` is the helper's classic keyword pick. A pick that is
    not one of the configured topics comes from a custom classifier and is
    trusted as is. ``vector`` is this save's embedding when the local model
    has one."""
    topics = topics if isinstance(topics, Topics) else Topics(topics)
    fallback = topics.fallback
    hint_name = clean_shelf_name(hint) if hint else None
    if hint_name:
        return Decision(hint_name, "hint", f'From your folder "{hint_name}"', 1.0)
    if (keyword_topic and not is_fallback(keyword_topic, fallback)
            and keyword_topic not in topics.names):
        return Decision(keyword_topic, "custom", "Matched your topic rules", 1.0)
    sig = metadata if isinstance(metadata, Signals) else signals_from_metadata(
        metadata, transcript=transcript, source_type=source_type, url=url)

    scored = topics.scores(sig)
    top = scored[0] if scored else None
    second = scored[1][1] if len(scored) > 1 else 0.0
    if top and top[1] >= KEYWORD_CONFIDENT and top[1] - second >= KEYWORD_MARGIN:
        return Decision(top[0], "keywords", "Mentions " + _quote_list(top[2]),
                        min(1.0, top[1] / 4))

    votes: list[tuple[str, str, str, bool]] = []   # (shelf, source, reason, strong)
    # Weak keyword evidence counts as a vote only when at least one hit is a
    # specific word: "interview" alone is too easy to misread.
    if (top and top[1] >= KEYWORD_WEAK and top[1] - second >= 0.5
            and any(hit.lower() not in GENERIC_KEYWORDS for hit in top[2])):
        votes.append((top[0], "keywords", "Mentions " + _quote_list(top[2]), False))
    if library is not None:
        near = library.nearest(sig, exclude=exclude)
        if near:
            shelf, sim, share, support, _ = near
            # Several close neighbours on one shelf, or one near twin.
            strong = ((sim >= KNN_STRONG_SIM and share >= KNN_STRONG_SHARE and support >= 2)
                      or (sim >= KNN_TWIN_SIM and share >= KNN_TWIN_SHARE))
            if strong or (sim >= KNN_WEAK_SIM and share >= KNN_WEAK_SHARE):
                noun = "save" if support == 1 else "saves"
                votes.append((shelf, "library", f"Like {support} {noun} already on this shelf", strong))
        if sig.author:
            habit = library.author_habit(sig.author)
            if habit and habit[2] >= AUTHOR_STRONG_SHARE:
                shelf, count, share = habit
                strong = count >= AUTHOR_STRONG_ITEMS
                votes.append((shelf, "author", f"You keep {count} saves from {sig.author} here", strong))
        if vector is not None:
            near = library.embedding_nearest(vector)
            if near:
                shelf, score, margin, name_only = near
                bar = library.thresholds()
                lift = NAME_ONLY_BONUS if name_only else 0.0
                if score >= bar["weak"] + lift and margin >= bar["margin"] / 2:
                    strong = score >= bar["strong"] + lift and margin >= bar["margin"]
                    votes.append((shelf, "embedding", "Close in meaning to this shelf", strong))

    decided = _settle(votes)
    if decided is not None:
        return decided
    if allow_clips and is_short_clip(sig):
        return Decision(CLIPS_SHELF, "clip", "Short video with little text", 0.5)
    return Decision(fallback, "fallback", "Not enough to go on yet", 0.0)


def _settle(votes: list[tuple[str, str, str, bool]]) -> Decision | None:
    """Turn the softer votes into a decision, or None to stay put.

    Two different kinds of evidence that agree win, unless a strong vote
    points elsewhere. One strong vote wins only when nothing points
    elsewhere: any vote for another shelf, even a weak one, keeps the save
    where it is (a wrong shelf is worse than Uncategorized)."""
    if not votes:
        return None
    tally: dict[str, list] = defaultdict(list)
    for vote in votes:
        tally[vote[0]].append(vote)
    agreed = [shelf for shelf, vs in tally.items() if len({v[1] for v in vs}) >= 2]
    if len(agreed) == 1:
        shelf = agreed[0]
        others = [v for v in votes if v[0] != shelf]
        if not any(v[3] for v in others):
            reasons = [v[2] for v in tally[shelf]]
            return Decision(shelf, tally[shelf][0][1], ". ".join(reasons[:2]), 0.8)
    if len(tally) != 1:
        return None
    strong = [v for v in votes if v[3]]
    if not strong:
        return None
    vote = strong[0]
    return Decision(vote[0], vote[1], vote[2], 0.7)


# ---------------------------------------------------------------------------
# Tidy: proposals for what already sits on the fallback shelf
# ---------------------------------------------------------------------------

def _phrases(sig: Signals) -> tuple[Counter, dict[str, Counter]]:
    """Single words and two-word phrases, with how each was written."""
    surface: dict[str, Counter] = defaultdict(Counter)
    found: Counter = Counter()
    text = _HANDLE_RE.sub(" ", _URL_RE.sub(" ", " ".join([sig.title, sig.title, sig.body, " ".join(sig.tags)])))
    for line in re.split(r"[\n.!?;:|]+", text):
        words = []
        for raw in re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?", line):
            low = raw.lower().replace("'", "")
            if low in _STOPWORDS or (len(low) < 3 and low not in _SHORT_TOKENS) or low.isdigit():
                words.append(None)
                continue
            key = _stem(low)
            words.append((key, raw))
        for i, item in enumerate(words):
            if item is None:
                continue
            found[item[0]] += 1
            surface[item[0]][item[1].lower()] += 1
            nxt = words[i + 1] if i + 1 < len(words) else None
            if nxt is not None:
                key = item[0] + " " + nxt[0]
                found[key] += 1
                surface[key][(item[1] + " " + nxt[1]).lower()] += 1
    return found, surface


def _sentence_case(text: str) -> str:
    text = text.strip()
    if not text:
        return text
    words = text.split()
    out = []
    for i, word in enumerate(words):
        if word.lower() in _SHORT_TOKENS and len(word) <= 2:
            out.append(word.upper())
        elif i == 0:
            out.append(word[:1].upper() + word[1:])
        else:
            out.append(word)
    return " ".join(out)


def new_shelf_clusters(items: list[tuple[str, Signals]], existing: Iterable[str]) -> list[dict]:
    """Group leftover saves that clearly share a subject, named from their
    own words. Returns [{shelf, items: [video_id], term}] biggest first."""
    taken_names = {str(name).strip().lower() for name in existing}
    taken_terms = {t for name in taken_names for t in tokens(name)}
    per_item: dict[str, set[str]] = {}
    df: Counter = Counter()
    surfaces: dict[str, Counter] = defaultdict(Counter)
    for vid, sig in items:
        found, surface = _phrases(sig)
        title_terms, _ = _phrases(Signals(title=sig.title, tags=sig.tags))
        strong = {term for term, count in found.items()
                  if term in title_terms or count >= 3}
        strong = {t for t in strong if not (set(t.split()) & taken_terms)
                  and not (" " not in t and (t in _FORMAT_WORDS or t.rstrip("s") in _FORMAT_WORDS))}
        per_item[vid] = strong
        df.update(strong)
        for term in strong:
            surfaces[term].update(surface[term])
    n = len(items)
    if n < CLUSTER_MIN:
        return []
    ceiling = max(CLUSTER_MIN, int(n * 0.5)) if n >= 3 * CLUSTER_MIN else n
    candidates = sorted(
        ((count * (1.5 if " " in term else 1.0), term) for term, count in df.items()
         if CLUSTER_MIN <= count <= ceiling),
        reverse=True)
    assigned: set[str] = set()
    out = []
    for _, term in candidates:
        members = [vid for vid, terms in per_item.items() if term in terms and vid not in assigned]
        if len(members) < CLUSTER_MIN:
            continue
        name = _sentence_case(surfaces[term].most_common(1)[0][0]) if surfaces[term] else _sentence_case(term)
        name = clean_shelf_name(name)
        if not name or name.lower() in taken_names or name.lower() == CLIPS_SHELF.lower():
            continue
        taken_names.add(name.lower())
        assigned.update(members)
        out.append({"shelf": name, "items": members, "term": term})
        if len(out) >= CLUSTER_MAX_SHELVES:
            break
    return out


def propose(candidates: list[dict], *, topics: Topics | dict | None, library: Library,
            vectors: dict | None = None, existing_shelves: Iterable[str] = ()) -> dict:
    """Proposals for saves on the fallback shelf.

    ``candidates`` are library rows (same shape as Library rows). Returns
    {groups: [{shelf, new, count, items: [{video_id, title, reason, source}]}],
     stays, total}. Nothing is moved here."""
    topics = topics if isinstance(topics, Topics) else Topics(topics)
    known = {s.lower(): s for s in list(library.shelves) + list(existing_shelves) + topics.names}
    groups: dict[str, dict] = {}
    leftovers: list[tuple[str, Signals]] = []
    titles: dict[str, dict] = {}
    for row in candidates:
        vid = row.get("video_id")
        if not vid:
            continue
        sig = _doc_text(row)
        titles[vid] = row
        decision = route(sig, topics=topics, library=library,
                         vector=(vectors or {}).get(vid), exclude=vid, allow_clips=True)
        if decision.source == "fallback":
            leftovers.append((vid, sig))
            continue
        shelf = known.get(decision.shelf.lower(), decision.shelf)
        group = groups.setdefault(shelf, {"shelf": shelf, "new": shelf.lower() not in known,
                                          "items": []})
        group["items"].append(_proposal_item(row, decision.reason, decision.source))
    for cluster in new_shelf_clusters(leftovers, known.keys()):
        members = set(cluster["items"])
        group = groups.setdefault(cluster["shelf"], {"shelf": cluster["shelf"], "new": True, "items": []})
        noun = "saves" if len(members) != 1 else "save"
        for vid in cluster["items"]:
            group["items"].append(_proposal_item(
                titles[vid], f'{len(members)} {noun} share "{cluster["shelf"].lower()}"', "cluster"))
        leftovers = [(vid, sig) for vid, sig in leftovers if vid not in members]
    out = sorted(groups.values(), key=lambda g: (g["new"], -len(g["items"]), g["shelf"].lower()))
    for group in out:
        group["count"] = len(group["items"])
    return {"groups": out, "stays": len(leftovers), "total": len(candidates)}


def _proposal_item(row: dict, reason: str, source: str) -> dict:
    return {"video_id": row.get("video_id"), "title": row.get("title") or "Untitled",
            "author": row.get("author") or "", "platform": row.get("platform") or "",
            "source_type": row.get("source_type") or "", "reason": reason, "source": source}


# ---------------------------------------------------------------------------
# Files: keep the save's own files in step with its shelf
# ---------------------------------------------------------------------------

def sync_files(sidecar_path: Any, corpus_path: Any, shelf: str, *,
               by_hand: bool | None = None, root=None, shelves=None, video_id=None, has_body=None) -> list[str]:
    """Write the new shelf into the save's sidecar (when it records one) and
    the corpus note's Topic line (when it has one). Folders stay where they
    are. by_hand=True also records in the sidecar that the user placed it
    (with the shelf, so a rebuild keeps it); False clears that. Returns the
    files changed. A file that exists but can't be read or written raises
    OSError, so the caller can say the files are behind."""
    changed = []
    from uoink_core.storage import _atomic_write_text, checked_path, open_regular
    paths = [Path(value) for value in (sidecar_path, corpus_path) if value]
    for path in paths:
        checked_path(root or Path(path.anchor), path)
    if sidecar_path:
        path = Path(sidecar_path)
        data = None
        if path.is_file():
            try:
                with open_regular(root or Path(path.anchor), path) as source:
                    data = json.load(source)
            except ValueError:
                data = None
        if shelves is not None and not isinstance(data, dict):
            raise OSError("The saved sidecar is missing or unreadable.")
        if isinstance(data, dict):
            before = dict(data)
            if video_id:
                if data.get("video_id", video_id) != video_id:
                    raise OSError("The saved sidecar belongs to another item.")
                data["video_id"] = video_id
            if isinstance(has_body, bool):
                data["has_body"] = has_body
            if shelves is not None:
                data["shelves"] = shelf_names(shelf, shelves)
            if "topic" in data or by_hand:
                data["topic"] = shelf
            if by_hand:
                data["shelf_by_hand"] = True
            elif by_hand is False:
                data.pop("shelf_by_hand", None)
            if data != before:
                _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False), root=root)
                changed.append(str(path))
    if corpus_path:
        path = Path(corpus_path)
        text = None
        if path.is_file():
            with open_regular(root or Path(path.anchor), path) as source:
                text = source.read()
        if text is None and shelves is not None:
            raise OSError("The saved corpus is missing.")
        if text is not None:
            line = f"**Topic:** {shelf}"
            match = _TOPIC_LINE_RE.search(text)
            if match and match.group(0) != line:
                _atomic_write_text(path, text[:match.start()] + line + text[match.end():], root=root)
                changed.append(str(path))
    return changed


def files_topic(sidecar_path: Any, corpus_path: Any) -> dict:
    """What the save's own files say its shelf is (for checks and tests)."""
    out = {"sidecar": None, "corpus": None}
    try:
        data = json.loads(Path(sidecar_path).read_text(encoding="utf-8"))
        out["sidecar"] = data.get("topic") if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        pass
    try:
        match = _TOPIC_LINE_RE.search(Path(corpus_path).read_text(encoding="utf-8"))
        out["corpus"] = match.group(0)[len("**Topic:** "):] if match else None
    except (OSError, TypeError):
        pass
    return out


# ---------------------------------------------------------------------------
# Move log (undo) and folder hints, both small JSON files in the data folder.
# The helper, the CLI and an MCP stdio server can all write them, so every
# read and write holds a lock file in the data folder as well as the
# in-process lock.
# ---------------------------------------------------------------------------

MAX_LOG_MOVES = 20000
LOCK_NAME = ".shelves.lock"

_lock = threading.RLock()
_held = threading.local()


def _lock_file(handle) -> None:
    if os.name == "nt":
        import msvcrt
        if handle.seek(0, 2) == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _unlock_file(handle) -> None:
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def locked(data_root: Path):
    """Hold the shelves lock for this data folder, in this process and
    across processes. Nested use in one thread is fine."""
    with _lock:
        if getattr(_held, "depth", 0):
            _held.depth += 1
            try:
                yield
            finally:
                _held.depth -= 1
            return
        path = Path(data_root) / LOCK_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as handle:
            _lock_file(handle)
            _held.depth = 1
            try:
                yield
            finally:
                _held.depth = 0
                _unlock_file(handle)


def _read_json(path: Path, default):
    try:
        if path.is_symlink():
            return default
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(path: Path, value) -> None:
    from uoink_core.storage import _atomic_write_text
    _atomic_write_text(path, json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def move_log_path(data_root: Path) -> Path:
    return Path(data_root) / "shelf-moves.json"


def _load_batches(data_root: Path) -> list[dict]:
    data = _read_json(move_log_path(data_root), {})
    return [b for b in data.get("batches") or [] if isinstance(b, dict)]


def _save_batches(data_root: Path, items: list[dict]) -> None:
    """Keep the newest batches, at most MOVE_LOG_BATCHES of them and about
    MAX_LOG_MOVES moves in all (the newest batch always stays)."""
    keep, total = [], 0
    for batch in reversed(items[-MOVE_LOG_BATCHES:]):
        size = len(batch.get("moves") or []) + len(batch.get("pending") or [])
        if keep and total + size > MAX_LOG_MOVES:
            break
        keep.append(batch)
        total += size
    _write_json(move_log_path(data_root), {"version": 2, "batches": keep[::-1]})


def begin_batch(data_root: Path, planned: list[dict], *, label: str = "",
                append_to: str | None = None) -> dict | None:
    """Write down the moves about to happen before any of them does, so a
    move that stops halfway can be finished or put back (see finish_batch
    and the helper's recovery). append_to joins the newest batch when it has
    that id and is not undone; otherwise None comes back."""
    with locked(data_root):
        items = _load_batches(data_root)
        if append_to:
            batch = items[-1] if items else None
            if (not batch or batch.get("id") != append_to or batch.get("undone")
                    or len(batch.get("moves") or []) + len(planned) > MAX_MOVES):
                return None
        else:
            batch = {"id": "mv_" + uuid.uuid4().hex[:12], "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                     "label": str(label or "")[:80], "moves": [], "undone": False}
            items.append(batch)
        batch["pending"] = list(batch.get("pending") or []) + list(planned)
        _save_batches(data_root, items)
        return dict(batch)


def finish_batch(data_root: Path, batch_id: str, done: list[dict]) -> dict | None:
    """The planned moves that really happened join the batch; the plan goes."""
    with locked(data_root):
        items = _load_batches(data_root)
        batch = next((b for b in items if b.get("id") == batch_id), None)
        if batch is None:
            return None
        batch["moves"] = list(batch.get("moves") or []) + list(done)
        batch.pop("pending", None)
        _save_batches(data_root, items)
        return dict(batch)


def record_batch(data_root: Path, moves: list[dict], *, label: str = "",
                 append_to: str | None = None) -> dict | None:
    """Remember one batch of moves so it can be undone. ``moves`` are
    {video_id, from, to}. ``append_to`` adds them to the newest batch when
    it has that id and is not undone (a big move sent in several requests
    stays one undo); otherwise None comes back and nothing is written."""
    with locked(data_root):
        batch = begin_batch(data_root, moves, label=label, append_to=append_to)
        return finish_batch(data_root, batch["id"], moves) if batch else None


def batches(data_root: Path) -> list[dict]:
    with locked(data_root):
        return _load_batches(data_root)


def unfinished_batches(data_root: Path) -> list[dict]:
    """Batches a stopped move or undo left half done."""
    path = move_log_path(data_root)
    if not path.exists():
        return []
    return [b for b in batches(data_root) if b.get("pending") or b.get("undoing")]


def find_batch(data_root: Path, batch_id: str | None) -> dict | None:
    """A batch by id, or the newest one not undone yet."""
    items = batches(data_root)
    if batch_id:
        return next((b for b in items if b.get("id") == batch_id), None)
    return next((b for b in reversed(items) if not b.get("undone")), None)


def mark_undoing(data_root: Path, batch_id: str) -> None:
    _set_batch(data_root, batch_id, undoing=True)


def mark_undone(data_root: Path, batch_id: str) -> None:
    """An undone batch keeps its count and shelves for the summary; its
    moves go, so the log stays small."""
    _set_batch(data_root, batch_id, undone=True)


def _set_batch(data_root: Path, batch_id: str, *, undoing: bool = False, undone: bool = False) -> None:
    with locked(data_root):
        items = _load_batches(data_root)
        for batch in items:
            if batch.get("id") != batch_id:
                continue
            if undoing:
                batch["undoing"] = True
            if undone:
                summary = batch_summary(batch)
                batch.update(undone=True, count=summary["count"], shelves=summary["shelves"], moves=[])
                batch.pop("undoing", None)
        _save_batches(data_root, items)


def batch_summary(batch: dict | None) -> dict | None:
    if not batch:
        return None
    moves = batch.get("moves") or []
    shelves = sorted({m.get("to") for m in moves if m.get("to")}) or list(batch.get("shelves") or [])
    count = len(moves) if moves or "count" not in batch else int(batch.get("count") or 0)
    return {"id": batch.get("id"), "at": batch.get("at"), "label": batch.get("label") or "",
            "count": count, "shelves": shelves, "undone": bool(batch.get("undone"))}


def url_key(url: Any) -> str | None:
    """A stable identity for a saved URL, so a hint matches the capture even
    when the URL is written differently (handle, www, tracking query)."""
    if not isinstance(url, str) or not url.strip():
        return None
    raw = url.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw):
        return "yt:" + raw
    try:
        parsed = urlparse(raw if "://" in raw else "https://" + raw)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    path = parsed.path or "/"
    if host in ("youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        vid = (parse_qs(parsed.query).get("v") or [None])[0]
        match = re.match(r"/(?:shorts|embed|live|v)/([A-Za-z0-9_-]{11})", path)
        vid = vid or (match.group(1) if match else None)
        if vid and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            return "yt:" + vid
    if host == "youtu.be":
        vid = path.strip("/").split("/")[0]
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            return "yt:" + vid
    if host in ("x.com", "twitter.com", "mobile.twitter.com", "fixupx.com", "vxtwitter.com"):
        match = re.search(r"/status(?:es)?/([0-9]+)", path)
        if match:
            return "x:" + match.group(1)
    if host == "reddit.com" or host.endswith(".reddit.com"):
        match = re.search(r"/comments/([A-Za-z0-9]+)", path)
        if match:
            return "reddit:" + match.group(1).lower()
    if host == "news.ycombinator.com":
        from hn_extractor import item_id
        item = item_id(raw)
        if item:
            return "hn:" + item
    if not host or not re.fullmatch(r"[\w.-]+", host) or "." not in host.strip("."):
        return None  # not a web address ("not a url at all")
    return "url:" + host + path.rstrip("/").lower()


_TRACKING_PARAMS = frozenset(
    "fbclid gclid dclid msclkid mc_cid mc_eid igshid ref_src ref_url _hsenc _hsmi yclid twclid ttclid si".split()
)


def lookup_key(url: Any) -> str | None:
    """Compare saved links without changing the identities persisted in shelf-hints.json."""
    if not isinstance(url, str) or not (raw := url.strip()):
        return None
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw):
        return "yt:" + raw
    try:
        parsed = urlsplit(raw if "://" in raw else "https://" + raw)
        host = (parsed.hostname or "").rstrip(".").removeprefix("www.")
        port = parsed.port
    except ValueError:
        return None
    if (parsed.scheme not in ("http", "https") or parsed.username is not None
            or "." not in host or not re.fullmatch(r"[\w.-]+", host)):
        return None
    default_port = port is None or port == (443 if parsed.scheme == "https" else 80)
    path = parsed.path.rstrip("/")
    if default_port:
        if host == "redd.it" and (match := re.fullmatch(r"/([A-Za-z0-9]+)(?:\.json)?", path)):
            return "reddit:" + match[1].lower()
        service_host = host.removeprefix("m.")
        if service_host in ("youtube.com", "music.youtube.com", "youtube-nocookie.com", "youtu.be"):
            if service_host == "youtu.be":
                video_id = path.lstrip("/").split("/", 1)[0]
            elif path == "/watch":
                video_id = (parse_qs(parsed.query).get("v") or [""])[0]
            else:
                match = re.match(r"/(?:shorts|embed|live|v)/([^/]+)", path)
                video_id = match[1] if match else ""
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                return "yt:" + video_id
        # x.com and twitter.com with their mobile hosts, plus the fx/vx embed mirrors.
        if re.fullmatch(r"(?:mobile\.)?x\.com|fixupx\.com|(?:mobile\.|fx|vx)?twitter\.com", service_host):
            match = re.search(r"/status(?:es)?/([0-9]+)(?:/|$)", path, re.I)
            if match:
                return "x:" + match[1]
        if host == "reddit.com" or host.endswith(".reddit.com"):
            match = re.match(r"(?:(?:/r/[^/]+)?/comments|/gallery)/([A-Za-z0-9]+)(?:/|\.json$|$)", path, re.I)
            if match:
                return "reddit:" + match[1].lower()
    query = sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                   if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS)
    if default_port and host == "news.ycombinator.com" and path.lower() == "/item" and len(query) == 1:
        if query[0][0] == "id" and query[0][1].isascii() and query[0][1].isdigit():
            try:
                return "hn:" + str(int(query[0][1]))
            except ValueError:  # Beyond Python's integer conversion limit.
                pass
    authority = host if default_port else f"{host}:{port}"
    path = re.sub(r"%[0-9a-fA-F]{2}", lambda match: match[0].upper(), path)
    return "url:" + authority + path + ("?" + urlencode(query) if query else "")


def hints_path(data_root: Path) -> Path:
    return Path(data_root) / "shelf-hints.json"


def _read_hints(path: Path) -> dict:
    hints = _read_json(path, {}).get("hints")
    return hints if isinstance(hints, dict) else {}


def _hint_fresh(value: Any, now: float) -> bool:
    try:
        return isinstance(value, dict) and now - float(value.get("at") or 0) < HINT_TTL_SECONDS
    except (TypeError, ValueError):
        return False


def _pending_shelf_keys(data_root):
    """Links still waiting in the capture queue, so their hand choices are kept
    even across a long shutdown. None means the queue could not be read: the
    callers then keep every hand choice instead of guessing."""
    import sqlite3
    try:
        path = Path(data_root) / "index.db"
        if not path.is_file():
            return set()
        # An idle library has no -wal file. Read it as immutable so this
        # lookup never creates a -shm file next to it.
        idle = not path.with_name(path.name + "-wal").exists()
        uri = path.resolve().as_uri() + "?mode=ro" + ("&immutable=1" if idle else "")
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
            return {url_key(row[0]) for row in db.execute(
                "SELECT url FROM pending_yoinks WHERE status IN ('pending','running','publishing',"
                "'queue:pending','queue:running','queue:publishing')")}
    except (sqlite3.Error, OSError):
        return None


@contextlib.contextmanager
def capture_hints(data_root, url):
    """Retire the hand choices this call wrote, including links resolved by a
    nested handler. A hint that was already there may belong to another
    capture that is still running, so it is never touched here."""
    previous = getattr(_held, "capture", None)
    previous_owner = getattr(_held, "capture_owner", None)
    owner = _held.capture_owner = uuid.uuid4().hex
    written = _held.capture = {}
    try:
        yield
    finally:
        _held.capture = previous
        _held.capture_owner = previous_owner
        for root, entries in written.items():
            _forget_hint_keys(root, entries, finished_only=True, owner=owner)


def current_capture_shelf(url):
    key = url_key(url)
    for entries in (getattr(_held, "capture", None) or {}).values():
        if key in entries:
            return entries[key]["shelf"]
    return None


def remember_hints(data_root: Path, pairs: Iterable[tuple[str, str]], *, by_hand: bool = False) -> int:
    """Remember the shelf a not-yet-captured URL should land on. A folder
    name from an import is tidied into a shelf name (folder_shelf_name).
    by_hand marks a shelf the user named for this capture: it may replace a
    shelf the user set before, where an import folder never does."""
    now = time.time()
    clean = []
    for url, shelf in pairs:
        key = url_key(url)
        name = clean_shelf_name(shelf) if by_hand else folder_shelf_name(shelf)
        if key and name:
            clean.append((key, name))
    if not clean:
        return 0
    with locked(data_root):
        path = hints_path(data_root)
        previous = _read_hints(path)
        # Most writes only touch the hint file. Consult the queue when a
        # hand choice would otherwise be expired, displaced or overwritten.
        hand_keys = {k for k, v in previous.items() if isinstance(v, dict) and v.get("hand")}
        protect = (len(previous) + len(clean) > HINT_CAP or
                   any(not _hint_fresh(previous[k], now) for k in hand_keys) or
                   (not by_hand and any(k in hand_keys for k, _ in clean)))
        pending = set()
        if hand_keys and protect:
            queued = _pending_shelf_keys(data_root)
            pending = set(hand_keys) if queued is None else hand_keys & queued
        hints = {k: v for k, v in previous.items() if k in pending or _hint_fresh(v, now)}
        capture = getattr(_held, "capture", None) if by_hand else None
        for key, name in clean:
            if key in pending and not by_hand:
                continue
            old = hints.get(key) or {}
            owners = {k: v for k, v in (old.get("owners") or {}).items() if _hint_fresh(v, now)}
            if owners and not by_hand:
                continue
            hint = {"shelf": name, "at": now, **({"hand": True} if by_hand else {})}
            if capture is not None:
                owners[_held.capture_owner] = dict(hint)
            if owners:
                hint["owners"] = owners
            hints[key] = hint
        if len(hints) > HINT_CAP:
            newest = sorted(hints, key=lambda k: (k in pending, hints[k].get("at") or 0), reverse=True)
            hints = {k: hints[k] for k in newest[:HINT_CAP]}
        if capture is not None:
            capture.setdefault(data_root, {}).update((k, hints[k]) for k, _ in clean if k in hints)
        _write_json(path, {"version": 1, "hints": hints})
    return sum(k in hints for k, _ in clean)


def forget_hints(data_root: Path, urls: Iterable[Any], *, finished_only=False) -> int:
    """Drop the hints for these URLs: the user has placed the save since, so
    an old folder must not pull it back on the next capture."""
    return _forget_hint_keys(data_root, {k for k in (url_key(u) for u in urls) if k}, finished_only)


def _forget_hint_keys(data_root, keys, finished_only, owner=None):
    path = hints_path(data_root)
    if not keys or not path.exists():
        return 0
    try:
        with locked(data_root):
            hints = _read_hints(path)
            gone = set(keys).intersection(hints)
            queued = set()
            if finished_only:
                gone = {k for k in gone if isinstance(hints[k], dict) and hints[k].get("hand")
                        and (owner is None or owner in (hints[k].get("owners") or {}))}
                if gone:
                    queued = _pending_shelf_keys(data_root)
                    if queued is None:
                        return 0
                    if owner is None:
                        gone -= queued
            for key in gone:
                others = {k: v for k, v in (hints[key].get("owners") or {}).items()
                          if finished_only and k != owner and _hint_fresh(v, time.time())}
                if others:
                    hints[key] = dict(max(others.values(), key=lambda v: v["at"]), owners=others)
                elif key in queued:
                    hints[key].pop("owners", None)
                else:
                    hints.pop(key)
            if gone:
                _write_json(path, {"version": 1, "hints": hints})
            return len(gone)
    except OSError:
        if not finished_only:
            raise
        logging.getLogger(__name__).warning("Could not clear the finished capture's shelf hint")
        return 0


def hint_entry(data_root: Path, *urls: Any) -> dict | None:
    """{"shelf", "by_hand"} remembered for any of these URLs, if still fresh."""
    keys = [k for k in (url_key(u) for u in urls) if k]
    path = hints_path(data_root)
    if not keys or not path.exists():
        return None
    with locked(data_root):
        hints = _read_hints(path)
    now = time.time()
    for key in keys:
        value = hints.get(key)
        if isinstance(value, dict):
            value = (value.get("owners") or {}).get(getattr(_held, "capture_owner", None), value)
        if _hint_fresh(value, now) or (isinstance(value, dict) and value.get("hand")
                                       and key in (_pending_shelf_keys(data_root) or ())):
            name = clean_shelf_name(value.get("shelf"))
            if name:
                return {"shelf": name, "by_hand": value.get("hand") is True}
    return None


def hint_for(data_root: Path, *urls: Any) -> str | None:
    """The remembered shelf for any of these URLs, if one is still fresh."""
    entry = hint_entry(data_root, *urls)
    return entry["shelf"] if entry else None
