package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.entity.AlertRecord;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.KnowledgeDoc;
import com.cup.aiops.entity.SparePart;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.AlertRecordMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.KnowledgeDocMapper;
import com.cup.aiops.mapper.SparePartMapper;
import com.cup.aiops.mapper.SysUserMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * 角色工作台聚合服务。
 *
 * 不同角色登录后进入同一路由 /workbench，但看到的指标、待办、快捷操作、风险清单完全不同：
 *  - 一线操作工：我的报修、待我评价、可报修设备
 *  - 维修工程师：待我接单、正在维修、待验收、本月绩效、维保到期
 *  - 调度员：待派单池、待验收归档、未处理预警、工程师负载
 *  - 系统管理员：全局设备/工单/预警/低库存/用户/知识库与治理入口
 */
@Service
@RequiredArgsConstructor
public class WorkbenchService {

    private static final DateTimeFormatter DT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm");
    private static final Set<String> ACTIVE_STATUS = Set.of("待派单", "待接单", "维修中", "待验收");

    private final WorkOrderMapper workOrderMapper;
    private final DeviceMapper deviceMapper;
    private final AlertRecordMapper alertRecordMapper;
    private final SparePartMapper sparePartMapper;
    private final SysUserMapper sysUserMapper;
    private final KnowledgeDocMapper knowledgeDocMapper;

    public Map<String, Object> overview() {
        AuthContext.LoginUser user = AuthContext.get();
        if (user == null) {
            return new LinkedHashMap<>();
        }
        List<WorkOrder> orders = workOrderMapper.selectList(new LambdaQueryWrapper<WorkOrder>()
                .orderByDesc(WorkOrder::getCreatedAt));
        List<Device> devices = deviceMapper.selectList(new LambdaQueryWrapper<Device>()
                .orderByAsc(Device::getId));
        Map<Long, String> deviceNames = new HashMap<>();
        for (Device d : devices) {
            deviceNames.put(d.getId(), d.getName());
        }
        Map<Long, SysUser> userMap = new HashMap<>();
        for (SysUser u : sysUserMapper.selectList(null)) {
            userMap.put(u.getId(), u);
        }

        String role = primaryRole(user);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("role", role);
        data.put("roleName", roleName(role));
        data.put("userId", user.userId());
        data.put("realName", user.realName());
        data.put("tenantName", user.tenantName());
        data.put("greeting", greeting(role, user.realName()));
        data.put("generatedAt", LocalDateTime.now().format(DT));

        switch (role) {
            case "ADMIN" -> buildAdmin(data, orders, devices, deviceNames, userMap);
            case "DISPATCHER" -> buildDispatcher(data, orders, devices, deviceNames, userMap);
            case "ENGINEER" -> buildEngineer(data, orders, devices, deviceNames, userMap, user.userId());
            default -> buildOperator(data, orders, devices, deviceNames, userMap, user.userId());
        }
        return data;
    }

    private String primaryRole(AuthContext.LoginUser user) {
        if (user.hasRole("ADMIN")) return "ADMIN";
        if (user.hasRole("DISPATCHER")) return "DISPATCHER";
        if (user.hasRole("ENGINEER")) return "ENGINEER";
        return "OPERATOR";
    }

    private String roleName(String role) {
        return switch (role) {
            case "ADMIN" -> "系统管理员";
            case "DISPATCHER" -> "调度员";
            case "ENGINEER" -> "维修工程师";
            default -> "一线操作工";
        };
    }

    private String greeting(String role, String name) {
        String who = name == null || name.isBlank() ? "同事" : name;
        return switch (role) {
            case "ADMIN" -> who + "，欢迎回来。这里汇总全厂设备、工单、预警与基础数据治理待办。";
            case "DISPATCHER" -> who + "，欢迎回来。先处理待派单与超时风险，再盯未处理预警和工程师负载。";
            case "ENGINEER" -> who + "，欢迎回来。以下是分配给您的维修任务、待验收工单与维保提醒。";
            default -> who + "，欢迎回来。发现设备异常请及时上报，维修完成后别忘了评价。";
        };
    }

