package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 待训练样本池：AI 反馈 / 风险处置反馈 / 已发布经验案例 统一入池，
 * 管理员审核后导出为 SFT（ShareGPT）、拒答、风险校准 JSONL，供本地离线再训练使用。
 */
@Data
@TableName("learning_sample")
public class LearningSample {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String sourceType;
    private Long sourceId;
    private String sampleType;
    private String question;
    private String answer;
    private String label;
    private String metaJson;
    private String status;
    private String reviewNote;
    private Long reviewedBy;
    private String reviewerName;
    private LocalDateTime reviewedAt;
    private LocalDateTime exportedAt;
    private String exportBatch;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
