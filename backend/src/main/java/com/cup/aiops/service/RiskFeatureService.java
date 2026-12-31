package com.cup.aiops.service;

import com.cup.aiops.entity.AlertRule;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.DeviceTelemetry;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * P1 风险特征工程（与 scripts/train_fault_model.py 的 12 维特征定义保持一致）：
 * 指标最大/平均逼近度、超阈值指标占比、劣化趋势日斜率、波动率、阈值安全余量、
 * 维保剩余/逾期天数、近30天故障频次、运行时长占比、异常状态、遥测样本覆盖度。
 */
@Slf4j
@Service
public class RiskFeatureService {

    public static final List<String> FEATURE_KEYS = List.of(
            "metricMaxRatio", "metricAvgRatio", "metricExceedRatio", "trendSlopeDaily", "volatility",
            "thresholdMargin", "maintenanceRemainingDays", "maintenanceOverdueDays", "faultFreq30dNorm",
            "runHoursRatio", "abnormalScore", "sampleCoverage");

    public static final Map<String, String> FEATURE_LABELS = new LinkedHashMap<>();
    static {
        FEATURE_LABELS.put("metricMaxRatio", "指标最大逼近度");
        FEATURE_LABELS.put("metricAvgRatio", "指标平均逼近度");
        FEATURE_LABELS.put("metricExceedRatio", "超阈值指标占比");
        FEATURE_LABELS.put("trendSlopeDaily", "劣化趋势斜率");
        FEATURE_LABELS.put("volatility", "指标波动率");
        FEATURE_LABELS.put("thresholdMargin", "阈值安全余量");
        FEATURE_LABELS.put("maintenanceRemainingDays", "维保剩余天数");
        FEATURE_LABELS.put("maintenanceOverdueDays", "维保逾期天数");
        FEATURE_LABELS.put("faultFreq30dNorm", "近30天故障频次");
        FEATURE_LABELS.put("runHoursRatio", "运行时长占比");
        FEATURE_LABELS.put("abnormalScore", "当前异常状态");
        FEATURE_LABELS.put("sampleCoverage", "遥测样本覆盖度");
    }

