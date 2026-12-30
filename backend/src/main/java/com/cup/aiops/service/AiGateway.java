package com.cup.aiops.service;

import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.TenantContext;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestClient;
import org.springframework.web.multipart.MultipartFile;

import java.util.HashMap;
import java.util.Map;

@Component
public class AiGateway {

    private final RestClient client;
    private final RestClient extractClient;
    private final String baseUrl;

    public AiGateway(RestClient.Builder builder,
                     @Value("${app.ai.base-url:http://127.0.0.1:8000}") String baseUrl,
                     @Value("${app.ai.timeout-ms:60000}") int timeoutMs,
                     @Value("${app.ai.extract-timeout-ms:900000}") int extractTimeoutMs) {
        this.baseUrl = baseUrl;
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(3000);
        factory.setReadTimeout(timeoutMs);
        // 多租户：每次调用 AI 服务时把当前租户写入请求头，AI 服务按租户读取知识库/设备/图谱
        this.client = builder.baseUrl(baseUrl).requestFactory(factory)
                .requestInterceptor((request, body, execution) -> {
                    request.getHeaders().set("X-Tenant-Id", String.valueOf(TenantContext.get()));
                    return execution.execute(request, body);
                })
                .build();
        // 三元组抽取需逐批调用 LLM（本地 3B 模型耗时可达数分钟），单独放宽读超时，避免默认 180s 超时
        SimpleClientHttpRequestFactory extractFactory = new SimpleClientHttpRequestFactory();
        extractFactory.setConnectTimeout(3000);
        extractFactory.setReadTimeout(extractTimeoutMs);
        this.extractClient = builder.clone().baseUrl(baseUrl).requestFactory(extractFactory)
                .requestInterceptor((request, body, execution) -> {
                    request.getHeaders().set("X-Tenant-Id", String.valueOf(TenantContext.get()));
                    return execution.execute(request, body);
                })
                .build();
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
            conn.setRequestProperty("X-Tenant-Id", String.valueOf(TenantContext.get()));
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
    public Map<String, Object> ask(String question, Long deviceId, int topK, boolean forceExtractive) {
        Map<String, Object> body = new HashMap<>();
        body.put("question", question);
        body.put("device_id", deviceId);
        body.put("top_k", topK);
        body.put("force_extractive", forceExtractive);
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

    @SuppressWarnings("unchecked")
    public Map<String, Object> graphExtract() {
        try {
            return extractClient.post().uri("/ai/graph/extract").retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> graphTriples(String fault) {
        try {
            String uri = "/ai/graph/triples" + (fault != null && !fault.isBlank() ? "?fault={fault}" : "");
            if (fault != null && !fault.isBlank()) {
                return client.get().uri(uri, fault).retrieve().body(Map.class);
            }
            return client.get().uri(uri).retrieve().body(Map.class);
        } catch (Exception e) {
            throw unavailable(e);
        }
    }

    /** 语音转写：把音频文件以 multipart/form-data 转发给 AI 服务 /ai/asr */
    @SuppressWarnings("unchecked")
    public Map<String, Object> transcribe(MultipartFile file) {
        try {
            String filename = file.getOriginalFilename() == null ? "voice.webm" : file.getOriginalFilename();
            ByteArrayResource resource = new ByteArrayResource(file.getBytes()) {
                @Override
                public String getFilename() {
                    return filename;
                }
            };
            MultiValueMap<String, Object> parts = new LinkedMultiValueMap<>();
            parts.add("file", resource);
            return client.post().uri("/ai/asr")
                    .contentType(MediaType.MULTIPART_FORM_DATA)
                    .body(parts)
                    .retrieve().body(Map.class);
        } catch (org.springframework.web.client.RestClientResponseException e) {
            String msg = e.getResponseBodyAsString();
            try {
                Map<String, Object> err = new com.fasterxml.jackson.databind.ObjectMapper().readValue(msg, Map.class);
                if (err.get("detail") != null) msg = String.valueOf(err.get("detail"));
            } catch (Exception ignored) {
            }
            throw new BusinessException(400, "语音转写失败：" + msg);
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            throw unavailable(e);
        }
    }
}