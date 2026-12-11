"""Read saved-link matches and shelf counts without opening a writable index."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3

import _platform
import shelf_router
import uoink_install_isolation as isolation

APP_DIR = Path(__file__).resolve().parent


def _lookup_rows(path, query, params):
    """Read a committed snapshot without creating WAL files on an idle library."""
    wal = path.with_name(path.name + "-wal")
    uri = path.resolve().as_uri() + "?mode=ro"
    shm = path.with_name(path.name + "-shm")
    journal = path.with_name(path.name + "-journal")

    def select(options):
        with closing(sqlite3.connect(uri + options, uri=True)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(query, params).fetchall()
    def version():
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino

    for attempt in range(2):
        if wal.exists() and shm.exists():
            return select("")
        if wal.exists() or journal.exists():
            continue  # A detached journal may hold changes missing from the main file.
        before = version()
        try:
            rows = select("&immutable=1")
        except sqlite3.DatabaseError:
            if attempt:
                raise
            continue
        if before == version() and not wal.exists() and not journal.exists():
            return rows
    if wal.exists() and shm.exists():
        return select("")
    raise sqlite3.OperationalError("Cannot read a stable library snapshot. Retry the lookup.")


def _json_object(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def sidecar_roots(data_root):
    binding = isolation.current_binding()
    if binding:
        return (binding.output_dir, data_root / "Podcasts")
    desktop = _platform.desktop_dir()
    roots = [data_root / "output", data_root / "Podcasts", desktop / "Uoink", desktop / "Yoink"]
    for configured in (os.getenv("UOINK_OUTPUT_DIR") or os.getenv("YOINK_OUTPUT_DIR"),
                       _json_object(data_root / "settings.json").get("output_dir")):
        if isinstance(configured, str) and configured:
            roots.append(Path(configured).expanduser())
    return roots


def _stored_links(record):
    return [record.get(k) for k in ("url", "source_url", "original_url", "webpage_url", "final_url", "fetched_url")
            if isinstance(record.get(k), str) and record[k]]


def _shelf_match_key(name):
    """Saves collapse repeated spaces in a shelf name, so the filter does too."""
    return shelf_router.shelf_key(" ".join(str(name or "").split()))


def _lookup_items(rows, wanted, shelf, data_root, sidecar_roots):
    from uoink_core.storage import read_checked_json
    matches = {key: [] for key in wanted if key}
    roots = None
    want_web = any(key.startswith("url:") for key in matches)
    for row in rows:
        if shelf is not None and _shelf_match_key(row["shelf"]) != _shelf_match_key(shelf):
            continue
        try:
            meta = json.loads(row["metadata_json"] or "{}")
        except (ValueError, TypeError):
            meta = {}
        meta = meta if isinstance(meta, dict) else {}
        links = _stored_links(meta)
        if (row["source_type"] in ("video", "short_video")
                and (row["platform"] == "youtube" or (not links and not row["platform"]))
                and re.fullmatch(r"[A-Za-z0-9_-]{11}", row["item_id"])):
            links.append(row["item_id"])
        keys = {shelf_router.lookup_key(link) for link in links}
        needs_sidecar = (not links or (row["source_type"] == "page" and not meta.get("final_url")
                                       and not meta.get("fetched_url")))
        if (want_web and needs_sidecar and row["source_type"] != "note" and row["sidecar_path"]
                and not any(key and not key.startswith("url:") for key in keys)):
            path = Path(row["sidecar_path"])
            if path.is_absolute() and path.suffix.lower() == ".json":
                if roots is None:
                    # A sidecar path is stored as the folder was configured, which
                    # can be a link to the resolved folder. Accept either spelling.
                    roots = list(dict.fromkeys(form for root in sidecar_roots(data_root)
                                               for form in (root.absolute(), root.resolve())))
                for root in roots:
                    if path.is_relative_to(root):
                        try:
                            sidecar = read_checked_json(root, path)
                            if isinstance(sidecar, dict):
                                keys.update(shelf_router.lookup_key(link) for link in _stored_links(sidecar))
                        except (ValueError, OSError):
                            pass
                        break
        for key in keys & matches.keys():
            matches[key].append({field: row[field] for field in ("item_id", "title", "shelf", "source_type", "saved_at")})
    return matches


def lookup_library(urls=None, *, shelf=None, data_root=None, db=None, resolve_sidecar_roots=sidecar_roots):
    """Look up links in input order, or count items per shelf when urls is None."""
    root = data_root or isolation.data_root(_platform.user_data_dir())
    topics = _platform.topics_source(APP_DIR, _platform.app_state_path(APP_DIR, root, "topics.json"))
    fallback = _json_object(topics).get("fallback") or shelf_router.FALLBACK
    select = "coalesce(nullif(trim(topic), ''), ?) AS shelf"
    if urls is None:
        query = f"SELECT {select}, count(*) AS count FROM yoinks WHERE deleted_at IS NULL GROUP BY 1 ORDER BY 2 DESC, 1"
    else:
        query = (f"SELECT {select}, video_id AS item_id, title, COALESCE(NULLIF(source_type, ''), 'video') AS source_type, "
                 "platform, yoinked_at AS saved_at, "
                 "metadata_json, sidecar_path FROM yoinks WHERE deleted_at IS NULL ORDER BY video_id")
    try:
        rows = (db.execute(query, (fallback,)).fetchall() if db is not None else
                _lookup_rows(root / "index.db", query, (fallback,)))
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "code": "library_unreadable", "error": f"Cannot read the library index: {exc}"}
    if urls is None:
        return {"ok": True, "total": sum(row["count"] for row in rows), "shelves": [dict(row) for row in rows]}
    keys = [shelf_router.lookup_key(url) for url in urls]
    matches = _lookup_items(rows, keys, shelf, root, resolve_sidecar_roots)
    results = []
    distinct = {item["item_id"]: item["shelf"] for items in matches.values() for item in items}
    for url, key in zip(urls, keys):
        items = matches.get(key, [])
        results.append({"url": url, "key": key, "saved": bool(items), "items": items,
                        **({} if key else {"note": "No lookup key for this link."})})
    saved = sum(r["saved"] for r in results)
    return {"ok": True, "results": results, "summary": {"checked": len(urls), "saved": saved,
            "missing": len(urls) - saved, "items": len(distinct), "by_shelf": dict(Counter(distinct.values()))}}
