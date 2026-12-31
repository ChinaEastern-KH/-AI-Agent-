package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.entity.AlertRecord;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceCategory;
import com.cup.aiops.entity.DeviceMaintenanceRecord;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.DeviceRiskAlert;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.AlertRecordMapper;
import com.cup.aiops.mapper.DeviceCategoryMapper;
import com.cup.aiops.mapper.DeviceMaintenanceRecordMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.DeviceMetricMapper;
import com.cup.aiops.mapper.DeviceRiskAlertMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 设备健康档案与全生命周期时间线：
 * 聚合设备基础信息、健康分/风险评分、最新参数、近 24h 遥测趋势、维保计划与记录、
 * 工单/预警/风险提醒生命周期事件，供设备详情抽屉与答辩演示使用。
 */
@Service
@RequiredArgsConstructor
public class HealthProfileService {

    private static final DateTimeFormatter DT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm");
    private static final DateTimeFormatter DT_SEC = DateTimeFormatter.ofPattern("yyyyMMddHHmmss");

    private final DeviceMapper deviceMapper;
    private final DeviceCategoryMapper categoryMapper;
    private final DeviceMetricMapper metricMapper;
    private final WorkOrderMapper workOrderMapper;
    private final AlertRecordMapper alertRecordMapper;
    private final DeviceRiskAlertMapper riskAlertMapper;
    private final DeviceMaintenanceRecordMapper maintenanceRecordMapper;
    private final RiskService riskService;
    private final TelemetryService telemetryService;

