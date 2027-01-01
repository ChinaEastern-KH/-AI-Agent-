package com.cup.aiops.controller;

import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.dto.AiAskRequest;
import com.cup.aiops.service.AiService;
import com.cup.aiops.service.LearningService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.asyncDispatch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.request;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 回归：AI 流式响应在已开始输出后抛异常时，必须补发 SSE error 事件（而不是空响应或把内部异常泄露给用户）。
 */
class AiControllerStreamTest {

    private AiService aiService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        aiService = mock(AiService.class);
        LearningService learningService = mock(LearningService.class);
        AiController controller = new AiController(aiService, learningService, new ObjectMapper());
        mockMvc = MockMvcBuilders.standaloneSetup(controller).build();
        AuthContext.set(new AuthContext.LoginUser(1L, "admin", "管理员",
                List.of("ADMIN"), 1L, "default", "默认租户"));
    }

    @AfterEach
    void tearDown() {
        AuthContext.clear();
    }

    private MvcResult callStream() throws Exception {
        MvcResult started = mockMvc.perform(post("/api/ai/ask/stream")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"question\":\"1号空压机排气温度高怎么办？\",\"forceExtractive\":true}"))
                .andExpect(request().asyncStarted())
                .andReturn();
        return mockMvc.perform(asyncDispatch(started)).andExpect(status().isOk()).andReturn();
    }

    @Test
    void emitsErrorEventAfterPartialOutputWhenServiceThrowsBusinessException() throws Exception {
        doAnswer(inv -> {
            OutputStream out = inv.getArgument(3);
            out.write("data: {\"type\":\"meta\",\"route\":\"diagnosis\"}\n\n".getBytes(StandardCharsets.UTF_8));
            out.flush();
            throw new BusinessException("AI 诊断会话不存在");
        }).when(aiService).askStream(any(AiAskRequest.class), eq(1L), eq(true), any(OutputStream.class));

        MvcResult result = callStream();
        String body = result.getResponse().getContentAsString(StandardCharsets.UTF_8);
        assertThat(body).contains("\"type\":\"meta\"");
        assertThat(body).contains("\"type\":\"error\"");
        assertThat(body).contains("AI 诊断会话不存在");
    }

    @Test
    void emitsGenericErrorEventWithoutLeakingUnexpectedExceptionMessage() throws Exception {
        doAnswer(inv -> {
            throw new IllegalStateException("jdbc connection refused: internal-host:3307");
        }).when(aiService).askStream(any(AiAskRequest.class), eq(1L), eq(true), any(OutputStream.class));

        MvcResult result = callStream();
        String body = result.getResponse().getContentAsString(StandardCharsets.UTF_8);
        assertThat(body).contains("\"type\":\"error\"");
        assertThat(body).contains("AI 诊断服务处理异常，请稍后重试");
        assertThat(body).doesNotContain("internal-host");
    }
}
