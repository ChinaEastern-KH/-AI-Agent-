package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.AuthContext;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.dto.WorkOrderCreateRequest;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceRiskAlert;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.DeviceRiskAlertMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 设备风险提醒 → 预防性检修工单闭环：
 * 高风险/紧急提醒可一键生成「【预防性检修】」工单（来源标记 RISK_ALERT + 风险提醒ID），
 * 同一风险提醒只生成一张工单（幂等），生成后提醒自动置为「已处理」并回写工单ID/工单号。
 */
@Service
@RequiredArgsConstructor
public class PreventiveService {

    private final DeviceRiskAlertMapper riskAlertMapper;
    private final DeviceMapper deviceMapper;
    private final WorkOrderMapper workOrderMapper;
    private final WorkOrderService workOrderService;

    @Transactional
    public Map<String, Object> convertRiskAlert(Long alertId) {
        DeviceRiskAlert alert = riskAlertMapper.selectById(alertId);
        if (alert == null) throw new BusinessException("风险提醒不存在");
        if ("已忽略".equals(alert.getStatus())) {
            throw new BusinessException("该风险提醒已忽略，不能转预防性工单");
        }
        if (alert.getWorkOrderId() != null) {
            WorkOrder existing = workOrderService.detail(alert.getWorkOrderId());
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("created", false);
            out.put("workOrderId", existing.getId());
            out.put("workOrderNo", existing.getOrderNo());
            out.put("workOrder", existing);
            out.put("alert", alert);
            return out;
        }
        if (!"未处理".equals(alert.getStatus())) {
            throw new BusinessException("该风险提醒已手动处理且未关联工单，不能转工单");
        }
        Device device = deviceMapper.selectById(alert.getDeviceId());
        if (device == null) throw new BusinessException("风险提醒关联的设备不存在");
        if ("停用".equals(device.getStatus()) || "报废".equals(device.getStatus())) {
            throw new BusinessException("设备当前状态为「" + device.getStatus() + "」，不能生成预防性检修工单");
        }

        // 同一设备已有在办的预防性工单时（例如风险升级生成了新提醒），新提醒关联到该工单而不是重复派单
        WorkOrder openPreventive = workOrderMapper.selectOne(new LambdaQueryWrapper<WorkOrder>()
                .eq(WorkOrder::getDeviceId, device.getId())
                .eq(WorkOrder::getSourceType, "RISK_ALERT")
                .in(WorkOrder::getStatus, List.of("待派单", "待接单", "维修中", "待验收"))
                .orderByDesc(WorkOrder::getId).last("LIMIT 1"));
        if (openPreventive != null) {
            AuthContext.LoginUser u = AuthContext.get();
            LocalDateTime now = LocalDateTime.now();
            alert.setStatus("已处理");
            alert.setHandledBy(u == null ? null : u.userId());
            alert.setHandlerName(u == null ? "系统" : u.realName());
            alert.setHandledAt(now);
            alert.setHandleNote("该设备已有在办预防性工单 " + openPreventive.getOrderNo() + "，本提醒关联至同一工单");
            alert.setWorkOrderId(openPreventive.getId());
            alert.setWorkOrderNo(openPreventive.getOrderNo());
            riskAlertMapper.updateById(alert);
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("created", false);
            out.put("workOrderId", openPreventive.getId());
            out.put("workOrderNo", openPreventive.getOrderNo());
            out.put("workOrder", workOrderService.detail(openPreventive.getId()));
            out.put("alert", alert);
            return out;
        }

        WorkOrderCreateRequest req = new WorkOrderCreateRequest();
        req.setDeviceId(device.getId());
        req.setTitle("【预防性检修】" + device.getName() + " " + alert.getRiskLevel() + "风险处置");
        StringBuilder desc = new StringBuilder();
        desc.append("由设备风险提醒 ").append(alert.getRiskNo()).append(" 自动生成。\n");
        desc.append("风险等级：").append(alert.getRiskLevel()).append("（").append(alert.getRiskScore()).append(" 分）\n");
        desc.append("预测窗口：").append(alert.getRiskWindow()).append("\n");
        desc.append("风险摘要：").append(alert.getSummary()).append("\n");
        desc.append("系统建议：").append(alert.getSuggestion()).append("\n");
        if (StringUtils.hasText(alert.getFactorsJson())) {
            desc.append("评分依据（JSON）：").append(alert.getFactorsJson());
        }
        req.setDescription(desc.toString());
        req.setFaultType("预防性维护");
        req.setUrgency(("紧急".equals(alert.getRiskLevel()) || "高风险".equals(alert.getRiskLevel())) ? "高"
                : ("中风险".equals(alert.getRiskLevel()) ? "中" : "低"));

        WorkOrder order = workOrderService.createPreventive(req, "RISK_ALERT", alert.getId(),
                "风险提醒 " + alert.getRiskNo(),
                "由设备风险提醒 " + alert.getRiskNo() + " 自动生成预防性检修工单：" + alert.getSummary());

        AuthContext.LoginUser u = AuthContext.get();
        LocalDateTime now = LocalDateTime.now();
        alert.setStatus("已处理");
        alert.setHandledBy(u == null ? null : u.userId());
        alert.setHandlerName(u == null ? "系统" : u.realName());
        alert.setHandledAt(now);
        alert.setHandleNote("已转预防性工单 " + order.getOrderNo());
        alert.setWorkOrderId(order.getId());
        alert.setWorkOrderNo(order.getOrderNo());
        riskAlertMapper.updateById(alert);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("created", true);
        out.put("workOrderId", order.getId());
        out.put("workOrderNo", order.getOrderNo());
        out.put("workOrder", order);
        out.put("alert", alert);
        return out;
    }
}
