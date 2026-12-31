package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.entity.SysTenant;
import com.cup.aiops.mapper.SysTenantMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * 多租户管理：租户列表（跨租户统计用 JdbcTemplate 绕过租户插件）、创建租户（初始化设备类别 / 17 条预警规则 /
 * 租户管理员账号）、启用停用。业务数据隔离由 MyBatis-Plus TenantLineInnerInterceptor 自动完成。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class TenantService {

    private static final Pattern CODE_PATTERN = Pattern.compile("^[a-z0-9][a-z0-9_-]{1,29}$");

    private final SysTenantMapper tenantMapper;
    private final JdbcTemplate jdbcTemplate;
    private final PasswordEncoder passwordEncoder;

    public List<Map<String, Object>> list() {
        return jdbcTemplate.queryForList(
                "SELECT t.id, t.code, t.name, t.status, t.created_at AS createdAt, t.updated_at AS updatedAt, "
                        + "(SELECT COUNT(*) FROM sys_user u WHERE u.tenant_id = t.id) AS userCount, "
                        + "(SELECT COUNT(*) FROM device d WHERE d.tenant_id = t.id) AS deviceCount, "
                        + "(SELECT COUNT(*) FROM work_order w WHERE w.tenant_id = t.id) AS orderCount, "
                        + "(SELECT COUNT(*) FROM knowledge_doc k WHERE k.tenant_id = t.id) AS docCount "
                        + "FROM sys_tenant t ORDER BY t.id");
    }

    @Transactional
    public Map<String, Object> create(Map<String, Object> req) {
        String code = String.valueOf(req.getOrDefault("code", "")).trim().toLowerCase();
        String name = String.valueOf(req.getOrDefault("name", "")).trim();
        String adminUsername = String.valueOf(req.getOrDefault("adminUsername", "")).trim();
        String adminPassword = String.valueOf(req.getOrDefault("adminPassword", "")).trim();
        String adminRealName = String.valueOf(req.getOrDefault("adminRealName", "")).trim();
        if (!CODE_PATTERN.matcher(code).matches()) {
            throw new BusinessException("租户编码只能包含小写字母、数字、短横线和下划线，长度 2~30 位");
        }
        if (!StringUtils.hasText(name)) {
            throw new BusinessException("租户名称不能为空");
        }
        if (!StringUtils.hasText(adminUsername) || adminUsername.length() < 2) {
            throw new BusinessException("租户管理员用户名不能为空（至少 2 位）");
        }
        if (!StringUtils.hasText(adminPassword)) {
            adminPassword = "123456";
        }
        if (adminPassword.length() < 6) {
            throw new BusinessException("管理员密码长度不能少于 6 位");
        }
        if (!StringUtils.hasText(adminRealName)) {
            adminRealName = name + "管理员";
        }
        Long exists = tenantMapper.selectCount(new LambdaQueryWrapper<SysTenant>().eq(SysTenant::getCode, code));
        if (exists != null && exists > 0) {
            throw new BusinessException("租户编码已存在：" + code);
        }
        SysTenant t = new SysTenant();
        t.setCode(code);
        t.setName(name);
        t.setStatus(1);
        tenantMapper.insert(t);
        Long tid = t.getId();

        // 复制默认租户的设备类别与预警规则模板（跨租户写用 JdbcTemplate，绕过租户插件）
        int cats = jdbcTemplate.update(
                "INSERT INTO device_category (tenant_id, code, name, description) "
                        + "SELECT ?, code, name, description FROM device_category WHERE tenant_id = 1", tid);
        int rules = jdbcTemplate.update(
                "INSERT INTO alert_rule (tenant_id, rule_code, rule_name, rule_type, metric_key, operator, warn_value, crit_value, unit, enabled, description) "
                        + "SELECT ?, rule_code, rule_name, rule_type, metric_key, operator, warn_value, crit_value, unit, enabled, description "
                        + "FROM alert_rule WHERE tenant_id = 1", tid);
        // 复制默认租户的 SLA 策略模板（高/中/低三档）
        try {
            jdbcTemplate.update("INSERT IGNORE INTO sla_policy (tenant_id, urgency, respond_minutes, resolve_minutes, enabled, description) "
                    + "SELECT ?, urgency, respond_minutes, resolve_minutes, enabled, description FROM sla_policy WHERE tenant_id = 1", tid);
        } catch (Exception ignored) {
            // 老库尚未初始化 sla_policy 时由 SlaService 启动时自动补齐
        }
        String pwd = passwordEncoder.encode(adminPassword);
        jdbcTemplate.update(
                "INSERT INTO sys_user (tenant_id, username, password, real_name, status, created_at, updated_at) VALUES (?, ?, ?, ?, 1, NOW(), NOW())",
                tid, adminUsername, pwd, adminRealName);
        Long uid = jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long.class);
        Long adminRoleId = jdbcTemplate.queryForObject("SELECT id FROM sys_role WHERE code = 'ADMIN' LIMIT 1", Long.class);
        jdbcTemplate.update("INSERT INTO sys_user_role (user_id, role_id) VALUES (?, ?)", uid, adminRoleId);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", tid);
        out.put("code", code);
        out.put("name", name);
        out.put("status", 1);
        out.put("adminUsername", adminUsername);
        out.put("initCategories", cats);
        out.put("initAlertRules", rules);
        log.info("已创建租户 [{}] {}：初始化类别 {} 条、预警规则 {} 条、管理员 {}", code, name, cats, rules, adminUsername);
        return out;
    }

    @Transactional
    public SysTenant setStatus(Long id, Integer status) {
        if (status == null || (status != 0 && status != 1)) {
            throw new BusinessException("状态只能是 1（启用）或 0（停用）");
        }
        SysTenant t = tenantMapper.selectById(id);
        if (t == null) {
            throw new BusinessException("租户不存在");
        }
        if (id == 1L && status != 1) {
            throw new BusinessException("默认租户不允许停用");
        }
        AuthContext.LoginUser u = AuthContext.get();
        if (u != null && u.tenantId() != null && u.tenantId().equals(id) && status != 1) {
            throw new BusinessException("不能停用当前登录所属租户");
        }
        t.setStatus(status);
        t.setUpdatedAt(LocalDateTime.now());
        tenantMapper.updateById(t);
        return t;
    }

    public Map<String, Object> current() {
        AuthContext.LoginUser u = AuthContext.get();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("tenantId", TenantContext.get());
        if (u != null) {
            out.put("tenantCode", u.tenantCode());
            out.put("tenantName", u.tenantName());
        }
        return out;
    }
}