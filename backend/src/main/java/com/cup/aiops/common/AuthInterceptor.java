package com.cup.aiops.common;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;

@Component
@RequiredArgsConstructor
public class AuthInterceptor implements HandlerInterceptor {

    private final JwtUtil jwtUtil;
    private final com.cup.aiops.mapper.SysUserMapper userMapper;
    private final com.cup.aiops.mapper.SysTenantMapper tenantMapper;

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        // 上一轮请求若在 preHandle 阶段抛异常，afterCompletion 不会被调用；这里先彻底清理，避免线程复用时串租户/串身份
        AuthContext.clear();
        TenantContext.clear();
        try {
            return doPreHandle(request, response, handler);
        } catch (RuntimeException | Error e) {
            // preHandle 抛异常时 Spring 不会回调 afterCompletion，必须在此清理 ThreadLocal
            AuthContext.clear();
            TenantContext.clear();
            throw e;
        }
    }

    private boolean doPreHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        if ("OPTIONS".equalsIgnoreCase(request.getMethod())) {
            return true;
        }
        String header = request.getHeader("Authorization");
        if (header == null || !header.startsWith("Bearer ")) {
            throw new BusinessException(401, "未登录或登录已过期");
        }
        String token = header.substring(7).trim();
        AuthContext.LoginUser user;
        try {
            user = jwtUtil.parse(token);
        } catch (Exception e) {
            throw new BusinessException(401, "登录凭证无效或已过期，请重新登录");
        }
        Long tenantId = user.tenantId() == null ? TenantContext.DEFAULT_TENANT_ID : user.tenantId();
        // 校验租户存在且启用
        com.cup.aiops.entity.SysTenant tenant = tenantMapper.selectById(tenantId);
        if (tenant == null || tenant.getStatus() == null || tenant.getStatus() != 1) {
            throw new BusinessException(401, "租户不存在或已停用，请重新登录");
        }
        // 在读取用户前写入租户上下文：MyBatis-Plus 租户插件自动追加 tenant_id 条件
        TenantContext.set(tenantId);

        // Token 有效期 24 小时，期间账号可能被停用或角色被调整：每次请求以数据库为准
        com.cup.aiops.entity.SysUser dbUser = userMapper.selectById(user.userId());
        if (dbUser == null || dbUser.getStatus() == null || dbUser.getStatus() != 1) {
            throw new BusinessException(401, "账号不存在或已停用，请重新登录");
        }
        java.util.List<String> currentRoles = userMapper.selectRoleCodes(user.userId());
        if (currentRoles.isEmpty()) {
            throw new BusinessException(403, "账号未分配角色，请联系管理员");
        }
        user = new AuthContext.LoginUser(user.userId(), user.username(), dbUser.getRealName(), currentRoles,
                tenant.getId(), tenant.getCode(), tenant.getName());
        AuthContext.set(user);

        if (handler instanceof HandlerMethod hm) {
            RequireRole require = hm.getMethodAnnotation(RequireRole.class);
            if (require == null) {
                require = hm.getBeanType().getAnnotation(RequireRole.class);
            }
            if (require != null && !user.hasAnyRole(require.value())) {
                throw new BusinessException(403, "当前角色无权执行该操作");
            }
        }
        return true;
    }

    @Override
    public void afterCompletion(HttpServletRequest request, HttpServletResponse response, Object handler, Exception ex) {
        AuthContext.clear();
        TenantContext.clear();
    }
}