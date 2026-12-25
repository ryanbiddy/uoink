"""Keep the original cue and its position while publishing only reviewed speech."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from itertools import groupby
from pathlib import Path
import hashlib
import json
import math
import re
import sqlite3
import unicodedata
from uoink_core.storage import checked_path, open_regular, read_checked_json, unlink_regular


SCORES = ("no_speech_prob", "avg_logprob", "compression_ratio")
# Exact whole lines reported in openai/whisper discussions 171 and 293,
# and amicalhq/amical issue 71. Never substring-match a speaker discussing one.
_PHRASES = {
    "thank you", "thanks for watching", "thank you for watching",
    "please like and subscribe", "subtitles by the amara org community",
    "sottotitoli creati dalla comunità amara org",
    "sous titres réalisés par l amara org", "ご視聴ありがとうございました",
}
_LABEL = re.compile(r"(?:\[[^][\n]{1,100}\]|\([^()\n]{1,100}\))")
_SOUNDS = {"music", "applause", "door closes", "door opens", "laughter", "laughs",
           "cheering", "silence", "inaudible", "background music", "instrumental",
           "footsteps", "clapping", "crowd cheering", "door slams", "phone rings",
           "sighs", "gasps", "coughs", "music playing", "soft music", "upbeat music",
           "musique", "applaudissements", "música", "aplausos"}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def scores(row):
    return {key: row[key] for key in SCORES if _number(row.get(key))}


def _normalized(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def _label(text, note_wrapped):
    if note_wrapped:
        text = text[1:-1].strip()
        if not text.strip("♪♫… .\t\n") or text.casefold() in _SOUNDS:
            return True
    matches = _LABEL.findall(text)
    return bool(matches and not _LABEL.sub("", text).strip()
                and all(_normalized(label) in _SOUNDS for label in matches))


def repeated_phrase(tokens):
    """Start and width of a 2–8 word phrase repeated at least four times."""
    for offset in range(min(2, len(tokens))):
        for width in range(2, min(8, (len(tokens) - offset) // 4) + 1):
            candidate = tokens[offset:offset + width]
            if (len(set(candidate)) > 1 and
                    all(t == candidate[j % width] for j, t in enumerate(tokens[offset:]))):
                return offset, width
    return None


def reasons(rows, *, whisper, duration=None):
    """One decision per original ordinal. Missing scores are unknown, never zero."""
    result = []
    repeats = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            row = {}
        text = str(row.get("text") or "").strip()
        key = _normalized(text)
        tokens = key.split()
        restored = row.get("review_restored") is True
        score = scores(row)
        silence = score.get("no_speech_prob")
        confidence = score.get("avg_logprob")
        ratio = score.get("compression_ratio", 0)
        # Low silence (<= .20) or a healthy logprob (>= -.50) independently
        # protects speech. The last cue must end within 2 s of the audio end.
        end = row.get("end")
        # The decoder can know the audio duration before the library does.
        at_end = i == len(rows) - 1 and (
            (_number(end) and _number(duration) and duration > 0 and abs(duration - end) <= 2)
            or (duration is None and row.get("held_reason") == "outro"))
        reason = None
        clear = ((silence is not None and silence <= .20)
                 or (confidence is not None and confidence >= -.50))
        note_wrapped = bool(text and text[0] in "♪♫" and text[-1] in "♪♫")
        if not restored and _label(text, note_wrapped):
            reason = "non_speech"
        # Words enclosed in musical notes are lyrics, even on a noisy recording.
        candidate = whisper and not restored and not note_wrapped and not clear and reason is None
        if candidate:
            if silence is not None and silence > .60 and confidence is not None and confidence < -1:
                reason = "low_confidence"
            elif key in _PHRASES:
                if silence is not None and silence >= .40 and confidence is not None and confidence < -1:
                    reason = "silent_phrase"
                elif at_end and key != "thank you":
                    reason = "outro"
            # Four cycles inside one cue also need silence and high compression.
            if (ratio > 2.4 and silence is not None and silence > .60
                    and not _emphasis_or_count(tokens) and repeated_phrase(tokens)):
                reason = "repetition"
        result.append(reason)
        # Three consecutive copies, each short (<=8 words / 80 characters)
        # and each over 2.4 compression. Clear speech breaks the run.
        short = 0 < len(key) <= 80 and len(tokens) <= 8 and not _emphasis_or_count(tokens)
        repeats.append(key if candidate and short and ratio > 2.4 else None)
    for key, group in groupby(enumerate(repeats), key=lambda item: item[1]):
        indices = [i for i, _ in group]
        if key and len(indices) >= 3:
            for i in indices:
                result[i] = result[i] or "repetition"
    return result


def _emphasis_or_count(tokens):
    counts = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}
    return all(t.isdecimal() or t in counts for t in tokens) or (len(tokens) > 1 and len(set(tokens)) == 1)


def partition(rows, *, whisper, duration=None):
    kept, held = [], []
    for line, (row, reason) in enumerate(zip(rows, reasons(rows, whisper=whisper, duration=duration)), 1):
        if reason:
            held.append({"line": line, "reason": reason, "segment": row})
        else:
            kept.append(row)
    return kept, held


def all_rows(kept, held):
    """Linear-time reconstruction, including equal timestamps."""
    by_line = {h["line"]: h["segment"] for h in held}
    if len(by_line) != len(held) or any(type(i) is not int or not 1 <= i <= len(kept) + len(held)
                                        for i in by_line):
        raise ValueError("The saved held-line numbers are invalid.")
    visible = iter(kept)
    return [by_line[i] if i in by_line else next(visible)
            for i in range(1, len(kept) + len(by_line) + 1)]


def reviewed_fields(rows, *, whisper, duration=None, field="transcript"):
    kept, held = partition(rows, whisper=whisper, duration=duration)
    return {field: kept, **({"held_transcript_lines": held} if held else {})}


def held_cue(segment):
    """Return the original timed text if a saved held segment is readable."""
    if not isinstance(segment, dict):
        return None
    start, end, text = segment.get("start"), segment.get("end"), segment.get("text")
    if not _number(start) or not isinstance(text, str) or not text.strip():
        return None
    return start, end if _number(end) else start, text


def notice(held):
    invented = sum(h["reason"] != "non_speech" for h in held)
    labels = len(held) - invented
    parts = []
    if invented:
        parts.append(f"Uoink held back {invented} {'line' if invented == 1 else 'lines'} "
                     "it thinks Whisper made up in silence.")
    if labels:
        parts.append(f"Uoink held back {labels} non-speech {'label' if labels == 1 else 'labels'}.")
    return " ".join(parts)


def _decision(record, field, whisper, duration, restore):
    kept = record.get(field) or []
    held = record.get("held_transcript_lines") or []
    if restore is None:
        return partition(all_rows(kept, held) if held else kept, whisper=whisper, duration=duration)
    if not any(h["line"] == restore for h in held):
        raise ValueError("That line is not held in this item.")
    original = all_rows(kept, held)
    original[restore - 1] = dict(original[restore - 1], review_restored=True)
    original[restore - 1].pop("held_reason", None)
    held = [h for h in held if h["line"] != restore]
    hidden = {h["line"] for h in held}
    return [s for n, s in enumerate(original, 1) if n not in hidden], held


def last_summary(root):
    try:
        with open_regular(root, Path(root) / "transcript-review-summary.txt") as source:
            return source.read()
    except (OSError, UnicodeError):
        return None


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _changed_lines(before, after):
    return len({h["line"] for h in before} ^ {h["line"] for h in after})


class _PublicationPending(RuntimeError):
    """The edited files are on disk and this item still needs to be indexed."""


@contextmanager
def _publishing():
    try:
        yield
    except Exception as exc:
        raise _PublicationPending(str(exc)) from exc


def _generated_section(markdown, section):
    if not section or markdown.count(section) != 1:
        return False
    start = markdown.index(section)
    end = start + len(section)
    return (start == 0 or markdown[start - 1] == "\n") and (end == len(markdown) or markdown[end] == "\n")


def _review_capture(server, item, path, side, kept, held, pending):
    """Write intent first. A stopped CLI can settle each output on its next run."""
    folder = path.parent
    root = server.DESKTOP_ROOT
    corpus = checked_path(root, Path(item["corpus_path"]))
    plain = checked_path(root, folder / "transcript.txt")
    if corpus.parent != folder:
        raise ValueError("A transcript file has moved.")
    def read_text(file):
        with open_regular(root, file) as source:
            return source.read()

    if not pending:
        new = dict(side, transcript=kept, held_transcript_lines=held)
        # A legacy capture gets a first media snapshot, including an all-held item.
        new.setdefault("source_chapters", [])
        new["health"] = server.compute_health(new)
        old_text = server._transcript_text_from_sidecar(side)
        if plain.exists() and read_text(plain).strip() != old_text.strip():
            raise ValueError("The plain transcript has edits. Its files were kept.")
        md = read_text(corpus)
        old_plan = server._capture_media_plan(side, folder, item=item)
        plan = server._capture_media_plan(new, folder, item=item)
        old_block = old_plan["markdown"].rstrip() if old_plan else None
        if not _generated_section(md, old_block):
            # Formats before the media snapshot: replace only the exact
            # transcript block generated from these rows, never the rest of the file.
            entries = side.get("transcript") or []
            legacy, _ = server._transcript_backfill_render(folder, side)
            from library_media import capture_markdown_3180
            historical = capture_markdown_3180(old_plan, entries).rstrip() if old_plan else None
            candidates = [historical, legacy.rstrip(), "## Transcript\n\n" + "\n".join(
                f"- [{server.fmt_time(int(r['start']))}] {r['text']}" for r in entries)]
            old_block = next((b for b in candidates if _generated_section(md, b)), None)
        if not old_block:
            raise ValueError("The saved transcript section has edits. Its files were kept.")
        updated = md.replace(old_block, plan["markdown"].rstrip(), 1)
        pending = {"after": _digest(updated),
                   "changed": _changed_lines(side.get("held_transcript_lines") or [], held),
                   "old_block": old_block, "new_block": plan["markdown"].rstrip(),
                   "old_plain": _digest(old_text.strip())}
        new["pending_transcript_review"] = pending
        if "reliability" in new:
            new["reliability"] = {"status": "not_computed", "spans": [], "span_count": 0}
        server._atomic_write_text(path, json.dumps(new, ensure_ascii=False, indent=2), root=root)
        side = new
    with server._corpus_update_lock:
        md = read_text(corpus)
        if _digest(md) != pending["after"]:
            old, new = pending["old_block"], pending["new_block"]
            if not _generated_section(md, old):
                if not _generated_section(md, new):
                    raise ValueError("The saved transcript section changed during review.")
            else:
                server._atomic_write_text(corpus, md.replace(old, new, 1), root=root)
    if plain.exists():
        target = server._transcript_text_from_sidecar(side)
        current = read_text(plain).strip()
        if current != target.strip():
            if _digest(current) != pending["old_plain"]:
                raise ValueError("The plain transcript changed during review.")
            server._atomic_write_text(plain, target, root=root)
    with _publishing():
        server._index_yoink(folder, side, corpus, path, require_media_update=True)
    latest = read_checked_json(root, path)
    if latest.get("pending_transcript_review") != pending:
        raise ValueError("The transcript changed during review.")
    latest.pop("pending_transcript_review")
    server._atomic_write_text(path, json.dumps(latest, ensure_ascii=False, indent=2), root=root)


def _episode_review(server, item, side, restore, write):
    """Use the original producer file and the podcast's own fenced publisher."""
    import library_media
    import podcasts
    idx = server._get_index()
    episode_id = json.loads(item["metadata_json"])["episode_id"]
    root = podcasts.podcast_storage(server.DATA_ROOT)
    producer = podcasts.episode_media_path(idx, episode_id, server.DATA_ROOT, transcript=True)
    raw = read_checked_json(root, producer)
    duration = side.get("duration_seconds")
    before = raw.get("held_transcript_lines") or []
    published = side.get("held_transcript_lines") or []
    # Do not pair a stale sidecar with a different transcription.
    def signature(record, field):
        return [(s.get("start"), s.get("end"), s.get("text")) for s in
                all_rows(record.get(field) or [], record.get("held_transcript_lines") or [])]
    if signature(raw, "segments") != signature(side, "transcript"):
        raise ValueError("This episode has a newer transcript. Publish it before reviewing.")
    # A stop between producer write and publication leaves two complete
    # versions; the next apply finishes publishing the producer.
    pending = [h["line"] for h in before] != [h["line"] for h in published]
    if pending and restore is not None:
        with _publishing():
            podcasts.episode_to_corpus(idx, episode_id, data_root=server.DATA_ROOT)
        if not any(h["line"] == restore for h in before):
            if any(h["line"] == restore for h in published):
                return len(before), 1  # finish an interrupted restore of this very line
            raise ValueError("That line is not held in this item.")
        pending = False
    kept, held = (raw["segments"], before) if pending else _decision(
        raw, "segments", True, duration, restore)
    if write and (held != before or pending):
        if not pending:
            run = raw.get("diarization_run")
            valid = isinstance(run, dict) and run.get("artifact_sha256") == hashlib.sha256(
                library_media.transcript_artifact_bytes(raw)).hexdigest()
            raw.update(segments=kept, held_transcript_lines=held)
            if valid:
                run["artifact_sha256"] = hashlib.sha256(library_media.transcript_artifact_bytes(raw)).hexdigest()
            server._atomic_write_text(producer, json.dumps(raw, ensure_ascii=False, indent=2), root=root)
        with _publishing():
            podcasts.episode_to_corpus(idx, episode_id, data_root=server.DATA_ROOT)
    return len(held), _changed_lines(published, held)


