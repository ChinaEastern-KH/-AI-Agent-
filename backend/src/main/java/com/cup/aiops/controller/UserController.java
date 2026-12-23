package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.dto.UserSaveRequest;
import com.cup.aiops.entity.SysRole;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.service.UserService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api")
@RequiredArgsConstructor
public class UserController {

    private final UserService userService;

    @GetMapping("/users")
    @RequireRole("ADMIN")
    public Result<List<SysUser>> list(@RequestParam(required = false) String keyword) {
        return Result.ok(userService.list(keyword));
    }

    @PostMapping("/users")
    @RequireRole("ADMIN")
    public Result<SysUser> create(@RequestBody UserSaveRequest req) {
        return Result.ok(userService.create(req));
    }

    @PutMapping("/users/{id}")
    @RequireRole("ADMIN")
    public Result<SysUser> update(@PathVariable Long id, @RequestBody UserSaveRequest req) {
        return Result.ok(userService.update(id, req));
    }

    @DeleteMapping("/users/{id}")
    @RequireRole("ADMIN")
    public Result<Void> delete(@PathVariable Long id) {
        userService.delete(id);
        return Result.ok();
    }

    @GetMapping("/roles")
    @RequireRole("ADMIN")
    public Result<List<SysRole>> roles() {
        return Result.ok(userService.roles());
    }

    @GetMapping("/users/engineers")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<List<SysUser>> engineers() {
        return Result.ok(userService.engineers());
    }
}