    public FeatureResult extract(Device d, Map<String, AlertRule> metricRules,
                                 Map<String, DeviceMetric> latest,
                                 Map<String, List<DeviceMetric>> history,
                                 Map<String, List<DeviceTelemetry>> telHistory,
                                 int severeOpen, int faults) {
        FeatureResult result = new FeatureResult();
        int matched = 0;
        double maxRatio = 0, sumRatio = 0;
        int exceed = 0;
        double maxSlope = Double.NEGATIVE_INFINITY;
        double bestMargin = 1.0;
        String worstMetricName = null, worstMetricKey = null;
        double worstRatio = 0, worstSlope = 0;
        List<Double> cvs = new ArrayList<>();
        int totalSeriesPoints = 0;

        for (Map.Entry<String, AlertRule> e : metricRules.entrySet()) {
            String key = e.getKey();
            AlertRule rule = e.getValue();
            if (rule.getWarnValue() == null || rule.getWarnValue().doubleValue() <= 0) continue;
            String hKey = d.getId() + "|" + key;
            List<Double> series = buildRiskRatioSeries(rule, telHistory.get(hKey), history.get(hKey), latest.get(hKey));
            if (series == null || series.isEmpty()) continue;
            matched++;
            double last = series.get(series.size() - 1);
            maxRatio = Math.max(maxRatio, last);
            sumRatio += last;
            if (last >= 1.0) exceed++;
            bestMargin = Math.min(bestMargin, 1.0 - last);
            totalSeriesPoints += series.size();
            double slopeDaily = series.size() >= 2 ? slopePerDay(series, telHistory.get(hKey), history.get(hKey)) : 0.0;
            if (slopeDaily > maxSlope) maxSlope = slopeDaily;
            if (last > worstRatio || (last == worstRatio && slopeDaily > worstSlope)) {
                worstRatio = last;
                worstSlope = slopeDaily;
                worstMetricKey = key;
                worstMetricName = ruleName(rule, latest.get(hKey));
            }
            if (series.size() >= 2) {
                double mean = series.stream().mapToDouble(Double::doubleValue).average().orElse(0);
                if (mean > 0) {
                    double var = 0;
                    for (double v : series) var += (v - mean) * (v - mean);
                    double std = Math.sqrt(var / series.size());
                    cvs.add(std / mean);
                }
            }
        }
        if (maxSlope == Double.NEGATIVE_INFINITY) maxSlope = 0;
        double avgRatio = matched == 0 ? 0 : sumRatio / matched;
        double exceedRatio = matched == 0 ? 0 : exceed * 1.0 / matched;
        double volatility = cvs.isEmpty() ? 0 : cvs.stream().mapToDouble(Double::doubleValue).average().orElse(0);
        double margin = 1.0 - maxRatio;
        double sampleCoverage = matched == 0 ? 0 : (totalSeriesPoints * 1.0 / matched) / 12.0;

        // 维保倒计时
        double remainingDays = 180, overdueDays = 0;
        if (d.getLastMaintenanceDate() != null && d.getMaintenanceCycleDays() != null && d.getMaintenanceCycleDays() > 0) {
            LocalDate due = d.getLastMaintenanceDate().plusDays(d.getMaintenanceCycleDays());
            long days = ChronoUnit.DAYS.between(LocalDate.now(), due);
            if (days < 0) {
                overdueDays = Math.min(180, -days);
                remainingDays = 0;
            } else {
                remainingDays = Math.min(180, days);
            }
        }
        double faultNorm = Math.min(1.0, faults / 12.0);
        int runHours = d.getRunHours() == null ? 0 : d.getRunHours();
        double runRatio = Math.min(1.5, runHours / 20000.0);
        double abnormal = Math.min(1.0, ("维修中".equals(d.getStatus()) ? 0.6 : 0.0) + severeOpen * 0.4);

        List<Double> values = new ArrayList<>();
        values.add(round4(clamp(maxRatio, 0, 3)));
        values.add(round4(clamp(avgRatio, 0, 3)));
        values.add(round4(clamp(exceedRatio, 0, 1)));
        values.add(round4(clamp(maxSlope, -1, 1)));
        values.add(round4(clamp(volatility, 0, 1)));
        values.add(round4(clamp(margin, -1, 1)));
        values.add(round4(clamp(remainingDays, 0, 180)));
        values.add(round4(clamp(overdueDays, 0, 180)));
        values.add(round4(clamp(faultNorm, 0, 1)));
        values.add(round4(clamp(runRatio, 0, 1.5)));
        values.add(round4(clamp(abnormal, 0, 1)));
        values.add(round4(clamp(sampleCoverage, 0, 1)));

        result.values = values;
        result.matchedMetrics = matched;
        result.maxRatio = round4(maxRatio);
        result.avgRatio = round4(avgRatio);
        result.exceedRatio = round4(exceedRatio);
        result.maxSlopeDaily = round4(maxSlope);
        result.volatility = round4(volatility);
        result.thresholdMargin = round4(margin);
        result.maintenanceRemainingDays = round4(remainingDays);
        result.maintenanceOverdueDays = round4(overdueDays);
        result.sampleCoverage = round4(sampleCoverage);
        result.worstMetricKey = worstMetricKey;
        result.worstMetricName = worstMetricName;
        result.worstRatio = round4(worstRatio);
        result.worstSlopeDaily = round4(worstSlope);
        return result;
    }

    private List<Double> buildRiskRatioSeries(AlertRule rule, List<DeviceTelemetry> telemetry,
                                               List<DeviceMetric> history, DeviceMetric latest) {
        List<Double> series = new ArrayList<>();
        if (telemetry != null && telemetry.size() >= 2) {
            for (DeviceTelemetry t : telemetry) {
                if (t.getMetricValue() != null) series.add(riskRatio(t.getMetricValue().doubleValue(), rule));
            }
        } else if (history != null && history.size() >= 2) {
            for (DeviceMetric m : history) {
                if (m.getMetricValue() != null) series.add(riskRatio(m.getMetricValue().doubleValue(), rule));
            }
        } else {
            DeviceMetric m = latest;
            if (m != null && m.getMetricValue() != null) series.add(riskRatio(m.getMetricValue().doubleValue(), rule));
        }
        return series;
    }

