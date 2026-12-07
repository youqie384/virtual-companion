-- 双记忆系统：短期 / 长期，按艾宾浩斯曲线衰减。
ALTER TABLE memories ADD COLUMN layer TEXT NOT NULL DEFAULT 'long';
ALTER TABLE memories ADD COLUMN importance REAL NOT NULL DEFAULT 0.5;
ALTER TABLE memories ADD COLUMN stability_days REAL NOT NULL DEFAULT 30.0;
ALTER TABLE memories ADD COLUMN last_access_ms INTEGER;
ALTER TABLE memories ADD COLUMN access_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE memories ADD COLUMN promoted_at_ms INTEGER;

UPDATE memories SET last_access_ms = created_at_ms WHERE last_access_ms IS NULL;

CREATE INDEX IF NOT EXISTS idx_memories_account_layer
  ON memories(account_id, layer, deleted_at_ms);
