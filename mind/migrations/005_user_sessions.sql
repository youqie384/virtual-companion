PRAGMA journal_mode=WAL;

-- 配对确认后为 App 签发短期用户会话；设备凭据只用于端口/MQTT。
CREATE TABLE IF NOT EXISTS user_sessions (
  id            TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  token_hash    TEXT NOT NULL UNIQUE,
  created_at_ms INTEGER NOT NULL,
  expires_at_ms INTEGER NOT NULL,
  revoked_at_ms INTEGER,
  source        TEXT NOT NULL DEFAULT 'pairing'
);

CREATE INDEX IF NOT EXISTS idx_user_sessions_account
  ON user_sessions(account_id, expires_at_ms);

ALTER TABLE pairing_sessions ADD COLUMN user_token_plain TEXT;
