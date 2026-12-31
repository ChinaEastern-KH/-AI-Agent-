package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.entity.RiskModelConfig;
import com.cup.aiops.mapper.RiskModelConfigMapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 风险评分模型配置（P1 可配置权重与阈值）：
 * 每租户最多一行配置；不存在时使用默认权重 35/10/15/20/10/10 与阈值 70/55/35。
 * 更新时校验权重合计=100、0<=中<高<紧急<=100，并递增版本号留痕。
 */
@Service
@RequiredArgsConstructor
public class RiskModelConfigService {

    public static final List<String> WEIGHT_KEYS = List.of(
            "metricProximity", "trend", "maintenance", "faultFreq30d", "runHours", "currentAbnormal");
    public static final List<String> THRESHOLD_KEYS = List.of("critical", "high", "medium");
    private static final DateTimeFormatter DT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm");

    public static final Map<String, String> WEIGHT_LABELS = new LinkedHashMap<>();
    static {
        WEIGHT_LABELS.put("metricProximity", "指标逼近阈值");
        WEIGHT_LABELS.put("trend", "劣化趋势");
        WEIGHT_LABELS.put("maintenance", "维保倒计时");
        WEIGHT_LABELS.put("faultFreq30d", "近30天故障频次");
        WEIGHT_LABELS.put("runHours", "累计运行时长");
        WEIGHT_LABELS.put("currentAbnormal", "当前异常状态");
    }

    private final RiskModelConfigMapper configMapper;
    private final ObjectMapper objectMapper;

    public static Map<String, Double> defaultWeights() {
        Map<String, Double> w = new LinkedHashMap<>();
        w.put("metricProximity", 35.0);
        w.put("trend", 10.0);
        w.put("maintenance", 15.0);
        w.put("faultFreq30d", 20.0);
        w.put("runHours", 10.0);
        w.put("currentAbnormal", 10.0);
        return w;
    }

    public static Map<String, Double> defaultThresholds() {
        Map<String, Double> t = new LinkedHashMap<>();
        t.put("critical", 70.0);
        t.put("high", 55.0);
        t.put("medium", 35.0);
        return t;
    }

    /** 当前生效配置（无持久化配置时返回默认值） */
    public Resolved load() {
        RiskModelConfig row = selectRow();
        Resolved r = new Resolved();
        r.weights = defaultWeights();
        r.thresholds = defaultThresholds();
        r.version = 0;
        r.persisted = false;
        r.remark = null;
        if (row != null) {
            r.persisted = true;
            r.version = row.getVersion() == null ? 1 : row.getVersion();
            r.remark = row.getRemark();
            r.updatedAt = row.getUpdatedAt();
            r.updaterName = row.getUpdaterName();
            r.weights = mergeNumbers(readMap(row.getWeightsJson()), defaultWeights());
            r.thresholds = mergeNumbers(readMap(row.getThresholdsJson()), defaultThresholds());
            // 兼容手工脏数据：兜底回默认，避免评分故障
            if (!isValidWeights(r.weights) || !isValidThresholds(r.thresholds)) {
                r.weights = defaultWeights();
                r.thresholds = defaultThresholds();
                r.remark = "配置数据异常，已临时使用默认参数";
            }
        }
        return r;
    }

    public Map<String, Object> view() {
        Resolved r = load();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("version", r.version);
        out.put("persisted", r.persisted);
        out.put("weights", r.weights);
        out.put("thresholds", r.thresholds);
        out.put("defaults", Map.of("weights", defaultWeights(), "thresholds", defaultThresholds()));
        Map<String, Object> labels = new LinkedHashMap<>();
        WEIGHT_LABELS.forEach(labels::put);
        out.put("weightLabels", labels);
        out.put("remark", r.remark);
        out.put("updaterName", r.updaterName);
        out.put("updatedAt", r.updatedAt == null ? null : DT.format(r.updatedAt));
        out.put("description", "六因子权重合计必须为 100，阈值需满足 0 ≤ 中风险 < 高风险 < 紧急 ≤ 100；保存后立即对下一次扫描/总览生效并自动递增版本号。");
        return out;
    }

