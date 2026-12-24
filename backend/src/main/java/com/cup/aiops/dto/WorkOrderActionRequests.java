package com.cup.aiops.dto;

import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.math.BigDecimal;
import java.util.List;

public class WorkOrderActionRequests {

    @Data
    public static class AssignRequest {
        @NotNull(message = "请选择维修工程师")
        private Long assigneeId;
    }

    @Data
    public static class PartUsage {
        private Long partId;
        private Integer quantity;
    }

    @Data
    public static class CompleteRequest {
        @NotBlank(message = "请填写维修过程与结果")
        private String repairResult;
        @DecimalMin(value = "0", message = "维修工时不能为负数")
        private BigDecimal repairHours;
        private List<PartUsage> parts;
    }

    @Data
    public static class CancelRequest {
        private String reason;
    }

    @Data
    public static class RateRequest {
        @NotNull(message = "请选择满意度评分（1~5 星）")
        @Min(value = 1, message = "满意度评分最低 1 星")
        @Max(value = 5, message = "满意度评分最高 5 星")
        private Integer score;

        @Size(max = 200, message = "评价内容不能超过 200 字")
        private String comment;
    }
}