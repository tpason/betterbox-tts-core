-- Sliding session renew: throttle stamps + keep cookie/DB expiry in sync via Route Handlers only.

ALTER TABLE reader_sessions
  ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ NULL;

CREATE INDEX IF NOT EXISTS idx_reader_sessions_last_seen
  ON reader_sessions (last_seen_at DESC NULLS LAST);
