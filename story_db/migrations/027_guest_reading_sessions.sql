-- Guest (anonymous) reading sessions alongside logged-in members.

ALTER TABLE reader_reading_sessions
    ALTER COLUMN user_id DROP NOT NULL,
    ADD COLUMN IF NOT EXISTS anonymous_id TEXT;

ALTER TABLE reader_reading_sessions
    DROP CONSTRAINT IF EXISTS reader_reading_sessions_user_id_client_session_id_key;

CREATE UNIQUE INDEX IF NOT EXISTS idx_reader_sessions_user_client
    ON reader_reading_sessions (user_id, client_session_id)
    WHERE user_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_reader_sessions_guest_client
    ON reader_reading_sessions (anonymous_id, client_session_id)
    WHERE user_id IS NULL AND anonymous_id IS NOT NULL;

ALTER TABLE reader_reading_sessions
    DROP CONSTRAINT IF EXISTS reader_reading_sessions_actor_check;

ALTER TABLE reader_reading_sessions
    ADD CONSTRAINT reader_reading_sessions_actor_check CHECK (
        user_id IS NOT NULL
        OR (anonymous_id IS NOT NULL AND length(trim(anonymous_id)) >= 8)
    );

CREATE INDEX IF NOT EXISTS idx_reader_sessions_anonymous_recent
    ON reader_reading_sessions (anonymous_id, started_at DESC)
    WHERE anonymous_id IS NOT NULL;

ALTER TABLE story_reading_daily
    ADD COLUMN IF NOT EXISTS unique_members INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS unique_guests INTEGER NOT NULL DEFAULT 0;

UPDATE story_reading_daily
SET unique_members = unique_readers
WHERE unique_members = 0 AND unique_readers > 0;

ALTER TABLE stories
    ADD COLUMN IF NOT EXISTS guest_count_total INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS guest_count_30d INTEGER NOT NULL DEFAULT 0;
