-- Adds sign-ups that wait for an emailed code. Safe to run more than once.
-- Existing accounts keep working, but do not count as confirmed students.

ALTER TABLE users ADD COLUMN IF NOT EXISTS college_email_confirmed BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS pending_signups (
    token VARCHAR PRIMARY KEY,
    full_name VARCHAR NOT NULL,
    email VARCHAR NOT NULL,
    password VARCHAR NOT NULL,
    code_hash VARCHAR NOT NULL,
    codes_sent INTEGER NOT NULL,
    wrong_tries INTEGER NOT NULL,
    last_sent_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pending_signups_email ON pending_signups (email);
