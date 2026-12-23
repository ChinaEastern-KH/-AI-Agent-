package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Data
@TableName("alert_record")
public class AlertRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String alertNo;
    private Long deviceId;
    private String deviceName;
    private String ruleCode;
    private String ruleName;
    private String metricKey;
    private String metricName;
    private BigDecimal metricValue;
    private String unit;
    private BigDecimal threshold;
    private String level;
    private String status;
    private String message;
    private LocalDateTime triggeredAt;
    private Long handledBy;
    private String handlerName;
    private LocalDateTime handledAt;
    private String handleNote;
    private LocalDateTime createdAt;
}