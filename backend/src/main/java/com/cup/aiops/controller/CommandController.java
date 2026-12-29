package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.WorkOrderCollab;
import com.cup.aiops.service.CommandService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api")
@RequiredArgsConstructor
public class CommandController {

    private final CommandService commandService;

    /** 应急指挥大屏聚合数据 */
    @GetMapping("/command/overview")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> overview() {
        return Result.ok(commandService.overview());
    }

    /** 协作部门字典 */
    @GetMapping("/command/depts")
    public Result<List<Map<String, String>>> depts() {
        return Result.ok(CommandService.DEPTS);
    }

    /** 某工单的跨部门协作任务 */
    @GetMapping("/work-orders/{id}/collabs")
    public Result<List<WorkOrderCollab>> collabs(@PathVariable Long id) {
        return Result.ok(commandService.listCollabs(id));
    }

    /** 新建跨部门协作任务（工单详情 / 指挥大屏均可调用） */
    @PostMapping("/work-orders/{id}/collabs")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<WorkOrderCollab> createCollab(@PathVariable Long id, @RequestBody Map<String, Object> req) {
        return Result.ok(commandService.createCollab(id, req));
    }

    /** 更新协作任务状态：待响应 / 处理中 / 已完成 */
    @PutMapping("/command/collabs/{id}/status")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<WorkOrderCollab> updateStatus(@PathVariable Long id, @RequestBody Map<String, Object> req) {
        String status = req.get("status") == null ? null : String.valueOf(req.get("status"));
        String note = req.get("note") == null ? null : String.valueOf(req.get("note"));
        return Result.ok(commandService.updateCollabStatus(id, status, note));
    }
}