-- 历史数据归一：画像永久保留，手机备份衍生的聚合事实长期保留。
UPDATE memories SET importance = 0.95, stability_days = 365.0 WHERE kind = 'profile';
UPDATE memories SET importance = 0.7, stability_days = 180.0
  WHERE source_ids_json LIKE '%phone_backup_20261204%';
