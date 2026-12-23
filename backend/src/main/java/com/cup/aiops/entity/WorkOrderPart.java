package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Data
@TableName("work_order_part")
public class WorkOrderPart {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long orderId;
    private Long partId;
    private String partName;
    private Integer quantity;
    private BigDecimal unitPrice;
    private LocalDateTime createdAt;
}