    @Transactional
    public Map<String, Object> update(Map<String, Object> body) {
        if (body == null) throw new BusinessException("缺少配置内容");
        Map<String, Object> weightsRaw = asMap(body.get("weights"));
        Map<String, Object> thresholdsRaw = asMap(body.get("thresholds"));
        if (weightsRaw == null || weightsRaw.isEmpty()) throw new BusinessException("缺少六因子权重 weights");
        if (thresholdsRaw == null || thresholdsRaw.isEmpty()) throw new BusinessException("缺少风险等级阈值 thresholds");

        Map<String, Double> weights = new LinkedHashMap<>();
        for (String k : WEIGHT_KEYS) {
            Double v = parseNum(weightsRaw.get(k), "权重 " + k);
            if (v == null) throw new BusinessException("缺少权重项：" + k + "（" + WEIGHT_LABELS.get(k) + "）");
            weights.put(k, round2(v));
        }
        Map<String, Double> thresholds = new LinkedHashMap<>();
        for (String k : THRESHOLD_KEYS) {
            Double v = parseNum(thresholdsRaw.get(k), "阈值 " + k);
            if (v == null) throw new BusinessException("缺少阈值项：" + k);
            thresholds.put(k, round2(v));
        }
        if (!isValidWeights(weights)) {
            double sum = weights.values().stream().mapToDouble(Double::doubleValue).sum();
            throw new BusinessException("六因子权重必须均 ≥0 且合计为 100（当前合计 " + round2(sum) + "）");
        }
        if (!isValidThresholds(thresholds)) {
            throw new BusinessException("阈值需满足 0 ≤ 中风险 < 高风险 < 紧急 ≤ 100");
        }

        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        RiskModelConfig row = selectRow();
        String remark = body.get("remark") == null ? null : String.valueOf(body.get("remark")).trim();
        if (remark != null && remark.length() > 250) remark = remark.substring(0, 250);
        if (row == null) {
            row = new RiskModelConfig();
            row.setVersion(1);
            row.setWeightsJson(writeJson(weights));
            row.setThresholdsJson(writeJson(thresholds));
            row.setRemark(remark);
            row.setUpdatedBy(u == null ? null : u.userId());
            row.setUpdaterName(u == null ? "系统" : u.realName());
            row.setCreatedAt(now);
            row.setUpdatedAt(now);
            configMapper.insert(row);
        } else {
            row.setVersion((row.getVersion() == null ? 1 : row.getVersion()) + 1);
            row.setWeightsJson(writeJson(weights));
            row.setThresholdsJson(writeJson(thresholds));
            row.setRemark(remark);
            row.setUpdatedBy(u == null ? null : u.userId());
            row.setUpdaterName(u == null ? "系统" : u.realName());
            row.setUpdatedAt(now);
            configMapper.updateById(row);
        }
        return view();
    }

    private RiskModelConfig selectRow() {
        return configMapper.selectOne(new LambdaQueryWrapper<RiskModelConfig>()
                .orderByDesc(RiskModelConfig::getId).last("LIMIT 1"));
    }

    private boolean isValidWeights(Map<String, Double> w) {
        if (w == null || !w.keySet().containsAll(WEIGHT_KEYS)) return false;
        double sum = 0;
        for (String k : WEIGHT_KEYS) {
            Double v = w.get(k);
            if (v == null || v.isNaN() || v.isInfinite() || v < 0) return false;
            sum += v;
        }
        return Math.abs(sum - 100.0) <= 0.2;
    }

    private boolean isValidThresholds(Map<String, Double> t) {
        if (t == null || !t.keySet().containsAll(THRESHOLD_KEYS)) return false;
        Double c = t.get("critical"), h = t.get("high"), m = t.get("medium");
        if (c == null || h == null || m == null) return false;
        for (Double v : List.of(c, h, m)) {
            if (v.isNaN() || v.isInfinite()) return false;
        }
        return m >= 0 && m < h && h < c && c <= 100;
    }

    private Double parseNum(Object v, String label) {
        if (v == null) return null;
        try {
            double d = v instanceof Number ? ((Number) v).doubleValue() : Double.parseDouble(String.valueOf(v).trim());
            if (Double.isNaN(d) || Double.isInfinite(d)) throw new IllegalArgumentException();
            return d;
        } catch (Exception e) {
            throw new BusinessException(label + " 格式错误：" + v);
        }
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> asMap(Object v) {
        return v instanceof Map ? (Map<String, Object>) v : null;
    }

    private Map<String, Double> readMap(String json) {
        if (!StringUtils.hasText(json)) return new LinkedHashMap<>();
        try {
            Map<String, Object> raw = objectMapper.readValue(json, new com.fasterxml.jackson.core.type.TypeReference<Map<String, Object>>() {});
            Map<String, Double> out = new LinkedHashMap<>();
            for (Map.Entry<String, Object> e : raw.entrySet()) {
                if (e.getValue() instanceof Number) out.put(e.getKey(), ((Number) e.getValue()).doubleValue());
            }
            return out;
        } catch (Exception e) {
            return new LinkedHashMap<>();
        }
    }

    private Map<String, Double> mergeNumbers(Map<String, Double> src, Map<String, Double> defaults) {
        Map<String, Double> out = new LinkedHashMap<>();
        for (String k : defaults.keySet()) {
            Double v = src == null ? null : src.get(k);
            out.put(k, v == null ? defaults.get(k) : v);
        }
        return out;
    }

    private String writeJson(Map<String, Double> m) {
        try {
            return objectMapper.writeValueAsString(m);
        } catch (Exception e) {
            throw new BusinessException("配置序列化失败");
        }
    }

    private double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    public static class Resolved {
        public Map<String, Double> weights;
        public Map<String, Double> thresholds;
        public int version;
        public boolean persisted;
        public String remark;
        public LocalDateTime updatedAt;
        public String updaterName;

        public double weight(String key) {
            Double v = weights.get(key);
            return v == null ? 0 : v;
        }

        public double threshold(String key) {
            Double v = thresholds.get(key);
            return v == null ? 0 : v;
        }
    }
}
