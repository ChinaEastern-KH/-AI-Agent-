-- ============================================================
-- 基于 AI Agent 的智能设备运维管理系统  数据库结构
-- MySQL 8.0 / utf8mb4
-- ============================================================
CREATE DATABASE IF NOT EXISTS ai_ops DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE ai_ops;

SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS alert_record;
DROP TABLE IF EXISTS alert_rule;
DROP TABLE IF EXISTS ai_message;
DROP TABLE IF EXISTS ai_conversation;
DROP TABLE IF EXISTS knowledge_chunk;
DROP TABLE IF EXISTS knowledge_doc;
DROP TABLE IF EXISTS device_metric;
DROP TABLE IF EXISTS work_order_part;
DROP TABLE IF EXISTS work_order_log;
DROP TABLE IF EXISTS work_order;
DROP TABLE IF EXISTS spare_part;
DROP TABLE IF EXISTS device;
DROP TABLE IF EXISTS device_category;
DROP TABLE IF EXISTS sys_user_role;
DROP TABLE IF EXISTS sys_role;
DROP TABLE IF EXISTS sys_user;
SET FOREIGN_KEY_CHECKS = 1;

-- ---------- 用户 / 角色 / RBAC ----------
CREATE TABLE sys_user (
  id           BIGINT       NOT NULL AUTO_INCREMENT COMMENT '用户ID',
  username     VARCHAR(50)  NOT NULL COMMENT '登录名',
  password     VARCHAR(100) NOT NULL COMMENT 'BCrypt 密码',
  real_name    VARCHAR(50)  NOT NULL COMMENT '姓名',
  phone        VARCHAR(20)  DEFAULT NULL COMMENT '手机号',
  worker_no    VARCHAR(30)  DEFAULT NULL COMMENT '工号',
  status       TINYINT      NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_user_username (username)
) ENGINE=InnoDB COMMENT='系统用户';

CREATE TABLE sys_role (
  id          BIGINT      NOT NULL AUTO_INCREMENT,
  code        VARCHAR(30) NOT NULL COMMENT 'ADMIN/DISPATCHER/ENGINEER/OPERATOR',
  name        VARCHAR(50) NOT NULL,
  description VARCHAR(200) DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_role_code (code)
) ENGINE=InnoDB COMMENT='系统角色';

CREATE TABLE sys_user_role (
  user_id BIGINT NOT NULL,
  role_id BIGINT NOT NULL,
  PRIMARY KEY (user_id, role_id)
) ENGINE=InnoDB COMMENT='用户-角色关联';

-- ---------- 设备与备件 ----------
CREATE TABLE device_category (
  id          BIGINT      NOT NULL AUTO_INCREMENT,
  code        VARCHAR(30) NOT NULL,
  name        VARCHAR(50) NOT NULL,
  description VARCHAR(200) DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_category_code (code)
) ENGINE=InnoDB COMMENT='设备类别';

CREATE TABLE device (
  id                      BIGINT       NOT NULL AUTO_INCREMENT,
  device_no               VARCHAR(40)  NOT NULL COMMENT '设备编号',
  name                    VARCHAR(80)  NOT NULL COMMENT '设备名称',
  category_id             BIGINT       NOT NULL COMMENT '设备类别',
  model                   VARCHAR(60)  DEFAULT NULL COMMENT '规格型号',
  manufacturer            VARCHAR(80)  DEFAULT NULL COMMENT '制造厂商',
  location                VARCHAR(80)  DEFAULT NULL COMMENT '安装位置',
  status                  VARCHAR(20)  NOT NULL DEFAULT '正常' COMMENT '正常/维修中/停用',
  purchase_date           DATE         DEFAULT NULL COMMENT '购置日期',
  run_hours               INT          NOT NULL DEFAULT 0 COMMENT '累计运行小时',
  maintenance_cycle_days  INT          NOT NULL DEFAULT 90 COMMENT '维保周期(天)',
  last_maintenance_date   DATE         DEFAULT NULL COMMENT '上次维保日期',
  qr_code                 VARCHAR(255) DEFAULT NULL COMMENT '二维码内容(设备编号)',
  remark                  VARCHAR(255) DEFAULT NULL,
  created_at              DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at              DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_device_no (device_no),
  KEY idx_device_category (category_id),
  KEY idx_device_status (status)
) ENGINE=InnoDB COMMENT='设备台账';

