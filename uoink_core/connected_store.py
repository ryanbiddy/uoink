"""Two-device library. Only explicitly selected source fields cross the wire.

Each author keeps the last operation for each field. A sequence number is
never reused, even after index.db goes back to a backup: numbers follow the
clock, so they pass every number the peer already holds. 3.21.0 counted from
1 and can read these numbers. 'observed' records the opposite author's high water mark at
edit time. This lets a removal cover only adds already seen, and makes a
concurrent change independent of clocks and the order of delivery.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time

import library_lookup
import library_pack
import shelf_router
from library_resources import LibraryReader
from uoink_core import storage
from uoink_core.connected_text import (
    LinkError, MAX_DOCUMENT, device_id, document, encode, media_chunk, media_files,
    require, signature, valid_id, validate_document,
)

_MAX_SEQ = 2**53 - 1
_COUNTED = 2**40  # Milliseconds passed this in 2004. Lower numbers came from 3.21.0.
_MAX_FLOOR = 2**52  # A peer's number can't use up the ones this computer needs.
_MAX_BATCH = 9 * 1024**2


def _number(v):
    return type(v) is int and 0 <= v < _MAX_SEQ


def _shelf(name):
    key = shelf_router.clean_shelf_name(name)
    require(key, f"Use {shelf_router.SHELF_NAME_RULE}.")
    return "shelf:" + shelf_router.shelf_key(key)


def _check(field, value):
    require(isinstance(field, str) and len(field) <= 240)
    if field == "source":
        if value is not None:
            validate_document(value)
    elif field == "hidden":
        require(type(value) is bool)
    elif field.startswith("shelf:"):
        require(_shelf(value or field[6:]) == field and (value is None or value == shelf_router.clean_shelf_name(value)))
    elif re.fullmatch(r"pin:(?:0|[1-9][0-9]{0,7})", field):
        require(value is None or isinstance(value, str) and len(value) <= 4000)
    elif re.fullmatch(r"note:[a-f0-9]{32}", field):
        require(value is None or isinstance(value, str) and 0 < len(value.strip()) <= len(value) <= 16000)
    else:
        raise LinkError()


def _maxseq(db, actor=None, other_than=None):
    if actor is not None:
        row = db.execute("SELECT max(seq) FROM connected_events WHERE actor=?", (actor,)).fetchone()
    else:
        row = db.execute("SELECT max(seq) FROM connected_events WHERE actor<>?", (other_than,)).fetchone()
    return row[0] or 0


def _now():
    return min(int(time.time() * 1000), _MAX_FLOOR)


def _write(db, actor, item_id, field, value, floor=0):
    _check(field, value)
    seq = max(_maxseq(db, actor), floor, _now()) + 1
    db.execute("INSERT OR REPLACE INTO connected_events VALUES(?,?,?,?,?,?)",
               (actor, seq, item_id, field, _maxseq(db, other_than=actor), encode(value)))


def _quality(doc):
    if not doc:
        return -1
    if not doc["body"] and not doc["cues"]:
        return 0
    return {"complete": 3, "unknown": 2, "partial": 1, "empty": 0}[doc["completeness"]]


def _choose(field, rows):
    # Same-ID captures can differ in detail. Prefer a usable full source,
    # then causal order. A newer edit can legitimately be shorter.
    if field == "source":
        best = max(_quality(r["value"]) for r in rows)
        rows = [r for r in rows if _quality(r["value"]) == best]
    if len(rows) == 1:
        return rows[0]
    first, second = rows
    if first["observed"] >= second["seq"]:
        return first
    if second["observed"] >= first["seq"]:
        return second
    # Hiding wins a concurrent restore. A new pin or shelf wins a remove.
    return max(rows, key=lambda r: (r["value"] is not None and r["value"] is not False, r["actor"]))


def _resolve(db, item_id):
    by_field = {}
    for record in db.execute("SELECT * FROM connected_events WHERE item_id=?", (item_id,)):
        r = dict(record)
        r["value"] = json.loads(r["value"])
        by_field.setdefault(r["field"], []).append(r)
    if "source" not in by_field:
        return None
    winners = {key: _choose(key, events) for key, events in by_field.items()}
    source = winners["source"]
    if not source["value"]:
        return None
    result = dict(source["value"], item_id=item_id, device=source["actor"], shelves=[],
                  hidden=winners.get("hidden", {}).get("value", False), notes=[], pins=[], media=[])
    for event in sorted(by_field["source"], key=lambda e: e["actor"]):
        if event["value"]:
            result["media"].extend(dict(m, device=event["actor"]) for m in event["value"]["media"])
    for field, event in sorted(winners.items()):
        value = event["value"]
        if value is None:
            continue
        if field.startswith("shelf:"):
            result["shelves"].append(value)
        elif field.startswith("pin:"):
            result["pins"].append({"seconds": int(field[4:]), "note": value})
        elif field.startswith("note:"):
            result["notes"].append({"id": field[5:], "text": value})
    result["pins"].sort(key=lambda p: p["seconds"])
    return result


def _project(db, item_id):
    item = _resolve(db, item_id)
    if item is None:
        db.execute("DELETE FROM connected_items WHERE item_id=?", (item_id,))
        return
    summary = {k: v for k, v in item.items() if k not in {"body", "cues", "comments", "media", "notes", "pins"}}
    words = [item["title"], item["channel"], item["body"], *item["shelves"]]
    for k in ("cues", "notes", "comments"):
        words.extend(entry["text"] for entry in item[k])
    words.extend(pin["note"] for pin in item["pins"])
    summary.update(cue_count=len(item["cues"]), comment_count=len(item["comments"]),
                   note_count=len(item["notes"]), media_count=len(item["media"]))
    db.execute("INSERT OR REPLACE INTO connected_items VALUES(?,?,?,?,?,?)",
               (item_id, item["hidden"], item["saved"], shelf_router.lookup_key(item["url"] or ""),
                encode(summary), "\n".join(words).casefold()))


class Catalog:
    def __init__(self, idx, root, roots, device):
        require(device_id(device))
        self.idx, self.root, self.roots, self.device = idx, root, roots, device
        self.reader = LibraryReader(None, data_root=root)
        self._scan = threading.Lock()
        self._floor = 0  # The highest number of ours that the peer is known to hold.
        self._resend = False
        self._restore_sources = False

    def cursor(self, actor):
        with self.idx._lock:
            return _maxseq(self.idx._conn, actor)

    def changes(self, cursor, limit=64):
        require(_number(cursor) and 1 <= limit <= 128)
        changes, used = [], 0
        with self.idx._lock:
            for r in self.idx._conn.execute(
                    "SELECT seq, observed, item_id, field, value FROM connected_events "
                    "WHERE actor=? AND seq>? ORDER BY seq LIMIT ?", (self.device, cursor, limit)):
                event = dict(r)
                size = len(event["value"].encode()) + 1024
                if changes and used + size > _MAX_BATCH:
                    break
                used += size
                event["value"] = json.loads(event["value"])
                changes.append(event)
            if not changes and _maxseq(self.idx._conn, self.device) < cursor < _MAX_FLOOR:
                # The peer holds later changes than this index, which must be a
                # restored backup. Edits made since then can sit below the
                # cursor if they were counted, or stamped by a clock that is behind.
                self._floor = max(self._floor, cursor)
                self._restore_sources = True
                self._resend = self._resend or cursor < _COUNTED or cursor >= _now()
        return changes

    def resend(self):
        """Give this computer's changes new numbers after a restore, so the peer reads them.

        Call after applying everything the peer has. A change the peer already
        answered keeps its number, or a removed shelf or pin would come back.
        """
        if not self._resend:
            return
        with self.idx.write_transaction() as db:
            seq = max(_maxseq(db, self.device), self._floor, _now())
            for row in db.execute(
                    "SELECT seq FROM connected_events mine WHERE actor=? AND NOT EXISTS ("
                    "SELECT 1 FROM connected_events peer WHERE peer.item_id=mine.item_id AND peer.field=mine.field "
                    "AND peer.actor<>mine.actor AND peer.observed>=mine.seq) ORDER BY seq", (self.device,)).fetchall():
                seq += 1
                db.execute("UPDATE connected_events SET seq=? WHERE actor=? AND seq=?", (seq, self.device, row[0]))
        self._resend = False

    def apply(self, sender, changes, *, restored=False):
        """Validate the entire page before advancing the durable cursor.

        The peer can only have observed numbers this index issued. Pass restored
        when the index went back to a backup and no longer has all of them.
        """
        require(device_id(sender) and sender != self.device)
        require(isinstance(changes, list) and len(changes) <= 128)
        if not changes:
            return
        seen = 0
        for ev in changes:
            require(isinstance(ev, dict) and set(ev) == {"seq", "observed", "item_id", "field", "value"})
            require(_number(ev["seq"]) and seen < ev["seq"] and _number(ev["observed"]) and valid_id(ev["item_id"]))
            seen = ev["seq"]
            _check(ev["field"], ev["value"])
        require(len(encode(changes).encode()) <= _MAX_BATCH + 65536)
        with self.idx.write_transaction() as db:
            require(not db.execute("SELECT 1 FROM connected_events WHERE actor NOT IN (?,?) LIMIT 1",
                                   (sender, self.device)).fetchone(), "Disconnect the previous computer first.")
            known = _maxseq(db, sender)
            local = _maxseq(db, self.device)
            changed, floor = set(), self._floor
            for ev in changes:
                if ev["seq"] <= known:
                    continue
                require(ev["observed"] <= local or restored and ev["observed"] < _MAX_FLOOR,
                        "The other computer needs to pair again.", "sync_reset")
                floor = max(floor, ev["observed"])
                item = ev["item_id"]
                db.execute("INSERT OR REPLACE INTO connected_events VALUES(?,?,?,?,?,?)",
                           (sender, ev["seq"], item, ev["field"], ev["observed"], encode(ev["value"])))
                changed.add(item)
            for item in changed:
                _project(db, item)
        self._floor = floor
        if restored:
            self._restore_sources = True

    @staticmethod
    def leftovers(idx):
        with idx._lock:
            return any(idx._conn.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone() for table in
                       ("connected_events", "connected_edits", "connected_scans", "connected_items"))

    @staticmethod
    def clear_leftovers(idx, root):
        """Rows without a pairing file. Their device key is unknown, so archive every
        version of each field the owner edited, with its author, before removing them."""
        name = None
        with idx.write_transaction() as db:
            rows = db.execute("SELECT e.actor,e.item_id,e.field,e.value FROM connected_events e "
                              "JOIN connected_edits USING(item_id,field) WHERE field<>'source' "
                              "ORDER BY e.actor,e.seq").fetchall()
            if rows:
                name = "my-edits-recovered-" + secrets.token_hex(8) + ".jsonl"
                with storage.atomic_output(root / "connected" / name, root=root, encoding="utf-8",
                                           mode=0o600) as stream:
                    for actor, key, field, value in rows:
                        stream.write(encode({"device": actor, "item_id": key, "field": field,
                                             "value": json.loads(value)}) + "\n")
            for table in ("connected_events", "connected_edits", "connected_scans", "connected_items"):
                db.execute("DELETE FROM " + table)
        return name

    def forget(self):
        """Archive this owner's edits before removing replicas. Fail closed on write errors."""
        name = "my-edits-" + self.device + ".jsonl"
        path = self.root / "connected" / name
        with self._scan, self.idx.write_transaction() as db:
            if not db.execute("SELECT 1 FROM connected_edits LIMIT 1").fetchone():
                # A retried disconnect reports the archive the interrupted one wrote.
                name = name if path.is_file() else None
            else:
                with storage.atomic_output(path, root=self.root, encoding="utf-8", mode=0o600) as stream:
                    for key, field, value in db.execute(
                            "SELECT e.item_id,e.field,e.value FROM connected_events e "
                            "JOIN connected_edits USING(item_id,field) "
                            "WHERE actor=? AND field<>'source' ORDER BY e.seq", (self.device,)):
                        stream.write(encode({"item_id": key, "field": field, "value": json.loads(value)}) + "\n")
            db.execute("DELETE FROM connected_events")
            db.execute("DELETE FROM connected_edits")
            db.execute("DELETE FROM connected_scans")
            db.execute("DELETE FROM connected_items")
        return name

    def read(self, key):
        require(valid_id(key))
        with self.idx._lock:
            result = _resolve(self.idx._conn, key)
        require(result and not result["hidden"], "That save is unavailable.", "item_missing")
        return result

    def media(self, key, media_key, offset):
        item = self.read(key)
        require(any(m["device"] == self.device and m["key"] == media_key for m in item["media"]))
        row = self.idx.get_yoink(key)
        require(row and not row.get("deleted_at"), "Media is unavailable.", "media_unavailable")
        return media_chunk(row, self.roots, media_key, offset)

    def search(self, query="", *, shelf=None, url=None, hidden=False, limit=40, offset=0):
        require(isinstance(query, str) and len(query) <= 300)
        require(shelf is None or isinstance(shelf, str) and len(shelf) <= 64)
        require(type(hidden) is bool and type(limit) is int and 1 <= limit <= 100 and _number(offset))
        clauses, params = ["hidden=?"], [hidden]
        if url is not None:
            require(isinstance(url, str) and 0 < len(url) <= 4096 and shelf_router.lookup_key(url))
            clauses.append("url_key=?")
            params.append(shelf_router.lookup_key(url))
        terms = list(dict.fromkeys(query.casefold().split()))
        require(len(terms) <= 20, "Use at most 20 search words.")
        for term in terms:
            clauses.append("instr(words,?)>0")
            params.append(term)
        match = " AND ".join(clauses)
        total, rows = 0, []
        with self.idx._lock:
            for r in self.idx._conn.execute(
                    "SELECT summary FROM connected_items WHERE " + match + " ORDER BY saved DESC, item_id", params):
                summary = json.loads(r[0])
                if shelf and not any(shelf_router.shelf_key(s) == shelf_router.shelf_key(shelf)
                                     for s in summary["shelves"]):
                    continue
                if offset <= total < offset + limit:
                    if terms and len(rows) < 20:
                        # Bound extra decoding to one page of visible matches.
                        doc = _resolve(self.idx._conn, summary["item_id"])
                        if doc:
                            match_row = next((c for c in doc["cues"] if
                                              all(t in c["text"].casefold() for t in terms)), None)
                            if match_row:
                                summary["passage"] = {"text": match_row["text"][:400], "start": match_row["start"]}
                    rows.append(summary)
                total += 1
        return {"items": rows, "total": total, "offset": offset, "has_more": offset + len(rows) < total}

    def edit(self, key, operation, value):
        require(valid_id(key))
        if operation in ("add_shelf", "remove_shelf"):
            field = _shelf(value)
            value = shelf_router.clean_shelf_name(value) if operation == "add_shelf" else None
        elif operation in ("pin", "unpin"):
            require(type(value) is int)
            field, value = "pin:" + str(value), "" if operation == "pin" else None
        elif operation == "note":
            require(isinstance(value, str))
            field = "note:" + secrets.token_hex(16)
        elif operation in ("change_note", "remove_note"):
            require(isinstance(value, dict) and device_id(value.get("id")))
            field = "note:" + value["id"]
            value = value.get("text") if operation == "change_note" else None
            require(operation == "remove_note" or isinstance(value, str))
        elif operation in ("hide", "restore"):
            require(value is True)
            field, value = "hidden", operation == "hide"
        else:
            raise LinkError()
        with self.idx.write_transaction() as db:
            item = _resolve(db, key)
            require(item and (operation == "restore" or not item["hidden"]), "That save is unavailable.", "item_missing")
            if operation in ("change_note", "remove_note"):
                require(any(n["id"] == field[5:] for n in item["notes"]))
            _write(db, self.device, key, field, value, self._floor)
            db.execute("INSERT OR IGNORE INTO connected_edits VALUES(?,?)", (key, field))
            _project(db, key)
        return {"item_id": key, "updated": True}

    def refresh(self, cancel=None):
        """Collect changed text on the background worker, never in a capture transaction."""
        with self._scan:
            with self.idx._lock:
                db = self.idx._conn
                restoring, self._restore_sources = self._restore_sources, False
                items = {r["video_id"]: dict(r) for r in db.execute("SELECT * FROM yoinks WHERE deleted_at IS NULL")}
                previous = {r["item_id"]: dict(r) for r in db.execute("SELECT * FROM connected_scans")}
                pins = {}
                for r in db.execute("SELECT video_id,seconds,note FROM item_moments"):
                    pins.setdefault(r[0], {})[str(r[1])] = (r[2] or "")[:4000]
            indexed, skipped = 0, []
            for key, row in items.items():
                if cancel and cancel.is_set():
                    return {"indexed": indexed, "skipped": skipped, "cancelled": True}
                if not valid_id(key):
                    skipped.append("invalid_id")
                    continue
                old = previous.get(key) or {}
                try:
                    media = [m for _, _, m in media_files(row, self.roots).values()]
                    sig = hashlib.sha256(encode([signature(row, self.roots), media]).encode()).hexdigest()
                    # A scan can precede restore detection. Revisit suppressed
                    # rewrites on recovery, leaving untouched sources alone.
                    if not restoring and old.get("signature") == "quiet:" + sig:
                        sig = old["signature"]
                    new_pins = pins.get(key, {})
                    if sig == old.get("signature") and not old.get("removed") and old["pins"] == encode(new_pins):
                        continue
                    data = document(row, self.roots, self.reader, media)
                    shelves = {_shelf(name): name for name in shelf_router.capture_shelves(
                        row.get("topic"), row.get("metadata_json")) if shelf_router.clean_shelf_name(name)}
                except PermissionError:
                    # A locked folder is not evidence that a save was deleted.
                    skipped.append(key)
                    continue
                except LinkError:
                    # Too large or otherwise unrepresentable. Keep the last good copy.
                    skipped.append(key)
                    continue
                except (library_pack.PackError, OSError, ValueError, TypeError, KeyError, RecursionError):
                    # In particular, an unavailable or held transcript must not
                    # expose the previous successful transfer after a review.
                    skipped.append(key)
                    if old and not old.get("removed"):
                        self._remove(key)
                    continue
                try:
                    indexed += self._store(key, row, old, sig, data, shelves, new_pins, restoring)
                except LinkError:
                    skipped.append(key)  # One bad field never stops the other saves.
            for key in previous.keys() - items.keys():
                if not previous[key]["removed"]:
                    self._remove(key)
            return {"indexed": indexed, "skipped": skipped}

    def _store(self, key, row, old, sig, data, shelves, new_pins, restoring):
        with self.idx.write_transaction() as db:
            current = db.execute("SELECT * FROM yoinks WHERE video_id=?", (key,)).fetchone()
            if not current or row != dict(current):
                return False  # Changed under us. Try again on the next pass.
            def update(field, value):
                _write(db, self.device, key, field, value, self._floor)
            if sig != old.get("signature") or old.get("removed"):
                # A shelf edit or publication retry can rewrite files without
                # changing the shared document. Don't outvote a peer's edit.
                same = not restoring and db.execute(
                    "SELECT 1 FROM connected_events WHERE actor=? AND item_id=? AND field='source' AND value=?",
                    (self.device, key, encode(data))).fetchone()
                if same:
                    sig = "quiet:" + sig
                else:
                    update("source", data)
            old_shelves, old_pins = json.loads(old.get("shelves", "{}")), json.loads(old.get("pins", "{}"))
            for k in sorted(old_shelves.keys() | shelves.keys()):
                if shelves.get(k) != old_shelves.get(k):
                    update(k, shelves.get(k))
            for k in sorted(old_pins.keys() | new_pins.keys()):
                if new_pins.get(k) != old_pins.get(k):
                    update("pin:" + k, new_pins.get(k))
            db.execute("INSERT OR REPLACE INTO connected_scans VALUES(?,?,?,?,0)",
                       (key, sig, encode(shelves), encode(new_pins)))
            _project(db, key)
        return True

    def _remove(self, key):
        with self.idx.write_transaction() as db:
            # Only the explicit Hide action may hide the peer's own capture.
            _write(db, self.device, key, "source", None, self._floor)
            db.execute("UPDATE connected_scans SET removed=1 WHERE item_id=?", (key,))
            _project(db, key)
