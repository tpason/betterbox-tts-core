-- Email prefs hardening: digest claim + legacy raw-token column upgrade.

ALTER TABLE reader_email_preferences
ADD COLUMN IF NOT EXISTS digest_claim_run_id TEXT NULL;

-- Only for DBs that applied an older 032 with `unsubscribe_token` (raw).
DO $$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'reader_email_preferences'
      AND column_name = 'unsubscribe_token'
  ) THEN
    ALTER TABLE reader_email_preferences
      RENAME COLUMN unsubscribe_token TO unsubscribe_token_hash;

    ALTER TABLE reader_email_preferences
      ALTER COLUMN unsubscribe_token_hash DROP NOT NULL;

    UPDATE reader_email_preferences
    SET unsubscribe_token_hash = encode(digest(unsubscribe_token_hash, 'sha256'), 'hex')
    WHERE unsubscribe_token_hash IS NOT NULL
      AND length(unsubscribe_token_hash) < 64;
  END IF;
END $$;
