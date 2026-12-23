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
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.SparePart;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.entity.WorkOrderLog;
import com.cup.aiops.entity.WorkOrderPart;
import com.cup.aiops.mapper.DeviceCategoryMapper;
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
        return PageResult.of(p.getRecords(), p.getTotal(), page, size);
    }

    public WorkOrder detail(Long id) {
        WorkOrder order = require(id);
        enrich(List.of(order));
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

    private String nextOrderNo(LocalDateTime now) {
        String prefix = "WO" + now.format(DateTimeFormatter.ofPattern("yyyyMMdd"));
        Long cnt = workOrderMapper.selectCount(new LambdaQueryWrapper<WorkOrder>().likeRight(WorkOrder::getOrderNo, prefix));
        int seq = cnt.intValue() + 1;
        String candidate;
        do {
            candidate = prefix + String.format("%03d", seq++);
        } while (workOrderMapper.selectCount(new LambdaQueryWrapper<WorkOrder>().eq(WorkOrder::getOrderNo, candidate)) > 0);
        return candidate;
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
        Device device = deviceMapper.selectById(req.getDeviceId());
        if (device == null) {
            throw new BusinessException("故障设备不存在");
        }
        if (!"正常".equals(device.getStatus()) && !"维修中".equals(device.getStatus())) {
            throw new BusinessException("该设备当前状态为「" + device.getStatus() + "」，无法上报故障");
        }
        LocalDateTime now = LocalDateTime.now();
        WorkOrder order = new WorkOrder();
        order.setOrderNo(nextOrderNo(now));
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
        workOrderMapper.insert(order);
        addLog(order.getId(), "CREATE", "上报故障：" + order.getTitle(), now);
        dashboardService.evictCache();
        return detail(order.getId());
    }

    @Transactional
    public WorkOrder assign(Long id, Long assigneeId) {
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
        addLog(id, "ASSIGN", "派单给 " + engineer.getRealName(), now);
        dashboardService.evictCache();
        return detail(id);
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
        // 只有当该设备没有其它「维修中」工单、且设备确实处于维修中时才恢复为正常，避免误覆盖
        Device device = deviceMapper.selectById(order.getDeviceId());
        Long otherRepairing = workOrderMapper.selectCount(new LambdaQueryWrapper<WorkOrder>()
                .eq(WorkOrder::getDeviceId, order.getDeviceId())
                .eq(WorkOrder::getStatus, "维修中")
                .ne(WorkOrder::getId, id));
        if (device != null && "维修中".equals(device.getStatus()) && otherRepairing == 0) {
            updateDeviceStatus(order.getDeviceId(), "正常");
        }
        addLog(id, "ARCHIVE", "验收通过，工单归档", now);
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
        addLog(id, "CANCEL", "取消工单：" + order.getCancelReason(), now);
        dashboardService.evictCache();
        return detail(id);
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