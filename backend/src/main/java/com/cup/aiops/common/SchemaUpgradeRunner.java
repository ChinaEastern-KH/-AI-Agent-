package com.cup.aiops.common;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.util.List;

/**
 * 轻量数据库结构升级器（幂等，可重复执行）：
 * 1) 满意度字段、工单号序列、2 条新预警规则（2026-12-24 白天）；
 * 2) 多租户：sys_tenant 表、业务表 tenant_id 列、唯一索引改为 (tenant_id, 业务键)；
 * 3) 跨部门协作 work_order_collab、知识图谱三元组 knowledge_triple（2026-12-24 晚）。
 */
@Slf4j
@Component
@Order(1)
@RequiredArgsConstructor
public class SchemaUpgradeRunner implements ApplicationRunner {

    private final JdbcTemplate jdbcTemplate;

    /** 需要 tenant_id 的业务表（含 sys_user；平台表 sys_role / sys_user_role / sys_tenant / biz_sequence 不隔离） */
    private static final List<String> TENANT_TABLES = List.of(
            "sys_user", "device_category", "device", "spare_part", "device_metric",
            "work_order", "work_order_log", "work_order_part",
            "knowledge_doc", "knowledge_chunk", "ai_conversation", "ai_message",
            "alert_rule", "alert_record"
    );

    @Override
    public void run(ApplicationArguments args) {
        try {
            // ---------- 2026-12-24 白天：满意度 / 序列 / 新规则 ----------
            ensureColumn("work_order", "satisfaction_score", "TINYINT DEFAULT NULL COMMENT '客户满意度评分(1-5星)' AFTER cancel_reason");
            ensureColumn("work_order", "satisfaction_comment", "VARCHAR(255) DEFAULT NULL COMMENT '客户满意度评价内容' AFTER satisfaction_score");
            ensureColumn("work_order", "rated_at", "DATETIME DEFAULT NULL COMMENT '满意度评价时间' AFTER satisfaction_comment");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS biz_sequence (seq_key VARCHAR(64) NOT NULL PRIMARY KEY, seq_val BIGINT NOT NULL) ENGINE=InnoDB COMMENT='业务单号序列计数器'");

            // ---------- 2026-12-24 晚：多租户 ----------
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS sys_tenant ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "code VARCHAR(40) NOT NULL, name VARCHAR(80) NOT NULL,"
                    + "status TINYINT NOT NULL DEFAULT 1 COMMENT '1启用 0停用',"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "UNIQUE KEY uk_tenant_code (code)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='租户（多租户隔离）'");
            jdbcTemplate.update("INSERT IGNORE INTO sys_tenant (id, code, name, status) VALUES (1, 'default', '总厂（默认租户）', 1)");

            for (String t : TENANT_TABLES) {
                ensureColumn(t, "tenant_id", "BIGINT NOT NULL DEFAULT 1 COMMENT '租户ID（多租户隔离）'");
            }
            // 唯一索引改为租户内唯一，允许不同租户使用相同用户名 / 设备编号 / 备件号 / 类别编码 / 规则编码
            migrateUniqueIndex("sys_user", "uk_user_username", "uk_user_tenant_username", "username");
            migrateUniqueIndex("device", "uk_device_no", "uk_device_tenant_no", "device_no");
            migrateUniqueIndex("spare_part", "uk_part_no", "uk_part_tenant_no", "part_no");
            migrateUniqueIndex("device_category", "uk_category_code", "uk_category_tenant_code", "code");
            migrateUniqueIndex("alert_rule", "uk_rule_code", "uk_rule_tenant_code", "rule_code");
            for (String t : TENANT_TABLES) {
                ensureIndex(t, "idx_" + t + "_tenant", "tenant_id");
            }

            // ---------- 2026-12-24 晚：跨部门协作 + 图谱三元组 ----------
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS work_order_collab ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "order_id BIGINT NOT NULL,"
                    + "dept_code VARCHAR(40) NOT NULL, dept_name VARCHAR(80) NOT NULL,"
                    + "task VARCHAR(255) NOT NULL, contact VARCHAR(64) DEFAULT NULL,"
                    + "status VARCHAR(16) NOT NULL DEFAULT '待响应' COMMENT '待响应/处理中/已完成',"
                    + "note VARCHAR(255) DEFAULT NULL,"
                    + "created_by BIGINT DEFAULT NULL, creator_name VARCHAR(64) DEFAULT NULL,"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "done_at DATETIME DEFAULT NULL,"
                    + "KEY idx_collab_tenant_order (tenant_id, order_id), KEY idx_collab_status (tenant_id, status)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工单跨部门协作/应急调度任务'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS knowledge_triple ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "doc_id BIGINT DEFAULT NULL, chunk_id BIGINT DEFAULT NULL,"
                    + "fault_name VARCHAR(100) NOT NULL,"
                    + "cause VARCHAR(500) DEFAULT NULL, solution VARCHAR(500) DEFAULT NULL, evidence VARCHAR(500) DEFAULT NULL,"
                    + "method VARCHAR(40) DEFAULT 'llm', created_at DATETIME DEFAULT CURRENT_TIMESTAMP,"
                    + "KEY idx_triple_tenant_fault (tenant_id, fault_name)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图谱三元组：故障-原因-维修方案（LLM 抽取）'");