def _item_review(server, item, restore, write):
    from contextlib import nullcontext
    from source_subscriptions import CaptureLock

    if not item.get("sidecar_path") and restore is None:
        return 0, 0
    path = Path(item.get("sidecar_path") or "")
    episode = item.get("source_type") == "episode"
    root = server._item_storage_root(item)
    path = checked_path(root, path)
    if not episode and not server._transcript_backfill_inside_library(path):
        raise ValueError("The transcript is outside the library.")
    if not path.is_file():
        if restore:
            raise ValueError("This save has no transcript file.")
        return 0, 0
    side = read_checked_json(root, path)
    if not isinstance(side, dict) or not (side.get("transcript") or side.get("held_transcript_lines")
                                           or side.get("pending_transcript_review")):
        if restore:
            raise ValueError("This save has no held lines.")
        return 0, 0
    if side.get("video_id") != item["video_id"]:
        raise ValueError("The transcript belongs to another item.")
    if write:
        url = side.get("source_url") or side.get("url") or item["video_id"]
        key = side.get("capture_key") if episode else None
        lock = CaptureLock.try_acquire(server.DATA_ROOT, key or server._manual_capture_key(url))
        if lock is None:
            raise ValueError("A capture is using this item. Run the command again when it finishes.")
    else:
        lock = nullcontext()
    with lock, server._sidecar_update_lock:
        if write and read_checked_json(root, path) != side:
            raise ValueError("The transcript changed during review.")
        if episode:
            return _episode_review(server, item, side, restore, write)
        before = side.get("held_transcript_lines") or []
        pending = side.get("pending_transcript_review")
        if pending and restore is not None:
            _review_capture(server, item, path, side, side["transcript"], before, pending)
            side = read_checked_json(root, path)
            rows = all_rows(side["transcript"], before)
            if 1 <= restore <= len(rows) and rows[restore - 1].get("review_restored"):
                return len(before), 1
            pending = None
        if pending:
            kept, held = side["transcript"], before
        else:
            kept, held = _decision(side, "transcript", side.get("transcript_source") == "asr",
                                   side.get("duration_seconds"), restore)
        if write and (held != before or pending):
            _review_capture(server, item, path, side, kept, held, pending)
        return len(held), pending.get("changed", 0) if pending else _changed_lines(before, held)


