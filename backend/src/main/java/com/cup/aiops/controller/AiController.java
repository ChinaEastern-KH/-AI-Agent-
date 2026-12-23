package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.dto.AiAskRequest;
import com.cup.aiops.dto.GraphQueryRequest;
import com.cup.aiops.entity.AiConversation;
import com.cup.aiops.service.AiService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/ai")
@RequiredArgsConstructor
public class AiController {

    private final AiService aiService;

    @PostMapping("/ask")
    public Result<Map<String, Object>> ask(@Valid @RequestBody AiAskRequest req) {
        return Result.ok(aiService.ask(req));
    }

    @GetMapping("/conversations")
    public Result<List<AiConversation>> conversations() {
        return Result.ok(aiService.conversations());
    }

    @GetMapping("/conversations/{id}/messages")
    public Result<List<Map<String, Object>>> messages(@PathVariable Long id) {
        return Result.ok(aiService.messages(id));
    }

    @DeleteMapping("/conversations/{id}")
    public Result<Void> deleteConversation(@PathVariable Long id) {
        aiService.deleteConversation(id);
        return Result.ok();
    }

    @GetMapping("/status")
    public Result<Map<String, Object>> status() {
        return Result.ok(aiService.status());
    }

    @GetMapping("/graph/stats")
    public Result<Map<String, Object>> graphStats() {
        return Result.ok(aiService.graphStats());
    }

    @PostMapping("/graph/query")
    public Result<Map<String, Object>> graphQuery(@RequestBody GraphQueryRequest req) {
        return Result.ok(aiService.graphQuery(req.getQuestion(), req.getDeviceId()));
    }

    @PostMapping("/graph/rebuild")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> graphRebuild() {
        return Result.ok(aiService.graphRebuild());
    }
}