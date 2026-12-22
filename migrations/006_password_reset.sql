-- Lets the emailed codes also reset a password. Safe to run more than once.

ALTER TABLE pending_signups ADD COLUMN IF NOT EXISTS is_reset BOOLEAN NOT NULL DEFAULT FALSE;
