package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.PageResult;
import com.cup.aiops.dto.AiFeedbackRequest;
import com.cup.aiops.entity.AiConversation;
import com.cup.aiops.entity.AiFeedback;
import com.cup.aiops.entity.AiMessage;
import com.cup.aiops.entity.LearningSample;
import com.cup.aiops.entity.ModelIteration;
import com.cup.aiops.entity.OpsCase;
import com.cup.aiops.entity.RiskFeedback;
import com.cup.aiops.mapper.AiConversationMapper;
import com.cup.aiops.mapper.AiFeedbackMapper;
import com.cup.aiops.mapper.AiMessageMapper;
import com.cup.aiops.mapper.LearningSampleMapper;
import com.cup.aiops.mapper.ModelIterationMapper;
import com.cup.aiops.mapper.OpsCaseMapper;
import com.cup.aiops.mapper.RiskFeedbackMapper;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Stream;

/**
 * 反馈驱动学习闭环（P1）：
 * 1) 采集 AI 回答反馈（采纳 / 纠正 / 无用）与风险处置误报反馈；
 * 2) 统一进入待训练样本池（SFT / 拒答 / 风险校准），管理员审核采纳/驳回；
 * 3) 离线导出 ShareGPT JSONL 与风险校准 JSONL，供本地 LoRA/补训脚本使用；
 * 4) 模型迭代版本台账：登记数据规模与评测指标，人工确认后发布/回滚，保留历史版本。
 * 注意：运行时不会在线修改模型参数；真正的权重切换由离线部署完成，本服务记录当前生效版本与审计轨迹。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class LearningService {

    public static final String SOURCE_AI = "ai_feedback";
    public static final String SOURCE_RISK = "risk_feedback";
    public static final String SOURCE_CASE = "ops_case";
    public static final String TYPE_SFT = "sft";
    public static final String TYPE_REFUSAL = "refusal";
    public static final String TYPE_RISK = "risk";
    public static final String TYPE_NEGATIVE = "negative";
    public static final String REFUSAL_ANSWER = "当前知识库没有可核实的依据，无法给出可靠处理结论。请补充设备手册、检修规程或咨询现场专业工程师后再操作。";

    private static final String SFT_SYSTEM_PROMPT = "你是工业设备运维领域的资深维修工程师，负责依据企业知识库给出可执行的诊断建议。必须遵守：\n"
            + "1. 只能依据提供的【设备信息】【运行参数】【知识片段】回答，不得编造不存在的型号、参数或结论；\n"
            + "2. 每个关键结论后用 [编号] 标注引用来源，例如 [1][2]；\n"
            + "3. 按“故障原因分析 / 排查步骤 / 维修建议 / 安全提示”四段输出，简洁、可执行；\n"
            + "4. 若检索资料不足以判断，明确说明并列出需要补充检查的项目；\n"
            + "5. 使用简体中文，不要输出与问题无关的客套话。";

    private static final Set<String> ACTIONS = Set.of("采纳", "纠正", "无用");
    private static final Set<String> SAMPLE_TYPES = Set.of(TYPE_SFT, TYPE_REFUSAL, TYPE_RISK, TYPE_NEGATIVE);
    private static final Set<String> EXPORT_TYPES = Set.of(TYPE_SFT, TYPE_REFUSAL, TYPE_RISK);

    private final AiFeedbackMapper aiFeedbackMapper;
    private final AiMessageMapper aiMessageMapper;
    private final AiConversationMapper aiConversationMapper;
    private final RiskFeedbackMapper riskFeedbackMapper;
    private final LearningSampleMapper sampleMapper;
    private final ModelIterationMapper iterationMapper;
    private final OpsCaseMapper opsCaseMapper;
    private final ObjectMapper objectMapper;

    @Value("${app.learning.export-dir:../ai-service/llm_finetune/data/feedback_export}")
    private String exportDir;

    // ==================== 反馈采集 ====================

    @Transactional
    public Map<String, Object> submitAiFeedback(Long messageId, AiFeedbackRequest req) {
        String action = req.getAction() == null ? "" : req.getAction().trim();
        if (!ACTIONS.contains(action)) {
            throw new BusinessException("反馈类型只能是：采纳 / 纠正 / 无用");
        }
        AiMessage msg = aiMessageMapper.selectById(messageId);
        if (msg == null || !"assistant".equals(msg.getRole())) {
            throw new BusinessException("AI 回答不存在，无法反馈");
        }
        AiConversation conv = aiConversationMapper.selectById(msg.getConversationId());
        if (conv == null) throw new BusinessException("会话不存在");
        AuthContext.LoginUser u = AuthContext.get();
        if (u == null || !conv.getUserId().equals(u.userId())) {
            throw new BusinessException(403, "只能对自己会话中的回答进行反馈");
        }
        String corrected = trimTo(req.getCorrectedAnswer(), 8000);
        String reasonCode = trimTo(req.getReasonCode(), 40);
        String note = trimTo(req.getNote(), 500);
        if ("纠正".equals(action) && !StringUtils.hasText(corrected)) {
            throw new BusinessException("选择「纠正」时请填写正确的处理结论或步骤");
        }
        if ("无用".equals(action) && !StringUtils.hasText(reasonCode)) reasonCode = "其他";
        if (!"无用".equals(action)) reasonCode = null;
        if (!"纠正".equals(action)) corrected = null;

        List<AiMessage> prev = aiMessageMapper.selectList(new LambdaQueryWrapper<AiMessage>()
                .eq(AiMessage::getConversationId, msg.getConversationId())
                .eq(AiMessage::getRole, "user").lt(AiMessage::getId, messageId)
                .orderByDesc(AiMessage::getId).last("LIMIT 1"));
        String question = prev.isEmpty() ? conv.getTitle() : prev.get(0).getContent();

        LocalDateTime now = LocalDateTime.now();
        AiFeedback fb = aiFeedbackMapper.selectOne(new LambdaQueryWrapper<AiFeedback>()
                .eq(AiFeedback::getMessageId, messageId).eq(AiFeedback::getUserId, u.userId()).last("LIMIT 1"));
        boolean isNew = fb == null;
        if (isNew) fb = new AiFeedback();
        fb.setMessageId(messageId);
        fb.setConversationId(msg.getConversationId());
        fb.setUserId(u.userId());
        fb.setUserName(u.realName());
        fb.setAction(action);
        fb.setReasonCode(reasonCode);
        fb.setCorrectedAnswer(corrected);
        fb.setNote(note);
        fb.setQuestion(question);
        fb.setAnswer(msg.getContent());
        fb.setUpdatedAt(now);
        if (isNew) {
            fb.setCreatedAt(now);
            aiFeedbackMapper.insert(fb);
        } else {
            aiFeedbackMapper.updateById(fb);
        }

        // 同一条回答的反馈更新后，旧样本作废并重新进入待审核池
        sampleMapper.delete(new LambdaQueryWrapper<LearningSample>()
                .eq(LearningSample::getSourceType, SOURCE_AI).eq(LearningSample::getSourceId, fb.getId()));
        LearningSample sample = buildAiSample(fb, msg.getContent());
        sampleMapper.insert(sample);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("feedback", fb);
        out.put("sample", sample);
        out.put("message", "反馈已记录，样本已进入待审核池");
        return out;
    }

    public List<AiFeedback> feedbacks(int limit) {
        int lim = Math.max(1, Math.min(limit, 100));
        return aiFeedbackMapper.selectList(new LambdaQueryWrapper<AiFeedback>()
                .orderByDesc(AiFeedback::getCreatedAt).orderByDesc(AiFeedback::getId).last("LIMIT " + lim));
    }

    /** 风险处置反馈写入后调用：同步生成一条风险校准样本（容错，不影响风险主流程） */
    public void recordRiskFeedback(RiskFeedback fb) {
        if (fb == null) return;
        try {
            syncRiskFeedback(fb);
        } catch (Exception e) {
            log.warn("风险反馈同步到样本池失败（不影响风险处置）：{}", e.getMessage());
        }
    }

    /** 经验案例发布后调用：生成一条 SFT 样本并自动采纳 */
    public void syncFromPublishedCase(OpsCase c) {
        if (c == null) return;
        try {
            syncCaseSample(c);
        } catch (Exception e) {
            log.warn("经验案例同步到样本池失败（不影响发布）：{}", e.getMessage());
        }
    }

    /** 幂等同步：历史风险反馈 / AI 反馈 / 已发布经验案例都补齐进样本池 */
    public Map<String, Object> syncAll() {
        int risk = 0, ai = 0, cases = 0;
        for (RiskFeedback fb : riskFeedbackMapper.selectList(null)) {
            try {
                if (syncRiskFeedback(fb)) risk++;
            } catch (Exception e) {
                log.warn("同步风险反馈样本失败 id={}：{}", fb.getId(), e.getMessage());
            }
        }
        for (AiFeedback fb : aiFeedbackMapper.selectList(null)) {
            try {
                if (syncAiFeedback(fb)) ai++;
            } catch (Exception e) {
                log.warn("同步 AI 反馈样本失败 id={}：{}", fb.getId(), e.getMessage());
            }
        }
        for (OpsCase c : opsCaseMapper.selectList(new LambdaQueryWrapper<OpsCase>().eq(OpsCase::getStatus, "已发布"))) {
            try {
                if (syncCaseSample(c)) cases++;
            } catch (Exception e) {
                log.warn("同步经验案例样本失败 id={}：{}", c.getId(), e.getMessage());
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("riskAdded", risk);
        out.put("aiAdded", ai);
        out.put("caseAdded", cases);
        return out;
    }

    private LearningSample findSample(String sourceType, Long sourceId, String sampleType) {
        return sampleMapper.selectOne(new LambdaQueryWrapper<LearningSample>()
                .eq(LearningSample::getSourceType, sourceType).eq(LearningSample::getSourceId, sourceId)
                .eq(LearningSample::getSampleType, sampleType).last("LIMIT 1"));
    }

    private boolean syncRiskFeedback(RiskFeedback fb) {
        if (findSample(SOURCE_RISK, fb.getId(), TYPE_RISK) != null) return false;
        boolean fp = fb.getFalsePositive() != null && fb.getFalsePositive() == 1;
        LearningSample s = new LearningSample();
        s.setSourceType(SOURCE_RISK);
        s.setSourceId(fb.getId());
        s.setSampleType(TYPE_RISK);
        s.setQuestion("设备「" + safe(fb.getDeviceName(), "未知设备") + "」风险提醒" + (fb.getRiskNo() == null ? "" : " " + fb.getRiskNo())
                + "（等级：" + safe(fb.getRiskLevel(), "-") + "，评分：" + (fb.getRiskScore() == null ? "-" : fb.getRiskScore())
                + "）是否属于误报？");
        s.setAnswer(fp ? "误报：风险提醒与设备实际状态不符，建议降低该类因子权重或放宽阈值。"
                : "非误报：风险真实存在，应按处置建议安排现场检查并闭环。");
        s.setLabel(fp ? "false_positive" : "confirmed_risk");
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put("alertId", fb.getAlertId());
        meta.put("riskNo", fb.getRiskNo());
        meta.put("deviceId", fb.getDeviceId());
        meta.put("deviceName", fb.getDeviceName());
        meta.put("riskLevel", fb.getRiskLevel());
        meta.put("riskScore", fb.getRiskScore());
        meta.put("action", fb.getAction());
        meta.put("falsePositive", fb.getFalsePositive());
        meta.put("reason", fb.getReason());
        s.setMetaJson(toJson(meta));
        s.setStatus("待审核");
        LocalDateTime now = LocalDateTime.now();
        s.setCreatedAt(now);
        s.setUpdatedAt(now);
        sampleMapper.insert(s);
        return true;
    }

    private boolean syncAiFeedback(AiFeedback fb) {
        if (sampleMapper.selectCount(new LambdaQueryWrapper<LearningSample>()
                .eq(LearningSample::getSourceType, SOURCE_AI).eq(LearningSample::getSourceId, fb.getId())) > 0) return false;
        sampleMapper.insert(buildAiSample(fb, fb.getAnswer()));
        return true;
    }

    private boolean syncCaseSample(OpsCase c) {
        String answer = OpsCaseService.buildKnowledgeContent(c);
        String question = "设备「" + safe(c.getDeviceName(), "未知设备") + "」出现「" + safe(c.getTitle(), "故障")
                + "」" + (StringUtils.hasText(c.getFaultType()) ? "（" + c.getFaultType() + "）" : "")
                + "，应如何排查、维修并预防再次发生？";
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put("caseNo", c.getCaseNo());
        meta.put("orderNo", c.getOrderNo());
        meta.put("deviceId", c.getDeviceId());
        meta.put("deviceName", c.getDeviceName());
        meta.put("faultType", c.getFaultType());
        meta.put("kbDocId", c.getKbDocId());
        String metaJson = toJson(meta);
        LearningSample existing = findSample(SOURCE_CASE, c.getId(), TYPE_SFT);
        LocalDateTime now = LocalDateTime.now();
        if (existing != null) {
            boolean changed = !eq(question, existing.getQuestion()) || !eq(answer, existing.getAnswer()) || !eq(metaJson, existing.getMetaJson());
            if (!changed) return false;
            existing.setQuestion(question);
            existing.setAnswer(answer);
            existing.setMetaJson(metaJson);
            existing.setUpdatedAt(now);
            sampleMapper.updateById(existing);
            return true;
        }
        LearningSample s = new LearningSample();
        s.setSourceType(SOURCE_CASE);
        s.setSourceId(c.getId());
        s.setSampleType(TYPE_SFT);
        s.setQuestion(question);
        s.setAnswer(answer);
        s.setLabel("published_case");
        s.setMetaJson(metaJson);
        s.setStatus("已采纳");
        s.setReviewNote("来源于已发布经验案例，自动采纳");
        s.setReviewerName("系统");
        s.setReviewedAt(now);
        s.setCreatedAt(now);
        s.setUpdatedAt(now);
        sampleMapper.insert(s);
        return true;
    }

    private LearningSample buildAiSample(AiFeedback fb, String originalAnswer) {
        LearningSample s = new LearningSample();
        s.setSourceType(SOURCE_AI);
        s.setSourceId(fb.getId());
        s.setQuestion(fb.getQuestion());
        s.setStatus("待审核");
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put("messageId", fb.getMessageId());
        meta.put("conversationId", fb.getConversationId());
        meta.put("action", fb.getAction());
        meta.put("reasonCode", fb.getReasonCode());
        meta.put("note", fb.getNote());
        meta.put("originalAnswer", originalAnswer);
        if ("采纳".equals(fb.getAction())) {
            s.setSampleType(TYPE_SFT);
            s.setAnswer(originalAnswer);
            s.setLabel("采纳");
        } else if ("纠正".equals(fb.getAction())) {
            s.setSampleType(TYPE_SFT);
            s.setAnswer(fb.getCorrectedAnswer());
            s.setLabel("纠正");
        } else if ("知识库无依据".equals(fb.getReasonCode()) || "超出范围".equals(fb.getReasonCode())) {
            s.setSampleType(TYPE_REFUSAL);
            s.setAnswer(REFUSAL_ANSWER);
            s.setLabel("拒答");
        } else {
            s.setSampleType(TYPE_NEGATIVE);
            s.setAnswer(originalAnswer);
            s.setLabel("待改进");
        }
        s.setMetaJson(toJson(meta));
        LocalDateTime now = LocalDateTime.now();
        s.setCreatedAt(now);
        s.setUpdatedAt(now);
        return s;
    }

    // ==================== 样本池审核 ====================

    public PageResult<LearningSample> samples(String sampleType, String status, String keyword, long page, long size) {
        LambdaQueryWrapper<LearningSample> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(sampleType)) qw.eq(LearningSample::getSampleType, sampleType);
        if (StringUtils.hasText(status)) qw.eq(LearningSample::getStatus, status);
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(LearningSample::getQuestion, keyword).or()
                    .like(LearningSample::getAnswer, keyword).or().like(LearningSample::getSourceType, keyword));
        }
        qw.orderByDesc(LearningSample::getId);
        Page<LearningSample> p = sampleMapper.selectPage(new Page<>(page, size), qw);
        return PageResult.of(p.getRecords(), p.getTotal(), page, size);
    }

    @Transactional
    public LearningSample updateSample(Long id, Map<String, Object> body) {
        LearningSample s = sampleMapper.selectById(id);
        if (s == null) throw new BusinessException("样本不存在");
        if (body.containsKey("sampleType")) {
            String t = trimTo(str(body.get("sampleType")), 20);
            if (!SAMPLE_TYPES.contains(t)) throw new BusinessException("样本类型只能是 sft / refusal / risk / negative");
            s.setSampleType(t);
        }
        if (body.containsKey("question")) {
            String q = trimTo(str(body.get("question")), 4000);
            if (!StringUtils.hasText(q)) throw new BusinessException("样本问题不能为空");
            s.setQuestion(q);
        }
        if (body.containsKey("answer")) s.setAnswer(trimTo(str(body.get("answer")), 12000));
        if (body.containsKey("label")) s.setLabel(trimTo(str(body.get("label")), 40));
        if (body.containsKey("metaJson")) s.setMetaJson(trimTo(str(body.get("metaJson")), 4000));
        s.setStatus("待审核");
        s.setReviewNote("样本已修改，重新进入待审核");
        s.setReviewedBy(null);
        s.setReviewerName(null);
        s.setReviewedAt(null);
        s.setExportedAt(null);
        s.setExportBatch(null);
        s.setUpdatedAt(LocalDateTime.now());
        sampleMapper.updateById(s);
        return s;
    }

    @Transactional
    public LearningSample approveSample(Long id, String note) {
        LearningSample s = sampleMapper.selectById(id);
        if (s == null) throw new BusinessException("样本不存在");
        if (!EXPORT_TYPES.contains(s.getSampleType())) {
            throw new BusinessException("待改进样本需先将类型改为 sft / refusal / risk 并补全内容后再采纳");
        }
        if (!StringUtils.hasText(s.getQuestion()) || !StringUtils.hasText(s.getAnswer())) {
            throw new BusinessException("样本问题和答案不能为空");
        }
        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        s.setStatus("已采纳");
        s.setReviewNote(StringUtils.hasText(note) ? note.trim() : "审核通过，可导出为训练样本");
        s.setReviewedBy(u == null ? null : u.userId());
        s.setReviewerName(u == null ? "系统" : u.realName());
        s.setReviewedAt(now);
        s.setUpdatedAt(now);
        sampleMapper.updateById(s);
        return s;
    }

    @Transactional
    public LearningSample rejectSample(Long id, String note) {
        LearningSample s = sampleMapper.selectById(id);
        if (s == null) throw new BusinessException("样本不存在");
        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        s.setStatus("已驳回");
        s.setReviewNote(StringUtils.hasText(note) ? note.trim() : "不符合训练样本要求");
        s.setReviewedBy(u == null ? null : u.userId());
        s.setReviewerName(u == null ? "系统" : u.realName());
        s.setReviewedAt(now);
        s.setUpdatedAt(now);
        sampleMapper.updateById(s);
        return s;
    }

    // ==================== 离线导出 ====================

    @SuppressWarnings("unchecked")
    public Map<String, Object> exportSamples(Map<String, Object> body) {
        syncAll();
        Set<String> types = new LinkedHashSet<>();
        if (body != null && body.get("sampleTypes") instanceof List<?> list && !list.isEmpty()) {
            for (Object o : list) {
                String t = String.valueOf(o).trim();
                if (!EXPORT_TYPES.contains(t)) throw new BusinessException("仅支持导出 sft / refusal / risk 三类样本");
                types.add(t);
            }
        } else {
            types.addAll(List.of(TYPE_SFT, TYPE_REFUSAL, TYPE_RISK));
        }
        List<LearningSample> all = sampleMapper.selectList(new LambdaQueryWrapper<LearningSample>()
                .eq(LearningSample::getStatus, "已采纳").in(LearningSample::getSampleType, types)
                .orderByAsc(LearningSample::getSampleType).orderByAsc(LearningSample::getId));
        if (all.isEmpty()) {
            throw new BusinessException("没有已采纳的可导出样本，请先在样本池审核采纳");
        }
        LocalDateTime now = LocalDateTime.now();
        String batchId = "EXP" + now.format(DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss_SSS"));
        Path dir = Paths.get(exportDir).toAbsolutePath().normalize();
        try {
            Files.createDirectories(dir);
        } catch (IOException e) {
            throw new BusinessException("无法创建导出目录：" + e.getMessage());
        }
        Map<String, List<LearningSample>> grouped = new LinkedHashMap<>();
        for (LearningSample s : all) grouped.computeIfAbsent(s.getSampleType(), k -> new ArrayList<>()).add(s);

        List<Map<String, Object>> files = new ArrayList<>();
        Map<String, Integer> counts = new LinkedHashMap<>();
        int total = 0;
        for (String type : List.of(TYPE_SFT, TYPE_REFUSAL, TYPE_RISK)) {
            List<LearningSample> rows = grouped.get(type);
            if (rows == null || rows.isEmpty()) continue;
            String fileName = type + "_" + batchId + ".jsonl";
            Path file = dir.resolve(fileName);
            List<String> lines = new ArrayList<>();
            for (LearningSample s : rows) {
                try {
                    lines.add(objectMapper.writeValueAsString(buildExportRecord(type, s, batchId)));
                } catch (Exception e) {
                    throw new BusinessException("导出样本序列化失败：" + e.getMessage());
                }
                s.setExportedAt(now);
                s.setExportBatch(batchId);
                s.setUpdatedAt(now);
                sampleMapper.updateById(s);
            }
            try {
                Files.write(file, lines, StandardCharsets.UTF_8);
            } catch (IOException e) {
                throw new BusinessException("写入导出文件失败：" + e.getMessage());
            }
            Map<String, Object> fm = new LinkedHashMap<>();
            fm.put("type", type);
            fm.put("fileName", fileName);
            fm.put("path", file.toString());
            fm.put("count", rows.size());
            files.add(fm);
            counts.put(type, rows.size());
            total += rows.size();
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("batchId", batchId);
        out.put("dir", dir.toString());
        out.put("total", total);
        out.put("counts", counts);
        out.put("files", files);
        out.put("exportedAt", now.format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")));
        out.put("message", "已生成离线训练导出文件，可交由 llm_finetune 脚本合并再训练");
        return out;
    }

    private Map<String, Object> buildExportRecord(String type, LearningSample s, String batchId) {
        Map<String, Object> rec = new LinkedHashMap<>();
        if (TYPE_RISK.equals(type)) {
            rec.put("sampleId", s.getId());
            rec.put("question", s.getQuestion());
            rec.put("answer", s.getAnswer());
            rec.put("label", s.getLabel());
            rec.put("batch", batchId);
            try {
                rec.put("meta", s.getMetaJson() == null ? Map.of() : objectMapper.readValue(s.getMetaJson(), new TypeReference<Map<String, Object>>() {}));
            } catch (Exception e) {
                rec.put("meta", Map.of());
            }
            return rec;
        }
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put("sourceType", s.getSourceType());
        meta.put("sourceId", String.valueOf(s.getSourceId()));
        meta.put("sampleId", s.getId());
        meta.put("label", s.getLabel());
        meta.put("batch", batchId);
        meta.put("question", s.getQuestion());
        rec.put("system", SFT_SYSTEM_PROMPT);
        rec.put("conversations", List.of(
                Map.of("from", "human", "value", s.getQuestion()),
                Map.of("from", "gpt", "value", s.getAnswer())
        ));
        rec.put("meta", meta);
        return rec;
    }

    public List<Map<String, Object>> exports() {
        Path dir = Paths.get(exportDir).toAbsolutePath().normalize();
        if (!Files.isDirectory(dir)) return List.of();
        List<Map<String, Object>> out = new ArrayList<>();
        DateTimeFormatter fmt = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
        try (Stream<Path> stream = Files.list(dir)) {
            stream.filter(Files::isRegularFile)
                    .sorted(Comparator.comparing((Path p) -> p.getFileName().toString()).reversed())
                    .limit(30)
                    .forEach(p -> {
                        try {
                            Map<String, Object> m = new LinkedHashMap<>();
                            m.put("fileName", p.getFileName().toString());
                            m.put("size", Files.size(p));
                            m.put("modifiedAt", Files.getLastModifiedTime(p).toInstant().atZone(java.time.ZoneId.systemDefault()).toLocalDateTime().format(fmt));
                            m.put("downloadUrl", "/api/learning/exports/" + p.getFileName());
                            out.add(m);
                        } catch (Exception ignored) {
                        }
                    });
        } catch (IOException e) {
            log.warn("列出导出文件失败：{}", e.getMessage());
        }
        return out;
    }

    public Path resolveExport(String fileName) {
        if (!StringUtils.hasText(fileName) || fileName.contains("..") || fileName.contains("/") || fileName.contains("\\")) {
            throw new BusinessException("非法文件名");
        }
        Path dir = Paths.get(exportDir).toAbsolutePath().normalize();
        Path p = dir.resolve(fileName).normalize();
        if (!p.startsWith(dir) || !Files.isRegularFile(p)) throw new BusinessException("导出文件不存在");
        return p;
    }

    // ==================== 模型迭代版本台账 ====================

    public List<ModelIteration> iterations() {
        return iterationMapper.selectList(new LambdaQueryWrapper<ModelIteration>().orderByDesc(ModelIteration::getId));
    }

    private ModelIteration activeIteration() {
        List<ModelIteration> list = iterationMapper.selectList(new LambdaQueryWrapper<ModelIteration>()
                .eq(ModelIteration::getIsActive, 1).orderByDesc(ModelIteration::getId).last("LIMIT 1"));
        return list.isEmpty() ? null : list.get(0);
    }

    @Transactional
    public ModelIteration createIteration(Map<String, Object> body) {
        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        String version = trimTo(str(body.get("version")), 60);
        if (!StringUtils.hasText(version)) {
            String base = "v" + now.format(DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss"));
            version = base;
            int seq = 2;
            while (iterationMapper.selectCount(new LambdaQueryWrapper<ModelIteration>().eq(ModelIteration::getVersion, version)) > 0) {
                version = base + "-" + seq++;
            }
        } else if (iterationMapper.selectCount(new LambdaQueryWrapper<ModelIteration>().eq(ModelIteration::getVersion, version)) > 0) {
            throw new BusinessException("版本号已存在：" + version);
        }
        ModelIteration it = new ModelIteration();
        it.setVersion(version);
        String name = trimTo(str(body.get("name")), 120);
        it.setName(StringUtils.hasText(name) ? name : "本地模型迭代 " + version);
        String modelType = trimTo(str(body.get("modelType")), 20);
        it.setModelType(StringUtils.hasText(modelType) ? modelType : "LLM");
        it.setBaseModel(trimTo(str(body.get("baseModel")), 120));
        it.setModelPath(trimTo(str(body.get("modelPath")), 255));
        it.setSampleCount(parseInt(body.get("sampleCount"), "样本数量", 0));
        String metrics = trimTo(str(body.get("metricsJson")), 8000);
        if (StringUtils.hasText(metrics)) validateMetricsJson(metrics);
        it.setMetricsJson(StringUtils.hasText(metrics) ? metrics : "{}");
        it.setNotes(trimTo(str(body.get("notes")), 4000));
        it.setStatus("草稿");
        it.setIsActive(0);
        it.setCreatedBy(u == null ? null : u.userId());
        it.setCreatorName(u == null ? "系统" : u.realName());
        it.setCreatedAt(now);
        it.setUpdatedAt(now);
        iterationMapper.insert(it);
        return it;
    }

    @Transactional
    public ModelIteration updateIteration(Long id, Map<String, Object> body) {
        ModelIteration it = iterationMapper.selectById(id);
        if (it == null) throw new BusinessException("模型迭代版本不存在");
        if (it.getIsActive() != null && it.getIsActive() == 1) throw new BusinessException("当前生效版本不可编辑，请登记新版本");
        if ("已停用".equals(it.getStatus())) throw new BusinessException("历史版本不可编辑，请登记新版本");
        if (body.containsKey("name")) {
            String name = trimTo(str(body.get("name")), 120);
            if (StringUtils.hasText(name)) it.setName(name);
        }
        if (body.containsKey("modelType")) {
            String t = trimTo(str(body.get("modelType")), 20);
            if (StringUtils.hasText(t)) it.setModelType(t);
        }
        if (body.containsKey("baseModel")) it.setBaseModel(trimTo(str(body.get("baseModel")), 120));
        if (body.containsKey("modelPath")) it.setModelPath(trimTo(str(body.get("modelPath")), 255));
        if (body.containsKey("sampleCount")) it.setSampleCount(parseInt(body.get("sampleCount"), "样本数量", 0));
        if (body.containsKey("metricsJson")) {
            String metrics = trimTo(str(body.get("metricsJson")), 8000);
            if (!StringUtils.hasText(metrics)) metrics = "{}";
            validateMetricsJson(metrics);
            it.setMetricsJson(metrics);
        }
        if (body.containsKey("notes")) it.setNotes(trimTo(str(body.get("notes")), 4000));
        if (body.containsKey("status")) {
            String st = trimTo(str(body.get("status")), 20);
            if (!List.of("草稿", "评测中", "待发布").contains(st)) {
                throw new BusinessException("草稿版本状态只能是：草稿 / 评测中 / 待发布（发布与回滚请使用专用操作）");
            }
            if ("待发布".equals(st)) {
                if (it.getSampleCount() == null || it.getSampleCount() <= 0) throw new BusinessException("标记待发布前请填写本次训练使用的样本数量");
                if (!hasMetrics(it.getMetricsJson())) throw new BusinessException("标记待发布前请填写非空的评测指标 JSON");
            }
            it.setStatus(st);
        }
        it.setUpdatedAt(LocalDateTime.now());
        iterationMapper.updateById(it);
        return it;
    }

    @Transactional
    public ModelIteration publishIteration(Long id, String note) {
        ModelIteration it = iterationMapper.selectById(id);
        if (it == null) throw new BusinessException("模型迭代版本不存在");
        if (it.getIsActive() != null && it.getIsActive() == 1) throw new BusinessException("该版本已处于当前生效状态");
        if (!"待发布".equals(it.getStatus())) throw new BusinessException("只有「待发布」版本可以发布，请先填写评测指标并标记待发布");
        if (!hasMetrics(it.getMetricsJson())) throw new BusinessException("评测指标为空，不能发布");
        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        deactivateCurrentActive(now);
        it.setStatus("已发布");
        it.setIsActive(1);
        it.setPublishedAt(it.getPublishedAt() == null ? now : it.getPublishedAt());
        it.setActivatedAt(now);
        it.setDeactivatedAt(null);
        it.setPublishNote(StringUtils.hasText(note) ? note.trim() : "评测通过，人工确认发布");
        it.setPublishedBy(u == null ? null : u.userId());
        it.setPublisherName(u == null ? "系统" : u.realName());
        it.setUpdatedAt(now);
        iterationMapper.updateById(it);
        return it;
    }

    @Transactional
    public ModelIteration rollbackIteration(Long id, String note) {
        ModelIteration target = iterationMapper.selectById(id);
        if (target == null) throw new BusinessException("模型迭代版本不存在");
        if (target.getIsActive() != null && target.getIsActive() == 1) throw new BusinessException("该版本已是当前生效版本，无需回滚");
        if (target.getPublishedAt() == null) throw new BusinessException("只能回滚到曾经发布过的历史版本");
        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        deactivateCurrentActive(now);
        target.setStatus("已发布");
        target.setIsActive(1);
        target.setActivatedAt(now);
        target.setDeactivatedAt(null);
        target.setPublishNote(StringUtils.hasText(note) ? note.trim() : "人工回滚至该历史版本");
        target.setReviewedBy(u == null ? null : u.userId());
        target.setReviewerName(u == null ? "系统" : u.realName());
        target.setReviewedAt(now);
        target.setUpdatedAt(now);
        iterationMapper.updateById(target);
        return target;
    }

    private void deactivateCurrentActive(LocalDateTime now) {
        List<ModelIteration> actives = iterationMapper.selectList(new LambdaQueryWrapper<ModelIteration>().eq(ModelIteration::getIsActive, 1));
        for (ModelIteration a : actives) {
            a.setIsActive(0);
            a.setStatus("已停用");
            a.setDeactivatedAt(now);
            a.setUpdatedAt(now);
            iterationMapper.updateById(a);
        }
    }

    // ==================== 统计总览 ====================

    public Map<String, Object> overview() {
        try { syncAll(); } catch (Exception e) { log.warn("样本池自动同步失败：{}", e.getMessage()); }
        List<AiFeedback> fbs = aiFeedbackMapper.selectList(null);
        int adopted = 0, corrected = 0, useless = 0;
        for (AiFeedback f : fbs) {
            if ("采纳".equals(f.getAction())) adopted++;
            else if ("纠正".equals(f.getAction())) corrected++;
            else if ("无用".equals(f.getAction())) useless++;
        }
        Map<String, Object> fbStats = new LinkedHashMap<>();
        fbStats.put("total", fbs.size());
        fbStats.put("adopted", adopted);
        fbStats.put("corrected", corrected);
        fbStats.put("useless", useless);
        fbStats.put("usefulRate", fbs.isEmpty() ? 0.0 : Math.round((adopted + corrected) * 1000.0 / fbs.size()) / 10.0);

        List<LearningSample> samples = sampleMapper.selectList(null);
        int pending = 0, approved = 0, rejected = 0, exported = 0;
        Map<String, Integer> byType = new LinkedHashMap<>();
        for (String t : List.of(TYPE_SFT, TYPE_REFUSAL, TYPE_RISK, TYPE_NEGATIVE)) byType.put(t, 0);
        for (LearningSample s : samples) {
            if ("待审核".equals(s.getStatus())) pending++;
            else if ("已采纳".equals(s.getStatus())) approved++;
            else if ("已驳回".equals(s.getStatus())) rejected++;
            if (s.getExportedAt() != null) exported++;
            byType.merge(s.getSampleType(), 1, Integer::sum);
        }
        Map<String, Object> sampleStats = new LinkedHashMap<>();
        sampleStats.put("total", samples.size());
        sampleStats.put("pending", pending);
        sampleStats.put("approved", approved);
        sampleStats.put("rejected", rejected);
        sampleStats.put("exported", exported);
        sampleStats.put("byType", byType);

        List<RiskFeedback> rfs = riskFeedbackMapper.selectList(null);
        long fpCount = rfs.stream().filter(r -> r.getFalsePositive() != null && r.getFalsePositive() == 1).count();
        Map<String, Object> riskStats = new LinkedHashMap<>();
        riskStats.put("total", rfs.size());
        riskStats.put("falsePositive", fpCount);
        riskStats.put("falsePositiveRate", rfs.isEmpty() ? 0.0 : Math.round(fpCount * 1000.0 / rfs.size()) / 10.0);

        List<OpsCase> cases = opsCaseMapper.selectList(null);
        Map<String, Integer> caseByStatus = new LinkedHashMap<>();
        for (String st : List.of("待完善", "待审核", "已发布", "已退回")) caseByStatus.put(st, 0);
        for (OpsCase c : cases) caseByStatus.merge(c.getStatus(), 1, Integer::sum);
        Map<String, Object> caseStats = new LinkedHashMap<>();
        caseStats.put("total", cases.size());
        caseStats.put("byStatus", caseByStatus);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("aiFeedback", fbStats);
        out.put("samples", sampleStats);
        out.put("riskFeedback", riskStats);
        out.put("opsCases", caseStats);
        out.put("activeIteration", activeIteration());
        return out;
    }

    // ==================== 工具方法 ====================

    private void validateMetricsJson(String raw) {
        try {
            JsonNode node = objectMapper.readTree(raw);
            if (node == null || !node.isObject()) throw new BusinessException("评测指标需为 JSON 对象，例如 {\"accuracy\":0.86}");
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            throw new BusinessException("评测指标 JSON 格式不正确：" + e.getMessage());
        }
    }

    private boolean hasMetrics(String raw) {
        if (!StringUtils.hasText(raw)) return false;
        try {
            JsonNode node = objectMapper.readTree(raw);
            return node != null && node.isObject() && node.size() > 0;
        } catch (Exception e) {
            return false;
        }
    }

    private int parseInt(Object val, String label, int def) {
        if (val == null || String.valueOf(val).isBlank()) return def;
        try {
            int n = Integer.parseInt(String.valueOf(val).trim());
            if (n < 0) throw new NumberFormatException();
            return n;
        } catch (Exception e) {
            throw new BusinessException(label + "必须是非负整数");
        }
    }

    private String toJson(Object obj) {
        try {
            return objectMapper.writeValueAsString(obj);
        } catch (Exception e) {
            return "{}";
        }
    }

    private static String str(Object v) {
        return v == null ? null : String.valueOf(v);
    }

    private static String trimTo(String s, int max) {
        if (s == null) return null;
        String t = s.trim();
        return t.length() > max ? t.substring(0, max) : t;
    }

    private static String safe(String s, String def) {
        return StringUtils.hasText(s) ? s : def;
    }

    private static boolean eq(String a, String b) {
        return a == null ? b == null : a.equals(b);
    }
}
