package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.entity.AlertRecord;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.entity.WorkOrderCollab;
import com.cup.aiops.entity.WorkOrderLog;
import com.cup.aiops.mapper.AlertRecordMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.SysUserMapper;
import com.cup.aiops.mapper.WorkOrderCollabMapper;
import com.cup.aiops.mapper.WorkOrderLogMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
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
import java.util.stream.Collectors;

/**
 * 可视化应急指挥大屏 + 跨部门调度：
 * - overview() 聚合当前租户的应急态势：未处理预警（严重/警告）、24 小时预警趋势、在办工单、工程师负载、
 *   设备状态、故障热力图、跨部门协作任务；
 * - 跨部门协作任务落库 work_order_collab，并在工单处理记录写入 COLLAB 日志，便于审计；
 * - 所有查询走 MyBatis-Plus Mapper，自动按当前租户隔离。
 */
@Service
@RequiredArgsConstructor
public class CommandService {

    public static final List<Map<String, String>> DEPTS = List.of(
            dept("DEVICE", "设备动力部"),
            dept("ELECTRIC", "电气自动化部"),
            dept("SAFETY", "安全环保部"),
            dept("PRODUCTION", "生产调度部"),
            dept("IT", "信息技术部")
    );
    private static final Set<String> ACTIVE_STATUS = Set.of("待派单", "待接单", "维修中", "待验收");
    private static final Set<String> COLLAB_STATUS = Set.of("待响应", "处理中", "已完成");
    private static final Map<String, Integer> URGENCY_WEIGHT = Map.of("高", 0, "中", 1, "低", 2);

    private final WorkOrderMapper workOrderMapper;
    private final DeviceMapper deviceMapper;
    private final SysUserMapper userMapper;
    private final AlertRecordMapper alertRecordMapper;
    private final WorkOrderCollabMapper collabMapper;
    private final WorkOrderLogMapper logMapper;
    private final DashboardService dashboardService;

    private static Map<String, String> dept(String code, String name) {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("code", code);
        m.put("name", name);
        return m;
    }

    private String deptName(String code) {
        for (Map<String, String> d : DEPTS) {
            if (d.get("code").equals(code)) return d.get("name");
        }
        return null;
    }

