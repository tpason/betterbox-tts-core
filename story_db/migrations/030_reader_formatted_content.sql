-- Cached reader-formatted chapter text (paragraph segments for ReaderClient).
ALTER TABLE chapters
  ADD COLUMN IF NOT EXISTS reader_formatted_text_content TEXT,
  ADD COLUMN IF NOT EXISTS reader_formatted_content_version INTEGER,
  ADD COLUMN IF NOT EXISTS reader_formatted_source TEXT,
  ADD COLUMN IF NOT EXISTS reader_formatted_source_hash TEXT,
  ADD COLUMN IF NOT EXISTS reader_formatted_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_chapters_reader_formatted_content
  ON chapters(story_id, chapter_number)
  WHERE reader_formatted_text_content IS NOT NULL
    AND reader_formatted_content_version IS NOT NULL;
