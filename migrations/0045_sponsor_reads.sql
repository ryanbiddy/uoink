-- Keep user tags separate from the captured transcript and its revisions.
-- kind='manual' skips a range. kind='dismissed' stops skipping one automatic
-- chapter. It matches exact bounds and title, so a changed chapter is tagged again.
CREATE TABLE IF NOT EXISTS sponsor_reads (
    video_id TEXT NOT NULL REFERENCES yoinks(video_id) ON DELETE CASCADE,
    start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
    end_ms INTEGER NOT NULL CHECK(end_ms > start_ms AND end_ms <= 31536000000),
    label TEXT NOT NULL CHECK(length(label) BETWEEN 1 AND 120),
    kind TEXT NOT NULL DEFAULT 'manual' CHECK(kind IN ('manual', 'dismissed')),
    PRIMARY KEY(video_id, start_ms, end_ms, kind)
);
