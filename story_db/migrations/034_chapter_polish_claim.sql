-- Soft-lock columns so polish_worker can claim chapters by flags
-- (is_downloaded AND NOT is_polished) without materializing story_jobs rows.

ALTER TABLE chapters
  ADD COLUMN IF NOT EXISTS polish_locked_by TEXT,
  ADD COLUMN IF NOT EXISTS polish_locked_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS polish_attempts INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS polish_last_error TEXT;

CREATE INDEX IF NOT EXISTS idx_chapters_polish_claim
  ON chapters (is_polished, is_downloaded, chapter_number)
  WHERE is_downloaded = TRUE AND is_polished = FALSE;

CREATE INDEX IF NOT EXISTS idx_chapters_polish_locked_at
  ON chapters (polish_locked_at)
  WHERE polish_locked_at IS NOT NULL;
