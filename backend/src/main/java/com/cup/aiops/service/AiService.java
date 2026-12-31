package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.dto.AiAskRequest;
import com.cup.aiops.entity.AiConversation;
import com.cup.aiops.entity.AiFeedback;
import com.cup.aiops.entity.AiMessage;
import com.cup.aiops.entity.LearningSample;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.AiConversationMapper;
import com.cup.aiops.mapper.AiFeedbackMapper;
import com.cup.aiops.mapper.AiMessageMapper;
import com.cup.aiops.mapper.LearningSampleMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.DigestUtils;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

@Slf4j
@Service
@RequiredArgsConstructor
public class AiService {

    private final AiGateway aiGateway;
    private final AiConversationMapper conversationMapper;
    private final AiMessageMapper messageMapper;
    private final AiFeedbackMapper feedbackMapper;
    private final LearningSampleMapper learningSampleMapper;
    private final WorkOrderMapper workOrderMapper;
    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;

    @SuppressWarnings("unchecked")
    @Transactional
    public Map<String, Object> ask(AiAskRequest req) {
        Long uid = AuthContext.userId();
        String question = req.getQuestion().trim();
        int topK = req.getTopK() == null ? 5 : req.getTopK();
        String cacheKey = askCacheKey(question, req.getDeviceId(), topK, Boolean.TRUE.equals(req.getForceExtractive()));
        boolean isAdmin = AuthContext.get() != null && AuthContext.get().hasRole("ADMIN");
        // 先校验会话归属再调用大模型：避免越权请求消耗一次完整的 LLM 推理
        if (req.getConversationId() != null) {
            AiConversation conv = requireConversation(req.getConversationId());
            if (!conv.getUserId().equals(uid) && !isAdmin) {
                throw new BusinessException(403, "无权在该会话中提问");
            }
        }
        // 校验关联工单：防止把无权访问/已取消/不存在的工单写入会话，避免存档时经验卡引用到被污染的 AI 诊断
        validateWorkOrder(req.getWorkOrderId(), uid, isAdmin);

        Map<String, Object> aiResp = null;
        boolean cached = false;
        try {
            String cachedJson = redisTemplate.opsForValue().get(cacheKey);
            if (cachedJson != null) {
                aiResp = objectMapper.readValue(cachedJson, new TypeReference<Map<String, Object>>() {});
                cached = true;
            }
        } catch (Exception e) {
            log.warn("读取 AI 缓存失败：{}", e.getMessage());
        }
        if (aiResp == null) {
            aiResp = aiGateway.ask(question, req.getDeviceId(), topK, Boolean.TRUE.equals(req.getForceExtractive()));
            if (!isFallbackResponse(aiResp)) {
                try {
                    redisTemplate.opsForValue().set(cacheKey, objectMapper.writeValueAsString(aiResp), Duration.ofMinutes(10));
                } catch (Exception e) {
                    log.warn("写入 AI 缓存失败：{}", e.getMessage());
                }
            }
        }

        Map<String, Object> saved = persistExchange(uid, isAdmin, question, req.getConversationId(), req.getWorkOrderId(), aiResp, cached);
        Map<String, Object> result = new LinkedHashMap<>(aiResp);
        result.put("citations", aiResp.getOrDefault("citations", new ArrayList<>()));
        result.put("conversationId", saved.get("conversationId"));
        result.put("messageId", saved.get("messageId"));
        result.put("cached", saved.get("cached"));
        return result;
    }

