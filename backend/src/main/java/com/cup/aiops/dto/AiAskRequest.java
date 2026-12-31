package com.cup.aiops.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

@Data
public class AiAskRequest {
    @NotBlank(message = "请输入故障现象或问题")
    private String question;
    private Long deviceId;
    private Long conversationId;
    /** 关联工单（从工单详情发起 AI 诊断时传入，归档时用于归集 AI 诊断结论） */
    private Long workOrderId;
    private Integer topK;
    private Boolean forceExtractive;
}