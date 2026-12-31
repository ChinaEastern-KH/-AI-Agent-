package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.PageResult;
import com.cup.aiops.common.TenantContext;
import com.cup.aiops.entity.AiConversation;
import com.cup.aiops.entity.AiMessage;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.KnowledgeDoc;
import com.cup.aiops.entity.OpsCase;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.entity.WorkOrderPart;
import com.cup.aiops.mapper.AiConversationMapper;
import com.cup.aiops.mapper.AiMessageMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.KnowledgeDocMapper;
import com.cup.aiops.mapper.OpsCaseMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import com.cup.aiops.mapper.WorkOrderPartMapper;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

/**
 * 运维经验案例卡（P0）：
 * 工单验收归档时自动生成结构化复盘草稿（故障现象 / AI 诊断快照 / 维修过程 / 备件工时 / 满意度 / 可复用建议），
 * 工程师补充实际根因与步骤 -> 提交审核 -> 管理员/调度员审核发布到知识库（自动切片向量化）与知识图谱，
 * 发布后的案例自动进入学习样本池，后续 AI 检索可直接引用。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class OpsCaseService {

    private static final Pattern ROOT_CAUSE_PATTERN = Pattern.compile("(?:根本原因|故障原因|原因)[:：]\\s*([^\\n。；;]+)");
    private static final List<String> EDITABLE_STATUSES = List.of("待完善", "已退回");

    private final OpsCaseMapper opsCaseMapper;
    private final WorkOrderMapper workOrderMapper;
    private final DeviceMapper deviceMapper;
    private final WorkOrderPartMapper partUsageMapper;
    private final AiConversationMapper conversationMapper;
    private final AiMessageMapper messageMapper;
    private final KnowledgeService knowledgeService;
    private final KnowledgeDocMapper knowledgeDocMapper;
    private final AiGateway aiGateway;
    private final LearningService learningService;
    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;

    public PageResult<OpsCase> page(String status, String keyword, Long deviceId, long page, long size) {
        LambdaQueryWrapper<OpsCase> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(status)) qw.eq(OpsCase::getStatus, status);
        if (deviceId != null) qw.eq(OpsCase::getDeviceId, deviceId);
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(OpsCase::getCaseNo, keyword).or()
                    .like(OpsCase::getTitle, keyword).or()
                    .like(OpsCase::getDeviceName, keyword).or()
                    .like(OpsCase::getFaultType, keyword).or()
                    .like(OpsCase::getOrderNo, keyword));
        }
        qw.orderByDesc(OpsCase::getUpdatedAt).orderByDesc(OpsCase::getId);
        Page<OpsCase> p = opsCaseMapper.selectPage(new Page<>(page, size), qw);
        return PageResult.of(p.getRecords(), p.getTotal(), page, size);
    }

    public Map<String, Object> stats() {
        List<OpsCase> all = opsCaseMapper.selectList(null);
        Map<String, Integer> byStatus = new LinkedHashMap<>();
        for (String st : List.of("待完善", "待审核", "已发布", "已退回")) byStatus.put(st, 0);
        for (OpsCase c : all) byStatus.merge(c.getStatus(), 1, Integer::sum);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("total", all.size());
        out.put("byStatus", byStatus);
        return out;
    }

    public OpsCase byOrder(Long orderId) {
        return opsCaseMapper.selectOne(new LambdaQueryWrapper<OpsCase>()
                .eq(OpsCase::getOrderId, orderId).last("LIMIT 1"));
    }

    public OpsCase detail(Long id) {
        OpsCase c = opsCaseMapper.selectById(id);
        if (c == null) throw new BusinessException(404, "运维经验案例不存在");
        return c;
    }

    /** 手动为已归档工单生成经验卡（幂等：已存在直接返回） */
    @Transactional
    public OpsCase generateFromOrder(Long orderId) {
        WorkOrder order = workOrderMapper.selectById(orderId);
        if (order == null) throw new BusinessException("工单不存在");
        if (!"已归档".equals(order.getStatus())) {
            throw new BusinessException("只有已归档工单可以生成运维经验卡，当前状态：" + order.getStatus());
        }
        OpsCase exists = byOrder(orderId);
        if (exists != null) return exists;
        return buildAndInsert(order);
    }

    /** 工单归档事务内调用：自动生成经验卡草稿；失败不影响归档主流程 */
    public void generateFromArchivedOrder(WorkOrder order) {
        if (order == null) return;
        try {
            if (byOrder(order.getId()) != null) return;
            buildAndInsert(order);
        } catch (Exception e) {
            log.warn("工单 {} 归档自动生成经验卡失败（不影响归档）：{}", order.getOrderNo(), e.getMessage());
        }
    }

    /** 满意度评价后同步到经验卡（如有） */
    public void syncSatisfaction(WorkOrder order) {
        if (order == null) return;
        try {
            OpsCase c = byOrder(order.getId());
            if (c == null) return;
            c.setSatisfactionScore(order.getSatisfactionScore());
            c.setSatisfactionComment(order.getSatisfactionComment());
            c.setUpdatedAt(LocalDateTime.now());
            opsCaseMapper.updateById(c);
        } catch (Exception e) {
            log.warn("同步满意度到经验卡失败：{}", e.getMessage());
        }
    }

    private OpsCase buildAndInsert(WorkOrder order) {
        Device device = deviceMapper.selectById(order.getDeviceId());
        List<WorkOrderPart> parts = partUsageMapper.selectList(new LambdaQueryWrapper<WorkOrderPart>()
                .eq(WorkOrderPart::getOrderId, order.getId()).orderByAsc(WorkOrderPart::getId));
        String partsUsed = parts.isEmpty() ? null : parts.stream()
                .map(p -> (p.getPartName() == null ? "备件" : p.getPartName()) + " × " + (p.getQuantity() == null ? 1 : p.getQuantity()))
                .collect(Collectors.joining("、"));
        if (partsUsed != null && partsUsed.length() > 800) partsUsed = partsUsed.substring(0, 800);

        LocalDateTime now = LocalDateTime.now();
        OpsCase c = new OpsCase();
        c.setCaseNo("OC-" + order.getOrderNo());
        c.setOrderId(order.getId());
        c.setOrderNo(order.getOrderNo());
        c.setTitle(order.getTitle());
        c.setDeviceId(order.getDeviceId());
        if (device != null) {
            c.setDeviceName(device.getName());
            c.setDeviceNo(device.getDeviceNo());
            c.setDeviceLocation(device.getLocation());
        }
        c.setFaultType(order.getFaultType());
        c.setStatus("待完善");
        c.setSymptom(StringUtils.hasText(order.getDescription()) ? order.getDescription() : order.getTitle());
        c.setAiConclusion(findAiConclusion(order.getId()));
        c.setRootCause(extractRootCause(order.getRepairResult()));
        c.setRepairSteps(order.getRepairResult());
        c.setPartsUsed(partsUsed);
        c.setRepairHours(order.getRepairHours());
        c.setDowntimeHours(calcDowntime(order));
        c.setSatisfactionScore(order.getSatisfactionScore());
        c.setSatisfactionComment(order.getSatisfactionComment());
        c.setReusableAdvice(buildDefaultAdvice(order, partsUsed));
        AuthContext.LoginUser u = AuthContext.get();
        c.setCreatedBy(u == null ? null : u.userId());
        c.setCreatorName(u == null ? "系统" : u.realName());
        c.setCreatedAt(now);
        c.setUpdatedAt(now);
        opsCaseMapper.insert(c);
        return c;
    }

    /** 读取该工单关联 AI 会话中最近一次助手回答，作为诊断结论与引用依据快照 */
    private String findAiConclusion(Long orderId) {
        List<AiConversation> convs = conversationMapper.selectList(new LambdaQueryWrapper<AiConversation>()
                .eq(AiConversation::getOrderId, orderId)
                .orderByDesc(AiConversation::getUpdatedAt).orderByDesc(AiConversation::getId).last("LIMIT 1"));
        if (convs.isEmpty()) return null;
        AiConversation conv = convs.get(0);
        List<AiMessage> msgs = messageMapper.selectList(new LambdaQueryWrapper<AiMessage>()
                .eq(AiMessage::getConversationId, conv.getId()).eq(AiMessage::getRole, "assistant")
                .orderByDesc(AiMessage::getId).last("LIMIT 1"));
        if (msgs.isEmpty() || !StringUtils.hasText(msgs.get(0).getContent())) return null;
        AiMessage msg = msgs.get(0);
        StringBuilder sb = new StringBuilder(msg.getContent().trim());
        try {
            if (StringUtils.hasText(msg.getCitations())) {
                JsonNode arr = objectMapper.readTree(msg.getCitations());
                if (arr != null && arr.isArray() && !arr.isEmpty()) {
                    List<String> refs = new ArrayList<>();
                    int idx = 0;
                    for (JsonNode n : arr) {
                        if (++idx > 5) break;
                        String title = n.hasNonNull("title") ? n.get("title").asText() : "知识片段";
                        String st = n.hasNonNull("sourceType") ? n.get("sourceType").asText()
                                : (n.hasNonNull("source_type") ? n.get("source_type").asText() : "");
                        refs.add("[" + idx + "]《" + title + "》" + (StringUtils.hasText(st) ? "（" + st + "）" : ""));
                    }
                    if (!refs.isEmpty()) sb.append("\n\n参考来源：").append(String.join("；", refs));
                }
            }
        } catch (Exception ignored) {
        }
        String text = sb.toString();
        return text.length() > 8000 ? text.substring(0, 8000) + "\n…（内容过长已截断）" : text;
    }

    private String extractRootCause(String repairResult) {
        if (!StringUtils.hasText(repairResult)) return null;
        Matcher m = ROOT_CAUSE_PATTERN.matcher(repairResult);
        if (m.find()) {
            String v = m.group(1).trim();
            if (StringUtils.hasText(v)) return v.length() > 500 ? v.substring(0, 500) : v;
        }
        return null;
    }

    private BigDecimal calcDowntime(WorkOrder order) {
        if (order.getRepairHours() != null) return order.getRepairHours();
        LocalDateTime start = order.getCreatedAt();
        LocalDateTime end = order.getArchivedAt() != null ? order.getArchivedAt() : order.getCompletedAt();
        if (start == null || end == null) return null;
        long minutes = Math.max(0, Duration.between(start, end).toMinutes());
        return BigDecimal.valueOf(minutes).divide(BigDecimal.valueOf(60), 2, RoundingMode.HALF_UP);
    }

    private String buildDefaultAdvice(WorkOrder order, String partsUsed) {
        String fault = StringUtils.hasText(order.getFaultType()) ? order.getFaultType() : order.getTitle();
        StringBuilder sb = new StringBuilder("同类「" + fault + "」故障处置参考：先结合故障现象检查电气、润滑/冷却与负载状态，避免带病运行；");
        if (StringUtils.hasText(order.getRepairResult())) {
            sb.append("按本次维修记录完成处置");
        } else {
            sb.append("按检修规程逐项排查并记录测量值");
        }
        if (StringUtils.hasText(partsUsed)) sb.append("，重点复核已更换备件（").append(partsUsed).append("）的安装与运行参数");
        sb.append("；修复后试运行并连续观察 30 分钟，确认报警消除且温度、振动、压力等关键指标恢复正常后再交付。");
        return sb.toString();
    }

    @Transactional
    public OpsCase update(Long id, Map<String, Object> body) {
        OpsCase c = detail(id);
        AuthContext.LoginUser u = AuthContext.get();
        boolean manager = u != null && u.hasAnyRole("ADMIN", "DISPATCHER");
        boolean engineer = u != null && u.hasRole("ENGINEER");
        if (!manager && !engineer) throw new BusinessException(403, "无权编辑运维经验案例");
        if (!manager && !EDITABLE_STATUSES.contains(c.getStatus())) {
            throw new BusinessException(403, "当前状态为「" + c.getStatus() + "」，仅管理员或调度员可修改");
        }
        if (body.containsKey("title")) {
            String v = trimTo(str(body.get("title")), 180);
            if (!StringUtils.hasText(v)) throw new BusinessException("案例标题不能为空");
            c.setTitle(v);
        }
        if (body.containsKey("faultType")) c.setFaultType(trimTo(str(body.get("faultType")), 60));
        if (body.containsKey("symptom")) c.setSymptom(trimTo(str(body.get("symptom")), 4000));
        if (body.containsKey("aiConclusion")) c.setAiConclusion(trimTo(str(body.get("aiConclusion")), 8000));
        if (body.containsKey("rootCause")) c.setRootCause(trimTo(str(body.get("rootCause")), 4000));
        if (body.containsKey("repairSteps")) c.setRepairSteps(trimTo(str(body.get("repairSteps")), 8000));
        if (body.containsKey("partsUsed")) c.setPartsUsed(trimTo(str(body.get("partsUsed")), 800));
        if (body.containsKey("reusableAdvice")) c.setReusableAdvice(trimTo(str(body.get("reusableAdvice")), 4000));
        if (body.containsKey("repairHours")) c.setRepairHours(parseHours(body.get("repairHours"), "维修工时"));
        if (body.containsKey("downtimeHours")) c.setDowntimeHours(parseHours(body.get("downtimeHours"), "停机时长"));
        c.setUpdatedAt(LocalDateTime.now());
        opsCaseMapper.updateById(c);
        if ("已发布".equals(c.getStatus())) {
            // 已发布案例被管理员/调度员修订后，同步更新知识库文档、三元组与图谱
            publishToKnowledge(c);
            learningService.syncFromPublishedCase(c);
        }
        return detail(id);
    }

    @Transactional
    public OpsCase submit(Long id) {
        OpsCase c = detail(id);
        if ("待审核".equals(c.getStatus())) throw new BusinessException("案例已提交审核，请等待审核结果");
        if ("已发布".equals(c.getStatus())) throw new BusinessException("案例已发布，无需重复提交");
        if (!StringUtils.hasText(c.getTitle())) throw new BusinessException("案例标题不能为空");
        if (!StringUtils.hasText(c.getRootCause())) throw new BusinessException("请先补充实际根因后再提交审核");
        if (!StringUtils.hasText(c.getRepairSteps())) throw new BusinessException("请先补充排查与维修步骤后再提交审核");
        c.setStatus("待审核");
        c.setReviewNote(null);
        c.setUpdatedAt(LocalDateTime.now());
        opsCaseMapper.updateById(c);
        return detail(id);
    }

    @Transactional
    public OpsCase review(Long id, Map<String, Object> body) {
        OpsCase c = detail(id);
        if (!"待审核".equals(c.getStatus())) throw new BusinessException("只有待审核案例可以审核，当前状态：" + c.getStatus());
        Object ap = body == null ? null : body.get("approved");
        if (ap == null) throw new BusinessException("请明确审核结果 approved=true/false");
        boolean approved = Boolean.parseBoolean(String.valueOf(ap));
        String note = body == null ? null : trimTo(str(body.get("note")), 500);
        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        c.setReviewedBy(u == null ? null : u.userId());
        c.setReviewerName(u == null ? "系统" : u.realName());
        c.setReviewedAt(now);
        c.setReviewNote(StringUtils.hasText(note) ? note : (approved ? "审核通过，发布到知识库" : "请补充实际根因与维修步骤后重新提交"));
        c.setUpdatedAt(now);
        if (!approved) {
            c.setStatus("已退回");
            opsCaseMapper.updateById(c);
            return detail(id);
        }
        if (!StringUtils.hasText(c.getRootCause())) throw new BusinessException("实际根因不能为空，不能发布");
        if (!StringUtils.hasText(c.getRepairSteps())) throw new BusinessException("排查与维修步骤不能为空，不能发布");
        c.setStatus("已发布");
        c.setPublishedAt(now);
        opsCaseMapper.updateById(c);
        publishToKnowledge(c);
        // 发布后同步生成 SFT 训练样本并自动采纳，形成“经验→样本”回流
        learningService.syncFromPublishedCase(c);
        return detail(id);
    }

    /** 发布/更新知识库文档 + 写入图谱三元组 + 重建图谱；AI 临时不可用时仍保留文档与三元组，后续可重建索引 */
    private void publishToKnowledge(OpsCase c) {
        String content = buildKnowledgeContent(c);
        String docTitle = "【运维经验】" + c.getCaseNo() + " " + c.getTitle();
        if (docTitle.length() > 180) docTitle = docTitle.substring(0, 180);
        KnowledgeDoc req = new KnowledgeDoc();
        req.setTitle(docTitle);
        req.setSourceType("工单复盘");
        req.setFileName("ops_case_" + c.getCaseNo() + ".md");
        req.setContent(content);
        Long docId = c.getKbDocId();
        KnowledgeDoc existing = docId == null ? null : knowledgeDocMapper.selectById(docId);
        if (existing == null) {
            KnowledgeDoc created = knowledgeService.create(req);
            docId = created.getId();
            c.setKbDocId(docId);
            if (c.getPublishedAt() == null) c.setPublishedAt(LocalDateTime.now());
            c.setUpdatedAt(LocalDateTime.now());
            opsCaseMapper.updateById(c);
        } else {
            knowledgeService.update(docId, req);
        }
        upsertCaseTriple(c, docId);
        try {
            aiGateway.graphRebuild();
        } catch (Exception e) {
            log.warn("经验案例发布后重建图谱失败（三元组已入库，可稍后重建）：{}", e.getMessage());
        }
    }

    private void upsertCaseTriple(OpsCase c, Long docId) {
        Long tid = TenantContext.get();
        String fault = truncate(StringUtils.hasText(c.getFaultType()) ? c.getFaultType() : c.getTitle(), 100);
        String cause = truncate(StringUtils.hasText(c.getRootCause()) ? c.getRootCause() : "待补充", 500);
        String solution = truncate(StringUtils.hasText(c.getReusableAdvice()) ? c.getReusableAdvice()
                : (StringUtils.hasText(c.getRepairSteps()) ? c.getRepairSteps() : "按维修步骤处置"), 500);
        String evidence = truncate("工单复盘案例 " + c.getCaseNo() + "：" + c.getTitle(), 500);
        try {
            List<Map<String, Object>> rows = jdbcTemplate.queryForList(
                    "SELECT id FROM knowledge_triple WHERE tenant_id = ? AND doc_id = ? AND method = '工单复盘' LIMIT 1", tid, docId);
            if (rows.isEmpty()) {
                jdbcTemplate.update("INSERT INTO knowledge_triple (tenant_id, doc_id, chunk_id, fault_name, cause, solution, evidence, method) "
                        + "VALUES (?, ?, NULL, ?, ?, ?, ?, '工单复盘')", tid, docId, fault, cause, solution, evidence);
            } else {
                Long id = ((Number) rows.get(0).get("id")).longValue();
                jdbcTemplate.update("UPDATE knowledge_triple SET fault_name = ?, cause = ?, solution = ?, evidence = ? WHERE id = ?",
                        fault, cause, solution, evidence, id);
            }
        } catch (Exception e) {
            log.warn("写入经验案例图谱三元组失败（不影响知识库发布）：{}", e.getMessage());
        }
    }

    /** 生成写入知识库的 Markdown 正文，也是学习样本池中 SFT 样本的标准答案 */
    public static String buildKnowledgeContent(OpsCase c) {
        StringBuilder sb = new StringBuilder();
        sb.append("# 运维经验案例 ").append(safe(c.getCaseNo())).append("\n\n");
        sb.append("- 案例标题：").append(safe(c.getTitle())).append("\n");
        sb.append("- 关联工单：").append(safe(c.getOrderNo())).append("\n");
        sb.append("- 设备：").append(safe(c.getDeviceName())).append("（").append(safe(c.getDeviceNo())).append("）");
        if (StringUtils.hasText(c.getDeviceLocation())) sb.append("，位置：").append(c.getDeviceLocation());
        sb.append("\n");
        sb.append("- 故障类型：").append(safe(c.getFaultType())).append("\n\n");
        sb.append("## 一、故障现象\n").append(safe(c.getSymptom())).append("\n\n");
        sb.append("## 二、AI 诊断结论与依据\n").append(safe(c.getAiConclusion())).append("\n\n");
        sb.append("## 三、实际根因\n").append(safe(c.getRootCause())).append("\n\n");
        sb.append("## 四、排查与维修步骤\n").append(safe(c.getRepairSteps())).append("\n\n");
        sb.append("## 五、更换备件与工时\n");
        sb.append("- 更换备件：").append(safe(c.getPartsUsed())).append("\n");
        sb.append("- 维修工时：").append(c.getRepairHours() == null ? "未记录" : c.getRepairHours().stripTrailingZeros().toPlainString() + " 小时").append("\n");
        sb.append("- 停机时长：").append(c.getDowntimeHours() == null ? "未记录" : c.getDowntimeHours().stripTrailingZeros().toPlainString() + " 小时").append("\n\n");
        sb.append("## 六、验收与满意度\n");
        if (c.getSatisfactionScore() == null) {
            sb.append("- 客户满意度：未评价\n");
        } else {
            sb.append("- 客户满意度：").append(c.getSatisfactionScore()).append(" 星");
            if (StringUtils.hasText(c.getSatisfactionComment())) sb.append("（").append(c.getSatisfactionComment()).append("）");
            sb.append("\n");
        }
        sb.append("\n## 七、可复用建议\n").append(safe(c.getReusableAdvice())).append("\n");
        return sb.toString();
    }

    private BigDecimal parseHours(Object val, String label) {
        if (val == null || String.valueOf(val).isBlank()) return null;
        try {
            BigDecimal b = new BigDecimal(String.valueOf(val).trim());
            if (b.compareTo(BigDecimal.ZERO) < 0) throw new NumberFormatException();
            return b.setScale(2, RoundingMode.HALF_UP);
        } catch (Exception e) {
            throw new BusinessException(label + "必须是非负数字");
        }
    }

    private static String safe(String s) {
        return StringUtils.hasText(s) ? s.trim() : "未填写";
    }

    private static String truncate(String s, int max) {
        if (s == null) return null;
        String t = s.trim();
        return t.length() > max ? t.substring(0, max) : t;
    }

    private static String str(Object v) {
        return v == null ? null : String.valueOf(v);
    }

    private static String trimTo(String s, int max) {
        if (s == null) return null;
        String t = s.trim();
        return t.length() > max ? t.substring(0, max) : t;
    }
}