    private Map<String, Object> persistExchange(Long uid, boolean isAdmin, String question, Long conversationId,
                                                Long workOrderId, Map<String, Object> aiResp, boolean cached) {
        LocalDateTime now = LocalDateTime.now();
        AiConversation conv;
        if (conversationId != null) {
            conv = conversationMapper.selectById(conversationId);
            if (conv == null) {
                throw new BusinessException("会话不存在");
            }
            if (!conv.getUserId().equals(uid) && !isAdmin) {
                throw new BusinessException(403, "无权在该会话中提问");
            }
            if (workOrderId != null && conv.getOrderId() == null) {
                conv.setOrderId(workOrderId);
            }
            conv.setUpdatedAt(now);
            conversationMapper.updateById(conv);
        } else {
            conv = new AiConversation();
            conv.setUserId(uid);
            conv.setOrderId(workOrderId);
            conv.setTitle(question.length() > 28 ? question.substring(0, 28) + "…" : question);
            conv.setCreatedAt(now);
            conv.setUpdatedAt(now);
            conversationMapper.insert(conv);
        }

        AiMessage userMsg = new AiMessage();
        userMsg.setConversationId(conv.getId());
        userMsg.setRole("user");
        userMsg.setContent(question);
        userMsg.setCreatedAt(now);
        messageMapper.insert(userMsg);

        String answer = aiResp.get("answer") == null ? "" : String.valueOf(aiResp.get("answer"));
        Object citations = aiResp.getOrDefault("citations", new ArrayList<>());
        String rewritten = aiResp.get("rewritten_query") == null ? null : String.valueOf(aiResp.get("rewritten_query"));
        Object routeObj = aiResp.get("route");
        String routeStr;
        if (routeObj instanceof List<?> list) {
            List<String> parts = new ArrayList<>();
            list.forEach(x -> parts.add(String.valueOf(x)));
            routeStr = String.join(" -> ", parts);
        } else {
            routeStr = routeObj == null ? null : String.valueOf(routeObj);
        }
        Integer duration = aiResp.get("duration_ms") instanceof Number n ? n.intValue() : null;

        AiMessage assistant = new AiMessage();
        assistant.setConversationId(conv.getId());
        assistant.setRole("assistant");
        assistant.setContent(answer);
        try {
            assistant.setCitations(objectMapper.writeValueAsString(citations));
        } catch (Exception e) {
            assistant.setCitations("[]");
        }
        try {
            Object trace = aiResp.get("agent_trace");
            if (trace != null) assistant.setAgentTrace(objectMapper.writeValueAsString(trace));
            Object orchestration = aiResp.get("orchestration");
            if (orchestration != null) assistant.setOrchestration(objectMapper.writeValueAsString(orchestration));
        } catch (Exception e) {
            log.warn("Agent 轨迹序列化失败（不影响消息落库）：{}", e.getMessage());
        }
        assistant.setRewrittenQuery(rewritten);
        assistant.setRoute(routeStr);
        assistant.setDurationMs(duration);
        assistant.setCreatedAt(LocalDateTime.now());
        messageMapper.insert(assistant);

        Map<String, Object> saved = new LinkedHashMap<>();
        saved.put("conversationId", conv.getId());
        saved.put("messageId", assistant.getId());
        saved.put("cached", cached);
        return saved;
    }

