package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.SysUserMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Duration;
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

/**
 * 运维绩效统计：
 * - 按维修工程师聚合：被派单数、归档数、在办数、完成率、平均维修工时、平均响应时长（接单-上报）、
 *   平均闭环时长（归档-上报）、8 小时内完成率、紧急工单完成数、各紧急度归档数、近 6 月归档数；
 * - 全局概览与近 6 个月归档趋势（含每位工程师分月归档数，供堆叠柱状图使用）。
 */
@Service
@RequiredArgsConstructor
public class StatsService {

    private static final Set<String> ACTIVE_STATUS = Set.of("待派单", "待接单", "维修中", "待验收");
    private static final double ON_TIME_HOURS = 8.0;

    private final WorkOrderMapper workOrderMapper;
    private final SysUserMapper userMapper;

    public Map<String, Object> performance() {
        List<WorkOrder> all = workOrderMapper.selectList(null);
        List<SysUser> users = userMapper.selectList(null);
        Map<Long, SysUser> userMap = new HashMap<>();
        for (SysUser u : users) userMap.put(u.getId(), u);

        // 工程师集合：所有拥有 ENGINEER 角色的用户
        Set<Long> engineerIds = new HashSet<>();
        for (Map<String, Object> row : userMapper.selectAllUserRoles()) {
            Object code = row.get("code");
            Object uid = row.get("userId");
            if ("ENGINEER".equals(String.valueOf(code)) && uid instanceof Number n) {
                engineerIds.add(n.longValue());
            }
        }

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("generatedAt", LocalDateTime.now());
        result.put("onTimeThresholdHours", ON_TIME_HOURS);

        // ---------- 全局概览 ----------
        List<WorkOrder> valid = new ArrayList<>();
        for (WorkOrder o : all) {
            if (!"已取消".equals(o.getStatus())) valid.add(o);
        }
        List<WorkOrder> archived = new ArrayList<>();
        for (WorkOrder o : valid) {
            if ("已归档".equals(o.getStatus())) archived.add(o);
        }
        long active = valid.stream().filter(o -> ACTIVE_STATUS.contains(o.getStatus())).count();
        double avgRepair = archived.stream().filter(o -> o.getRepairHours() != null)
                .mapToDouble(o -> o.getRepairHours().doubleValue()).average().orElse(0);
        double avgResolve = avgHours(archived, WorkOrder::getCreatedAt, WorkOrder::getArchivedAt);
        double avgArchive = avgHours(valid, WorkOrder::getCreatedAt, WorkOrder::getAcceptedAt);
        int onTimeDen = 0, onTimeNum = 0;
        for (WorkOrder o : archived) {
            Double h = hoursBetween(o.getAcceptedAt(), o.getCompletedAt());
            if (h != null) {
                onTimeDen++;
                if (h <= ON_TIME_HOURS) onTimeNum++;
            }
        }
        Map<String, Object> overview = new LinkedHashMap<>();
        overview.put("engineerCount", engineerIds.stream().filter(userMap::containsKey).count());
        overview.put("orderTotal", valid.size());
        overview.put("orderArchived", archived.size());
        overview.put("orderActive", active);
        overview.put("completionRate", valid.isEmpty() ? 0 : round1(archived.size() * 100.0 / valid.size()));
        overview.put("avgRepairHours", round1(avgRepair));
        overview.put("avgResponseHours", round1(avgArchive));
        overview.put("avgResolveHours", round1(avgResolve));
        overview.put("onTimeRate", onTimeDen == 0 ? 0 : round1(onTimeNum * 100.0 / onTimeDen));
        List<WorkOrder> ratedAll = archived.stream().filter(o -> o.getSatisfactionScore() != null).collect(java.util.stream.Collectors.toList());
        double avgSatAll = ratedAll.stream().mapToInt(WorkOrder::getSatisfactionScore).average().orElse(0);
        overview.put("avgSatisfaction", Math.round(avgSatAll * 100.0) / 100.0);
        overview.put("ratedCount", ratedAll.size());
        overview.put("satisfactionRate", archived.isEmpty() ? 0 : round1(ratedAll.size() * 100.0 / archived.size()));
        result.put("overview", overview);

        // ---------- 近 6 个月 ----------
        YearMonth current = YearMonth.now();
        List<String> months = new ArrayList<>();
        for (int i = 5; i >= 0; i--) {
            months.add(current.minusMonths(i).format(DateTimeFormatter.ofPattern("yyyy-MM")));
        }

        // ---------- 按工程师聚合 ----------
        List<Map<String, Object>> engineers = new ArrayList<>();
        List<SysUser> engUsers = new ArrayList<>();
        for (Long id : engineerIds) {
            SysUser u = userMap.get(id);
            if (u != null) engUsers.add(u);
        }
        engUsers.sort(Comparator.comparing(SysUser::getId));
        List<String> engNames = new ArrayList<>();
        for (SysUser u : engUsers) engNames.add(u.getRealName());

        Map<String, Map<String, Object>> monthly = new LinkedHashMap<>();
        for (String m : months) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("month", m);
            item.put("total", 0L);
            for (String n : engNames) item.put(n, 0L);
            monthly.put(m, item);
        }

