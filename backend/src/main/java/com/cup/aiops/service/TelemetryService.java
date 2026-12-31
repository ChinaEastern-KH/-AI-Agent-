package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.entity.AlertRule;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.DeviceTelemetry;
import com.cup.aiops.mapper.AlertRuleMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.DeviceMetricMapper;
import com.cup.aiops.mapper.DeviceTelemetryMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 遥测时序服务：
 * - ingest：写入 device_telemetry 时序点，同时把最新值同步到 device_metric 快照（兼容既有设备详情/AI 诊断）；
 * - series：按设备 + 指标 + 时间窗口返回趋势曲线、统计值与对应阈值；
 * - overview：近 24h 遥测接入概况与离线设备识别。
 */
@Service
@RequiredArgsConstructor
public class TelemetryService {

    private static final int MAX_POINTS_PER_SERIES = 300;

    private final DeviceTelemetryMapper telemetryMapper;
    private final DeviceMetricMapper metricMapper;
    private final DeviceMapper deviceMapper;
    private final AlertRuleMapper ruleMapper;

    @Transactional
    public Map<String, Object> ingest(DeviceTelemetry req) {
        if (req == null || req.getDeviceId() == null) throw new BusinessException("缺少设备ID");
        Device device = deviceMapper.selectById(req.getDeviceId());
        if (device == null) throw new BusinessException("设备不存在");
        if (!StringUtils.hasText(req.getMetricKey())) throw new BusinessException("缺少指标键 metricKey");
        if (req.getMetricValue() == null) throw new BusinessException("缺少指标值 metricValue");

        String key = req.getMetricKey().trim();
        LocalDateTime at = req.getCollectedAt() == null ? LocalDateTime.now() : req.getCollectedAt();
        DeviceTelemetry t = new DeviceTelemetry();
        t.setDeviceId(device.getId());
        t.setMetricKey(key);
        t.setMetricName(StringUtils.hasText(req.getMetricName()) ? req.getMetricName().trim() : key);
        t.setMetricValue(req.getMetricValue().setScale(2, RoundingMode.HALF_UP));
        t.setUnit(req.getUnit());
        t.setSource(StringUtils.hasText(req.getSource()) ? req.getSource().trim() : "simulator");
        t.setCollectedAt(at);
        t.setCreatedAt(LocalDateTime.now());
        telemetryMapper.insert(t);

        // 同步最新快照（device_metric 保持每设备每指标一条最新读数；乱序到达的旧时间点只入历史，不回退快照）
        boolean snapshotUpdated = true;
        DeviceMetric latest = metricMapper.selectOne(new LambdaQueryWrapper<DeviceMetric>()
                .eq(DeviceMetric::getDeviceId, device.getId())
                .eq(DeviceMetric::getMetricKey, key)
                .orderByDesc(DeviceMetric::getId).last("LIMIT 1"));
        if (latest != null && latest.getCollectedAt() != null && at.isBefore(latest.getCollectedAt())) {
            snapshotUpdated = false;
        } else if (latest == null) {
            DeviceMetric m = new DeviceMetric();
            m.setDeviceId(device.getId());
            m.setMetricKey(key);
            m.setMetricName(t.getMetricName());
            m.setMetricValue(t.getMetricValue());
            m.setUnit(t.getUnit());
            m.setCollectedAt(at);
            metricMapper.insert(m);
        } else {
            latest.setMetricName(t.getMetricName());
            latest.setMetricValue(t.getMetricValue());
            latest.setUnit(t.getUnit());
            latest.setCollectedAt(at);
            metricMapper.updateById(latest);
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", t.getId());
        out.put("deviceId", device.getId());
        out.put("deviceName", device.getName());
        out.put("metricKey", key);
        out.put("metricValue", t.getMetricValue());
        out.put("unit", t.getUnit());
        out.put("collectedAt", at);
        out.put("source", t.getSource());
        out.put("snapshotUpdated", snapshotUpdated);
        return out;
    }

    public Map<String, Object> series(Long deviceId, String metricKey, int hours) {
        Device device = deviceMapper.selectById(deviceId);
        if (device == null) throw new BusinessException("设备不存在");
        int h = Math.max(1, Math.min(hours <= 0 ? 24 : hours, 720));
        LocalDateTime since = LocalDateTime.now().minusHours(h);
        LambdaQueryWrapper<DeviceTelemetry> q = new LambdaQueryWrapper<DeviceTelemetry>()
                .eq(DeviceTelemetry::getDeviceId, deviceId)
                .ge(DeviceTelemetry::getCollectedAt, since)
                .orderByAsc(DeviceTelemetry::getCollectedAt).orderByAsc(DeviceTelemetry::getId);
        if (StringUtils.hasText(metricKey)) q.eq(DeviceTelemetry::getMetricKey, metricKey.trim());
        List<DeviceTelemetry> rows = telemetryMapper.selectList(q);

        Map<String, List<DeviceTelemetry>> grouped = new LinkedHashMap<>();
        for (DeviceTelemetry t : rows) grouped.computeIfAbsent(t.getMetricKey(), k -> new ArrayList<>()).add(t);

        List<AlertRule> rules = ruleMapper.selectList(new LambdaQueryWrapper<AlertRule>()
                .eq(AlertRule::getEnabled, 1).orderByAsc(AlertRule::getId));
        Map<String, AlertRule> ruleByKey = new LinkedHashMap<>();
        for (AlertRule r : rules) {
            if ((r.getRuleType() == null || "metric".equals(r.getRuleType())) && StringUtils.hasText(r.getMetricKey())) {
                ruleByKey.putIfAbsent(r.getMetricKey(), r);
            }
        }

        List<Map<String, Object>> seriesList = new ArrayList<>();
        Set<String> keys = new LinkedHashSet<>(grouped.keySet());
        for (String key : keys) {
            List<DeviceTelemetry> list = grouped.get(key);
            if (list.size() > MAX_POINTS_PER_SERIES) list = list.subList(list.size() - MAX_POINTS_PER_SERIES, list.size());
            List<Map<String, Object>> points = new ArrayList<>();
            double sum = 0, min = Double.MAX_VALUE, max = -Double.MAX_VALUE;
            for (DeviceTelemetry t : list) {
                double v = t.getMetricValue().doubleValue();
                sum += v;
                min = Math.min(min, v);
                max = Math.max(max, v);
                Map<String, Object> p = new LinkedHashMap<>();
                p.put("time", t.getCollectedAt());
                p.put("value", t.getMetricValue());
                points.add(p);
            }
            double first = list.get(0).getMetricValue().doubleValue();
            double last = list.get(list.size() - 1).getMetricValue().doubleValue();
            Map<String, Object> s = new LinkedHashMap<>();
            s.put("metricKey", key);
            s.put("metricName", list.get(0).getMetricName());
            s.put("unit", list.get(0).getUnit());
            s.put("count", list.size());
            s.put("latest", round2(last));
            s.put("min", round2(min));
            s.put("max", round2(max));
            s.put("avg", round2(sum / list.size()));
            s.put("changePct", first == 0 ? 0 : round2((last - first) / Math.abs(first) * 100));
            s.put("points", points);
            AlertRule rule = ruleByKey.get(key);
            if (rule != null) {
                s.put("warnValue", rule.getWarnValue());
                s.put("critValue", rule.getCritValue());
                s.put("ruleName", rule.getRuleName());
                s.put("operator", rule.getOperator());
            }
            seriesList.add(s);
        }

        List<Map<String, Object>> thresholds = new ArrayList<>();
        for (String key : keys) {
            AlertRule r = ruleByKey.get(key);
            if (r == null) continue;
            Map<String, Object> t = new LinkedHashMap<>();
            t.put("metricKey", key);
            t.put("ruleName", r.getRuleName());
            t.put("warnValue", r.getWarnValue());
            t.put("critValue", r.getCritValue());
            t.put("unit", r.getUnit());
            t.put("operator", r.getOperator());
            thresholds.add(t);
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("deviceId", deviceId);
        out.put("deviceName", device.getName());
        out.put("hours", h);
        out.put("since", since);
        out.put("totalPoints", rows.size());
        out.put("series", seriesList);
        out.put("thresholds", thresholds);
        return out;
    }

    public Map<String, Object> overview() {
        LocalDateTime since = LocalDateTime.now().minusHours(24);
        LocalDateTime onlineSince = LocalDateTime.now().minusMinutes(15);
        List<DeviceTelemetry> recent = telemetryMapper.selectList(new LambdaQueryWrapper<DeviceTelemetry>()
                .ge(DeviceTelemetry::getCollectedAt, since).orderByDesc(DeviceTelemetry::getCollectedAt));
        Set<Long> reporting = new LinkedHashSet<>();
        Set<Long> online = new LinkedHashSet<>();
        Map<Long, LocalDateTime> lastByDevice = new LinkedHashMap<>();
        for (DeviceTelemetry t : recent) {
            reporting.add(t.getDeviceId());
            if (!lastByDevice.containsKey(t.getDeviceId())) lastByDevice.put(t.getDeviceId(), t.getCollectedAt());
            if (!t.getCollectedAt().isBefore(onlineSince)) online.add(t.getDeviceId());
        }
        List<Device> devices = deviceMapper.selectList(new LambdaQueryWrapper<Device>()
                .in(Device::getStatus, List.of("正常", "维修中")).orderByAsc(Device::getId));
        List<Map<String, Object>> offline = new ArrayList<>();
        for (Device d : devices) {
            if (online.contains(d.getId())) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("deviceId", d.getId());
            m.put("deviceNo", d.getDeviceNo());
            m.put("name", d.getName());
            m.put("status", d.getStatus());
            m.put("lastCollectedAt", lastByDevice.get(d.getId()));
            offline.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("windowHours", 24);
        out.put("points24h", recent.size());
        out.put("reportingDevices", reporting.size());
        out.put("onlineDevices", online.size());
        out.put("monitoredDevices", devices.size());
        out.put("offlineDevices", offline);
        out.put("onlineWindowMinutes", 15);
        return out;
    }

    private double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
