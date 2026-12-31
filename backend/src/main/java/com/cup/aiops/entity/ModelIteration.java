package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 模型迭代台账：记录一次离线再训练的数据规模、评测指标、发布与回滚，
 * 同一租户最多一个 isActive=1 的当前生效版本；实际权重切换由离线部署步骤执行并在此登记。
 */
@Data
@TableName("model_iteration")
public class ModelIteration {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String version;
    private String name;
    private String modelType;
    private String baseModel;
    private String modelPath;
    private Integer sampleCount;
    private String metricsJson;
    private String notes;
    private String status;
    private Integer isActive;
    private Long createdBy;
    private String creatorName;
    private Long reviewedBy;
    private String reviewerName;
    private LocalDateTime reviewedAt;
    private String reviewNote;
    private String publishNote;
    private Long publishedBy;
    private String publisherName;
    private LocalDateTime publishedAt;
    private LocalDateTime activatedAt;
    private LocalDateTime deactivatedAt;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
