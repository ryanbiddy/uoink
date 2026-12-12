-- Older helpers claim, recover and prune by the literal status. Keep their
-- status names for legacy videos only. IDs and retry order stay in one table.
ALTER TABLE pending_yoinks ADD COLUMN session_id TEXT;
ALTER TABLE pending_yoinks ADD COLUMN queue_status TEXT GENERATED ALWAYS AS
    (CASE WHEN status GLOB 'queue:*' THEN substr(status,7) ELSE status END) VIRTUAL;

DROP TRIGGER IF EXISTS pending_transition;
UPDATE pending_yoinks SET status='queue:' || status
WHERE source IS NOT NULL AND status NOT GLOB 'queue:*';

CREATE TRIGGER IF NOT EXISTS pending_source_insert AFTER INSERT ON pending_yoinks
WHEN NEW.source IS NOT NULL AND NEW.status NOT GLOB 'queue:*' BEGIN
    UPDATE pending_yoinks SET status='queue:' || NEW.status WHERE pending_id=NEW.pending_id;
END;
CREATE TRIGGER IF NOT EXISTS pending_source_update AFTER UPDATE OF status,source ON pending_yoinks
WHEN NEW.source IS NOT NULL AND NEW.status NOT GLOB 'queue:*' BEGIN
    UPDATE pending_yoinks SET status='queue:' || NEW.status WHERE pending_id=NEW.pending_id;
END;
CREATE TRIGGER pending_transition AFTER UPDATE OF status ON pending_yoinks
WHEN OLD.queue_status != NEW.queue_status BEGIN
    UPDATE pending_yoinks SET updated_at=strftime('%Y-%m-%dT%H:%M:%S','now','localtime'),
        started_at=CASE WHEN NEW.queue_status='running' THEN strftime('%Y-%m-%dT%H:%M:%S','now','localtime') ELSE started_at END
    WHERE pending_id=NEW.pending_id;
END;

CREATE INDEX IF NOT EXISTS capture_due_status ON pending_yoinks(queue_status,retry_after);
CREATE VIEW IF NOT EXISTS capture_queue_rows AS
SELECT pending_id,url,interval_seconds,queued_at,retry_after,attempt_count,queue_status AS status,
       last_error,succeeded_job_id,long_video_mode,source,lookup_key,shelf,detail,priority,
       last_error_code,started_at,updated_at,result_json,session_id
FROM pending_yoinks;
