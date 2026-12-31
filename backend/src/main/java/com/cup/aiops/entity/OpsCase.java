package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 运维经验案例卡：工单验收归档时自动生成结构化复盘草稿，
 * 工程师补充实际根因与维修步骤，管理员/调度员审核后发布到知识库与图谱。
 */
@Data
@TableName("ops_case")
public class OpsCase {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String caseNo;
    private Long orderId;
    private String orderNo;
    private String title;
    private Long deviceId;
    private String deviceName;
    private String deviceNo;
    private String deviceLocation;
    private String faultType;
    private String status;
    private String symptom;
    private String aiConclusion;
    private String rootCause;
    private String repairSteps;
    private String partsUsed;
    private BigDecimal repairHours;
    private BigDecimal downtimeHours;
    private Integer satisfactionScore;
    private String satisfactionComment;
    private String reusableAdvice;
    private Long kbDocId;
    private LocalDateTime publishedAt;
    private Long createdBy;
    private String creatorName;
    private Long reviewedBy;
    private String reviewerName;
    private LocalDateTime reviewedAt;
    private String reviewNote;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
