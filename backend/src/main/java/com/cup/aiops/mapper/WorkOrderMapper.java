package com.cup.aiops.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.cup.aiops.entity.WorkOrder;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

public interface WorkOrderMapper extends BaseMapper<WorkOrder> {

    /** 取当天工单号最大序号（WO+yyyyMMdd 共 10 位前缀，序号从第 11 位起），避免中间删除导致重号 */
    @Select("SELECT COALESCE(MAX(CAST(SUBSTRING(order_no, 11) AS UNSIGNED)), 0) FROM work_order WHERE order_no LIKE CONCAT(#{prefix}, '%')")
    long maxOrderSeq(@Param("prefix") String prefix);
}