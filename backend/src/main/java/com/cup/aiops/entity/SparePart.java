package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("spare_part")
public class SparePart {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String partNo;
    private String name;
    private String model;
    private Integer stock;
    private Integer safetyStock;
    private String unit;
    private String location;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}