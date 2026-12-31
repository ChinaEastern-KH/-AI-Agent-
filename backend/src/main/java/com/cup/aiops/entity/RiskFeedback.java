package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 风险提醒处置反馈（误报反馈闭环）：
 * 记录每次「处理/忽略」动作及是否误报（falsePositive），用于误报率统计与后续权重/阈值调整依据。
 */
@Data
@TableName("risk_feedback")
public class RiskFeedback {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long alertId;
    private String riskNo;
    private Long deviceId;
    private String deviceName;
    private String riskLevel;
    private BigDecimal riskScore;
    private String action;
    private Integer falsePositive;
    private String reason;
    private Long createdBy;
    private String creatorName;
    private LocalDateTime createdAt;
}
