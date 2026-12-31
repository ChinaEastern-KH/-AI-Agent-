package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.OnCallSchedule;
import com.cup.aiops.entity.SlaPolicy;
import com.cup.aiops.entity.SysTenant;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.SlaPolicyMapper;
import com.cup.aiops.mapper.SysTenantMapper;
import com.cup.aiops.mapper.SysUserMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 工单 SLA 服务：
 * - 响应时限：工单上报 → 工程师接单；解决时限：工单上报 → 维修完成；
 * - 在工单列表/详情上派生 slaStatus / slaResponseDue / slaResolveDue / slaOverdueMinutes；
 * - 每 60 秒扫描在办工单，超时即向负责人 + 调度员/管理员 + 当班值班人发送统一通知，超时达到一个时限周期升级为「严重」；
 * - 同一工单同一阶段同一级别去重，不重复刷屏，升级后会产生更高级别通知。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class SlaService {

    private static final DateTimeFormatter DT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm");
    private static final Set<String> ACTIVE = Set.of("待派单", "待接单", "维修中");
    private static final Set<String> DONE = Set.of("待验收", "已归档");

    private final SlaPolicyMapper policyMapper;
    private final WorkOrderMapper workOrderMapper;
    private final DeviceMapper deviceMapper;
    private final SysUserMapper userMapper;
    private final SysTenantMapper tenantMapper;
    private final OnCallService onCallService;
    private final NotificationService notificationService;

    @EventListener(ApplicationReadyEvent.class)
    public void initPolicies() {
        try {
            for (SysTenant t : tenantMapper.selectList(new LambdaQueryWrapper<SysTenant>()
                    .eq(SysTenant::getStatus, 1).orderByAsc(SysTenant::getId))) {
                TenantContext.set(t.getId());
                try {
                    ensurePolicies();
                } finally {
                    TenantContext.clear();
                }
            }
        } catch (Exception e) {
            log.warn("初始化 SLA 策略失败：{}", e.getMessage());
        }
    }

    @Scheduled(fixedDelay = 60000, initialDelay = 75000)
    public void scheduledEvaluate() {
        try {
            for (SysTenant t : tenantMapper.selectList(new LambdaQueryWrapper<SysTenant>()
                    .eq(SysTenant::getStatus, 1).orderByAsc(SysTenant::getId))) {
                TenantContext.set(t.getId());
                try {
                    Map<String, Object> r = evaluateCurrentTenant();
                    if (((Number) r.getOrDefault("created", 0)).intValue() > 0) {
                        log.info("SLA 定时扫描租户[{}]：扫描 {} 单，新建通知 {} 条", t.getCode(), r.get("scanned"), r.get("created"));
                    }
                } catch (Exception e) {
                    log.warn("租户[{}] SLA 扫描失败：{}", t.getCode(), e.getMessage());
                } finally {
                    TenantContext.clear();
                }
            }
        } catch (Exception e) {
            log.warn("SLA 定时扫描失败：{}", e.getMessage());
        }
    }

    public void ensurePolicies() {
        Map<String, SlaPolicy> existing = new HashMap<>();
        for (SlaPolicy p : policyMapper.selectList(new LambdaQueryWrapper<SlaPolicy>().orderByAsc(SlaPolicy::getId))) {
            existing.put(p.getUrgency(), p);
        }
        if (!existing.containsKey("高")) insertPolicy("高", 15, 120, "紧急/高风险工单：15 分钟内接单，2 小时内完成");
        if (!existing.containsKey("中")) insertPolicy("中", 60, 480, "一般故障：1 小时内接单，8 小时内完成");
        if (!existing.containsKey("低")) insertPolicy("低", 240, 1440, "低优先级：4 小时内接单，24 小时内完成");
    }

    private void insertPolicy(String urgency, int respond, int resolve, String desc) {
        SlaPolicy p = new SlaPolicy();
        p.setUrgency(urgency);
        p.setRespondMinutes(respond);
        p.setResolveMinutes(resolve);
        p.setEnabled(1);
        p.setDescription(desc);
        p.setUpdatedAt(LocalDateTime.now());
        policyMapper.insert(p);
    }

    public List<SlaPolicy> policies() {
        ensurePolicies();
        List<SlaPolicy> list = policyMapper.selectList(new LambdaQueryWrapper<SlaPolicy>());
        Map<String, Integer> order = Map.of("高", 0, "中", 1, "低", 2);
        list.sort(Comparator.comparingInt(p -> order.getOrDefault(p.getUrgency(), 9)));
        return list;
    }

    public SlaPolicy updatePolicy(String urgency, Map<String, Object> body) {
        ensurePolicies();
        SlaPolicy p = policyMapper.selectOne(new LambdaQueryWrapper<SlaPolicy>()
                .eq(SlaPolicy::getUrgency, urgency).last("LIMIT 1"));
        if (p == null) throw new com.cup.aiops.common.BusinessException("SLA 策略不存在：" + urgency);
        if (body != null) {
            if (body.get("respondMinutes") != null) {
                int r = Integer.parseInt(String.valueOf(body.get("respondMinutes")));
                if (r < 1 || r > 100000) throw new com.cup.aiops.common.BusinessException("响应时限必须为 1~100000 分钟");
                p.setRespondMinutes(r);
            }
            if (body.get("resolveMinutes") != null) {
                int r = Integer.parseInt(String.valueOf(body.get("resolveMinutes")));
                if (r < 1 || r > 100000) throw new com.cup.aiops.common.BusinessException("解决时限必须为 1~100000 分钟");
                p.setResolveMinutes(r);
            }
            if (body.get("enabled") != null) p.setEnabled("0".equals(String.valueOf(body.get("enabled"))) ? 0 : 1);
            if (body.get("description") != null) p.setDescription(String.valueOf(body.get("description")));
        }
        if (p.getResolveMinutes() < p.getRespondMinutes()) {
            throw new com.cup.aiops.common.BusinessException("解决时限不能小于响应时限");
        }
        p.setUpdatedAt(LocalDateTime.now());
        policyMapper.updateById(p);
        return p;
    }

    private SlaPolicy defaultPolicy(String urgency) {
        SlaPolicy p = new SlaPolicy();
        p.setUrgency(urgency);
        if ("高".equals(urgency)) { p.setRespondMinutes(15); p.setResolveMinutes(120); }
        else if ("低".equals(urgency)) { p.setRespondMinutes(240); p.setResolveMinutes(1440); }
        else { p.setRespondMinutes(60); p.setResolveMinutes(480); }
        p.setEnabled(1);
        return p;
    }

    /** 为工单列表/详情补充 SLA 派生字段 */
    public void enrich(List<WorkOrder> orders) {
        if (orders == null || orders.isEmpty()) return;
        Map<String, SlaPolicy> map = new HashMap<>();
        for (SlaPolicy p : policyMapper.selectList(new LambdaQueryWrapper<SlaPolicy>())) map.put(p.getUrgency(), p);
        LocalDateTime now = LocalDateTime.now();
        for (WorkOrder o : orders) {
            SlaPolicy p = map.get(o.getUrgency());
            if (p == null) p = defaultPolicy(o.getUrgency());
            enrichOne(o, p, now);
        }
    }

    public void enrich(WorkOrder o) {
        if (o == null) return;
        enrich(List.of(o));
    }

    private void enrichOne(WorkOrder o, SlaPolicy p, LocalDateTime now) {
        o.setSlaRespondMinutes(p.getRespondMinutes());
        o.setSlaResolveMinutes(p.getResolveMinutes());
        if (p.getEnabled() != null && p.getEnabled() == 0) {
            o.setSlaStatus("无SLA");
            o.setSlaOverdueMinutes(0L);
            o.setSlaLevel("正常");
            return;
        }
        if (o.getCreatedAt() == null) {
            o.setSlaStatus("正常");
            o.setSlaOverdueMinutes(0L);
            return;
        }
        LocalDateTime respondDue = o.getCreatedAt().plusMinutes(p.getRespondMinutes());
        LocalDateTime resolveDue = o.getCreatedAt().plusMinutes(p.getResolveMinutes());
        o.setSlaResponseDue(respondDue);
        o.setSlaResolveDue(resolveDue);

        if ("已取消".equals(o.getStatus())) {
            o.setSlaStatus("已取消");
            o.setSlaOverdueMinutes(0L);
            o.setSlaLevel("正常");
            return;
        }

        boolean accepted = o.getAcceptedAt() != null;
        boolean done = o.getCompletedAt() != null || DONE.contains(o.getStatus());
        LocalDateTime doneAt = o.getCompletedAt() != null ? o.getCompletedAt() : (done ? now : null);
        long respOverdue = 0;
        if (accepted) {
            respOverdue = overdueMinutes(o.getAcceptedAt(), respondDue);
        } else if (o.getStatus().equals("待派单") || o.getStatus().equals("待接单")) {
            respOverdue = overdueMinutes(now, respondDue);
        }
        long resolveOverdue = 0;
        if (done && doneAt != null) {
            resolveOverdue = overdueMinutes(doneAt, resolveDue);
        } else if (ACTIVE.contains(o.getStatus())) {
            resolveOverdue = overdueMinutes(now, resolveDue);
        }

        // 1) 未接单阶段：优先展示响应超时
        if (!accepted && ("待派单".equals(o.getStatus()) || "待接单".equals(o.getStatus()))) {
            if (respOverdue > 0) {
                o.setSlaStatus("响应超时");
                o.setSlaOverdueMinutes(respOverdue);
                o.setSlaLevel(respOverdue >= p.getRespondMinutes() ? "严重" : "警告");
                return;
            }
            if (withinWarnWindow(now, respondDue, p.getRespondMinutes())) {
                o.setSlaStatus("即将超时");
                o.setSlaOverdueMinutes(0L);
                o.setSlaLevel("提示");
                return;
            }
            o.setSlaStatus("正常");
            o.setSlaOverdueMinutes(0L);
            o.setSlaLevel("正常");
            return;
        }

        // 2) 已接单或已完成阶段：检查解决时限
        if (resolveOverdue > 0) {
            o.setSlaStatus("解决超时");
            o.setSlaOverdueMinutes(resolveOverdue);
            o.setSlaLevel(resolveOverdue >= p.getResolveMinutes() ? "严重" : "警告");
            return;
        }
        if (done) {
            o.setSlaStatus("已完成");
            o.setSlaOverdueMinutes(0L);
            o.setSlaLevel("正常");
            return;
        }
        if (withinWarnWindow(now, resolveDue, p.getResolveMinutes())) {
            o.setSlaStatus("即将超时");
            o.setSlaOverdueMinutes(0L);
            o.setSlaLevel("提示");
            return;
        }
        o.setSlaStatus("正常");
        o.setSlaOverdueMinutes(0L);
        o.setSlaLevel("正常");
    }

    private boolean withinWarnWindow(LocalDateTime now, LocalDateTime due, int totalMinutes) {
        if (now.isAfter(due)) return false;
        long remain = Duration.between(now, due).toMinutes();
        long window = Math.max(5, Math.min(30, Math.round(totalMinutes * 0.2)));
        return remain <= window;
    }

    private long overdueMinutes(LocalDateTime actual, LocalDateTime due) {
        if (actual == null || due == null || !actual.isAfter(due)) return 0;
        long m = Duration.between(due, actual).toMinutes();
        return Math.max(1, m);
    }

    /** SLA 总览：策略 + 统计 + 在办工单 SLA 状态列表 */
    public Map<String, Object> overview() {
        List<SlaPolicy> policies = policies();
        List<WorkOrder> all = workOrderMapper.selectList(new LambdaQueryWrapper<WorkOrder>()
                .orderByDesc(WorkOrder::getCreatedAt).orderByDesc(WorkOrder::getId));
        enrich(all);
        Map<Long, Device> devices = new HashMap<>();
        for (Device d : deviceMapper.selectList(null)) devices.put(d.getId(), d);
        Map<Long, SysUser> users = new HashMap<>();
        for (SysUser u : userMapper.selectList(null)) users.put(u.getId(), u);

        int activeCount = 0, responseOverdue = 0, resolveOverdue = 0, warningCount = 0;
        int completedOnTime = 0, completedOverdue = 0;
        List<Map<String, Object>> rows = new ArrayList<>();
        for (WorkOrder o : all) {
            boolean active = ACTIVE.contains(o.getStatus()) || "待验收".equals(o.getStatus());
            boolean done = o.getCompletedAt() != null || DONE.contains(o.getStatus());
            if (ACTIVE.contains(o.getStatus())) activeCount++;
            if ("响应超时".equals(o.getSlaStatus())) responseOverdue++;
            if ("解决超时".equals(o.getSlaStatus())) resolveOverdue++;
            if ("即将超时".equals(o.getSlaStatus())) warningCount++;
            if (done && !"已取消".equals(o.getStatus())) {
                if ("解决超时".equals(o.getSlaStatus())) completedOverdue++;
                else if ("已完成".equals(o.getSlaStatus())) completedOnTime++;
            }
            if (!active && !"解决超时".equals(o.getSlaStatus())) continue;
            if (rows.size() >= 80) continue;
            Device d = devices.get(o.getDeviceId());
            SysUser a = o.getAssigneeId() == null ? null : users.get(o.getAssigneeId());
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", o.getId());
            m.put("orderNo", o.getOrderNo());
            m.put("title", o.getTitle());
            m.put("deviceId", o.getDeviceId());
            m.put("deviceName", d == null ? "-" : d.getName());
            m.put("urgency", o.getUrgency());
            m.put("status", o.getStatus());
            m.put("assigneeId", o.getAssigneeId());
            m.put("assigneeName", a == null ? null : a.getRealName());
            m.put("createdAt", o.getCreatedAt());
            m.put("assignedAt", o.getAssignedAt());
            m.put("acceptedAt", o.getAcceptedAt());
            m.put("completedAt", o.getCompletedAt());
            m.put("slaResponseDue", o.getSlaResponseDue());
            m.put("slaResolveDue", o.getSlaResolveDue());
            m.put("slaStatus", o.getSlaStatus());
            m.put("slaLevel", o.getSlaLevel());
            m.put("slaOverdueMinutes", o.getSlaOverdueMinutes());
            m.put("slaRespondMinutes", o.getSlaRespondMinutes());
            m.put("slaResolveMinutes", o.getSlaResolveMinutes());
            rows.add(m);
        }
        int finished = completedOnTime + completedOverdue;
        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("active", activeCount);
        summary.put("responseOverdue", responseOverdue);
        summary.put("resolveOverdue", resolveOverdue);
        summary.put("warning", warningCount);
        summary.put("completedOnTime", completedOnTime);
        summary.put("completedOverdue", completedOverdue);
        summary.put("onTimeRate", finished == 0 ? 100.0 : Math.round(completedOnTime * 1000.0 / finished) / 10.0);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("generatedAt", DT.format(LocalDateTime.now()));
        out.put("summary", summary);
        out.put("policies", policies);
        out.put("orders", rows);
        out.put("oncall", onCallService.current());
        return out;
    }

    /** 扫描当前租户在办工单，对超时工单发出/升级通知 */
    public Map<String, Object> evaluateCurrentTenant() {
        List<WorkOrder> all = workOrderMapper.selectList(new LambdaQueryWrapper<WorkOrder>()
                .in(WorkOrder::getStatus, List.of("待派单", "待接单", "维修中")));
        enrich(all);
        Set<Long> baseTargets = new HashSet<>(notificationService.userIdsByRoles("ADMIN", "DISPATCHER"));
        for (OnCallSchedule s : (List<OnCallSchedule>) onCallService.current().get("onDuty")) {
            if (s.getUserId() != null) baseTargets.add(s.getUserId());
        }
        Map<Long, Device> devices = new HashMap<>();
        for (Device d : deviceMapper.selectList(null)) devices.put(d.getId(), d);

        int scanned = all.size(), responseOverdue = 0, resolveOverdue = 0, warning = 0, critical = 0;
        int created = 0;
        LocalDateTime now = LocalDateTime.now();
        for (WorkOrder o : all) {
            boolean respPhase = false;
            long overdue = 0;
            if ("响应超时".equals(o.getSlaStatus())) {
                respPhase = true;
                responseOverdue++;
                overdue = o.getSlaOverdueMinutes() == null ? 0 : o.getSlaOverdueMinutes();
            } else if ("解决超时".equals(o.getSlaStatus())) {
                resolveOverdue++;
                overdue = o.getSlaOverdueMinutes() == null ? 0 : o.getSlaOverdueMinutes();
            } else {
                continue;
            }
            String level = "严重".equals(o.getSlaLevel()) ? "严重" : "警告";
            if ("严重".equals(level)) critical++; else warning++;
            Set<Long> targets = new HashSet<>(baseTargets);
            if (o.getAssigneeId() != null) targets.add(o.getAssigneeId());
            String phase = respPhase ? "RESP" : "RESOLVE";
            String phaseName = respPhase ? "响应超时" : "解决超时";
            String limitText = respPhase ? ("接单时限 " + o.getSlaRespondMinutes() + " 分钟") : ("解决时限 " + o.getSlaResolveMinutes() + " 分钟");
            Device d = devices.get(o.getDeviceId());
            String title = "【SLA" + phaseName + "·" + level + "】" + o.getOrderNo() + " " + (d == null ? "" : d.getName());
            String content = "工单「" + o.getTitle() + "」" + phaseName + "，已超时 " + overdue + " 分钟（" + limitText
                    + "，紧急度 " + o.getUrgency() + "，当前状态 " + o.getStatus() + "）。请尽快处理。";
            int c = notificationService.notifyUsers(targets, title, content, "SLA", level,
                    "WORK_ORDER", o.getId(), "/work-orders/" + o.getId(),
                    "SLA:" + phase + ":" + o.getId() + ":" + level);
            created += c;
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("evaluatedAt", DT.format(now));
        out.put("scanned", scanned);
        out.put("responseOverdue", responseOverdue);
        out.put("resolveOverdue", resolveOverdue);
        out.put("warning", warning);
        out.put("critical", critical);
        out.put("targetsBase", baseTargets.size());
        out.put("created", created);
        return out;
    }
}