    /**
     * AI 流式问答代理：优先命中 Redis 缓存（本地分片打字机输出），否则透传 AI 服务 SSE token 流；
     * 流结束后将完整问答落库并发送 type=saved 事件回传 conversationId / messageId。
     */
    public void askStream(AiAskRequest req, Long uid, boolean isAdmin, java.io.OutputStream out) {
        String question = req.getQuestion().trim();
        int topK = req.getTopK() == null ? 5 : req.getTopK();
        String cacheKey = askCacheKey(question, req.getDeviceId(), topK, Boolean.TRUE.equals(req.getForceExtractive()));
        long start = System.currentTimeMillis();

        // 提前校验会话归属，避免流结束后才因越权失败
        if (req.getConversationId() != null) {
            AiConversation conv = conversationMapper.selectById(req.getConversationId());
            if (conv == null) throw new BusinessException("会话不存在");
            if (!conv.getUserId().equals(uid) && !isAdmin) throw new BusinessException(403, "无权在该会话中提问");
        }
        validateWorkOrder(req.getWorkOrderId(), uid, isAdmin);

        Map<String, Object> cachedResp = null;
        try {
            String cachedJson = redisTemplate.opsForValue().get(cacheKey);
            if (cachedJson != null) {
                cachedResp = objectMapper.readValue(cachedJson, new TypeReference<Map<String, Object>>() {});
            }
        } catch (Exception e) {
            log.warn("读取 AI 流式缓存失败：{}", e.getMessage());
        }

        if (cachedResp != null) {
            String answer = String.valueOf(cachedResp.getOrDefault("answer", ""));
            Map<String, Object> meta = new LinkedHashMap<>(cachedResp);
            meta.remove("answer");
            meta.put("type", "meta");
            writeSse(out, meta);
            for (int i = 0; i < answer.length(); i += 12) {
                Map<String, Object> d = new HashMap<>();
                d.put("type", "delta");
                d.put("delta", answer.substring(i, Math.min(i + 12, answer.length())));
                writeSse(out, d);
                try { Thread.sleep(12); } catch (InterruptedException ignored) { Thread.currentThread().interrupt(); }
            }
            Map<String, Object> done = new LinkedHashMap<>(cachedResp);
            done.put("type", "done");
            done.put("cached", true);
            done.put("duration_ms", System.currentTimeMillis() - start);
            writeSse(out, done);
            Map<String, Object> saved = persistExchange(uid, isAdmin, question, req.getConversationId(), req.getWorkOrderId(), cachedResp, true);
            saved.put("type", "saved");
            writeSse(out, saved);
            return;
        }

        Map<String, Object> body = new HashMap<>();
        body.put("question", question);
        body.put("device_id", req.getDeviceId());
        body.put("top_k", topK);
        body.put("force_extractive", Boolean.TRUE.equals(req.getForceExtractive()));

        Map<String, Object> doneData = null;
        java.net.HttpURLConnection conn = null;
        try {
            conn = aiGateway.openAskStream(body, 300000);
            try (java.io.BufferedReader reader = new java.io.BufferedReader(
                    new java.io.InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                StringBuilder eventData = new StringBuilder();
                while ((line = reader.readLine()) != null) {
                    if (line.isEmpty()) {
                        if (eventData.length() > 0) {
                            try {
                                Map<String, Object> obj = objectMapper.readValue(eventData.toString(),
                                        new TypeReference<Map<String, Object>>() {});
                                if ("done".equals(obj.get("type"))) doneData = obj;
                            } catch (Exception ignored) {
                            }
                            eventData.setLength(0);
                        }
                        out.write('\n');
                        out.flush();
                    } else if (line.startsWith("data:")) {
                        if (eventData.length() > 0) eventData.append('\n');
                        eventData.append(line.substring(5).trim());
                        out.write((line + "\n").getBytes(StandardCharsets.UTF_8));
                    }
                }
                out.flush();
            }
        } catch (BusinessException e) {
            Map<String, Object> err = new LinkedHashMap<>();
            err.put("type", "error");
            err.put("message", e.getMessage());
            writeSse(out, err);
            return;
        } catch (Exception e) {
            log.warn("读取 AI SSE 流异常：{}", e.getMessage());
        } finally {
            if (conn != null) conn.disconnect();
        }

        Map<String, Object> aiResp;
        boolean cachedFlag = false;
        if (doneData != null && doneData.get("answer") != null && !String.valueOf(doneData.get("answer")).isEmpty()) {
            aiResp = new LinkedHashMap<>(doneData);
            aiResp.remove("type");
        } else {
            // 流式中断/空结果兜底：回退非流式调用，仍按流式事件格式返回，保证前端不丢消息
            aiResp = aiGateway.ask(question, req.getDeviceId(), topK, Boolean.TRUE.equals(req.getForceExtractive()));
            String answer = String.valueOf(aiResp.getOrDefault("answer", ""));
            Map<String, Object> meta = new LinkedHashMap<>(aiResp);
            meta.remove("answer");
            meta.put("type", "meta");
            writeSse(out, meta);
            for (int i = 0; i < answer.length(); i += 20) {
                Map<String, Object> d = new HashMap<>();
                d.put("type", "delta");
                d.put("delta", answer.substring(i, Math.min(i + 20, answer.length())));
                writeSse(out, d);
            }
            Map<String, Object> done = new LinkedHashMap<>(aiResp);
            done.put("type", "done");
            writeSse(out, done);
        }

        if (!isFallbackResponse(aiResp)) {
            try {
                redisTemplate.opsForValue().set(cacheKey, objectMapper.writeValueAsString(aiResp), Duration.ofMinutes(10));
            } catch (Exception e) {
                log.warn("写入 AI 缓存失败：{}", e.getMessage());
            }
        }
        Map<String, Object> saved = persistExchange(uid, isAdmin, question, req.getConversationId(), req.getWorkOrderId(), aiResp, cachedFlag);
        saved.put("type", "saved");
        writeSse(out, saved);
    }

    private void writeSse(java.io.OutputStream out, Map<String, Object> data) {
        try {
            String json = objectMapper.writeValueAsString(data);
            out.write(("data: " + json + "\n\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
        } catch (Exception e) {
            log.warn("SSE 写出失败：{}", e.getMessage());
        }
    }

    public List<AiConversation> conversations() {
        Long uid = AuthContext.userId();
        List<AiConversation> list = conversationMapper.selectList(new LambdaQueryWrapper<AiConversation>()
                .eq(AiConversation::getUserId, uid).orderByDesc(AiConversation::getUpdatedAt).orderByDesc(AiConversation::getId));
        for (AiConversation c : list) {
            Long cnt = messageMapper.selectCount(new LambdaQueryWrapper<AiMessage>().eq(AiMessage::getConversationId, c.getId()));
            c.setMessageCount(cnt.intValue());
        }
        return list;
    }

    public List<Map<String, Object>> messages(Long conversationId) {
        AiConversation conv = requireConversation(conversationId);
        Long uid = AuthContext.userId();
        if (!conv.getUserId().equals(uid) && !AuthContext.get().hasRole("ADMIN")) {
            throw new BusinessException(403, "无权查看该会话");
        }
        List<AiMessage> list = messageMapper.selectList(new LambdaQueryWrapper<AiMessage>()
                .eq(AiMessage::getConversationId, conversationId).orderByAsc(AiMessage::getId));
        List<Map<String, Object>> result = new ArrayList<>();
        for (AiMessage m : list) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", m.getId());
            item.put("conversationId", m.getConversationId());
            item.put("role", m.getRole());
            item.put("content", m.getContent());
            try {
                item.put("citations", m.getCitations() == null ? List.of()
                        : objectMapper.readValue(m.getCitations(), new TypeReference<List<Map<String, Object>>>() {}));
            } catch (Exception e) {
                item.put("citations", List.of());
            }
            item.put("rewrittenQuery", m.getRewrittenQuery());
            item.put("route", m.getRoute());
            item.put("durationMs", m.getDurationMs());
            try {
                item.put("agentTrace", m.getAgentTrace() == null ? List.of()
                        : objectMapper.readValue(m.getAgentTrace(), new TypeReference<List<Map<String, Object>>>() {}));
            } catch (Exception e) {
                item.put("agentTrace", List.of());
            }
            try {
                item.put("orchestration", m.getOrchestration() == null ? null
                        : objectMapper.readValue(m.getOrchestration(), new TypeReference<Map<String, Object>>() {}));
            } catch (Exception e) {
                item.put("orchestration", null);
            }
            if ("assistant".equals(m.getRole())) {
                AiFeedback fb = feedbackMapper.selectOne(new LambdaQueryWrapper<AiFeedback>()
                        .eq(AiFeedback::getMessageId, m.getId()).eq(AiFeedback::getUserId, conv.getUserId()).last("LIMIT 1"));
                if (fb == null) {
                    item.put("feedback", null);
                } else {
                    Map<String, Object> fm = new LinkedHashMap<>();
                    fm.put("id", fb.getId());
                    fm.put("action", fb.getAction());
                    fm.put("reasonCode", fb.getReasonCode());
                    fm.put("correctedAnswer", fb.getCorrectedAnswer());
                    fm.put("note", fb.getNote());
                    fm.put("updatedAt", fb.getUpdatedAt());
                    item.put("feedback", fm);
                }
            }
            item.put("createdAt", m.getCreatedAt());
            result.add(item);
        }
        return result;
    }

    @Transactional
    public void deleteConversation(Long conversationId) {
        AiConversation conv = requireConversation(conversationId);
        Long uid = AuthContext.userId();
        if (!conv.getUserId().equals(uid) && !AuthContext.get().hasRole("ADMIN")) {
            throw new BusinessException(403, "无权删除该会话");
        }
        List<AiFeedback> feedbacks = feedbackMapper.selectList(new LambdaQueryWrapper<AiFeedback>()
                .eq(AiFeedback::getConversationId, conversationId));
        if (!feedbacks.isEmpty()) {
            // 会话删除后，由该会话 AI 反馈派生的训练样本一并清理，避免样本池残留孤儿样本
            List<Long> fbIds = feedbacks.stream().map(AiFeedback::getId).toList();
            learningSampleMapper.delete(new LambdaQueryWrapper<LearningSample>()
                    .eq(LearningSample::getSourceType, "ai_feedback").in(LearningSample::getSourceId, fbIds));
            feedbackMapper.delete(new LambdaQueryWrapper<AiFeedback>().eq(AiFeedback::getConversationId, conversationId));
        }
        messageMapper.delete(new LambdaQueryWrapper<AiMessage>().eq(AiMessage::getConversationId, conversationId));
        conversationMapper.deleteById(conversationId);
    }

    /** 关联工单合法性校验：存在、未取消，且当前用户是管理员/调度员/上报人/被指派工程师 */
    private void validateWorkOrder(Long workOrderId, Long uid, boolean isAdmin) {
        if (workOrderId == null) return;
        WorkOrder order = workOrderMapper.selectById(workOrderId);
        if (order == null) throw new BusinessException("关联工单不存在");
        if ("已取消".equals(order.getStatus())) throw new BusinessException("已取消工单不能关联 AI 诊断");
        if (isAdmin) return;
        AuthContext.LoginUser u = AuthContext.get();
        if (u != null && u.hasRole("DISPATCHER")) return;
        boolean reporter = uid != null && uid.equals(order.getReporterId());
        boolean assignee = uid != null && uid.equals(order.getAssigneeId());
        if (!reporter && !assignee) throw new BusinessException(403, "无权为该工单发起 AI 辅助诊断");
    }

    private AiConversation requireConversation(Long id) {
        AiConversation conv = conversationMapper.selectById(id);
        if (conv == null) {
            throw new BusinessException("会话不存在");
        }
        return conv;
    }

    public Map<String, Object> status() {
        Map<String, Object> result = new HashMap<>();
        boolean healthy = aiGateway.healthy();
        result.put("healthy", healthy);
        if (healthy) {
            try {
                result.putAll(aiGateway.stats());
            } catch (Exception e) {
                result.put("statsError", e.getMessage());
            }
        } else {
            result.put("message", "AI 服务未启动，工单业务不受影响");
        }
        return result;
    }

    private String askCacheKey(String question, Long deviceId, int topK, boolean forceExtractive) {
        // 多租户：缓存键带租户前缀，避免不同租户相同问题互相命中；
        // 生成模式（抽取式对比 / LLM）与 topK 入键，避免对比开关被缓存污染、不同召回规模互相命中
        String mode = forceExtractive ? "ex" : "llm";
        return "ai:ask:t" + TenantContext.get() + ":" + DigestUtils.md5DigestAsHex(
                (question + "|" + deviceId + "|" + topK + "|" + mode).getBytes(StandardCharsets.UTF_8));
    }

    /** 降级兜底答案（LLM 不可用/调用失败）不入缓存，避免 LLM 恢复后同题仍返回降级答案 */
    private boolean isFallbackResponse(Map<String, Object> aiResp) {
        Object mode = aiResp == null ? null : aiResp.get("mode");
        return mode != null && String.valueOf(mode).startsWith("extractive-fallback");
    }

    /** 语音上报：把音频转发给 AI 服务转写为文字 */
    public Map<String, Object> transcribe(org.springframework.web.multipart.MultipartFile file) {
        if (file == null || file.isEmpty()) {
            throw new BusinessException("请上传语音文件");
        }
        return aiGateway.transcribe(file);
    }

    public Map<String, Object> graphExtract() {
        return aiGateway.graphExtract();
    }

    public Map<String, Object> graphTriples(String fault) {
        return aiGateway.graphTriples(fault);
    }

    public Map<String, Object> graphStats() {
        return aiGateway.graphStats();
    }

    public Map<String, Object> graphQuery(String question, Long deviceId) {
        return aiGateway.graphQuery(question, deviceId);
    }

    public Map<String, Object> graphRebuild() {
        return aiGateway.graphRebuild();
    }
}