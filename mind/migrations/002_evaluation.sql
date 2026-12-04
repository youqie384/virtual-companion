PRAGMA journal_mode=WAL;

-- 每次 policy 评估都留痕：静默也是决策，才能算 ProactiveAgent 口径的 MN/NR。
CREATE TABLE IF NOT EXISTS policy_decisions (
  id            TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  ts_ms         INTEGER NOT NULL,
  situation_id  TEXT,
  state_id      TEXT,
  device_id     TEXT,
  proposed      INTEGER NOT NULL DEFAULT 0,
  reason        TEXT NOT NULL,
  score         REAL NOT NULL DEFAULT 0,
  availability  TEXT,
  intent_id     TEXT
);

CREATE INDEX IF NOT EXISTS idx_policy_decisions_account_ts
  ON policy_decisions(account_id, ts_ms);
CREATE INDEX IF NOT EXISTS idx_policy_decisions_proposed
  ON policy_decisions(account_id, proposed, ts_ms);

-- 评测快照：CD/FA/MN/NR 四象限 + 闸值调整，可回看历史。
CREATE TABLE IF NOT EXISTS evaluation_runs (
  id              TEXT PRIMARY KEY,
  account_id      TEXT NOT NULL,
  ts_ms           INTEGER NOT NULL,
  window_days     INTEGER NOT NULL,
  episodes        INTEGER NOT NULL,
  cd              INTEGER NOT NULL,
  fa              INTEGER NOT NULL,
  mn              INTEGER NOT NULL,
  nr              INTEGER NOT NULL,
  precision       REAL NOT NULL,
  recall          REAL NOT NULL,
  f1              REAL NOT NULL,
  accuracy        REAL NOT NULL,
  false_alarm_rate REAL NOT NULL,
  gate_before     REAL NOT NULL,
  gate_after      REAL NOT NULL,
  details_json    TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_evaluation_runs_account_ts
  ON evaluation_runs(account_id, ts_ms);
