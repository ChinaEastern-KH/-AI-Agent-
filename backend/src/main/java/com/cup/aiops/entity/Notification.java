package com.cup.aiops.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 统一通知中心消息：SLA 超时升级、风险提醒、维保提醒、系统消息等统一落库，按用户已读/未读管理。
 */
@Data
@TableName("notification")
public class Notification {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private String userName;
    private String title;
    private String content;
    private String type;
    private String level;
    private String bizType;
    private Long bizId;
    private String link;
    private String dedupKey;
    private String status;
    private LocalDateTime createdAt;
    private LocalDateTime readAt;
}
