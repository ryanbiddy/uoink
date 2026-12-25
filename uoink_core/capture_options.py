"""Per-save video policy, including the durable representation used by retries."""
from dataclasses import dataclass
import math
from pathlib import Path
import re
import subprocess
import tempfile


def short_watch_url(url):
    """Return the library URL for a cleaned YouTube Shorts request."""
    short = re.fullmatch(r"https://www\.youtube\.com/shorts/([A-Za-z0-9_-]{6,})", url)
    return "https://www.youtube.com/watch?v=" + short[1] if short else None


def capture_url(source, canonical):
    """Keep one watch URL for identity, but deliver Shorts as Shorts to the saver."""
    if source == "short_video":
        video = re.fullmatch(r"https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{6,})", canonical)
        if video:
            return "https://www.youtube.com/shorts/" + video[1]
    return canonical


def capture_aliases(url):
    """Only the two clean YouTube spellings refer to the same capture and job."""
    return url, short_watch_url(url) or capture_url("short_video", url)


def single_job_source(url):
    """Compare jobs by video. Only strip the pin generated for a failed retry."""
    if not isinstance(url, str):
        return url
    timed = re.fullmatch(
        r"(https://www\.youtube\.com/(?:shorts/[A-Za-z0-9_-]{6,}\?|watch\?v=[A-Za-z0-9_-]{6,}&))"
        r"t=([0-9]{1,10})s", url)
    if timed and int(timed[2]) <= 2147483647:
        url = timed[1][:-1]
    return short_watch_url(url) or url


class PolicyConflict(ValueError):
    def __init__(self):
        super().__init__("This video already has a save with different options. Let it finish or cancel it first.")

    def reply(self):
        return {"ok": False, "code": "capture_policy_conflict", "error": str(self)}


@dataclass(frozen=True)
class CaptureOptions:
    detail: str = "full"
    original_language: bool = False
    highlights: bool = False

    def __post_init__(self):
        if self.detail not in ("light", "full", "captions"):
            raise ValueError("Choose full, light or captions for detail.")
        if type(self.highlights) is not bool or type(self.original_language) is not bool:
            raise ValueError("Use true or false for original_language and highlights.")
        if self.highlights and self.detail != "full":
            raise ValueError("Highlights need a full video save.")

    @property
    def special(self):
        return self.detail == "captions" or self.original_language or self.highlights

    def validate(self, *, youtube, long_video_mode="full"):
        if self.special and not youtube:
            raise ValueError("Captions only, original language and highlights require a YouTube video.")
        if (self.special or self.detail == "light") and long_video_mode != "full":
            raise ValueError("These save options cannot be combined with another long video mode.")

    def fields(self):
        return dict(detail=self.detail, original_language=self.original_language, highlights=self.highlights)

    @property
    def mode(self):
        # The queue and Activity both persist long_video_mode. Keep legacy
        # modes intact and encode only the finite set of new combinations.
        if not self.special:
            return "agent_light" if self.detail == "light" else "full"
        return "save_" + self.detail + ("_original" if self.original_language else "") + (
            "_highlights" if self.highlights else "")

    @classmethod
    def from_mode(cls, mode, detail=None):
        if isinstance(mode, str) and mode.startswith("save_"):
            parts = mode.split("_")
            options = cls(parts[1], "original" in parts, "highlights" in parts)
            if options.mode != mode or (detail and detail != options.detail):
                raise ValueError("Invalid saved video options.")
            return options
        return cls(detail or ("light" if mode == "agent_light" else "full"))

    @classmethod
    def from_body(cls, body, *, agent_light=False):
        mode = body.get("long_video_mode")
        if isinstance(mode, str) and mode.strip().lower().startswith("save_"):
            stored = cls.from_mode(mode.strip().lower())
            if any(k in body and (type(body[k]) is not type(v) or body[k] != v)
                   for k, v in stored.fields().items()):
                raise ValueError("The retry options do not match this save.")
            return stored
        default = "light" if agent_light and body.get("highlights") is not True else "full"
        return cls(body.get("detail", default),
                   body.get("original_language", False), body.get("highlights", False))

    def check_join(self, row):
        other = self.from_mode(row["long_video_mode"], row["detail"])
        if (self.special or other.special) and self != other:
            raise PolicyConflict()


