package com.cup.aiops.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

@Data
public class KnowledgeSearchRequest {
    @NotBlank(message = "请输入检索问题")
    private String query;
    private Integer topK = 5;
}