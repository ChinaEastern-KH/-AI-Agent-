package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.dto.KnowledgeSearchRequest;
import com.cup.aiops.entity.KnowledgeDoc;
import com.cup.aiops.service.AiGateway;
import com.cup.aiops.service.KnowledgeService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@Slf4j
@RestController
@RequestMapping("/api/knowledge")
@RequiredArgsConstructor
public class KnowledgeController {

    private final KnowledgeService knowledgeService;
    private final AiGateway aiGateway;

    /** 文档变更提交后重建 Neo4j 知识图谱（失败不影响文档保存，可稍后手动重建） */
    private void rebuildGraphQuietly() {
        try {
            aiGateway.graphRebuild();
        } catch (Exception e) {
            log.warn("知识文档变更后重建知识图谱失败：{}", e.getMessage());
        }
    }

    @GetMapping("/docs")
    public Result<List<KnowledgeDoc>> list(@RequestParam(required = false) String keyword) {
        return Result.ok(knowledgeService.list(keyword));
    }

    @GetMapping("/docs/{id}")
    public Result<Map<String, Object>> detail(@PathVariable Long id) {
        return Result.ok(knowledgeService.detail(id));
    }

    @PostMapping("/docs")
    @RequireRole("ADMIN")
    public Result<KnowledgeDoc> create(@RequestBody KnowledgeDoc doc) {
        KnowledgeDoc saved = knowledgeService.create(doc);
        rebuildGraphQuietly();
        return Result.ok(saved);
    }

    @PutMapping("/docs/{id}")
    @RequireRole("ADMIN")
    public Result<KnowledgeDoc> update(@PathVariable Long id, @RequestBody KnowledgeDoc doc) {
        KnowledgeDoc saved = knowledgeService.update(id, doc);
        rebuildGraphQuietly();
        return Result.ok(saved);
    }

    @DeleteMapping("/docs/{id}")
    @RequireRole("ADMIN")
    public Result<Void> delete(@PathVariable Long id) {
        knowledgeService.delete(id);
        return Result.ok();
    }

    @PostMapping("/reindex")
    @RequireRole("ADMIN")
    public Result<Map<String, Object>> reindex() {
        Map<String, Object> result = knowledgeService.reindexAll();
        rebuildGraphQuietly();
        return Result.ok(result);
    }

    @PostMapping("/search")
    public Result<Map<String, Object>> search(@Valid @RequestBody KnowledgeSearchRequest req) {
        return Result.ok(knowledgeService.search(req));
    }
}