    /** 风险比：> 型指标 = 值/警告阈值；< 型指标 = 警告阈值/值（值<=0 视为 2.0）。风险比越大越危险。 */
    public double riskRatio(double value, AlertRule rule) {
        double warn = rule.getWarnValue().doubleValue();
        if (warn <= 0) return 0;
        String op = rule.getOperator() == null ? ">" : rule.getOperator().trim();
        if (op.startsWith(">")) return Math.max(0, value) / warn;
        if (value <= 0) return 2.0;
        return warn / value;
    }

    /** 用遥测/快照真实时间间隔（小时）拟合风险比斜率，并折算到每 24 小时；无时间戳则按 1 小时步长。 */
    private double slopePerDay(List<Double> series, List<DeviceTelemetry> telemetry, List<DeviceMetric> history) {
        int n = series.size();
        if (n < 2) return 0;
        double[] xs = new double[n];
        boolean hasTelemetryTime = telemetry != null && telemetry.size() == n && telemetry.get(0).getCollectedAt() != null
                && telemetry.get(n - 1).getCollectedAt() != null;
        if (hasTelemetryTime) {
            LocalDateTime last = telemetry.get(n - 1).getCollectedAt();
            for (int i = 0; i < n; i++) {
                xs[i] = Duration.between(last, telemetry.get(i).getCollectedAt()).toMinutes() / 60.0;
            }
            double span = xs[n - 1] - xs[0];
            if (span < 0.01) {
                // 同一时刻批量写入：退化为按序号步长
                for (int i = 0; i < n; i++) xs[i] = i - (n - 1);
            }
        } else if (history != null && history.size() == n && history.get(0).getCollectedAt() != null
                && history.get(n - 1).getCollectedAt() != null) {
            LocalDateTime last = history.get(n - 1).getCollectedAt();
            for (int i = 0; i < n; i++) {
                xs[i] = Duration.between(last, history.get(i).getCollectedAt()).toMinutes() / 60.0;
            }
            if (xs[n - 1] - xs[0] < 0.01) {
                for (int i = 0; i < n; i++) xs[i] = i - (n - 1);
            }
        } else {
            for (int i = 0; i < n; i++) xs[i] = i - (n - 1);
        }
        return leastSquaresSlope(xs, series);
    }

    private double leastSquaresSlope(double[] xs, List<Double> ys) {
        int n = xs.length;
        double mx = 0, my = 0;
        for (int i = 0; i < n; i++) { mx += xs[i]; my += ys.get(i); }
        mx /= n; my /= n;
        double num = 0, den = 0;
        for (int i = 0; i < n; i++) {
            num += (xs[i] - mx) * (ys.get(i) - my);
            den += (xs[i] - mx) * (xs[i] - mx);
        }
        return den < 1e-12 ? 0 : num / den;
    }

    private String ruleName(AlertRule rule, DeviceMetric m) {
        if (StringUtils.hasText(rule.getRuleName())) return rule.getRuleName();
        if (m != null && StringUtils.hasText(m.getMetricName())) return m.getMetricName();
        return rule.getMetricKey();
    }

    private double clamp(double v, double lo, double hi) {
        return Math.max(lo, Math.min(hi, v));
    }

    private double round4(double v) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return 0;
        return Math.round(v * 10000.0) / 10000.0;
    }

    public static class FeatureResult {
        public List<Double> values = new ArrayList<>();
        public int matchedMetrics;
        public double maxRatio, avgRatio, exceedRatio, maxSlopeDaily, volatility, thresholdMargin;
        public double maintenanceRemainingDays, maintenanceOverdueDays, sampleCoverage;
        public String worstMetricKey, worstMetricName;
        public double worstRatio, worstSlopeDaily;
    }
}
