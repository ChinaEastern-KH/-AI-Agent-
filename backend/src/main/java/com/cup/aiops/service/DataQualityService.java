package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.DeviceTelemetry;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.DeviceMetricMapper;
import com.cup.aiops.mapper.DeviceTelemetryMapper;
import lombok.RequiredArgsConstructor;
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
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * P1 数据质量监测：检测无数据、长时间未上报、指标缺失、传感器突变（尖刺）、缓慢漂移，
 * 输出 0-100 数据质量分与问题清单。风险评分中据此给出置信度/数据质量标记，
 * 避免「没有数据 = 低风险」的误判。
 */
@Service
@RequiredArgsConstructor
public class DataQualityService {

    private static final DateTimeFormatter DT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm");
    public static final double STALE_WARN_HOURS = 24.0;
    public static final double STALE_POOR_HOURS = 72.0;

    private final DeviceMapper deviceMapper;
    private final DeviceMetricMapper metricMapper;
    private final DeviceTelemetryMapper telemetryMapper;

    /** 当前租户数据质量总览（近 30 天遥测用于识别最后上报时间） */
    public Map<String, Object> overview() {
        List<Device> devices = deviceMapper.selectList(new LambdaQueryWrapper<Device>()
                .in(Device::getStatus, List.of("正常", "维修中")).orderByAsc(Device::getId));
        List<DeviceMetric> metrics = metricMapper.selectList(new LambdaQueryWrapper<DeviceMetric>().orderByAsc(DeviceMetric::getId));
        Map<Long, List<DeviceMetric>> byDeviceMetrics = new HashMap<>();
        for (DeviceMetric m : metrics) byDeviceMetrics.computeIfAbsent(m.getDeviceId(), k -> new ArrayList<>()).add(m);
        LocalDateTime since = LocalDateTime.now().minusDays(30);
        List<DeviceTelemetry> telemetry = telemetryMapper.selectList(new LambdaQueryWrapper<DeviceTelemetry>()
                .ge(DeviceTelemetry::getCollectedAt, since)
                .orderByAsc(DeviceTelemetry::getCollectedAt).orderByAsc(DeviceTelemetry::getId));
        Map<Long, List<DeviceTelemetry>> byDeviceTel = new HashMap<>();
        for (DeviceTelemetry t : telemetry) byDeviceTel.computeIfAbsent(t.getDeviceId(), k -> new ArrayList<>()).add(t);

        int good = 0, fair = 0, poor = 0, none = 0, stale = 0;
        double scoreSum = 0;
        List<Map<String, Object>> list = new ArrayList<>();
        for (Device d : devices) {
            Map<String, Object> q = analyze(d, byDeviceMetrics.getOrDefault(d.getId(), List.of()),
                    byDeviceTel.getOrDefault(d.getId(), List.of()));
            String level = String.valueOf(q.get("qualityLevel"));
            if ("良好".equals(level)) good++;
            else if ("一般".equals(level)) fair++;
            else if ("无数据".equals(level)) none++;
            else poor++;
            if (Boolean.TRUE.equals(q.get("stale"))) stale++;
            scoreSum += ((Number) q.get("score")).doubleValue();
            list.add(q);
        }
        list.sort(Comparator.comparingDouble((Map<String, Object> m) -> ((Number) m.get("score")).doubleValue())
                .thenComparingLong(m -> ((Number) m.get("deviceId")).longValue()));
        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("devices", devices.size());
        summary.put("good", good);
        summary.put("fair", fair);
        summary.put("poor", poor);
        summary.put("noData", none);
        summary.put("staleDevices", stale);
        summary.put("avgScore", devices.isEmpty() ? 0 : round(scoreSum / devices.size(), 1));
        summary.put("staleWarnHours", STALE_WARN_HOURS);
        summary.put("stalePoorHours", STALE_POOR_HOURS);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("generatedAt", DT.format(LocalDateTime.now()));
        out.put("summary", summary);
        out.put("devices", list);
        out.put("rule", "最近上报超过 24h 记提醒、超过 72h 数据质量判定为差；近 24h 缺指标、近 72h 传感器突变/缓慢漂移均计入质量分；无数据时风险等级标记为「数据不足」，不判为低风险。");
        return out;
    }

