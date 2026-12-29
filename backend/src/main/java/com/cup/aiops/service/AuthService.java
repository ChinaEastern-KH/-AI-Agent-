package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.JwtUtil;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.dto.LoginRequest;
import com.cup.aiops.entity.SysTenant;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.mapper.SysTenantMapper;
import com.cup.aiops.mapper.SysUserMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
@RequiredArgsConstructor
public class AuthService {

    private final SysUserMapper userMapper;
    private final SysTenantMapper tenantMapper;
    private final PasswordEncoder passwordEncoder;
    private final JwtUtil jwtUtil;

    public Map<String, Object> login(LoginRequest req) {
        String code = StringUtils.hasText(req.getTenantCode()) ? req.getTenantCode().trim().toLowerCase() : "default";
        SysTenant tenant = tenantMapper.selectOne(new LambdaQueryWrapper<SysTenant>().eq(SysTenant::getCode, code));
        if (tenant == null) {
            throw new BusinessException(401, "租户编码不存在：" + code);
        }
        if (tenant.getStatus() == null || tenant.getStatus() != 1) {
            throw new BusinessException(403, "租户已停用，请联系平台管理员");
        }
        TenantContext.set(tenant.getId());
        try {
            SysUser user = userMapper.selectOne(new LambdaQueryWrapper<SysUser>()
                    .eq(SysUser::getUsername, req.getUsername().trim()));
            if (user == null || !passwordEncoder.matches(req.getPassword(), user.getPassword())) {
                throw new BusinessException(401, "用户名或密码错误");
            }
            if (user.getStatus() == null || user.getStatus() != 1) {
                throw new BusinessException(403, "账号已停用，请联系管理员");
            }
            List<String> roles = userMapper.selectRoleCodes(user.getId());
            if (roles.isEmpty()) {
                throw new BusinessException(403, "账号未分配角色，请联系管理员");
            }
            user.setRoles(roles);
            user.setTenantId(tenant.getId());
            user.setTenantCode(tenant.getCode());
            user.setTenantName(tenant.getName());
            user.setPassword(null);
            String token = jwtUtil.generate(new AuthContext.LoginUser(user.getId(), user.getUsername(), user.getRealName(),
                    roles, tenant.getId(), tenant.getCode(), tenant.getName()));
            Map<String, Object> result = new HashMap<>();
            result.put("token", token);
            result.put("user", user);
            result.put("tenant", tenant);
            return result;
        } finally {
            TenantContext.clear();
        }
    }

    public SysUser me() {
        SysUser user = userMapper.selectById(AuthContext.userId());
        if (user == null) {
            throw new BusinessException(401, "用户不存在");
        }
        user.setPassword(null);
        user.setRoles(userMapper.selectRoleCodes(user.getId()));
        AuthContext.LoginUser u = AuthContext.get();
        if (u != null) {
            user.setTenantId(u.tenantId());
            user.setTenantCode(u.tenantCode());
            user.setTenantName(u.tenantName());
        }
        return user;
    }
}