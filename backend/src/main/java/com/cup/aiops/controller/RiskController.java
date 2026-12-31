package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.DeviceRiskAlert;
import com.cup.aiops.service.PreventiveService;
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
                                           @RequestBody(required = false) Map<String, String> body) {
        String note = body == null ? null : body.get("note");
        return Result.ok(riskService.handleRiskAlert(id, note, false));
    }

    @PostMapping("/alerts/{id}/ignore")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<DeviceRiskAlert> ignore(@PathVariable Long id,
                                           @RequestBody(required = false) Map<String, String> body) {
        String note = body == null ? null : body.get("note");
        return Result.ok(riskService.handleRiskAlert(id, note, true));
    }

    /** 一键把高风险提醒转为预防性检修工单（幂等）；已忽略的提醒不可转 */
    @PostMapping("/alerts/{id}/to-work-order")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> toWorkOrder(@PathVariable Long id) {
        return Result.ok(preventiveService.convertRiskAlert(id));
    }
}
