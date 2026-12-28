-- Errors readers hit, counted per day and per group. READER-owned (VPS authority).
-- No user id, email or query string is stored. The reader removes rows older than 30 days.
CREATE TABLE IF NOT EXISTS reader_error_events (
    day DATE NOT NULL DEFAULT CURRENT_DATE,
    fingerprint TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('client', 'server')),
    route TEXT NOT NULL,
    message TEXT NOT NULL,
    stack TEXT NOT NULL DEFAULT '',
    hits INTEGER NOT NULL DEFAULT 1,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (day, fingerprint)
);
