package com.cup.aiops.common;

/**
 * 多租户上下文：由 AuthInterceptor 从 JWT 解析写入，MyBatis-Plus 租户插件与各 Service 读取。
 * 定时任务（如预警评估）逐租户切换；无上下文时默认租户 1（默认租户，兼容旧数据与无租户调用）。
 */
public class TenantContext {

    public static final long DEFAULT_TENANT_ID = 1L;

    private static final ThreadLocal<Long> HOLDER = new ThreadLocal<>();

    public static void set(Long tenantId) {
        HOLDER.set(tenantId == null ? DEFAULT_TENANT_ID : tenantId);
    }

    public static long get() {
        Long id = HOLDER.get();
        return id == null ? DEFAULT_TENANT_ID : id;
    }

    public static Long getNullable() {
        return HOLDER.get();
    }

    public static void clear() {
        HOLDER.remove();
    }
}