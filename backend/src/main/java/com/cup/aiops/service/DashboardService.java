package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.entity.AlertRecord;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceCategory;
import com.cup.aiops.entity.SparePart;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.AlertRecordMapper;
import com.cup.aiops.mapper.DeviceCategoryMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.SparePartMapper;
import com.cup.aiops.mapper.SysUserMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.YearMonth;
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

@Slf4j
@Service
@RequiredArgsConstructor
public class DashboardService {

    private static final String CACHE_KEY = "dashboard:summary:v1";
    private static final List<String> ALL_STATUS = List.of("待派单", "待接单", "维修中", "待验收", "已归档", "已取消");
    private static final List<String> ACTIVE_STATUS = List.of("待派单", "待接单", "维修中", "待验收");

    /** 多租户：每个租户一个看板缓存键 */
    private String cacheKey() {
        return CACHE_KEY + ":t" + com.cup.aiops.common.TenantContext.get();
    }

    private final DeviceMapper deviceMapper;
    private final DeviceCategoryMapper categoryMapper;
    private final WorkOrderMapper workOrderMapper;
    private final SparePartMapper partMapper;
    private final SysUserMapper userMapper;
    private final AlertRecordMapper alertRecordMapper;
    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;

    @SuppressWarnings("unchecked")
    public Map<String, Object> summary() {
        try {
            String cached = redisTemplate.opsForValue().get(cacheKey());
            if (cached != null) {
                return objectMapper.readValue(cached, new TypeReference<Map<String, Object>>() {});
            }
        } catch (Exception e) {
            log.warn("读取看板缓存失败：{}", e.getMessage());
        }
        Map<String, Object> data = compute();
        try {
            redisTemplate.opsForValue().set(cacheKey(), objectMapper.writeValueAsString(data), Duration.ofSeconds(30));
        } catch (Exception e) {
            log.warn("写入看板缓存失败：{}", e.getMessage());
        }
        return data;
    }

    /** 工单 / 设备 / 备件发生变更后由各 Service 调用，保证看板下一次读取为最新数据 */
    public void evictCache() {
        try {
            redisTemplate.delete(cacheKey());
        } catch (Exception e) {
            log.warn("清除看板缓存失败：{}", e.getMessage());
        }
    }

    private Map<String, Object> compute() {
        List<Device> devices = deviceMapper.selectList(null);
        List<WorkOrder> orders = workOrderMapper.selectList(null);
        List<DeviceCategory> categories = categoryMapper.selectList(null);

        Map<String, Object> result = new LinkedHashMap<>();

        // ---- 设备 ----
        long normal = devices.stream().filter(d -> "正常".equals(d.getStatus())).count();
        long repairing = devices.stream().filter(d -> "维修中".equals(d.getStatus())).count();
        long stopped = devices.stream().filter(d -> "停用".equals(d.getStatus())).count();
        LocalDate today = LocalDate.now();
        long maintenanceDue = devices.stream().filter(d -> {
            if (d.getLastMaintenanceDate() == null || d.getMaintenanceCycleDays() == null) return false;
            return d.getLastMaintenanceDate().plusDays(d.getMaintenanceCycleDays()).isBefore(today);
        }).count();
        result.put("deviceTotal", devices.size());
        result.put("deviceNormal", normal);
        result.put("deviceRepairing", repairing);
        result.put("deviceStopped", stopped);
        result.put("deviceMaintenanceDue", maintenanceDue);

        // ---- 工单 ----
        Map<String, Long> statusCount = orders.stream().collect(Collectors.groupingBy(WorkOrder::getStatus, Collectors.counting()));
        long archived = statusCount.getOrDefault("已归档", 0L);
        long cancelled = statusCount.getOrDefault("已取消", 0L);
        long active = orders.stream().filter(o -> ACTIVE_STATUS.contains(o.getStatus())).count();
        long pending = statusCount.getOrDefault("待派单", 0L);
        result.put("orderTotal", orders.size());
        result.put("orderActive", active);
        result.put("orderPending", pending);
        result.put("orderArchived", archived);
        result.put("orderCancelled", cancelled);
        long validTotal = orders.size() - cancelled;
        result.put("completionRate", validTotal == 0 ? 0 : BigDecimal.valueOf(archived * 100.0 / validTotal).setScale(1, RoundingMode.HALF_UP).doubleValue());

        List<WorkOrder> archivedOrders = orders.stream().filter(o -> "已归档".equals(o.getStatus())).collect(Collectors.toList());
        double avgRepair = archivedOrders.stream().filter(o -> o.getRepairHours() != null)
                .mapToDouble(o -> o.getRepairHours().doubleValue()).average().orElse(0);
        long totalRunHours = devices.stream().mapToLong(d -> d.getRunHours() == null ? 0 : d.getRunHours()).sum();
        result.put("mttrHours", BigDecimal.valueOf(avgRepair).setScale(1, RoundingMode.HALF_UP).doubleValue());
        result.put("mtbfHours", archivedOrders.isEmpty() ? 0 : Math.round((double) totalRunHours / archivedOrders.size()));

        List<Map<String, Object>> statusDist = new ArrayList<>();
        for (String s : ALL_STATUS) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("name", s);
            item.put("value", statusCount.getOrDefault(s, 0L));
            statusDist.add(item);
        }
        result.put("statusDistribution", statusDist);

