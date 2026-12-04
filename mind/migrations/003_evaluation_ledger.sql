PRAGMA journal_mode=WAL;

-- 方案 B：决策时记录策略版本与闸值/权重快照，评测可区分“当时为什么开口”。
ALTER TABLE policy_decisions ADD COLUMN policy_version TEXT NOT NULL DEFAULT '';
ALTER TABLE policy_decisions ADD COLUMN gate REAL NOT NULL DEFAULT 0;
ALTER TABLE policy_decisions ADD COLUMN weight REAL NOT NULL DEFAULT 0;

-- 增量消费台账：每条决策只被评测一次，避免同一批历史样本被反复计罚。
CREATE TABLE IF NOT EXISTS evaluation_consumed (
  decision_id   TEXT PRIMARY KEY,
  account_id    TEXT NOT NULL,
  decision_ts_ms INTEGER NOT NULL,
  evaluated_at_ms INTEGER NOT NULL,
  quadrant      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_evaluation_consumed_account_ts
  ON evaluation_consumed(account_id, decision_ts_ms);

-- 累计计数与闸值调整冷却，单一更新器边界。
CREATE TABLE IF NOT EXISTS evaluation_state (
  account_id        TEXT PRIMARY KEY,
  policy_version    TEXT NOT NULL DEFAULT '',
  cd                INTEGER NOT NULL DEFAULT 0,
  fa                INTEGER NOT NULL DEFAULT 0,
  mn                INTEGER NOT NULL DEFAULT 0,
  nr                INTEGER NOT NULL DEFAULT 0,
  unseen            INTEGER NOT NULL DEFAULT 0,
  last_decision_ts_ms INTEGER NOT NULL DEFAULT 0,
  last_gate_adjust_ms INTEGER NOT NULL DEFAULT 0,
  updated_at_ms     INTEGER NOT NULL
);

-- 评测快照补充版本与累计口径。
ALTER TABLE evaluation_runs ADD COLUMN policy_version TEXT NOT NULL DEFAULT '';
ALTER TABLE evaluation_runs ADD COLUMN delta_cd INTEGER NOT NULL DEFAULT 0;
ALTER TABLE evaluation_runs ADD COLUMN delta_fa INTEGER NOT NULL DEFAULT 0;
ALTER TABLE evaluation_runs ADD COLUMN delta_mn INTEGER NOT NULL DEFAULT 0;
ALTER TABLE evaluation_runs ADD COLUMN delta_nr INTEGER NOT NULL DEFAULT 0;
