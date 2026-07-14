-- Story analytics: native BetterBox rankings + reading aggregates + source rank history.

CREATE TABLE IF NOT EXISTS story_source_rank_snapshots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    story_id UUID NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    source_code TEXT NOT NULL,
    rank_name TEXT,
    rank_position INTEGER,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_source_rank_snapshots_story
    ON story_source_rank_snapshots(story_id, captured_at DESC);

CREATE INDEX IF NOT EXISTS idx_source_rank_snapshots_board
    ON story_source_rank_snapshots(source_code, rank_name, rank_position, captured_at DESC);

CREATE TABLE IF NOT EXISTS story_reading_daily (
    story_id UUID NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    stat_date DATE NOT NULL,
    session_count INTEGER NOT NULL DEFAULT 0,
    unique_readers INTEGER NOT NULL DEFAULT 0,
    read_seconds BIGINT NOT NULL DEFAULT 0,
    progress_updates INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (story_id, stat_date)
);

CREATE INDEX IF NOT EXISTS idx_story_reading_daily_date
    ON story_reading_daily(stat_date DESC, session_count DESC);

ALTER TABLE stories
    ADD COLUMN IF NOT EXISTS reader_score NUMERIC(12, 4) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS reader_rank INTEGER,
    ADD COLUMN IF NOT EXISTS reader_count_total INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS reader_count_30d INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS reader_stats_updated_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_stories_reader_rank
    ON stories(reader_rank)
    WHERE reader_rank IS NOT NULL AND is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_stories_reader_score
    ON stories(reader_score DESC)
    WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_reader_sessions_started
    ON reader_reading_sessions(started_at DESC);

CREATE INDEX IF NOT EXISTS idx_reader_sessions_story_started
    ON reader_reading_sessions(story_id, started_at DESC);

-- Seed one snapshot per story that still has crawl rank metadata.
INSERT INTO story_source_rank_snapshots (story_id, source_code, rank_name, rank_position, captured_at)
SELECT s.id, src.code, s.rank_name, s.rank_position, COALESCE(s.updated_at, now())
FROM stories s
JOIN sources src ON src.id = s.source_id
WHERE s.rank_position IS NOT NULL
  AND NOT EXISTS (
      SELECT 1
      FROM story_source_rank_snapshots snap
      WHERE snap.story_id = s.id
        AND snap.source_code = src.code
        AND snap.rank_name IS NOT DISTINCT FROM s.rank_name
        AND snap.rank_position IS NOT DISTINCT FROM s.rank_position
  );
