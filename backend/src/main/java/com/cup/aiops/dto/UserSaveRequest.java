package com.cup.aiops.dto;

import lombok.Data;

import java.util.List;

@Data
public class UserSaveRequest {
    private String username;
    private String password;
    private String realName;
    private String phone;
    private String workerNo;
    private Integer status;
    private List<String> roles;
}