package com.cup.aiops.controller;

import com.cup.aiops.common.PageResult;
import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceCategory;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.service.DeviceService;
import lombok.RequiredArgsConstructor;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api")
@RequiredArgsConstructor
public class DeviceController {

    private final DeviceService deviceService;

    @GetMapping("/devices")
    public Result<PageResult<Device>> page(@RequestParam(required = false) String keyword,
                                           @RequestParam(required = false) Long categoryId,
                                           @RequestParam(required = false) String status,
                                           @RequestParam(defaultValue = "1") long page,
                                           @RequestParam(defaultValue = "10") long size) {
        return Result.ok(deviceService.page(keyword, categoryId, status, page, size));
    }

    @GetMapping("/devices/all")
    public Result<List<Device>> all() {
        return Result.ok(deviceService.all());
    }

    @GetMapping("/device-categories")
    public Result<List<DeviceCategory>> categories() {
        return Result.ok(deviceService.categories());
    }

    @GetMapping("/devices/{id}")
    public Result<Map<String, Object>> detail(@PathVariable Long id) {
        return Result.ok(deviceService.detail(id));
    }

    @GetMapping("/devices/{id}/metrics")
    public Result<List<DeviceMetric>> metrics(@PathVariable Long id) {
        return Result.ok(deviceService.metrics(id));
    }

    @GetMapping(value = "/devices/{id}/qrcode", produces = MediaType.IMAGE_PNG_VALUE)
    public ResponseEntity<byte[]> qrcode(@PathVariable Long id) {
        return ResponseEntity.ok().contentType(MediaType.IMAGE_PNG).body(deviceService.qrCode(id));
    }

    @PostMapping("/devices")
    @RequireRole("ADMIN")
    public Result<Device> create(@RequestBody Device device) {
        return Result.ok(deviceService.create(device));
    }

    @PutMapping("/devices/{id}")
    @RequireRole("ADMIN")
    public Result<Device> update(@PathVariable Long id, @RequestBody Device device) {
        return Result.ok(deviceService.update(id, device));
    }

    @DeleteMapping("/devices/{id}")
    @RequireRole("ADMIN")
    public Result<Void> delete(@PathVariable Long id) {
        deviceService.delete(id);
        return Result.ok();
    }
}