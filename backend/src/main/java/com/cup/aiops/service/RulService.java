package com.cup.aiops.service;

import com.cup.aiops.entity.Device;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * P1 剩余使用寿命 RUL 预测：
 * 融合「遥测劣化趋势外推」「维保到期窗口」「累计运行时长大修参考」「ML 岭回归预测」四类边界，
 * 取最早到达的约束作为预计剩余可用小时，并给出主导依据与置信度，用于驱动预防性维护排程。
 * 说明：属于可解释工程估计 + ML 辅助，不是物理失效仿真或厂商寿命试验结果。
 */
@Service
@RequiredArgsConstructor
public class RulService {

    private static final int RUNTIME_FULL_HOURS = 20000;
    private static final double MAX_RUL_HOURS = 8760.0;

    public Map<String, Object> estimate(Device d, RiskFeatureService.FeatureResult f,
                                        Map<String, Object> dataQuality, Map<String, Object> ml) {
        List<Map<String, Object>> drivers = new ArrayList<>();
        Double trendBound = null, maintBound = null, runtimeBound = null, mlHours = null;

        // 1) 趋势外推：最危险指标当前风险比距 1.0 还有多少，按近 72h 风险比斜率推算
        if (f.matchedMetrics > 0) {
            if (f.maxRatio >= 1.0) {
                trendBound = 0.0;
                drivers.add(driver("TREND", "劣化趋势外推", 0.0,
                        "指标「" + safe(f.worstMetricName) + "」已达/超过警告阈值（风险比 " + f.worstRatio + "）"));
            } else if (f.worstSlopeDaily > 0.02) {
                double hours = (1.0 - f.worstRatio) / (f.worstSlopeDaily / 24.0);
                hours = Math.max(0, Math.min(MAX_RUL_HOURS, hours));
                trendBound = round1(hours);
                drivers.add(driver("TREND", "劣化趋势外推", trendBound,
                        "指标「" + safe(f.worstMetricName) + "」近 72h 风险比斜率 +" + round1(f.worstSlopeDaily)
                                + "/天，按此速度约 " + round1(hours) + " 小时后逼近警告阈值"));
            } else {
                drivers.add(driver("TREND", "劣化趋势外推", null, "当前指标未呈明显劣化趋势，无法由斜率外推"));
            }
        }

        // 2) 维保到期窗口
        if (d.getLastMaintenanceDate() != null && d.getMaintenanceCycleDays() != null && d.getMaintenanceCycleDays() > 0) {
            LocalDate due = d.getLastMaintenanceDate().plusDays(d.getMaintenanceCycleDays());
            long days = ChronoUnit.DAYS.between(LocalDate.now(), due);
            if (days <= 0) {
                maintBound = 0.0;
                drivers.add(driver("MAINTENANCE", "维保窗口", 0.0,
                        "维保已逾期 " + (-days) + " 天（应于 " + due + " 前完成），应立即安排预防性维保"));
            } else {
                maintBound = Math.min(MAX_RUL_HOURS, days * 24.0);
                drivers.add(driver("MAINTENANCE", "维保窗口", maintBound,
                        "距下次维保还有 " + days + " 天（到期日 " + due + "）"));
            }
        } else {
            drivers.add(driver("MAINTENANCE", "维保窗口", null, "未设置维保周期，无法按维保窗口估计"));
        }

        // 3) 运行时长大修参考
        int runHours = d.getRunHours() == null ? 0 : d.getRunHours();
        runtimeBound = Math.max(0, Math.min(MAX_RUL_HOURS, RUNTIME_FULL_HOURS - runHours));
        if (runHours >= RUNTIME_FULL_HOURS) {
            runtimeBound = 0.0;
            drivers.add(driver("RUNTIME", "运行时长", 0.0,
                    "累计运行 " + runHours + " h，已达/超过 20000h 大修参考阈值"));
        } else {
            drivers.add(driver("RUNTIME", "运行时长", round1(runtimeBound),
                    "累计运行 " + runHours + " h，距 20000h 大修参考阈值约 " + round1(runtimeBound) + " h"));
        }

        // 4) ML 岭回归 RUL
        if (ml != null && Boolean.TRUE.equals(ml.get("ready")) && ml.get("rulHours") instanceof Number) {
            mlHours = round1(((Number) ml.get("rulHours")).doubleValue());
            drivers.add(driver("ML_RUL", "岭回归 RUL", mlHours,
                    "12维特征岭回归模型预测剩余 " + mlHours + " 小时（半合成仿真样本训练）"));
        }

        Double best = null;
        String bestType = null;
        Map<String, Double> bounds = new LinkedHashMap<>();
        bounds.put("trend", trendBound);
        bounds.put("maintenance", maintBound);
        bounds.put("runtime", runtimeBound);
        bounds.put("ml", mlHours);
        for (Map.Entry<String, Double> e : bounds.entrySet()) {
            if (e.getValue() == null) continue;
            if (best == null || e.getValue() < best) {
                best = e.getValue();
                bestType = e.getKey();
            }
        }
        if (best == null) best = 720.0;
        best = Math.max(0, Math.min(MAX_RUL_HOURS, best));
        best = round1(best);

        String confidence;
        String qualityConf = dataQuality == null ? "低" : String.valueOf(dataQuality.getOrDefault("confidence", "低"));
        if ("无".equals(qualityConf) || "低".equals(qualityConf)) confidence = "低";
        else if (f.sampleCoverage >= 0.67) confidence = "高";
        else if (f.sampleCoverage >= 0.25) confidence = "中";
        else confidence = "低";

        String basis;
        if ("trend".equals(bestType)) {
            if (best != null && best <= 0.0) {
                basis = "指标「" + safe(f.worstMetricName) + "」当前已达到/超过警告阈值（风险比 " + f.worstRatio + "），剩余可用时间按 0 计";
            } else {
                basis = "由指标「" + safe(f.worstMetricName) + "」劣化斜率外推：约 " + best + " 小时后逼近警告阈值";
            }
        } else if ("maintenance".equals(bestType)) {
            basis = best <= 0 ? "维保已逾期，剩余可用时间按 0 计，应立即安排维保"
                    : "受下次维保窗口约束：距下次维保约 " + round1(best / 24.0) + " 天";
        } else if ("runtime".equals(bestType)) {
            basis = best <= 0 ? "累计运行已达 20000h 大修参考阈值，建议安排大修评估"
                    : "受累计运行时长约束：距 20000h 大修参考阈值约 " + best + " 小时";
        } else {
            basis = "岭回归模型基于趋势、维保、运行时长等 12 维特征预测剩余 " + best + " 小时";
        }
        // 数据质量差时明确提示降级
        if (dataQuality != null && "低".equals(dataQuality.get("confidence"))) {
            basis = basis + "；当前数据质量偏低（" + dataQuality.get("summary") + "），结果仅供参考";
        }

        LocalDate adviceDate = LocalDate.now().plusDays((long) Math.ceil(best / 24.0));
        String maintenanceAdvice;
        if (best <= 0) maintenanceAdvice = "立即安排停机检查/预防性维保";
        else if (best <= 72) maintenanceAdvice = "建议 3 天内安排预防性维保（" + adviceDate + " 前）";
        else if (best <= 720) maintenanceAdvice = "建议 30 天内安排预防性维保（" + adviceDate + " 前）";
        else maintenanceAdvice = "按现有维保周期执行，持续跟踪趋势";

        String level;
        if (best <= 72) level = "紧急";
        else if (best <= 168) level = "偏高";
        else if (best <= 720) level = "中";
        else level = "充足";

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("remainingHours", best);
        out.put("remainingDays", round1(best / 24.0));
        out.put("level", level);
        out.put("confidence", confidence);
        out.put("method", "趋势外推/维保窗口/运行时长/ML岭回归 多边界取最小");
        out.put("limitingFactor", bestType == null ? "DEFAULT" : bestType.toUpperCase());
        out.put("basis", basis);
        out.put("maintenanceAdvice", maintenanceAdvice);
        out.put("recommendedMaintenanceDate", adviceDate.toString());
        out.put("bounds", bounds);
        out.put("drivers", drivers);
        out.put("generatedAt", java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm").format(java.time.LocalDateTime.now()));
        return out;
    }

    private Map<String, Object> driver(String type, String label, Double hours, String detail) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("type", type);
        m.put("label", label);
        m.put("hours", hours);
        m.put("detail", detail);
        return m;
    }

    private String safe(String s) {
        return StringUtils.hasText(s) ? s : "指标";
    }

    private double round1(double v) {
        return BigDecimal.valueOf(v).setScale(1, RoundingMode.HALF_UP).doubleValue();
    }
}
