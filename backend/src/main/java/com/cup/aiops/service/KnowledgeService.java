package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.dto.KnowledgeSearchRequest;
import com.cup.aiops.entity.KnowledgeChunk;
import com.cup.aiops.entity.KnowledgeDoc;
import com.cup.aiops.mapper.KnowledgeChunkMapper;
import com.cup.aiops.mapper.KnowledgeDocMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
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
    private final JdbcTemplate jdbcTemplate;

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

    // 注意：不要在此方法上加 @Transactional！aiGateway.deleteDoc 会让 AI 服务回删 knowledge_chunk，
    // 若本地事务尚未提交会与 AI 侧删切片互相等行锁（实测卡 50s）。逐条自动提交即可。
    public void delete(Long id) {
        KnowledgeDoc doc = docMapper.selectById(id);
        if (doc == null) {
            throw new BusinessException("知识文档不存在");
        }
        chunkMapper.delete(new LambdaQueryWrapper<KnowledgeChunk>().eq(KnowledgeChunk::getDocId, id));
        docMapper.deleteById(id);
        // 同步清理图谱三元组与经验案例引用，避免出现“已发布案例指向不存在的知识文档”或图谱残留事实
        Long tid = TenantContext.get();
        jdbcTemplate.update("DELETE FROM knowledge_triple WHERE tenant_id = ? AND doc_id = ?", tid, id);
        jdbcTemplate.update("UPDATE ops_case SET kb_doc_id = NULL WHERE tenant_id = ? AND kb_doc_id = ?", tid, id);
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
            // 新内容尚未成功向量化时，旧切片/旧向量已与正文不一致，必须清理，保证 indexed=0 与检索结果一致
            clearStaleIndex(doc.getId());
            doc.setIndexed(0);
            doc.setChunkCount(0);
            docMapper.updateById(doc);
        }
    }

    /** 索引失败后的清理：删除 MySQL 旧切片，并尽力移除 AI 侧的旧向量，避免检索命中过期内容 */
    private void clearStaleIndex(Long docId) {
        try {
            chunkMapper.delete(new LambdaQueryWrapper<KnowledgeChunk>().eq(KnowledgeChunk::getDocId, docId));
        } catch (Exception e) {
            log.warn("清理文档 [{}] 旧切片失败：{}", docId, e.getMessage());
        }
        try {
            aiGateway.deleteDoc(docId);
        } catch (Exception e) {
            log.warn("清理文档 [{}] 旧向量失败（可手动重建索引）：{}", docId, e.getMessage());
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
                clearStaleIndex(d.getId());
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