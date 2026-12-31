package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.DeviceMaintenanceRecord;
import com.cup.aiops.service.HealthProfileService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 设备健康档案与维保记录：
 * - GET  /api/devices/{id}/health-profile        健康档案（风险分/统计/维保/时间线/遥测）
 * - GET  /api/devices/{id}/maintenance-records   维保记录列表
 * - POST /api/devices/{id}/maintenance-records   登记保养/点检/维修/换件记录
 */
@RestController
@RequestMapping("/api")
@RequiredArgsConstructor
public class HealthController {

    private final HealthProfileService healthProfileService;

    @GetMapping("/devices/{id}/health-profile")
    public Result<Map<String, Object>> profile(@PathVariable Long id) {
        return Result.ok(healthProfileService.profile(id));
    }

    @GetMapping("/devices/{id}/maintenance-records")
    public Result<List<DeviceMaintenanceRecord>> records(@PathVariable Long id) {
        return Result.ok(healthProfileService.maintenanceRecords(id));
    }

    @PostMapping("/devices/{id}/maintenance-records")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<DeviceMaintenanceRecord> add(@PathVariable Long id,
                                                @RequestBody Map<String, Object> body) {
        return Result.ok(healthProfileService.addMaintenance(id, body));
    }
}
