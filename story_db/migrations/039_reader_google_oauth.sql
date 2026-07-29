-- Google Sign-In (OIDC social) + OAuth-only users (nullable password).

ALTER TABLE reader_users
  ALTER COLUMN password_hash DROP NOT NULL;

CREATE TABLE IF NOT EXISTS reader_oauth_accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES reader_users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    provider_subject TEXT NOT NULL,
    email TEXT NULL,
    email_verified BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider, provider_subject),
    UNIQUE (user_id, provider)
);

CREATE INDEX IF NOT EXISTS idx_reader_oauth_accounts_user
  ON reader_oauth_accounts (user_id);

CREATE INDEX IF NOT EXISTS idx_reader_oauth_accounts_email
  ON reader_oauth_accounts (lower(email))
  WHERE email IS NOT NULL;