    /** 分析单台设备数据质量（RiskService/健康档案复用；telemetryList 建议传入近 72h 数据） */
    public Map<String, Object> analyze(Device d, List<DeviceMetric> snapshotMetrics, List<DeviceTelemetry> telemetryList) {
        LocalDateTime now = LocalDateTime.now();
        Map<String, DeviceMetric> latestByKey = new LinkedHashMap<>();
        for (DeviceMetric m : snapshotMetrics == null ? List.<DeviceMetric>of() : snapshotMetrics) {
            if (m.getMetricKey() == null) continue;
            DeviceMetric prev = latestByKey.get(m.getMetricKey());
            if (prev == null || (m.getCollectedAt() != null && (prev.getCollectedAt() == null || m.getCollectedAt().isAfter(prev.getCollectedAt())))) {
                latestByKey.put(m.getMetricKey(), m);
            }
        }
        List<DeviceTelemetry> tel = telemetryList == null ? new ArrayList<>() : new ArrayList<>(telemetryList);
        tel.sort(Comparator.comparing((DeviceTelemetry t) -> t.getCollectedAt() == null ? LocalDateTime.MIN : t.getCollectedAt()));

        LocalDateTime lastReport = null;
        for (DeviceMetric m : latestByKey.values()) {
            if (m.getCollectedAt() != null && (lastReport == null || m.getCollectedAt().isAfter(lastReport))) lastReport = m.getCollectedAt();
        }
        for (DeviceTelemetry t : tel) {
            if (t.getCollectedAt() != null && (lastReport == null || t.getCollectedAt().isAfter(lastReport))) lastReport = t.getCollectedAt();
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("deviceId", d.getId());
        out.put("deviceNo", d.getDeviceNo());
        out.put("name", d.getName());
        out.put("status", d.getStatus());
        List<Map<String, Object>> issues = new ArrayList<>();
        if (latestByKey.isEmpty() && tel.isEmpty()) {
            out.put("qualityLevel", "无数据");
            out.put("score", 0);
            out.put("hasData", false);
            out.put("stale", true);
            out.put("lastReportAt", null);
            out.put("ageHours", null);
            out.put("recentPoints24h", 0);
            out.put("recentPoints72h", 0);
            out.put("missingMetrics", List.of());
            out.put("issues", issues);
            out.put("confidence", "无");
            issues.add(issue("NO_DATA", "无监测数据", "设备没有任何指标快照或遥测数据，无法评估风险，需检查采集链路"));
            out.put("summary", "无监测数据（不判定为低风险）");
            return out;
        }

        double ageHours = lastReport == null ? 9999 : Math.max(0, Duration.between(lastReport, now).toMinutes() / 60.0);
        boolean stale = ageHours > STALE_POOR_HOURS;
        double score = 100;
        if (stale) {
            score = Math.min(score, 35);
            issues.add(issue("STALE", "长时间未上报", "最近一次上报距现在 " + round(ageHours, 1) + " 小时（超过 " + (int) STALE_POOR_HOURS + "h），数据已严重滞后"));
        } else if (ageHours > STALE_WARN_HOURS) {
            score = Math.min(score, 70);
            issues.add(issue("STALE_WARN", "数据更新偏旧", "最近一次上报距现在 " + round(ageHours, 1) + " 小时（超过 " + (int) STALE_WARN_HOURS + "h）"));
        }

        LocalDateTime t24 = now.minusHours(24);
        LocalDateTime t72 = now.minusHours(72);
        List<DeviceTelemetry> recent24 = new ArrayList<>();
        List<DeviceTelemetry> recent72 = new ArrayList<>();
        Map<String, List<DeviceTelemetry>> byKey = new LinkedHashMap<>();
        Set<String> recent24Keys = new HashSet<>();
        for (DeviceTelemetry t : tel) {
            if (t.getCollectedAt() == null) continue;
            if (!t.getCollectedAt().isBefore(t72)) {
                recent72.add(t);
                byKey.computeIfAbsent(t.getMetricKey(), k -> new ArrayList<>()).add(t);
            }
            if (!t.getCollectedAt().isBefore(t24)) {
                recent24.add(t);
                recent24Keys.add(t.getMetricKey());
            }
        }
        Set<String> expected = new LinkedHashSet<>(latestByKey.keySet());
        List<String> missing = new ArrayList<>();
        if (recent24.isEmpty()) {
            score -= 15;
            issues.add(issue("NO_TELEMETRY", "近24h无时序遥测", "仅依赖历史快照，趋势与突变检测受限"));
        } else {
            for (String k : expected) {
                if (!recent24Keys.contains(k)) missing.add(k);
            }
            if (!missing.isEmpty()) {
                score -= Math.min(30, missing.size() * 10);
                issues.add(issue("MISSING_METRIC", "指标缺失", "近 24h 缺少指标：" + String.join("、", missing)));
            }
        }

        // 传感器突变：最新值相对此前中位数偏移 >= 50%
        List<String> spikes = new ArrayList<>();
        for (Map.Entry<String, List<DeviceTelemetry>> e : byKey.entrySet()) {
            List<DeviceTelemetry> list = e.getValue();
            if (list.size() < 3) continue;
            List<Double> vals = new ArrayList<>();
            for (DeviceTelemetry t : list) if (t.getMetricValue() != null) vals.add(t.getMetricValue().doubleValue());
            if (vals.size() < 3) continue;
            double last = vals.get(vals.size() - 1);
            List<Double> prev = new ArrayList<>(vals.subList(0, vals.size() - 1));
            prev.sort(Double::compareTo);
            double median = prev.get(prev.size() / 2);
            if (median > 0 && Math.abs(last - median) / median >= 0.5) {
                spikes.add(e.getKey() + "（" + Math.round(median * 100) / 100.0 + "→" + Math.round(last * 100) / 100.0 + "）");
            }
        }
        if (!spikes.isEmpty()) {
            score -= 20;
            issues.add(issue("SPIKE", "疑似传感器突变", "最新读数较此前中位数偏移超过 50%：" + String.join("、", spikes)));
        }

        // 传感器缓慢漂移：>=6 点且 80% 以上同向单调，累计变化 5%~30%
        List<String> drifts = new ArrayList<>();
        for (Map.Entry<String, List<DeviceTelemetry>> e : byKey.entrySet()) {
            List<Double> vals = new ArrayList<>();
            for (DeviceTelemetry t : e.getValue()) if (t.getMetricValue() != null) vals.add(t.getMetricValue().doubleValue());
            if (vals.size() < 6) continue;
            int up = 0, down = 0;
            for (int i = 1; i < vals.size(); i++) {
                if (vals.get(i) > vals.get(i - 1)) up++;
                else if (vals.get(i) < vals.get(i - 1)) down++;
            }
            int steps = vals.size() - 1;
            double mono = Math.max(up, down) * 1.0 / steps;
            double mean = vals.stream().mapToDouble(Double::doubleValue).average().orElse(0);
            double totalPct = mean > 0 ? Math.abs(vals.get(vals.size() - 1) - vals.get(0)) / mean : 0;
            if (mono >= 0.8 && totalPct >= 0.05 && totalPct <= 0.30) {
                drifts.add(e.getKey() + "（累计变化 " + Math.round(totalPct * 100) + "%）");
            }
        }
        if (!drifts.isEmpty()) {
            score -= 15;
            issues.add(issue("DRIFT", "疑似传感器漂移", "近 72h 持续单向缓慢变化：" + String.join("、", drifts)));
        }

        score = Math.max(0, Math.min(100, score));
        String level;
        if (score >= 85) level = "良好";
        else if (score >= 65) level = "一般";
        else if (score >= 40) level = "较差";
        else level = "差";
        String confidence = score >= 85 ? "高" : score >= 60 ? "中" : "低";

        Set<String> recentKeySet = new LinkedHashSet<>();
        for (DeviceTelemetry t : recent24) if (t.getMetricKey() != null) recentKeySet.add(t.getMetricKey());
        out.put("qualityLevel", level);
        out.put("score", Math.round(score * 10.0) / 10.0);
        out.put("hasData", true);
        out.put("stale", stale);
        out.put("lastReportAt", lastReport == null ? null : DT.format(lastReport));
        out.put("ageHours", round(ageHours, 1));
        out.put("recentPoints24h", recent24.size());
        out.put("recentPoints72h", recent72.size());
        out.put("missingMetrics", missing);
        out.put("issues", issues);
        out.put("confidence", confidence);
        out.put("summary", issues.isEmpty()
                ? "数据质量" + level + "（" + Math.round(score) + " 分），指标齐全、更新及时"
                : "数据质量" + level + "（" + Math.round(score) + " 分）：" + issues.get(0).get("label"));
        return out;
    }

    private Map<String, Object> issue(String code, String label, String detail) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("code", code);
        m.put("label", label);
        m.put("detail", detail);
        return m;
    }

    private double round(double v, int digits) {
        double p = Math.pow(10, digits);
        return Math.round(v * p) / p;
    }
}
