package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.JwtUtil;
import com.cup.aiops.dto.LoginRequest;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.mapper.SysUserMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
@RequiredArgsConstructor
public class AuthService {

    private final SysUserMapper userMapper;
    private final PasswordEncoder passwordEncoder;
    private final JwtUtil jwtUtil;

    public Map<String, Object> login(LoginRequest req) {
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
        String token = jwtUtil.generate(new AuthContext.LoginUser(user.getId(), user.getUsername(), user.getRealName(), roles));
        Map<String, Object> result = new HashMap<>();
        result.put("token", token);
        result.put("user", user);
        return result;
    }

    public SysUser me() {
        SysUser user = userMapper.selectById(AuthContext.userId());
        if (user == null) {
            throw new BusinessException(401, "用户不存在");
        }
        user.setRoles(userMapper.selectRoleCodes(user.getId()));
        return user;
    }
}