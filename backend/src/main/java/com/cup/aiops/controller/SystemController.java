package com.cup.aiops.controller;

import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.service.AiGateway;
import com.cup.aiops.service.DatabaseBackupService;
import lombok.RequiredArgsConstructor;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

import java.util.LinkedHashMap;
import java.util.Map;

@RestController
@RequestMapping("/api/system")
@RequiredArgsConstructor
public class SystemController {

    private final JdbcTemplate jdbcTemplate;
    private final StringRedisTemplate redisTemplate;
    private final AiGateway aiGateway;
    private final DatabaseBackupService backupService;

    @GetMapping("/health")
    public Result<Map<String, Object>> health() {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("status", "UP");
        try {
            Integer one = jdbcTemplate.queryForObject("SELECT 1", Integer.class);
            data.put("mysql", one != null && one == 1);
        } catch (Exception e) {
            data.put("mysql", false);
        }
        try {
            String pong = redisTemplate.getConnectionFactory().getConnection().ping();
            data.put("redis", "PONG".equalsIgnoreCase(pong));
        } catch (Exception e) {
            data.put("redis", false);
        }
        data.put("ai", aiGateway.healthy());
        return Result.ok(data);
    }

    @PostMapping("/backup")
    @RequireRole({"ADMIN"})
    public Result<Map<String, Object>> backupNow() {
        try {
            return Result.ok(backupService.backupNow("manual"));
        } catch (Exception e) {
            throw new BusinessException(500, "数据库备份失败：" + e.getMessage());
        }
    }

    @GetMapping("/backups")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> backups() {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("config", backupService.configInfo());
        List<Map<String, Object>> files = backupService.listBackups();
        data.put("files", files);
        data.put("total", files.size());
        return Result.ok(data);
    }
}