def tidy(server, *, apply=False, restore=None):
    """Foreground CLI work. Committed items survive Ctrl+C and helper restarts."""
    from library_media import MediaError
    from source_subscriptions import CaptureLock
    idx = server._get_index()
    if restore:
        item = idx.get_yoink(restore[0])
        if not item or item.get("deleted_at"):
            raise ValueError("Saved item not found.")
        line = int(restore[1])
        if line < 1:
            raise ValueError("Line numbers start at 1.")
        try:
            _item_review(server, item, line, True)
        except (MediaError, sqlite3.Error, _PublicationPending) as exc:
            raise ValueError(str(exc)) from exc
        return {"ok": True, "review_summary": f"Restored line {line} to the transcript and search."}
    lock = CaptureLock.try_acquire(server.DATA_ROOT, "tidy-transcripts")
    if lock is None:
        raise ValueError("A transcript review is already running.")
    mode = "apply" if apply else "dry-run"
    with lock:
        checkpoint = checked_path(server.DATA_ROOT, Path(server.DATA_ROOT) / f"transcript-review-{mode}.json")
        summary_path = checked_path(server.DATA_ROOT, Path(server.DATA_ROOT) / "transcript-review-summary.txt")
        progress = {"cursor": "", "held": 0, "changed": 0, "errors": [], "root": str(server.DESKTOP_ROOT)}
        if checkpoint.is_file():
            try:
                previous = read_checked_json(server.DATA_ROOT, checkpoint)
                if (not isinstance(previous, dict)
                        or any(type(previous.get(k)) is not type(v) for k, v in progress.items())
                        or previous["held"] < 0 or previous["changed"] < 0):
                    raise ValueError("invalid progress")
            except ValueError as exc:
                raise ValueError(f"Repair or remove the damaged checkpoint {checkpoint} "
                                 f"and run uoink tidy-transcripts --{mode} again.") from exc
            if previous.get("root") == progress["root"]:
                progress = previous
        # Commit progress between pages. Replaying a partial page is safe:
        # each item's intent or completed decision is already on disk.
        try:
            while True:
                with idx.read_snapshot() as db:
                    items = db.execute(
                        "SELECT video_id, title, slug, source_type, sidecar_path, corpus_path, metadata_json FROM yoinks "
                        "WHERE deleted_at IS NULL AND video_id>? ORDER BY video_id LIMIT 64",
                        (progress["cursor"],)).fetchall()
                if not items:
                    break
                for item in items:
                    try:
                        count, difference = _item_review(server, dict(item), None, apply)
                        progress["held"] += count
                        progress["changed"] += difference
                    except _PublicationPending as exc:
                        # Cursor and totals still describe the last completed item.
                        server._atomic_write_text(checkpoint, json.dumps(progress), root=server.DATA_ROOT)
                        message = (f"Publication stopped at {item['video_id']}. "
                                   f"Run uoink tidy-transcripts --{mode} to resume.")
                        return {"ok": False, "review_summary": message, "error": message,
                                "errors": [*progress["errors"], {"item": item["video_id"], "error": str(exc)}],
                                "held_count": progress["held"], "changed": progress["changed"]}
                    except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error, MediaError) as exc:
                        progress["errors"].append({"item": item["video_id"], "error": str(exc)})
                    progress["cursor"] = item["video_id"]
                server._atomic_write_text(checkpoint, json.dumps(progress), root=server.DATA_ROOT)
        except KeyboardInterrupt:
            server._atomic_write_text(checkpoint, json.dumps(progress), root=server.DATA_ROOT)
            raise ValueError(f"Review stopped. Run uoink tidy-transcripts --{mode} to resume.") from None
        total, changed, errors = progress["held"], progress["changed"], progress["errors"]
        action = "Changed" if apply else "Would change"
        summary = (f"Last review found {total} held or suspect {'line' if total == 1 else 'lines'}. "
                   f"{action} {changed} {'line' if changed == 1 else 'lines'}. "
                   "Without Whisper scores, only a known phrase at the end can be flagged as invented. "
                   "A scoreless closing ‘Thank you’ stays.")
        if errors:
            summary += f" {len(errors)} saves need another look."
        server._atomic_write_text(summary_path, summary, root=server.DATA_ROOT)
        if checkpoint.exists():
            unlink_regular(server.DATA_ROOT, checkpoint)
        return {"ok": not errors, "held_count": total, "changed": changed,
                "review_summary": summary, "errors": errors, **({"error": summary} if errors else {})}