        // ---- 设备类别分布 ----
        Map<Long, Long> devByCat = devices.stream().collect(Collectors.groupingBy(Device::getCategoryId, Collectors.counting()));
        List<Map<String, Object>> categoryDist = new ArrayList<>();
        for (DeviceCategory c : categories) {
            if (devByCat.getOrDefault(c.getId(), 0L) == 0) continue;
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("name", c.getName());
            item.put("value", devByCat.get(c.getId()));
            categoryDist.add(item);
        }
        result.put("categoryDistribution", categoryDist);

        // ---- 故障类型分布（已归档工单，按 fault_type 统计，取前 8 类）----
        Map<String, Long> faultByCat = archivedOrders.stream()
                .collect(Collectors.groupingBy(o -> StringUtils.hasText(o.getFaultType()) ? o.getFaultType() : "其他",
                        Collectors.counting()));
        List<Map<String, Object>> faultDist = faultByCat.entrySet().stream()
                .sorted((a, b) -> Long.compare(b.getValue(), a.getValue()))
                .limit(8)
                .map(e -> {
                    Map<String, Object> item = new LinkedHashMap<>();
                    item.put("name", e.getKey());
                    item.put("value", e.getValue());
                    return item;
                }).collect(Collectors.toList());
        result.put("faultDistribution", faultDist);

        // ---- 设备类别 × 近 6 月故障热力图（按上报工单统计，不含已取消）----
        LocalDateTime heatStart = YearMonth.now().minusMonths(5).atDay(1).atStartOfDay();
        Map<Long, String> catNameMap = new HashMap<>();
        for (DeviceCategory c : categories) catNameMap.put(c.getId(), c.getName());
        Map<Long, Long> devCatMap = new HashMap<>();
        for (Device d : devices) devCatMap.put(d.getId(), d.getCategoryId());
        Map<String, Long> heatMap = new HashMap<>();
        Map<Long, Long> heatCatTotals = new HashMap<>();
        for (WorkOrder o : orders) {
            if ("已取消".equals(o.getStatus()) || o.getCreatedAt() == null || o.getCreatedAt().isBefore(heatStart)) continue;
            Long cid = devCatMap.get(o.getDeviceId());
            if (cid == null || !catNameMap.containsKey(cid)) continue;
            String m = o.getCreatedAt().format(DateTimeFormatter.ofPattern("yyyy-MM"));
            heatMap.merge(cid + "|" + m, 1L, Long::sum);
            heatCatTotals.merge(cid, 1L, Long::sum);
        }
        List<Long> heatCatIds = heatCatTotals.entrySet().stream()
                .sorted((a, b) -> Long.compare(b.getValue(), a.getValue()))
                .limit(8).map(Map.Entry::getKey).collect(Collectors.toList());
        List<String> heatMonths = new ArrayList<>();
        for (int i = 5; i >= 0; i--) {
            heatMonths.add(YearMonth.now().minusMonths(i).format(DateTimeFormatter.ofPattern("yyyy-MM")));
        }
        List<String> heatCats = new ArrayList<>();
        List<List<Object>> heatData = new ArrayList<>();
        for (Long cid : heatCatIds) heatCats.add(catNameMap.get(cid));
        for (int ci = 0; ci < heatCatIds.size(); ci++) {
            for (int mi = 0; mi < heatMonths.size(); mi++) {
                long v = heatMap.getOrDefault(heatCatIds.get(ci) + "|" + heatMonths.get(mi), 0L);
                List<Object> cell = new ArrayList<>();
                cell.add(ci); cell.add(mi); cell.add(v);
                heatData.add(cell);
            }
        }
        Map<String, Object> faultHeatmap = new LinkedHashMap<>();
        faultHeatmap.put("categories", heatCats);
        faultHeatmap.put("months", heatMonths);
        faultHeatmap.put("data", heatData);
        result.put("faultHeatmap", faultHeatmap);

