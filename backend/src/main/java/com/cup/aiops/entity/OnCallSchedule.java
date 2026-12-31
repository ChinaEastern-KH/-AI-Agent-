package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

/**
 * 运维值班表：按日期 + 班次（白班/夜班/全天）安排值班人，SLA 超时升级时同步通知当班人员。
 */
@Data
@TableName("on_call_schedule")
public class OnCallSchedule {
    @TableId(type = IdType.AUTO)
    private Long id;
    private LocalDate shiftDate;
    private String shiftType;
    private Long userId;
    private String userName;
    private String phone;
    private String remark;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
