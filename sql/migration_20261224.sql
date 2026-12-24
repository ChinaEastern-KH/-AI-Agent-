-- 2026-12-24 新增功能手动迁移脚本（与后端 SchemaUpgradeRunner 等价）
-- 用法：mysql -h127.0.0.1 -P3307 -uroot ai_ops < sql/migration_20261224.sql
-- 说明：若已通过后端自动启动升级，无需重复执行（重复执行 ALTER 会提示列已存在，可忽略）。
USE ai_ops;

ALTER TABLE work_order
  ADD COLUMN satisfaction_score TINYINT DEFAULT NULL COMMENT '客户满意度评分(1-5星)' AFTER cancel_reason,
  ADD COLUMN satisfaction_comment VARCHAR(255) DEFAULT NULL COMMENT '客户满意度评价内容' AFTER satisfaction_score,
  ADD COLUMN rated_at DATETIME DEFAULT NULL COMMENT '满意度评价时间' AFTER satisfaction_comment;

INSERT IGNORE INTO alert_rule (rule_code, rule_name, rule_type, metric_key, operator, warn_value, crit_value, unit, enabled, description) VALUES
('RUN_HOURS_HIGH', '累计运行时长预警', 'run_hours', 'run_hours', '>=', 16000.00, 20000.00, 'h', 1, '设备累计运行时长 ≥ 16000h 警告（需重点保养），≥ 20000h 严重（建议大修）'),
('FAULT_FREQ_30D', '近30天故障频发', 'fault_freq', 'fault_count_30d', '>=', 8.00, 12.00, '次', 1, '近 30 天非取消工单数 ≥ 8 次警告（频繁故障，建议预防性检修），≥ 12 次严重');

-- 工单号并发安全序列计数器表（generateOrderNo 使用原子 UPSERT 分配单号，避免高并发重号）
CREATE TABLE IF NOT EXISTS biz_sequence (
  seq_key VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '序列键，如 WO20261224',
  seq_val BIGINT NOT NULL COMMENT '当前已分配最大序号'
) ENGINE=InnoDB COMMENT='业务单号序列计数器';
