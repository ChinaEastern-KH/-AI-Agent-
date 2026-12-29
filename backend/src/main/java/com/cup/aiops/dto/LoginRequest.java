package com.cup.aiops.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;

@Data
public class LoginRequest {
    @NotBlank(message = "请输入用户名")
    private String username;
    @NotBlank(message = "请输入密码")
    private String password;
    /** 租户编码：多租户登录用；不传默认 default（默认租户），兼容旧客户端与小程序 */
    private String tenantCode;
}