    public Map<String, Object> profile(Long deviceId) {
        Device device = deviceMapper.selectById(deviceId);
        if (device == null) throw new BusinessException("设备不存在");
        DeviceCategory cat = device.getCategoryId() == null ? null : categoryMapper.selectById(device.getCategoryId());
        device.setCategoryName(cat == null ? null : cat.getName());

        Map<String, Object> risk = riskService.deviceAssessment(deviceId);

        // 最新快照参数（每指标保留最新一条）
        List<DeviceMetric> rawMetrics = metricMapper.selectList(new LambdaQueryWrapper<DeviceMetric>()
                .eq(DeviceMetric::getDeviceId, deviceId).orderByAsc(DeviceMetric::getId));
        Map<String, DeviceMetric> latestMetricMap = new LinkedHashMap<>();
        for (DeviceMetric m : rawMetrics) latestMetricMap.put(m.getMetricKey(), m);
        List<DeviceMetric> latestMetrics = new ArrayList<>(latestMetricMap.values());

        List<WorkOrder> orders = workOrderMapper.selectList(new LambdaQueryWrapper<WorkOrder>()
                .eq(WorkOrder::getDeviceId, deviceId).orderByDesc(WorkOrder::getCreatedAt).orderByDesc(WorkOrder::getId));
        List<AlertRecord> alerts = alertRecordMapper.selectList(new LambdaQueryWrapper<AlertRecord>()
                .eq(AlertRecord::getDeviceId, deviceId).orderByDesc(AlertRecord::getTriggeredAt).orderByDesc(AlertRecord::getId));
        List<DeviceRiskAlert> riskAlerts = riskAlertMapper.selectList(new LambdaQueryWrapper<DeviceRiskAlert>()
                .eq(DeviceRiskAlert::getDeviceId, deviceId).orderByDesc(DeviceRiskAlert::getTriggeredAt).orderByDesc(DeviceRiskAlert::getId));
        List<DeviceMaintenanceRecord> records = maintenanceRecordMapper.selectList(new LambdaQueryWrapper<DeviceMaintenanceRecord>()
                .eq(DeviceMaintenanceRecord::getDeviceId, deviceId)
                .orderByDesc(DeviceMaintenanceRecord::getMaintenanceDate).orderByDesc(DeviceMaintenanceRecord::getId));

        Map<String, Object> stats = new LinkedHashMap<>();
        int activeOrders = 0, archivedOrders = 0, cancelledOrders = 0, fault30d = 0;
        double totalHours = 0, totalCost = 0, totalDowntime = 0;
        int hoursCount = 0;
        LocalDateTime lastFaultAt = null;
        LocalDateTime thirtyDaysAgo = LocalDateTime.now().minusDays(30);
        for (WorkOrder o : orders) {
            if ("已归档".equals(o.getStatus())) archivedOrders++;
            else if ("已取消".equals(o.getStatus())) cancelledOrders++;
            else activeOrders++;
            if (!"已取消".equals(o.getStatus())) {
                boolean preventive = "预防性维护".equals(o.getFaultType()) || "RISK_ALERT".equals(o.getSourceType());
                if (o.getRepairHours() != null) { totalHours += o.getRepairHours().doubleValue(); hoursCount++; }
                if (!preventive && o.getCreatedAt() != null && o.getCreatedAt().isAfter(thirtyDaysAgo)) fault30d++;
                if (!preventive && lastFaultAt == null && o.getCreatedAt() != null) lastFaultAt = o.getCreatedAt();
            }
        }
        for (DeviceMaintenanceRecord r : records) {
            if (r.getCost() != null) totalCost += r.getCost().doubleValue();
            if (r.getDowntimeHours() != null) totalDowntime += r.getDowntimeHours().doubleValue();
        }
        stats.put("totalOrders", orders.size());
        stats.put("activeOrders", activeOrders);
        stats.put("archivedOrders", archivedOrders);
        stats.put("cancelledOrders", cancelledOrders);
        stats.put("faultCount30d", fault30d);
        stats.put("avgRepairHours", hoursCount == 0 ? 0 : Math.round(totalHours / hoursCount * 100.0) / 100.0);
        stats.put("totalRepairHours", Math.round(totalHours * 100.0) / 100.0);
        stats.put("totalMaintenanceCost", Math.round(totalCost * 100.0) / 100.0);
        stats.put("totalDowntimeHours", Math.round(totalDowntime * 100.0) / 100.0);
        stats.put("maintenanceRecords", records.size());
        stats.put("alertRecords", alerts.size());
        stats.put("openAlerts", alerts.stream().filter(a -> "未处理".equals(a.getStatus())).count());
        stats.put("riskAlerts", riskAlerts.size());
        stats.put("lastFaultAt", lastFaultAt == null ? null : DT.format(lastFaultAt));

        Map<String, Object> maintenance = new LinkedHashMap<>();
        maintenance.put("lastMaintenanceDate", device.getLastMaintenanceDate());
        maintenance.put("maintenanceCycleDays", device.getMaintenanceCycleDays());
        LocalDate nextDue = device.getLastMaintenanceDate() != null && device.getMaintenanceCycleDays() != null && device.getMaintenanceCycleDays() > 0
                ? device.getLastMaintenanceDate().plusDays(device.getMaintenanceCycleDays()) : null;
        maintenance.put("nextDueDate", nextDue);
        Long daysToDue = nextDue == null ? null : ChronoUnit.DAYS.between(LocalDate.now(), nextDue);
        maintenance.put("daysToDue", daysToDue);
        maintenance.put("overdue", daysToDue != null && daysToDue < 0);
        maintenance.put("dueText", nextDue == null ? "未设置维保周期"
                : (daysToDue < 0 ? "已逾期 " + (-daysToDue) + " 天" : (daysToDue == 0 ? "今天到期" : "距下次维保 " + daysToDue + " 天")));
        maintenance.put("records", records);

        // 全生命周期时间线（倒序）
        List<Map<String, Object>> timeline = new ArrayList<>();
        addEvent(timeline, "DEVICE", "设备建档", device.getName() + " 进入设备台账，位置：" + (device.getLocation() == null ? "-" : device.getLocation()),
                device.getCreatedAt(), "/devices", device.getDeviceNo());
        if (device.getPurchaseDate() != null) {
            addEvent(timeline, "DEVICE", "设备购置", "购置日期 " + device.getPurchaseDate() + "，型号 " + (device.getModel() == null ? "-" : device.getModel()),
                    device.getPurchaseDate().atStartOfDay(), "/devices", null);
        }
        for (WorkOrder o : orders) {
            String link = "/work-orders/" + o.getId();
            addEvent(timeline, "WORK_ORDER", "工单上报", o.getOrderNo() + " " + o.getTitle() + "（" + o.getStatus() + "）", o.getCreatedAt(), link, o.getUrgency());
            if (o.getAssignedAt() != null) addEvent(timeline, "WORK_ORDER", "工单派单", o.getOrderNo() + " 已指派维修工程师", o.getAssignedAt(), link, null);
            if (o.getAcceptedAt() != null) addEvent(timeline, "WORK_ORDER", "工程师接单", o.getOrderNo() + " 开始维修", o.getAcceptedAt(), link, null);
            if (o.getCompletedAt() != null) addEvent(timeline, "WORK_ORDER", "维修完成", o.getOrderNo() + " 提交验收，工时 " + (o.getRepairHours() == null ? "-" : o.getRepairHours() + "h"), o.getCompletedAt(), link, null);
            if (o.getArchivedAt() != null) addEvent(timeline, "WORK_ORDER", "工单归档", o.getOrderNo() + " 验收通过归档", o.getArchivedAt(), link, null);
            if ("已取消".equals(o.getStatus()) && o.getUpdatedAt() != null) addEvent(timeline, "WORK_ORDER", "工单取消", o.getOrderNo() + "：" + (o.getCancelReason() == null ? "已取消" : o.getCancelReason()), o.getUpdatedAt(), link, null);
        }
        for (DeviceMaintenanceRecord r : records) {
            addEvent(timeline, "MAINTENANCE", "维保记录·" + r.getMaintenanceType(), r.getTitle()
                            + (StringUtils.hasText(r.getContent()) ? "：" + r.getContent() : "")
                            + "（执行人 " + (r.getTechnicianName() == null ? "-" : r.getTechnicianName()) + "）",
                    r.getMaintenanceDate().atStartOfDay(), null, r.getRecordNo());
        }
        for (AlertRecord a : alerts) {
            addEvent(timeline, "ALERT", "规则预警·" + a.getLevel(), a.getRuleName() + "：" + a.getMessage()
                            + "（" + a.getStatus() + "）", a.getTriggeredAt(), "/alerts", a.getAlertNo());
        }
        for (DeviceRiskAlert r : riskAlerts) {
            addEvent(timeline, "RISK", "风险预测·" + r.getRiskLevel(), r.getSummary()
                            + (r.getWorkOrderNo() == null ? "" : "（已转工单 " + r.getWorkOrderNo() + "）"),
                    r.getTriggeredAt(), "/alerts", r.getRiskNo());
        }
        timeline.sort(Comparator.comparing((Map<String, Object> e) -> {
            Object t = e.get("time");
            return t == null ? LocalDateTime.MIN : (LocalDateTime) t;
        }).reversed());
        // 限制返回条数，时间线字段另给 timeText 便于前端展示
        if (timeline.size() > 120) timeline = new ArrayList<>(timeline.subList(0, 120));
        for (Map<String, Object> e : timeline) {
            Object t = e.get("time");
            e.put("timeText", t == null ? "-" : DT.format((LocalDateTime) t));
        }

        Map<String, Object> telemetry = telemetryService.series(deviceId, null, 24);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("device", device);
        out.put("risk", risk);
        out.put("latestMetrics", latestMetrics);
        out.put("stats", stats);
        out.put("maintenance", maintenance);
        out.put("timeline", timeline);
        out.put("telemetry", telemetry);
        out.put("generatedAt", DT.format(LocalDateTime.now()));
        return out;
    }

