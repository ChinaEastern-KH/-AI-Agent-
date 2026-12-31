package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.SlaPolicy;
import com.cup.aiops.service.SlaService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 工单 SLA：
 * - GET  /api/sla/overview         SLA 统计 + 策略 + 在办工单 SLA 状态
 * - GET  /api/sla/policies         SLA 策略列表
 * - PUT  /api/sla/policies/{urgency} 修改策略（ADMIN）
 * - POST /api/sla/evaluate         手动触发超时扫描与通知（ADMIN/DISPATCHER）
 */
@RestController
@RequestMapping("/api/sla")
@RequiredArgsConstructor
public class SlaController {

    private final SlaService slaService;

    @GetMapping("/overview")
    public Result<Map<String, Object>> overview() {
        return Result.ok(slaService.overview());
    }

    @GetMapping("/policies")
    public Result<List<SlaPolicy>> policies() {
        return Result.ok(slaService.policies());
    }

    @PutMapping("/policies/{urgency}")
    @RequireRole("ADMIN")
    public Result<SlaPolicy> updatePolicy(@PathVariable String urgency, @RequestBody Map<String, Object> body) {
        return Result.ok(slaService.updatePolicy(urgency, body));
    }

    @PostMapping("/evaluate")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> evaluate() {
        return Result.ok(slaService.evaluateCurrentTenant());
    }
}