CREATE TABLE spare_part (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  part_no       VARCHAR(40)  NOT NULL COMMENT '备件编码',
  name          VARCHAR(80)  NOT NULL COMMENT '备件名称',
  model         VARCHAR(60)  DEFAULT NULL,
  stock         INT          NOT NULL DEFAULT 0 COMMENT '当前库存',
  safety_stock  INT          NOT NULL DEFAULT 5 COMMENT '安全库存',
  unit          VARCHAR(10)  NOT NULL DEFAULT '件',
  location      VARCHAR(60)  DEFAULT NULL COMMENT '库位',
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_part_no (part_no)
) ENGINE=InnoDB COMMENT='备品备件';

CREATE TABLE device_metric (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  device_id     BIGINT        NOT NULL,
  metric_key    VARCHAR(40)   NOT NULL COMMENT '指标键，如 vibration/temperature/pressure/current/run_hours',
  metric_name   VARCHAR(50)   NOT NULL COMMENT '指标名称',
  metric_value  DECIMAL(12,2) NOT NULL,
  unit          VARCHAR(20)   DEFAULT NULL,
  collected_at  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_metric_device (device_id, metric_key)
) ENGINE=InnoDB COMMENT='设备运行参数（结构化数值数据）';

-- ---------- 工单 ----------
CREATE TABLE work_order (
  id             BIGINT       NOT NULL AUTO_INCREMENT,
  order_no       VARCHAR(32)  NOT NULL COMMENT '工单号',
  title          VARCHAR(120) NOT NULL,
  description    TEXT         NOT NULL COMMENT '故障描述',
  image_url      VARCHAR(255) DEFAULT NULL COMMENT '现场照片URL',
  device_id      BIGINT       NOT NULL,
  fault_type     VARCHAR(50)  DEFAULT NULL COMMENT '故障类型',
  urgency        VARCHAR(10)  NOT NULL DEFAULT '中' COMMENT '低/中/高',
  status         VARCHAR(20)  NOT NULL DEFAULT '待派单' COMMENT '待派单/待接单/维修中/待验收/已归档/已取消',
  reporter_id    BIGINT       NOT NULL,
  assignee_id    BIGINT       DEFAULT NULL,
  created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  assigned_at    DATETIME     DEFAULT NULL,
  accepted_at    DATETIME     DEFAULT NULL,
  completed_at   DATETIME     DEFAULT NULL,
  archived_at    DATETIME     DEFAULT NULL,
  repair_result  TEXT         DEFAULT NULL COMMENT '维修过程与结果',
  repair_hours   DECIMAL(6,2) DEFAULT NULL COMMENT '维修工时(小时)',
  cancel_reason  VARCHAR(255) DEFAULT NULL,
  satisfaction_score   TINYINT       DEFAULT NULL COMMENT '客户满意度评分(1-5星)',
  satisfaction_comment VARCHAR(255)  DEFAULT NULL COMMENT '客户满意度评价内容',
  rated_at             DATETIME      DEFAULT NULL COMMENT '满意度评价时间',
  updated_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  source_type    VARCHAR(20)  DEFAULT '报修' COMMENT '来源：报修/风险预警/预防性维护/计划保养',
  source_ref_id  BIGINT       DEFAULT NULL COMMENT '来源单据ID（如风险提醒ID）',
  source_label   VARCHAR(120) DEFAULT NULL COMMENT '来源说明',
  PRIMARY KEY (id),
  UNIQUE KEY uk_order_no (order_no),
  KEY idx_order_status (status),
  KEY idx_order_device (device_id),
  KEY idx_order_assignee (assignee_id),
  KEY idx_order_created (created_at)
) ENGINE=InnoDB COMMENT='运维工单';

CREATE TABLE work_order_log (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  order_id      BIGINT       NOT NULL,
  action        VARCHAR(30)  NOT NULL COMMENT 'CREATE/ASSIGN/ACCEPT/COMPLETE/ARCHIVE/CANCEL',
  operator_id   BIGINT       DEFAULT NULL,
  operator_name VARCHAR(50)  DEFAULT NULL,
  detail        VARCHAR(500) DEFAULT NULL,
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_log_order (order_id)
) ENGINE=InnoDB COMMENT='工单流转日志';