            // ---------- 2026-12-31：设备风险预测提醒（独立于阈值规则预警） ----------
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS device_risk_alert ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "risk_no VARCHAR(40) NOT NULL,"
                    + "device_id BIGINT NOT NULL, device_name VARCHAR(100) NOT NULL,"
                    + "risk_level VARCHAR(16) NOT NULL COMMENT '高风险/紧急',"
                    + "risk_score DECIMAL(6,2) NOT NULL,"
                    + "risk_window VARCHAR(40) DEFAULT NULL,"
                    + "factors_json TEXT DEFAULT NULL,"
                    + "summary VARCHAR(500) DEFAULT NULL,"
                    + "suggestion VARCHAR(500) DEFAULT NULL,"
                    + "status VARCHAR(16) NOT NULL DEFAULT '未处理' COMMENT '未处理/已处理/已忽略',"
                    + "handled_by BIGINT DEFAULT NULL, handler_name VARCHAR(64) DEFAULT NULL,"
                    + "handled_at DATETIME DEFAULT NULL, handle_note VARCHAR(255) DEFAULT NULL,"
                    + "triggered_at DATETIME NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP,"
                    + "KEY idx_risk_tenant_device (tenant_id, device_id), KEY idx_risk_tenant_status (tenant_id, status)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备潜在风险预测提醒'");

            // ---------- 2026-12-31 P0：遥测时序 / 维保记录 / 工单来源 / SLA / 值班 / 通知中心 ----------
            ensureColumn("work_order", "source_type", "VARCHAR(20) DEFAULT '报修' COMMENT '来源：报修/风险预警/预防性维护/计划保养' AFTER rated_at");
            ensureColumn("work_order", "source_ref_id", "BIGINT DEFAULT NULL COMMENT '来源单据ID（如风险提醒ID） AFTER source_type'");
            ensureColumn("work_order", "source_label", "VARCHAR(120) DEFAULT NULL COMMENT '来源说明 AFTER source_ref_id'");
            ensureColumn("device_risk_alert", "work_order_id", "BIGINT DEFAULT NULL COMMENT '已转预防性工单ID' AFTER handle_note");
            ensureColumn("device_risk_alert", "work_order_no", "VARCHAR(32) DEFAULT NULL COMMENT '已转预防性工单号' AFTER work_order_id");

            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS device_telemetry ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "device_id BIGINT NOT NULL,"
                    + "metric_key VARCHAR(40) NOT NULL,"
                    + "metric_name VARCHAR(50) NOT NULL,"
                    + "metric_value DECIMAL(12,2) NOT NULL,"
                    + "unit VARCHAR(20) DEFAULT NULL,"
                    + "source VARCHAR(20) DEFAULT 'simulator',"
                    + "collected_at DATETIME NOT NULL,"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP,"
                    + "KEY idx_tel_device_time (tenant_id, device_id, collected_at),"
                    + "KEY idx_tel_device_key_time (tenant_id, device_id, metric_key, collected_at)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备遥测时序数据'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS device_maintenance_record ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "record_no VARCHAR(40) NOT NULL,"
                    + "device_id BIGINT NOT NULL,"
                    + "maintenance_type VARCHAR(20) NOT NULL DEFAULT '保养' COMMENT '保养/点检/维修/换件',"
                    + "title VARCHAR(120) NOT NULL, content TEXT DEFAULT NULL,"
                    + "technician_id BIGINT DEFAULT NULL, technician_name VARCHAR(64) DEFAULT NULL,"
                    + "cost DECIMAL(10,2) DEFAULT 0, downtime_hours DECIMAL(8,2) DEFAULT 0,"
                    + "maintenance_date DATE NOT NULL, next_due_date DATE DEFAULT NULL,"
                    + "linked_order_id BIGINT DEFAULT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP,"
                    + "KEY idx_maint_tenant_device (tenant_id, device_id, maintenance_date)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备维保记录'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS sla_policy ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "urgency VARCHAR(8) NOT NULL COMMENT '高/中/低',"
                    + "respond_minutes INT NOT NULL COMMENT '响应时限（上报→接单，分钟）',"
                    + "resolve_minutes INT NOT NULL COMMENT '解决时限（上报→完成，分钟）',"
                    + "enabled TINYINT NOT NULL DEFAULT 1, description VARCHAR(200) DEFAULT NULL,"
                    + "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "UNIQUE KEY uk_sla_tenant_urgency (tenant_id, urgency)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工单SLA策略'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS on_call_schedule ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "shift_date DATE NOT NULL, shift_type VARCHAR(12) NOT NULL DEFAULT '全天' COMMENT '白班/夜班/全天',"
                    + "user_id BIGINT NOT NULL, user_name VARCHAR(64) NOT NULL, phone VARCHAR(30) DEFAULT NULL,"
                    + "remark VARCHAR(200) DEFAULT NULL,"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "UNIQUE KEY uk_oncall_tenant_date_shift (tenant_id, shift_date, shift_type)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运维值班表'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS notification ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "user_id BIGINT NOT NULL, user_name VARCHAR(64) DEFAULT NULL,"
                    + "title VARCHAR(160) NOT NULL, content VARCHAR(1000) DEFAULT NULL,"
                    + "type VARCHAR(20) NOT NULL DEFAULT '系统' COMMENT 'SLA/风险/维保/工单/系统',"
                    + "level VARCHAR(12) NOT NULL DEFAULT '提示' COMMENT '提示/警告/严重',"
                    + "biz_type VARCHAR(30) DEFAULT NULL, biz_id BIGINT DEFAULT NULL, link VARCHAR(200) DEFAULT NULL,"
                    + "dedup_key VARCHAR(180) NOT NULL, status VARCHAR(12) NOT NULL DEFAULT '未读' COMMENT '未读/已读',"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, read_at DATETIME DEFAULT NULL,"
                    + "UNIQUE KEY uk_notif_tenant_dedup (tenant_id, dedup_key),"
                    + "KEY idx_notif_tenant_user (tenant_id, user_id, status, created_at)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='统一通知中心'");
            jdbcTemplate.update("INSERT IGNORE INTO sla_policy (tenant_id, urgency, respond_minutes, resolve_minutes, enabled, description) VALUES "
                    + "(1, '高', 15, 120, 1, '紧急/高风险：15 分钟内接单，2 小时内完成'), "
                    + "(1, '中', 60, 480, 1, '一般故障：1 小时内接单，8 小时内完成'), "
                    + "(1, '低', 240, 1440, 1, '低优先级：4 小时内接单，24 小时内完成')");

            // ---------- 2026-12-31 P1：风险权重配置 / 误报反馈闭环 ----------
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS risk_model_config ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "version INT NOT NULL DEFAULT 1,"
                    + "weights_json VARCHAR(600) NOT NULL,"
                    + "thresholds_json VARCHAR(200) NOT NULL,"
                    + "remark VARCHAR(255) DEFAULT NULL,"
                    + "updated_by BIGINT DEFAULT NULL, updater_name VARCHAR(64) DEFAULT NULL,"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "UNIQUE KEY uk_risk_cfg_tenant (tenant_id)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='设备风险评分模型权重与阈值配置'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS risk_feedback ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "alert_id BIGINT NOT NULL, risk_no VARCHAR(40) DEFAULT NULL,"
                    + "device_id BIGINT NOT NULL, device_name VARCHAR(100) DEFAULT NULL,"
                    + "risk_level VARCHAR(16) DEFAULT NULL, risk_score DECIMAL(6,2) DEFAULT NULL,"
                    + "action VARCHAR(16) NOT NULL COMMENT '处理/忽略',"
                    + "false_positive TINYINT NOT NULL DEFAULT 0 COMMENT '1误报 0非误报',"
                    + "reason VARCHAR(255) DEFAULT NULL,"
                    + "created_by BIGINT DEFAULT NULL, creator_name VARCHAR(64) DEFAULT NULL,"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP,"
                    + "KEY idx_feedback_tenant_created (tenant_id, created_at),"
                    + "KEY idx_feedback_tenant_device (tenant_id, device_id),"
                    + "KEY idx_feedback_tenant_alert (tenant_id, alert_id)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='风险提醒处置反馈（误报反馈闭环）'");
            // 2026-12-31：Agent 协作轨迹随对话消息持久化，重新打开历史会话仍能回看多 Agent 编排过程
            ensureColumn("ai_message", "agent_trace", "LONGTEXT DEFAULT NULL COMMENT 'JSON Agent 协作轨迹（7 步状态机）' AFTER duration_ms");
            ensureColumn("ai_message", "orchestration", "LONGTEXT DEFAULT NULL COMMENT 'JSON 编排摘要（反思轮次/降级/人工复核）' AFTER agent_trace");
            // 2026-12-31：AI 会话可关联工单，归档时把当时的 AI 诊断结论沉淀进运维经验卡
            ensureColumn("ai_conversation", "order_id", "BIGINT DEFAULT NULL COMMENT '关联工单ID（工单AI诊断复盘归集用）' AFTER user_id");
            ensureIndex("ai_conversation", "idx_conv_order", "order_id");

            // ---------- 2026-12-31：运维经验沉淀（P0）与反馈学习闭环（P1） ----------
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS ops_case ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1,"
                    + "case_no VARCHAR(40) NOT NULL, order_id BIGINT DEFAULT NULL, order_no VARCHAR(40) DEFAULT NULL,"
                    + "title VARCHAR(180) NOT NULL, device_id BIGINT DEFAULT NULL, device_name VARCHAR(120) DEFAULT NULL,"
                    + "device_no VARCHAR(60) DEFAULT NULL, device_location VARCHAR(120) DEFAULT NULL, fault_type VARCHAR(60) DEFAULT NULL,"
                    + "status VARCHAR(20) NOT NULL DEFAULT '待完善' COMMENT '待完善/待审核/已发布/已退回',"
                    + "symptom TEXT DEFAULT NULL COMMENT '故障现象', ai_conclusion LONGTEXT DEFAULT NULL COMMENT 'AI 诊断结论与依据（关联工单 AI 会话快照）',"
                    + "root_cause TEXT DEFAULT NULL COMMENT '实际根因（工程师确认）', repair_steps TEXT DEFAULT NULL COMMENT '排查与维修步骤',"
                    + "parts_used VARCHAR(800) DEFAULT NULL COMMENT '更换备件明细', repair_hours DECIMAL(6,2) DEFAULT NULL, downtime_hours DECIMAL(6,2) DEFAULT NULL,"
                    + "satisfaction_score TINYINT DEFAULT NULL, satisfaction_comment VARCHAR(255) DEFAULT NULL,"
                    + "reusable_advice TEXT DEFAULT NULL COMMENT '可复用建议', kb_doc_id BIGINT DEFAULT NULL COMMENT '发布后写入的知识文档ID', published_at DATETIME DEFAULT NULL,"
                    + "created_by BIGINT DEFAULT NULL, creator_name VARCHAR(64) DEFAULT NULL,"
                    + "reviewed_by BIGINT DEFAULT NULL, reviewer_name VARCHAR(64) DEFAULT NULL, reviewed_at DATETIME DEFAULT NULL, review_note VARCHAR(500) DEFAULT NULL,"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "UNIQUE KEY uk_ops_case_tenant_no (tenant_id, case_no), UNIQUE KEY uk_ops_case_tenant_order (tenant_id, order_id),"
                    + "KEY idx_ops_case_tenant_status (tenant_id, status), KEY idx_ops_case_tenant_device (tenant_id, device_id)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运维经验案例卡（工单复盘沉淀）'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS ai_feedback ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1, message_id BIGINT NOT NULL COMMENT 'ai_message.id（assistant 消息）',"
                    + "conversation_id BIGINT DEFAULT NULL, user_id BIGINT NOT NULL, user_name VARCHAR(64) DEFAULT NULL,"
                    + "action VARCHAR(16) NOT NULL COMMENT '采纳/纠正/无用', reason_code VARCHAR(40) DEFAULT NULL COMMENT '回答有误/知识库无依据/答非所问/其他',"
                    + "corrected_answer LONGTEXT DEFAULT NULL COMMENT '工程师纠正后的答案', note VARCHAR(500) DEFAULT NULL,"
                    + "question TEXT DEFAULT NULL COMMENT '提问快照', answer LONGTEXT DEFAULT NULL COMMENT '原回答快照',"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "UNIQUE KEY uk_ai_feedback_msg_user (tenant_id, message_id, user_id), KEY idx_ai_feedback_tenant_created (tenant_id, created_at)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI 回答反馈（采纳/纠正/无用）'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS learning_sample ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1, source_type VARCHAR(30) NOT NULL COMMENT 'ai_feedback/risk_feedback/ops_case',"
                    + "source_id BIGINT NOT NULL, sample_type VARCHAR(20) NOT NULL COMMENT 'sft/refusal/risk/negative',"
                    + "question TEXT DEFAULT NULL, answer LONGTEXT DEFAULT NULL, label VARCHAR(40) DEFAULT NULL, meta_json TEXT DEFAULT NULL,"
                    + "status VARCHAR(20) NOT NULL DEFAULT '待审核' COMMENT '待审核/已采纳/已驳回',"
                    + "review_note VARCHAR(500) DEFAULT NULL, reviewed_by BIGINT DEFAULT NULL, reviewer_name VARCHAR(64) DEFAULT NULL, reviewed_at DATETIME DEFAULT NULL,"
                    + "exported_at DATETIME DEFAULT NULL, export_batch VARCHAR(64) DEFAULT NULL,"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "UNIQUE KEY uk_sample_source (tenant_id, source_type, source_id, sample_type),"
                    + "KEY idx_sample_tenant_type_status (tenant_id, sample_type, status)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='待训练样本池（反馈/经验 → SFT/拒答/风险校准）'");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS model_iteration ("
                    + "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                    + "tenant_id BIGINT NOT NULL DEFAULT 1, version VARCHAR(60) NOT NULL, name VARCHAR(120) NOT NULL,"
                    + "model_type VARCHAR(20) NOT NULL DEFAULT 'LLM' COMMENT 'LLM/Embedding/Risk', base_model VARCHAR(120) DEFAULT NULL,"
                    + "model_path VARCHAR(255) DEFAULT NULL, sample_count INT NOT NULL DEFAULT 0, metrics_json TEXT DEFAULT NULL COMMENT '评测指标 JSON',"
                    + "notes TEXT DEFAULT NULL, status VARCHAR(20) NOT NULL DEFAULT '草稿' COMMENT '草稿/评测中/待发布/已发布/已停用',"
                    + "is_active TINYINT NOT NULL DEFAULT 0 COMMENT '1当前生效 0历史',"
                    + "created_by BIGINT DEFAULT NULL, creator_name VARCHAR(64) DEFAULT NULL,"
                    + "reviewed_by BIGINT DEFAULT NULL, reviewer_name VARCHAR(64) DEFAULT NULL, reviewed_at DATETIME DEFAULT NULL,"
                    + "review_note VARCHAR(500) DEFAULT NULL, publish_note VARCHAR(500) DEFAULT NULL,"
                    + "published_by BIGINT DEFAULT NULL, publisher_name VARCHAR(64) DEFAULT NULL,"
                    + "published_at DATETIME DEFAULT NULL, activated_at DATETIME DEFAULT NULL, deactivated_at DATETIME DEFAULT NULL,"
                    + "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                    + "UNIQUE KEY uk_iter_tenant_version (tenant_id, version), KEY idx_iter_tenant_active (tenant_id, is_active)"
                    + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型迭代版本与发布/回滚台账'");

            // ---------- 预警规则种子（按租户默认 1；新租户由 TenantService 复制） ----------
            jdbcTemplate.update("INSERT IGNORE INTO alert_rule (tenant_id, rule_code, rule_name, rule_type, metric_key, operator, warn_value, crit_value, unit, enabled, description) VALUES "
                    + "(1, 'RUN_HOURS_HIGH', '累计运行时长预警', 'run_hours', 'run_hours', '>=', 16000.00, 20000.00, 'h', 1, '设备累计运行时长 ≥ 16000h 警告（需重点保养），≥ 20000h 严重（建议大修）'), "
                    + "(1, 'FAULT_FREQ_30D', '近30天故障频发', 'fault_freq', 'fault_count_30d', '>=', 8.00, 12.00, '次', 1, '近 30 天非取消工单数 ≥ 8 次警告（频繁故障，建议预防性检修），≥ 12 次严重')");
            // 兼容尚未写入 tenant_id 的旧规则（理论上默认值已覆盖）
            jdbcTemplate.update("UPDATE alert_rule SET tenant_id = 1 WHERE tenant_id IS NULL");
        } catch (Exception e) {
            log.warn("数据库结构自动升级检查未完成（如表尚未初始化请先执行 init-db.ps1）：{}", e.getMessage());
        }
    }

    private void ensureColumn(String table, String column, String ddlDef) {
        try {
            Integer cnt = jdbcTemplate.queryForObject(
                    "SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? AND COLUMN_NAME = ?",
                    Integer.class, table, column);
            if (cnt != null && cnt == 0) {
                jdbcTemplate.execute("ALTER TABLE " + table + " ADD COLUMN " + column + " " + ddlDef);
                log.info("已自动添加字段：{}.{}", table, column);
            }
        } catch (Exception e) {
            log.warn("检查/添加字段 {}.{} 失败：{}", table, column, e.getMessage());
        }
    }

    private boolean indexExists(String table, String indexName) {
        Integer cnt = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? AND INDEX_NAME = ?",
                Integer.class, table, indexName);
        return cnt != null && cnt > 0;
    }

    private void ensureIndex(String table, String indexName, String column) {
        try {
            if (!indexExists(table, indexName)) {
                jdbcTemplate.execute("ALTER TABLE " + table + " ADD INDEX " + indexName + " (" + column + ")");
            }
        } catch (Exception e) {
            log.warn("创建索引 {}.{} 失败：{}", table, indexName, e.getMessage());
        }
    }

    /**
     * 把全局唯一索引 oldIndex 迁移为 (tenant_id, column) 复合唯一索引 newIndex：
     * 仅当旧索引存在时删除，仅当新索引不存在时创建；可重复执行。
     */
    private void migrateUniqueIndex(String table, String oldIndex, String newIndex, String column) {
        try {
            if (indexExists(table, oldIndex)) {
                jdbcTemplate.execute("ALTER TABLE " + table + " DROP INDEX " + oldIndex);
                log.info("已移除全局唯一索引 {}.{}（改为租户内唯一）", table, oldIndex);
            }
            if (!indexExists(table, newIndex)) {
                jdbcTemplate.execute("ALTER TABLE " + table + " ADD UNIQUE KEY " + newIndex + " (tenant_id, " + column + ")");
                log.info("已创建租户内唯一索引 {}.{} (tenant_id, {})", table, newIndex, column);
            }
        } catch (Exception e) {
            log.warn("迁移唯一索引 {}.{} 失败：{}", table, oldIndex, e.getMessage());
        }
    }
}