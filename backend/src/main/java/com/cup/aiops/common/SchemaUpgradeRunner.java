package com.cup.aiops.common;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * 轻量数据库结构升级器：
 * 对已有 ai_ops 数据库，在后端启动时自动补齐新增列与新预警规则，避免老库升级后报错。
 * 所有操作幂等，可重复执行。
 */
@Slf4j
@Component
@Order(1)
@RequiredArgsConstructor
public class SchemaUpgradeRunner implements ApplicationRunner {

    private final JdbcTemplate jdbcTemplate;

    @Override
    public void run(ApplicationArguments args) {
        try {
            ensureColumn("work_order", "satisfaction_score", "TINYINT DEFAULT NULL COMMENT '客户满意度评分(1-5星)' AFTER cancel_reason");
            ensureColumn("work_order", "satisfaction_comment", "VARCHAR(255) DEFAULT NULL COMMENT '客户满意度评价内容' AFTER satisfaction_score");
            ensureColumn("work_order", "rated_at", "DATETIME DEFAULT NULL COMMENT '满意度评价时间' AFTER satisfaction_comment");
            jdbcTemplate.execute("CREATE TABLE IF NOT EXISTS biz_sequence (seq_key VARCHAR(64) NOT NULL PRIMARY KEY, seq_val BIGINT NOT NULL) ENGINE=InnoDB COMMENT='业务单号序列计数器'");

            jdbcTemplate.update("INSERT IGNORE INTO alert_rule (rule_code, rule_name, rule_type, metric_key, operator, warn_value, crit_value, unit, enabled, description) VALUES "
                    + "('RUN_HOURS_HIGH', '累计运行时长预警', 'run_hours', 'run_hours', '>=', 16000.00, 20000.00, 'h', 1, '设备累计运行时长 ≥ 16000h 警告（需重点保养），≥ 20000h 严重（建议大修）'), "
                    + "('FAULT_FREQ_30D', '近30天故障频发', 'fault_freq', 'fault_count_30d', '>=', 8.00, 12.00, '次', 1, '近 30 天非取消工单数 ≥ 8 次警告（频繁故障，建议预防性检修），≥ 12 次严重')");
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
}
