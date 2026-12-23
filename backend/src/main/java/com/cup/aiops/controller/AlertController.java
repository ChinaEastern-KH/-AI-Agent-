package com.cup.aiops.controller;

import com.cup.aiops.common.PageResult;
import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.AlertRecord;
import com.cup.aiops.entity.AlertRule;
import com.cup.aiops.service.AlertService;
import lombok.Data;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/alerts")
@RequiredArgsConstructor
public class AlertController {

    private final AlertService alertService;

    @GetMapping
    public Result<PageResult<AlertRecord>> page(@RequestParam(required = false) String status,
                                                @RequestParam(required = false) String level,
                                                @RequestParam(required = false) Long deviceId,
                                                @RequestParam(required = false) String keyword,
                                                @RequestParam(defaultValue = "1") long page,
                                                @RequestParam(defaultValue = "10") long size) {
        return Result.ok(alertService.page(status, level, deviceId, keyword, page, size));
    }

    @GetMapping("/summary")
    public Result<Map<String, Object>> summary() {
        return Result.ok(alertService.summary());
    }

    @PostMapping("/evaluate")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> evaluate() {
        return Result.ok(alertService.evaluate());
    }

    @PostMapping("/{id}/handle")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<AlertRecord> handle(@PathVariable Long id, @RequestBody(required = false) HandleRequest req) {
        return Result.ok(alertService.handle(id, req == null ? null : req.getNote(), false));
    }

    @PostMapping("/{id}/ignore")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<AlertRecord> ignore(@PathVariable Long id, @RequestBody(required = false) HandleRequest req) {
        return Result.ok(alertService.handle(id, req == null ? null : req.getNote(), true));
    }

    @GetMapping("/rules")
    public Result<List<AlertRule>> rules() {
        return Result.ok(alertService.rules());
    }

    @PutMapping("/rules/{id}")
    @RequireRole("ADMIN")
    public Result<AlertRule> updateRule(@PathVariable Long id, @RequestBody RuleUpdateRequest req) {
        AlertRule patch = new AlertRule();
        patch.setOperator(req.getOperator());
        patch.setWarnValue(req.getWarnValue());
        patch.setCritValue(req.getCritValue());
        patch.setEnabled(req.getEnabled());
        patch.setDescription(req.getDescription());
        return Result.ok(alertService.updateRule(id, patch));
    }

    @Data
    public static class HandleRequest {
        private String note;
    }

    @Data
    public static class RuleUpdateRequest {
        private String operator;
        private BigDecimal warnValue;
        private BigDecimal critValue;
        private Integer enabled;
        private String description;
    }
}