CREATE TABLE work_order_part (
  id          BIGINT       NOT NULL AUTO_INCREMENT,
  order_id    BIGINT       NOT NULL,
  part_id     BIGINT       NOT NULL,
  part_name   VARCHAR(80)  NOT NULL,
  quantity    INT          NOT NULL DEFAULT 1,
  unit_price  DECIMAL(10,2) NOT NULL DEFAULT 0,
  created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_order_part_order (order_id)
) ENGINE=InnoDB COMMENT='工单备件消耗';

-- ---------- 知识库 ----------
CREATE TABLE knowledge_doc (
  id          BIGINT       NOT NULL AUTO_INCREMENT,
  title       VARCHAR(150) NOT NULL,
  source_type VARCHAR(20)  NOT NULL DEFAULT '设备手册' COMMENT '设备手册/历史工单/专家经验',
  file_name   VARCHAR(150) DEFAULT NULL,
  content     LONGTEXT     NOT NULL,
  chunk_count INT          NOT NULL DEFAULT 0,
  indexed     TINYINT      NOT NULL DEFAULT 0 COMMENT '1已索引 0未索引',
  created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id)
) ENGINE=InnoDB COMMENT='知识文档（非结构化文本）';

CREATE TABLE knowledge_chunk (
  id          BIGINT       NOT NULL AUTO_INCREMENT,
  doc_id      BIGINT       NOT NULL,
  chunk_index INT          NOT NULL,
  content     TEXT         NOT NULL,
  char_count  INT          NOT NULL DEFAULT 0,
  created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_chunk_doc (doc_id)
) ENGINE=InnoDB COMMENT='知识切片';

-- ---------- AI 对话 ----------
CREATE TABLE ai_conversation (
  id         BIGINT       NOT NULL AUTO_INCREMENT,
  user_id    BIGINT       NOT NULL,
  order_id   BIGINT       DEFAULT NULL COMMENT '关联工单ID（工单AI诊断复盘归集用）',
  title      VARCHAR(120) NOT NULL DEFAULT '新对话',
  created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_conv_user (user_id),
  KEY idx_conv_order (order_id)
) ENGINE=InnoDB COMMENT='AI 诊断会话';

CREATE TABLE ai_message (
  id              BIGINT       NOT NULL AUTO_INCREMENT,
  conversation_id BIGINT       NOT NULL,
  role            VARCHAR(12)  NOT NULL COMMENT 'user/assistant',
  content         LONGTEXT     NOT NULL,
  citations       LONGTEXT     DEFAULT NULL COMMENT 'JSON 引用数组',
  rewritten_query VARCHAR(500) DEFAULT NULL,
  route           VARCHAR(300) DEFAULT NULL,
  duration_ms     INT          DEFAULT NULL,
  agent_trace     LONGTEXT     DEFAULT NULL COMMENT 'JSON Agent 协作轨迹（7 步状态机）',
  orchestration   LONGTEXT     DEFAULT NULL COMMENT 'JSON 编排摘要（反思轮次/降级/人工复核）',
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_msg_conv (conversation_id)
) ENGINE=InnoDB COMMENT='AI 诊断消息';

-- ---------- 规则预警 ----------
CREATE TABLE alert_rule (
  id          BIGINT        NOT NULL AUTO_INCREMENT,
  rule_code   VARCHAR(40)   NOT NULL COMMENT '规则编码',
  rule_name   VARCHAR(80)   NOT NULL COMMENT '规则名称',
  rule_type   VARCHAR(20)   NOT NULL DEFAULT 'metric' COMMENT 'metric=指标阈值 / maintenance=维保逾期 / run_hours=运行时长 / fault_freq=历史故障频率',
  metric_key  VARCHAR(40)   DEFAULT NULL COMMENT 'device_metric.metric_key',
  operator    VARCHAR(4)    NOT NULL DEFAULT '>' COMMENT '阈值比较符 > < >= <=',
  warn_value  DECIMAL(12,2) DEFAULT NULL COMMENT '警告阈值',
  crit_value  DECIMAL(12,2) DEFAULT NULL COMMENT '严重阈值',
  unit        VARCHAR(20)   DEFAULT NULL,
  enabled     TINYINT       NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  description VARCHAR(255)  DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rule_code (rule_code),
  KEY idx_rule_metric (metric_key)
) ENGINE=InnoDB COMMENT='预警规则';

