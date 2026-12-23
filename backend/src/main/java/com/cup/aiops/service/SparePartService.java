package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.entity.SparePart;
import com.cup.aiops.mapper.SparePartMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.util.List;

@Service
@RequiredArgsConstructor
public class SparePartService {

    private final SparePartMapper partMapper;
    private final DashboardService dashboardService;

    public List<SparePart> list(String keyword, Boolean lowStock) {
        LambdaQueryWrapper<SparePart> qw = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(keyword)) {
            qw.and(w -> w.like(SparePart::getName, keyword).or()
                    .like(SparePart::getPartNo, keyword).or()
                    .like(SparePart::getModel, keyword));
        }
        qw.orderByAsc(SparePart::getId);
        List<SparePart> list = partMapper.selectList(qw);
        if (Boolean.TRUE.equals(lowStock)) {
            list.removeIf(p -> p.getStock() > p.getSafetyStock());
        }
        return list;
    }

    public SparePart create(SparePart part) {
        if (!StringUtils.hasText(part.getPartNo()) || !StringUtils.hasText(part.getName())) {
            throw new BusinessException("备件编码和名称不能为空");
        }
        Long exists = partMapper.selectCount(new LambdaQueryWrapper<SparePart>().eq(SparePart::getPartNo, part.getPartNo()));
        if (exists > 0) {
            throw new BusinessException("备件编码已存在：" + part.getPartNo());
        }
        if (part.getStock() == null) part.setStock(0);
        if (part.getStock() < 0) {
            throw new BusinessException("库存不能为负数");
        }
        if (part.getSafetyStock() == null) part.setSafetyStock(0);
        if (!StringUtils.hasText(part.getUnit())) part.setUnit("件");
        partMapper.insert(part);
        dashboardService.evictCache();
        return part;
    }

    public SparePart update(Long id, SparePart part) {
        SparePart old = partMapper.selectById(id);
        if (old == null) {
            throw new BusinessException("备件不存在");
        }
        Long exists = partMapper.selectCount(new LambdaQueryWrapper<SparePart>()
                .eq(SparePart::getPartNo, part.getPartNo()).ne(SparePart::getId, id));
        if (exists > 0) {
            throw new BusinessException("备件编码已存在：" + part.getPartNo());
        }
        part.setId(id);
        part.setCreatedAt(null);
        part.setUpdatedAt(null);
        partMapper.updateById(part);
        dashboardService.evictCache();
        return partMapper.selectById(id);
    }

    public void delete(Long id) {
        if (partMapper.selectById(id) == null) {
            throw new BusinessException("备件不存在");
        }
        partMapper.deleteById(id);
        dashboardService.evictCache();
    }
}