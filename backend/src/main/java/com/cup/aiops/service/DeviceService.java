package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.common.PageResult;
import com.cup.aiops.entity.AlertRecord;
import com.cup.aiops.entity.Device;
import com.cup.aiops.entity.DeviceCategory;
import com.cup.aiops.entity.DeviceMaintenanceRecord;
import com.cup.aiops.entity.DeviceMetric;
import com.cup.aiops.entity.DeviceRiskAlert;
import com.cup.aiops.entity.DeviceTelemetry;
import com.cup.aiops.entity.RiskFeedback;
import com.cup.aiops.entity.WorkOrder;
import com.cup.aiops.mapper.AlertRecordMapper;
import com.cup.aiops.mapper.DeviceCategoryMapper;
import com.cup.aiops.mapper.DeviceMaintenanceRecordMapper;
import com.cup.aiops.mapper.DeviceMapper;
import com.cup.aiops.mapper.DeviceMetricMapper;
import com.cup.aiops.mapper.DeviceRiskAlertMapper;
import com.cup.aiops.mapper.DeviceTelemetryMapper;
import com.cup.aiops.mapper.RiskFeedbackMapper;
import com.cup.aiops.mapper.WorkOrderMapper;
import com.google.zxing.BarcodeFormat;
import com.google.zxing.EncodeHintType;
import com.google.zxing.MultiFormatWriter;
import com.google.zxing.client.j2se.MatrixToImageWriter;
import com.google.zxing.common.BitMatrix;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import javax.imageio.ImageIO;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.util.EnumMap;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class DeviceService {

    private final DeviceMapper deviceMapper;
    private final DeviceCategoryMapper categoryMapper;
    private final DeviceMetricMapper metricMapper;
    private final DeviceTelemetryMapper telemetryMapper;
    private final DeviceMaintenanceRecordMapper maintenanceRecordMapper;
    private final DeviceRiskAlertMapper riskAlertMapper;
    private final AlertRecordMapper alertRecordMapper;
    private final RiskFeedbackMapper riskFeedbackMapper;
    private final WorkOrderMapper workOrderMapper;
    private final DashboardService dashboardService;

    public PageResult<Device> page(String keyword, Long categoryId, String status, long page, long size) {
        LambdaQueryWrapper<Device> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(Device::getName, keyword).or()
                    .like(Device::getDeviceNo, keyword).or()
                    .like(Device::getModel, keyword).or()
                    .like(Device::getLocation, keyword));
        }
        if (categoryId != null) {
            qw.eq(Device::getCategoryId, categoryId);
        }
        if (StringUtils.hasText(status)) {
            qw.eq(Device::getStatus, status);
        }
        qw.orderByAsc(Device::getId);
        Page<Device> p = deviceMapper.selectPage(new Page<>(page, size), qw);
        Map<Long, String> catNames = categoryMapper.selectList(null).stream()
                .collect(Collectors.toMap(DeviceCategory::getId, DeviceCategory::getName));
        p.getRecords().forEach(d -> d.setCategoryName(catNames.get(d.getCategoryId())));
        return PageResult.of(p.getRecords(), p.getTotal(), page, size);
    }

    public List<Device> all() {
        List<Device> list = deviceMapper.selectList(new LambdaQueryWrapper<Device>().orderByAsc(Device::getId));
        Map<Long, String> catNames = categoryMapper.selectList(null).stream()
                .collect(Collectors.toMap(DeviceCategory::getId, DeviceCategory::getName));
        list.forEach(d -> d.setCategoryName(catNames.get(d.getCategoryId())));
        return list;
    }

    public List<DeviceCategory> categories() {
        return categoryMapper.selectList(new LambdaQueryWrapper<DeviceCategory>().orderByAsc(DeviceCategory::getId));
    }

    public Map<String, Object> detail(Long id) {
        Device device = deviceMapper.selectById(id);
        if (device == null) {
            throw new BusinessException("设备不存在");
        }
        DeviceCategory category = categoryMapper.selectById(device.getCategoryId());
        device.setCategoryName(category == null ? null : category.getName());
        List<DeviceMetric> metrics = metricMapper.selectList(new LambdaQueryWrapper<DeviceMetric>()
                .eq(DeviceMetric::getDeviceId, id).orderByAsc(DeviceMetric::getId));
        Map<String, Object> result = new HashMap<>();
        result.put("device", device);
        result.put("metrics", metrics);
        return result;
    }

    public List<DeviceMetric> metrics(Long deviceId) {
        return metricMapper.selectList(new LambdaQueryWrapper<DeviceMetric>()
                .eq(DeviceMetric::getDeviceId, deviceId).orderByAsc(DeviceMetric::getId));
    }

    public Device create(Device device) {
        validate(device);
        Long exists = deviceMapper.selectCount(new LambdaQueryWrapper<Device>().eq(Device::getDeviceNo, device.getDeviceNo()));
        if (exists > 0) {
            throw new BusinessException("设备编号已存在：" + device.getDeviceNo());
        }
        device.setId(null);
        if (!StringUtils.hasText(device.getStatus())) {
            device.setStatus("正常");
        }
        if (device.getRunHours() == null) {
            device.setRunHours(0);
        }
        if (device.getMaintenanceCycleDays() == null) {
            device.setMaintenanceCycleDays(90);
        }
        device.setQrCode(device.getDeviceNo());
        deviceMapper.insert(device);
        dashboardService.evictCache();
        return device;
    }

    public Device update(Long id, Device device) {
        Device old = deviceMapper.selectById(id);
        if (old == null) {
            throw new BusinessException("设备不存在");
        }
        validate(device);
        Long exists = deviceMapper.selectCount(new LambdaQueryWrapper<Device>()
                .eq(Device::getDeviceNo, device.getDeviceNo()).ne(Device::getId, id));
        if (exists > 0) {
            throw new BusinessException("设备编号已存在：" + device.getDeviceNo());
        }
        device.setId(id);
        device.setQrCode(device.getDeviceNo());
        device.setCreatedAt(null);
        device.setUpdatedAt(null);
        deviceMapper.updateById(device);
        dashboardService.evictCache();
        return deviceMapper.selectById(id);
    }

    private void validate(Device device) {
        if (!StringUtils.hasText(device.getDeviceNo()) || !StringUtils.hasText(device.getName())) {
            throw new BusinessException("设备编号和设备名称不能为空");
        }
        if (device.getCategoryId() == null || categoryMapper.selectById(device.getCategoryId()) == null) {
            throw new BusinessException("请选择有效的设备类别");
        }
        if (StringUtils.hasText(device.getStatus())
                && !java.util.Set.of("正常", "维修中", "停用", "报废").contains(device.getStatus())) {
            throw new BusinessException("设备状态只能是：正常 / 维修中 / 停用 / 报废");
        }
    }

    @org.springframework.transaction.annotation.Transactional
    public void delete(Long id) {
        if (deviceMapper.selectById(id) == null) {
            throw new BusinessException("设备不存在");
        }
        Long cnt = workOrderMapper.selectCount(new LambdaQueryWrapper<WorkOrder>().eq(WorkOrder::getDeviceId, id));
        if (cnt > 0) {
            throw new BusinessException("该设备存在关联工单，禁止删除；如设备退出使用请将状态改为停用");
        }
        // 设备全生命周期历史（遥测/告警/维保/风险记录/运行参数）必须保留审计链，有记录时禁止物理删除，只能停用/报废
        long related = metricMapper.selectCount(new LambdaQueryWrapper<DeviceMetric>().eq(DeviceMetric::getDeviceId, id))
                + telemetryMapper.selectCount(new LambdaQueryWrapper<DeviceTelemetry>().eq(DeviceTelemetry::getDeviceId, id))
                + maintenanceRecordMapper.selectCount(new LambdaQueryWrapper<DeviceMaintenanceRecord>().eq(DeviceMaintenanceRecord::getDeviceId, id))
                + riskAlertMapper.selectCount(new LambdaQueryWrapper<DeviceRiskAlert>().eq(DeviceRiskAlert::getDeviceId, id))
                + alertRecordMapper.selectCount(new LambdaQueryWrapper<AlertRecord>().eq(AlertRecord::getDeviceId, id))
                + riskFeedbackMapper.selectCount(new LambdaQueryWrapper<RiskFeedback>().eq(RiskFeedback::getDeviceId, id));
        if (related > 0) {
            throw new BusinessException("该设备存在遥测、告警、维保或风险等历史记录，禁止删除；如设备退出使用请将状态改为停用或报废");
        }
        deviceMapper.deleteById(id);
        dashboardService.evictCache();
    }

    public byte[] qrCode(Long id) {
        Device device = deviceMapper.selectById(id);
        if (device == null) {
            throw new BusinessException("设备不存在");
        }
        try {
            Map<EncodeHintType, Object> hints = new EnumMap<>(EncodeHintType.class);
            hints.put(EncodeHintType.CHARACTER_SET, "UTF-8");
            hints.put(EncodeHintType.MARGIN, 1);
            BitMatrix matrix = new MultiFormatWriter().encode(device.getDeviceNo(), BarcodeFormat.QR_CODE, 320, 320, hints);
            BufferedImage image = MatrixToImageWriter.toBufferedImage(matrix);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            ImageIO.write(image, "png", out);
            return out.toByteArray();
        } catch (Exception e) {
            throw new BusinessException("二维码生成失败：" + e.getMessage());
        }
    }

    public Map<Long, Device> mapByIds(List<Long> ids) {
        if (ids == null || ids.isEmpty()) {
            return Map.of();
        }
        return deviceMapper.selectBatchIds(ids).stream().collect(Collectors.toMap(Device::getId, Function.identity()));
    }
}