# ---------------------------------------------------------------------------
# Caption coverage: does the saved track reach the end of its media?
# ---------------------------------------------------------------------------
# A caption download can stop early and still parse (a cut file, or a track
# the platform is still writing). Real speech can also end early. Nothing a
# save holds tells the two apart, so captions with an unexplained end are not
# called complete: they read "unknown", with the place where they stop.
#
# Unexplained means one of:
# * cut_short / ends_early: the media goes on for a minute or more, or for
#   over a quarter of its length, after the last caption (under / from 25%).
# * gap: five minutes or more, and over a quarter of the media, with no
#   caption between two captions or before the first one.
# * no_length: the length is missing, or the captions run far past it.
# * live: saved during a live stream or right after it, before the track settles.
# * sampled: local transcription heard only sections of the media.
#
# Local transcription of the whole file heard its end, so it is never judged
# by reach, only by whether the file was the finished video. Sound labels the review held back ([Music]) are part of the track.
TAIL_SECONDS, TAIL_SHARE, TAIL_LEAST = 60, 4, 5   # a minute, or over 1/4 and five seconds
GAP_SECONDS, GAP_SHARE = 300, 4
CUE_SECONDS = 60               # the most a short cue can cover
EDIT_SECONDS = 5               # how far a cue can move between two versions of a track
COVERAGE_WHOLE = {"state": "whole"}
LIMITED_STATES = ("cut_short", "ends_early", "gap")  # reported with a note
PARTIAL_STATES = ("cut_short",)  # research counts the source as partial, not ready
UNKNOWN_STATES = (*LIMITED_STATES, "no_length", "live", "sampled")  # never "complete"