CREATE TABLE alert_record (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  alert_no      VARCHAR(32)   NOT NULL COMMENT '预警编号',
  device_id     BIGINT        NOT NULL,
  device_name   VARCHAR(80)   NOT NULL,
  rule_code     VARCHAR(40)   NOT NULL,
  rule_name     VARCHAR(80)   NOT NULL,
  metric_key    VARCHAR(40)   DEFAULT NULL,
  metric_name   VARCHAR(50)   DEFAULT NULL,
  metric_value  DECIMAL(12,2) DEFAULT NULL COMMENT '触发时的指标值',
  unit          VARCHAR(20)   DEFAULT NULL,
  threshold     DECIMAL(12,2) DEFAULT NULL COMMENT '触发时命中的阈值',
  level         VARCHAR(10)   NOT NULL DEFAULT '警告' COMMENT '警告/严重',
  status        VARCHAR(10)   NOT NULL DEFAULT '未处理' COMMENT '未处理/已处理/已忽略',
  message       VARCHAR(255)  NOT NULL,
  triggered_at  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  handled_by    BIGINT        DEFAULT NULL,
  handler_name  VARCHAR(50)   DEFAULT NULL,
  handled_at    DATETIME      DEFAULT NULL,
  handle_note   VARCHAR(255)  DEFAULT NULL,
  created_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_alert_no (alert_no),
  KEY idx_alert_device (device_id),
  KEY idx_alert_status (status),
  KEY idx_alert_rule (rule_code, device_id)
) ENGINE=InnoDB COMMENT='预警记录';

