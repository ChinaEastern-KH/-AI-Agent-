package com.cup.aiops.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

@Data
public class AiFeedbackRequest {
    /** 采纳 / 纠正 / 无用 */
    @NotBlank(message = "请选择反馈类型")
    private String action;
    /** 回答有误 / 知识库无依据 / 答非所问 / 其他 */
    private String reasonCode;
    /** action=纠正 时必填：工程师给出的正确处理结论或步骤 */
    private String correctedAnswer;
    private String note;
}
