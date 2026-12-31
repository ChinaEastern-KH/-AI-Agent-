package com.cup.aiops.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PostConstruct;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Service;

import java.io.InputStream;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * P1 机器学习推理服务：
 * 加载 scripts/train_fault_model.py 导出的模型（classpath:models/fault_model.json），
 * 对 12 维风险特征执行标准化 + 逻辑回归（未来 24h/72h 故障概率）+ 岭回归（RUL 小时），
 * 并返回 top 特征贡献用于可解释展示。模型只作为辅助预测，不替代可审计的规则评分。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class RiskMlService {

    private final ObjectMapper objectMapper;
    private Map<String, Object> artifact;
    private Map<String, Object> publicExperiments;
    private List<Map<String, Object>> featureMeta;
    private double[] means;
    private double[] scales;
    private double[] coef24, coef72, coefRul;
    private double intercept24, intercept72, interceptRul;
    private String modelVersion;
    private boolean loaded;

    @PostConstruct
    public void init() {
        try (InputStream in = new ClassPathResource("models/fault_model.json").getInputStream()) {
            @SuppressWarnings("unchecked")
            Map<String, Object> raw = objectMapper.readValue(in, Map.class);
            this.artifact = raw;
            this.modelVersion = str(raw.get("modelVersion"));
            loadModel(raw);
            this.loaded = featureMeta != null && featureMeta.size() == RiskFeatureService.FEATURE_KEYS.size()
                    && coef24.length == featureMeta.size() && coef72.length == featureMeta.size() && coefRul.length == featureMeta.size();
            if (loaded) {
                log.info("P1 故障预测/RUL 模型已加载：{}（{} 维特征）", modelVersion, featureMeta.size());
            } else {
                log.warn("P1 故障预测/RUL 模型格式不完整，推理接口将返回未就绪");
            }
        } catch (Exception e) {
            this.loaded = false;
            log.warn("P1 故障预测/RUL 模型加载失败（不影响规则评分）：{}", e.getMessage());
        }
        // 公开数据集离线实验（UCI AI4I 2020 / NASA C-MAPSS FD001），随 jar 打包供模型卡展示
        try (InputStream in = new ClassPathResource("models/public_dataset_metrics.json").getInputStream()) {
            this.publicExperiments = objectMapper.readValue(in, Map.class);
            log.info("公开数据集实验结果已加载：AI4I 2020 + C-MAPSS FD001");
        } catch (Exception e) {
            this.publicExperiments = null;
            log.warn("公开数据集实验结果加载失败（不影响评分）：{}", e.getMessage());
        }
    }

    @SuppressWarnings("unchecked")
    private void loadModel(Map<String, Object> raw) {
        List<Map<String, Object>> fm = (List<Map<String, Object>>) raw.get("features");
        if (fm == null) return;
        featureMeta = fm;
        int n = fm.size();
        means = new double[n];
        scales = new double[n];
        for (int i = 0; i < n; i++) {
            Map<String, Object> f = fm.get(i);
            means[i] = num(f.get("mean"));
            double sc = num(f.get("scale"));
            scales[i] = sc == 0 ? 1.0 : sc;
        }
        Map<String, Object> models = (Map<String, Object>) raw.get("models");
        if (models == null) return;
        Map<String, Object> m24 = (Map<String, Object>) models.get("fault24h");
        Map<String, Object> m72 = (Map<String, Object>) models.get("fault72h");
        Map<String, Object> mr = (Map<String, Object>) models.get("rul");
        if (m24 == null || m72 == null || mr == null) return;
        coef24 = arr(m24.get("coefficients"));
        coef72 = arr(m72.get("coefficients"));
        coefRul = arr(mr.get("coefficients"));
        intercept24 = num(m24.get("intercept"));
        intercept72 = num(m72.get("intercept"));
        interceptRul = num(mr.get("intercept"));
    }

    public boolean isLoaded() {
        return loaded;
    }

    public String getModelVersion() {
        return modelVersion;
    }

    /** 模型卡（前端实验面板展示指标/特征/对比结果） */
    public Map<String, Object> modelCard() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("loaded", loaded);
        out.put("modelVersion", modelVersion);
        if (artifact != null) {
            out.putAll(artifact);
        }
        Map<String, Object> runtime = new LinkedHashMap<>();
        runtime.put("loaded", loaded);
        runtime.put("featureCount", featureMeta == null ? 0 : featureMeta.size());
        runtime.put("inferenceMode", "Java 进程内标准库推理（无外部云服务）");
        runtime.put("note", "12 维运行时模型指标来自半合成物理仿真测试集；另附 UCI AI4I 2020 与 NASA C-MAPSS 公开数据集独立实验（publicExperiments），特征口径不同、不替换主模型。规则评分仍为主告警依据，ML 概率与 RUL 作为辅助预测。");
        out.put("runtime", runtime);
        if (publicExperiments != null) {
            out.put("publicExperiments", publicExperiments);
        }
        return out;
    }

    /** 对单台设备特征做推理；未加载或维度不符返回 ready=false */
    public Map<String, Object> predict(List<Double> features) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (!loaded || features == null || features.size() != means.length) {
            out.put("ready", false);
            out.put("modelVersion", modelVersion);
            out.put("reason", "模型未加载或特征维度不匹配");
            return out;
        }
        double[] z = new double[means.length];
        for (int i = 0; i < means.length; i++) {
            z[i] = (features.get(i) - means[i]) / scales[i];
        }
        double logit24 = intercept24;
        double logit72 = intercept72;
        double rulRaw = interceptRul;
        List<Map<String, Object>> contributions = new ArrayList<>();
        for (int i = 0; i < z.length; i++) {
            logit24 += coef24[i] * z[i];
            logit72 += coef72[i] * z[i];
            rulRaw += coefRul[i] * z[i];
            Map<String, Object> c = new LinkedHashMap<>();
            String key = RiskFeatureService.FEATURE_KEYS.get(i);
            c.put("key", key);
            c.put("label", RiskFeatureService.FEATURE_LABELS.getOrDefault(key, key));
            c.put("value", round(features.get(i), 2));
            c.put("contribution", round(coef24[i] * z[i], 3));
            contributions.add(c);
        }
        contributions.sort(Comparator.comparingDouble((Map<String, Object> c) -> Math.abs(((Number) c.get("contribution")).doubleValue())).reversed());
        List<Map<String, Object>> top = new ArrayList<>();
        for (int i = 0; i < Math.min(4, contributions.size()); i++) top.add(contributions.get(i));

        double p24 = sigmoid(logit24);
        double p72 = sigmoid(logit72);
        double rul = Math.max(0, Math.min(8760, rulRaw));
        out.put("ready", true);
        out.put("modelVersion", modelVersion);
        out.put("probability24h", round(p24, 4));
        out.put("probability72h", round(p72, 4));
        out.put("predicted24h", p24 >= 0.5);
        out.put("predicted72h", p72 >= 0.5);
        out.put("level", p24 >= 0.7 ? "高" : p24 >= 0.4 ? "中" : "低");
        out.put("rulHours", round(rul, 1));
        out.put("topFeatures", top);
        out.put("note", "概率来自本地逻辑回归模型；仅作辅助参考，告警仍以可解释规则评分为主");
        return out;
    }

    private double sigmoid(double x) {
        if (x > 35) return 1.0;
        if (x < -35) return 0.0;
        return 1.0 / (1.0 + Math.exp(-x));
    }

    private double[] arr(Object v) {
        if (!(v instanceof List<?> list)) return new double[0];
        double[] out = new double[list.size()];
        for (int i = 0; i < list.size(); i++) out[i] = num(list.get(i));
        return out;
    }

    private double num(Object v) {
        return v instanceof Number ? ((Number) v).doubleValue() : 0.0;
    }

    @SuppressWarnings("unchecked")
    private String str(Object v) {
        return v == null ? "" : String.valueOf(v);
    }

    private double round(double v, int digits) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return 0;
        double p = Math.pow(10, digits);
        return Math.round(v * p) / p;
    }
}
