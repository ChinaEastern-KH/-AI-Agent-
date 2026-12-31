package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.PageResult;
import com.cup.aiops.dto.WorkOrderActionRequests;
import com.cup.aiops.dto.WorkOrderCreateRequest;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceCategory;
import com.cup.aiops.entity.DeviceMaintenanceRecord;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.SparePart;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.entity.WorkOrderLog;
import com.cup.aiops.entity.WorkOrderPart;
import com.cup.aiops.mapper.DeviceCategoryMapper;
import com.cup.aiops.mapper.DeviceMaintenanceRecordMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.DeviceMetricMapper;
import com.cup.aiops.mapper.SparePartMapper;
import com.cup.aiops.mapper.SysUserMapper;
import com.cup.aiops.mapper.WorkOrderLogMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import com.cup.aiops.mapper.WorkOrderPartMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.CollectionUtils;
import org.springframework.util.StringUtils;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class WorkOrderService {

    private final WorkOrderMapper workOrderMapper;
    private final WorkOrderLogMapper logMapper;
    private final WorkOrderPartMapper partUsageMapper;
    private final DeviceMapper deviceMapper;
    private final DeviceCategoryMapper categoryMapper;
    private final DeviceMetricMapper metricMapper;
    private final SparePartMapper sparePartMapper;
    private final SysUserMapper userMapper;
    private final DashboardService dashboardService;
    private final SlaService slaService;
    private final DeviceMaintenanceRecordMapper maintenanceRecordMapper;
    private final OpsCaseService opsCaseService;
    private final org.springframework.jdbc.core.JdbcTemplate jdbcTemplate;

    public PageResult<WorkOrder> page(String status, Long deviceId, String keyword, Long assigneeId,
                                      Long reporterId, String urgency, long page, long size) {
        LambdaQueryWrapper<WorkOrder> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(status)) {
            if (status.contains(",")) {
                qw.in(WorkOrder::getStatus, List.of(status.split(",")));
            } else {
                qw.eq(WorkOrder::getStatus, status);
            }
        }
        if (deviceId != null) qw.eq(WorkOrder::getDeviceId, deviceId);
        if (assigneeId != null) qw.eq(WorkOrder::getAssigneeId, assigneeId);
        if (reporterId != null) qw.eq(WorkOrder::getReporterId, reporterId);
        if (StringUtils.hasText(urgency)) qw.eq(WorkOrder::getUrgency, urgency);
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(WorkOrder::getOrderNo, keyword).or()
                    .like(WorkOrder::getTitle, keyword).or()
                    .like(WorkOrder::getDescription, keyword));
        }
        qw.orderByDesc(WorkOrder::getCreatedAt).orderByDesc(WorkOrder::getId);
        Page<WorkOrder> p = workOrderMapper.selectPage(new Page<>(page, size), qw);
        enrich(p.getRecords());
        slaService.enrich(p.getRecords());
        return PageResult.of(p.getRecords(), p.getTotal(), page, size);
    }

    public WorkOrder detail(Long id) {
        WorkOrder order = require(id);
        AuthContext.LoginUser cu = AuthContext.get();
        if (cu != null && !cu.hasAnyRole("ADMIN", "DISPATCHER")) {
            boolean owner = cu.userId().equals(order.getReporterId()) || cu.userId().equals(order.getAssigneeId());
            if (!owner) {
                throw new BusinessException(403, "无权查看非本人上报或指派的工单");
            }
        }
        enrich(List.of(order));
        slaService.enrich(order);
        order.setLogs(logMapper.selectList(new LambdaQueryWrapper<WorkOrderLog>()
                .eq(WorkOrderLog::getOrderId, id).orderByAsc(WorkOrderLog::getId)));
        order.setParts(partUsageMapper.selectList(new LambdaQueryWrapper<WorkOrderPart>()
                .eq(WorkOrderPart::getOrderId, id).orderByAsc(WorkOrderPart::getId)));
        Device device = deviceMapper.selectById(order.getDeviceId());
        if (device != null) {
            DeviceCategory cat = categoryMapper.selectById(device.getCategoryId());
            device.setCategoryName(cat == null ? null : cat.getName());
        }
        order.setDevice(device);
        order.setMetrics(metricMapper.selectList(new LambdaQueryWrapper<DeviceMetric>()
                .eq(DeviceMetric::getDeviceId, order.getDeviceId()).orderByAsc(DeviceMetric::getId)));
        return order;
    }

    private void enrich(List<WorkOrder> list) {
        if (list == null || list.isEmpty()) return;
        Set<Long> deviceIds = new HashSet<>();
        Set<Long> userIds = new HashSet<>();
        for (WorkOrder o : list) {
            if (o.getDeviceId() != null) deviceIds.add(o.getDeviceId());
            if (o.getReporterId() != null) userIds.add(o.getReporterId());
            if (o.getAssigneeId() != null) userIds.add(o.getAssigneeId());
        }
        Map<Long, Device> devices = deviceIds.isEmpty() ? Map.of()
                : deviceMapper.selectBatchIds(deviceIds).stream().collect(Collectors.toMap(Device::getId, d -> d));
        Map<Long, SysUser> users = userIds.isEmpty() ? Map.of()
                : userMapper.selectBatchIds(userIds).stream().collect(Collectors.toMap(SysUser::getId, u -> u));
        for (WorkOrder o : list) {
            Device d = devices.get(o.getDeviceId());
            if (d != null) {
                o.setDeviceName(d.getName());
                o.setDeviceNo(d.getDeviceNo());
                o.setDeviceLocation(d.getLocation());
            }
            SysUser r = users.get(o.getReporterId());
            if (r != null) o.setReporterName(r.getRealName());
            SysUser a = users.get(o.getAssigneeId());
            if (a != null) o.setAssigneeName(a.getRealName());
        }
    }

    private WorkOrder require(Long id) {
        WorkOrder order = workOrderMapper.selectById(id);
        if (order == null) {
            throw new BusinessException("工单不存在");
        }
        return order;
    }

    /**
     * 原子分配当天唯一工单号（非事务方法，须在开启业务事务前由 Controller 调用）：
     * 通过 biz_sequence 计数器行在自动提交下原子自增并立即提交释放行锁，
     * 行锁只覆盖毫秒级 UPDATE 语句，不跨业务事务持锁，50 并发下可并行提交业务数据。
     */
    public String generateOrderNo() {
        String prefix = "WO" + LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyyMMdd"));
        long initialMax = workOrderMapper.maxOrderSeq(prefix);
        Long seq = jdbcTemplate.execute((org.springframework.jdbc.core.ConnectionCallback<Long>) con -> {
            try (java.sql.PreparedStatement ps1 = con.prepareStatement(
                    "INSERT INTO biz_sequence(seq_key, seq_val) VALUES(?, LAST_INSERT_ID(? + 1)) "
                            + "ON DUPLICATE KEY UPDATE seq_val = LAST_INSERT_ID(seq_val + 1)")) {
                ps1.setString(1, prefix);
                ps1.setLong(2, initialMax);
                ps1.executeUpdate();
            }
            try (java.sql.PreparedStatement ps2 = con.prepareStatement("SELECT LAST_INSERT_ID()"); java.sql.ResultSet rs = ps2.executeQuery()) {
                return rs.next() ? rs.getLong(1) : 0L;
            }
        });
        return prefix + String.format("%03d", (seq == null ? 0L : seq));
    }

    private void addLog(Long orderId, String action, String detail, LocalDateTime time) {
        AuthContext.LoginUser u = AuthContext.get();
        WorkOrderLog log = new WorkOrderLog();
        log.setOrderId(orderId);
        log.setAction(action);
        log.setOperatorId(u == null ? null : u.userId());
        log.setOperatorName(u == null ? "系统" : u.realName());
        log.setDetail(detail);
        log.setCreatedAt(time);
        logMapper.insert(log);
    }

    @Transactional
    public WorkOrder create(WorkOrderCreateRequest req) {
        return doCreate(req, generateOrderNo());
    }

    @Transactional
    public WorkOrder createWithNo(WorkOrderCreateRequest req, String orderNo) {
        return doCreate(req, orderNo);
    }

    private WorkOrder doCreate(WorkOrderCreateRequest req, String orderNo) {
        Device device = deviceMapper.selectById(req.getDeviceId());
        if (device == null) {
            throw new BusinessException("故障设备不存在");
        }
        if (!"正常".equals(device.getStatus()) && !"维修中".equals(device.getStatus())) {
            throw new BusinessException("该设备当前状态为「" + device.getStatus() + "」，无法上报故障");
        }
        LocalDateTime now = LocalDateTime.now();
        WorkOrder order = new WorkOrder();
        order.setTitle(req.getTitle().trim());
        order.setDescription(req.getDescription().trim());
        order.setImageUrl(req.getImageUrl());
        order.setDeviceId(req.getDeviceId());
        order.setFaultType(req.getFaultType());
        order.setUrgency(normalizeUrgency(req.getUrgency()));
        order.setStatus("待派单");
        order.setReporterId(AuthContext.userId());
        order.setCreatedAt(now);
        order.setUpdatedAt(now);
        order.setOrderNo(orderNo);
        workOrderMapper.insert(order);
        addLog(order.getId(), "CREATE", "上报故障：" + order.getTitle(), now);
        dashboardService.evictCache();
        return detail(order.getId());
    }

    /**
     * 由风险提醒 / 预防性维护计划生成工单：允许设备处于正常/维修中，记录来源类型、来源单据与来源说明。
     */
    @Transactional
    public WorkOrder createPreventive(WorkOrderCreateRequest req, String sourceType, Long sourceRefId,
                                      String sourceLabel, String logDetail) {
        Device device = deviceMapper.selectById(req.getDeviceId());
        if (device == null) throw new BusinessException("设备不存在");
        if ("停用".equals(device.getStatus()) || "报废".equals(device.getStatus())) {
            throw new BusinessException("设备当前状态为「" + device.getStatus() + "」，不能生成检修工单");
        }
        LocalDateTime now = LocalDateTime.now();
        WorkOrder order = new WorkOrder();
        order.setTitle(req.getTitle().trim());
        order.setDescription(req.getDescription().trim());
        order.setImageUrl(req.getImageUrl());
        order.setDeviceId(req.getDeviceId());
        order.setFaultType(StringUtils.hasText(req.getFaultType()) ? req.getFaultType() : "预防性维护");
        order.setUrgency(normalizeUrgency(req.getUrgency()));
        order.setStatus("待派单");
        order.setReporterId(AuthContext.userId());
        order.setCreatedAt(now);
        order.setUpdatedAt(now);
        order.setOrderNo(generateOrderNo());
        order.setSourceType(sourceType);
        order.setSourceRefId(sourceRefId);
        order.setSourceLabel(sourceLabel);
        workOrderMapper.insert(order);
        addLog(order.getId(), "CREATE", StringUtils.hasText(logDetail) ? logDetail : "生成预防性维护工单：" + order.getTitle(), now);
        dashboardService.evictCache();
        return detail(order.getId());
    }

    @Transactional
    public WorkOrder assign(Long id, Long assigneeId) {
        return doAssign(id, assigneeId, false);
    }

    private WorkOrder doAssign(Long id, Long assigneeId, boolean intelligent) {
        WorkOrder order = require(id);
        if (!"待派单".equals(order.getStatus())) {
            throw new BusinessException("只有待派单状态的工单可以派单，当前状态：" + order.getStatus());
        }
        SysUser engineer = userMapper.selectById(assigneeId);
        if (engineer == null || engineer.getStatus() == null || engineer.getStatus() != 1) {
            throw new BusinessException("维修工程师不存在或已停用");
        }
        List<String> roles = userMapper.selectRoleCodes(assigneeId);
        if (roles == null || !roles.contains("ENGINEER")) {
            throw new BusinessException("所选用户不是维修工程师角色");
        }
        LocalDateTime now = LocalDateTime.now();
        order.setAssigneeId(assigneeId);
        order.setStatus("待接单");
        order.setAssignedAt(now);
        order.setUpdatedAt(now);
        workOrderMapper.updateById(order);
        addLog(id, "ASSIGN", (intelligent ? "智能派单给 " : "派单给 ") + engineer.getRealName(), now);
        dashboardService.evictCache();
        return detail(id);
    }

    /** 客户满意度评价：已归档工单由上报人（或管理员）评价一次 */
    @Transactional
    public WorkOrder rate(Long id, WorkOrderActionRequests.RateRequest req) {
        WorkOrder order = require(id);
        if (!"已归档".equals(order.getStatus())) {
            throw new BusinessException("只有已归档状态的工单可以评价满意度，当前状态：" + order.getStatus());
        }
        AuthContext.LoginUser u = AuthContext.get();
        if (u == null) throw new BusinessException(401, "请先登录");
        if (!u.userId().equals(order.getReporterId()) && !u.hasRole("ADMIN")) {
            throw new BusinessException(403, "只有该工单的上报人或管理员可以评价满意度");
        }
        if (order.getSatisfactionScore() != null) {
            throw new BusinessException("该工单已完成满意度评价（" + order.getSatisfactionScore() + " 星），不能重复评价");
        }
        LocalDateTime now = LocalDateTime.now();
        order.setSatisfactionScore(req.getScore());
        order.setSatisfactionComment(StringUtils.hasText(req.getComment()) ? req.getComment().trim() : null);
        order.setRatedAt(now);
        order.setUpdatedAt(now);
        workOrderMapper.updateById(order);
        addLog(id, "RATE", "客户满意度评价：" + req.getScore() + " 星"
                + (StringUtils.hasText(order.getSatisfactionComment()) ? "（" + order.getSatisfactionComment() + "）" : ""), now);
        opsCaseService.syncSatisfaction(order);
        dashboardService.evictCache();
        return detail(id);
    }

    /**
     * 智能派单推荐：按「在办负载(40) + 同类设备维修经验(35) + 同类故障经验(15) + 历史满意度(10)」综合打分排序。
     */
    public Map<String, Object> recommendDispatch(Long id) {
        WorkOrder order = require(id);
        Device device = deviceMapper.selectById(order.getDeviceId());
        DeviceCategory cat = device != null && device.getCategoryId() != null ? categoryMapper.selectById(device.getCategoryId()) : null;

        Set<Long> engIds = new HashSet<>();
        for (Map<String, Object> row : userMapper.selectAllUserRoles()) {
            if ("ENGINEER".equals(String.valueOf(row.get("code"))) && row.get("userId") instanceof Number n) {
                engIds.add(n.longValue());
            }
        }
        List<SysUser> engineers = engIds.isEmpty() ? List.of()
                : userMapper.selectList(new LambdaQueryWrapper<SysUser>()
                        .in(SysUser::getId, engIds).eq(SysUser::getStatus, 1));

        List<WorkOrder> allOrders = workOrderMapper.selectList(null);
        Map<Long, Long> devCategory = new HashMap<>();
        for (Device d : deviceMapper.selectList(null)) devCategory.put(d.getId(), d.getCategoryId());
        Set<String> activeStatus = Set.of("待接单", "维修中", "待验收");

        List<Map<String, Object>> candidates = new ArrayList<>();
        int maxCat = 0, maxFault = 0;
        Map<Long, int[]> stats = new HashMap<>(); // [active, catArchived, faultArchived]
        Map<Long, double[]> timeSat = new HashMap<>(); // [avgRepairHours, avgSat, ratedCount]
        for (SysUser u : engineers) {
            int active = 0, catArchived = 0, faultArchived = 0;
            double repairSum = 0, repairCnt = 0, satSum = 0, satCnt = 0;
            for (WorkOrder o : allOrders) {
                if (!u.getId().equals(o.getAssigneeId())) continue;
                if (activeStatus.contains(o.getStatus())) active++;
                if ("已归档".equals(o.getStatus())) {
                    if (device != null && device.getCategoryId() != null
                            && device.getCategoryId().equals(devCategory.get(o.getDeviceId()))) {
                        catArchived++;
                    }
                    if (StringUtils.hasText(order.getFaultType()) && order.getFaultType().equals(o.getFaultType())) {
                        faultArchived++;
                    }
                    if (o.getRepairHours() != null) { repairSum += o.getRepairHours().doubleValue(); repairCnt++; }
                    if (o.getSatisfactionScore() != null) { satSum += o.getSatisfactionScore(); satCnt++; }
                }
            }
            maxCat = Math.max(maxCat, catArchived);
            maxFault = Math.max(maxFault, faultArchived);
            stats.put(u.getId(), new int[]{active, catArchived, faultArchived});
            timeSat.put(u.getId(), new double[]{repairCnt == 0 ? 0 : repairSum / repairCnt, satCnt == 0 ? 4.5 : satSum / satCnt, satCnt});
        }

        for (SysUser u : engineers) {
            int[] s = stats.get(u.getId());
            double[] ts = timeSat.get(u.getId());
            double loadScore = Math.max(0.0, 40.0 - s[0] * 8.0);
            double expScore = maxCat == 0 ? 17.5 : 35.0 * s[1] / maxCat;
            double faultScore = maxFault == 0 ? 7.5 : 15.0 * s[2] / maxFault;
            double satScore = 10.0 * ts[1] / 5.0;
            double score = round1(loadScore + expScore + faultScore + satScore);
            List<String> reasons = new ArrayList<>();
            reasons.add("当前在办 " + s[0] + " 单");
            reasons.add("同类设备维修经验 " + s[1] + " 单");
            if (StringUtils.hasText(order.getFaultType())) {
                reasons.add("同故障类型经验 " + s[2] + " 单");
            }
            reasons.add(ts[2] > 0 ? String.format("历史满意度 %.2f 分（%d 人评价）", ts[1], (int) ts[2]) : "暂无评价，按基准 4.5 分计");

            Map<String, Object> item = new HashMap<>();
            item.put("userId", u.getId());
            item.put("username", u.getUsername());
            item.put("realName", u.getRealName());
            item.put("score", score);
            item.put("activeCount", s[0]);
            item.put("categoryArchived", s[1]);
            item.put("faultArchived", s[2]);
            item.put("avgRepairHours", round1(ts[0]));
            item.put("avgSatisfaction", Math.round(ts[1] * 100.0) / 100.0);
            item.put("reasons", reasons);
            candidates.add(item);
        }
        candidates.sort((a, b) -> {
            int c = Double.compare((Double) b.get("score"), (Double) a.get("score"));
            if (c != 0) return c;
            c = Integer.compare((Integer) a.get("activeCount"), (Integer) b.get("activeCount"));
            return c != 0 ? c : Long.compare((Long) a.get("userId"), (Long) b.get("userId"));
        });
        for (int i = 0; i < candidates.size(); i++) candidates.get(i).put("rank", i + 1);

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("orderId", order.getId());
        result.put("orderStatus", order.getStatus());
        result.put("categoryId", device == null ? null : device.getCategoryId());
        result.put("categoryName", cat == null ? "" : cat.getName());
        result.put("faultType", order.getFaultType());
        result.put("strategy", "在办负载40% + 同类设备经验35% + 故障类型经验15% + 历史满意度10%");
        result.put("candidates", candidates);
        result.put("best", candidates.isEmpty() ? null : candidates.get(0));
        return result;
    }

    @Transactional
    public WorkOrder autoAssign(Long id) {
        Map<String, Object> rec = recommendDispatch(id);
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> candidates = (List<Map<String, Object>>) rec.get("candidates");
        if (candidates == null || candidates.isEmpty()) {
            throw new BusinessException("当前没有可派单的在职维修工程师");
        }
        Map<String, Object> best = candidates.get(0);
        Long bestId = ((Number) best.get("userId")).longValue();
        WorkOrder result = doAssign(id, bestId, true);
        // 追加一条推荐得分说明到最新 ASSIGN 日志，便于审计追溯
        List<WorkOrderLog> logs = logMapper.selectList(new LambdaQueryWrapper<WorkOrderLog>()
                .eq(WorkOrderLog::getOrderId, id).eq(WorkOrderLog::getAction, "ASSIGN").orderByDesc(WorkOrderLog::getId));
        if (!logs.isEmpty()) {
            WorkOrderLog l = logs.get(0);
            l.setDetail(l.getDetail() + "（综合得分 " + best.get("score") + "，在办 " + best.get("activeCount") + " 单）");
            logMapper.updateById(l);
        }
        return result;
    }

    private double round1(double v) {
        return BigDecimal.valueOf(v).setScale(1, java.math.RoundingMode.HALF_UP).doubleValue();
    }

    @Transactional
    public WorkOrder accept(Long id) {
        WorkOrder order = require(id);
        if (!"待接单".equals(order.getStatus())) {
            throw new BusinessException("只有待接单状态的工单可以接单，当前状态：" + order.getStatus());
        }
        AuthContext.LoginUser u = AuthContext.get();
        if (!u.hasRole("ADMIN") && !u.userId().equals(order.getAssigneeId())) {
            throw new BusinessException(403, "只有被指派的维修工程师可以接单");
        }
        LocalDateTime now = LocalDateTime.now();
        order.setStatus("维修中");
        order.setAcceptedAt(now);
        order.setUpdatedAt(now);
        workOrderMapper.updateById(order);
        updateDeviceStatus(order.getDeviceId(), "维修中");
        addLog(id, "ACCEPT", "维修工程师已接单，开始维修", now);
        dashboardService.evictCache();
        return detail(id);
    }

    @Transactional
    public WorkOrder complete(Long id, WorkOrderActionRequests.CompleteRequest req) {
        WorkOrder order = require(id);
        if (!"维修中".equals(order.getStatus())) {
            throw new BusinessException("只有维修中状态的工单可以提交维修结果，当前状态：" + order.getStatus());
        }
        AuthContext.LoginUser u = AuthContext.get();
        if (!u.hasRole("ADMIN") && !u.userId().equals(order.getAssigneeId())) {
            throw new BusinessException(403, "只有被指派的维修工程师可以提交维修结果");
        }
        LocalDateTime now = LocalDateTime.now();
        List<String> partNames = new ArrayList<>();
        if (!CollectionUtils.isEmpty(req.getParts())) {
            for (WorkOrderActionRequests.PartUsage usage : req.getParts()) {
                if (usage.getPartId() == null || usage.getQuantity() == null || usage.getQuantity() <= 0) {
                    continue;
                }
                SparePart part = sparePartMapper.selectById(usage.getPartId());
                if (part == null) {
                    throw new BusinessException("备件不存在，ID=" + usage.getPartId());
                }
                if (part.getStock() < usage.getQuantity()) {
                    throw new BusinessException("备件[" + part.getName() + "]库存不足，当前库存 " + part.getStock());
                }
                part.setStock(part.getStock() - usage.getQuantity());
                sparePartMapper.updateById(part);
                WorkOrderPart wp = new WorkOrderPart();
                wp.setOrderId(id);
                wp.setPartId(part.getId());
                wp.setPartName(part.getName());
                wp.setQuantity(usage.getQuantity());
                wp.setUnitPrice(BigDecimal.ZERO);
                wp.setCreatedAt(now);
                partUsageMapper.insert(wp);
                partNames.add(part.getName() + "×" + usage.getQuantity());
            }
        }
        order.setRepairResult(req.getRepairResult().trim());
        order.setRepairHours(req.getRepairHours());
        order.setStatus("待验收");
        order.setCompletedAt(now);
        order.setUpdatedAt(now);
        workOrderMapper.updateById(order);
        String detail = "维修完成，提交验收" + (partNames.isEmpty() ? "" : "；消耗备件：" + String.join("、", partNames));
        addLog(id, "COMPLETE", detail, now);
        dashboardService.evictCache();
        return detail(id);
    }

    @Transactional
    public WorkOrder archive(Long id) {
        WorkOrder order = require(id);
        if (!"待验收".equals(order.getStatus())) {
            throw new BusinessException("只有待验收状态的工单可以归档，当前状态：" + order.getStatus());
        }
        LocalDateTime now = LocalDateTime.now();
        order.setStatus("已归档");
        order.setArchivedAt(now);
        order.setUpdatedAt(now);
        workOrderMapper.updateById(order);
        // 仅当该设备不存在其它在办工单（待派单/待接单/维修中/待验收）且设备确实处于维修中时才恢复为正常，避免多工单场景误覆盖
        restoreDeviceIfIdle(order.getDeviceId(), id);
        addLog(id, "ARCHIVE", "验收通过，工单归档", now);
        // 归档后自动沉淀一条设备维保记录，进入设备健康档案与全生命周期时间线
        try {
            DeviceMaintenanceRecord rec = new DeviceMaintenanceRecord();
            rec.setRecordNo("MT" + now.format(DateTimeFormatter.ofPattern("yyyyMMdd")) + "-" + order.getId());
            rec.setDeviceId(order.getDeviceId());
            rec.setMaintenanceType("维修");
            rec.setTitle(order.getTitle());
            String content = StringUtils.hasText(order.getRepairResult()) ? order.getRepairResult()
                    : ("工单 " + order.getOrderNo() + " 已完成维修并验收归档");
            rec.setContent(content);
            rec.setTechnicianId(order.getAssigneeId());
            SysUser tech = order.getAssigneeId() == null ? null : userMapper.selectById(order.getAssigneeId());
            rec.setTechnicianName(tech == null ? null : tech.getRealName());
            rec.setCost(BigDecimal.ZERO);
            rec.setDowntimeHours(order.getRepairHours() == null ? BigDecimal.ZERO : order.getRepairHours());
            rec.setMaintenanceDate(now.toLocalDate());
            rec.setLinkedOrderId(order.getId());
            rec.setCreatedAt(now);
            maintenanceRecordMapper.insert(rec);
        } catch (Exception e) {
            // 维保记录写入失败不影响工单归档主流程
        }
        // 归档后自动生成结构化运维经验卡草稿（故障现象 / AI 诊断快照 / 维修过程 / 备件工时 / 可复用建议）
        try {
            opsCaseService.generateFromArchivedOrder(order);
        } catch (Exception e) {
            // 经验卡生成失败不影响归档主流程，可在经验案例页手动补建
        }
        dashboardService.evictCache();
        return detail(id);
    }

    @Transactional
    public WorkOrder cancel(Long id, String reason) {
        WorkOrder order = require(id);
        if (!"待派单".equals(order.getStatus()) && !"待接单".equals(order.getStatus())) {
            throw new BusinessException("只有待派单或待接单状态的工单可以取消，当前状态：" + order.getStatus());
        }
        LocalDateTime now = LocalDateTime.now();
        order.setStatus("已取消");
        order.setCancelReason(StringUtils.hasText(reason) ? reason : "调度员取消工单");
        order.setUpdatedAt(now);
        workOrderMapper.updateById(order);
        // 取消在办工单后同样重新判断设备是否还有其它在办工单，避免设备长期停留在「维修中」
        restoreDeviceIfIdle(order.getDeviceId(), id);
        addLog(id, "CANCEL", "取消工单：" + order.getCancelReason(), now);
        dashboardService.evictCache();
        return detail(id);
    }

    /** 设备无其它在办工单时，从「维修中」恢复为「正常」 */
    private void restoreDeviceIfIdle(Long deviceId, Long excludeOrderId) {
        if (deviceId == null) return;
        Device device = deviceMapper.selectById(deviceId);
        if (device == null || !"维修中".equals(device.getStatus())) return;
        Long otherActive = workOrderMapper.selectCount(new LambdaQueryWrapper<WorkOrder>()
                .eq(WorkOrder::getDeviceId, deviceId)
                .in(WorkOrder::getStatus, List.of("待派单", "待接单", "维修中", "待验收"))
                .ne(WorkOrder::getId, excludeOrderId));
        if (otherActive == 0) {
            updateDeviceStatus(deviceId, "正常");
        }
    }

    private String normalizeUrgency(String urgency) {
        return StringUtils.hasText(urgency) && Set.of("高", "中", "低").contains(urgency) ? urgency : "中";
    }

    private void updateDeviceStatus(Long deviceId, String status) {
        Device d = new Device();
        d.setId(deviceId);
        d.setStatus(status);
        deviceMapper.updateById(d);
    }

    /** 供 AI 诊断参考的工单摘要 */
    public Map<String, Object> simpleInfo(Long id) {
        WorkOrder o = workOrderMapper.selectById(id);
        if (o == null) return null;
        Map<String, Object> m = new HashMap<>();
        m.put("id", o.getId());
        m.put("orderNo", o.getOrderNo());
        m.put("title", o.getTitle());
        m.put("description", o.getDescription());
        m.put("deviceId", o.getDeviceId());
        return m;
    }
}