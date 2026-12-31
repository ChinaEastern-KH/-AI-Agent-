package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;

/**
 * 设备维保记录：保养、点检、维修、换件等，构成设备全生命周期时间线与健康档案的一部分。
 */
@Data
@TableName("device_maintenance_record")
public class DeviceMaintenanceRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String recordNo;
    private Long deviceId;
    private String maintenanceType;
    private String title;
    private String content;
    private Long technicianId;
    private String technicianName;
    private BigDecimal cost;
    private BigDecimal downtimeHours;
    private LocalDate maintenanceDate;
    private LocalDate nextDueDate;
    private Long linkedOrderId;
    private LocalDateTime createdAt;
}