def _seconds(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def cue_end(start, end, length):
    """How far one cue really covers. A short text stretched over the rest of
    the media (an open end time, a watermark) covers at most a minute. Older
    saves merged thousands of words into one cue: about three characters a
    second is slower than any speech, so those keep their whole span."""
    return min(end, start + max(CUE_SECONDS, length / 3))


def caption_spans(entries, *, labels=False):
    """(start, end) of every cue with text, from dict rows or (start, end, text).
    ``labels`` keeps each stated end: "[Music]" can last for half an hour."""
    spans = []
    for entry in entries if isinstance(entries, (list, tuple)) else ():
        if isinstance(entry, dict):
            start, end, text = entry.get("start"), entry.get("end"), entry.get("text")
        elif isinstance(entry, (list, tuple)) and len(entry) >= 3:
            start, end, text = entry[0], entry[1], entry[2]
        else:
            continue
        text = str(text or "").strip()
        if not text:
            continue
        span = cue_span(start, end, math.inf if labels else len(text))
        if span:
            spans.append(span)
    return spans


def cue_span(start, end, length):
    """(start, end) of one cue with ``length`` characters, or None without a time."""
    start, end = _seconds(start), _seconds(end)
    start = end if start is None else start
    if start is None:
        return None
    return start, cue_end(start, end if end is not None and end >= start else start, length)


def caption_extent(rows, held=()):
    """(reach, covered, (gap start, gap length)) of a track in seconds, or
    None without a timed spoken cue."""
    return span_extent(caption_spans(rows), held)


def span_extent(spoken, held=()):
    if not spoken:
        return None
    last = max(start for start, _ in spoken)
    # A label that starts among the words may be a watermark over the whole file.
    labels = [(start, end if start >= last else min(end, start + CUE_SECONDS))
              for start, end in caption_spans(held, labels=True)]
    covered = reach = 0.0
    gap = (0.0, 0.0)
    for start, end in sorted([*spoken, *labels]):
        if start - reach > gap[1]:
            gap = (reach, start - reach)
        covered += max(0.0, end - max(start, reach))
        reach = max(reach, end)
    return reach, covered, gap


def track_rows(sidecar):
    """Spoken rows and held non-speech labels; malformed values read as none."""
    rows = sidecar.get("transcript")
    held = sidecar.get("held_transcript_lines")
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    held = [h.get("segment") for h in held if isinstance(h, dict) and h.get("reason") == "non_speech"
            and isinstance(h.get("segment"), dict)] if isinstance(held, list) else []
    return rows, held


def tail_state(reach, duration):
    """"cut_short" or "ends_early" when the media goes on unexplained, else None."""
    tail = duration - reach
    if tail < TAIL_LEAST or (tail < TAIL_SECONDS and tail * TAIL_SHARE <= duration):
        return None
    return "ends_early" if reach * 4 >= duration else "cut_short"


def past_the_end(reach, duration):
    """Captions far longer than the media: one of the two belongs to another cut."""
    return reach > duration * 1.1 + TAIL_SECONDS


def extent_state(extent, duration):
    """Why a track with this extent can't be called whole, or None."""
    if not duration or not extent or past_the_end(extent[0], duration):
        return "no_length"
    reach, _covered, (_start, gap) = extent
    return tail_state(reach, duration) or (
        "gap" if gap >= GAP_SECONDS and gap * GAP_SHARE > duration else None)


def still_live(metadata):
    """The source was live, or had just ended, when this was saved."""
    return isinstance(metadata, dict) and (metadata.get("live_status") in ("is_live", "post_live")
                                           or metadata.get("is_live") is True)


def coverage_fact(sidecar):
    """What the index stores about a save with words: COVERAGE_WHOLE, or why
    Uoink can't say that the words reach the end. None without words."""
    rows, held = track_rows(sidecar) if isinstance(sidecar, dict) else ([], [])
    if not any(str(row.get("text") or "").strip() for row in rows):
        return None  # the transcript is missing, not short
    if sidecar.get("saved_while_live") is True or still_live(sidecar):
        return {"state": "live"}  # the recording itself may still be growing
    source = sidecar.get("transcript_source")
    if source not in (None, "captions"):
        asr = sidecar.get("asr_fallback")
        sampled = isinstance(asr, dict) and asr.get("coverage") == "sampled_sections"
        return {"state": "sampled"} if sampled else dict(COVERAGE_WHOLE)
    if source is None and (sidecar.get("source_type") in ("episode", "podcast") or sidecar.get("transcript_model")):
        return dict(COVERAGE_WHOLE)  # Uoink transcribed the whole episode itself
    duration, extent = _seconds(sidecar.get("duration_seconds")), caption_extent(rows, held)
    state = extent_state(extent, duration)
    if state is None:
        return dict(COVERAGE_WHOLE)
    if state == "no_length":
        return {"state": state}
    reach, covered, (gap_start, gap) = extent
    return {"state": state, "reach_seconds": round(reach, 1), "covered_seconds": round(min(covered, reach), 1),
            "duration_seconds": duration,
            **({"gap_start": round(gap_start, 1), "gap_end": round(gap_start + gap, 1)} if state == "gap" else {})}


def caption_coverage(sidecar):
    """The fact when the captions stop early or leave a hole, else None."""
    fact = coverage_fact(sidecar)
    return fact if fact and fact["state"] in LIMITED_STATES else None


def download_fact(entries, duration):
    """coverage_fact for a fresh caption download, before its review."""
    rows, held = [], []
    for start, end, text in entries:
        text = str(text or "").strip()
        label = text and _label(text, text[0] in "♪♫" and text[-1] in "♪♫")
        (held if label else rows).append({"start": start, "end": end, "text": text})
    return coverage_fact({"transcript_source": "captions", "duration_seconds": duration, "transcript": rows,
                          "held_transcript_lines": [{"reason": "non_speech", "segment": row} for row in held]})


def falls_short(entries, duration):
    """A fresh caption download that ends early or has a hole, so it is worth asking again."""
    return (download_fact(entries, duration) or {}).get("state") in LIMITED_STATES


def timed_entries(rows):
    """(start, end, text) of every saved cue with text. A cue whose times are
    missing or unreadable keeps its words, at the place its neighbours give it."""
    entries, last = [], 0.0
    for row in rows if isinstance(rows, (list, tuple)) else ():
        if not isinstance(row, dict):
            continue
        text = row.get("text")
        text = text if isinstance(text, str) else str(text or "")
        if not text.strip():
            continue
        start, end = _seconds(row.get("start")), _seconds(row.get("end"))
        if start is None:
            start = last if end is None else min(last, end)
        else:
            start = row["start"] if _number(row["start"]) else start
        end = start if end is None or end < start else row["end"] if _number(row["end"]) else end
        entries.append((start, end, text))
        last = end
    return entries


# A word, or one character of a script written without spaces (Thai to Khmer,
# kana, Chinese characters).
_WORDS = re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]"
                    "|[^\\W\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]+")


