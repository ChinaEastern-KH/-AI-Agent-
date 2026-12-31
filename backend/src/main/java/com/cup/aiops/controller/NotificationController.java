package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.Notification;
import com.cup.aiops.service.NotificationService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 统一通知中心：
 * - GET  /api/notifications?status=&type=&limit=  我的通知列表
 * - GET  /api/notifications/summary               未读/分类统计
 * - POST /api/notifications/{id}/read             标记单条已读
 * - POST /api/notifications/read-all              全部已读
 * - POST /api/notifications/send                  手动发送（ADMIN/DISPATCHER）
 */
@RestController
@RequestMapping("/api/notifications")
@RequiredArgsConstructor
public class NotificationController {

    private final NotificationService notificationService;

    @GetMapping
    public Result<List<Notification>> list(@RequestParam(required = false) String status,
                                            @RequestParam(required = false) String type,
                                            @RequestParam(defaultValue = "50") int limit) {
        return Result.ok(notificationService.listMine(status, type, limit));
    }

    @GetMapping("/summary")
    public Result<Map<String, Object>> summary() {
        return Result.ok(notificationService.summary());
    }

    @PostMapping("/{id}/read")
    public Result<Notification> read(@PathVariable Long id) {
        return Result.ok(notificationService.markRead(id));
    }

    @PostMapping("/read-all")
    public Result<Map<String, Object>> readAll() {
        return Result.ok(Map.of("updated", notificationService.markAllRead()));
    }

    @PostMapping("/send")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> send(@RequestBody Map<String, Object> body) {
        return Result.ok(notificationService.sendManual(body));
    }
}
