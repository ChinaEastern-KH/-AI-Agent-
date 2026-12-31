package com.cup.aiops.controller;

import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.dto.AiAskRequest;
import com.cup.aiops.dto.AiFeedbackRequest;
import com.cup.aiops.dto.GraphQueryRequest;
import com.cup.aiops.entity.AiConversation;
import com.cup.aiops.service.AiService;
import com.cup.aiops.service.LearningService;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

@Slf4j
@RestController
@RequestMapping("/api/ai")
@RequiredArgsConstructor
public class AiController {

    private final AiService aiService;
    private final LearningService learningService;
    private final ObjectMapper objectMapper;

    /** 对 AI 回答反馈（采纳/纠正/无用），反馈同步进入待训练样本池 */
    @PostMapping("/messages/{messageId}/feedback")
    public Result<Map<String, Object>> feedback(@PathVariable Long messageId,
                                                @Valid @RequestBody AiFeedbackRequest req) {
        return Result.ok(learningService.submitAiFeedback(messageId, req));
    }

    @PostMapping("/ask")
    public Result<Map<String, Object>> ask(@Valid @RequestBody AiAskRequest req) {
        return Result.ok(aiService.ask(req));
    }

    // 不设置 produces 限制，保证未登录(401)/参数校验(400)等异常仍可按全局异常处理器输出 JSON
    @PostMapping("/ask/stream")
    public org.springframework.http.ResponseEntity<org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody> askStream(
            @Valid @RequestBody AiAskRequest req) {
        Long uid = com.cup.aiops.common.AuthContext.userId();
        boolean isAdmin = com.cup.aiops.common.AuthContext.get() != null
                && com.cup.aiops.common.AuthContext.get().hasRole("ADMIN");
        org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody body = out -> {
            try {
                aiService.askStream(req, uid, isAdmin, out);
            } catch (Exception e) {
                // 流已开始后无法再改 HTTP 状态，统一写 SSE error 事件，避免客户端收到空响应无从判断
                log.warn("AI 流式问答异常中断：{}", e.getMessage());
                try {
                    Map<String, Object> ev = new LinkedHashMap<>();
                    ev.put("type", "error");
                    ev.put("message", e instanceof BusinessException ? e.getMessage() : "AI 诊断服务处理异常，请稍后重试");
                    out.write(("data: " + objectMapper.writeValueAsString(ev) + "\n\n").getBytes(StandardCharsets.UTF_8));
                    out.flush();
                } catch (Exception ignored) {
                    // 连接已断开，忽略
                }
            }
        };
        return org.springframework.http.ResponseEntity.ok()
                .header("Cache-Control", "no-cache")
                .header("X-Accel-Buffering", "no")
                .contentType(org.springframework.http.MediaType.parseMediaType("text/event-stream;charset=UTF-8"))
                .body(body);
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

    /** 语音上报：音频转文字（multipart 字段 file，返回 text / audioSeconds / durationMs / engine） */
    @PostMapping(value = "/asr", consumes = org.springframework.http.MediaType.MULTIPART_FORM_DATA_VALUE)
    public Result<Map<String, Object>> asr(@RequestParam("file") org.springframework.web.multipart.MultipartFile file) {
        return Result.ok(aiService.transcribe(file));
    }

    /** 调用 LLM 从当前租户知识切片抽取「故障原因/维修方案」三元组（写入 knowledge_triple，随后可重建图谱） */
    @PostMapping("/graph/extract")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> graphExtract() {
        return Result.ok(aiService.graphExtract());
    }

    /** 查看已抽取的故障原因/维修方案三元组 */
    @GetMapping("/graph/triples")
    public Result<Map<String, Object>> graphTriples(@RequestParam(required = false) String fault) {
        return Result.ok(aiService.graphTriples(fault));
    }
}