package com.cup.aiops.controller;

import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.PageResult;
import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.dto.WorkOrderActionRequests;
import com.cup.aiops.dto.WorkOrderCreateRequest;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.service.WorkOrderService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/work-orders")
@RequiredArgsConstructor
public class WorkOrderController {

    private final WorkOrderService workOrderService;

    @GetMapping
    public Result<PageResult<WorkOrder>> page(@RequestParam(required = false) String status,
                                              @RequestParam(required = false) String keyword,
                                              @RequestParam(required = false) Long deviceId,
                                              @RequestParam(required = false) Long assigneeId,
                                              @RequestParam(required = false) Long reporterId,
                                              @RequestParam(required = false) String urgency,
                                              @RequestParam(required = false) String scope,
                                              @RequestParam(defaultValue = "1") long page,
                                              @RequestParam(defaultValue = "10") long size) {
        AuthContext.LoginUser cu = AuthContext.get();
        if (cu != null) {
            boolean broad = cu.hasAnyRole("ADMIN", "DISPATCHER");
            if (!broad) {
                if ("reported".equals(scope)) {
                    assigneeId = null;
                    reporterId = cu.userId();
                } else if (cu.hasRole("ENGINEER")) {
                    // 工程师默认只看指派给自己的工单；查看本人上报需显式 scope=reported
                    reporterId = null;
                    assigneeId = cu.userId();
                } else {
                    // 一线操作工只能查看本人上报的工单
                    assigneeId = null;
                    reporterId = cu.userId();
                }
            } else if ("assigned".equals(scope)) {
                assigneeId = cu.userId();
            } else if ("reported".equals(scope)) {
                reporterId = cu.userId();
            }
        }
        return Result.ok(workOrderService.page(status, deviceId, keyword, assigneeId, reporterId, urgency, page, size));
    }

    @GetMapping("/{id}")
    public Result<WorkOrder> detail(@PathVariable Long id) {
        return Result.ok(workOrderService.detail(id));
    }

    @PostMapping
    public Result<WorkOrder> create(@Valid @RequestBody WorkOrderCreateRequest req) {
        String orderNo = workOrderService.generateOrderNo();
        return Result.ok(workOrderService.createWithNo(req, orderNo));
    }

    @PostMapping("/{id}/assign")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<WorkOrder> assign(@PathVariable Long id, @Valid @RequestBody WorkOrderActionRequests.AssignRequest req) {
        return Result.ok(workOrderService.assign(id, req.getAssigneeId()));
    }

    @GetMapping("/{id}/dispatch-recommend")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<java.util.Map<String, Object>> dispatchRecommend(@PathVariable Long id) {
        return Result.ok(workOrderService.recommendDispatch(id));
    }

    @PostMapping("/{id}/auto-assign")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<WorkOrder> autoAssign(@PathVariable Long id) {
        return Result.ok(workOrderService.autoAssign(id));
    }

    @PostMapping("/{id}/rate")
    public Result<WorkOrder> rate(@PathVariable Long id, @Valid @RequestBody WorkOrderActionRequests.RateRequest req) {
        return Result.ok(workOrderService.rate(id, req));
    }

    @PostMapping("/{id}/accept")
    public Result<WorkOrder> accept(@PathVariable Long id) {
        return Result.ok(workOrderService.accept(id));
    }

    @PostMapping("/{id}/complete")
    public Result<WorkOrder> complete(@PathVariable Long id, @Valid @RequestBody WorkOrderActionRequests.CompleteRequest req) {
        return Result.ok(workOrderService.complete(id, req));
    }

    @PostMapping("/{id}/archive")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<WorkOrder> archive(@PathVariable Long id) {
        return Result.ok(workOrderService.archive(id));
    }

    @PostMapping("/{id}/cancel")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<WorkOrder> cancel(@PathVariable Long id, @RequestBody(required = false) WorkOrderActionRequests.CancelRequest req) {
        return Result.ok(workOrderService.cancel(id, req == null ? null : req.getReason()));
    }
}