    // ------------------------------------------------------------------ 操作工
    private void buildOperator(Map<String, Object> data, List<WorkOrder> orders, List<Device> devices,
                               Map<Long, String> deviceNames, Map<Long, SysUser> userMap, Long uid) {
        List<WorkOrder> mine = orders.stream()
                .filter(o -> uid.equals(o.getReporterId()))
                .collect(Collectors.toList());
        List<WorkOrder> active = mine.stream()
                .filter(o -> ACTIVE_STATUS.contains(o.getStatus()))
                .collect(Collectors.toList());
        List<WorkOrder> pendingRate = mine.stream()
                .filter(o -> "已归档".equals(o.getStatus()) && o.getSatisfactionScore() == null)
                .collect(Collectors.toList());
        long normalDevices = devices.stream().filter(d -> "正常".equals(d.getStatus())).count();

        List<Map<String, Object>> stats = new ArrayList<>();
        stats.add(stat("myReports", "我的报修", mine.size(), "张", "累计上报工单"));
        stats.add(stat("activeReports", "处理中的报修", active.size(), "张", "待派单/待接单/维修中/待验收"));
        stats.add(stat("pendingRate", "待我评价", pendingRate.size(), "张", "已归档未评价工单"));
        stats.add(stat("normalDevices", "可报修设备", normalDevices, "台", "当前状态正常的设备"));
        data.put("stats", stats);

        List<Map<String, Object>> groups = new ArrayList<>();
        groups.add(todoGroup("active", "我的在办工单", "实时跟踪从上报到验收的进度", "/work-orders",
                toOrderItems(active, 6, deviceNames, userMap, uid)));
        groups.add(todoGroup("rate", "待我评价", "维修已归档，请对服务给出满意度评价", "/work-orders",
                toOrderItems(pendingRate, 5, deviceNames, userMap, uid)));
        data.put("todoGroups", groups);

        // 设备状态速览：操作工可快速判断现场设备是否可继续运行
        List<Map<String, Object>> watch = new ArrayList<>();
        for (Device d : devices) {
            boolean due = isMaintenanceDue(d);
            if ("维修中".equals(d.getStatus()) || "停用".equals(d.getStatus()) || due) {
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("id", d.getId());
                item.put("title", d.getName());
                item.put("subtitle", d.getDeviceNo() + " · " + (d.getLocation() == null ? "-" : d.getLocation()));
                item.put("tag", due ? "维保到期" : d.getStatus());
                item.put("tagType", due ? "warning" : ("维修中".equals(d.getStatus()) ? "danger" : "info"));
                item.put("path", "/devices");
                watch.add(item);
                if (watch.size() >= 5) break;
            }
        }
        data.put("watchTitle", "现场设备关注清单");
        data.put("watchList", watch);

        data.put("quickActions", List.of(
                action("report", "上报故障", "扫码/选择设备提交故障工单", "/work-orders?create=1", "danger"),
                action("orders", "我的工单", "仅查看我上报的工单", "/work-orders", "primary"),
                action("devices", "设备台账", "查看设备状态与位置", "/devices", "default"),
                action("ai", "AI 故障自查", "不确定故障原因时先问 AI", "/ai", "default")
        ));
    }