def matching_sidecar(root, row, options):
    """Check saved evidence, independently of how the request reached the queue."""
    from shelf_router import lookup_key
    from uoink_core.storage import checked_path, read_checked_json

    if not row or row.get("deleted_at") or not row.get("sidecar_path") or not row.get("corpus_path"):
        return None
    try:
        path = checked_path(root, Path(row["sidecar_path"]))
        corpus = checked_path(root, Path(row["corpus_path"]))
        side = read_checked_json(root, path)
        if (not isinstance(side, dict) or side.get("video_id") != row["video_id"]
                or lookup_key(side.get("url")) != "yt:" + row["video_id"]
                or path.parent != corpus.parent or not corpus.is_file() or not corpus.stat().st_size
                or side.get("original_language", False) is not options.original_language):
            return None
        # A captions request limits acquisition. A richer capture can
        # already contain the requested words without another download.
        if options.detail == "full" and side.get("detail") != "full":
            return None
        if options.detail == "light" and side.get("detail") not in ("light", "full"):
            return None
        if options.detail == "captions" or options.original_language:
            words = side.get("transcript")
            if (side.get("pending_transcript_review") or side.get("held_transcript_lines")
                    or not isinstance(words, list) or not any(
                        isinstance(c, dict) and isinstance(c.get("text"), str) and c["text"].strip()
                        for c in words)
                    or any(side.get(k) for k in ("translated", "is_translated", "dubbed", "is_dubbed", "tlang"))):
                return None
            if options.original_language:
                stored = CaptureOptions.from_mode(side.get("requested_long_video_mode"), side.get("detail"))
                if not stored.original_language:
                    return None
            if side.get("transcript_source") == "captions":
                if side.get("caption_kind") not in ("captions", "auto_captions"):
                    return None
                language = side.get("caption_language")
                if options.original_language or language is not None:
                    from yt_extract import _LANG, _NON_ORIGINAL
                    if (not isinstance(language, str) or not _LANG.fullmatch(language.removesuffix("-orig"))
                            or _NON_ORIGINAL.search(language)):
                        return None
            elif (options.detail == "captions" or side.get("transcript_source") != "asr"
                  or not isinstance(side.get("asr_fallback"), dict)
                  or side["asr_fallback"].get("status") != "completed" or side.get("caption_language")):
                return None
        if options.highlights:
            sheet = checked_path(root, corpus.parent / "highlights.jpg")
            if (side.get("highlights") is not True or side.get("contact_sheet") != sheet.name
                    or not side.get("highlight_frames") or not sheet.is_file() or not sheet.stat().st_size):
                return None
        return side
    except (OSError, TypeError, ValueError):
        return None


def highlight_frames(metadata, duration):
    """Up to twelve distinct seeks. Reserve space for replays before chapters."""
    def number(value):
        return type(value) in (int, float) and 0 <= value < 1e12 and math.isfinite(value)

    frames = [{"seconds": 0, "reason": "opening"}]
    if not number(duration) or duration <= 0:
        return frames

    def add(t, reason):
        if number(t) and t < duration and all(abs(t - f["seconds"]) >= 2 for f in frames):
            frames.append({"seconds": t, "reason": reason})

    from youtube_metadata import replay_fields
    for peak in replay_fields(metadata).get("replay_peaks", ()):
        add(peak["start_seconds"], "replay")
    chapters = metadata.get("chapters")
    if isinstance(chapters, list):
        starts = sorted({c["start_time"] for c in chapters if isinstance(c, dict)
                         and number(c.get("start_time")) and c["start_time"] < duration
                         and all(abs(c["start_time"] - f["seconds"]) >= 2 for f in frames)})
        slots = 12 - len(frames)
        if len(starts) > slots:
            starts = [starts[round(i * (len(starts) - 1) / (slots - 1))] for i in range(slots)]
        for t in starts:
            add(t, "chapter")
    return sorted(frames, key=lambda f: f["seconds"])


def make_sheet(media, frames, *, run, ffmpeg, cancel_event, check_cancel):
    """Seek in the local capture before cleanup. Never open a second source."""
    from PIL import Image, ImageDraw, ImageOps
    from _platform import MEDIA_FILES_ONLY
    tiles = []
    with tempfile.TemporaryDirectory(dir=media.parent, prefix=".frames-") as tmp:
        for i, row in enumerate(frames):
            check_cancel(cancel_event)
            frame = Path(tmp) / f"{i}.jpg"
            try:
                run([ffmpeg, "-nostdin", "-loglevel", "error", "-ss", str(row["seconds"]),
                     *MEDIA_FILES_ONLY, "-i", str(media), "-map", "0:v:0", "-frames:v", "1", "-vf",
                     "scale=320:180:force_original_aspect_ratio=decrease", "-q:v", "2", str(frame)],
                    cancel_event=cancel_event, check=True, timeout=20,
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                with Image.open(frame) as image:
                    tiles.append((row, ImageOps.pad(image.convert("RGB"), (320, 180))))
            except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                # Near the end of a video even a successful seek can yield no JPEG.
                continue
        check_cancel(cancel_event)
        if not tiles:
            raise OSError("No readable highlight frames.")
        cols = min(3, len(tiles))
        sheet = Image.new("RGB", (cols * 320, ((len(tiles) + cols - 1) // cols) * 204), "#151719")
        draw = ImageDraw.Draw(sheet)
        for i, (row, tile) in enumerate(tiles):
            x, y = i % cols * 320, i // cols * 204
            sheet.paste(tile, (x, y))
            minutes, seconds = divmod(int(row["seconds"]), 60)
            stamp = f"{minutes // 60:02}:{minutes % 60:02}:{seconds:02}"
            draw.text((x + 8, y + 185), f"{stamp}   {row['reason']}", fill="white")
        check_cancel(cancel_event)
        target = media.parent / "highlights.jpg"
        draft = Path(tmp) / target.name
        sheet.save(draft, quality=85)
        draft.replace(target)
        return target.name, [row for row, _ in tiles]