-- ---------- 业务单号原子序列（并发工单上报防重号） ----------
CREATE TABLE IF NOT EXISTS biz_sequence (
  seq_key VARCHAR(64) NOT NULL COMMENT '序列键（如 WO20261224）',
  seq_val BIGINT      NOT NULL COMMENT '当前已分配序号',
  PRIMARY KEY (seq_key)
) ENGINE=InnoDB COMMENT='业务单号序列计数器';
-- ============================================================
-- 2026-12-24 晚：多租户隔离 + 跨部门协作 + 图谱三元组
-- （后端 SchemaUpgradeRunner 启动时会幂等执行同样的升级，这里保证 schema.sql 全新初始化也一致）
-- ============================================================
CREATE TABLE IF NOT EXISTS sys_tenant (
  id         BIGINT      NOT NULL AUTO_INCREMENT,
  code       VARCHAR(40) NOT NULL COMMENT '租户编码（登录时填写）',
  name       VARCHAR(80) NOT NULL,
  status     TINYINT     NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  created_at DATETIME    DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME    DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_tenant_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='租户（多租户隔离）';
INSERT IGNORE INTO sys_tenant (id, code, name, status) VALUES (1, 'default', '总厂（默认租户）', 1);

ALTER TABLE sys_user        ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id,
  DROP INDEX uk_user_username, ADD UNIQUE KEY uk_user_tenant_username (tenant_id, username), ADD KEY idx_sys_user_tenant (tenant_id);
ALTER TABLE device_category ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id,
  DROP INDEX uk_category_code, ADD UNIQUE KEY uk_category_tenant_code (tenant_id, code), ADD KEY idx_device_category_tenant (tenant_id);
ALTER TABLE device          ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id,
  DROP INDEX uk_device_no, ADD UNIQUE KEY uk_device_tenant_no (tenant_id, device_no), ADD KEY idx_device_tenant (tenant_id);
ALTER TABLE spare_part      ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id,
  DROP INDEX uk_part_no, ADD UNIQUE KEY uk_part_tenant_no (tenant_id, part_no), ADD KEY idx_spare_part_tenant (tenant_id);
ALTER TABLE device_metric   ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_device_metric_tenant (tenant_id);
ALTER TABLE work_order      ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_work_order_tenant (tenant_id);
ALTER TABLE work_order_log  ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_work_order_log_tenant (tenant_id);
ALTER TABLE work_order_part ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_work_order_part_tenant (tenant_id);
ALTER TABLE knowledge_doc   ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_knowledge_doc_tenant (tenant_id);
ALTER TABLE knowledge_chunk ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_knowledge_chunk_tenant (tenant_id);
ALTER TABLE ai_conversation ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_ai_conversation_tenant (tenant_id);
ALTER TABLE ai_message      ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_ai_message_tenant (tenant_id);
ALTER TABLE alert_rule      ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id,
  DROP INDEX uk_rule_code, ADD UNIQUE KEY uk_rule_tenant_code (tenant_id, rule_code), ADD KEY idx_alert_rule_tenant (tenant_id);
ALTER TABLE alert_record    ADD COLUMN tenant_id BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID' AFTER id, ADD KEY idx_alert_record_tenant (tenant_id);

CREATE TABLE IF NOT EXISTS work_order_collab (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id     BIGINT       NOT NULL DEFAULT 1,
  order_id      BIGINT       NOT NULL,
  dept_code     VARCHAR(40)  NOT NULL,
  dept_name     VARCHAR(80)  NOT NULL,
  task          VARCHAR(255) NOT NULL,
  contact       VARCHAR(64)  DEFAULT NULL,
  status        VARCHAR(16)  NOT NULL DEFAULT '待响应' COMMENT '待响应/处理中/已完成',
  note          VARCHAR(255) DEFAULT NULL,
  created_by    BIGINT       DEFAULT NULL,
  creator_name  VARCHAR(64)  DEFAULT NULL,
  created_at    DATETIME     DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  done_at       DATETIME     DEFAULT NULL,
  PRIMARY KEY (id),
  KEY idx_collab_tenant_order (tenant_id, order_id),
  KEY idx_collab_status (tenant_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工单跨部门协作/应急调度任务';

CREATE TABLE IF NOT EXISTS knowledge_triple (
  id         BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id  BIGINT       NOT NULL DEFAULT 1,
  doc_id     BIGINT       DEFAULT NULL,
  chunk_id   BIGINT       DEFAULT NULL,
  fault_name VARCHAR(100) NOT NULL,
  cause      VARCHAR(500) DEFAULT NULL,
  solution   VARCHAR(500) DEFAULT NULL,
  evidence   VARCHAR(500) DEFAULT NULL,
  method     VARCHAR(40)  DEFAULT 'llm',
  created_at DATETIME     DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_triple_tenant_fault (tenant_id, fault_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图谱三元组：故障-原因-维修方案（LLM 抽取）';

CREATE TABLE IF NOT EXISTS device_risk_alert (
  id           BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id    BIGINT       NOT NULL DEFAULT 1,
  risk_no      VARCHAR(40)  NOT NULL,
  device_id    BIGINT       NOT NULL,
  device_name  VARCHAR(100) NOT NULL,
  risk_level   VARCHAR(16)  NOT NULL COMMENT '高风险/紧急',
  risk_score   DECIMAL(6,2) NOT NULL,
  risk_window  VARCHAR(40)  DEFAULT NULL,
  factors_json TEXT         DEFAULT NULL,
  summary      VARCHAR(500) DEFAULT NULL,
  suggestion   VARCHAR(500) DEFAULT NULL,
  status       VARCHAR(16)  NOT NULL DEFAULT '未处理' COMMENT '未处理/已处理/已忽略',
  handled_by   BIGINT       DEFAULT NULL,
  handler_name VARCHAR(64)  DEFAULT NULL,
  handled_at   DATETIME     DEFAULT NULL,
  handle_note  VARCHAR(255) DEFAULT NULL,
  work_order_id BIGINT DEFAULT NULL,
  work_order_no VARCHAR(32) DEFAULT NULL,
  triggered_at DATETIME     NOT NULL,
  created_at   DATETIME     DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_risk_tenant_device (tenant_id, device_id),
  KEY idx_risk_tenant_status (tenant_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备潜在风险预测提醒';

-- ---------- P0：遥测时序 / 维保记录 / SLA / 值班 / 通知中心 ----------
CREATE TABLE IF NOT EXISTS device_telemetry (
  id           BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id    BIGINT       NOT NULL DEFAULT 1,
  device_id    BIGINT       NOT NULL,
  metric_key   VARCHAR(40)  NOT NULL,
  metric_name  VARCHAR(50)  NOT NULL,
  metric_value DECIMAL(12,2) NOT NULL,
  unit         VARCHAR(20)  DEFAULT NULL,
  source       VARCHAR(20)  DEFAULT 'simulator',
  collected_at DATETIME     NOT NULL,
  created_at   DATETIME     DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_tel_device_time (tenant_id, device_id, collected_at),
  KEY idx_tel_device_key_time (tenant_id, device_id, metric_key, collected_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备遥测时序数据';

CREATE TABLE IF NOT EXISTS device_maintenance_record (
  id                BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id         BIGINT       NOT NULL DEFAULT 1,
  record_no         VARCHAR(40)  NOT NULL,
  device_id         BIGINT       NOT NULL,
  maintenance_type  VARCHAR(20)  NOT NULL DEFAULT '保养' COMMENT '保养/点检/维修/换件',
  title             VARCHAR(120) NOT NULL,
  content           TEXT         DEFAULT NULL,
  technician_id     BIGINT       DEFAULT NULL,
  technician_name   VARCHAR(64)  DEFAULT NULL,
  cost              DECIMAL(10,2) DEFAULT 0,
  downtime_hours    DECIMAL(8,2) DEFAULT 0,
  maintenance_date  DATE         NOT NULL,
  next_due_date     DATE         DEFAULT NULL,
  linked_order_id   BIGINT       DEFAULT NULL,
  created_at        DATETIME     DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_maint_tenant_device (tenant_id, device_id, maintenance_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备维保记录';

CREATE TABLE IF NOT EXISTS sla_policy (
  id              BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id       BIGINT       NOT NULL DEFAULT 1,
  urgency         VARCHAR(8)   NOT NULL COMMENT '高/中/低',
  respond_minutes INT          NOT NULL COMMENT '响应时限（上报→接单，分钟）',
  resolve_minutes INT          NOT NULL COMMENT '解决时限（上报→完成，分钟）',
  enabled         TINYINT      NOT NULL DEFAULT 1,
  description     VARCHAR(200) DEFAULT NULL,
  updated_at      DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_sla_tenant_urgency (tenant_id, urgency)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工单SLA策略';

CREATE TABLE IF NOT EXISTS on_call_schedule (
  id          BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id   BIGINT       NOT NULL DEFAULT 1,
  shift_date  DATE         NOT NULL,
  shift_type  VARCHAR(12)  NOT NULL DEFAULT '全天' COMMENT '白班/夜班/全天',
  user_id     BIGINT       NOT NULL,
  user_name   VARCHAR(64)  NOT NULL,
  phone       VARCHAR(30)  DEFAULT NULL,
  remark      VARCHAR(200) DEFAULT NULL,
  created_at  DATETIME     DEFAULT CURRENT_TIMESTAMP,
  updated_at  DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_oncall_tenant_date_shift (tenant_id, shift_date, shift_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运维值班表';

CREATE TABLE IF NOT EXISTS notification (
  id         BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id  BIGINT       NOT NULL DEFAULT 1,
  user_id    BIGINT       NOT NULL,
  user_name  VARCHAR(64)  DEFAULT NULL,
  title      VARCHAR(160) NOT NULL,
  content    VARCHAR(1000) DEFAULT NULL,
  type       VARCHAR(20)  NOT NULL DEFAULT '系统' COMMENT 'SLA/风险/维保/工单/系统',
  level      VARCHAR(12)  NOT NULL DEFAULT '提示' COMMENT '提示/警告/严重',
  biz_type   VARCHAR(30)  DEFAULT NULL,
  biz_id     BIGINT       DEFAULT NULL,
  link       VARCHAR(200) DEFAULT NULL,
  dedup_key  VARCHAR(180) NOT NULL,
  status     VARCHAR(12)  NOT NULL DEFAULT '未读' COMMENT '未读/已读',
  created_at DATETIME     DEFAULT CURRENT_TIMESTAMP,
  read_at    DATETIME     DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_notif_tenant_dedup (tenant_id, dedup_key),
  KEY idx_notif_tenant_user (tenant_id, user_id, status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='统一通知中心';
-- ==================== P1：风险权重配置 / 误报反馈闭环 ====================
CREATE TABLE IF NOT EXISTS risk_model_config (
  id              BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id       BIGINT       NOT NULL DEFAULT 1,
  version         INT          NOT NULL DEFAULT 1,
  weights_json    VARCHAR(600) NOT NULL,
  thresholds_json VARCHAR(200) NOT NULL,
  remark          VARCHAR(255) DEFAULT NULL,
  updated_by      BIGINT       DEFAULT NULL,
  updater_name    VARCHAR(64)  DEFAULT NULL,
  created_at      DATETIME     DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_risk_cfg_tenant (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备风险评分模型权重与阈值配置';

CREATE TABLE IF NOT EXISTS risk_feedback (
  id             BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id      BIGINT       NOT NULL DEFAULT 1,
  alert_id       BIGINT       NOT NULL,
  risk_no        VARCHAR(40)  DEFAULT NULL,
  device_id      BIGINT       NOT NULL,
  device_name    VARCHAR(100) DEFAULT NULL,
  risk_level     VARCHAR(16)  DEFAULT NULL,
  risk_score     DECIMAL(6,2) DEFAULT NULL,
  action         VARCHAR(16)  NOT NULL COMMENT '处理/忽略',
  false_positive TINYINT      NOT NULL DEFAULT 0 COMMENT '1误报 0非误报',
  reason         VARCHAR(255) DEFAULT NULL,
  created_by     BIGINT       DEFAULT NULL,
  creator_name   VARCHAR(64)  DEFAULT NULL,
  created_at     DATETIME     DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_feedback_tenant_created (tenant_id, created_at),
  KEY idx_feedback_tenant_device (tenant_id, device_id),
  KEY idx_feedback_tenant_alert (tenant_id, alert_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='风险提醒处置反馈（误报反馈闭环）';

-- ==================== 2026-12-31：运维经验沉淀（P0）与反馈学习闭环（P1） ====================
-- 经验卡由工单归档自动生成；工程师补充根因/步骤，管理员或调度员审核后发布到知识库与图谱，并可回流训练样本池
CREATE TABLE IF NOT EXISTS ops_case (
  id                  BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id           BIGINT       NOT NULL DEFAULT 1,
  case_no             VARCHAR(40)  NOT NULL,
  order_id            BIGINT       DEFAULT NULL,
  order_no            VARCHAR(40)  DEFAULT NULL,
  title               VARCHAR(180) NOT NULL,
  device_id           BIGINT       DEFAULT NULL,
  device_name         VARCHAR(120) DEFAULT NULL,
  device_no           VARCHAR(60)  DEFAULT NULL,
  device_location     VARCHAR(120) DEFAULT NULL,
  fault_type          VARCHAR(60)  DEFAULT NULL,
  status              VARCHAR(20)  NOT NULL DEFAULT '待完善' COMMENT '待完善/待审核/已发布/已退回',
  symptom             TEXT         DEFAULT NULL COMMENT '故障现象',
  ai_conclusion       LONGTEXT     DEFAULT NULL COMMENT 'AI 诊断结论与依据（关联工单 AI 会话快照）',
  root_cause          TEXT         DEFAULT NULL COMMENT '实际根因（工程师确认）',
  repair_steps        TEXT         DEFAULT NULL COMMENT '排查与维修步骤',
  parts_used          VARCHAR(800) DEFAULT NULL COMMENT '更换备件明细',
  repair_hours        DECIMAL(6,2) DEFAULT NULL,
  downtime_hours      DECIMAL(6,2) DEFAULT NULL,
  satisfaction_score  TINYINT      DEFAULT NULL,
  satisfaction_comment VARCHAR(255) DEFAULT NULL,
  reusable_advice     TEXT         DEFAULT NULL COMMENT '可复用建议',
  kb_doc_id           BIGINT       DEFAULT NULL COMMENT '发布后写入的知识文档ID',
  published_at        DATETIME     DEFAULT NULL,
  created_by          BIGINT       DEFAULT NULL,
  creator_name        VARCHAR(64)  DEFAULT NULL,
  reviewed_by         BIGINT       DEFAULT NULL,
  reviewer_name       VARCHAR(64)  DEFAULT NULL,
  reviewed_at         DATETIME     DEFAULT NULL,
  review_note         VARCHAR(500) DEFAULT NULL,
  created_at          DATETIME     DEFAULT CURRENT_TIMESTAMP,
  updated_at          DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_ops_case_tenant_no (tenant_id, case_no),
  UNIQUE KEY uk_ops_case_tenant_order (tenant_id, order_id),
  KEY idx_ops_case_tenant_status (tenant_id, status),
  KEY idx_ops_case_tenant_device (tenant_id, device_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运维经验案例卡（工单复盘沉淀）';

CREATE TABLE IF NOT EXISTS ai_feedback (
  id               BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id        BIGINT       NOT NULL DEFAULT 1,
  message_id       BIGINT       NOT NULL COMMENT 'ai_message.id（assistant 消息）',
  conversation_id  BIGINT       DEFAULT NULL,
  user_id          BIGINT       NOT NULL,
  user_name        VARCHAR(64)  DEFAULT NULL,
  action           VARCHAR(16)  NOT NULL COMMENT '采纳/纠正/无用',
  reason_code      VARCHAR(40)  DEFAULT NULL COMMENT '回答有误/知识库无依据/答非所问/其他',
  corrected_answer LONGTEXT     DEFAULT NULL COMMENT '工程师纠正后的答案',
  note             VARCHAR(500) DEFAULT NULL,
  question         TEXT         DEFAULT NULL COMMENT '提问快照',
  answer           LONGTEXT     DEFAULT NULL COMMENT '原回答快照',
  created_at       DATETIME     DEFAULT CURRENT_TIMESTAMP,
  updated_at       DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_ai_feedback_msg_user (tenant_id, message_id, user_id),
  KEY idx_ai_feedback_tenant_created (tenant_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI 回答反馈（采纳/纠正/无用）';

CREATE TABLE IF NOT EXISTS learning_sample (
  id             BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id      BIGINT       NOT NULL DEFAULT 1,
  source_type    VARCHAR(30)  NOT NULL COMMENT 'ai_feedback/risk_feedback/ops_case',
  source_id      BIGINT       NOT NULL,
  sample_type    VARCHAR(20)  NOT NULL COMMENT 'sft/refusal/risk/negative',
  question       TEXT         DEFAULT NULL,
  answer         LONGTEXT     DEFAULT NULL,
  label          VARCHAR(40)  DEFAULT NULL,
  meta_json      TEXT         DEFAULT NULL,
  status         VARCHAR(20)  NOT NULL DEFAULT '待审核' COMMENT '待审核/已采纳/已驳回',
  review_note    VARCHAR(500) DEFAULT NULL,
  reviewed_by    BIGINT       DEFAULT NULL,
  reviewer_name  VARCHAR(64)  DEFAULT NULL,
  reviewed_at    DATETIME     DEFAULT NULL,
  exported_at    DATETIME     DEFAULT NULL,
  export_batch   VARCHAR(64)  DEFAULT NULL,
  created_at     DATETIME     DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_sample_source (tenant_id, source_type, source_id, sample_type),
  KEY idx_sample_tenant_type_status (tenant_id, sample_type, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='待训练样本池（反馈/经验 → SFT/拒答/风险校准）';

CREATE TABLE IF NOT EXISTS model_iteration (
  id               BIGINT       NOT NULL AUTO_INCREMENT,
  tenant_id        BIGINT       NOT NULL DEFAULT 1,
  version          VARCHAR(60)  NOT NULL,
  name             VARCHAR(120) NOT NULL,
  model_type       VARCHAR(20)  NOT NULL DEFAULT 'LLM' COMMENT 'LLM/Embedding/Risk',
  base_model       VARCHAR(120) DEFAULT NULL,
  model_path       VARCHAR(255) DEFAULT NULL,
  sample_count     INT          NOT NULL DEFAULT 0,
  metrics_json     TEXT         DEFAULT NULL COMMENT '评测指标 JSON',
  notes            TEXT         DEFAULT NULL,
  status           VARCHAR(20)  NOT NULL DEFAULT '草稿' COMMENT '草稿/评测中/待发布/已发布/已停用',
  is_active        TINYINT      NOT NULL DEFAULT 0 COMMENT '1当前生效 0历史',
  created_by       BIGINT       DEFAULT NULL,
  creator_name     VARCHAR(64)  DEFAULT NULL,
  reviewed_by      BIGINT       DEFAULT NULL,
  reviewer_name    VARCHAR(64)  DEFAULT NULL,
  reviewed_at      DATETIME     DEFAULT NULL,
  review_note      VARCHAR(500) DEFAULT NULL,
  publish_note     VARCHAR(500) DEFAULT NULL,
  published_by     BIGINT       DEFAULT NULL,
  publisher_name   VARCHAR(64)  DEFAULT NULL,
  published_at     DATETIME     DEFAULT NULL,
  activated_at     DATETIME     DEFAULT NULL,
  deactivated_at   DATETIME     DEFAULT NULL,
  created_at       DATETIME     DEFAULT CURRENT_TIMESTAMP,
  updated_at       DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_iter_tenant_version (tenant_id, version),
  KEY idx_iter_tenant_active (tenant_id, is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型迭代版本与发布/回滚台账';
