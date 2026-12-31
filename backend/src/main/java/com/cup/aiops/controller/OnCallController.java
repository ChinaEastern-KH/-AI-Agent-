package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.OnCallSchedule;
import com.cup.aiops.service.OnCallService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * 运维值班表：
 * - GET /api/oncall?from=&to=   日期范围值班表
 * - GET /api/oncall/today       今日值班
 * - GET /api/oncall/current     当前班次值班人
 * - POST /api/oncall            新增/更新某日期班次值班（ADMIN/DISPATCHER）
 * - PUT /api/oncall/{id}        修改（ADMIN/DISPATCHER）
 * - DELETE /api/oncall/{id}     删除（ADMIN）
 */
@RestController
@RequestMapping("/api/oncall")
@RequiredArgsConstructor
public class OnCallController {

    private final OnCallService onCallService;

    @GetMapping
    public Result<List<OnCallSchedule>> list(@RequestParam(required = false) String from,
                                              @RequestParam(required = false) String to) {
        return Result.ok(onCallService.list(from, to));
    }

    @GetMapping("/today")
    public Result<List<OnCallSchedule>> today() {
        return Result.ok(onCallService.todaySchedules());
    }

    @GetMapping("/current")
    public Result<Map<String, Object>> current() {
        return Result.ok(onCallService.current());
    }

    @PostMapping
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<OnCallSchedule> save(@RequestBody Map<String, Object> body) {
        return Result.ok(onCallService.save(body));
    }

    @PutMapping("/{id}")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<OnCallSchedule> update(@PathVariable Long id, @RequestBody Map<String, Object> body) {
        return Result.ok(onCallService.update(id, body));
    }

    @DeleteMapping("/{id}")
    @RequireRole("ADMIN")
    public Result<Void> delete(@PathVariable Long id) {
        onCallService.delete(id);
        return Result.ok();
    }
}
