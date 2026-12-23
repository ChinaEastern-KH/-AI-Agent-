package com.cup.aiops.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

@Data
public class WorkOrderCreateRequest {
    @NotNull(message = "请选择故障设备")
    private Long deviceId;
    @NotBlank(message = "请填写故障标题")
    private String title;
    @NotBlank(message = "请填写故障描述")
    private String description;
    private String faultType;
    private String urgency = "中";
    private String imageUrl;
}