package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.PageResult;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.entity.AlertRecord;
import com.cup.aiops.entity.AlertRule;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.SysTenant;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.AlertRecordMapper;
import com.cup.aiops.mapper.AlertRuleMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.DeviceMetricMapper;
import com.cup.aiops.mapper.SysTenantMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 主动预警规则引擎：
 * - 指标阈值规则：基于每台设备每个指标的最新一条 device_metric 读数，按 > / >= / < / <= 比较警告阈值与严重阈值；
 * - 维保逾期规则：上次维保日期 + 维保周期 < 今天，按逾期天数判定严重程度；
 * - 运行时长规则：device.run_hours 达到设定阈值触发保养/大修预警；
 * - 历史故障频率规则：近 30 天非取消工单数达到阈值触发频繁故障预警；
 * - 去重：同一设备 + 同一规则只保留一条「未处理」预警；若读数由警告升级为严重则更新原预警；
 * - 防风暴：已忽略的同级预警不再重复生成（仅当由警告升级为严重时重新告警）；已处理的预警仅在出现晚于处置时间的新读数
 *   （或维保逾期天数继续增大）时才重新生成；
 * - 触发时机：应用启动时评估一次、之后每 60 秒定时评估、以及 POST /api/alerts/evaluate 手动评估。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class AlertService {

    private static final Set<String> OPERATORS = Set.of(">", ">=", "<", "<=");
    private static final int FAULT_FREQ_WINDOW_DAYS = 30;

    private final AlertRuleMapper ruleMapper;
    private final AlertRecordMapper recordMapper;
    private final DeviceMapper deviceMapper;
    private final DeviceMetricMapper metricMapper;
    private final WorkOrderMapper workOrderMapper;
    private final DashboardService dashboardService;
    private final SysTenantMapper tenantMapper;

    private record Trigger(String level, BigDecimal threshold, BigDecimal value, String metricName, String message,
                           LocalDateTime evidenceAt) {}

    @EventListener(ApplicationReadyEvent.class)
    public void evaluateOnStartup() {
        try {
            Map<String, Object> r = evaluateAllTenants();
            log.info("启动时规则预警评估完成（全部租户）：{}", r);
        } catch (Exception e) {
            log.warn("启动时规则预警评估失败：{}", e.getMessage());
        }
    }

    @Scheduled(fixedDelay = 60000, initialDelay = 30000)
    public void scheduledEvaluate() {
        try {
            Map<String, Object> r = evaluateAllTenants();
            if (((Number) r.getOrDefault("created", 0)).intValue() > 0 || ((Number) r.getOrDefault("escalated", 0)).intValue() > 0) {
                log.info("定时规则预警评估（全部租户）：新建 {} 条，升级 {} 条", r.get("created"), r.get("escalated"));
            }
        } catch (Exception e) {
            log.warn("定时规则预警评估失败：{}", e.getMessage());
        }
    }

    /** 多租户：定时/启动评估逐租户切换 TenantContext 执行，汇总新建/升级数量 */
    private Map<String, Object> evaluateAllTenants() {
        List<SysTenant> tenants = tenantMapper.selectList(new LambdaQueryWrapper<SysTenant>()
                .eq(SysTenant::getStatus, 1).orderByAsc(SysTenant::getId));
        if (tenants.isEmpty()) {
            tenants = List.of();
        }
        int created = 0, escalated = 0, tenantsDone = 0;
        for (SysTenant t : tenants) {
            TenantContext.set(t.getId());
            try {
                Map<String, Object> r = evaluate();
                created += ((Number) r.getOrDefault("created", 0)).intValue();
                escalated += ((Number) r.getOrDefault("escalated", 0)).intValue();
                tenantsDone++;
            } catch (Exception e) {
                log.warn("租户 [{}] 规则预警评估失败：{}", t.getCode(), e.getMessage());
            } finally {
                TenantContext.clear();
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("tenants", tenantsDone);
        out.put("created", created);
        out.put("escalated", escalated);
        return out;
    }

    @Transactional
    public Map<String, Object> evaluate() {
        long start = System.currentTimeMillis();
        List<AlertRule> rules = ruleMapper.selectList(new LambdaQueryWrapper<AlertRule>()
                .eq(AlertRule::getEnabled, 1).orderByAsc(AlertRule::getId));
        List<Device> devices = deviceMapper.selectList(new LambdaQueryWrapper<Device>().orderByAsc(Device::getId));
        List<DeviceMetric> metrics = metricMapper.selectList(new LambdaQueryWrapper<DeviceMetric>().orderByAsc(DeviceMetric::getId));

        // 每台设备每个指标只取最新一条读数（按 id 升序，后写入的覆盖前者）
        Map<String, DeviceMetric> latest = new HashMap<>();
        for (DeviceMetric m : metrics) {
            latest.put(m.getDeviceId() + "|" + m.getMetricKey(), m);
        }

        List<AlertRecord> allRecords = recordMapper.selectList(new LambdaQueryWrapper<AlertRecord>().orderByAsc(AlertRecord::getId));
        Map<String, AlertRecord> openMap = new HashMap<>();
        Map<String, AlertRecord> lastMap = new HashMap<>();
        for (AlertRecord a : allRecords) {
            String k = a.getDeviceId() + "|" + a.getRuleCode();
            lastMap.put(k, a);
            if ("未处理".equals(a.getStatus())) openMap.put(k, a);
        }

        LocalDateTime now = LocalDateTime.now();
        LocalDateTime freqWindowStart = now.minusDays(FAULT_FREQ_WINDOW_DAYS);
        boolean needFreq = rules.stream().anyMatch(r -> r.getEnabled() != null && r.getEnabled() == 1 && "fault_freq".equals(r.getRuleType()));
        Map<Long, List<WorkOrder>> recentOrdersByDevice = new HashMap<>();
        if (needFreq) {
            for (WorkOrder o : workOrderMapper.selectList(new LambdaQueryWrapper<WorkOrder>()
                    .ge(WorkOrder::getCreatedAt, freqWindowStart).ne(WorkOrder::getStatus, "已取消")
                    // 预防性维护工单由风险提醒派生，不计入故障次数，避免“处置风险→故障次数上涨→再触发预警”的循环
                    .and(w -> w.isNull(WorkOrder::getFaultType).or().ne(WorkOrder::getFaultType, "预防性维护"))
                    .and(w -> w.isNull(WorkOrder::getSourceType).or().ne(WorkOrder::getSourceType, "RISK_ALERT")))) {
                recentOrdersByDevice.computeIfAbsent(o.getDeviceId(), k -> new ArrayList<>()).add(o);
            }
        }
        int created = 0, escalated = 0, checked = 0, suppressed = 0;
        for (AlertRule rule : rules) {
            String type = rule.getRuleType() == null ? "metric" : rule.getRuleType();
            boolean maintenance = "maintenance".equals(type);
            if (!maintenance && !StringUtils.hasText(rule.getMetricKey())) continue;
            for (Device d : devices) {
                // 停用 / 报废设备不产生运行预警
                if (!"正常".equals(d.getStatus()) && !"维修中".equals(d.getStatus())) continue;
                Trigger t;
                if (maintenance) {
                    t = checkMaintenance(d, rule);
                } else if ("run_hours".equals(type)) {
                    t = checkThresholdValue(d, d.getRunHours() == null ? null : BigDecimal.valueOf(d.getRunHours()), "累计运行时长", rule);
                } else if ("fault_freq".equals(type)) {
                    List<WorkOrder> list = recentOrdersByDevice.getOrDefault(d.getId(), List.of());
                    long cnt = list.stream().filter(o -> o.getCreatedAt() != null && !o.getCreatedAt().isBefore(freqWindowStart)).count();
                    t = checkThresholdValue(d, BigDecimal.valueOf(cnt), "近30天故障次数", rule);
                } else {
                    DeviceMetric m = latest.get(d.getId() + "|" + rule.getMetricKey());
                    if (m == null || m.getMetricValue() == null) continue;
                    t = checkMetric(d, m, rule);
                }
                checked++;
                if (t == null) continue;

                String key = d.getId() + "|" + rule.getRuleCode();
                AlertRecord existing = openMap.get(key);
                if (existing != null) {
                    if ("警告".equals(existing.getLevel()) && "严重".equals(t.level())) {
                        existing.setLevel(t.level());
                        existing.setThreshold(t.threshold());
                        existing.setMetricValue(t.value());
                        existing.setMetricName(t.metricName());
                        existing.setMessage(t.message());
                        existing.setTriggeredAt(now);
                        recordMapper.updateById(existing);
                        escalated++;
                    }
                    continue;
                }
                // 防风暴：已忽略 / 已处理且无新证据的预警不重复生成
                if (suppressedReason(lastMap.get(key), t) != null) {
                    suppressed++;
                    continue;
                }
                AlertRecord rec = new AlertRecord();
                rec.setAlertNo(nextAlertNo(now));
                rec.setDeviceId(d.getId());
                rec.setDeviceName(d.getName());
                rec.setRuleCode(rule.getRuleCode());
                rec.setRuleName(rule.getRuleName());
                rec.setMetricKey(rule.getMetricKey());
                rec.setMetricName(t.metricName());
                rec.setMetricValue(t.value());
                rec.setUnit(rule.getUnit());
                rec.setThreshold(t.threshold());
                rec.setLevel(t.level());
                rec.setStatus("未处理");
                rec.setMessage(t.message());
                rec.setTriggeredAt(now);
                rec.setCreatedAt(now);
                recordMapper.insert(rec);
                openMap.put(key, rec);
                lastMap.put(key, rec);
                created++;
            }
        }
        if (created > 0 || escalated > 0) {
            dashboardService.evictCache();
        }
        long open = openMap.size();
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("rules", rules.size());
        result.put("devices", devices.size());
        result.put("checked", checked);
        result.put("created", created);
        result.put("escalated", escalated);
        result.put("suppressed", suppressed);
        result.put("open", open);
        result.put("durationMs", System.currentTimeMillis() - start);
        return result;
    }

    /**
     * 返回 null 表示允许生成新预警；非 null 表示被抑制（原因仅用于日志与测试排查）。
     */
    private String suppressedReason(AlertRecord last, Trigger t) {
        if (last == null) return null;
        if ("已忽略".equals(last.getStatus())) {
            if ("严重".equals(last.getLevel()) || "警告".equals(t.level())) {
                return "已忽略且未升级";
            }
            return null; // 已忽略的「警告」升级为「严重」时重新告警
        }
        if ("已处理".equals(last.getStatus())) {
            LocalDateTime handledAt = last.getHandledAt() != null ? last.getHandledAt() : last.getTriggeredAt();
            if (t.evidenceAt() != null) {
                // 指标规则：处置之后采集到的新读数才视为问题复发
                return (handledAt == null || !t.evidenceAt().isBefore(handledAt)) ? null : "已处理且无新读数";
            }
            // 维保逾期规则：逾期天数超过处置时记录的逾期天数才重新告警
            if (t.value() != null && last.getMetricValue() != null && t.value().compareTo(last.getMetricValue()) > 0) {
                return null;
            }
            return "已处理且逾期未加剧";
        }
        return null;
    }

    private Trigger checkMetric(Device d, DeviceMetric m, AlertRule rule) {
        BigDecimal val = m.getMetricValue();
        String op = StringUtils.hasText(rule.getOperator()) ? rule.getOperator().trim() : ">";
        BigDecimal warn = rule.getWarnValue();
        BigDecimal crit = rule.getCritValue();
        String level = null;
        BigDecimal hit = null;
        if (matches(val, op, crit)) {
            level = "严重";
            hit = crit;
        } else if (matches(val, op, warn)) {
            level = "警告";
            hit = warn;
        }
        if (level == null) return null;
        String unit = StringUtils.hasText(m.getUnit()) ? m.getUnit() : (rule.getUnit() == null ? "" : rule.getUnit());
        String metricName = StringUtils.hasText(m.getMetricName()) ? m.getMetricName() : rule.getRuleName();
        String word = op.startsWith("<") ? "低于" : "超过";
        String message = d.getName() + " " + metricName + " " + fmt(val) + unit + " " + word + level + "阈值 " + fmt(hit) + unit;
        return new Trigger(level, hit, val, metricName, message, m.getCollectedAt());
    }

    private Trigger checkMaintenance(Device d, AlertRule rule) {
        if (d.getLastMaintenanceDate() == null || d.getMaintenanceCycleDays() == null || d.getMaintenanceCycleDays() <= 0) {
            return null;
        }
        LocalDate due = d.getLastMaintenanceDate().plusDays(d.getMaintenanceCycleDays());
        long overdue = ChronoUnit.DAYS.between(due, LocalDate.now());
        if (overdue <= 0) return null;
        BigDecimal crit = rule.getCritValue() == null ? BigDecimal.valueOf(30) : rule.getCritValue();
        String level = BigDecimal.valueOf(overdue).compareTo(crit) >= 0 ? "严重" : "警告";
        String message = d.getName() + " 已逾期维保 " + overdue + " 天（上次维保 " + d.getLastMaintenanceDate()
                + "，周期 " + d.getMaintenanceCycleDays() + " 天，应于 " + due + " 前完成）";
        return new Trigger(level, crit, BigDecimal.valueOf(overdue), "维保逾期天数", message, null);
    }

    /** 通用阈值比较（用于累计运行时长 run_hours、近 30 天故障频率 fault_freq） */
    private Trigger checkThresholdValue(Device d, BigDecimal val, String metricName, AlertRule rule) {
        if (val == null) return null;
        String op = StringUtils.hasText(rule.getOperator()) ? rule.getOperator().trim() : ">=";
        BigDecimal warn = rule.getWarnValue();
        BigDecimal crit = rule.getCritValue();
        String level = null;
        BigDecimal hit = null;
        if (crit != null && matches(val, op, crit)) {
            level = "严重";
            hit = crit;
        } else if (warn != null && matches(val, op, warn)) {
            level = "警告";
            hit = warn;
        }
        if (level == null) return null;
        String unit = StringUtils.hasText(rule.getUnit()) ? rule.getUnit() : "";
        String suffix = "run_hours".equals(rule.getRuleType()) || "run_hours".equals(rule.getMetricKey())
                ? "，建议安排预防性维保/大修" : "，建议排查设备劣化根因";
        String message = d.getName() + " " + metricName + "为 " + fmt(val) + unit + "（" + level + "阈值 " + op + " " + fmt(hit) + unit + suffix + "）";
        return new Trigger(level, hit, val, metricName, message, null);
    }

    private boolean matches(BigDecimal val, String op, BigDecimal threshold) {
        if (val == null || threshold == null) return false;
        int c = val.compareTo(threshold);
        return switch (op) {
            case ">" -> c > 0;
            case ">=" -> c >= 0;
            case "<" -> c < 0;
            case "<=" -> c <= 0;
            default -> false;
        };
    }

    private String fmt(BigDecimal v) {
        return v == null ? "-" : v.stripTrailingZeros().toPlainString();
    }

    private String nextAlertNo(LocalDateTime now) {
        long tid = TenantContext.get();
        // 默认租户沿用 AL+日期+序号；其他租户加 T{id}- 前缀，保证 alert_no 全局唯一
        String prefix = "AL" + (tid == TenantContext.DEFAULT_TENANT_ID ? "" : "T" + tid + "-")
                + now.format(DateTimeFormatter.ofPattern("yyyyMMdd"));
        Long cnt = recordMapper.selectCount(new LambdaQueryWrapper<AlertRecord>().likeRight(AlertRecord::getAlertNo, prefix));
        int seq = cnt.intValue() + 1;
        String candidate;
        do {
            candidate = prefix + String.format("%03d", seq++);
        } while (recordMapper.selectCount(new LambdaQueryWrapper<AlertRecord>().eq(AlertRecord::getAlertNo, candidate)) > 0);
        return candidate;
    }

    public PageResult<AlertRecord> page(String status, String level, Long deviceId, String keyword, long page, long size) {
        LambdaQueryWrapper<AlertRecord> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(status)) qw.eq(AlertRecord::getStatus, status);
        if (StringUtils.hasText(level)) qw.eq(AlertRecord::getLevel, level);
        if (deviceId != null) qw.eq(AlertRecord::getDeviceId, deviceId);
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(AlertRecord::getAlertNo, keyword).or()
                    .like(AlertRecord::getDeviceName, keyword).or()
                    .like(AlertRecord::getRuleName, keyword).or()
                    .like(AlertRecord::getMessage, keyword));
        }
        qw.orderByDesc(AlertRecord::getTriggeredAt).orderByDesc(AlertRecord::getId);
        Page<AlertRecord> p = recordMapper.selectPage(new Page<>(page, size), qw);
        return PageResult.of(p.getRecords(), p.getTotal(), page, size);
    }

    public Map<String, Object> summary() {
        List<AlertRecord> all = recordMapper.selectList(null);
        long open = all.stream().filter(a -> "未处理".equals(a.getStatus())).count();
        long severe = all.stream().filter(a -> "未处理".equals(a.getStatus()) && "严重".equals(a.getLevel())).count();
        long warning = all.stream().filter(a -> "未处理".equals(a.getStatus()) && "警告".equals(a.getLevel())).count();
        long handled = all.stream().filter(a -> "已处理".equals(a.getStatus())).count();
        long ignored = all.stream().filter(a -> "已忽略".equals(a.getStatus())).count();
        List<AlertRecord> openList = new ArrayList<>();
        for (AlertRecord a : all) {
            if ("未处理".equals(a.getStatus())) openList.add(a);
        }
        openList.sort((a, b) -> {
            int la = "严重".equals(a.getLevel()) ? 0 : 1;
            int lb = "严重".equals(b.getLevel()) ? 0 : 1;
            if (la != lb) return la - lb;
            LocalDateTime ta = a.getTriggeredAt() == null ? LocalDateTime.MIN : a.getTriggeredAt();
            LocalDateTime tb = b.getTriggeredAt() == null ? LocalDateTime.MIN : b.getTriggeredAt();
            return tb.compareTo(ta);
        });
        List<AlertRecord> recent = openList.size() > 5 ? openList.subList(0, 5) : openList;
        List<AlertRule> rules = ruleMapper.selectList(new LambdaQueryWrapper<AlertRule>().orderByAsc(AlertRule::getId));
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("open", open);
        result.put("severe", severe);
        result.put("warning", warning);
        result.put("handled", handled);
        result.put("ignored", ignored);
        result.put("total", all.size());
        result.put("rulesTotal", rules.size());
        result.put("rulesEnabled", rules.stream().filter(r -> r.getEnabled() != null && r.getEnabled() == 1).count());
        result.put("recent", recent);
        return result;
    }

    @Transactional
    public AlertRecord handle(Long id, String note, boolean ignore) {
        AlertRecord rec = recordMapper.selectById(id);
        if (rec == null) {
            throw new BusinessException("预警不存在");
        }
        if (!"未处理".equals(rec.getStatus())) {
            throw new BusinessException("该预警当前状态为「" + rec.getStatus() + "」，不能重复操作");
        }
        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        rec.setStatus(ignore ? "已忽略" : "已处理");
        rec.setHandledBy(u == null ? null : u.userId());
        rec.setHandlerName(u == null ? "系统" : u.realName());
        rec.setHandledAt(now);
        rec.setHandleNote(StringUtils.hasText(note) ? note.trim() : (ignore ? "忽略该预警" : "已完成现场核查处置"));
        recordMapper.updateById(rec);
        dashboardService.evictCache();
        return rec;
    }

    public List<AlertRule> rules() {
        return ruleMapper.selectList(new LambdaQueryWrapper<AlertRule>().orderByAsc(AlertRule::getId));
    }

    @Transactional
    public AlertRule updateRule(Long id, AlertRule req) {
        AlertRule rule = ruleMapper.selectById(id);
        if (rule == null) {
            throw new BusinessException("预警规则不存在");
        }
        if (req.getOperator() != null) {
            String op = req.getOperator().trim();
            if (!OPERATORS.contains(op)) {
                throw new BusinessException("比较符只能是 > / >= / < / <=");
            }
            rule.setOperator(op);
        }
        if (req.getWarnValue() != null) {
            if (req.getWarnValue().compareTo(BigDecimal.ZERO) < 0) {
                throw new BusinessException("警告阈值不能为负数");
            }
            rule.setWarnValue(req.getWarnValue());
        }
        if (req.getCritValue() != null) {
            if (req.getCritValue().compareTo(BigDecimal.ZERO) < 0) {
                throw new BusinessException("严重阈值不能为负数");
            }
            rule.setCritValue(req.getCritValue());
        }
        if (req.getEnabled() != null) {
            if (req.getEnabled() != 0 && req.getEnabled() != 1) {
                throw new BusinessException("enabled 只能是 1 或 0");
            }
            rule.setEnabled(req.getEnabled());
        }
        if (req.getDescription() != null) {
            rule.setDescription(req.getDescription());
        }
        if (rule.getWarnValue() == null) {
            throw new BusinessException("警告阈值不能为空");
        }
        if (rule.getCritValue() != null) {
            int c = rule.getCritValue().compareTo(rule.getWarnValue());
            if (rule.getOperator().startsWith(">") && c < 0) {
                throw new BusinessException("「大于」类规则的严重阈值不能小于警告阈值");
            }
            if (rule.getOperator().startsWith("<") && c > 0) {
                throw new BusinessException("「小于」类规则的严重阈值不能大于警告阈值");
            }
        }
        ruleMapper.updateById(rule);
        return ruleMapper.selectById(id);
    }
}