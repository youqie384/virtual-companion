-- 记忆最终版：事实有效期、置信度、证据、休眠、活跃天、关联图、FTS5、对话摘要。

ALTER TABLE memories ADD COLUMN valid_from_ms INTEGER;
ALTER TABLE memories ADD COLUMN valid_to_ms INTEGER;
ALTER TABLE memories ADD COLUMN superseded_by TEXT;
ALTER TABLE memories ADD COLUMN confidence REAL NOT NULL DEFAULT 0.7;
ALTER TABLE memories ADD COLUMN evidence_count INTEGER NOT NULL DEFAULT 1;
ALTER TABLE memories ADD COLUMN merge_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE memories ADD COLUMN dormant_at_ms INTEGER;
ALTER TABLE memories ADD COLUMN last_access_day INTEGER;

UPDATE memories SET valid_from_ms = created_at_ms WHERE valid_from_ms IS NULL;

CREATE INDEX IF NOT EXISTS idx_memories_active
  ON memories(account_id, deleted_at_ms, valid_to_ms);

-- 轻量记忆关联：检索时允许 1 跳扩散，补足“低相似度但相关”的召回。
CREATE TABLE IF NOT EXISTS memory_links (
  src_id        TEXT NOT NULL,
  dst_id        TEXT NOT NULL,
  weight        REAL NOT NULL,
  created_at_ms INTEGER NOT NULL,
  PRIMARY KEY (src_id, dst_id)
);

CREATE INDEX IF NOT EXISTS idx_memory_links_dst ON memory_links(dst_id);

-- 滚动对话摘要：工作记忆压缩，避免长对话无限占用上下文。
CREATE TABLE IF NOT EXISTS conversation_summaries (
  conversation_id TEXT PRIMARY KEY,
  account_id      TEXT NOT NULL,
  summary         TEXT NOT NULL,
  through_ms      INTEGER NOT NULL,
  updated_at_ms   INTEGER NOT NULL
);

-- 关键词检索：trigram 对中文子串友好；短查询走 LIKE 兜底。
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
  content,
  memory_id UNINDEXED,
  tokenize='trigram'
);

INSERT INTO memories_fts(memory_id, content)
  SELECT id, content FROM memories WHERE deleted_at_ms IS NULL;
