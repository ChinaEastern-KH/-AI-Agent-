package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.DeviceRiskAlert;
import com.cup.aiops.service.PreventiveService;
import com.cup.aiops.service.RiskModelConfigService;
import com.cup.aiops.service.RiskService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 设备潜在风险预测与提醒：
 * - GET  /api/risk/overview          实时风险评分总览（全部登录角色可读）
 * - POST /api/risk/evaluate          手动触发评分与提醒生成（ADMIN/DISPATCHER）
 * - GET  /api/risk/alerts            风险提醒列表
 * - POST /api/risk/alerts/{id}/handle 处理风险提醒（ADMIN/DISPATCHER/ENGINEER）
 * - POST /api/risk/alerts/{id}/ignore 忽略风险提醒（ADMIN/DISPATCHER）
 */
@RestController
@RequestMapping("/api/risk")
@RequiredArgsConstructor
public class RiskController {

    private final RiskService riskService;
    private final PreventiveService preventiveService;
    private final RiskModelConfigService configService;

    @GetMapping("/overview")
    public Result<Map<String, Object>> overview() {
        return Result.ok(riskService.overview());
    }

    @PostMapping("/evaluate")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> evaluate() {
        return Result.ok(riskService.evaluateCurrentTenant());
    }

    @GetMapping("/alerts")
    public Result<List<DeviceRiskAlert>> alerts(@RequestParam(required = false) String status,
                                                 @RequestParam(required = false) String level,
                                                 @RequestParam(required = false) String keyword,
                                                 @RequestParam(defaultValue = "20") int limit) {
        return Result.ok(riskService.riskAlerts(status, level, keyword, limit));
    }

    @PostMapping("/alerts/{id}/handle")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<DeviceRiskAlert> handle(@PathVariable Long id,
                                           @RequestBody(required = false) Map<String, Object> body) {
        return Result.ok(riskService.handleRiskAlert(id, noteOf(body), false, falsePositiveOf(body)));
    }

    @PostMapping("/alerts/{id}/ignore")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<DeviceRiskAlert> ignore(@PathVariable Long id,
                                           @RequestBody(required = false) Map<String, Object> body) {
        return Result.ok(riskService.handleRiskAlert(id, noteOf(body), true, falsePositiveOf(body)));
    }

    /** 一键把高风险提醒转为预防性检修工单（幂等）；已忽略的提醒不可转 */
    @PostMapping("/alerts/{id}/to-work-order")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> toWorkOrder(@PathVariable Long id) {
        return Result.ok(preventiveService.convertRiskAlert(id));
    }

    // ==================== P1：模型实验 / 权重配置 / 反馈闭环 / 数据质量 / RUL ====================

    /** 故障预测与 RUL 离线实验模型卡（指标/特征/规则基线对比） */
    @GetMapping("/model-card")
    public Result<Map<String, Object>> modelCard() {
        return Result.ok(riskService.modelCard());
    }

    /** 当前租户风险评分权重与阈值配置（只读） */
    @GetMapping("/model-config")
    public Result<Map<String, Object>> modelConfig() {
        return Result.ok(configService.view());
    }

    /** 修改六因子权重与风险等级阈值（管理员，保存后立即生效并递增版本） */
    @PutMapping("/model-config")
    @RequireRole({"ADMIN"})
    public Result<Map<String, Object>> updateModelConfig(@RequestBody Map<String, Object> body) {
        return Result.ok(configService.update(body));
    }

    /** 处置反馈统计与误报率（误报反馈闭环） */
    @GetMapping("/feedback/stats")
    public Result<Map<String, Object>> feedbackStats() {
        return Result.ok(riskService.feedbackStats());
    }

    /** 数据质量监测总览（无数据/滞后/缺指标/突变/漂移） */
    @GetMapping("/data-quality")
    public Result<Map<String, Object>> dataQuality() {
        return Result.ok(riskService.dataQualityOverview());
    }

    /** 剩余使用寿命 RUL 总览（按剩余小时升序） */
    @GetMapping("/rul")
    public Result<Map<String, Object>> rul() {
        return Result.ok(riskService.rulOverview());
    }

    private String noteOf(Map<String, Object> body) {
        if (body == null) return null;
        Object v = body.get("note");
        if (v == null) v = body.get("reason");
        return v == null ? null : String.valueOf(v);
    }

    private Boolean falsePositiveOf(Map<String, Object> body) {
        if (body == null || !body.containsKey("falsePositive") || body.get("falsePositive") == null) return null;
        Object v = body.get("falsePositive");
        if (v instanceof Boolean b) return b;
        if (v instanceof Number n) return n.intValue() != 0;
        String s = String.valueOf(v).trim();
        if ("true".equalsIgnoreCase(s) || "1".equals(s)) return true;
        if ("false".equalsIgnoreCase(s) || "0".equals(s)) return false;
        return null;
    }
}
