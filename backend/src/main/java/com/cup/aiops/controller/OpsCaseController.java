package com.cup.aiops.controller;

import com.cup.aiops.common.PageResult;
import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.OpsCase;
import com.cup.aiops.service.OpsCaseService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 运维经验案例库（P0）：
 * 工单归档自动生成草稿；工程师补充根因/步骤并提交；管理员/调度员审核发布到知识库与图谱。
 * 发布后的案例自动进入学习样本池，供 AI 检索与后续离线再训练使用。
 */
@RestController
@RequestMapping("/api/ops-cases")
@RequiredArgsConstructor
public class OpsCaseController {

    private final OpsCaseService opsCaseService;

    @GetMapping
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<PageResult<OpsCase>> page(@RequestParam(required = false) String status,
                                            @RequestParam(required = false) String keyword,
                                            @RequestParam(required = false) Long deviceId,
                                            @RequestParam(defaultValue = "1") long page,
                                            @RequestParam(defaultValue = "20") long size) {
        return Result.ok(opsCaseService.page(status, keyword, deviceId, page, size));
    }

    @GetMapping("/stats")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<Map<String, Object>> stats() {
        return Result.ok(opsCaseService.stats());
    }

    @GetMapping("/by-order/{orderId}")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<OpsCase> byOrder(@PathVariable Long orderId) {
        return Result.ok(opsCaseService.byOrder(orderId));
    }

    @GetMapping("/{id}")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<OpsCase> detail(@PathVariable Long id) {
        return Result.ok(opsCaseService.detail(id));
    }

    /** 为已归档工单补建经验卡（幂等） */
    @PostMapping("/from-order/{orderId}")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<OpsCase> fromOrder(@PathVariable Long orderId) {
        return Result.ok(opsCaseService.generateFromOrder(orderId));
    }

    @PutMapping("/{id}")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<OpsCase> update(@PathVariable Long id, @RequestBody Map<String, Object> body) {
        return Result.ok(opsCaseService.update(id, body));
    }

    @PostMapping("/{id}/submit")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<OpsCase> submit(@PathVariable Long id) {
        return Result.ok(opsCaseService.submit(id));
    }

    @PostMapping("/{id}/review")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<OpsCase> review(@PathVariable Long id, @RequestBody Map<String, Object> body) {
        return Result.ok(opsCaseService.review(id, body));
    }
}
