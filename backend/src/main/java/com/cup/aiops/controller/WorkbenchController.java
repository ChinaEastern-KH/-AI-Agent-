package com.cup.aiops.controller;

import com.cup.aiops.common.Result;
import com.cup.aiops.service.WorkbenchService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

@RestController
@RequestMapping("/api/workbench")
@RequiredArgsConstructor
public class WorkbenchController {

    private final WorkbenchService workbenchService;

    @GetMapping("/overview")
    public Result<Map<String, Object>> overview() {
        return Result.ok(workbenchService.overview());
    }
}
