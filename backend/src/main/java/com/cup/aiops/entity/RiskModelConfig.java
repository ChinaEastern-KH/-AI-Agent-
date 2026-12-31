package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 风险评分模型配置（每租户一行，P1 误报反馈闭环与可配置权重）：
 * weightsJson 保存六因子权重，thresholdsJson 保存紧急/高/中风险阈值。
 */
@Data
@TableName("risk_model_config")
public class RiskModelConfig {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Integer version;
    private String weightsJson;
    private String thresholdsJson;
    private String remark;
    private Long updatedBy;
    private String updaterName;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
