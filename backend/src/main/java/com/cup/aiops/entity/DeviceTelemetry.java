package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 设备遥测时序点：由遥测模拟器或网关按周期写入，用于趋势分析、健康档案与风险预测。
 */
@Data
@TableName("device_telemetry")
public class DeviceTelemetry {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long deviceId;
    private String metricKey;
    private String metricName;
    private BigDecimal metricValue;
    private String unit;
    private String source;
    private LocalDateTime collectedAt;
    private LocalDateTime createdAt;
}
