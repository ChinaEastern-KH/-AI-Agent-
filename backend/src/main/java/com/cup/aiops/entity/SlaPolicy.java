package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 工单 SLA 策略：按紧急度定义响应时限（上报→接单）与解决时限（上报→完成）。
 */
@Data
@TableName("sla_policy")
public class SlaPolicy {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String urgency;
    private Integer respondMinutes;
    private Integer resolveMinutes;
    private Integer enabled;
    private String description;
    private LocalDateTime updatedAt;
}