    private void addEvent(List<Map<String, Object>> list, String category, String title, String content,
                          LocalDateTime time, String link, String tag) {
        if (time == null) return;
        Map<String, Object> e = new LinkedHashMap<>();
        e.put("category", category);
        e.put("title", title);
        e.put("content", content);
        e.put("time", time);
        e.put("link", link);
        e.put("tag", tag);
        list.add(e);
    }

    public List<DeviceMaintenanceRecord> maintenanceRecords(Long deviceId) {
        Device device = deviceMapper.selectById(deviceId);
        if (device == null) throw new BusinessException("设备不存在");
        return maintenanceRecordMapper.selectList(new LambdaQueryWrapper<DeviceMaintenanceRecord>()
                .eq(DeviceMaintenanceRecord::getDeviceId, deviceId)
                .orderByDesc(DeviceMaintenanceRecord::getMaintenanceDate).orderByDesc(DeviceMaintenanceRecord::getId));
    }

    @Transactional
    public DeviceMaintenanceRecord addMaintenance(Long deviceId, Map<String, Object> body) {
        Device device = deviceMapper.selectById(deviceId);
        if (device == null) throw new BusinessException("设备不存在");
        if (body == null) body = new LinkedHashMap<>();
        String title = body.get("title") == null ? "" : String.valueOf(body.get("title")).trim();
        if (!StringUtils.hasText(title)) throw new BusinessException("请填写维保标题");
        String type = body.get("maintenanceType") == null ? "保养" : String.valueOf(body.get("maintenanceType")).trim();
        if (!List.of("保养", "点检", "维修", "换件").contains(type)) throw new BusinessException("维保类型只能是 保养/点检/维修/换件");
        LocalDate date = parseDate(body.get("maintenanceDate"));
        if (date == null) date = LocalDate.now();
        LocalDate nextDue = parseDate(body.get("nextDueDate"));
        if (nextDue != null && !nextDue.isAfter(date)) throw new BusinessException("下次到期日期必须晚于本次维保日期");

        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        DeviceMaintenanceRecord rec = new DeviceMaintenanceRecord();
        rec.setRecordNo("MR" + now.format(DT_SEC) + "-" + deviceId);
        rec.setDeviceId(deviceId);
        rec.setMaintenanceType(type);
        rec.setTitle(title);
        rec.setContent(body.get("content") == null ? null : String.valueOf(body.get("content")));
        rec.setTechnicianId(u == null ? null : u.userId());
        rec.setTechnicianName(body.get("technicianName") != null ? String.valueOf(body.get("technicianName"))
                : (u == null ? "系统" : u.realName()));
        rec.setCost(parseDecimal(body.get("cost")));
        rec.setDowntimeHours(parseDecimal(body.get("downtimeHours")));
        rec.setMaintenanceDate(date);
        rec.setNextDueDate(nextDue);
        rec.setCreatedAt(now);
        maintenanceRecordMapper.insert(rec);

        // 同步设备维保基准日期/周期，让风险模型的维保倒计时因子随保养动作更新
        Device upd = new Device();
        upd.setId(deviceId);
        if (device.getLastMaintenanceDate() == null || date.isAfter(device.getLastMaintenanceDate())) {
            upd.setLastMaintenanceDate(date);
        }
        if (nextDue != null) {
            long days = ChronoUnit.DAYS.between(date, nextDue);
            if (days > 0) upd.setMaintenanceCycleDays((int) days);
        }
        deviceMapper.updateById(upd);
        return rec;
    }

    private LocalDate parseDate(Object v) {
        if (v == null || !StringUtils.hasText(String.valueOf(v))) return null;
        return LocalDate.parse(String.valueOf(v).trim());
    }

    private BigDecimal parseDecimal(Object v) {
        if (v == null || !StringUtils.hasText(String.valueOf(v))) return BigDecimal.ZERO;
        try {
            return new BigDecimal(String.valueOf(v).trim());
        } catch (Exception e) {
            throw new BusinessException("金额/工时格式错误：" + v);
        }
    }
}