def _spoken(entries, duration):
    """Sorted [start, end, words, how many] of the cues with words in the
    media. Text without spaces, as in Japanese, is compared by character."""
    limit = _seconds(duration) or math.inf
    cues = []
    for start, end, text in entries:
        text = str(text or "").strip()
        if not text or _label(text, text[0] in "♪♫" and text[-1] in "♪♫"):
            continue
        span = cue_span(start, end, len(text))
        if span is None or span[0] >= limit:
            continue
        words = _WORDS.findall(unicodedata.normalize("NFKC", text).casefold()) or [text]
        cues.append([*span, Counter(words), len(words)])
    return sorted(cues, key=lambda cue: cue[:2])


def _nearby(cues, others, slack):
    """Each cue with the ``others`` within ``slack`` seconds, both sorted by start."""
    active, following = [], 0
    for cue in cues:
        while following < len(others) and others[following][0] <= cue[1] + slack:
            active.append(others[following])
            following += 1
        active = [item for item in active if item[1] >= cue[0] - slack and item[2]]
        yield cue, [item for item in active if item[0] <= cue[1] + slack]


def _left_out(cues, other):
    """How much text of ``cues`` is missing from ``other`` around the same
    time. Each cue uses up the words it finds, so a repeated line counts once
    each time. A cue whose place holds other, unused words was reworded."""
    rest, missing, changed = [[start, end, words.copy()] for start, end, words, _ in other], [], []
    # Cues that did not change first, so a lost one can't borrow their words.
    for cue, near in _nearby(cues, rest, EDIT_SECONDS):
        same = min((item for item in near if item[2] == cue[2]), key=lambda item: abs(item[0] - cue[0]), default=None)
        if same:
            same[2] = Counter()
        else:
            changed.append(cue)
    for cue, near in _nearby(changed, rest, EDIT_SECONDS):
        start, _end, words, size = cue
        found, wanted, used = 0, words.copy(), []
        for item in sorted(near, key=lambda item: abs(item[0] - start)):
            shared = wanted & item[2]
            if shared:
                wanted -= shared
                for word, count in shared.items():  # "-=" would walk a merged cue's every word
                    item[2][word] -= count
                    if not item[2][word]:
                        del item[2][word]
                used.append((item, shared))
                found += shared.total()
            if not wanted:
                break
        if found * 2 < size:
            missing.append(cue)
            for item, shared in used:
                item[2].update(shared)
    lost = 0
    for (start, end, _words, size), near in _nearby(missing, rest, 0):
        covered = unused = 0.0
        for item in near:
            shared = min(end, item[1]) - max(start, item[0])
            covered += shared
            unused += item[2].total() * (shared / (item[1] - item[0]) if item[1] > item[0] else 1)
        if not near or covered * 2 < end - start or unused * 3 < size:
            lost += size
    return lost


