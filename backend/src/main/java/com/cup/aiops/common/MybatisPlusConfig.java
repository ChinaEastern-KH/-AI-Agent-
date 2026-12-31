package com.cup.aiops.common;

import com.baomidou.mybatisplus.annotation.DbType;
import com.baomidou.mybatisplus.extension.plugins.MybatisPlusInterceptor;
import com.baomidou.mybatisplus.extension.plugins.handler.TenantLineHandler;
import com.baomidou.mybatisplus.extension.plugins.inner.PaginationInnerInterceptor;
import com.baomidou.mybatisplus.extension.plugins.inner.TenantLineInnerInterceptor;
import net.sf.jsqlparser.expression.Expression;
import net.sf.jsqlparser.expression.LongValue;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.Set;

@Configuration
public class MybatisPlusConfig {

    /** 带 tenant_id 列的业务表：由租户插件自动追加 WHERE tenant_id = ? 并在 INSERT 时写入 tenant_id */
    private static final Set<String> TENANT_TABLES = Set.of(
            "sys_user", "device_category", "device", "spare_part", "device_metric",
            "work_order", "work_order_log", "work_order_part",
            "knowledge_doc", "knowledge_chunk", "ai_conversation", "ai_message",
            "alert_rule", "alert_record", "device_risk_alert", "work_order_collab", "knowledge_triple",
            "device_telemetry", "device_maintenance_record", "sla_policy", "on_call_schedule", "notification",
            "risk_model_config", "risk_feedback", "ops_case", "ai_feedback", "learning_sample", "model_iteration"
    );

    @Bean
    public MybatisPlusInterceptor mybatisPlusInterceptor() {
        MybatisPlusInterceptor interceptor = new MybatisPlusInterceptor();
        // 多租户：必须在分页插件之前注册
        TenantLineInnerInterceptor tenant = new TenantLineInnerInterceptor(new TenantLineHandler() {
            @Override
            public Expression getTenantId() {
                return new LongValue(TenantContext.get());
            }

            @Override
            public String getTenantIdColumn() {
                return "tenant_id";
            }

            @Override
            public boolean ignoreTable(String tableName) {
                if (tableName == null) return true;
                String t = tableName.replace("`", "").toLowerCase();
                // 平台级表（租户、角色字典、用户角色关联、单号序列）不隔离；不在白名单中的表也忽略
                return !TENANT_TABLES.contains(t);
            }
        });
        interceptor.addInnerInterceptor(tenant);
        interceptor.addInnerInterceptor(new PaginationInnerInterceptor(DbType.MYSQL));
        return interceptor;
    }
}