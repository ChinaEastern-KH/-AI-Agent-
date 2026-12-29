package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 跨部门协作 / 应急调度任务：一条工单可向多个部门发起协作（如设备部、电气部、安全环保部）。
 * tenant_id 由 MyBatis-Plus 租户插件自动写入与过滤，实体无需显式持有。
 */
@Data
@TableName("work_order_collab")
public class WorkOrderCollab {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long orderId;
    private String deptCode;
    private String deptName;
    private String task;
    private String contact;
    private String status;
    private String note;
    private Long createdBy;
    private String creatorName;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
    private LocalDateTime doneAt;

    @TableField(exist = false)
    private String orderNo;
    @TableField(exist = false)
    private String orderTitle;
    @TableField(exist = false)
    private String orderStatus;
    @TableField(exist = false)
    private String deviceName;
}