    // ------------------------------------------------------------------ 工程师
    private void buildEngineer(Map<String, Object> data, List<WorkOrder> orders, List<Device> devices,
                               Map<Long, String> deviceNames, Map<Long, SysUser> userMap, Long uid) {
        List<WorkOrder> mine = orders.stream()
                .filter(o -> uid.equals(o.getAssigneeId()))
                .collect(Collectors.toList());
        List<WorkOrder> waitAccept = mine.stream().filter(o -> "待接单".equals(o.getStatus())).collect(Collectors.toList());
        List<WorkOrder> repairing = mine.stream().filter(o -> "维修中".equals(o.getStatus())).collect(Collectors.toList());
        List<WorkOrder> waitArchive = mine.stream().filter(o -> "待验收".equals(o.getStatus())).collect(Collectors.toList());
        List<WorkOrder> archived = mine.stream().filter(o -> "已归档".equals(o.getStatus())).collect(Collectors.toList());

        LocalDateTime monthStart = LocalDate.now().withDayOfMonth(1).atStartOfDay();
        long monthDone = archived.stream().filter(o -> {
            LocalDateTime t = o.getArchivedAt() != null ? o.getArchivedAt() : o.getCompletedAt();
            return t != null && !t.isBefore(monthStart);
        }).count();

        double avgRepair = archived.stream()
                .filter(o -> o.getRepairHours() != null)
                .mapToDouble(o -> o.getRepairHours().doubleValue())
                .average().orElse(0);
        avgRepair = BigDecimal.valueOf(avgRepair).setScale(1, RoundingMode.HALF_UP).doubleValue();
        double avgScore = archived.stream()
                .filter(o -> o.getSatisfactionScore() != null)
                .mapToInt(WorkOrder::getSatisfactionScore)
                .average().orElse(0);
        avgScore = BigDecimal.valueOf(avgScore).setScale(1, RoundingMode.HALF_UP).doubleValue();

        List<Map<String, Object>> stats = new ArrayList<>();
        stats.add(stat("waitAccept", "待我接单", waitAccept.size(), "张", "调度已指派，等待确认接单"));
        stats.add(stat("repairing", "正在维修", repairing.size(), "张", "已接单处理中"));
        stats.add(stat("waitArchive", "待验收", waitArchive.size(), "张", "已提交维修结果"));
        stats.add(stat("monthDone", "本月已归档", monthDone, "张", "本月完成的维修任务"));
        stats.add(stat("avgRepairHours", "平均修复时长", avgRepair, "h", "个人已归档工单平均值"));
        stats.add(stat("avgScore", "服务满意度", avgScore, "分", "上报人评价均值"));
        data.put("stats", stats);

        List<Map<String, Object>> groups = new ArrayList<>();
        groups.add(todoGroup("waitAccept", "待我接单", "请尽快确认接单，避免响应超时", "/work-orders",
                toOrderItems(waitAccept, 6, deviceNames, userMap, uid)));
        groups.add(todoGroup("repairing", "正在维修", "完成后填写维修结果与备件消耗", "/work-orders",
                toOrderItems(repairing, 6, deviceNames, userMap, uid)));
        groups.add(todoGroup("waitArchive", "待验收归档", "等待调度员验收归档，可提前准备说明", "/work-orders",
                toOrderItems(waitArchive, 5, deviceNames, userMap, uid)));
        data.put("todoGroups", groups);

        List<Map<String, Object>> watch = new ArrayList<>();
        for (Device d : devices) {
            boolean due = isMaintenanceDue(d);
            if (due || "维修中".equals(d.getStatus())) {
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("id", d.getId());
                item.put("title", d.getName());
                String cycle = d.getMaintenanceCycleDays() == null ? "-" : d.getMaintenanceCycleDays() + "天";
                item.put("subtitle", d.getDeviceNo() + " · 上次保养 " + (d.getLastMaintenanceDate() == null ? "-" : d.getLastMaintenanceDate())
                        + " · 周期 " + cycle);
                item.put("tag", due ? "维保到期" : d.getStatus());
                item.put("tagType", due ? "warning" : "danger");
                item.put("path", "/devices");
                watch.add(item);
                if (watch.size() >= 6) break;
            }
        }
        data.put("watchTitle", "维保到期与维修中设备");
        data.put("watchList", watch);

        data.put("quickActions", List.of(
                action("orders", "我的工单", "待接单 / 维修中 / 待验收", "/work-orders", "primary"),
                action("ai", "AI 故障诊断", "结合知识库、图谱和设备参数排查", "/ai", "danger"),
                action("spare", "备件库存", "维修前确认备件库存与库位", "/spare-parts", "default"),
                action("knowledge", "维修知识库", "查看手册、规程与历史案例", "/knowledge", "default")
        ));
    }

