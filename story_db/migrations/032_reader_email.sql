-- Reader transactional email: verification, reset, preferences, throttling.

ALTER TABLE reader_users
ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMPTZ NULL;

CREATE TABLE IF NOT EXISTS reader_email_tokens (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES reader_users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('verify', 'reset')),
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_reader_email_tokens_user_purpose
    ON reader_email_tokens(user_id, purpose, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_reader_email_tokens_expires
    ON reader_email_tokens(expires_at)
    WHERE used_at IS NULL;

CREATE TABLE IF NOT EXISTS reader_email_preferences (
    user_id UUID PRIMARY KEY REFERENCES reader_users(id) ON DELETE CASCADE,
    weekly_digest BOOLEAN NOT NULL DEFAULT false,
    new_stories_digest BOOLEAN NOT NULL DEFAULT false,
    unsubscribe_token_hash TEXT UNIQUE,
    last_weekly_sent_at TIMESTAMPTZ NULL,
    last_digest_run_id TEXT NULL,
    digest_claim_run_id TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS reader_email_throttle (
    purpose TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    window_epoch BIGINT NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (purpose, subject_key, window_epoch)
);

CREATE INDEX IF NOT EXISTS idx_reader_email_throttle_updated
    ON reader_email_throttle(updated_at);
