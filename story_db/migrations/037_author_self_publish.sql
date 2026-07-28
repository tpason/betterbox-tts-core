-- Author self-publish: ownership + draft/publish + self_publish source

ALTER TABLE stories
  ADD COLUMN IF NOT EXISTS owner_user_id UUID NULL REFERENCES reader_users(id) ON DELETE SET NULL;

ALTER TABLE stories
  ADD COLUMN IF NOT EXISTS publish_status TEXT NOT NULL DEFAULT 'published';

ALTER TABLE stories
  DROP CONSTRAINT IF EXISTS stories_publish_status_check;

ALTER TABLE stories
  ADD CONSTRAINT stories_publish_status_check
  CHECK (publish_status IN ('draft', 'published', 'hidden'));

CREATE INDEX IF NOT EXISTS idx_stories_owner_user_id
  ON stories(owner_user_id)
  WHERE owner_user_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_stories_publish_status
  ON stories(publish_status)
  WHERE publish_status <> 'published';

ALTER TABLE chapters
  ADD COLUMN IF NOT EXISTS publish_status TEXT NOT NULL DEFAULT 'published';

ALTER TABLE chapters
  DROP CONSTRAINT IF EXISTS chapters_publish_status_check;

ALTER TABLE chapters
  ADD CONSTRAINT chapters_publish_status_check
  CHECK (publish_status IN ('draft', 'published'));

CREATE INDEX IF NOT EXISTS idx_chapters_publish_status
  ON chapters(story_id, publish_status, chapter_number);

INSERT INTO sources (code, name, base_url)
VALUES ('self_publish', 'Tự đăng', 'self://')
ON CONFLICT (code) DO NOTHING;
