"""Match draft wording in saved timed text. No model or claim entailment."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
import math
import re
import unicodedata
from urllib.parse import quote, unquote

from moments import citation_link
from research import ResearchError
from research_verify import _STOP_WORDS, time_label
import shelf_router

_WORD = re.compile(r"(?<!\w)[+−-]?\d+(?:[.,:/-]\d+)*%?(?!\w)|[^\W_]+(?:['’][^\W_]+)*")
# Single quotes are bounded: "'a 'a 'a ..." otherwise rescans the rest of the line.
_QUOTE = re.compile(r'"([^"\n]+)"|“([^”\n]+)”|«([^»\n]+)»|(?<!\w)[‘\'](.{1,1000}?)[’\'](?!\w)')
_CLOCK_TEXT = r"(?<![\d:])(?:\d{1,3}:)?\d{1,3}:[0-5]\d(?:\.\d+)?(?![\d:])"
_CLOCK = re.compile(_CLOCK_TEXT)
_URL = re.compile(r"https?://[^\s<>\]\"”]+", re.I)
_REF = r"[A-Za-z0-9_-][A-Za-z0-9_.:-]{0,191}"
_ITEM_LINK = re.compile(r"#item/([A-Za-z0-9_.:%-]{1,400})(?:\?t=(\d+(?:\.\d+)?))?")
# Markdown links, including <...> destinations from Uoink's cookbook recaps.
_MD_LINK = re.compile(r"\[([^\[\]\n]{0,300})\]\(\s*(<[^<>\n]{1,4096}>|[^\s()<>]{1,4096}(?:\([^\s()<>]*\)[^\s()<>]*)*)\s*\)")
_TAG = re.compile(r"\[([^\[\]\n]{0,200})\]")
_PAREN_TIME = re.compile(rf"\(\s*(?:at\s+)?({_CLOCK_TEXT})(?:\s*[-–—]\s*({_CLOCK_TEXT}))?\s*\)", re.I)
_TIME_TAG = re.compile(rf"(?:at\s+|t=|@\s*)?({_CLOCK_TEXT})(?:\s*[-–—]\s*({_CLOCK_TEXT}))?(?:\s*[·|,].*)?", re.I)
_TAG_TIME = rf"(?:at\s+)?({_CLOCK_TEXT}|(?:t=)?\d+(?:\.\d+)?s?)"
_EXPLICIT_TAG = re.compile(rf"(?:id|source|src|item|ref)\s*[:=]\s*({_REF}?)(?:\s*[,@·|]?\s*{_TAG_TIME})?", re.I)
# A bare tag's time counts only when the tag names a saved ID ([Scene 2] does not).
_BARE_TAG = re.compile(rf"({_REF}?)(?:\s*[,@·|]?\s*{_TAG_TIME})?", re.I)
# Script and report labels that never name a saved source.
_STAGE = (r"vo|v/o|voice[- ]?over|narrator|host|guest|speaker\s*\d*|b[- ]?roll|a[- ]?roll|music|sfx|sound|"
          r"on[- ]?screen|lower[- ]third|cut(?:\s+to)?|title(?:\s+card)?|intro|outro|cta|hook|beat\s*\d*|"
          r"scene\s*\d*|shot\s*\d*|graphic|caption|pause|transition|cold\s+open|others\s+disagree")
_STAGE_WORD = re.compile(rf"(?:{_STAGE}|\d+|[ivx]+)", re.I)
_PREFIX = re.compile(r"^\s*(?:>\s*)*(?:#{1,6}\s+|[-*+•]\s+|\d{1,3}[.)]\s+)?")
_LABEL = re.compile(rf"^\s*(?:(?:\*\*|__)[^*_\n]{{1,40}}?:\s*(?:\*\*|__)|(?:\*\*|__)[^*_\n]{{1,40}}?(?:\*\*|__)\s*:"
                    rf"|(?:{_STAGE})\s*:)\s*", re.I)
_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!:<>|&@~=\"'])")
_PRIVATE = re.compile(
    r"(?i)(?:https?://|file:|[a-z]:[\\/]|\\\\|(?:^|\s)/[\w.]|"
    r"[\ud800-\udfff])")
_STRONG_KEY = (r"api[ _-]?key|access[ _-]?token|refresh[ _-]?token|auth[ _-]?token|id[ _-]?token|client[ _-]?secret|"
               r"secret[ _-]?key|private[ _-]?key|password|passwd|pwd|passphrase|authorization|"
               r"session[ _-]?(?:id|token)")
_CREDENTIAL = re.compile(
    rf"""(?i)(?:\b(?:{_STRONG_KEY}|secret|token|cookie)["']?\s*=\s*\S"""
    rf"""|\b(?:{_STRONG_KEY})["']?\s*:\s*\S"""
    r"|\bbearer\s+(?=[\w.~+/=-]*\d)[\w.~+/=-]{12,}|\bbasic\s+(?=[A-Za-z0-9+/]*[\d+/])[A-Za-z0-9+/]{12,}={0,2}"
    r"|(?<![\w-])(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{8,}|(?-i:\bAKIA[0-9A-Z]{16}\b)|\bAIza[\w-]{30,}"
    r"|\beyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}|--(?:token|password|api-key)[=\s]\S)")
_MAX_CHECKS = 256
_MAX_TEXT = 100000
_MAX_PASSAGE = 4000
# Uoink playback links start this many seconds before the cue (moments.citation_link).
_LINK_LEAD = 2


# "The secret: consistency" is ordinary script wording. A weak key still hides
# an assignment, or a single value that looks generated ("secret: Zx9-k4Lp").
_WEAK_VALUE = re.compile(r"""(?i)\b(?:secret|token|cookie)["']?\s*:\s*["']?([^\s"']{6,})""")
_SYMBOL = re.compile(r"[^\w.,;:!?'’\"()-]")


def _generated(value):
    if any(c.isdigit() for c in value) or _SYMBOL.search(value):
        return True
    # Linear: count lower-to-upper changes. "YouTube" has one, "SuperSecretValue" two.
    changes = sum(a.islower() and b.isupper() for a, b in zip(value, value[1:]))
    return changes >= 2 or (len(value) >= 24 and value.isascii() and value.replace("_", "").replace("-", "").isalnum())


def credential(text):
    return _CREDENTIAL.search(text) is not None or any(_generated(m[1]) for m in _WEAK_VALUE.finditer(text))


def sensitive(text):
    return credential(text) or _PRIVATE.search(text) is not None


def hidden(record):
    return (any(record.get(k) for k in ("private", "is_private", "held_line", "held_reason", "held", "redacted"))
            or record.get("visibility") == "private")


def _time(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and 0 <= value <= 10**9 else None


def safe_cues(transcript, held, *, first_only=False):
    """Keep original line numbers. Skipped lines are barriers even when times abut."""
    omitted = set()
    if held:
        if not isinstance(held, list):
            return []
        for row in held:
            if not isinstance(row, dict) or type(row.get("line")) is not int:
                return []
            omitted.add(row["line"])
        if len(omitted) != len(held) or min(omitted) < 1 or max(omitted) > len(transcript) + len(held):
            return []
    lines, line = [], 0
    for seg in transcript:
        line += 1
        while line in omitted:
            line += 1
        if isinstance(seg, dict) and not hidden(seg):
            start, end, text = seg.get("start"), seg.get("end"), seg.get("text")
        elif isinstance(seg, (tuple, list)) and len(seg) >= 3:
            start, end, text = seg[:3]
        else:
            continue
        start, end = _time(start), _time(end)
        if start is None or end is None or end <= start or not isinstance(text, str):
            continue
        if len(text) > 65536 or not _WORD.search(text) or sensitive(text):
            continue
        lines.append({"line": line, "start": start, "end": end, "text": text.strip()})
        if first_only:
            break
    return lines


def _adjacent(a, b, gap=5):
    return b["line"] == a["line"] + 1 and a["start"] <= b["start"] <= a["end"] + gap


def _trim(text, limit):
    return text[:limit - 1] + "…" if len(text) > limit else text


def passage(source, cues, first, last, *, offset=0):
    start = cues[first]["start"]
    end = max(c["end"] for c in cues[first:last + 1])
    item = source["item_id"]
    link = None
    if (source["source_type"] in ("video", "short_video") and source["platform"] == "youtube"
            and re.fullmatch(r"[A-Za-z0-9_-]{11}", item)):
        link = citation_link("https://www.youtube.com/watch?v=" + item, start, youtube=True, lead=0)
    text = " ".join(c["text"] for c in cues[first:last + 1])
    truncated = len(text) > _MAX_PASSAGE
    if truncated and offset:
        # Locate the match in the original spelling, even when punctuation
        # or case folding changed the length of the normalized prefix.
        remaining = offset
        for token in _WORD.finditer(cues[first]["text"]):
            if remaining <= 0:
                text = "…" + text[token.start():]
                break
            remaining -= len(token[0].casefold()) + 1
    before = cues[first - 1]["text"][-300:] if first and _adjacent(cues[first - 1], cues[first], gap=30) else ""
    after = (cues[last + 1]["text"][:300] if last + 1 < len(cues)
             and _adjacent(cues[last], cues[last + 1], gap=30) else "")
    return {"item_id": item, "title": source["title"], "line": cues[first]["line"],
            "end_line": cues[last]["line"], "start": start, "end": end, "time_label": time_label(start),
            "text": _trim(text, _MAX_PASSAGE),
            "truncated": truncated, "context": " ".join(filter(None, (before, _trim(text, 800), after))),
            "context_url": f"#item/{quote(item, safe='')}?t={start}", "deep_link": link,
            "transcript_source": source.get("transcript_source")}


def _words(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return _WORD.findall(text)


def _seconds(text):
    """A typed clock or a plain number of seconds, at the precision written."""
    if text is None:
        return None
    text = text.removeprefix("t=")
    value = 0.0
    for part in text.rstrip("sS").split(":"):
        value = 60 * value + float(part)
    value = _time(value)
    return int(value) if value is not None and value.is_integer() and "." not in text else value


class _Cite:
    """Citation pieces from one draft span. Bare tags resolve only to saved IDs."""
    def __init__(self):
        self.sources, self.keys, self.candidates, self.times = [], [], [], []

    def __bool__(self):
        return bool(self.sources or self.keys or self.candidates or self.times)

    def single(self):
        return len(set(self.sources) | set(self.keys) | {c for c, _ in self.candidates}) <= 1

    def time(self, first, last=None, kind="typed"):
        start, end = _seconds(first), _seconds(last)
        if start is not None:
            self.times.append((start, end if end is not None and end >= start else start, kind))

    def link(self, url):
        url = url.rstrip(".,;:!?)'’")
        if local := _ITEM_LINK.search(url):
            # A dashboard address such as http://127.0.0.1:5179/#item/ID?t=12.5
            self.sources.append(unquote(local[1]))
            self.time(local[2], kind="link")
            return
        key = shelf_router.lookup_key(url)
        if key and key.startswith("yt:"):
            self.sources.append(key[3:])
        elif key:
            self.keys.append(key)
        if stamp := re.search(r"[?&#](?:t|start|time_continue)=(\d+(?:\.\d+)?)s?(?![\w.])", url):
            self.time(stamp[1], kind="link")
        elif clock := re.search(r"[?&#](?:t|start)=(?=\d)(?:(\d{1,4})h)?(?:(\d{1,4})m)?(?:(\d{1,4})s)?(?!\w)", url):
            h, m, s = (int(n or 0) for n in clock.groups())
            self.time(str(h * 3600 + m * 60 + s), kind="link")

    def tag(self, inner):
        inner = inner.strip()
        if match := _TIME_TAG.fullmatch(inner):
            self.time(match[1], match[2])
        elif match := _EXPLICIT_TAG.fullmatch(inner):
            self.sources.append(match[1])
            self.time(match[2])
        elif (match := _BARE_TAG.fullmatch(inner)) and not _STAGE_WORD.fullmatch(match[1]):
            # [VO], [B-roll], [1] and unknown words stay stage directions.
            self.candidates.append((match[1], match[2]))


def _md_link(match):
    """Use the destination as the citation. Keep a label only when it is prose."""
    label, dest = match[1].strip(), match[2].strip("<>").strip()
    if not dest.lower().startswith(("http://", "https://", "#item/")):
        return f" {label} "
    if clock := re.match(rf"(?:at\s+)?({_CLOCK_TEXT})", label, re.I):
        # A report chip or recap label such as "02:10 · Channel" names its typed time.
        return f" [{clock[1]}] {dest} "
    words = label.split()
    if len(words) <= 3 and not any(q in label for q in '"“”«»'):
        return f" {dest} "
    return f" {label} {dest} "


def _citation(text, *, bare=False):
    """Separate citation pieces from the words to check."""
    cite = _Cite()

    def url(match):
        cite.link(match[0])
        return " "

    def item(match):
        cite.sources.append(unquote(match[1]))
        cite.time(match[2], kind="link")
        return " "

    def tag(match):
        cite.tag(match[1])
        return " "

    def paren(match):
        cite.time(match[1], match[2])
        return " "

    clean = _URL.sub(url, text)
    clean = _ITEM_LINK.sub(item, clean)
    clean = _TAG.sub(tag, clean)
    clean = _PAREN_TIME.sub(paren, clean)
    if bare:
        # Only beside a quote. In prose, "opens at 10:30" is wording, not a citation.
        clean = _CLOCK.sub(lambda m: cite.time(m[0]) or " ", clean)
    return clean, cite


def _claims(part, line, *, attribution=False):
    rows = []
    for fragment in re.split(r"(?<=[.!?])\s+", part):
        clean, cite = _citation(fragment, bare=attribution)
        clean = clean.strip(" \t[]()•*_:;,-")
        if not _WORD.search(clean) or _STAGE_WORD.fullmatch(clean):
            if cite and rows and not rows[-1][3]:
                # "Sentence. [01:05](link)" cites the sentence before it.
                rows[-1] = (*rows[-1][:3], cite)
            continue
        if attribution and (len(_words(clean)) < 2 or re.fullmatch(
                r"(?i)(?:\w+\s+){0,2}(?:said|says|wrote|writes|asked|added|replied)[,:]?", clean)):
            continue
        rows.append((line, clean, "claim", cite))
    yield from rows


def _prepare(raw):
    """Undo Markdown escapes and drop list, heading, blockquote and speaker labels."""
    raw = _ESCAPE.sub(r"\1", raw)
    block = re.match(r"\s*>", raw) is not None
    raw = raw[_PREFIX.match(raw).end():]
    while label := _LABEL.match(raw):
        if not label.end():
            break
        raw = raw[label.end():]
    return _MD_LINK.sub(_md_link, raw), block


def _line(raw, line, block):
    quotes = list(_QUOTE.finditer(raw))
    if block and not quotes:
        clean, cite = _citation(raw, bare=True)
        clean = clean.strip(" \t[]()•*_")
        if _WORD.search(clean):
            yield line, clean, "quote", cite
        return
    if not quotes:
        yield from _claims(raw, line)
        return
    pos = 0
    for i, match in enumerate(quotes):
        left = raw[pos:match.start()]
        right = raw[match.end():quotes[i + 1].start() if i + 1 < len(quotes) else None]
        yield from _claims(left, line, attribution=True)
        _, cite = _citation(re.split(r"(?<=[.!?])\s+", right, maxsplit=1)[0], bare=True)
        if not cite and not i:
            _, cite = _citation(left, bare=True)
        words = _TAG.sub(" ", match[match.lastindex])
        yield line, words, "quote", cite
        pos = match.end()
    yield from _claims(raw[pos:], line, attribution=True)


def _draft(text):
    """Keep quote boundaries intact and attach nearby citations only once."""
    previous = None
    for line, raw in enumerate(text.splitlines(), 1):
        if credential(raw) or credential(_ESCAPE.sub(r"\1", raw)):
            # Splitting password="..." first would echo the quoted value.
            yield line, None, "claim", _Cite()
            previous = None
            continue
        raw, block = _prepare(raw)
        if not raw.strip():
            continue
        rows = list(_line(raw, line, block))
        if block and previous is not None:
            # Uoink reports put the source chip on the line above each quote.
            rows = [(n, t, kind, cite if cite or kind != "quote" else previous) for n, t, kind, cite in rows]
        yield from rows
        clean, cite = _citation(raw)
        previous = cite if not rows and cite and cite.single() and not _WORD.search(clean) else None


def _stem(word):
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) >= len(suffix) + 4 and word.endswith(suffix):
            return word[:-len(suffix)].removesuffix("e")
    return word.removesuffix("e") if len(word) > 5 else word


def _terms(words):
    return {_stem(w) for w in words if w not in _STOP_WORDS}


def _negated(words):
    return any(w in ("never", "no", "not", "without", "cannot") or w.endswith("n't") for w in words)


def evidence(source, cues, question, ranges=()):
    """Prefer question terms. Break ties in favor of discussion over an ad read.

    ``ranges`` are the item's current sponsor tags (chapters and manual). A line
    inside one counts as an ad even without disclosure wording. Times are unchanged.
    """
    from .sponsor_reads import _Intervals, is_disclosure

    wanted = _terms(_words(question))
    tagged = _Intervals(ranges) if ranges else None

    def score(i):
        terms = _terms(_words(cues[i]["text"]))
        ad = is_disclosure(cues[i]["text"]) or bool(tagged and tagged.overlaps(cues[i]["start"], cues[i]["end"]))
        return len(wanted.intersection(terms)), not ad, min(20, len(terms))

    index = max(range(len(cues)), key=score)
    result = passage(source, cues, index, index)
    result["selection"] = "question_terms" if score(index)[0] else "sample"
    return result


class _Query:
    def __init__(self, line, text, kind, cite, sanitize):
        self.redacted = text is None or sensitive(text)
        self.words = [] if self.redacted else _words(text)
        self.needle = " " + " ".join(self.words) + " "
        self.terms = _terms(self.words)
        self.line, self.kind = line, kind
        self.text = "[private text]" if self.redacted else sanitize(text, max_len=4000)
        self.cite = cite
        self.bind(set(), {})
        self.exact = False
        self.hits = []
        self.best = 0
        self.limited = len(self.words) > 400
        self.remaining = 100000

    def bind(self, known, keys):
        """Resolve links to saved items, and bare tags only when they name a saved ID."""
        cite = self.cite
        sources = [*cite.sources, *(keys[k] for k in cite.keys if k in keys),
                   *(ref for ref, _ in cite.candidates if ref in known)]
        times = list(cite.times)
        for ref, stamp in cite.candidates:
            if ref in known and (value := _seconds(stamp)) is not None:
                times.append((value, value, "typed"))
        self.sources = list(dict.fromkeys(sources))
        self.times = times

    def _rank(self, source, cues, first, last):
        same = not self.sources or source["item_id"] in self.sources
        low = math.floor(cues[first]["start"])
        high = max(c["end"] for c in cues[first:last + 1])
        # A typed time names a second inside the quote. Playback links start early.
        right = not self.times or any(
            start < high and end >= low - (_LINK_LEAD if kind == "link" else 0) for start, end, kind in self.times)
        return int(same) * 2 + int(right)

    def add(self, source, cues, first, last, score, conflict=False, *, offset=0):
        exact = score == 1
        if self.exact and not exact:
            return
        if exact and not self.exact:
            self.hits.clear()
            self.exact = True
        if not exact and score < self.best - .05:
            return
        self.best = max(self.best, score)
        self.hits = [hit for hit in self.hits if hit[0] >= self.best - .05]
        rank = self._rank(source, cues, first, last)
        if len(self.hits) == 3:
            lowest = (self.hits[-1][1], self.hits[-1][0])
            if (rank, score) < lowest:
                return
            if (rank, score) == lowest:
                # Prefer another recording to a third occurrence in the same one.
                ids = [hit[2]["item_id"] for hit in self.hits]
                if source["item_id"] in ids or len(set(ids)) == 3:
                    return
                for i in (2, 1):
                    if ids[i] in ids[:i] and self.hits[i][1] == rank:
                        self.hits.pop(i)
                        break
                else:
                    return
        entry = passage(source, cues, first, last, offset=offset)
        self.hits.append((score, rank, entry, conflict))
        self.hits.sort(key=lambda hit: (hit[1], hit[0]), reverse=True)
        del self.hits[3:]

    def match(self, source, cues, body, starts, tokens, owners, positions):
        if self.redacted:
            return
        pos = body.find(self.needle)
        if pos != -1:
            while pos != -1:
                first = bisect_right(starts, pos) - 1
                last = bisect_right(starts, pos + len(self.needle) - 2) - 1
                self.add(source, cues, first, last, 1, offset=pos - starts[first])
                if len(self.hits) == 3:
                    if not self.times or self.hits[-1][1] == 3 or first + 1 == len(cues):
                        break
                    # Repetitions in the same cue all have the same timestamp.
                    pos = starts[first + 1] - 1
                pos = body.find(self.needle, pos + 1)
            return
        if self.exact or len(self.terms) < 2 or len(self.words) > 400:
            return
        # Use rare shared terms to locate short candidate windows. Bound the
        # work on repeated boilerplate, without limiting exact matches.
        shared = self.terms.intersection(positions)
        if len(shared) < max(2, len(self.terms) * .55):
            return
        anchors = sorted(shared, key=lambda w: (len(positions[w]), w))[:2]
        best = {}
        for anchor in anchors:
            offset = next(i for i, word in enumerate(self.words) if _stem(word) == anchor)
            if len(positions[anchor]) > 64:
                self.limited = True
            for pos in positions[anchor][:64]:
                self.remaining -= len(self.words) + 2
                if self.remaining < 0:
                    self.limited = True
                    break
                left = max(0, pos - offset)
                right = min(len(tokens), left + len(self.words) + 2)
                window = tokens[left:right]
                if "|" in window:
                    continue
                overlap = [i for i, w in enumerate(window) if _stem(w) in self.terms]
                if len(overlap) < 2:
                    continue
                fragment = window[overlap[0]:overlap[-1] + 1]
                terms = _terms(fragment)
                common = len(self.terms & terms)
                score = 2 * common / (len(self.terms) + len(terms))
                if common < max(2, len(self.terms) * .55) or score < .65:
                    continue
                first, last = owners[left + overlap[0]], owners[left + overlap[-1]]
                numbers = {t for t in self.words if any(ch.isdigit() for ch in t)}
                conflict = _negated(self.words) != _negated(window) or not numbers.issubset(window)
                best[first, last] = max(best.get((first, last), (0, False)), (min(score, .99), conflict))
        for (first, last), (score, conflict) in best.items():
            self.add(source, cues, first, last, score, conflict)

    def result(self, partial=False):
        first = self.times[0] if self.times else (None, None, None)
        row = {"line": self.line, "kind": self.kind, "text": self.text,
               "cited_start": first[0], "cited_time_kind": first[2],
               "cited_item_id": self.sources[0] if self.sources else None,
               "cited_times": [{"start": a, "end": b, "kind": k} for a, b, k in self.times]}
        if self.redacted:
            # Never searched. Distinct from missing so a draft line is not reported as unsupported.
            return {**row, "status": "redacted", "flags": ["redacted"], "matches": []}
        status = ("missing" if not self.hits else "ambiguous" if len(self.hits) > 1 else
                  "exact" if self.exact else "approximate")
        flags = []
        if not self.sources and (not self.times or self.kind == "claim"):
            flags.append("uncited")
        if self.kind == "claim":
            flags.append("verify_claim")
        if self.hits and self.hits[0][1] < 2:
            flags.append("wrong_source")
        if self.hits and not self.hits[0][1] % 2:
            flags.append("wrong_time")
        if not self.hits or not self.exact or "wrong_source" in flags:
            flags.append("unsupported")
        if not self.exact and self.limited:
            flags.append("approximate_limited")
        if self.hits and self.hits[0][3]:
            flags.append("check_numbers_or_negation")
        if partial:
            flags.append("incomplete_scan")
        return {**row, "status": status, "flags": flags, "matches": [hit[2] for hit in self.hits]}


class Checker:
    """Stream one saved transcript at a time and retain at most three passages per check."""
    def __init__(self, text, sanitize):
        if not isinstance(text, str) or len(text) > _MAX_TEXT or not text.strip():
            raise ResearchError("Paste a draft of up to 100,000 characters.")
        self.queries = []
        self.checked = 0
        self.skipped = Counter()
        for values in _draft(text):
            if len(self.queries) >= _MAX_CHECKS:
                raise ResearchError("Check up to 256 quotes or sentences at once.", "scope_limit")
            self.queries.append(_Query(*values, sanitize))
        if not self.queries:
            raise ResearchError("Paste a quote or sentence to check.")
        self.wanted = set().union(*(q.terms for q in self.queries))

    def bind(self, known, keys):
        for query in self.queries:
            query.bind(known, keys)

    def add(self, source, cues, reason):
        if not cues:
            self.skipped[reason] += 1
            return
        self.checked += 1
        starts, tokens, owners, positions = [], [], [], {}
        size = 0
        for i, cue in enumerate(cues):
            if i and not _adjacent(cues[i - 1], cue):
                tokens.append("|")
                owners.append(i)
                size += 2
            starts.append(size)
            for word in _words(cue["text"]):
                stem = _stem(word)
                if stem in self.wanted:
                    positions.setdefault(stem, []).append(len(tokens))
                tokens.append(word)
                owners.append(i)
                size += len(word) + 1
        body = " " + " ".join(tokens) + " "
        for query in self.queries:
            query.match(source, cues, body, starts, tokens, owners, positions)

    def result(self):
        partial = "scan_limit" in self.skipped
        checks = [q.result(partial) for q in self.queries]
        counts = Counter(dict.fromkeys(("exact", "approximate", "ambiguous", "missing", "redacted",
                                        "uncited", "unsupported", "wrong_time", "wrong_source"), 0))
        for row in checks:
            counts.update({row["status"], *row["flags"]})
        message = "Matches show saved wording. Check the context before relying on a claim."
        if partial:
            message += " Some saves were not read because the scan reached its size limit. Choose fewer shelves."
        return {"ok": True, "checked_sources": self.checked, "skipped": dict(self.skipped), "partial": partial,
                "checks": checks, "counts": dict(counts), "message": message}
