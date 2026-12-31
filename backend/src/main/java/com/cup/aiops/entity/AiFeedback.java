package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * AI 回答反馈：工程师对 assistant 消息标记 采纳 / 纠正 / 无用，
 * 纠正时保存正确处理方法，作为 SFT/拒答样本池的原始来源。
 */
@Data
@TableName("ai_feedback")
public class AiFeedback {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long messageId;
    private Long conversationId;
    private Long userId;
    private String userName;
    private String action;
    private String reasonCode;
    private String correctedAnswer;
    private String note;
    private String question;
    private String answer;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
