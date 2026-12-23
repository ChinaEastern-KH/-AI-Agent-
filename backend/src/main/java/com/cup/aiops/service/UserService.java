package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.dto.UserSaveRequest;
import com.cup.aiops.entity.SysRole;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.SysRoleMapper;
import com.cup.aiops.mapper.SysUserMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class UserService {

    private final SysUserMapper userMapper;
    private final SysRoleMapper roleMapper;
    private final PasswordEncoder passwordEncoder;
    private final WorkOrderMapper workOrderMapper;

    private static final String DEFAULT_PASSWORD = "123456";

    public List<SysUser> list(String keyword) {
        LambdaQueryWrapper<SysUser> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(SysUser::getUsername, keyword).or()
                    .like(SysUser::getRealName, keyword).or()
                    .like(SysUser::getPhone, keyword).or()
                    .like(SysUser::getWorkerNo, keyword));
        }
        qw.orderByAsc(SysUser::getId);
        List<SysUser> users = userMapper.selectList(qw);

        Map<Long, List<String>> roleMap = new LinkedHashMap<>();
        for (Map<String, Object> row : userMapper.selectAllUserRoles()) {
            Long uid = ((Number) row.get("userId")).longValue();
            roleMap.computeIfAbsent(uid, k -> new ArrayList<>()).add(String.valueOf(row.get("code")));
        }
        users.forEach(u -> u.setRoles(roleMap.getOrDefault(u.getId(), new ArrayList<>())));
        return users;
    }

    public List<SysRole> roles() {
        return roleMapper.selectList(null);
    }

    @Transactional
    public SysUser create(UserSaveRequest req) {
        if (!StringUtils.hasText(req.getUsername()) || !StringUtils.hasText(req.getRealName())) {
            throw new BusinessException("用户名和姓名不能为空");
        }
        String username = req.getUsername().trim();
        Long exists = userMapper.selectCount(new LambdaQueryWrapper<SysUser>().eq(SysUser::getUsername, username));
        if (exists > 0) {
            throw new BusinessException("用户名已存在");
        }
        SysUser user = new SysUser();
        user.setUsername(username);
        user.setRealName(req.getRealName().trim());
        user.setPhone(req.getPhone());
        user.setWorkerNo(req.getWorkerNo());
        user.setStatus(req.getStatus() == null ? 1 : req.getStatus());
        String rawPwd = StringUtils.hasText(req.getPassword()) ? req.getPassword() : DEFAULT_PASSWORD;
        user.setPassword(passwordEncoder.encode(rawPwd));
        userMapper.insert(user);
        bindRoles(user.getId(), req.getRoles(), false);
        user.setPassword(null);
        user.setRoles(userMapper.selectRoleCodes(user.getId()));
        return user;
    }

    @Transactional
    public SysUser update(Long id, UserSaveRequest req) {
        SysUser user = userMapper.selectById(id);
        if (user == null) {
            throw new BusinessException("用户不存在");
        }
        if (StringUtils.hasText(req.getRealName())) {
            user.setRealName(req.getRealName().trim());
        }
        user.setPhone(req.getPhone());
        user.setWorkerNo(req.getWorkerNo());
        if (req.getStatus() != null) {
            if (id == 1L && req.getStatus() != 1) {
                throw new BusinessException("系统管理员账号不允许停用");
            }
            user.setStatus(req.getStatus());
        }
        if (StringUtils.hasText(req.getPassword())) {
            if (req.getPassword().length() < 6) {
                throw new BusinessException("密码长度不能少于 6 位");
            }
            user.setPassword(passwordEncoder.encode(req.getPassword()));
        }
        userMapper.updateById(user);
        if (req.getRoles() != null) {
            bindRoles(id, req.getRoles(), id == 1L);
        }
        SysUser result = userMapper.selectById(id);
        result.setRoles(userMapper.selectRoleCodes(id));
        return result;
    }

    private void bindRoles(Long userId, List<String> roleCodes, boolean forceAdmin) {
        userMapper.deleteUserRoles(userId);
        List<String> codes = roleCodes == null ? new ArrayList<>() : new ArrayList<>(roleCodes);
        if (forceAdmin || (userId == 1L)) {
            codes = new ArrayList<>(List.of("ADMIN"));
        }
        if (codes.isEmpty()) {
            throw new BusinessException("至少为用户分配一个角色");
        }
        List<SysRole> allRoles = roleMapper.selectList(null);
        Set<String> valid = allRoles.stream().map(SysRole::getCode).collect(Collectors.toSet());
        for (String code : codes) {
            if (!valid.contains(code)) {
                throw new BusinessException("角色不存在：" + code);
            }
            Long roleId = allRoles.stream().filter(r -> r.getCode().equals(code)).findFirst().get().getId();
            userMapper.insertUserRole(userId, roleId);
        }
    }

    @Transactional
    public void delete(Long id) {
        if (id == 1L) {
            throw new BusinessException("系统管理员账号不允许删除");
        }
        if (id.equals(AuthContext.userId())) {
            throw new BusinessException("不能删除当前登录账号");
        }
        if (userMapper.selectById(id) == null) {
            throw new BusinessException("用户不存在");
        }
        Long related = workOrderMapper.selectCount(new LambdaQueryWrapper<WorkOrder>()
                .eq(WorkOrder::getReporterId, id).or().eq(WorkOrder::getAssigneeId, id));
        if (related != null && related > 0) {
            throw new BusinessException("该用户存在关联工单，不能删除；如需限制登录请将账号停用");
        }
        userMapper.deleteUserRoles(id);
        userMapper.deleteById(id);
    }

    public List<SysUser> engineers() {
        List<Long> ids = userMapper.selectAllUserRoles().stream()
                .filter(r -> "ENGINEER".equals(String.valueOf(r.get("code"))))
                .map(r -> ((Number) r.get("userId")).longValue())
                .distinct().collect(Collectors.toList());
        if (ids.isEmpty()) {
            return List.of();
        }
        List<SysUser> list = userMapper.selectList(new LambdaQueryWrapper<SysUser>()
                .in(SysUser::getId, ids).eq(SysUser::getStatus, 1).orderByAsc(SysUser::getId));
        list.forEach(u -> u.setRoles(userMapper.selectRoleCodes(u.getId())));
        return list;
    }
}