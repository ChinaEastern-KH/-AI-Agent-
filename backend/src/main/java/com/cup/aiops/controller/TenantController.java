package com.cup.aiops.controller;

import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.entity.SysTenant;
import com.cup.aiops.service.TenantService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/tenants")
@RequiredArgsConstructor
public class TenantController {

    private final TenantService tenantService;

    /** 只有平台租户（默认租户 id=1）的管理员可以管理租户，避免子租户管理员越权查看/停用其他租户 */
    private void requirePlatformAdmin() {
        if (TenantContext.get() != TenantContext.DEFAULT_TENANT_ID) {
            throw new BusinessException("仅平台租户管理员可管理租户");
        }
    }

    @GetMapping
    @RequireRole("ADMIN")
    public Result<List<Map<String, Object>>> list() {
        requirePlatformAdmin();
        return Result.ok(tenantService.list());
    }

    @PostMapping
    @RequireRole("ADMIN")
    public Result<Map<String, Object>> create(@RequestBody Map<String, Object> req) {
        requirePlatformAdmin();
        return Result.ok(tenantService.create(req));
    }

    @PutMapping("/{id}/status")
    @RequireRole("ADMIN")
    public Result<SysTenant> setStatus(@PathVariable Long id, @RequestBody Map<String, Object> req) {
        requirePlatformAdmin();
        Object s = req.get("status");
        Integer status = s instanceof Number n ? n.intValue() : (s == null ? null : Integer.parseInt(String.valueOf(s)));
        return Result.ok(tenantService.setStatus(id, status));
    }

    @GetMapping("/current")
    public Result<Map<String, Object>> current() {
        return Result.ok(tenantService.current());
    }
}