    // ------------------------------------------------------------------ 调度员
    private void buildDispatcher(Map<String, Object> data, List<WorkOrder> orders, List<Device> devices,
                                 Map<Long, String> deviceNames, Map<Long, SysUser> userMap) {
        List<WorkOrder> pendingAssign = orders.stream().filter(o -> "待派单".equals(o.getStatus())).collect(Collectors.toList());
        List<WorkOrder> waitAccept = orders.stream().filter(o -> "待接单".equals(o.getStatus())).collect(Collectors.toList());
        List<WorkOrder> waitArchive = orders.stream().filter(o -> "待验收".equals(o.getStatus())).collect(Collectors.toList());
        List<WorkOrder> active = orders.stream().filter(o -> ACTIVE_STATUS.contains(o.getStatus())).collect(Collectors.toList());
        LocalDate today = LocalDate.now();
        long todayArchived = orders.stream().filter(o -> o.getArchivedAt() != null && o.getArchivedAt().toLocalDate().equals(today)).count();
        List<AlertRecord> openAlerts = alertRecordMapper.selectList(new LambdaQueryWrapper<AlertRecord>()
                .eq(AlertRecord::getStatus, "未处理").orderByDesc(AlertRecord::getTriggeredAt));
        long severeAlerts = openAlerts.stream().filter(a -> "严重".equals(a.getLevel())).count();

        List<Map<String, Object>> stats = new ArrayList<>();
        stats.add(stat("pendingAssign", "待派单", pendingAssign.size(), "张", "需要调度分配工程师"));
        stats.add(stat("waitAccept", "待接单", waitAccept.size(), "张", "已指派等待工程师确认"));
        stats.add(stat("waitArchive", "待验收归档", waitArchive.size(), "张", "维修完成等待验收"));
        stats.add(stat("activeOrders", "在办工单", active.size(), "张", "全厂当前在办总量"));
        stats.add(stat("openAlerts", "未处理预警", openAlerts.size(), "条", "严重 " + severeAlerts + " 条"));
        stats.add(stat("todayArchived", "今日已归档", todayArchived, "张", "今日完成闭环工单"));
        data.put("stats", stats);

        List<Map<String, Object>> groups = new ArrayList<>();
        groups.add(todoGroup("pendingAssign", "待派单池", "建议优先处理已超时和高紧急度工单", "/work-orders",
                toOrderItems(pendingAssign, 8, deviceNames, userMap, null)));
        groups.add(todoGroup("waitArchive", "待验收归档", "核实维修结果后归档并恢复设备状态", "/work-orders",
                toOrderItems(waitArchive, 6, deviceNames, userMap, null)));
        groups.add(todoGroup("alerts", "未处理预警", "规则引擎实时触发，点击进入预警中心处置", "/alerts",
                toAlertItems(openAlerts, 6)));
        data.put("todoGroups", groups);

        // 工程师负载：在办工单数 / 待接单 / 维修中，辅助派单决策
        Map<Long, List<String>> roles = rolesByUser();
        List<Map<String, Object>> loads = new ArrayList<>();
        for (SysUser u : userMap.values()) {
            List<String> rs = roles.getOrDefault(u.getId(), List.of());
            if (!rs.contains("ENGINEER") || (u.getStatus() != null && u.getStatus() != 1)) continue;
            long uActive = active.stream().filter(o -> u.getId().equals(o.getAssigneeId())).count();
            long uWait = waitAccept.stream().filter(o -> u.getId().equals(o.getAssigneeId())).count();
            long uRepairing = orders.stream().filter(o -> u.getId().equals(o.getAssigneeId()) && "维修中".equals(o.getStatus())).count();
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("userId", u.getId());
            item.put("name", u.getRealName() == null ? u.getUsername() : u.getRealName());
            item.put("workerNo", u.getWorkerNo());
            item.put("activeCount", uActive);
            item.put("waitAccept", uWait);
            item.put("repairing", uRepairing);
            item.put("loadPercent", Math.min(100, (int) (uActive * 20)));
            item.put("loadLabel", uActive == 0 ? "空闲" : (uActive <= 2 ? "适中" : (uActive <= 4 ? "偏高" : "饱和")));
            loads.add(item);
        }
        loads.sort(Comparator.comparingLong((Map<String, Object> m) -> ((Number) m.get("activeCount")).longValue())
                .thenComparing(m -> String.valueOf(m.get("name"))));
        data.put("watchTitle", "工程师负载");
        data.put("watchList", loads);
        data.put("watchType", "load");

        data.put("quickActions", List.of(
                action("orders", "工单调度", "派单 / 一键智能派单 / 验收归档", "/work-orders?status=待派单", "primary"),
                action("command", "应急指挥大屏", "全局态势与跨部门协作", "/command", "danger"),
                action("alerts", "预警中心", "处理设备参数越限预警", "/alerts", "default"),
                action("stats", "绩效统计", "工程师工作量、MTTR 与满意度", "/stats", "default")
        ));
    }

