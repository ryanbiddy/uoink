-- Requests belong to a specific queue entry. Cancellation, retry and
-- clearing the queue cannot transfer them to a later save of the same URL.
CREATE TABLE IF NOT EXISTS pending_capture_shelves (
    request_order INTEGER PRIMARY KEY,
    pending_id INTEGER NOT NULL REFERENCES pending_yoinks(pending_id) ON DELETE CASCADE,
    shelf_key TEXT NOT NULL,
    shelf TEXT NOT NULL,
    UNIQUE (pending_id, shelf_key)
);
