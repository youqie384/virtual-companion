-- 同一历史问题的补齐：旧 outbox 在重试耗尽后把 ACT 草稿置为 failed。
-- 草稿不依赖通知送达，用户仍可在收件箱确认，因此恢复为 pending 等用户决定。
UPDATE intents SET status='pending' WHERE kind='ACT' AND status='failed';
