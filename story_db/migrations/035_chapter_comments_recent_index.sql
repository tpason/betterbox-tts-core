-- Speed up homepage /dao-luan recent-comment discovery.
CREATE INDEX IF NOT EXISTS idx_chapter_comments_recent_alive
    ON chapter_comments (created_at DESC)
    WHERE deleted_at IS NULL;
