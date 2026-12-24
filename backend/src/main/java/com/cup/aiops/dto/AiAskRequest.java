package com.cup.aiops.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

@Data
public class AiAskRequest {
    @NotBlank(message = "请输入故障现象或问题")
    private String question;
    private Long deviceId;
    private Long conversationId;
    private Integer topK;
    private Boolean forceExtractive;
}