package com.cup.aiops.service;

import com.cup.aiops.common.BusinessException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.HashMap;
import java.util.Map;

@Component
public class AiGateway {

    private final RestClient client;
    private final String baseUrl;

    public AiGateway(RestClient.Builder builder,
                     @Value("${app.ai.base-url:http://127.0.0.1:8000}") String baseUrl,
                     @Value("${app.ai.timeout-ms:60000}") int timeoutMs) {
        this.baseUrl = baseUrl;
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(3000);
        factory.setReadTimeout(timeoutMs);
        this.client = builder.baseUrl(baseUrl).requestFactory(factory).build();
    }

    /** 打开到 AI 服务 /ai/ask/stream 的原始 SSE 流连接，调用方负责读取并 disconnect */
    public java.net.HttpURLConnection openAskStream(Map<String, Object> body, int readTimeoutMs) {
        java.net.HttpURLConnection conn = null;
        try {
            java.net.URI uri = java.net.URI.create(baseUrl + "/ai/ask/stream");
            conn = (java.net.HttpURLConnection) uri.toURL().openConnection();
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setConnectTimeout(3000);
            conn.setReadTimeout(readTimeoutMs);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            conn.setRequestProperty("Accept", "text/event-stream");
            byte[] payload = new com.fasterxml.jackson.databind.ObjectMapper().writeValueAsBytes(body);
            try (java.io.OutputStream os = conn.getOutputStream()) {
                os.write(payload);
            }
            int code = conn.getResponseCode();
            if (code != 200) {
                conn.disconnect();
                throw new BusinessException(503, "AI 流式服务返回异常状态 HTTP " + code);
            }
            return conn;
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            if (conn != null) conn.disconnect();
            throw unavailable(e);
        }
    }

    private BusinessException unavailable(Exception e) {
        return new BusinessException(503, "AI 服务暂不可用（" + e.getClass().getSimpleName() + "），系统已降级为传统工单流转模式");
    }

    public boolean healthy() {
        try {
            Map<?, ?> resp = client.get().uri("/health").retrieve().body(Map.class);
            return resp != null && "ok".equalsIgnoreCase(String.valueOf(resp.get("status")));
        } catch (Exception e) {
            return false;
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> ask(String question, Long deviceId, int topK) {
        Map<String, Object> body = new HashMap<>();
        body.put("question", question);
        body.put("device_id", deviceId);
        body.put("top_k", topK);
        try {
            return client.post().uri("/ai/ask").body(body).retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> ingest(Long docId, String title, String sourceType, String content) {
        Map<String, Object> body = new HashMap<>();
        body.put("doc_id", docId);
        body.put("title", title);
        body.put("source_type", sourceType);
        body.put("content", content);
        try {
            return client.post().uri("/ai/kb/ingest").body(body).retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    public void deleteDoc(Long docId) {
        try {
            client.delete().uri("/ai/kb/delete/{id}", docId).retrieve().toBodilessEntity();
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> reindex() {
        try {
            return client.post().uri("/ai/kb/reindex").retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> search(String query, int topK) {
        Map<String, Object> body = new HashMap<>();
        body.put("query", query);
        body.put("top_k", topK);
        try {
            return client.post().uri("/ai/kb/search").body(body).retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> stats() {
        try {
            return client.get().uri("/ai/stats").retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> graphStats() {
        try {
            return client.get().uri("/ai/graph/stats").retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> graphQuery(String question, Long deviceId) {
        Map<String, Object> body = new HashMap<>();
        body.put("question", question == null ? "" : question);
        body.put("device_id", deviceId);
        try {
            return client.post().uri("/ai/graph/query").body(body).retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> graphRebuild() {
        try {
            return client.post().uri("/ai/graph/rebuild").retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }
}