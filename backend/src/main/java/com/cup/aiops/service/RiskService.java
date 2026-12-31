package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.entity.AlertRecord;
import com.cup.aiops.entity.AlertRule;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.DeviceRiskAlert;
import com.cup.aiops.entity.DeviceTelemetry;
import com.cup.aiops.entity.RiskFeedback;
import com.cup.aiops.entity.SysTenant;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.AlertRecordMapper;
import com.cup.aiops.mapper.AlertRuleMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.DeviceMetricMapper;
import com.cup.aiops.mapper.DeviceRiskAlertMapper;
import com.cup.aiops.mapper.DeviceTelemetryMapper;
import com.cup.aiops.mapper.RiskFeedbackMapper;
import com.cup.aiops.mapper.SysTenantMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 设备潜在风险预测与主动提醒（多因子可解释加权评分，不依赖外部模型）：
 *  - 指标阈值逼近度 35：最新读数距离警告阈值的比例（>=100% 计满分）；
 *  - 劣化趋势 10：同一指标多次读数中最新值相对前一次向不利方向变化（样本不足记 0）；
 *  - 维保倒计时 15：已逾期/7 天内/30 天内/60 天内分档；
 *  - 近 30 天故障频次 20：非取消工单数按 12 次满分线性计分；
 *  - 累计运行时长 10：相对 20000h 大修参考阈值线性计分；
 *  - 当前异常状态 10：维修中 +6，未处理严重预警每条 +4（封顶 10）。
 * 分数区间：>=70 紧急，>=55 高风险，>=35 中风险，其余低风险。
 * 应用启动、每 60 秒定时、手动 POST /api/risk/evaluate 触发；高风险及以上写入 device_risk_alert 提醒。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class RiskService {

    public static final double WEIGHT_METRIC = 35;
    public static final double WEIGHT_TREND = 10;
    public static final double WEIGHT_MAINTENANCE = 15;
    public static final double WEIGHT_FAULT_FREQ = 20;
    public static final double WEIGHT_RUNTIME = 10;
    public static final double WEIGHT_ABNORMAL = 10;
    public static final double THRESHOLD_CRITICAL = 70;
    public static final double THRESHOLD_HIGH = 55;
    public static final double THRESHOLD_MEDIUM = 35;

    private static final DateTimeFormatter DT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm");
    private static final int FAULT_WINDOW_DAYS = 30;
    private static final int RUNTIME_FULL_HOURS = 20000;

    private final DeviceMapper deviceMapper;
    private final DeviceMetricMapper metricMapper;
    private final AlertRuleMapper ruleMapper;
    private final AlertRecordMapper alertRecordMapper;
    private final WorkOrderMapper workOrderMapper;
    private final DeviceRiskAlertMapper riskAlertMapper;
    private final DeviceTelemetryMapper telemetryMapper;
    private final NotificationService notificationService;
    private final SysTenantMapper tenantMapper;
    private final ObjectMapper objectMapper;
    private final RiskModelConfigService configService;
    private final RiskFeatureService featureService;
    private final RiskMlService riskMlService;
    private final DataQualityService dataQualityService;
    private final RulService rulService;
    private final RiskFeedbackMapper riskFeedbackMapper;
    private final LearningService learningService;

    @EventListener(ApplicationReadyEvent.class)
    public void evaluateOnStartup() {
        try {
            Map<String, Object> r = evaluateAllTenants();
            log.info("启动时设备风险预测扫描完成（全部租户）：{}", r);
        } catch (Exception e) {
            log.warn("启动时设备风险预测扫描失败：{}", e.getMessage());
        }
    }

    @Scheduled(fixedDelay = 60000, initialDelay = 45000)
    public void scheduledEvaluate() {
        try {
            Map<String, Object> r = evaluateAllTenants();
            if (((Number) r.getOrDefault("created", 0)).intValue() > 0
                    || ((Number) r.getOrDefault("escalated", 0)).intValue() > 0) {
                log.info("定时设备风险预测扫描（全部租户）：新建 {} 条，升级 {} 条，更新 {} 条",
                        r.get("created"), r.get("escalated"), r.get("updated"));
            }
        } catch (Exception e) {
            log.warn("定时设备风险预测扫描失败：{}", e.getMessage());
        }
    }

    /** 定时/启动扫描逐租户切换 TenantContext 执行 */
    private Map<String, Object> evaluateAllTenants() {
        List<SysTenant> tenants = tenantMapper.selectList(new LambdaQueryWrapper<SysTenant>()
                .eq(SysTenant::getStatus, 1).orderByAsc(SysTenant::getId));
        int created = 0, escalated = 0, updated = 0, suppressed = 0, highRisk = 0, critical = 0, devices = 0, tenantsDone = 0;
        for (SysTenant t : tenants) {
            TenantContext.set(t.getId());
            try {
                Map<String, Object> r = evaluateCurrentTenant();
                created += ((Number) r.getOrDefault("created", 0)).intValue();
                escalated += ((Number) r.getOrDefault("escalated", 0)).intValue();
                updated += ((Number) r.getOrDefault("updated", 0)).intValue();
                suppressed += ((Number) r.getOrDefault("suppressed", 0)).intValue();
                highRisk += ((Number) r.getOrDefault("highRisk", 0)).intValue();
                critical += ((Number) r.getOrDefault("critical", 0)).intValue();
                devices += ((Number) r.getOrDefault("monitored", 0)).intValue();
                tenantsDone++;
            } catch (Exception e) {
                log.warn("租户 [{}] 设备风险预测扫描失败：{}", t.getCode(), e.getMessage());
            } finally {
                TenantContext.clear();
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("tenants", tenantsDone);
        out.put("monitored", devices);
        out.put("highRisk", highRisk);
        out.put("critical", critical);
        out.put("created", created);
        out.put("escalated", escalated);
        out.put("updated", updated);
        out.put("suppressed", suppressed);
        return out;
    }

    /** 对当前租户执行一次风险评分并生成/更新风险提醒 */
    public Map<String, Object> evaluateCurrentTenant() {
        long start = System.currentTimeMillis();
        List<Device> allDevices = deviceMapper.selectList(new LambdaQueryWrapper<Device>().orderByAsc(Device::getId));
        List<Assessment> assessments = assessAll(allDevices, configService.load());

        List<DeviceRiskAlert> existing = riskAlertMapper.selectList(new LambdaQueryWrapper<DeviceRiskAlert>()
                .orderByAsc(DeviceRiskAlert::getId));
        Map<Long, DeviceRiskAlert> openMap = new HashMap<>();
        Map<Long, DeviceRiskAlert> lastMap = new HashMap<>();
        for (DeviceRiskAlert a : existing) {
            lastMap.put(a.getDeviceId(), a);
            if ("未处理".equals(a.getStatus())) openMap.put(a.getDeviceId(), a);
        }

        LocalDateTime now = LocalDateTime.now();
        int high = 0, critical = 0, medium = 0, low = 0, created = 0, escalated = 0, updated = 0, suppressed = 0, insufficient = 0;
        for (Assessment a : assessments) {
            if ("数据不足".equals(a.level)) insufficient++;
            else if ("紧急".equals(a.level)) critical++;
            else if ("高风险".equals(a.level)) high++;
            else if ("中风险".equals(a.level)) medium++;
            else low++;

            if (rank(a.level) < rank("高风险")) continue;
            Long deviceId = a.device.getId();
            DeviceRiskAlert open = openMap.get(deviceId);
            if (open != null) {
                if (rank(a.level) > rank(open.getRiskLevel())) {
                    applyAlertFields(open, a, now, true);
                    riskAlertMapper.updateById(open);
                    escalated++;
                    notifyRiskAlert(open, now, true);
                } else if (open.getRiskScore() == null || Math.abs(open.getRiskScore().doubleValue() - a.score) >= 0.1) {
                    // 同一未处理提醒：风险分变化时同步最新评分与证据，不重复生成
                    applyAlertFields(open, a, open.getTriggeredAt(), false);
                    riskAlertMapper.updateById(open);
                    updated++;
                }
                continue;
            }
            DeviceRiskAlert last = lastMap.get(deviceId);
            if (last != null && suppressedReason(last, a) != null) {
                suppressed++;
                continue;
            }
            DeviceRiskAlert rec = new DeviceRiskAlert();
            rec.setRiskNo(nextRiskNo(now));
            applyAlertFields(rec, a, now, false);
            rec.setStatus("未处理");
            rec.setCreatedAt(now);
            riskAlertMapper.insert(rec);
            openMap.put(deviceId, rec);
            lastMap.put(deviceId, rec);
            created++;
            notifyRiskAlert(rec, now, false);
        }
        long open = riskAlertMapper.selectCount(new LambdaQueryWrapper<DeviceRiskAlert>()
                .eq(DeviceRiskAlert::getStatus, "未处理"));
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("devices", allDevices.size());
        result.put("monitored", assessments.size());
        result.put("highRisk", high);
        result.put("critical", critical);
        result.put("mediumRisk", medium);
        result.put("lowRisk", low);
        result.put("insufficientData", insufficient);
        result.put("created", created);
        result.put("escalated", escalated);
        result.put("updated", updated);
        result.put("suppressed", suppressed);
        result.put("open", open);
        result.put("durationMs", System.currentTimeMillis() - start);
        return result;
    }

    /** 高风险提醒实时推送到统一通知中心（管理员/调度员），同一提醒同一等级只通知一次 */
    private void notifyRiskAlert(DeviceRiskAlert rec, LocalDateTime now, boolean escalated) {
        try {
            java.util.Set<Long> targets = notificationService.userIdsByRoles("ADMIN", "DISPATCHER");
            if (targets.isEmpty()) return;
            String prefix = "RISK:" + rec.getRiskNo() + ":" + rec.getRiskLevel() + (escalated ? ":ESC" : "");
            notificationService.notifyUsers(targets,
                    "【设备风险" + rec.getRiskLevel() + "】" + rec.getDeviceName() + "（" + num(rec.getRiskScore().doubleValue()) + " 分）",
                    rec.getSummary() + "；建议：" + rec.getSuggestion() + "（" + rec.getRiskWindow() + "）",
                    "风险", "紧急".equals(rec.getRiskLevel()) ? "严重" : "警告",
                    "RISK_ALERT", rec.getId(), "/alerts", prefix);
        } catch (Exception e) {
            log.warn("风险提醒写入通知中心失败：{}", e.getMessage());
        }
    }

    /** 单台设备风险评分（设备健康档案用；停用/报废设备返回 monitored=false） */
    public Map<String, Object> deviceAssessment(Long deviceId) {
        List<Device> allDevices = deviceMapper.selectList(new LambdaQueryWrapper<Device>().orderByAsc(Device::getId));
        List<Assessment> assessments = assessAll(allDevices, configService.load());
        for (Assessment a : assessments) {
            if (a.device.getId().equals(deviceId)) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("monitored", true);
                m.put("deviceId", a.device.getId());
                m.put("riskScore", BigDecimal.valueOf(a.score).setScale(1, RoundingMode.HALF_UP));
                m.put("healthScore", BigDecimal.valueOf(Math.max(0, 100 - a.score)).setScale(1, RoundingMode.HALF_UP));
                m.put("riskLevel", a.level);
                m.put("riskWindow", a.riskWindow);
                m.put("summary", a.summary);
                m.put("suggestion", a.suggestion);
                m.put("factors", a.factors);
                m.put("mlPrediction", a.ml);
                m.put("rul", a.rul);
                m.put("dataQuality", a.dataQuality);
                m.put("confidence", a.confidence);
                m.put("evaluatedAt", DT.format(LocalDateTime.now()));
                return m;
            }
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("monitored", false);
        m.put("deviceId", deviceId);
        m.put("riskScore", 0);
        m.put("healthScore", 0);
        m.put("riskLevel", "未监控");
        m.put("riskWindow", "-");
        m.put("summary", "设备已停用/报废，不参与运行风险评分");
        m.put("suggestion", "确认设备是否报废；如恢复使用请修改设备状态");
        m.put("factors", List.of());
        return m;
    }

    private String suppressedReason(DeviceRiskAlert last, Assessment a) {
        if (last == null) return null;
        if ("已忽略".equals(last.getStatus())) {
            return rank(a.level) > rank(last.getRiskLevel()) ? null : "已忽略且风险等级未升级";
        }
        if ("已处理".equals(last.getStatus())) {
            double lastScore = last.getRiskScore() == null ? 0 : last.getRiskScore().doubleValue();
            boolean escalatedLevel = rank(a.level) > rank(last.getRiskLevel());
            boolean worsened = a.score >= lastScore + 5;
            return (escalatedLevel || worsened) ? null : "已处理且风险未明显加剧";
        }
        return null;
    }

    private void applyAlertFields(DeviceRiskAlert rec, Assessment a, LocalDateTime triggeredAt, boolean updateTrigger) {
        rec.setDeviceId(a.device.getId());
        rec.setDeviceName(a.device.getName());
        rec.setRiskLevel(a.level);
        rec.setRiskScore(BigDecimal.valueOf(a.score).setScale(1, RoundingMode.HALF_UP));
        rec.setRiskWindow(a.riskWindow);
        rec.setFactorsJson(toJson(a.factors));
        rec.setSummary(a.summary);
        rec.setSuggestion(a.suggestion);
        if (updateTrigger || rec.getTriggeredAt() == null) rec.setTriggeredAt(triggeredAt);
    }

    /** 风险总览（当前租户），每次实时计算 */
    public Map<String, Object> overview() {
        RiskModelConfigService.Resolved cfg = configService.load();
        List<Device> allDevices = deviceMapper.selectList(new LambdaQueryWrapper<Device>().orderByAsc(Device::getId));
        List<Assessment> assessments = assessAll(allDevices, cfg);
        assessments.sort(Comparator.comparingDouble((Assessment a) -> "数据不足".equals(a.level) ? -1 : a.score).reversed()
                .thenComparingLong(a -> a.device.getId()));

        int critical = 0, high = 0, medium = 0, low = 0, insufficient = 0, stale = 0, poorQuality = 0;
        double qualityScoreSum = 0;
        List<Map<String, Object>> devices = new ArrayList<>();
        String now = DT.format(LocalDateTime.now());
        for (Assessment a : assessments) {
            if ("数据不足".equals(a.level)) insufficient++;
            else if ("紧急".equals(a.level)) critical++;
            else if ("高风险".equals(a.level)) high++;
            else if ("中风险".equals(a.level)) medium++;
            else low++;
            Map<String, Object> dq = a.dataQuality;
            if (dq != null) {
                if (Boolean.TRUE.equals(dq.get("stale"))) stale++;
                if (!"良好".equals(dq.get("qualityLevel")) && !"一般".equals(dq.get("qualityLevel"))) poorQuality++;
                if (dq.get("score") instanceof Number) qualityScoreSum += ((Number) dq.get("score")).doubleValue();
            }
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("deviceId", a.device.getId());
            m.put("deviceNo", a.device.getDeviceNo());
            m.put("name", a.device.getName());
            m.put("location", a.device.getLocation());
            m.put("status", a.device.getStatus());
            m.put("riskScore", BigDecimal.valueOf(a.score).setScale(1, RoundingMode.HALF_UP));
            m.put("riskLevel", a.level);
            m.put("riskWindow", a.riskWindow);
            m.put("summary", a.summary);
            m.put("suggestion", a.suggestion);
            m.put("factors", a.factors);
            m.put("mlPrediction", a.ml);
            m.put("rul", a.rul);
            m.put("dataQuality", dq);
            m.put("confidence", a.confidence);
            m.put("evaluatedAt", now);
            devices.add(m);
        }
        long openAlerts = riskAlertMapper.selectCount(new LambdaQueryWrapper<DeviceRiskAlert>()
                .eq(DeviceRiskAlert::getStatus, "未处理"));

        Map<String, Object> model = new LinkedHashMap<>();
        model.put("name", "设备潜在风险预测（多因子可解释加权评分 + P1 ML/RUL 辅助）");
        model.put("version", "v2");
        model.put("description", "规则主模型：综合指标阈值逼近度、劣化趋势、维保倒计时、近30天故障频次、累计运行时长与当前异常状态输出 0-100 风险分；P1 新增本地逻辑回归故障概率（24h/72h）、RUL 剩余可用小时与数据质量置信度，ML 不替代可审计规则评分。");
        model.put("windowRule", "紧急/高风险=未来24-72小时；中风险=未来3-7天；低风险=未来7天内低概率；无数据=数据不足（不判定为低风险）");
        model.put("autoScanSeconds", 60);
        model.put("configVersion", cfg.version);
        model.put("configPersisted", cfg.persisted);
        Map<String, Object> weights = new LinkedHashMap<>();
        for (String k : RiskModelConfigService.WEIGHT_KEYS) weights.put(k, cfg.weights.get(k));
        model.put("weights", weights);
        Map<String, Object> thresholds = new LinkedHashMap<>();
        for (String k : RiskModelConfigService.THRESHOLD_KEYS) thresholds.put(k, cfg.thresholds.get(k));
        model.put("thresholds", thresholds);
        model.put("mlModelVersion", riskMlService.getModelVersion());
        model.put("mlReady", riskMlService.isLoaded());

        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("totalDevices", allDevices.size());
        summary.put("monitored", assessments.size());
        summary.put("excluded", allDevices.size() - assessments.size());
        summary.put("critical", critical);
        summary.put("high", high);
        summary.put("medium", medium);
        summary.put("low", low);
        summary.put("insufficientData", insufficient);
        summary.put("highOrCritical", critical + high);
        summary.put("openAlerts", openAlerts);
        summary.put("staleDevices", stale);
        summary.put("poorQualityDevices", poorQuality);
        summary.put("avgDataQuality", assessments.isEmpty() ? 0 : Math.round(qualityScoreSum / assessments.size() * 10.0) / 10.0);

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("generatedAt", now);
        result.put("model", model);
        result.put("summary", summary);
        result.put("devices", devices);
        return result;
    }

    /** 风险提醒列表（当前租户） */
    public List<DeviceRiskAlert> riskAlerts(String status, String level, String keyword, int limit) {
        int lim = Math.max(1, Math.min(limit, 100));
        LambdaQueryWrapper<DeviceRiskAlert> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(status)) qw.eq(DeviceRiskAlert::getStatus, status);
        if (StringUtils.hasText(level)) qw.eq(DeviceRiskAlert::getRiskLevel, level);
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(DeviceRiskAlert::getRiskNo, keyword).or()
                    .like(DeviceRiskAlert::getDeviceName, keyword).or()
                    .like(DeviceRiskAlert::getSummary, keyword));
        }
        qw.orderByDesc(DeviceRiskAlert::getTriggeredAt).orderByDesc(DeviceRiskAlert::getId);
        return riskAlertMapper.selectPage(new Page<>(1, lim), qw).getRecords();
    }

    /** 处理/忽略风险提醒，并写入误报反馈闭环记录（P1） */
    public DeviceRiskAlert handleRiskAlert(Long id, String note, boolean ignore, Boolean falsePositive) {
        DeviceRiskAlert rec = riskAlertMapper.selectById(id);
        if (rec == null) throw new BusinessException("风险提醒不存在");
        if (!"未处理".equals(rec.getStatus())) {
            throw new BusinessException("该风险提醒当前状态为「" + rec.getStatus() + "」，不能重复操作");
        }
        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        rec.setStatus(ignore ? "已忽略" : "已处理");
        rec.setHandledBy(u == null ? null : u.userId());
        rec.setHandlerName(u == null ? "系统" : u.realName());
        rec.setHandledAt(now);
        rec.setHandleNote(StringUtils.hasText(note) ? note.trim() : (ignore ? "忽略该风险提醒" : "已安排现场核查处置"));
        riskAlertMapper.updateById(rec);

        // 反馈闭环：未显式传入时，忽略默认记为误报（falsePositive=true），处理默认非误报
        boolean fp = falsePositive != null ? falsePositive : ignore;
        RiskFeedback fb = new RiskFeedback();
        fb.setAlertId(rec.getId());
        fb.setRiskNo(rec.getRiskNo());
        fb.setDeviceId(rec.getDeviceId());
        fb.setDeviceName(rec.getDeviceName());
        fb.setRiskLevel(rec.getRiskLevel());
        fb.setRiskScore(rec.getRiskScore());
        fb.setAction(ignore ? "忽略" : "处理");
        fb.setFalsePositive(fp ? 1 : 0);
        String reason = StringUtils.hasText(note) ? note.trim() : rec.getHandleNote();
        if (reason != null && reason.length() > 250) reason = reason.substring(0, 250);
        fb.setReason(reason);
        fb.setCreatedBy(u == null ? null : u.userId());
        fb.setCreatorName(u == null ? "系统" : u.realName());
        fb.setCreatedAt(now);
        riskFeedbackMapper.insert(fb);
        // 风险处置结果同步进入待训练样本池（风险校准样本；容错，不影响主流程）
        learningService.recordRiskFeedback(fb);
        return rec;
    }

    public DeviceRiskAlert handleRiskAlert(Long id, String note, boolean ignore) {
        return handleRiskAlert(id, note, ignore, null);
    }

    /** 反馈统计（误报率、按等级/动作分布、最近反馈记录） */
    public Map<String, Object> feedbackStats() {
        List<RiskFeedback> all = riskFeedbackMapper.selectList(new LambdaQueryWrapper<RiskFeedback>()
                .orderByDesc(RiskFeedback::getCreatedAt).orderByDesc(RiskFeedback::getId));
        int total = all.size(), fp = 0, ignored = 0, handled = 0;
        Map<String, Map<String, Object>> byLevel = new LinkedHashMap<>();
        for (RiskFeedback f : all) {
            boolean isFp = f.getFalsePositive() != null && f.getFalsePositive() == 1;
            if (isFp) fp++;
            if ("忽略".equals(f.getAction())) ignored++;
            else handled++;
            String lv = f.getRiskLevel() == null ? "未知" : f.getRiskLevel();
            Map<String, Object> m = byLevel.computeIfAbsent(lv, k -> {
                Map<String, Object> x = new LinkedHashMap<>();
                x.put("total", 0);
                x.put("falsePositive", 0);
                x.put("ignored", 0);
                x.put("handled", 0);
                return x;
            });
            m.put("total", ((Number) m.get("total")).intValue() + 1);
            if (isFp) m.put("falsePositive", ((Number) m.get("falsePositive")).intValue() + 1);
            if ("忽略".equals(f.getAction())) m.put("ignored", ((Number) m.get("ignored")).intValue() + 1);
            else m.put("handled", ((Number) m.get("handled")).intValue() + 1);
        }
        for (Map<String, Object> m : byLevel.values()) {
            int t = ((Number) m.get("total")).intValue();
            int f = ((Number) m.get("falsePositive")).intValue();
            m.put("falsePositiveRate", t == 0 ? 0 : Math.round(f * 1000.0 / t) / 10.0);
        }
        List<Map<String, Object>> recent = new ArrayList<>();
        for (int i = 0; i < Math.min(20, all.size()); i++) {
            RiskFeedback f = all.get(i);
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", f.getId());
            m.put("alertId", f.getAlertId());
            m.put("riskNo", f.getRiskNo());
            m.put("deviceId", f.getDeviceId());
            m.put("deviceName", f.getDeviceName());
            m.put("riskLevel", f.getRiskLevel());
            m.put("riskScore", f.getRiskScore());
            m.put("action", f.getAction());
            m.put("falsePositive", f.getFalsePositive() != null && f.getFalsePositive() == 1);
            m.put("reason", f.getReason());
            m.put("creatorName", f.getCreatorName());
            m.put("createdAt", f.getCreatedAt() == null ? null : DT.format(f.getCreatedAt()));
            recent.add(m);
        }
        RiskModelConfigService.Resolved cfg = configService.load();
        List<String> suggestions = new ArrayList<>();
        if (total == 0) {
            suggestions.add("暂无处置反馈，处理/忽略风险提醒时勾选是否误报即可沉淀反馈数据");
        } else {
            double rate = fp * 100.0 / total;
            if (rate >= 40) suggestions.add("误报率偏高（" + Math.round(rate) + "%），建议在模型配置中降低对应等级或维保/趋势因子权重，或提高高风险阈值");
            else if (rate >= 20) suggestions.add("存在一定误报（" + Math.round(rate) + "%），建议复核近30天高频误报设备的因子权重");
            else suggestions.add("误报率处于可接受范围（" + Math.round(rate) + "%），保持当前权重并持续收集反馈");
        }
        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("total", total);
        summary.put("falsePositive", fp);
        summary.put("falsePositiveRate", total == 0 ? 0 : Math.round(fp * 1000.0 / total) / 10.0);
        summary.put("ignored", ignored);
        summary.put("handled", handled);
        summary.put("byLevel", byLevel);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("generatedAt", DT.format(LocalDateTime.now()));
        out.put("summary", summary);
        out.put("suggestions", suggestions);
        out.put("recent", recent);
        out.put("modelConfigVersion", cfg.version);
        out.put("configPersisted", cfg.persisted);
        return out;
    }

    /** 模型卡（P1 故障预测/RUL 离线实验指标与特征说明） */
    public Map<String, Object> modelCard() {
        return riskMlService.modelCard();
    }

    /** 数据质量总览 */
    public Map<String, Object> dataQualityOverview() {
        return dataQualityService.overview();
    }

    /** RUL 总览：按预计剩余可用小时升序 */
    public Map<String, Object> rulOverview() {
        List<Device> allDevices = deviceMapper.selectList(new LambdaQueryWrapper<Device>().orderByAsc(Device::getId));
        List<Assessment> assessments = assessAll(allDevices, configService.load());
        assessments.sort(Comparator.comparingDouble((Assessment a) -> rulHours(a)).thenComparingLong(a -> a.device.getId()));
        List<Map<String, Object>> list = new ArrayList<>();
        int urgent = 0, high = 0, medium = 0, ample = 0;
        double sum = 0;
        for (Assessment a : assessments) {
            Map<String, Object> r = a.rul == null ? Map.of() : a.rul;
            double h = rulHours(a);
            sum += h;
            String lv = String.valueOf(r.getOrDefault("level", "充足"));
            if ("紧急".equals(lv)) urgent++;
            else if ("偏高".equals(lv)) high++;
            else if ("中".equals(lv)) medium++;
            else ample++;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("deviceId", a.device.getId());
            m.put("deviceNo", a.device.getDeviceNo());
            m.put("name", a.device.getName());
            m.put("riskLevel", a.level);
            m.put("riskScore", Math.round(a.score * 10.0) / 10.0);
            m.put("remainingHours", r.get("remainingHours"));
            m.put("remainingDays", r.get("remainingDays"));
            m.put("level", lv);
            m.put("confidence", r.get("confidence"));
            m.put("basis", r.get("basis"));
            m.put("maintenanceAdvice", r.get("maintenanceAdvice"));
            m.put("recommendedMaintenanceDate", r.get("recommendedMaintenanceDate"));
            m.put("dataQuality", a.dataQuality == null ? null : a.dataQuality.get("qualityLevel"));
            list.add(m);
        }
        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("monitored", assessments.size());
        summary.put("urgent", urgent);
        summary.put("high", high);
        summary.put("medium", medium);
        summary.put("ample", ample);
        summary.put("avgRemainingHours", assessments.isEmpty() ? 0 : Math.round(sum / assessments.size() * 10.0) / 10.0);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("generatedAt", DT.format(LocalDateTime.now()));
        out.put("summary", summary);
        out.put("devices", list);
        out.put("note", "RUL 为趋势外推/维保窗口/运行时长/ML岭回归多边界取最小的工程估计，用于预防性维护排程参考，不替代现场检测。");
        return out;
    }

    private double rulHours(Assessment a) {
        if (a.rul != null && a.rul.get("remainingHours") instanceof Number) return ((Number) a.rul.get("remainingHours")).doubleValue();
        return Double.MAX_VALUE;
    }

    // ------------------------------------------------------------------ 评分模型

    private static final class Assessment {
        Device device;
        double score;
        String level;
        String riskWindow;
        String summary;
        String suggestion;
        List<Map<String, Object>> factors;
        Map<String, Object> ml;
        Map<String, Object> rul;
        Map<String, Object> dataQuality;
        String confidence;
    }

    private List<Assessment> assessAll(List<Device> allDevices, RiskModelConfigService.Resolved cfg) {
        List<AlertRule> rules = ruleMapper.selectList(new LambdaQueryWrapper<AlertRule>()
                .eq(AlertRule::getEnabled, 1).orderByAsc(AlertRule::getId));
        Map<String, AlertRule> metricRules = new LinkedHashMap<>();
        for (AlertRule r : rules) {
            String type = r.getRuleType() == null ? "metric" : r.getRuleType();
            if ("metric".equals(type) && StringUtils.hasText(r.getMetricKey()) && r.getWarnValue() != null) {
                metricRules.putIfAbsent(r.getMetricKey(), r);
            }
        }
        List<DeviceMetric> metrics = metricMapper.selectList(new LambdaQueryWrapper<DeviceMetric>()
                .orderByAsc(DeviceMetric::getId));
        Map<String, List<DeviceMetric>> history = new HashMap<>();
        Map<String, DeviceMetric> latest = new HashMap<>();
        Map<Long, List<DeviceMetric>> metricsByDevice = new HashMap<>();
        for (DeviceMetric m : metrics) {
            String key = m.getDeviceId() + "|" + m.getMetricKey();
            history.computeIfAbsent(key, k -> new ArrayList<>()).add(m);
            latest.put(key, m);
            metricsByDevice.computeIfAbsent(m.getDeviceId(), k -> new ArrayList<>()).add(m);
        }
        // P0/P1：遥测时序历史（近 72h）用于劣化趋势、数据质量与特征工程
        Map<String, List<DeviceTelemetry>> telHistory = new HashMap<>();
        Map<Long, List<DeviceTelemetry>> telByDevice = new HashMap<>();
        LocalDateTime telSince = LocalDateTime.now().minusHours(72);
        List<DeviceTelemetry> telRows = telemetryMapper.selectList(new LambdaQueryWrapper<DeviceTelemetry>()
                .ge(DeviceTelemetry::getCollectedAt, telSince)
                .orderByAsc(DeviceTelemetry::getCollectedAt).orderByAsc(DeviceTelemetry::getId));
        for (DeviceTelemetry t : telRows) {
            telHistory.computeIfAbsent(t.getDeviceId() + "|" + t.getMetricKey(), k -> new ArrayList<>()).add(t);
            telByDevice.computeIfAbsent(t.getDeviceId(), k -> new ArrayList<>()).add(t);
        }
        Map<Long, Integer> severeOpenByDevice = new HashMap<>();
        for (AlertRecord a : alertRecordMapper.selectList(new LambdaQueryWrapper<AlertRecord>()
                .eq(AlertRecord::getStatus, "未处理").eq(AlertRecord::getLevel, "严重"))) {
            severeOpenByDevice.merge(a.getDeviceId(), 1, Integer::sum);
        }
        Map<Long, Integer> faultCountByDevice = new HashMap<>();
        LocalDateTime windowStart = LocalDateTime.now().minusDays(FAULT_WINDOW_DAYS);
        for (WorkOrder o : workOrderMapper.selectList(new LambdaQueryWrapper<WorkOrder>()
                .ge(WorkOrder::getCreatedAt, windowStart).ne(WorkOrder::getStatus, "已取消")
                // 预防性检修工单由风险提醒派生，不回流计入「故障频次」，避免工单自增风险导致循环提醒
                .and(w -> w.isNull(WorkOrder::getFaultType).or().ne(WorkOrder::getFaultType, "预防性维护"))
                .and(w -> w.isNull(WorkOrder::getSourceType).or().ne(WorkOrder::getSourceType, "RISK_ALERT")))) {
            faultCountByDevice.merge(o.getDeviceId(), 1, Integer::sum);
        }

        List<Assessment> out = new ArrayList<>();
        for (Device d : allDevices) {
            // 停用/报废设备不产生运行风险，避免占用风险提醒
            if (!"正常".equals(d.getStatus()) && !"维修中".equals(d.getStatus())) continue;
            out.add(assessDevice(d, metricRules, latest, history, telHistory, severeOpenByDevice, faultCountByDevice,
                    metricsByDevice, telByDevice, cfg));
        }
        return out;
    }

    private Assessment assessDevice(Device d, Map<String, AlertRule> metricRules, Map<String, DeviceMetric> latest,
                                   Map<String, List<DeviceMetric>> history, Map<String, List<DeviceTelemetry>> telHistory,
                                   Map<Long, Integer> severeOpenByDevice,
                                   Map<Long, Integer> faultCountByDevice,
                                   Map<Long, List<DeviceMetric>> metricsByDevice,
                                   Map<Long, List<DeviceTelemetry>> telByDevice,
                                   RiskModelConfigService.Resolved cfg) {
        final double wMetric = cfg.weight("metricProximity");
        final double wTrend = cfg.weight("trend");
        final double wMaint = cfg.weight("maintenance");
        final double wFault = cfg.weight("faultFreq30d");
        final double wRun = cfg.weight("runHours");
        final double wAbn = cfg.weight("currentAbnormal");
        List<Map<String, Object>> factors = new ArrayList<>();
        List<String> positiveDetails = new ArrayList<>();

        // 1) 指标阈值逼近度（35）
        double metricScore = 0;
        AlertRule topRule = null;
        DeviceMetric topMetric = null;
        double topRatio = 0;
        for (Map.Entry<String, AlertRule> e : metricRules.entrySet()) {
            AlertRule rule = e.getValue();
            DeviceMetric m = latest.get(d.getId() + "|" + rule.getMetricKey());
            if (m == null || m.getMetricValue() == null) continue;
            double val = m.getMetricValue().doubleValue();
            double warn = rule.getWarnValue().doubleValue();
            if (warn <= 0) continue;
            String op = rule.getOperator() == null ? ">" : rule.getOperator().trim();
            double ratio;
            if (op.startsWith(">")) {
                ratio = val / warn;
            } else {
                ratio = val <= 0 ? 1.5 : warn / val;
            }
            double sc = clamp((ratio - 0.65) / 0.35) * wMetric;
            if (sc > metricScore || (sc == metricScore && ratio > topRatio)) {
                metricScore = sc;
                topRule = rule;
                topMetric = m;
                topRatio = ratio;
            }
        }
        if (topMetric != null && topRule != null) {
            String unit = StringUtils.hasText(topMetric.getUnit()) ? topMetric.getUnit() : safe(ruleUnit(topRule));
            String detail = topMetricName(topMetric, topRule) + " " + num(topMetric.getMetricValue().doubleValue()) + unit
                    + (topRatio >= 1 ? "，已达警告阈值 " : "，约为警告阈值 ")
                    + num(topRule.getWarnValue().doubleValue()) + unit + " 的 " + Math.round(topRatio * 100) + "%";
            factors.add(factor("metricProximity", "指标逼近阈值", metricScore, wMetric, detail));
            if (metricScore > 0) positiveDetails.add(detail);
        } else {
            factors.add(factor("metricProximity", "指标逼近阈值", 0, wMetric, "暂无匹配的指标规则或有效读数"));
        }

        // 2) 劣化趋势（10）：同一指标多次读数，最新值向不利方向变化
        double trendScore = 0;
        String trendDetail = "各指标仅 1 次读数，趋势样本不足不计分";
        boolean hasMulti = false;
        String trendMetricText = "";
        double trendWorsen = 0;
        for (Map.Entry<String, AlertRule> e : metricRules.entrySet()) {
            String hKey = d.getId() + "|" + e.getKey();
            List<DeviceTelemetry> tList = telHistory.get(hKey);
            List<DeviceMetric> list = history.get(hKey);
            double prevVal, lastVal;
            String lastUnit;
            if (tList != null && tList.size() >= 2) {
                hasMulti = true;
                prevVal = tList.get(tList.size() - 2).getMetricValue().doubleValue();
                lastVal = tList.get(tList.size() - 1).getMetricValue().doubleValue();
                lastUnit = tList.get(tList.size() - 1).getUnit();
            } else if (list != null && list.size() >= 2) {
                hasMulti = true;
                DeviceMetric prev = list.get(list.size() - 2);
                DeviceMetric last = list.get(list.size() - 1);
                if (prev.getMetricValue() == null || last.getMetricValue() == null) continue;
                prevVal = prev.getMetricValue().doubleValue();
                lastVal = last.getMetricValue().doubleValue();
                lastUnit = last.getUnit();
            } else {
                continue;
            }
            double warn = e.getValue().getWarnValue().doubleValue();
            if (warn <= 0) continue;
            String op = e.getValue().getOperator() == null ? ">" : e.getValue().getOperator().trim();
            double delta = lastVal - prevVal;
            double worsen = op.startsWith(">") ? delta / warn : -delta / warn;
            if (worsen > trendWorsen) {
                trendWorsen = worsen;
                trendMetricText = (StringUtils.hasText(e.getValue().getRuleName()) ? e.getValue().getRuleName() : e.getValue().getMetricKey())
                        + " 较上次恶化 " + num(Math.abs(delta))
                        + (StringUtils.hasText(lastUnit) ? lastUnit : "");
            }
        }
        if (hasMulti && trendWorsen > 0) {
            trendScore = Math.min(wTrend, trendWorsen * 100 * 2);
            trendDetail = trendMetricText;
            positiveDetails.add(trendDetail);
        } else if (hasMulti) {
            trendDetail = "最近读数未呈劣化趋势";
        }
        factors.add(factor("trend", "劣化趋势", trendScore, wTrend, trendDetail));

        // 3) 维保倒计时（15）
        double maintScore = 0;
        String maintDetail = "未设置维保周期";
        if (d.getLastMaintenanceDate() != null && d.getMaintenanceCycleDays() != null && d.getMaintenanceCycleDays() > 0) {
            LocalDate due = d.getLastMaintenanceDate().plusDays(d.getMaintenanceCycleDays());
            long days = java.time.temporal.ChronoUnit.DAYS.between(LocalDate.now(), due);
            if (days <= 0) {
                maintScore = wMaint;
                maintDetail = "已逾期维保 " + (-days) + " 天（应于 " + due + " 前完成）";
            } else if (days <= 7) {
                maintScore = wMaint * 0.8;
                maintDetail = "距下次维保仅剩 " + days + " 天（周期 " + d.getMaintenanceCycleDays() + " 天）";
            } else if (days <= 30) {
                maintScore = wMaint * 8.0 / 15.0;
                maintDetail = "距下次维保 " + days + " 天（周期 " + d.getMaintenanceCycleDays() + " 天）";
            } else if (days <= 60) {
                maintScore = wMaint * 4.0 / 15.0;
                maintDetail = "距下次维保 " + days + " 天（周期 " + d.getMaintenanceCycleDays() + " 天）";
            } else {
                maintDetail = "距下次维保 " + days + " 天（周期 " + d.getMaintenanceCycleDays() + " 天）";
            }
            if (maintScore > 0) positiveDetails.add(maintDetail);
        }
        factors.add(factor("maintenance", "维保倒计时", maintScore, wMaint, maintDetail));

        // 4) 近 30 天故障频次（20）
        int faults = faultCountByDevice.getOrDefault(d.getId(), 0);
        double faultScore = Math.min(wFault, faults / 12.0 * wFault);
        String faultDetail = "近30天非取消工单 " + faults + " 次（12 次计满分）";
        factors.add(factor("faultFreq30d", "近30天故障频次", faultScore, wFault, faultDetail));
        if (faultScore >= 8) positiveDetails.add(faultDetail);

        // 5) 累计运行时长（10）
        int runHours = d.getRunHours() == null ? 0 : d.getRunHours();
        double runScore = Math.min(wRun, runHours * 1.0 / RUNTIME_FULL_HOURS * wRun);
        String runDetail = "累计运行 " + runHours + " h（大修参考 " + RUNTIME_FULL_HOURS + " h）";
        factors.add(factor("runHours", "累计运行时长", runScore, wRun, runDetail));
        if (runScore >= 8) positiveDetails.add(runDetail);

        // 6) 当前异常状态（10）
        boolean repairing = "维修中".equals(d.getStatus());
        int severeOpen = severeOpenByDevice.getOrDefault(d.getId(), 0);
        double abnormalScore = Math.min(wAbn, (repairing ? wAbn * 0.6 : 0) + severeOpen * wAbn * 0.4);
        String abnormalDetail;
        if (repairing && severeOpen > 0) abnormalDetail = "设备处于维修中；存在未处理严重预警 " + severeOpen + " 条";
        else if (repairing) abnormalDetail = "设备处于维修中";
        else if (severeOpen > 0) abnormalDetail = "存在未处理严重预警 " + severeOpen + " 条";
        else abnormalDetail = "设备状态正常，无未处理严重预警";
        factors.add(factor("currentAbnormal", "当前异常状态", abnormalScore, wAbn, abnormalDetail));
        if (abnormalScore > 0) positiveDetails.add(abnormalDetail);

        double total = Math.round((metricScore + trendScore + maintScore + faultScore + runScore + abnormalScore) * 10.0) / 10.0;
        total = Math.max(0, Math.min(100, total));
        double thCritical = cfg.threshold("critical");
        double thHigh = cfg.threshold("high");
        double thMedium = cfg.threshold("medium");
        String level = total >= thCritical ? "紧急"
                : total >= thHigh ? "高风险"
                : total >= thMedium ? "中风险" : "低风险";
        String window = (total >= thHigh) ? "未来 24-72 小时"
                : (total >= thMedium) ? "未来 3-7 天" : "未来 7 天内低概率";

        // P1：数据质量、12 维特征、ML 故障概率与 RUL
        Map<String, Object> quality = dataQualityService.analyze(d,
                metricsByDevice.getOrDefault(d.getId(), List.of()),
                telByDevice.getOrDefault(d.getId(), List.of()));
        RiskFeatureService.FeatureResult feature = featureService.extract(d, metricRules, latest, history, telHistory,
                severeOpen, faults);
        Map<String, Object> ml = riskMlService.predict(feature.values);
        Map<String, Object> rul = rulService.estimate(d, feature, quality, ml);
        boolean insufficient = "无数据".equals(quality.get("qualityLevel"));
        if (insufficient) {
            total = 0;
            level = "数据不足";
            window = "未知（缺少监测数据）";
        }

        List<String> summaryParts = new ArrayList<>();
        factors.stream()
                .sorted(Comparator.comparingDouble((Map<String, Object> f) -> ratio(f)).reversed())
                .limit(2)
                .forEach(f -> {
                    double sc = ((Number) f.get("score")).doubleValue();
                    if (sc > 0) summaryParts.add(String.valueOf(f.get("detail")));
                });
        String summary;
        if (insufficient) {
            summary = d.getName() + "：无监测数据，无法评估运行风险（不判定为低风险）";
        } else {
            summary = summaryParts.isEmpty()
                    ? d.getName() + " 各项监测指标平稳，暂无显著风险信号（" + num(total) + " 分/" + level + "）"
                    : d.getName() + "：" + String.join("；", summaryParts) + "（" + num(total) + " 分/" + level + "）";
            String qLevel = String.valueOf(quality.getOrDefault("qualityLevel", "良好"));
            if (!"良好".equals(qLevel)) {
                summary += "；数据质量：" + qLevel + (Boolean.TRUE.equals(quality.get("stale")) ? "（数据滞后）" : "");
            }
        }

        String suggestion;
        if (insufficient) {
            suggestion = "检查设备数据采集链路并补充传感器读数后再评估风险，切勿按低风险放行";
        } else if (topRule != null && topRatio >= 1) {
            suggestion = "优先复核" + topMetricName(topMetric, topRule) + "并安排现场点检，结合趋势判断是否需要停机检修";
        } else if (topRule != null && metricScore >= wMetric * 0.57) {
            suggestion = "关注" + topMetricName(topMetric, topRule) + "变化趋势，提前安排预防性点检";
        } else if (maintScore >= wMaint * 0.5) {
            suggestion = "尽快安排预防性维保，避免维保逾期演变为故障";
        } else if (faultScore >= wFault * 0.4) {
            suggestion = "开展故障根因分析，安排预防性检修并复核备件储备";
        } else if (runScore >= wRun * 0.8) {
            suggestion = "纳入大修/保养计划，持续关注累计运行时长";
        } else if (abnormalScore >= wAbn * 0.6) {
            suggestion = "跟进当前维修工单，修复后复测关键指标并确认设备状态";
        } else {
            suggestion = "保持常规巡检与指标采集";
        }
        String qLevel = String.valueOf(quality.getOrDefault("qualityLevel", "良好"));
        boolean freshQualityProblem = !"良好".equals(qLevel) && !"一般".equals(qLevel) && !Boolean.TRUE.equals(quality.get("stale"));
        if (!insufficient && freshQualityProblem) {
            suggestion = "数据质量" + qLevel + "，先核查采集链路/传感器；" + suggestion;
        }

        Assessment a = new Assessment();
        a.device = d;
        a.score = total;
        a.level = level;
        a.riskWindow = window;
        a.summary = summary;
        a.suggestion = suggestion;
        a.factors = factors;
        a.ml = ml;
        a.rul = rul;
        a.dataQuality = quality;
        a.confidence = String.valueOf(quality.getOrDefault("confidence", "低"));
        return a;
    }

    private double ratio(Map<String, Object> f) {
        double max = ((Number) f.get("max")).doubleValue();
        double sc = ((Number) f.get("score")).doubleValue();
        return max <= 0 ? 0 : sc / max;
    }

    private Map<String, Object> factor(String code, String label, double score, double max, String detail) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("code", code);
        m.put("label", label);
        m.put("score", Math.round(score * 10.0) / 10.0);
        m.put("max", max);
        m.put("detail", detail);
        return m;
    }

    private String topMetricName(DeviceMetric m, AlertRule rule) {
        if (m != null && StringUtils.hasText(m.getMetricName())) return m.getMetricName();
        return rule == null ? "指标" : (StringUtils.hasText(rule.getRuleName()) ? rule.getRuleName() : rule.getMetricKey());
    }

    private String ruleUnit(AlertRule rule) {
        return rule == null ? "" : (rule.getUnit() == null ? "" : rule.getUnit());
    }

    private String safe(String s) {
        return s == null ? "" : s;
    }

    private double clamp(double v) {
        return Math.max(0, Math.min(1, v));
    }

    private String num(double v) {
        return BigDecimal.valueOf(v).setScale(1, RoundingMode.HALF_UP).stripTrailingZeros().toPlainString();
    }

    private int rank(String level) {
        if ("紧急".equals(level)) return 3;
        if ("高风险".equals(level)) return 2;
        if ("中风险".equals(level)) return 1;
        return 0;
    }

    private String toJson(List<Map<String, Object>> factors) {
        try {
            return objectMapper.writeValueAsString(factors);
        } catch (Exception e) {
            return "[]";
        }
    }

    public List<Map<String, Object>> parseFactors(String json) {
        if (!StringUtils.hasText(json)) return List.of();
        try {
            return objectMapper.readValue(json, new TypeReference<List<Map<String, Object>>>() {});
        } catch (Exception e) {
            return List.of();
        }
    }

    private String nextRiskNo(LocalDateTime now) {
        long tid = TenantContext.get();
        String prefix = "RK" + (tid == TenantContext.DEFAULT_TENANT_ID ? "" : "T" + tid + "-")
                + now.format(DateTimeFormatter.ofPattern("yyyyMMdd"));
        Long cnt = riskAlertMapper.selectCount(new LambdaQueryWrapper<DeviceRiskAlert>()
                .likeRight(DeviceRiskAlert::getRiskNo, prefix));
        int seq = cnt.intValue() + 1;
        String candidate;
        do {
            candidate = prefix + String.format("%03d", seq++);
        } while (riskAlertMapper.selectCount(new LambdaQueryWrapper<DeviceRiskAlert>()
                .eq(DeviceRiskAlert::getRiskNo, candidate)) > 0);
        return candidate;
    }
}