        // ---- 近 6 个月工单趋势 ----
        YearMonth current = YearMonth.now();
        List<String> months = new ArrayList<>();
        for (int i = 5; i >= 0; i--) {
            months.add(current.minusMonths(i).format(DateTimeFormatter.ofPattern("yyyy-MM")));
        }
        Map<String, Long> createdByMonth = orders.stream().filter(o -> o.getCreatedAt() != null)
                .collect(Collectors.groupingBy(o -> o.getCreatedAt().format(DateTimeFormatter.ofPattern("yyyy-MM")), Collectors.counting()));
        Map<String, Long> archivedByMonth = archivedOrders.stream().filter(o -> o.getArchivedAt() != null)
                .collect(Collectors.groupingBy(o -> o.getArchivedAt().format(DateTimeFormatter.ofPattern("yyyy-MM")), Collectors.counting()));
        List<Map<String, Object>> trend = new ArrayList<>();
        for (String m : months) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("month", m);
            item.put("created", createdByMonth.getOrDefault(m, 0L));
            item.put("archived", archivedByMonth.getOrDefault(m, 0L));
            trend.add(item);
        }
        result.put("trend", trend);

        // ---- 最近工单 ----
        Set<Long> uids = new HashSet<>();
        orders.forEach(o -> {
            if (o.getReporterId() != null) uids.add(o.getReporterId());
            if (o.getAssigneeId() != null) uids.add(o.getAssigneeId());
        });
        Map<Long, SysUser> users = uids.isEmpty() ? Map.of()
                : userMapper.selectBatchIds(uids).stream().collect(Collectors.toMap(SysUser::getId, u -> u));
        Map<Long, Device> devMap = devices.stream().collect(Collectors.toMap(Device::getId, d -> d));
        List<Map<String, Object>> recent = orders.stream()
                .sorted(Comparator.comparing((WorkOrder o) -> o.getCreatedAt() == null ? LocalDateTime.MIN : o.getCreatedAt()).reversed())
                .limit(6)
                .map(o -> {
                    Map<String, Object> item = new LinkedHashMap<>();
                    Device d = devMap.get(o.getDeviceId());
                    SysUser r = users.get(o.getReporterId());
                    SysUser a = users.get(o.getAssigneeId());
                    item.put("id", o.getId());
                    item.put("orderNo", o.getOrderNo());
                    item.put("title", o.getTitle());
                    item.put("status", o.getStatus());
                    item.put("urgency", o.getUrgency());
                    item.put("deviceName", d == null ? "" : d.getName());
                    item.put("reporterName", r == null ? "" : r.getRealName());
                    item.put("assigneeName", a == null ? "" : a.getRealName());
                    item.put("createdAt", o.getCreatedAt());
                    return item;
                }).collect(Collectors.toList());
        result.put("recentOrders", recent);

        // ---- 低库存备件 ----
        List<SparePart> lowStock = partMapper.selectList(new LambdaQueryWrapper<SparePart>().orderByAsc(SparePart::getId))
                .stream().filter(p -> p.getStock() <= p.getSafetyStock()).collect(Collectors.toList());
        List<Map<String, Object>> lowPartList = new ArrayList<>();
        for (SparePart p : lowStock) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", p.getId());
            item.put("partNo", p.getPartNo());
            item.put("name", p.getName());
            item.put("stock", p.getStock());
            item.put("safetyStock", p.getSafetyStock());
            item.put("unit", p.getUnit());
            item.put("location", p.getLocation());
            lowPartList.add(item);
        }
        result.put("lowStockParts", lowPartList);

        // ---- 未处理预警 ----
        List<AlertRecord> alerts = alertRecordMapper.selectList(new LambdaQueryWrapper<AlertRecord>()
                .eq(AlertRecord::getStatus, "未处理"));
        long alertSevere = alerts.stream().filter(a -> "严重".equals(a.getLevel())).count();
        result.put("alertOpen", alerts.size());
        result.put("alertSevere", alertSevere);
        result.put("alertWarning", alerts.size() - alertSevere);
        alerts.sort((a, b) -> {
            int la = "严重".equals(a.getLevel()) ? 0 : 1;
            int lb = "严重".equals(b.getLevel()) ? 0 : 1;
            if (la != lb) return la - lb;
            LocalDateTime ta = a.getTriggeredAt() == null ? LocalDateTime.MIN : a.getTriggeredAt();
            LocalDateTime tb = b.getTriggeredAt() == null ? LocalDateTime.MIN : b.getTriggeredAt();
            return tb.compareTo(ta);
        });
        List<Map<String, Object>> recentAlerts = new ArrayList<>();
        for (AlertRecord a : alerts.subList(0, Math.min(5, alerts.size()))) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", a.getId());
            item.put("alertNo", a.getAlertNo());
            item.put("deviceName", a.getDeviceName());
            item.put("ruleName", a.getRuleName());
            item.put("metricName", a.getMetricName());
            item.put("metricValue", a.getMetricValue());
            item.put("unit", a.getUnit());
            item.put("level", a.getLevel());
            item.put("message", a.getMessage());
            item.put("triggeredAt", a.getTriggeredAt());
            recentAlerts.add(item);
        }
        result.put("recentAlerts", recentAlerts);

        Map<String, Object> meta = new HashMap<>();
        meta.put("generatedAt", LocalDateTime.now());
        return result;
    }
}