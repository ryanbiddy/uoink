ALTER TABLE pending_yoinks ADD COLUMN source TEXT;
ALTER TABLE pending_yoinks ADD COLUMN lookup_key TEXT;
ALTER TABLE pending_yoinks ADD COLUMN shelf TEXT;
ALTER TABLE pending_yoinks ADD COLUMN detail TEXT;
ALTER TABLE pending_yoinks ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal';
ALTER TABLE pending_yoinks ADD COLUMN last_error_code TEXT;
ALTER TABLE pending_yoinks ADD COLUMN started_at TEXT;
ALTER TABLE pending_yoinks ADD COLUMN updated_at TEXT;
ALTER TABLE pending_yoinks ADD COLUMN result_json TEXT;
ALTER TABLE jobs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS pending_active_key ON pending_yoinks(lookup_key) WHERE status IN ('pending','running','publishing');
CREATE TABLE IF NOT EXISTS capture_queue_control (id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO capture_queue_control(id) VALUES (1);
UPDATE pending_yoinks SET updated_at=queued_at WHERE updated_at IS NULL;
CREATE TRIGGER IF NOT EXISTS pending_created AFTER INSERT ON pending_yoinks BEGIN
    UPDATE pending_yoinks SET updated_at=NEW.queued_at WHERE pending_id=NEW.pending_id;
END;
CREATE TRIGGER IF NOT EXISTS pending_transition AFTER UPDATE OF status ON pending_yoinks BEGIN
    UPDATE pending_yoinks SET updated_at=strftime('%Y-%m-%dT%H:%M:%S','now','localtime'),
        started_at=CASE WHEN NEW.status='running' THEN strftime('%Y-%m-%dT%H:%M:%S','now','localtime') ELSE started_at END
    WHERE pending_id=NEW.pending_id;
END;
