-- Case-insensitive unique email for reader login-by-email.
-- Lowercases non-conflicting rows first. Leftover case-variant duplicates
-- must be resolved manually before the unique index can apply.

UPDATE reader_users AS u
SET email = LOWER(u.email)
WHERE u.email IS NOT NULL
  AND u.email <> LOWER(u.email)
  AND NOT EXISTS (
    SELECT 1
    FROM reader_users AS o
    WHERE o.id <> u.id
      AND o.email IS NOT NULL
      AND LOWER(o.email) = LOWER(u.email)
  );

CREATE UNIQUE INDEX IF NOT EXISTS idx_reader_users_email_lower
  ON reader_users ((LOWER(email)))
  WHERE email IS NOT NULL;
