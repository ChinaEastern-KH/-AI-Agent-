package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

@Data
@TableName("device")
public class Device {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String deviceNo;
    private String name;
    private Long categoryId;
    private String model;
    private String manufacturer;
    private String location;
    private String status;
    private LocalDate purchaseDate;
    private Integer runHours;
    private Integer maintenanceCycleDays;
    private LocalDate lastMaintenanceDate;
    private String qrCode;
    private String remark;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;

    @TableField(exist = false)
    private String categoryName;
}