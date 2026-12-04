PRAGMA journal_mode=WAL;

-- ACT 草稿：工具名与参数随 Intent 下发，用户在设备确认后才执行。
ALTER TABLE intents ADD COLUMN action TEXT NOT NULL DEFAULT '';
ALTER TABLE intents ADD COLUMN action_json TEXT NOT NULL DEFAULT '';