    // ------------------------------------------------------------------ 管理员
    private void buildAdmin(Map<String, Object> data, List<WorkOrder> orders, List<Device> devices,
                            Map<Long, String> deviceNames, Map<Long, SysUser> userMap) {
        List<WorkOrder> pendingAssign = orders.stream().filter(o -> "待派单".equals(o.getStatus())).collect(Collectors.toList());
        List<WorkOrder> waitArchive = orders.stream().filter(o -> "待验收".equals(o.getStatus())).collect(Collectors.toList());
        long activeOrders = orders.stream().filter(o -> ACTIVE_STATUS.contains(o.getStatus())).count();
        List<AlertRecord> openAlerts = alertRecordMapper.selectList(new LambdaQueryWrapper<AlertRecord>()
                .eq(AlertRecord::getStatus, "未处理").orderByDesc(AlertRecord::getTriggeredAt));
        List<SparePart> lowStock = sparePartMapper.selectList(new LambdaQueryWrapper<SparePart>()
                .orderByAsc(SparePart::getId)).stream()
                .filter(p -> p.getStock() != null && p.getSafetyStock() != null && p.getStock() <= p.getSafetyStock())
                .collect(Collectors.toList());
        List<SysUser> users = new ArrayList<>(userMap.values());
        long knowledgeDocs = 0;
        try {
            knowledgeDocs = knowledgeDocMapper.selectCount(null);
        } catch (Exception ignored) {
        }
        long repairingDevices = devices.stream().filter(d -> "维修中".equals(d.getStatus())).count();
        long dueDevices = devices.stream().filter(this::isMaintenanceDue).count();

        List<Map<String, Object>> stats = new ArrayList<>();
        stats.add(stat("deviceTotal", "设备总数", devices.size(), "台", "维修中 " + repairingDevices + " 台"));
        stats.add(stat("activeOrders", "在办工单", activeOrders, "张", "待派单 " + pendingAssign.size() + " 张"));
        stats.add(stat("openAlerts", "未处理预警", openAlerts.size(), "条", "待管理员/调度处置"));
        stats.add(stat("lowStock", "低库存备件", lowStock.size(), "项", "库存不高于安全库存"));
        stats.add(stat("users", "系统用户", users.size(), "人", "含管理员/调度/工程师/操作工"));
        stats.add(stat("knowledgeDocs", "知识文档", knowledgeDocs, "篇", "AI 诊断知识来源"));
        data.put("stats", stats);

        List<Map<String, Object>> groups = new ArrayList<>();
        groups.add(todoGroup("pendingAssign", "待派单工单", "管理员可代调度或检查派单进度", "/work-orders",
                toOrderItems(pendingAssign, 6, deviceNames, userMap, null)));
        groups.add(todoGroup("waitArchive", "待验收归档", "维修已完成，等待验收关闭工单", "/work-orders",
                toOrderItems(waitArchive, 5, deviceNames, userMap, null)));
        groups.add(todoGroup("alerts", "未处理预警", "严重预警优先，进入预警中心处置", "/alerts",
                toAlertItems(openAlerts, 5)));
        data.put("todoGroups", groups);

        List<Map<String, Object>> watch = new ArrayList<>();
        for (SparePart p : lowStock) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", p.getId());
            item.put("title", p.getName());
            item.put("subtitle", p.getPartNo() + " · 库位 " + (p.getLocation() == null ? "-" : p.getLocation()));
            item.put("tag", "库存 " + p.getStock() + " / 安全 " + p.getSafetyStock());
            item.put("tagType", "danger");
            item.put("path", "/spare-parts");
            watch.add(item);
            if (watch.size() >= 6) break;
        }
        data.put("watchTitle", "低库存备件预警");
        data.put("watchList", watch);

