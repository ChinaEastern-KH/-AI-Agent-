package com.cup.aiops.controller;

import com.cup.aiops.common.PageResult;
import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.AiFeedback;
import com.cup.aiops.entity.LearningSample;
import com.cup.aiops.entity.ModelIteration;
import com.cup.aiops.service.LearningService;
import lombok.RequiredArgsConstructor;
import org.springframework.core.io.FileSystemResource;
import org.springframework.core.io.Resource;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

/**
 * 反馈驱动学习闭环（P1）：
 * 样本池（AI 反馈 / 风险反馈 / 已发布经验案例）→ 审核采纳 → 离线导出 SFT/拒答/风险校准 JSONL；
 * 模型迭代版本登记 → 填写评测指标 → 标记待发布 → 发布/回滚（保留历史版本）。
 */
@RestController
@RequestMapping("/api/learning")
@RequiredArgsConstructor
public class LearningController {

    private final LearningService learningService;

    @GetMapping("/overview")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<Map<String, Object>> overview() {
        return Result.ok(learningService.overview());
    }

    @GetMapping("/feedbacks")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<List<AiFeedback>> feedbacks(@RequestParam(defaultValue = "20") int limit) {
        return Result.ok(learningService.feedbacks(limit));
    }

    @PostMapping("/sync")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<Map<String, Object>> sync() {
        return Result.ok(learningService.syncAll());
    }

    @GetMapping("/samples")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<PageResult<LearningSample>> samples(@RequestParam(required = false) String sampleType,
                                                       @RequestParam(required = false) String status,
                                                       @RequestParam(required = false) String keyword,
                                                       @RequestParam(defaultValue = "1") long page,
                                                       @RequestParam(defaultValue = "20") long size) {
        return Result.ok(learningService.samples(sampleType, status, keyword, page, size));
    }

    @PutMapping("/samples/{id}")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<LearningSample> updateSample(@PathVariable Long id, @RequestBody Map<String, Object> body) {
        return Result.ok(learningService.updateSample(id, body));
    }

    @PostMapping("/samples/{id}/approve")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<LearningSample> approveSample(@PathVariable Long id,
                                                @RequestBody(required = false) Map<String, Object> body) {
        return Result.ok(learningService.approveSample(id, noteOf(body)));
    }

    @PostMapping("/samples/{id}/reject")
    @RequireRole({"ADMIN", "DISPATCHER"})
    public Result<LearningSample> rejectSample(@PathVariable Long id,
                                               @RequestBody(required = false) Map<String, Object> body) {
        return Result.ok(learningService.rejectSample(id, noteOf(body)));
    }

    /** 导出已采纳样本为离线训练 JSONL（写入 ai-service/llm_finetune/data/feedback_export/） */
    @PostMapping("/export")
    @RequireRole({"ADMIN"})
    public Result<Map<String, Object>> export(@RequestBody(required = false) Map<String, Object> body) {
        return Result.ok(learningService.exportSamples(body));
    }

    @GetMapping("/exports")
    @RequireRole({"ADMIN"})
    public Result<List<Map<String, Object>>> exports() {
        return Result.ok(learningService.exports());
    }

    @GetMapping("/exports/{fileName}")
    @RequireRole({"ADMIN"})
    public ResponseEntity<Resource> download(@PathVariable String fileName) {
        Path path = learningService.resolveExport(fileName);
        FileSystemResource res = new FileSystemResource(path);
        String encoded = URLEncoder.encode(fileName, StandardCharsets.UTF_8).replace("+", "%20");
        return ResponseEntity.ok()
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename*=UTF-8''" + encoded)
                .contentType(MediaType.APPLICATION_OCTET_STREAM)
                .body(res);
    }

    @GetMapping("/iterations")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER"})
    public Result<List<ModelIteration>> iterations() {
        return Result.ok(learningService.iterations());
    }

    @PostMapping("/iterations")
    @RequireRole({"ADMIN"})
    public Result<ModelIteration> createIteration(@RequestBody Map<String, Object> body) {
        return Result.ok(learningService.createIteration(body));
    }

    @PutMapping("/iterations/{id}")
    @RequireRole({"ADMIN"})
    public Result<ModelIteration> updateIteration(@PathVariable Long id, @RequestBody Map<String, Object> body) {
        return Result.ok(learningService.updateIteration(id, body));
    }

    @PostMapping("/iterations/{id}/publish")
    @RequireRole({"ADMIN"})
    public Result<ModelIteration> publishIteration(@PathVariable Long id,
                                                   @RequestBody(required = false) Map<String, Object> body) {
        return Result.ok(learningService.publishIteration(id, noteOf(body)));
    }

    @PostMapping("/iterations/{id}/rollback")
    @RequireRole({"ADMIN"})
    public Result<ModelIteration> rollbackIteration(@PathVariable Long id,
                                                    @RequestBody(required = false) Map<String, Object> body) {
        return Result.ok(learningService.rollbackIteration(id, noteOf(body)));
    }

    private String noteOf(Map<String, Object> body) {
        if (body == null) return null;
        Object v = body.get("note");
        if (v == null) v = body.get("reason");
        return v == null ? null : String.valueOf(v);
    }
}
