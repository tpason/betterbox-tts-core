-- Site-wide reader announcement (1-line marquee). READER-owned (VPS authority).

CREATE TABLE IF NOT EXISTS reader_site_announcements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message VARCHAR(200) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT false,
    starts_at TIMESTAMPTZ NULL,
    ends_at TIMESTAMPTZ NULL,
    created_by_user_id UUID NULL REFERENCES reader_users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT reader_site_announcements_message_nonempty
        CHECK (length(trim(message)) > 0)
);

-- At most one active row at a time.
CREATE UNIQUE INDEX IF NOT EXISTS idx_reader_site_announcements_one_active
    ON reader_site_announcements ((is_active))
    WHERE is_active = true;

CREATE INDEX IF NOT EXISTS idx_reader_site_announcements_created
    ON reader_site_announcements (created_at DESC);
