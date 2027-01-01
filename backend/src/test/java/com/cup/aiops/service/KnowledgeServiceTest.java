package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.Wrapper;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.entity.KnowledgeChunk;
import com.cup.aiops.entity.KnowledgeDoc;
import com.cup.aiops.mapper.KnowledgeChunkMapper;
import com.cup.aiops.mapper.KnowledgeDocMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 回归：知识库索引失败必须清理旧切片/旧向量并把 indexed/chunk_count 置 0；删除文档必须同步清理三元组与案例引用。
 */
class KnowledgeServiceTest {

    private KnowledgeDocMapper docMapper;
    private KnowledgeChunkMapper chunkMapper;
    private AiGateway aiGateway;
    private JdbcTemplate jdbcTemplate;
    private KnowledgeService service;

    @BeforeEach
    void setUp() {
        docMapper = mock(KnowledgeDocMapper.class);
        chunkMapper = mock(KnowledgeChunkMapper.class);
        aiGateway = mock(AiGateway.class);
        jdbcTemplate = mock(JdbcTemplate.class);
        service = new KnowledgeService(docMapper, chunkMapper, aiGateway, jdbcTemplate);
        TenantContext.set(1L);
    }

    @AfterEach
    void tearDown() {
        TenantContext.clear();
    }

    @Test
    void createWhenIngestFailsClearsStaleChunksAndVectorsAndMarksUnindexed() {
        doAnswer(inv -> {
            KnowledgeDoc d = inv.getArgument(0);
            d.setId(99L);
            return 1;
        }).when(docMapper).insert(any(KnowledgeDoc.class));
        when(aiGateway.ingest(eq(99L), anyString(), anyString(), anyString()))
                .thenThrow(new BusinessException("AI 服务暂不可用"));

        KnowledgeDoc req = new KnowledgeDoc();
        req.setTitle("测试文档");
        req.setSourceType("设备手册");
        req.setFileName("test.md");
        req.setContent("这是一段足够长的设备维护说明正文，用于验证索引失败后的清理逻辑。");
        KnowledgeDoc created = service.create(req);

        assertThat(created.getIndexed()).isZero();
        assertThat(created.getChunkCount()).isZero();
        verify(chunkMapper).delete(any(Wrapper.class));
        verify(aiGateway).deleteDoc(99L);
        verify(docMapper).updateById(created);
    }

    @Test
    void reindexFailureClearsOldIndexAndCountsFailure() {
        KnowledgeDoc doc = new KnowledgeDoc();
        doc.setId(7L);
        doc.setTitle("空压机手册");
        doc.setSourceType("设备手册");
        doc.setContent("空压机排气温度异常时检查冷却器积灰与冷却水流量。这是一段测试正文。");
        doc.setIndexed(1);
        doc.setChunkCount(4);
        when(docMapper.selectList(null)).thenReturn(List.of(doc));
        when(aiGateway.ingest(eq(7L), anyString(), anyString(), anyString()))
                .thenThrow(new BusinessException("向量库不可用"));

        Map<String, Object> result = service.reindexAll();

        assertThat(result.get("success")).isEqualTo(0);
        assertThat(result.get("failed")).isEqualTo(1);
        assertThat(doc.getIndexed()).isZero();
        assertThat(doc.getChunkCount()).isZero();
        verify(chunkMapper).delete(any(Wrapper.class));
        verify(aiGateway).deleteDoc(7L);
        verify(docMapper).updateById(doc);
    }

    @Test
    void deleteRemovesChunksTriplesAndCaseReferencesEvenIfAiDeleteFails() {
        KnowledgeDoc doc = new KnowledgeDoc();
        doc.setId(12L);
        when(docMapper.selectById(12L)).thenReturn(doc);
        doThrow(new RuntimeException("AI timeout")).when(aiGateway).deleteDoc(12L);

        service.delete(12L);

        verify(chunkMapper).delete(any(Wrapper.class));
        verify(docMapper).deleteById(12L);
        ArgumentCaptor<Object> sqlArgs = ArgumentCaptor.forClass(Object.class);
        verify(jdbcTemplate).update(eq("DELETE FROM knowledge_triple WHERE tenant_id = ? AND doc_id = ?"),
                sqlArgs.capture(), sqlArgs.capture());
        assertThat(sqlArgs.getAllValues()).containsExactly(1L, 12L);
        verify(jdbcTemplate).update(eq("UPDATE ops_case SET kb_doc_id = NULL WHERE tenant_id = ? AND kb_doc_id = ?"),
                eq(1L), eq(12L));
        verify(aiGateway).deleteDoc(12L);
    }

    @Test
    void deleteRejectsMissingDocument() {
        when(docMapper.selectById(404L)).thenReturn(null);
        org.junit.jupiter.api.Assertions.assertThrows(BusinessException.class, () -> service.delete(404L));
    }
}