    public Map<String, Object> overview() {
        LocalDateTime now = LocalDateTime.now();
        List<Device> devices = deviceMapper.selectList(null);
        List<WorkOrder> orders = workOrderMapper.selectList(null);
        List<AlertRecord> openAlerts = alertRecordMapper.selectList(
                new LambdaQueryWrapper<AlertRecord>().eq(AlertRecord::getStatus, "未处理"));
        List<AlertRecord> allAlerts = alertRecordMapper.selectList(null);
        List<WorkOrderCollab> collabs = collabMapper.selectList(
                new LambdaQueryWrapper<WorkOrderCollab>().orderByDesc(WorkOrderCollab::getId));
        List<SysUser> users = userMapper.selectList(null);

        Map<Long, String> userName = new HashMap<>();
        for (SysUser u : users) userName.put(u.getId(), u.getRealName());
        Map<Long, Device> devMap = devices.stream().collect(Collectors.toMap(Device::getId, d -> d));
        Map<Long, WorkOrder> orderMap = orders.stream().collect(Collectors.toMap(WorkOrder::getId, o -> o));

        // ---- 工程师（当前租户内有 ENGINEER 角色的启用用户） ----
        Set<Long> engIds = new HashSet<>();
        for (Map<String, Object> row : userMapper.selectAllUserRoles()) {
            if ("ENGINEER".equals(String.valueOf(row.get("code"))) && row.get("userId") instanceof Number n) {
                engIds.add(n.longValue());
            }
        }
        List<SysUser> engineers = users.stream()
                .filter(u -> engIds.contains(u.getId()) && u.getStatus() != null && u.getStatus() == 1)
                .sorted(Comparator.comparing(SysUser::getId)).collect(Collectors.toList());

        Map<Long, Integer> engActive = new HashMap<>();
        Map<Long, Integer> engRepairing = new HashMap<>();
        Map<Long, Integer> engArchived30 = new HashMap<>();
        LocalDateTime d30 = now.minusDays(30);
        for (WorkOrder o : orders) {
            if (o.getAssigneeId() == null) continue;
            if (ACTIVE_STATUS.contains(o.getStatus())) engActive.merge(o.getAssigneeId(), 1, Integer::sum);
            if ("维修中".equals(o.getStatus())) engRepairing.merge(o.getAssigneeId(), 1, Integer::sum);
            if ("已归档".equals(o.getStatus()) && o.getArchivedAt() != null && !o.getArchivedAt().isBefore(d30)) {
                engArchived30.merge(o.getAssigneeId(), 1, Integer::sum);
            }
        }
        List<Map<String, Object>> engineerLoads = new ArrayList<>();
        int busy = 0;
        for (SysUser u : engineers) {
            int active = engActive.getOrDefault(u.getId(), 0);
            if (active > 0) busy++;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("userId", u.getId());
            m.put("realName", u.getRealName());
            m.put("username", u.getUsername());
            m.put("active", active);
            m.put("repairing", engRepairing.getOrDefault(u.getId(), 0));
            m.put("archived30d", engArchived30.getOrDefault(u.getId(), 0));
            engineerLoads.add(m);
        }
        engineerLoads.sort((a, b) -> {
            int c = Integer.compare((Integer) b.get("active"), (Integer) a.get("active"));
            return c != 0 ? c : Long.compare((Long) a.get("userId"), (Long) b.get("userId"));
        });

        // ---- 在办工单 ----
        Map<Long, Integer> collabPendingByOrder = new HashMap<>();
        for (WorkOrderCollab c : collabs) {
            if (!"已完成".equals(c.getStatus())) collabPendingByOrder.merge(c.getOrderId(), 1, Integer::sum);
        }
        List<Map<String, Object>> activeOrders = new ArrayList<>();
        orders.stream().filter(o -> ACTIVE_STATUS.contains(o.getStatus()))
                .sorted((a, b) -> {
                    int ua = URGENCY_WEIGHT.getOrDefault(a.getUrgency(), 1);
                    int ub = URGENCY_WEIGHT.getOrDefault(b.getUrgency(), 1);
                    if (ua != ub) return ua - ub;
                    LocalDateTime ta = a.getCreatedAt() == null ? LocalDateTime.MAX : a.getCreatedAt();
                    LocalDateTime tb = b.getCreatedAt() == null ? LocalDateTime.MAX : b.getCreatedAt();
                    return ta.compareTo(tb);
                })
                .forEach(o -> {
                    Device d = devMap.get(o.getDeviceId());
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("id", o.getId());
                    m.put("orderNo", o.getOrderNo());
                    m.put("title", o.getTitle());
                    m.put("status", o.getStatus());
                    m.put("urgency", o.getUrgency());
                    m.put("faultType", o.getFaultType());
                    m.put("deviceId", o.getDeviceId());
                    m.put("deviceName", d == null ? "" : d.getName());
                    m.put("deviceLocation", d == null ? "" : d.getLocation());
                    m.put("assigneeName", o.getAssigneeId() == null ? null : userName.get(o.getAssigneeId()));
                    m.put("createdAt", o.getCreatedAt());
                    m.put("elapsedMinutes", o.getCreatedAt() == null ? 0 : Math.max(0, Duration.between(o.getCreatedAt(), now).toMinutes()));
                    m.put("collabPending", collabPendingByOrder.getOrDefault(o.getId(), 0));
                    activeOrders.add(m);
                });

        // ---- 预警：严重列表 + 24h 趋势 ----
        openAlerts.sort((a, b) -> {
            int la = "严重".equals(a.getLevel()) ? 0 : 1;
            int lb = "严重".equals(b.getLevel()) ? 0 : 1;
            if (la != lb) return la - lb;
            LocalDateTime ta = a.getTriggeredAt() == null ? LocalDateTime.MIN : a.getTriggeredAt();
            LocalDateTime tb = b.getTriggeredAt() == null ? LocalDateTime.MIN : b.getTriggeredAt();
            return tb.compareTo(ta);
        });
        long severe = openAlerts.stream().filter(a -> "严重".equals(a.getLevel())).count();
        List<Map<String, Object>> severeAlerts = new ArrayList<>();
        for (AlertRecord a : openAlerts) {
            if (severeAlerts.size() >= 12) break;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", a.getId());
            m.put("alertNo", a.getAlertNo());
            m.put("deviceId", a.getDeviceId());
            m.put("deviceName", a.getDeviceName());
            m.put("ruleName", a.getRuleName());
            m.put("metricName", a.getMetricName());
            m.put("metricValue", a.getMetricValue());
            m.put("unit", a.getUnit());
            m.put("level", a.getLevel());
            m.put("message", a.getMessage());
            m.put("triggeredAt", a.getTriggeredAt());
            severeAlerts.add(m);
        }
        LocalDateTime trendStart = now.minusHours(23).withMinute(0).withSecond(0).withNano(0);
        List<String> hours = new ArrayList<>();
        Map<String, int[]> buckets = new LinkedHashMap<>();
        DateTimeFormatter fmt = DateTimeFormatter.ofPattern("HH:00");
        for (int i = 23; i >= 0; i--) {
            String h = now.minusHours(i).format(fmt);
            hours.add(h);
            buckets.put(h, new int[]{0, 0});
        }
        for (AlertRecord a : allAlerts) {
            LocalDateTime t = a.getTriggeredAt() != null ? a.getTriggeredAt() : a.getCreatedAt();
            if (t == null || t.isBefore(trendStart) || t.isAfter(now)) continue;
            int[] b = buckets.get(t.format(fmt));
            if (b != null) {
                if ("严重".equals(a.getLevel())) b[0]++; else b[1]++;
            }
        }
        List<Integer> trendSevere = new ArrayList<>();
        List<Integer> trendWarning = new ArrayList<>();
        for (String h : hours) {
            int[] b = buckets.get(h);
            trendSevere.add(b[0]);
            trendWarning.add(b[1]);
        }
        Map<String, Object> alertTrend = new LinkedHashMap<>();
        alertTrend.put("hours", hours);
        alertTrend.put("severe", trendSevere);
        alertTrend.put("warning", trendWarning);

        // ---- 设备状态 + 热力图（复用看板计算，30s 缓存按租户隔离） ----
        long normal = devices.stream().filter(d -> "正常".equals(d.getStatus())).count();
        long repairing = devices.stream().filter(d -> "维修中".equals(d.getStatus())).count();
        long stopped = devices.stream().filter(d -> "停用".equals(d.getStatus())).count();
        Map<String, Object> deviceStatus = new LinkedHashMap<>();
        deviceStatus.put("total", devices.size());
        deviceStatus.put("normal", normal);
        deviceStatus.put("repairing", repairing);
        deviceStatus.put("stopped", stopped);
        Object faultHeatmap = null;
        try {
            faultHeatmap = dashboardService.summary().get("faultHeatmap");
        } catch (Exception ignored) {
        }

        // ---- 协作任务 ----
        List<Map<String, Object>> collabList = new ArrayList<>();
        long collabPending = 0;
        for (WorkOrderCollab c : collabs) {
            if (!"已完成".equals(c.getStatus())) collabPending++;
            if (collabList.size() >= 30) continue;
            WorkOrder o = orderMap.get(c.getOrderId());
            Device d = o == null ? null : devMap.get(o.getDeviceId());
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", c.getId());
            m.put("orderId", c.getOrderId());
            m.put("orderNo", o == null ? "" : o.getOrderNo());
            m.put("orderTitle", o == null ? "" : o.getTitle());
            m.put("orderStatus", o == null ? "" : o.getStatus());
            m.put("deviceName", d == null ? "" : d.getName());
            m.put("deptCode", c.getDeptCode());
            m.put("deptName", c.getDeptName());
            m.put("task", c.getTask());
            m.put("contact", c.getContact());
            m.put("status", c.getStatus());
            m.put("note", c.getNote());
            m.put("creatorName", c.getCreatorName());
            m.put("createdAt", c.getCreatedAt());
            m.put("doneAt", c.getDoneAt());
            collabList.add(m);
        }

        Map<String, Object> kpi = new LinkedHashMap<>();
        kpi.put("deviceTotal", devices.size());
        kpi.put("deviceRepairing", repairing);
        kpi.put("alertOpen", openAlerts.size());
        kpi.put("alertSevere", severe);
        kpi.put("alertWarning", openAlerts.size() - severe);
        kpi.put("orderActive", (long) activeOrders.size());
        kpi.put("orderPending", orders.stream().filter(o -> "待派单".equals(o.getStatus())).count());
        kpi.put("orderUrgentActive", activeOrders.stream().filter(o -> "高".equals(o.get("urgency"))).count());
        kpi.put("engineerCount", engineers.size());
        kpi.put("engineerBusy", busy);
        kpi.put("engineerIdle", engineers.size() - busy);
        kpi.put("collabPending", collabPending);

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("generatedAt", now);
        result.put("kpi", kpi);
        result.put("severeAlerts", severeAlerts);
        result.put("activeOrders", activeOrders);
        result.put("engineerLoads", engineerLoads);
        result.put("alertTrend", alertTrend);
        result.put("deviceStatus", deviceStatus);
        result.put("faultHeatmap", faultHeatmap);
        result.put("collabs", collabList);
        result.put("depts", DEPTS);
        return result;
    }

