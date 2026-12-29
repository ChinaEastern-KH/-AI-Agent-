-- 2026-12-24 晚：多租户 + 跨部门协作 + 图谱三元组 手动迁移脚本
-- 说明：后端启动时 SchemaUpgradeRunner 会自动幂等完成以下升级，一般无需手工执行；
--       若需手工执行，请先备份数据库（scripts\backup-db.ps1），本脚本只应执行一次（重复执行 ALTER 会报重复列/索引）。
USE ai_ops;

CREATE TABLE IF NOT EXISTS sys_tenant (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  code VARCHAR(40) NOT NULL, name VARCHAR(80) NOT NULL,
  status TINYINT NOT NULL DEFAULT 1,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_tenant_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='租户（多租户隔离）';
INSERT IGNORE INTO sys_tenant (id, code, name, status) VALUES (1, 'default', '总厂（默认租户）', 1);

ALTER TABLE sys_user ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, DROP INDEX uk_user_username, ADD UNIQUE KEY uk_user_tenant_username (tenant_id, username), ADD KEY idx_sys_user_tenant (tenant_id);
ALTER TABLE device_category ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, DROP INDEX uk_category_code, ADD UNIQUE KEY uk_category_tenant_code (tenant_id, code), ADD KEY idx_device_category_tenant (tenant_id);
ALTER TABLE device ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, DROP INDEX uk_device_no, ADD UNIQUE KEY uk_device_tenant_no (tenant_id, device_no), ADD KEY idx_device_tenant (tenant_id);
ALTER TABLE spare_part ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, DROP INDEX uk_part_no, ADD UNIQUE KEY uk_part_tenant_no (tenant_id, part_no), ADD KEY idx_spare_part_tenant (tenant_id);
ALTER TABLE device_metric ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_device_metric_tenant (tenant_id);
ALTER TABLE work_order ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_work_order_tenant (tenant_id);
ALTER TABLE work_order_log ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_work_order_log_tenant (tenant_id);
ALTER TABLE work_order_part ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_work_order_part_tenant (tenant_id);
ALTER TABLE knowledge_doc ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_knowledge_doc_tenant (tenant_id);
ALTER TABLE knowledge_chunk ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_knowledge_chunk_tenant (tenant_id);
ALTER TABLE ai_conversation ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_ai_conversation_tenant (tenant_id);
ALTER TABLE ai_message ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_ai_message_tenant (tenant_id);
ALTER TABLE alert_rule ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, DROP INDEX uk_rule_code, ADD UNIQUE KEY uk_rule_tenant_code (tenant_id, rule_code), ADD KEY idx_alert_rule_tenant (tenant_id);
ALTER TABLE alert_record ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 AFTER id, ADD KEY idx_alert_record_tenant (tenant_id);

CREATE TABLE IF NOT EXISTS work_order_collab (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, tenant_id BIGINT NOT NULL DEFAULT 1,
  order_id BIGINT NOT NULL, dept_code VARCHAR(40) NOT NULL, dept_name VARCHAR(80) NOT NULL,
  task VARCHAR(255) NOT NULL, contact VARCHAR(64) DEFAULT NULL,
  status VARCHAR(16) NOT NULL DEFAULT '待响应', note VARCHAR(255) DEFAULT NULL,
  created_by BIGINT DEFAULT NULL, creator_name VARCHAR(64) DEFAULT NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  done_at DATETIME DEFAULT NULL,
  KEY idx_collab_tenant_order (tenant_id, order_id), KEY idx_collab_status (tenant_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工单跨部门协作/应急调度任务';

CREATE TABLE IF NOT EXISTS knowledge_triple (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, tenant_id BIGINT NOT NULL DEFAULT 1,
  doc_id BIGINT DEFAULT NULL, chunk_id BIGINT DEFAULT NULL,
  fault_name VARCHAR(100) NOT NULL, cause VARCHAR(500) DEFAULT NULL, solution VARCHAR(500) DEFAULT NULL,
  evidence VARCHAR(500) DEFAULT NULL, method VARCHAR(40) DEFAULT 'llm', created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  KEY idx_triple_tenant_fault (tenant_id, fault_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图谱三元组：故障-原因-维修方案（LLM 抽取）';
