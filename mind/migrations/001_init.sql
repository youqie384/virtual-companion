PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS accounts (
  id            TEXT PRIMARY KEY,
  created_at_ms INTEGER NOT NULL,
  deleted_at_ms INTEGER,
  status        TEXT NOT NULL DEFAULT 'active',
  tz            TEXT NOT NULL DEFAULT 'Asia/Shanghai',
  hmac_key      BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
  id              TEXT PRIMARY KEY,
  account_id      TEXT NOT NULL,
  form_factor     TEXT NOT NULL,
  fw              TEXT,
  last_seen_ms    INTEGER,
  clock_confident INTEGER NOT NULL DEFAULT 0,
  created_at_ms   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS device_credentials (
  device_id       TEXT PRIMARY KEY,
  account_id      TEXT NOT NULL,
  credential_hash TEXT NOT NULL,
  issued_at_ms    INTEGER NOT NULL,
  revoked_at_ms   INTEGER
);

CREATE TABLE IF NOT EXISTS pairing_sessions (
  id                TEXT PRIMARY KEY,
  token_hash        TEXT NOT NULL UNIQUE,
  account_id        TEXT NOT NULL,
  created_at_ms     INTEGER NOT NULL,
  expires_at_ms     INTEGER NOT NULL,
  confirmed         INTEGER NOT NULL DEFAULT 0,
  used              INTEGER NOT NULL DEFAULT 0,
  device_id         TEXT,
  form_factor       TEXT,
  fw                TEXT,
  poll_token_hash   TEXT,
  credential_plain  TEXT
);

CREATE TABLE IF NOT EXISTS capabilities (
  device_id  TEXT NOT NULL,
  capability TEXT NOT NULL,
  meta_json  TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (device_id, capability)
);

CREATE TABLE IF NOT EXISTS presence (
  device_id     TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  state         TEXT NOT NULL,
  updated_at_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  id            TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  device_id     TEXT NOT NULL,
  ts_ms         INTEGER NOT NULL,
  duration_ms   INTEGER NOT NULL DEFAULT 0,
  type          TEXT NOT NULL,
  attrs_json    TEXT NOT NULL DEFAULT '{}',
  confidence    REAL NOT NULL DEFAULT 1.0,
  local_ctx     TEXT NOT NULL DEFAULT '',
  path          TEXT NOT NULL DEFAULT 'realtime',
  ingested_at_ms INTEGER NOT NULL,
  deleted_at_ms INTEGER
);

CREATE INDEX IF NOT EXISTS idx_events_account_ts ON events(account_id, ts_ms);
CREATE INDEX IF NOT EXISTS idx_events_account_type ON events(account_id, type);

CREATE TABLE IF NOT EXISTS event_catalog (
  account_id    TEXT NOT NULL,
  type          TEXT NOT NULL,
  first_seen_ms INTEGER NOT NULL,
  last_seen_ms  INTEGER NOT NULL,
  count         INTEGER NOT NULL DEFAULT 0,
  stats_json    TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (account_id, type)
);

CREATE TABLE IF NOT EXISTS dedupe (
  msg_id         TEXT PRIMARY KEY,
  account_id     TEXT NOT NULL,
  first_seen_ms  INTEGER NOT NULL,
  expire_ms      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS states (
  id              TEXT PRIMARY KEY,
  account_id      TEXT NOT NULL,
  ts_ms           INTEGER NOT NULL,
  vector_json     TEXT NOT NULL,
  evidence_json   TEXT NOT NULL DEFAULT '[]',
  feature_version TEXT NOT NULL,
  confidence      REAL NOT NULL DEFAULT 0.0
);

CREATE INDEX IF NOT EXISTS idx_states_account_ts ON states(account_id, ts_ms);

CREATE TABLE IF NOT EXISTS situations (
  id              TEXT PRIMARY KEY,
  account_id      TEXT NOT NULL,
  centroid_json   TEXT NOT NULL DEFAULT '{}',
  label           TEXT,
  weight          REAL NOT NULL DEFAULT 0.6,
  sample_count    INTEGER NOT NULL DEFAULT 0,
  last_seen_ms    INTEGER,
  first_seen_ms   INTEGER NOT NULL,
  feature_version TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS policies (
  situation_id     TEXT PRIMARY KEY,
  account_id       TEXT NOT NULL,
  weight           REAL NOT NULL DEFAULT 0.6,
  silence_until_ms INTEGER NOT NULL DEFAULT 0,
  ignore_streak    INTEGER NOT NULL DEFAULT 0,
  channel_prior    TEXT NOT NULL DEFAULT '{"notification":1.0,"speech":0.6,"hint":0.4}',
  tone_prior       TEXT NOT NULL DEFAULT '{"gentle":1.0,"concise":0.8,"playful":0.4}',
  explore_rate     REAL NOT NULL DEFAULT 0.1,
  daily_count      INTEGER NOT NULL DEFAULT 0,
  updated_at_ms    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS budget_ledger (
  account_id   TEXT NOT NULL,
  date         TEXT NOT NULL,
  situation_id TEXT NOT NULL DEFAULT '',
  count        INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (account_id, date, situation_id)
);

CREATE TABLE IF NOT EXISTS intents (
  id              TEXT PRIMARY KEY,
  account_id      TEXT NOT NULL,
  situation_id    TEXT,
  state_id        TEXT,
  device_id       TEXT,
  kind            TEXT NOT NULL,
  text            TEXT NOT NULL,
  tone            TEXT NOT NULL DEFAULT 'gentle',
  channel         TEXT NOT NULL DEFAULT 'notification',
  priority        INTEGER NOT NULL DEFAULT 5,
  expires_at_ms   INTEGER NOT NULL,
  dedupe_key      TEXT NOT NULL,
  evidence_json   TEXT NOT NULL DEFAULT '[]',
  status          TEXT NOT NULL DEFAULT 'pending',
  retry_count     INTEGER NOT NULL DEFAULT 0,
  created_at_ms   INTEGER NOT NULL,
  sent_at_ms      INTEGER,
  scheduled_at_ms INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_intents_status ON intents(status);
CREATE INDEX IF NOT EXISTS idx_intents_dedupe ON intents(dedupe_key);

CREATE TABLE IF NOT EXISTS feedback (
  id         TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  intent_id  TEXT NOT NULL,
  device_id  TEXT,
  reaction   INTEGER NOT NULL,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  note       TEXT NOT NULL DEFAULT '',
  ts_ms      INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feedback_account_ts ON feedback(account_id, ts_ms);
CREATE INDEX IF NOT EXISTS idx_feedback_intent ON feedback(intent_id);

CREATE TABLE IF NOT EXISTS signal_candidates (
  id            TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  signature_json TEXT NOT NULL,
  target        TEXT NOT NULL,
  support       INTEGER NOT NULL DEFAULT 0,
  exposure      INTEGER NOT NULL DEFAULT 0,
  lift          REAL NOT NULL DEFAULT 0.0,
  status        TEXT NOT NULL DEFAULT 'candidate',
  created_at_ms INTEGER NOT NULL,
  updated_at_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS signal_weights (
  id            TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  signal_id     TEXT NOT NULL,
  signature_json TEXT NOT NULL,
  weight        REAL NOT NULL DEFAULT 0.0,
  sample_count  INTEGER NOT NULL DEFAULT 0,
  neg_streak    INTEGER NOT NULL DEFAULT 0,
  status        TEXT NOT NULL DEFAULT 'active',
  updated_at_ms INTEGER NOT NULL,
  UNIQUE (account_id, signal_id)
);

CREATE INDEX IF NOT EXISTS idx_signal_weights_status ON signal_weights(status);

CREATE TABLE IF NOT EXISTS signal_weights_history (
  id         TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  signal_id  TEXT NOT NULL,
  old_weight REAL NOT NULL,
  new_weight REAL NOT NULL,
  reason     TEXT NOT NULL,
  ts_ms      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS trait_profiles (
  account_id   TEXT PRIMARY KEY,
  persona_json TEXT NOT NULL DEFAULT '{}',
  style_json   TEXT NOT NULL DEFAULT '{}',
  updated_at_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS preference_seeds (
  account_id  TEXT NOT NULL,
  key         TEXT NOT NULL,
  value       TEXT NOT NULL,
  source      TEXT NOT NULL DEFAULT 'onboarding',
  created_at_ms INTEGER NOT NULL,
  PRIMARY KEY (account_id, key)
);

CREATE TABLE IF NOT EXISTS memories (
  id            TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  kind          TEXT NOT NULL DEFAULT 'fact',
  content       TEXT NOT NULL,
  embedding     BLOB,
  source_ids_json TEXT NOT NULL DEFAULT '[]',
  commitment_id TEXT,
  created_at_ms INTEGER NOT NULL,
  deleted_at_ms INTEGER
);

CREATE TABLE IF NOT EXISTS commitments (
  id           TEXT PRIMARY KEY,
  account_id   TEXT NOT NULL,
  due_at_ms    INTEGER,
  content      TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'open',
  created_at_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
  id           TEXT PRIMARY KEY,
  account_id   TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
  id              TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL,
  account_id      TEXT NOT NULL,
  role            TEXT NOT NULL,
  content         TEXT NOT NULL,
  ts_ms           INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, ts_ms);

CREATE TABLE IF NOT EXISTS event_payload_cache (
  id            TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  intent_id     TEXT,
  ciphertext    BLOB NOT NULL,
  expires_at_ms INTEGER NOT NULL,
  created_at_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
  id          TEXT PRIMARY KEY,
  account_id  TEXT NOT NULL,
  actor       TEXT NOT NULL,
  action      TEXT NOT NULL,
  target_kind TEXT NOT NULL,
  target_id   TEXT,
  prev_hash   TEXT NOT NULL DEFAULT '',
  hash        TEXT NOT NULL,
  ts_ms       INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_account_ts ON audit_log(account_id, ts_ms);

CREATE TABLE IF NOT EXISTS feature_stats (
  account_id   TEXT NOT NULL,
  feature_id   TEXT NOT NULL,
  n            INTEGER NOT NULL DEFAULT 0,
  mean         REAL NOT NULL DEFAULT 0.0,
  m2           REAL NOT NULL DEFAULT 0.0,
  updated_at_ms INTEGER NOT NULL,
  PRIMARY KEY (account_id, feature_id)
);

CREATE TABLE IF NOT EXISTS kv (
  k TEXT PRIMARY KEY,
  v TEXT NOT NULL
);
