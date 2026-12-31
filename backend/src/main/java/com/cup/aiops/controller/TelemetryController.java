package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.DeviceTelemetry;
import com.cup.aiops.service.TelemetryService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * 设备遥测时序：
 * - POST /api/telemetry/ingest           写入一个遥测点（模拟器/网关）
 * - GET  /api/devices/{id}/telemetry     查询设备近 N 小时时序曲线与统计
 * - GET  /api/telemetry/overview         遥测接入概况与离线设备
 */
@RestController
@RequestMapping("/api")
@RequiredArgsConstructor
public class TelemetryController {

    private final TelemetryService telemetryService;

    @PostMapping("/telemetry/ingest")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<Map<String, Object>> ingest(@RequestBody DeviceTelemetry req) {
        return Result.ok(telemetryService.ingest(req));
    }

    @GetMapping("/devices/{id}/telemetry")
    public Result<Map<String, Object>> series(@PathVariable Long id,
                                               @RequestParam(required = false) String metricKey,
                                               @RequestParam(defaultValue = "24") int hours) {
        return Result.ok(telemetryService.series(id, metricKey, hours));
    }

    @GetMapping("/telemetry/overview")
    public Result<Map<String, Object>> overview() {
        return Result.ok(telemetryService.overview());
    }
}
