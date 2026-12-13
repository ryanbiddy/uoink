"""Optional YouTube Data API statistics and replay ranges from an existing heatmap."""
import http.client
import json
import math
import os
import re
from urllib.parse import urlencode

BATCH_SIZE = 50
_MAX_BODY = 1024 * 1024
_PARTS = {"videos": ("snippet,statistics,contentDetails",
                     "items(id,snippet(title,channelId,channelTitle,publishedAt),statistics/viewCount,contentDetails/duration)"),
          "channels": ("statistics", "items(id,statistics(hiddenSubscriberCount,subscriberCount))")}
_MESSAGES = {
    "invalid_api_key": "Google refused the YouTube Data API key. Check the key and its restrictions.",
    "api_quota": "The YouTube Data API quota or rate limit was reached.",
    "network": "The YouTube Data API could not be reached or returned a server error.",
    "invalid_response": "The YouTube Data API returned an unreadable response.",
    "api_error": "The YouTube Data API refused the request.",
}


class MetadataError(Exception):
    def __init__(self, code):
        super().__init__(_MESSAGES[code])
        self.code = code

    def facts(self):
        return {"metadata_source": "youtube_data_api", "code": self.code, "error": str(self),
                "retryable": self.code in {"network", "api_quota"}}


def configured_client():
    key = os.environ.get("UOINK_YOUTUBE_API_KEY", "").strip()
    return DataAPI(key) if key else None


def _error_code(status, payload):
    error = payload.get("error") if isinstance(payload, dict) else None
    reasons = set()
    if isinstance(error, dict):
        for field in ("errors", "details"):
            entries = error.get(field)
            if isinstance(entries, list):
                reasons.update(e["reason"] for e in entries if isinstance(e, dict)
                               and isinstance(e.get("reason"), str))
    if reasons & {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded",
                  "userRateLimitExceeded", "RESOURCE_EXHAUSTED"} or status == 429:
        return "api_quota"
    if status == 401 or reasons & {"keyInvalid", "accessNotConfigured", "ipRefererBlocked",
                                   "API_KEY_INVALID", "API_KEY_SERVICE_BLOCKED",
                                   "API_KEY_HTTP_REFERRER_BLOCKED", "API_KEY_IP_ADDRESS_BLOCKED"}:
        return "invalid_api_key"
    return "network" if status >= 500 else "api_error"


