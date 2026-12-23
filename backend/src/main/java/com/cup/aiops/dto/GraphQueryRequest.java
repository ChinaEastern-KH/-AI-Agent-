package com.cup.aiops.dto;

import lombok.Data;

@Data
public class GraphQueryRequest {
    private String question = "";
    private Long deviceId;
}