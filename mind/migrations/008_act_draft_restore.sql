-- 修复历史数据：ACT 草稿曾被 outbox 置为 sent，导致收件箱与确认入口都看不到。
-- 草稿的终态只应由用户确认/取消或过期决定；retry_count 已记录投递，不会重复推送。
UPDATE intents SET status='pending' WHERE kind='ACT' AND status='sent';