def _count(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        count = int(value)
        return count if count < 2**64 else None
    return None


def _duration(value):
    match = isinstance(value, str) and re.fullmatch(
        r"P(?:(\d{1,7})D)?(?:T(?:(\d{1,7})H)?(?:(\d{1,7})M)?(?:(\d{1,7})S)?)?", value)
    if match and any(match.groups()):
        return sum(int(n or 0) * scale for n, scale in zip(match.groups(), (86400, 3600, 60, 1)))
    return None


class DataAPI:
    """One client per operation. Only the public subscriber counts are cached."""
    def __init__(self, key):
        self._key = key
        self._channels = {}
        self.requests = 0
        self.video_lookups = 0
        self.failure = None

    def _items(self, resource, ids):
        if not re.fullmatch(r"[!-~]{1,256}", self._key):
            raise MetadataError("invalid_api_key")
        part, fields = _PARTS[resource]
        params = {"id": ",".join(ids), "part": part, "fields": fields}
        if resource == "channels":
            params["maxResults"] = BATCH_SIZE
        path = "/youtube/v3/" + resource + "?" + urlencode(params)
        connection = http.client.HTTPSConnection("youtube.googleapis.com", timeout=12)
        connection.debuglevel = 0
        self.requests += 1
        if resource == "videos":
            self.video_lookups += len(ids)
        try:
            connection.request("GET", path, headers={"X-Goog-Api-Key": self._key, "Accept": "application/json"})
            response = connection.getresponse()
            status = response.status
            raw = response.read(_MAX_BODY + 1)
        except (OSError, http.client.HTTPException):
            raise MetadataError("network") from None
        finally:
            connection.close()
        payload = None
        if len(raw) <= _MAX_BODY:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                pass
        if status != 200:
            raise MetadataError(_error_code(status, payload))
        rows = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or len(rows) > len(ids):
            raise MetadataError("invalid_response")
        found = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("id") not in ids or row["id"] in found:
                raise MetadataError("invalid_response")
            if any(not isinstance(row.get(k, {}), dict) for k in ("snippet", "statistics", "contentDetails")):
                raise MetadataError("invalid_response")
            found[row["id"]] = row
        return found

    def _video_facts(self, row):
        from research import _published, _text
        snippet = row.get("snippet", {})

        def clean(field, cap):
            value = snippet.get(field)
            if not isinstance(value, str):
                return None
            return _text(value.replace(self._key, "[redacted]"), cap) or None

        channel = clean("channelTitle", 200)
        return {"metadata_source": "youtube_data_api", "alive": True, "title": clean("title", 500),
                "channel": channel, "author": channel, "published": _published(clean("publishedAt", 40)),
                "duration_seconds": _duration(row.get("contentDetails", {}).get("duration")),
                "views": _count(row.get("statistics", {}).get("viewCount")), "subscribers": None}

    def _load_channels(self, ids):
        missing = list(dict.fromkeys(cid for cid in ids if cid not in self._channels))
        if not missing:
            return
        found = self._items("channels", missing)
        for cid in missing:
            stats = found.get(cid, {}).get("statistics", {})
            count = _count(stats.get("subscriberCount")) if stats.get("hiddenSubscriberCount") is False else None
            if len(self._channels) >= 500:
                self._channels.pop(next(iter(self._channels)))
            self._channels[cid] = count

    def lookup(self, ids, *, cancelled=None):
        """Look up distinct IDs in input order, preserving video facts if a channel call fails."""
        ids = list(dict.fromkeys(ids))
        if len(ids) > 500 or not all(isinstance(i, str) and re.fullmatch(r"[a-zA-Z0-9_-]{11}", i) for i in ids):
            raise ValueError("Expected at most 500 YouTube video IDs.")
        result = {}
        for offset in range(0, len(ids), BATCH_SIZE):
            if cancelled and cancelled():
                break
            chunk = ids[offset:offset + BATCH_SIZE]
            if self.failure:
                result.update((i, self.failure.facts()) for i in chunk)
                continue
            try:
                videos = self._items("videos", chunk)
            except MetadataError as error:
                # Keep only the public diagnosis. A traceback can hold request headers.
                self.failure = MetadataError(error.code)
                result.update((i, error.facts()) for i in chunk)
                continue
            channels = {}
            for ident in chunk:
                if ident not in videos:
                    result[ident] = {"metadata_source": "youtube_data_api", "code": "unconfirmed",
                                     "error": "The YouTube Data API returned no video for this ID."}
                    continue
                row = videos[ident]
                result[ident] = self._video_facts(row)
                cid = row.get("snippet", {}).get("channelId")
                if isinstance(cid, str) and re.fullmatch(r"UC[a-zA-Z0-9_-]{22}", cid):
                    channels[ident] = cid
            if cancelled and cancelled():
                break
            try:
                self._load_channels(channels.values())
            except MetadataError as error:
                self.failure = MetadataError(error.code)
            for ident, cid in channels.items():
                if cid in self._channels:
                    result[ident]["subscribers"] = self._channels[cid]
                elif self.failure:
                    result[ident].update(self.failure.facts())
        return result


def replay_fields(metadata, *, stored=False):
    """Up to five strongest disjoint bins. Ties favor earlier, shorter ranges."""
    bins = metadata.get("replay_peaks" if stored else "heatmap")
    if not isinstance(bins, list) or not 1 <= len(bins) <= 4096:
        return {}
    keys = ("start_seconds", "end_seconds", "intensity") if stored else ("start_time", "end_time", "value")
    duration = metadata.get("duration_seconds" if stored else "duration")
    def finite(value):
        if type(value) is int:
            return value.bit_length() < 1024
        return type(value) is float and math.isfinite(value)

    if duration is not None and (not finite(duration) or duration <= 0):
        return {}
    valid = []
    for item in bins:
        if not isinstance(item, dict):
            continue
        start, end, value = (item.get(k) for k in keys)
        if (all(finite(n) for n in (start, end, value)) and 0 <= start < end and 0 < value <= 1
                and (duration is None or end <= duration)):
            valid.append((-value, start, end))
    peaks = []
    for negative, start, end in sorted(valid):
        if all(end <= p["start_seconds"] or start >= p["end_seconds"] for p in peaks):
            peaks.append({"start_seconds": start, "end_seconds": end, "intensity": -negative})
            if len(peaks) == 5:
                break
    return {"replay_peaks": peaks} if peaks else {}
