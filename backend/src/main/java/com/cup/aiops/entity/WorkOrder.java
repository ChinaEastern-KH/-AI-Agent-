package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

@Data
@TableName("work_order")
public class WorkOrder {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String orderNo;
    private String title;
    private String description;
    private String imageUrl;
    private Long deviceId;
    private String faultType;
    private String urgency;
    private String status;
    private Long reporterId;
    private Long assigneeId;
    private LocalDateTime createdAt;
    private LocalDateTime assignedAt;
    private LocalDateTime acceptedAt;
    private LocalDateTime completedAt;
    private LocalDateTime archivedAt;
    private String repairResult;
    private BigDecimal repairHours;
    private String cancelReason;
    private Integer satisfactionScore;
    private String satisfactionComment;
    private LocalDateTime ratedAt;
    private LocalDateTime updatedAt;
    private String sourceType;
    private Long sourceRefId;
    private String sourceLabel;

    // ---- SLA 派生字段（不落库，由 SlaService 在查询时计算）----
    @TableField(exist = false)
    private LocalDateTime slaResponseDue;
    @TableField(exist = false)
    private LocalDateTime slaResolveDue;
    @TableField(exist = false)
    private String slaStatus;
    @TableField(exist = false)
    private Long slaOverdueMinutes;
    @TableField(exist = false)
    private Integer slaRespondMinutes;
    @TableField(exist = false)
    private Integer slaResolveMinutes;
    @TableField(exist = false)
    private String slaLevel;

    @TableField(exist = false)
    private String deviceName;
    @TableField(exist = false)
    private String deviceNo;
    @TableField(exist = false)
    private String deviceLocation;
    @TableField(exist = false)
    private String reporterName;
    @TableField(exist = false)
    private String assigneeName;
    @TableField(exist = false)
    private List<WorkOrderLog> logs;
    @TableField(exist = false)
    private List<WorkOrderPart> parts;
    @TableField(exist = false)
    private Device device;
    @TableField(exist = false)
    private List<DeviceMetric> metrics;
}