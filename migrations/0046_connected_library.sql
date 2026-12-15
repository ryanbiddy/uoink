-- Replica data is separate from local capture rows. Enabling the reader is
-- an owner action. Never replicate passwords, file names or queue entries.
CREATE TABLE IF NOT EXISTS connected_events (
    actor TEXT NOT NULL,
    seq INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    field TEXT NOT NULL,
    observed INTEGER NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY(actor, seq),
    UNIQUE(actor, item_id, field)
);
CREATE INDEX IF NOT EXISTS connected_by_item ON connected_events(item_id);
CREATE TABLE IF NOT EXISTS connected_scans (
    item_id TEXT PRIMARY KEY,
    signature TEXT NOT NULL,
    shelves TEXT NOT NULL,
    pins TEXT NOT NULL,
    removed INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS connected_items (
    item_id TEXT PRIMARY KEY,
    hidden INTEGER NOT NULL,
    saved TEXT NOT NULL,
    url_key TEXT,
    summary TEXT NOT NULL,
    words TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS connected_order ON connected_items(hidden, saved DESC, item_id);
CREATE INDEX IF NOT EXISTS connected_urls ON connected_items(url_key);
-- Identify edits made in this view, separate from imported captures.
CREATE TABLE IF NOT EXISTS connected_edits (
    item_id TEXT NOT NULL,
    field TEXT NOT NULL,
    PRIMARY KEY(item_id, field)
);
