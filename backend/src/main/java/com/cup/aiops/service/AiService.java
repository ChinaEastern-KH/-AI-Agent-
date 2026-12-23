package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.dto.AiAskRequest;
import com.cup.aiops.entity.AiConversation;
import com.cup.aiops.entity.AiMessage;
import com.cup.aiops.mapper.AiConversationMapper;
import com.cup.aiops.mapper.AiMessageMapper;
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
    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;

    @SuppressWarnings("unchecked")
    @Transactional
    public Map<String, Object> ask(AiAskRequest req) {
        Long uid = AuthContext.userId();
        String question = req.getQuestion().trim();
        int topK = req.getTopK() == null ? 5 : req.getTopK();
        String cacheKey = "ai:ask:" + DigestUtils.md5DigestAsHex((question + "|" + req.getDeviceId()).getBytes(StandardCharsets.UTF_8));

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
            aiResp = aiGateway.ask(question, req.getDeviceId(), topK);
            try {
                redisTemplate.opsForValue().set(cacheKey, objectMapper.writeValueAsString(aiResp), Duration.ofMinutes(10));
            } catch (Exception e) {
                log.warn("写入 AI 缓存失败：{}", e.getMessage());
            }
        }

        LocalDateTime now = LocalDateTime.now();
        AiConversation conv;
        if (req.getConversationId() != null) {
            conv = conversationMapper.selectById(req.getConversationId());
            if (conv == null) {
                throw new BusinessException("会话不存在");
            }
            if (!conv.getUserId().equals(uid) && !AuthContext.get().hasRole("ADMIN")) {
                throw new BusinessException(403, "无权在该会话中提问");
            }
            conv.setUpdatedAt(now);
            conversationMapper.updateById(conv);
        } else {
            conv = new AiConversation();
            conv.setUserId(uid);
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
        assistant.setRewrittenQuery(rewritten);
        assistant.setRoute(routeStr);
        assistant.setDurationMs(duration);
        assistant.setCreatedAt(LocalDateTime.now());
        messageMapper.insert(assistant);

        Map<String, Object> result = new LinkedHashMap<>(aiResp);
        result.put("citations", citations);
        result.put("conversationId", conv.getId());
        result.put("messageId", assistant.getId());
        result.put("cached", cached);
        return result;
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
        messageMapper.delete(new LambdaQueryWrapper<AiMessage>().eq(AiMessage::getConversationId, conversationId));
        conversationMapper.deleteById(conversationId);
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