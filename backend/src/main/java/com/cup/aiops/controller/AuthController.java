package com.cup.aiops.controller;

import com.cup.aiops.common.Result;
import com.cup.aiops.dto.LoginRequest;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.service.AuthService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@RequestMapping("/api/auth")
@RequiredArgsConstructor
public class AuthController {

    private final AuthService authService;

    @PostMapping("/login")
    public Result<Map<String, Object>> login(@Valid @RequestBody LoginRequest req) {
        return Result.ok(authService.login(req));
    }

    @GetMapping("/me")
    public Result<SysUser> me() {
        return Result.ok(authService.me());
    }

    @PostMapping("/logout")
    public Result<Void> logout() {
        return Result.ok();
    }
}