def has_more_words(entries, other, duration):
    """``entries`` hold words for places where ``other`` has none, and more of
    them than the other way round. Compares cue by cue, by text and time:
    sound labels are not words, and a reworded or moved cue is not lost."""
    mine, theirs = _spoken(entries, duration), _spoken(other, duration)
    return _left_out(mine, theirs) > _left_out(theirs, mine)


def _clock(seconds):
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


def coverage_field(fact):
    """The public form of a coverage fact, with one plain sentence for people
    and agents, or None when there is nothing to report."""
    if not isinstance(fact, dict) or fact.get("state") not in LIMITED_STATES:
        return None
    values = [_seconds(fact.get(key)) for key in ("reach_seconds", "covered_seconds", "duration_seconds")]
    if None in values:
        return None
    reach, covered, duration = values
    shown = {"state": fact["state"], "reach_seconds": reach, "covered_seconds": covered,
             "duration_seconds": duration}
    at = f"{_clock(reach)} of {_clock(duration)}"
    gap = [_seconds(fact.get(key)) for key in ("gap_start", "gap_end")]
    if fact["state"] == "gap" and None not in gap:
        note = f"There are no captions from {_clock(gap[0])} to {_clock(gap[1])} of {_clock(duration)}."
    else:
        note = f"The captions stop at {at}."
    note += " Uoink can't tell whether words are missing."
    return dict(shown, note=note)


