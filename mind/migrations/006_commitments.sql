PRAGMA journal_mode=WAL;

-- 承诺/提醒的执行态扩展：reminder 由心智在到期时下发，避免重复提醒。
ALTER TABLE commitments ADD COLUMN source TEXT NOT NULL DEFAULT 'dialogue';
ALTER TABLE commitments ADD COLUMN notified_at_ms INTEGER;
ALTER TABLE commitments ADD COLUMN intent_id TEXT;

CREATE INDEX IF NOT EXISTS idx_commitments_account_due
  ON commitments(account_id, status, due_at_ms);
