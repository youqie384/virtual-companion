PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=OFF;

-- MED-7：处境与策略按账户隔离。固定 ID（如 sit_default）在多账户下不再互相覆盖。
ALTER TABLE situations RENAME TO situations_old;
CREATE TABLE situations (
  id              TEXT NOT NULL,
  account_id      TEXT NOT NULL,
  centroid_json   TEXT NOT NULL DEFAULT '{}',
  label           TEXT,
  weight          REAL NOT NULL DEFAULT 0.6,
  sample_count    INTEGER NOT NULL DEFAULT 0,
  last_seen_ms    INTEGER,
  first_seen_ms   INTEGER NOT NULL,
  feature_version TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (account_id, id)
);
INSERT INTO situations(id, account_id, centroid_json, label, weight, sample_count,
                       last_seen_ms, first_seen_ms, feature_version)
SELECT id, account_id, centroid_json, label, weight, sample_count,
       last_seen_ms, first_seen_ms, feature_version
FROM situations_old;
DROP TABLE situations_old;

ALTER TABLE policies RENAME TO policies_old;
CREATE TABLE policies (
  situation_id     TEXT NOT NULL,
  account_id       TEXT NOT NULL,
  weight           REAL NOT NULL DEFAULT 0.6,
  silence_until_ms INTEGER NOT NULL DEFAULT 0,
  ignore_streak    INTEGER NOT NULL DEFAULT 0,
  channel_prior    TEXT NOT NULL DEFAULT '{"notification":1.0,"speech":0.6,"hint":0.4}',
  tone_prior       TEXT NOT NULL DEFAULT '{"gentle":1.0,"concise":0.8,"playful":0.4}',
  explore_rate     REAL NOT NULL DEFAULT 0.1,
  daily_count      INTEGER NOT NULL DEFAULT 0,
  updated_at_ms    INTEGER NOT NULL,
  PRIMARY KEY (account_id, situation_id)
);
INSERT INTO policies(situation_id, account_id, weight, silence_until_ms, ignore_streak,
                     channel_prior, tone_prior, explore_rate, daily_count, updated_at_ms)
SELECT situation_id, account_id, weight, silence_until_ms, ignore_streak,
       channel_prior, tone_prior, explore_rate, daily_count, updated_at_ms
FROM policies_old;
DROP TABLE policies_old;