# The index keeps the fact in metadata_json. Storing or changing it alone must
# not look like a new save to the connected library, which signs the whole
# row: a republished source with unchanged words can win a tie against a
# longer copy on another computer. So the signature reads the text with that
# one member cut out, wherever a writer left it (a save puts it among the
# other facts, the index adds shelf names after it, SQLite's JSON functions
# pack the text), and every other byte stays as it is: exactly what the same
# writer stores when there is no fact. The scan and a light save again add it
# as the last member.
_FACT_KEY = "caption_coverage"
_FACT_TAIL = re.compile(r"\s*\}\s*\Z")
_JSON_SPACE = re.compile(r"[ \t\n\r]*").match
_JSON_VALUE = json.JSONDecoder().raw_decode


def _fact_member(fact):
    return '"caption_coverage": ' + json.dumps(fact, sort_keys=True)


def _fact_span(text):
    """(start of the key, end of the value) of the top-level caption_coverage
    member of JSON object text, or None."""
    at = _JSON_SPACE(text, 0).end()
    if text[at:at + 1] != "{":
        return None
    at = _JSON_SPACE(text, at + 1).end()
    while text[at:at + 1] == '"':
        start = at
        key, at = json.decoder.scanstring(text, at + 1)
        at = _JSON_SPACE(text, at).end()
        if text[at:at + 1] != ":":
            return None
        at = _JSON_VALUE(text, _JSON_SPACE(text, at + 1).end())[1]
        if key == _FACT_KEY:
            return start, at
        at = _JSON_SPACE(text, at).end()
        if text[at:at + 1] != ",":
            return None
        at = _JSON_SPACE(text, at + 1).end()
    return None


def without_coverage_fact(text):
    """metadata_json text as it was before the coverage fact was stored."""
    if not isinstance(text, str) or '"' + _FACT_KEY + '"' not in text:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict) or _FACT_KEY not in data:
        return text
    rest = {k: v for k, v in data.items() if k != _FACT_KEY}
    try:
        start, end = _fact_span(text)
        after = _JSON_SPACE(text, end).end()
        if text[after:after + 1] == ",":  # members follow: its separator goes with it
            original = text[:start] + text[_JSON_SPACE(text, after + 1).end():]
        else:  # the last member: the separator before it goes with it
            head = text[:start].rstrip(" \t\n\r")
            original = head[:-1 if head.endswith(",") else None] + text[end:]
        if json.loads(original) == rest:
            return original
    except (TypeError, ValueError):
        pass
    # Text that can't be cut cleanly (the key written twice): one stable form.
    return json.dumps(rest, ensure_ascii=False, separators=(",", ":"))


def with_coverage_fact(text, fact):
    """metadata_json text with the fact stored as its last member and every
    other byte left as without_coverage_fact reads it, or None for text that
    is not a JSON object."""
    base = without_coverage_fact(text if isinstance(text, str) and text.strip() else "{}")
    try:
        if not isinstance(json.loads(base), dict):
            return None
    except ValueError:
        return None
    tail = _FACT_TAIL.search(base)
    head = base[:tail.start()]
    sep = "" if head.rstrip().endswith("{") else ", "
    return head + sep + _fact_member(fact) + base[tail.start():]
