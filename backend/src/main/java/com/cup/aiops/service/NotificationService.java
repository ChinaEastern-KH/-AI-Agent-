package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.entity.Notification;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.mapper.NotificationMapper;
import com.cup.aiops.mapper.SysUserMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 统一通知中心：SLA 超时升级、设备风险提醒、维保提醒等均落库到 notification，按用户查看/已读。
 * 使用 dedup_key 保证同一事件同一用户同一级别只通知一次（防止每分钟定时扫描重复刷屏）。
 */
@Service
@RequiredArgsConstructor
public class NotificationService {

    private final NotificationMapper notificationMapper;
    private final SysUserMapper userMapper;

    public List<SysUser> usersByRoles(String... roleCodes) {
        List<SysUser> users = userMapper.selectList(new LambdaQueryWrapper<SysUser>()
                .eq(SysUser::getStatus, 1).orderByAsc(SysUser::getId));
        List<SysUser> out = new ArrayList<>();
        Set<String> wanted = Set.of(roleCodes);
        for (SysUser u : users) {
            List<String> roles = userMapper.selectRoleCodes(u.getId());
            if (roles != null && roles.stream().anyMatch(wanted::contains)) {
                out.add(u);
            }
        }
        return out;
    }

    public Set<Long> userIdsByRoles(String... roleCodes) {
        Set<Long> ids = new LinkedHashSet<>();
        for (SysUser u : usersByRoles(roleCodes)) ids.add(u.getId());
        return ids;
    }

    /**
     * 向一组用户发送通知；dedupPrefix 会与 userId 拼接后写入 dedup_key 做幂等。
     * @return 实际新建的通知条数
     */
    public int notifyUsers(Collection<Long> userIds, String title, String content, String type, String level,
                           String bizType, Long bizId, String link, String dedupPrefix) {
        if (userIds == null || userIds.isEmpty()) return 0;
        int created = 0;
        LocalDateTime now = LocalDateTime.now();
        for (Long uid : new LinkedHashSet<>(userIds)) {
            if (uid == null) continue;
            String dedup = dedupPrefix + ":" + uid;
            Long exists = notificationMapper.selectCount(new LambdaQueryWrapper<Notification>()
                    .eq(Notification::getDedupKey, dedup));
            if (exists != null && exists > 0) continue;
            SysUser u = userMapper.selectById(uid);
            if (u == null) continue;
            Notification n = new Notification();
            n.setUserId(uid);
            n.setUserName(u.getRealName());
            n.setTitle(title);
            n.setContent(content);
            n.setType(type);
            n.setLevel(level);
            n.setBizType(bizType);
            n.setBizId(bizId);
            n.setLink(link);
            n.setDedupKey(dedup);
            n.setStatus("未读");
            n.setCreatedAt(now);
            notificationMapper.insert(n);
            created++;
        }
        return created;
    }

    public List<Notification> listMine(String status, String type, int limit) {
        AuthContext.LoginUser u = AuthContext.get();
        if (u == null) throw new BusinessException(401, "请先登录");
        int n = Math.max(1, Math.min(limit, 200));
        LambdaQueryWrapper<Notification> q = new LambdaQueryWrapper<Notification>()
                .eq(Notification::getUserId, u.userId())
                .orderByDesc(Notification::getCreatedAt).orderByDesc(Notification::getId);
        if (StringUtils.hasText(status)) q.eq(Notification::getStatus, status.trim());
        if (StringUtils.hasText(type)) q.eq(Notification::getType, type.trim());
        q.last("LIMIT " + n);
        return notificationMapper.selectList(q);
    }

    public Map<String, Object> summary() {
        AuthContext.LoginUser u = AuthContext.get();
        if (u == null) throw new BusinessException(401, "请先登录");
        List<Notification> all = notificationMapper.selectList(new LambdaQueryWrapper<Notification>()
                .eq(Notification::getUserId, u.userId()));
        int unread = 0;
        Map<String, Integer> unreadByType = new LinkedHashMap<>();
        for (Notification n : all) {
            if (!"未读".equals(n.getStatus())) continue;
            unread++;
            unreadByType.merge(n.getType() == null ? "系统" : n.getType(), 1, Integer::sum);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("unread", unread);
        out.put("total", all.size());
        out.put("unreadByType", unreadByType);
        return out;
    }

    public Notification markRead(Long id) {
        AuthContext.LoginUser u = AuthContext.get();
        if (u == null) throw new BusinessException(401, "请先登录");
        Notification n = notificationMapper.selectById(id);
        if (n == null) throw new BusinessException("通知不存在");
        if (!u.userId().equals(n.getUserId()) && !u.hasRole("ADMIN")) {
            throw new BusinessException(403, "只能操作自己的通知");
        }
        if (!"已读".equals(n.getStatus())) {
            n.setStatus("已读");
            n.setReadAt(LocalDateTime.now());
            notificationMapper.updateById(n);
        }
        return n;
    }

    public int markAllRead() {
        AuthContext.LoginUser u = AuthContext.get();
        if (u == null) throw new BusinessException(401, "请先登录");
        return notificationMapper.update(null, new LambdaUpdateWrapper<Notification>()
                .eq(Notification::getUserId, u.userId())
                .eq(Notification::getStatus, "未读")
                .set(Notification::getStatus, "已读")
                .set(Notification::getReadAt, LocalDateTime.now()));
    }

    /** 管理端手动发送统一通知（演示/运维公告） */
    public Map<String, Object> sendManual(Map<String, Object> body) {
        AuthContext.LoginUser u = AuthContext.get();
        if (u == null) throw new BusinessException(401, "请先登录");
        String title = body == null ? null : String.valueOf(body.getOrDefault("title", "")).trim();
        if (!StringUtils.hasText(title)) throw new BusinessException("通知标题不能为空");
        String content = body.get("content") == null ? "" : String.valueOf(body.get("content"));
        String type = body.get("type") == null ? "系统" : String.valueOf(body.get("type"));
        String level = body.get("level") == null ? "提示" : String.valueOf(body.get("level"));
        Set<Long> targets = new LinkedHashSet<>();
        if (body.get("userId") != null) {
            targets.add(Long.valueOf(String.valueOf(body.get("userId"))));
        } else {
            targets.addAll(userIdsByRoles("ADMIN", "DISPATCHER", "ENGINEER", "OPERATOR"));
        }
        int created = notifyUsers(targets, title, content, type, level, "MANUAL", null, null,
                "MANUAL:" + System.currentTimeMillis() + ":" + u.userId());
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("created", created);
        out.put("targets", targets.size());
        return out;
    }
}