        for (SysUser u : engUsers) {
            List<WorkOrder> mine = new ArrayList<>();
            for (WorkOrder o : valid) {
                if (u.getId().equals(o.getAssigneeId())) mine.add(o);
            }
            List<WorkOrder> mineArchived = new ArrayList<>();
            for (WorkOrder o : mine) {
                if ("已归档".equals(o.getStatus())) mineArchived.add(o);
            }
            long mineActive = mine.stream().filter(o -> ACTIVE_STATUS.contains(o.getStatus())).count();
            double repairAvg = mineArchived.stream().filter(o -> o.getRepairHours() != null)
                    .mapToDouble(o -> o.getRepairHours().doubleValue()).average().orElse(0);
            double repairSum = mineArchived.stream().filter(o -> o.getRepairHours() != null)
                    .mapToDouble(o -> o.getRepairHours().doubleValue()).sum();
            double response = avgHours(mine, WorkOrder::getCreatedAt, WorkOrder::getAcceptedAt);
            double resolve = avgHours(mineArchived, WorkOrder::getCreatedAt, WorkOrder::getArchivedAt);
            int eDen = 0, eNum = 0;
            for (WorkOrder o : mineArchived) {
                Double h = hoursBetween(o.getAcceptedAt(), o.getCompletedAt());
                if (h != null) {
                    eDen++;
                    if (h <= ON_TIME_HOURS) eNum++;
                }
            }
            Map<String, Long> byUrgency = new LinkedHashMap<>();
            byUrgency.put("高", 0L);
            byUrgency.put("中", 0L);
            byUrgency.put("低", 0L);
            Map<String, Long> byMonth = new LinkedHashMap<>();
            for (String m : months) byMonth.put(m, 0L);
            for (WorkOrder o : mineArchived) {
                String urg = StringUtils.hasText(o.getUrgency()) ? o.getUrgency() : "中";
                if (byUrgency.containsKey(urg)) byUrgency.put(urg, byUrgency.get(urg) + 1);
                if (o.getArchivedAt() != null) {
                    String m = o.getArchivedAt().format(DateTimeFormatter.ofPattern("yyyy-MM"));
                    if (byMonth.containsKey(m)) {
                        byMonth.put(m, byMonth.get(m) + 1);
                        Map<String, Object> mi = monthly.get(m);
                        if (mi != null) {
                            mi.put(u.getRealName(), ((Number) mi.get(u.getRealName())).longValue() + 1);
                            mi.put("total", ((Number) mi.get("total")).longValue() + 1);
                        }
                    }
                }
            }
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("userId", u.getId());
            item.put("username", u.getUsername());
            item.put("name", u.getRealName());
            item.put("assigned", mine.size());
            item.put("archived", mineArchived.size());
            item.put("active", mineActive);
            item.put("completionRate", mine.isEmpty() ? 0 : round1(mineArchived.size() * 100.0 / mine.size()));
            item.put("avgRepairHours", round1(repairAvg));
            item.put("totalRepairHours", round1(repairSum));
            item.put("avgResponseHours", round1(response));
            item.put("avgResolveHours", round1(resolve));
            item.put("onTimeRate", eDen == 0 ? 0 : round1(eNum * 100.0 / eDen));
            long ratedCnt = mineArchived.stream().filter(o -> o.getSatisfactionScore() != null).count();
            double avgSat = mineArchived.stream().filter(o -> o.getSatisfactionScore() != null)
                    .mapToInt(WorkOrder::getSatisfactionScore).average().orElse(0);
            item.put("avgSatisfaction", Math.round(avgSat * 100.0) / 100.0);
            item.put("ratedCount", ratedCnt);
            item.put("urgentArchived", byUrgency.get("高"));
            item.put("byUrgency", byUrgency);
            item.put("byMonth", byMonth);
            engineers.add(item);
        }
        result.put("engineers", engineers);
        result.put("monthly", new ArrayList<>(monthly.values()));

        // ---------- 故障类型 TOP（归档工单）----------
        Map<String, Long> faultCount = new HashMap<>();
        for (WorkOrder o : archived) {
            String f = StringUtils.hasText(o.getFaultType()) ? o.getFaultType() : "其他";
            faultCount.merge(f, 1L, Long::sum);
        }
        List<Map<String, Object>> topFaults = new ArrayList<>();
        faultCount.entrySet().stream()
                .sorted((a, b) -> Long.compare(b.getValue(), a.getValue()))
                .limit(8)
                .forEach(e -> {
                    Map<String, Object> it = new LinkedHashMap<>();
                    it.put("name", e.getKey());
                    it.put("value", e.getValue());
                    topFaults.add(it);
                });
        result.put("topFaults", topFaults);
        return result;
    }

    private double avgHours(List<WorkOrder> list, java.util.function.Function<WorkOrder, LocalDateTime> from,
                            java.util.function.Function<WorkOrder, LocalDateTime> to) {
        double sum = 0;
        int n = 0;
        for (WorkOrder o : list) {
            Double h = hoursBetween(from.apply(o), to.apply(o));
            if (h != null) {
                sum += h;
                n++;
            }
        }
        return n == 0 ? 0 : sum / n;
    }

    private Double hoursBetween(LocalDateTime a, LocalDateTime b) {
        if (a == null || b == null) return null;
        double h = Duration.between(a, b).toMinutes() / 60.0;
        return h < 0 ? 0 : h;
    }

    private double round1(double v) {
        return BigDecimal.valueOf(v).setScale(1, RoundingMode.HALF_UP).doubleValue();
    }
}