    public List<WorkOrderCollab> listCollabs(Long orderId) {
        return collabMapper.selectList(new LambdaQueryWrapper<WorkOrderCollab>()
                .eq(WorkOrderCollab::getOrderId, orderId).orderByDesc(WorkOrderCollab::getId));
    }

    @Transactional
    public WorkOrderCollab createCollab(Long orderId, Map<String, Object> req) {
        WorkOrder order = workOrderMapper.selectById(orderId);
        if (order == null) {
            throw new BusinessException("工单不存在");
        }
        String deptCode = String.valueOf(req.getOrDefault("deptCode", "")).trim();
        String deptName = deptName(deptCode);
        if (deptName == null) {
            throw new BusinessException("请选择有效的协作部门");
        }
        String task = String.valueOf(req.getOrDefault("task", "")).trim();
        if (!StringUtils.hasText(task)) {
            throw new BusinessException("请填写协作任务内容");
        }
        if (task.length() > 240) task = task.substring(0, 240);
        String contact = req.get("contact") == null ? null : String.valueOf(req.get("contact")).trim();
        if (contact != null && contact.length() > 60) contact = contact.substring(0, 60);
        LocalDateTime now = LocalDateTime.now();
        AuthContext.LoginUser u = AuthContext.get();
        WorkOrderCollab c = new WorkOrderCollab();
        c.setOrderId(orderId);
        c.setDeptCode(deptCode);
        c.setDeptName(deptName);
        c.setTask(task);
        c.setContact(contact);
        c.setStatus("待响应");
        c.setNote(req.get("note") == null ? null : String.valueOf(req.get("note")).trim());
        c.setCreatedBy(u == null ? null : u.userId());
        c.setCreatorName(u == null ? "系统" : u.realName());
        c.setCreatedAt(now);
        c.setUpdatedAt(now);
        collabMapper.insert(c);
        addLog(orderId, "COLLAB", "跨部门协作调度：" + deptName + " · " + task, now);
        dashboardService.evictCache();
        c.setOrderNo(order.getOrderNo());
        c.setOrderTitle(order.getTitle());
        c.setOrderStatus(order.getStatus());
        return c;
    }

