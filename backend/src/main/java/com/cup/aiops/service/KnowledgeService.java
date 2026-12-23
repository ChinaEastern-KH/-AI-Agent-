package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.dto.KnowledgeSearchRequest;
import com.cup.aiops.entity.KnowledgeChunk;
import com.cup.aiops.entity.KnowledgeDoc;
import com.cup.aiops.mapper.KnowledgeChunkMapper;
import com.cup.aiops.mapper.KnowledgeDocMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Slf4j
@Service
@RequiredArgsConstructor
public class KnowledgeService {

    private final KnowledgeDocMapper docMapper;
    private final KnowledgeChunkMapper chunkMapper;
    private final AiGateway aiGateway;

    public List<KnowledgeDoc> list(String keyword) {
        LambdaQueryWrapper<KnowledgeDoc> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(KnowledgeDoc::getTitle, keyword).or().like(KnowledgeDoc::getSourceType, keyword));
        }
        qw.orderByDesc(KnowledgeDoc::getId);
        List<KnowledgeDoc> docs = docMapper.selectList(qw);
        for (KnowledgeDoc d : docs) {
            d.setContentLength(d.getContent() == null ? 0 : d.getContent().length());
            d.setContent(null);
        }
        return docs;
    }

    public Map<String, Object> detail(Long id) {
        KnowledgeDoc doc = docMapper.selectById(id);
        if (doc == null) {
            throw new BusinessException("知识文档不存在");
        }
        doc.setContentLength(doc.getContent() == null ? 0 : doc.getContent().length());
        List<KnowledgeChunk> chunks = chunkMapper.selectList(new LambdaQueryWrapper<KnowledgeChunk>()
                .eq(KnowledgeChunk::getDocId, id).orderByAsc(KnowledgeChunk::getChunkIndex));
        Map<String, Object> result = new HashMap<>();
        result.put("doc", doc);
        result.put("chunks", chunks);
        return result;
    }

    public List<KnowledgeChunk> chunks(Long docId) {
        return chunkMapper.selectList(new LambdaQueryWrapper<KnowledgeChunk>()
                .eq(KnowledgeChunk::getDocId, docId).orderByAsc(KnowledgeChunk::getChunkIndex));
    }

    @Transactional
    public KnowledgeDoc create(KnowledgeDoc req) {
        validate(req);
        KnowledgeDoc doc = new KnowledgeDoc();
        doc.setTitle(req.getTitle().trim());
        doc.setSourceType(StringUtils.hasText(req.getSourceType()) ? req.getSourceType() : "设备手册");
        doc.setFileName(req.getFileName());
        doc.setContent(req.getContent());
        doc.setChunkCount(0);
        doc.setIndexed(0);
        docMapper.insert(doc);
        tryIndex(doc);
        doc.setContentLength(doc.getContent().length());
        doc.setContent(null);
        return doc;
    }

    @Transactional
    public KnowledgeDoc update(Long id, KnowledgeDoc req) {
        KnowledgeDoc old = docMapper.selectById(id);
        if (old == null) {
            throw new BusinessException("知识文档不存在");
        }
        validate(req);
        old.setTitle(req.getTitle().trim());
        old.setSourceType(StringUtils.hasText(req.getSourceType()) ? req.getSourceType() : old.getSourceType());
        old.setFileName(req.getFileName());
        old.setContent(req.getContent());
        old.setUpdatedAt(LocalDateTime.now());
        docMapper.updateById(old);
        tryIndex(old);
        KnowledgeDoc latest = docMapper.selectById(id);
        latest.setContentLength(latest.getContent() == null ? 0 : latest.getContent().length());
        latest.setContent(null);
        return latest;
    }

    public void delete(Long id) {
        KnowledgeDoc doc = docMapper.selectById(id);
        if (doc == null) {
            throw new BusinessException("知识文档不存在");
        }
        chunkMapper.delete(new LambdaQueryWrapper<KnowledgeChunk>().eq(KnowledgeChunk::getDocId, id));
        docMapper.deleteById(id);
        try {
            aiGateway.deleteDoc(id);
        } catch (Exception e) {
            log.warn("AI 服务删除文档向量失败（可稍后重建索引）：{}", e.getMessage());
        }
    }

    private void validate(KnowledgeDoc req) {
        if (!StringUtils.hasText(req.getTitle())) {
            throw new BusinessException("文档标题不能为空");
        }
        if (!StringUtils.hasText(req.getContent()) || req.getContent().trim().length() < 20) {
            throw new BusinessException("文档正文不能为空且不少于 20 字");
        }
    }

    private void tryIndex(KnowledgeDoc doc) {
        try {
            indexDoc(doc);
        } catch (Exception e) {
            log.warn("知识文档 [{}] 向量化失败：{}", doc.getTitle(), e.getMessage());
            doc.setIndexed(0);
            doc.setChunkCount(0);
            docMapper.updateById(doc);
        }
    }

    public int indexDoc(KnowledgeDoc doc) {
        Map<String, Object> resp = aiGateway.ingest(doc.getId(), doc.getTitle(), doc.getSourceType(), doc.getContent());
        Object chunksObj = resp.get("chunks");
        List<?> rawChunks = chunksObj instanceof List<?> list ? list : List.of();
        chunkMapper.delete(new LambdaQueryWrapper<KnowledgeChunk>().eq(KnowledgeChunk::getDocId, doc.getId()));
        int count = 0;
        for (Object o : rawChunks) {
            if (!(o instanceof Map<?, ?> m)) continue;
            KnowledgeChunk c = new KnowledgeChunk();
            c.setDocId(doc.getId());
            c.setChunkIndex(m.get("chunk_index") == null ? count : ((Number) m.get("chunk_index")).intValue());
            c.setContent(String.valueOf(m.get("content")));
            c.setCharCount(m.get("char_count") == null ? c.getContent().length() : ((Number) m.get("char_count")).intValue());
            c.setCreatedAt(LocalDateTime.now());
            chunkMapper.insert(c);
            count++;
        }
        doc.setChunkCount(count);
        doc.setIndexed(count > 0 ? 1 : 0);
        docMapper.updateById(doc);
        return count;
    }

    public Map<String, Object> reindexAll() {
        List<KnowledgeDoc> docs = docMapper.selectList(null);
        int success = 0, failed = 0, chunks = 0;
        String lastError = null;
        for (KnowledgeDoc d : docs) {
            try {
                chunks += indexDoc(d);
                success++;
            } catch (Exception e) {
                failed++;
                lastError = e.getMessage();
                d.setIndexed(0);
                d.setChunkCount(0);
                docMapper.updateById(d);
            }
        }
        Map<String, Object> result = new HashMap<>();
        result.put("docs", docs.size());
        result.put("success", success);
        result.put("failed", failed);
        result.put("chunks", chunks);
        if (lastError != null) result.put("lastError", lastError);
        return result;
    }

    public Map<String, Object> search(KnowledgeSearchRequest req) {
        return aiGateway.search(req.getQuery(), req.getTopK() == null ? 5 : req.getTopK());
    }
}