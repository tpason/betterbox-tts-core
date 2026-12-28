-- Language the reader actually shows (polished, then translated, then raw), not the language of the source site.
-- Filled by scripts/story_pipeline/refresh_story_analytics.py. While NULL, the web app falls back to stories.language.
ALTER TABLE stories ADD COLUMN IF NOT EXISTS reading_language text;

-- Vietnamese chapters readable in a row from chapter 1.
ALTER TABLE stories ADD COLUMN IF NOT EXISTS vi_contiguous_chapters integer NOT NULL DEFAULT 0;