    @Transactional
    public WorkOrderCollab updateCollabStatus(Long id, String status, String note) {
        if (!StringUtils.hasText(status) || !COLLAB_STATUS.contains(status.trim())) {
            throw new BusinessException("协作状态只能是：待响应 / 处理中 / 已完成");
        }
        WorkOrderCollab c = collabMapper.selectById(id);
        if (c == null) {
            throw new BusinessException("协作任务不存在");
        }
        LocalDateTime now = LocalDateTime.now();
        String old = c.getStatus();
        c.setStatus(status.trim());
        if (StringUtils.hasText(note)) c.setNote(note.trim());
        c.setUpdatedAt(now);
        if ("已完成".equals(status.trim())) {
            c.setDoneAt(now);
        } else {
            c.setDoneAt(null);
        }
        collabMapper.updateById(c);
        if (!status.trim().equals(old)) {
            addLog(c.getOrderId(), "COLLAB", "协作任务[" + c.getDeptName() + "]状态：" + old + " → " + status.trim(), now);
            dashboardService.evictCache();
        }
        return c;
    }

    private void addLog(Long orderId, String action, String detail, LocalDateTime time) {
        AuthContext.LoginUser u = AuthContext.get();
        WorkOrderLog log = new WorkOrderLog();
        log.setOrderId(orderId);
        log.setAction(action);
        log.setOperatorId(u == null ? null : u.userId());
        log.setOperatorName(u == null ? "系统" : u.realName());
        log.setDetail(detail);
        log.setCreatedAt(time);
        logMapper.insert(log);
    }
}