        List<Map<String, Object>> actions = new ArrayList<>();
        actions.add(action("users", "用户与角色", "维护管理员/调度/工程师/操作工账号", "/users", "primary"));
        actions.add(action("devices", "设备台账", "设备档案、状态与维保周期", "/devices", "default"));
        actions.add(action("knowledge", "知识库治理", "文档入库、切片与图谱重建", "/knowledge", "default"));
        actions.add(action("spare", "备件管理", "库存、安全库存与库位维护", "/spare-parts", "default"));
        actions.add(action("stats", "运营分析", "MTTR/MTBF 与全局统计", "/dashboard", "default"));
        AuthContext.LoginUser cu = AuthContext.get();
        if (cu != null && "default".equals(cu.tenantCode())) {
            actions.add(action("tenants", "租户管理", "多租户隔离与账号分配", "/tenants", "default"));
        }
        data.put("quickActions", actions);
    }

    // ------------------------------------------------------------------ 通用辅助
    private boolean isMaintenanceDue(Device d) {
        if (d.getMaintenanceCycleDays() == null || d.getLastMaintenanceDate() == null) return false;
        return d.getLastMaintenanceDate().plusDays(d.getMaintenanceCycleDays()).isBefore(LocalDate.now())
                || d.getLastMaintenanceDate().plusDays(d.getMaintenanceCycleDays()).isEqual(LocalDate.now());
    }

    private Map<String, Object> stat(String key, String label, Object value, String unit, String hint) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("key", key);
        m.put("label", label);
        m.put("value", value);
        m.put("unit", unit);
        m.put("hint", hint);
        return m;
    }

    private Map<String, Object> action(String key, String label, String desc, String path, String theme) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("key", key);
        m.put("label", label);
        m.put("desc", desc);
        m.put("path", path);
        m.put("theme", theme);
        return m;
    }

    private Map<String, Object> todoGroup(String key, String title, String subtitle, String path,
                                          List<Map<String, Object>> items) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("key", key);
        m.put("title", title);
        m.put("subtitle", subtitle);
        m.put("path", path);
        m.put("count", items.size());
        m.put("items", items);
        return m;
    }

    private List<Map<String, Object>> toOrderItems(List<WorkOrder> orders, int limit,
                                                   Map<Long, String> deviceNames, Map<Long, SysUser> userMap,
                                                   Long onlyReporter) {
        LocalDateTime now = LocalDateTime.now();
        List<Map<String, Object>> list = new ArrayList<>();
        for (WorkOrder o : orders) {
            if (list.size() >= limit) break;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", o.getId());
            m.put("orderNo", o.getOrderNo());
            m.put("title", o.getTitle());
            m.put("status", o.getStatus());
            m.put("urgency", o.getUrgency());
            m.put("deviceId", o.getDeviceId());
            m.put("deviceName", deviceNames.getOrDefault(o.getDeviceId(), "-"));
            SysUser assignee = o.getAssigneeId() == null ? null : userMap.get(o.getAssigneeId());
            SysUser reporter = o.getReporterId() == null ? null : userMap.get(o.getReporterId());
            m.put("assigneeName", assignee == null ? null : (assignee.getRealName() == null ? assignee.getUsername() : assignee.getRealName()));
            m.put("reporterName", reporter == null ? null : (reporter.getRealName() == null ? reporter.getUsername() : reporter.getRealName()));
            long ageHours = o.getCreatedAt() == null ? 0 : Math.max(0, ChronoUnit.HOURS.between(o.getCreatedAt(), now));
            boolean overdue = switch (o.getStatus()) {
                case "待派单" -> ageHours >= 4;
                case "待接单" -> ageHours >= 2;
                case "维修中" -> ageHours >= 24;
                case "待验收" -> ageHours >= 12;
                default -> false;
            };
            m.put("ageHours", ageHours);
            m.put("overdue", overdue);
            m.put("createdAt", o.getCreatedAt() == null ? null : o.getCreatedAt().format(DT));
            m.put("path", "/work-orders/" + o.getId());
            m.put("actionLabel", switch (o.getStatus()) {
                case "待派单" -> "去派单";
                case "待接单" -> "去接单";
                case "维修中" -> "继续维修";
                case "待验收" -> "查看验收";
                case "已归档" -> (o.getSatisfactionScore() == null && onlyReporter != null && onlyReporter.equals(o.getReporterId())) ? "去评价" : "查看详情";
                default -> "查看详情";
            });
            list.add(m);
        }
        return list;
    }

    private List<Map<String, Object>> toAlertItems(List<AlertRecord> alerts, int limit) {
        List<Map<String, Object>> list = new ArrayList<>();
        for (AlertRecord a : alerts) {
            if (list.size() >= limit) break;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", a.getId());
            m.put("alertNo", a.getAlertNo());
            m.put("title", a.getRuleName() + " · " + (a.getDeviceName() == null ? "未知设备" : a.getDeviceName()));
            m.put("subtitle", a.getMessage());
            m.put("status", a.getStatus());
            m.put("urgency", a.getLevel());
            m.put("level", a.getLevel());
            m.put("metricValue", a.getMetricValue());
            m.put("threshold", a.getThreshold());
            m.put("unit", a.getUnit());
            m.put("createdAt", a.getTriggeredAt() == null ? null : a.getTriggeredAt().format(DT));
            m.put("overdue", "严重".equals(a.getLevel()));
            m.put("tag", a.getLevel());
            m.put("tagType", "严重".equals(a.getLevel()) ? "danger" : "warning");
            m.put("path", "/alerts");
            m.put("actionLabel", "去处理");
            list.add(m);
        }
        return list;
    }

    private Map<Long, List<String>> rolesByUser() {
        Map<Long, List<String>> map = new HashMap<>();
        try {
            for (Map<String, Object> row : sysUserMapper.selectAllUserRoles()) {
                Object uid = row.get("userId");
                Object code = row.get("code");
                if (uid == null || code == null) continue;
                map.computeIfAbsent(((Number) uid).longValue(), k -> new ArrayList<>()).add(String.valueOf(code));
            }
        } catch (Exception ignored) {
        }
        return map;
    }
}
