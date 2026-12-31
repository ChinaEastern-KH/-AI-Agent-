package com.cup.aiops.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.cup.aiops.common.BusinessException;
import com.cup.aiops.entity.OnCallSchedule;
import com.cup.aiops.entity.SysUser;
import com.cup.aiops.mapper.OnCallScheduleMapper;
import com.cup.aiops.mapper.SysUserMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 运维值班管理：按日期 + 班次（白班/夜班/全天）安排值班人，供 SLA 超时升级通知当班人员。
 */
@Service
@RequiredArgsConstructor
public class OnCallService {

    private static final Set<String> SHIFT_TYPES = Set.of("白班", "夜班", "全天");

    private final OnCallScheduleMapper scheduleMapper;
    private final SysUserMapper userMapper;

    public List<OnCallSchedule> list(String from, String to) {
        LocalDate start = StringUtils.hasText(from) ? LocalDate.parse(from) : LocalDate.now();
        LocalDate end = StringUtils.hasText(to) ? LocalDate.parse(to) : start.plusDays(6);
        if (end.isBefore(start)) throw new BusinessException("结束日期不能早于开始日期");
        return scheduleMapper.selectList(new LambdaQueryWrapper<OnCallSchedule>()
                .ge(OnCallSchedule::getShiftDate, start)
                .le(OnCallSchedule::getShiftDate, end)
                .orderByAsc(OnCallSchedule::getShiftDate)
                .orderByAsc(OnCallSchedule::getId));
    }

    public List<OnCallSchedule> todaySchedules() {
        return scheduleMapper.selectList(new LambdaQueryWrapper<OnCallSchedule>()
                .eq(OnCallSchedule::getShiftDate, LocalDate.now())
                .orderByAsc(OnCallSchedule::getId));
    }

    public Map<String, Object> current() {
        LocalDate today = LocalDate.now();
        int hour = LocalDateTime.now().getHour();
        String shift = (hour >= 8 && hour < 20) ? "白班" : "夜班";
        List<OnCallSchedule> all = todaySchedules();
        List<OnCallSchedule> onDuty = new ArrayList<>();
        for (OnCallSchedule s : all) {
            if ("全天".equals(s.getShiftType()) || shift.equals(s.getShiftType())) onDuty.add(s);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("date", today);
        out.put("shiftType", shift);
        out.put("onDuty", onDuty);
        out.put("today", all);
        return out;
    }

    /** 当前正在值班的用户ID（全天或当前班次） */
    public Set<Long> currentOnDutyUserIds() {
        Set<Long> ids = new LinkedHashSet<>();
        try {
            for (OnCallSchedule s : (List<OnCallSchedule>) current().get("onDuty")) {
                if (s.getUserId() != null) ids.add(s.getUserId());
            }
        } catch (Exception ignored) {
        }
        return ids;
    }

    public OnCallSchedule save(Map<String, Object> body) {
        if (body == null) throw new BusinessException("缺少值班信息");
        LocalDate date = parseDate(body.get("shiftDate"));
        if (date == null) throw new BusinessException("请选择值班日期");
        String shift = body.get("shiftType") == null ? "全天" : String.valueOf(body.get("shiftType")).trim();
        if (!SHIFT_TYPES.contains(shift)) throw new BusinessException("班次只能是 白班/夜班/全天");
        Long userId = parseLong(body.get("userId"));
        if (userId == null) throw new BusinessException("请选择值班人员");
        SysUser user = userMapper.selectById(userId);
        if (user == null || user.getStatus() == null || user.getStatus() != 1) throw new BusinessException("值班人员不存在或已停用");

        OnCallSchedule existing = scheduleMapper.selectOne(new LambdaQueryWrapper<OnCallSchedule>()
                .eq(OnCallSchedule::getShiftDate, date).eq(OnCallSchedule::getShiftType, shift).last("LIMIT 1"));
        OnCallSchedule s = existing == null ? new OnCallSchedule() : existing;
        s.setShiftDate(date);
        s.setShiftType(shift);
        s.setUserId(userId);
        s.setUserName(user.getRealName());
        s.setPhone(StringUtils.hasText(user.getPhone()) ? user.getPhone() : (body.get("phone") == null ? null : String.valueOf(body.get("phone"))));
        s.setRemark(body.get("remark") == null ? null : String.valueOf(body.get("remark")));
        s.setUpdatedAt(LocalDateTime.now());
        if (existing == null) {
            s.setCreatedAt(LocalDateTime.now());
            scheduleMapper.insert(s);
        } else {
            scheduleMapper.updateById(s);
        }
        return s;
    }

    public OnCallSchedule update(Long id, Map<String, Object> body) {
        OnCallSchedule s = scheduleMapper.selectById(id);
        if (s == null) throw new BusinessException("值班记录不存在");
        LocalDate date = body.get("shiftDate") == null ? s.getShiftDate() : parseDate(body.get("shiftDate"));
        String shift = body.get("shiftType") == null ? s.getShiftType() : String.valueOf(body.get("shiftType")).trim();
        if (!SHIFT_TYPES.contains(shift)) throw new BusinessException("班次只能是 白班/夜班/全天");
        Long userId = body.get("userId") == null ? s.getUserId() : parseLong(body.get("userId"));
        SysUser user = userMapper.selectById(userId);
        if (user == null || user.getStatus() == null || user.getStatus() != 1) throw new BusinessException("值班人员不存在或已停用");
        // 如果改到已存在的日期+班次槽位，避免唯一键冲突
        OnCallSchedule dup = scheduleMapper.selectOne(new LambdaQueryWrapper<OnCallSchedule>()
                .eq(OnCallSchedule::getShiftDate, date).eq(OnCallSchedule::getShiftType, shift)
                .ne(OnCallSchedule::getId, id).last("LIMIT 1"));
        if (dup != null) throw new BusinessException("该日期班次已安排其他值班人员");
        s.setShiftDate(date);
        s.setShiftType(shift);
        s.setUserId(userId);
        s.setUserName(user.getRealName());
        s.setPhone(StringUtils.hasText(user.getPhone()) ? user.getPhone() : s.getPhone());
        if (body.get("remark") != null) s.setRemark(String.valueOf(body.get("remark")));
        s.setUpdatedAt(LocalDateTime.now());
        scheduleMapper.updateById(s);
        return s;
    }

    public void delete(Long id) {
        OnCallSchedule s = scheduleMapper.selectById(id);
        if (s == null) throw new BusinessException("值班记录不存在");
        scheduleMapper.deleteById(id);
    }

    private LocalDate parseDate(Object v) {
        if (v == null || !StringUtils.hasText(String.valueOf(v))) return null;
        return LocalDate.parse(String.valueOf(v).trim());
    }

    private Long parseLong(Object v) {
        if (v == null || !StringUtils.hasText(String.valueOf(v))) return null;
        try {
            return Long.valueOf(String.valueOf(v).trim());
        } catch (Exception e) {
            throw new BusinessException("参数格式错误：" + v);
        }
    }
}
