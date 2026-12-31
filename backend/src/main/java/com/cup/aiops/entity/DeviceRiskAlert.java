package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 设备潜在风险提醒记录（风险预测模块产生，独立于阈值规则预警 alert_record）。
 * 同一设备在风险未升级/未恶化前只保留一条未处理提醒，处理/忽略后需分数明显上升或等级升级才会重新提醒。
 */
@Data
@TableName("device_risk_alert")
public class DeviceRiskAlert {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String riskNo;
    private Long deviceId;
    private String deviceName;
    private String riskLevel;
    private BigDecimal riskScore;
    private String riskWindow;
    private String factorsJson;
    private String summary;
    private String suggestion;
    private String status;
    private Long handledBy;
    private String handlerName;
    private LocalDateTime handledAt;
    private String handleNote;
    private Long workOrderId;
    private String workOrderNo;
    private LocalDateTime triggeredAt;
    private LocalDateTime createdAt;
}
