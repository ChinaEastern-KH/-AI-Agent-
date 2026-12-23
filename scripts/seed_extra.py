# -*- coding: utf-8 -*-
"""
补充种子数据：
  1. knowledge_doc：读取 knowledge_base/*.md 写入知识文档表（切片与向量化由 AI 服务完成）
  2. device_metric：为每台设备生成运行参数（部分设备带异常值，供混合检索演示）
  3. work_order / work_order_log / work_order_part：生成约 50 条历史与在办工单
运行前提：schema.sql 与 seed_base.sql 已导入，MySQL 在 127.0.0.1:3307
"""
import os
import random
import re
from datetime import datetime, timedelta
from pathlib import Path

import pymysql

BASE_DIR = Path(__file__).resolve().parent.parent
DB = dict(host=os.getenv("DB_HOST", "127.0.0.1"), port=int(os.getenv("DB_PORT", "3307")),
          user=os.getenv("DB_USER", "root"), password=os.getenv("DB_PASSWORD", ""),
          database=os.getenv("DB_NAME", "ai_ops"), charset="utf8mb4")

random.seed(20261223)
NOW = datetime(2026, 12, 22, 18, 0, 0)


def load_knowledge_docs():
    docs = []
    kb_dir = BASE_DIR / "knowledge_base"
    for fp in sorted(kb_dir.glob("*.md")):
        text = fp.read_text(encoding="utf-8")
        title, source_type = fp.stem, "设备手册"
        body = text
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
        if m:
            meta = {}
            for line in m.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            title = meta.get("title", title)
            source_type = meta.get("source_type", source_type)
            body = text[m.end():].strip()
        docs.append((title, source_type, fp.name, body))
    return docs


DEVICE_METRICS = {
    # device_id: [(key, name, value, unit)]
    1: [("vibration", "振动烈度", 5.2, "mm/s"), ("exhaust_temp", "排气温度", 96, "℃"), ("oil_pressure", "油压", 0.32, "MPa"), ("current", "运行电流", 268, "A"), ("run_hours", "累计运行小时", 12480, "h")],
    2: [("vibration", "振动烈度", 2.8, "mm/s"), ("exhaust_temp", "排气温度", 86, "℃"), ("oil_pressure", "油压", 0.36, "MPa"), ("current", "运行电流", 255, "A"), ("run_hours", "累计运行小时", 11960, "h")],
    3: [("vibration", "振动烈度", 8.6, "mm/s"), ("exhaust_temp", "排气温度", 108, "℃"), ("oil_pressure", "油压", 0.18, "MPa"), ("current", "运行电流", 289, "A"), ("run_hours", "累计运行小时", 13120, "h")],
    4: [("vibration", "主轴振动", 2.1, "mm/s"), ("bearing_temp", "主轴温度", 58, "℃"), ("current", "主轴电流", 42, "A"), ("run_hours", "累计运行小时", 8650, "h")],
    5: [("vibration", "主轴振动", 3.4, "mm/s"), ("bearing_temp", "主轴温度", 66, "℃"), ("current", "主轴电流", 48, "A"), ("run_hours", "累计运行小时", 8420, "h")],
    6: [("vibration", "主轴振动", 2.6, "mm/s"), ("bearing_temp", "主轴温度", 61, "℃"), ("current", "主轴电流", 39, "A"), ("run_hours", "累计运行小时", 7210, "h")],
    7: [("vibration", "主轴振动", 0, "mm/s"), ("bearing_temp", "主轴温度", 26, "℃"), ("current", "主轴电流", 0, "A"), ("run_hours", "累计运行小时", 6980, "h")],
    8: [("vibration", "振动烈度", 3.1, "mm/s"), ("bearing_temp", "轴承温度", 62, "℃"), ("outlet_pressure", "出口压力", 0.31, "MPa"), ("current", "运行电流", 36, "A")],
    9: [("vibration", "振动烈度", 7.9, "mm/s"), ("bearing_temp", "轴承温度", 86, "℃"), ("outlet_pressure", "出口压力", 0.21, "MPa"), ("current", "运行电流", 42, "A")],
    10: [("vibration", "振动烈度", 3.8, "mm/s"), ("motor_temp", "电机温度", 64, "℃"), ("current", "运行电流", 16, "A"), ("run_hours", "累计运行小时", 10850, "h")],
    11: [("vibration", "振动烈度", 3.2, "mm/s"), ("motor_temp", "电机温度", 59, "℃"), ("current", "运行电流", 15, "A"), ("run_hours", "累计运行小时", 10510, "h")],
    12: [("oil_temp", "液压油温", 62, "℃"), ("system_pressure", "系统压力", 15.6, "MPa"), ("current", "油泵电流", 44, "A"), ("run_hours", "累计运行小时", 9420, "h")],
    13: [("oil_temp", "液压油温", 51, "℃"), ("system_pressure", "系统压力", 14.8, "MPa"), ("current", "油泵电流", 40, "A"), ("run_hours", "累计运行小时", 9100, "h")],
    14: [("vibration", "振动烈度", 6.8, "mm/s"), ("bearing_temp", "轴承温度", 78, "℃"), ("gearbox_temp", "减速机温度", 72, "℃"), ("current", "运行电流", 21, "A")],
    15: [("vibration", "振动烈度", 3.6, "mm/s"), ("bearing_temp", "轴承温度", 60, "℃"), ("gearbox_temp", "减速机温度", 58, "℃"), ("current", "运行电流", 19, "A")],
    16: [("aixs_current", "J3轴电流", 6.2, "A"), ("joint_temp", "J3关节温度", 42, "℃"), ("run_hours", "累计运行小时", 5120, "h")],
    17: [("phase_temp", "A相母排温度", 78, "℃"), ("load_current", "出线电流", 420, "A"), ("cabinet_temp", "柜内温度", 41, "℃")],
    18: [("chilled_temp", "冷冻水出水温度", 7.2, "℃"), ("cond_pressure", "冷凝压力", 1.42, "MPa"), ("current", "压缩机电流", 186, "A"), ("run_hours", "累计运行小时", 12040, "h")],
    19: [("differential_pressure", "进出口压差", 1750, "Pa"), ("fan_current", "引风机电流", 22, "A"), ("run_hours", "累计运行小时", 7650, "h")],
    20: [("chilled_temp", "冷冻水出水温度", 7.4, "℃"), ("cond_pressure", "冷凝压力", 1.68, "MPa"), ("current", "压缩机电流", 192, "A"), ("run_hours", "累计运行小时", 11780, "h")],
}

# 故障模板：category_id -> [(标题, 故障类型, 紧急程度, 描述, 维修结果)]
TEMPLATES = {
    1: [
        ("空压机排气温度高报警", "温度异常", "中", "排气温度显示 {v}℃ 并触发高温报警，机组停机。", "清洗冷却器翅片，补充螺杆机专用润滑油，更换油过滤器滤芯，空载运行 15 分钟温度回落至 88℃。"),
        ("空压机异响并漏油", "异响漏油", "高", "机组运行时有周期性金属异响，油气桶底部有油渍，振动 {v}mm/s。", "疏通回油管，更换油封和油气分离器滤芯，补充润滑油，试运行无异响。"),
        ("空压机压力不足", "压力不足", "中", "加载后压力只能升到 0.55MPa，压力建立缓慢。", "更换空气滤清器滤芯，清洗进气阀电磁阀，压力恢复至 0.78MPa。"),
    ],
    2: [
        ("数控车床主轴异响", "主轴异响", "中", "主轴高速旋转时有嗡嗡声，工件表面粗糙度变差，主轴温度 {v}℃。", "调整主轴皮带张紧度，补充主轴润滑脂，更换三角皮带，试切合格。"),
        ("数控铣床伺服过载报警", "伺服报警", "高", "X 轴移动时报 SV-401 伺服过载，滑台阻力偏大。", "清理导轨铁屑，疏通润滑油路，更换导轨油，报警复位。"),
        ("数控车床加工尺寸超差", "加工精度", "低", "批量加工外圆尺寸超差 0.05mm。", "更换刀片并重新对刀，检测反向间隙并补偿，首件检验合格。"),
    ],
    3: [
        ("离心泵机械密封泄漏", "密封泄漏", "中", "泵体轴封处滴漏严重，地面积水。", "更换机械密封和 O 形圈，重新找正联轴器，滴漏消失。"),
        ("离心泵轴承过热", "轴承过热", "高", "轴承座温度 {v}℃，伴有轻微噪声。", "更换深沟球轴承，加注锂基润滑脂，重新找正，温度降至 58℃。"),
        ("离心泵流量不足", "流量不足", "中", "出口压力偏低，流量不足，泵体有汽蚀声。", "清理进口滤网和叶轮，排尽泵内空气，流量恢复正常。"),
    ],
    4: [
        ("皮带输送机跑偏", "跑偏", "中", "重载时输送带向右侧跑偏并撒料。", "校正托辊架，调整落料挡板，更换损坏托辊，试运行一个班次无跑偏。"),
        ("皮带输送机打滑", "打滑", "高", "启动后皮带打滑冒烟。", "调整张紧螺杆，清理滚筒表面油污，打滑消除。"),
        ("输送机托辊异响", "托辊异响", "低", "尾部托辊转动不灵活并有异响。", "更换托辊 2 根，清理缠绕物。"),
    ],
    5: [
        ("注塑机液压油温过高", "油温过高", "中", "油温 {v}℃ 报警，保压时压力波动。", "清洗冷却器，更换液压油滤芯，补充 46 号抗磨液压油，油温回落至 48℃。"),
        ("注塑机锁模爬行", "锁模故障", "中", "锁模动作缓慢并出现爬行。", "清洗比例阀，补充导轨润滑油，更换液压滤芯。"),
        ("注塑机喷嘴堵塞", "喷嘴堵塞", "低", "射胶压力升高，产品缺料。", "清理喷嘴积碳，检查加热圈温度，恢复正常生产。"),
    ],
    6: [
        ("冷却塔风机振动大", "振动大", "高", "振动烈度 {v}mm/s，塔体有明显抖动。", "清洗叶片并校正角度，紧固地脚螺栓，更换三角皮带，复测振动 3.1mm/s。"),
        ("冷水机组高压报警", "高压报警", "中", "冷凝压力偏高报警，冷却水温偏高。", "清洗冷却塔布水器和填料，清洗冷凝器，报警消除。"),
        ("冷却塔风机皮带打滑", "皮带故障", "低", "风机风量下降，皮带打滑。", "更换三角皮带，调整张紧度。"),
    ],
    7: [
        ("焊接机器人关节异响", "关节异响", "中", "J3 关节转动有异响，定位偏差。", "补充关节润滑脂，检查减速机间隙，试运行正常。"),
        ("焊接机器人焊枪碰撞报警", "碰撞报警", "低", "焊接过程中焊枪碰撞报警停机。", "重新校准 TCP，检查清枪站位置，恢复正常。"),
    ],
    8: [
        ("低压配电柜温度偏高", "电柜过热", "高", "A 相母排测温 {v}℃，超过警戒值。", "紧固母排螺栓，清理电柜滤网，更换散热风扇，复测 46℃。"),
        ("配电柜断路器跳闸", "跳闸", "高", "3 号出线回路断路器跳闸。", "排查线路绝缘和负载，复位断路器，送电正常。"),
    ],
    9: [
        ("布袋除尘器压差高", "压差异常", "中", "进出口压差 {v}Pa，吸力不足。", "更换脉冲阀膜片，离线清灰并更换破损滤袋，压差降至 900Pa。"),
        ("除尘器风机异响", "风机异响", "低", "引风机运行有异响。", "更换风机轴承，加注润滑脂。"),
    ],
}

PARTS_BY_CAT = {1: [1, 2, 3], 2: [4, 7], 3: [4, 5], 4: [6, 7], 5: [8], 6: [4, 7], 7: [4, 11], 8: [9, 12], 9: [6, 11]}

USERS = {1: "系统管理员", 2: "李建国", 3: "王强", 4: "赵敏", 5: "张伟", 6: "刘洋"}


def generate_orders(conn, devices):
    cur = conn.cursor()
    cur.execute("SELECT id, category_id, name FROM device ORDER BY id")
    dev_rows = cur.fetchall()
    cat_devices = {}
    for did, cid, name in dev_rows:
        cat_devices.setdefault(int(cid), []).append((int(did), name))

    rows, logs, parts_rows = [], [], []
    seq_by_day = {}
    order_id = 0

    def next_order_no(dt):
        day = dt.strftime("%Y%m%d")
        seq_by_day[day] = seq_by_day.get(day, 0) + 1
        return f"WO{day}{seq_by_day[day]:03d}"

    def add_log(oid, action, operator_id, detail, dt):
        logs.append((oid, action, operator_id, USERS.get(operator_id), detail, dt))

    # ---- 历史已归档工单 42 条 ----
    start = datetime(2026, 8, 5, 8, 0, 0)
    for i in range(42):
        day_offset = random.randint(0, 128)
        created = start + timedelta(days=day_offset, hours=random.randint(0, 8), minutes=random.randint(0, 59))
        if created > datetime(2026, 12, 10, 18, 0):
            created = datetime(2026, 12, 10, random.randint(8, 16), 0)
        cid = random.choice(list(cat_devices.keys()))
        dev_id, dev_name = random.choice(cat_devices[cid])
        title, ftype, urgency, desc, result = random.choice(TEMPLATES[cid])
        desc = desc.format(v=random.choice([102, 105, 108, 79, 82, 1750, 82, 64, 87]))
        reporter = random.choice([5, 6])
        engineer = random.choice([3, 4])
        assigned = created + timedelta(minutes=random.randint(8, 40))
        accepted = assigned + timedelta(minutes=random.randint(5, 30))
        completed = accepted + timedelta(hours=random.randint(1, 5), minutes=random.randint(0, 50))
        archived = completed + timedelta(minutes=random.randint(15, 90))
        oid = i + 1
        order_id = oid
        order_no = next_order_no(created)
        hours = round(random.uniform(1.0, 4.5), 1)
        rows.append((oid, order_no, title, desc, dev_id, ftype, urgency, "已归档", reporter, engineer,
                     created, assigned, accepted, completed, archived, result, hours, None))
        add_log(oid, "CREATE", reporter, f"上报故障：{title}", created)
        add_log(oid, "ASSIGN", 2, f"派单给 {USERS[engineer]}", assigned)
        add_log(oid, "ACCEPT", engineer, "维修工程师已接单", accepted)
        add_log(oid, "COMPLETE", engineer, "维修完成，提交验收", completed)
        add_log(oid, "ARCHIVE", random.choice([1, 2]), "验收通过，工单归档", archived)
        if random.random() < 0.65:
            for pid in random.sample(PARTS_BY_CAT[cid], k=min(len(PARTS_BY_CAT[cid]), random.randint(1, 2))):
                qty = random.randint(1, 2)
                parts_rows.append((oid, pid, "", qty, 0))

    # ---- 在办工单 ----
    active = [
        # title, device_id, fault_type, urgency, status, reporter, assignee, created, desc, result
        ("3号空压机异响并漏油", 3, "异响漏油", "高", "待派单", 5, None, datetime(2026, 12, 22, 8, 15),
         "3号空压机运行时有金属异响，油气桶底部有油渍，振动偏大。", None),
        ("1号冷却塔风机振动大", 14, "振动大", "高", "待派单", 6, None, datetime(2026, 12, 22, 9, 5),
         "冷却塔风机运行晃动明显，塔体抖动，振动烈度约 6.8mm/s。", None),
        ("2号离心泵机械密封泄漏", 9, "密封泄漏", "中", "待派单", 5, None, datetime(2026, 12, 22, 10, 20),
         "2号离心泵轴封处滴漏严重，地面有积水。", None),
        ("1号空压机排气温度高", 1, "温度异常", "高", "待接单", 6, 3, datetime(2026, 12, 22, 9, 10),
         "1号空压机排气温度 96℃ 偏高并接近报警值。", None),
        ("2号注塑机锁模爬行", 13, "锁模故障", "中", "待接单", 5, 4, datetime(2026, 12, 22, 11, 0),
         "2号注塑机锁模动作缓慢，有爬行现象。", None),
        ("3号空压机排气温度高报警", 3, "温度异常", "高", "维修中", 6, 3, datetime(2026, 12, 21, 15, 30),
         "3号空压机排气温度 108℃ 报警停机，冷却水回水温度偏高。", None),
        ("2号离心泵轴承过热", 9, "轴承过热", "高", "维修中", 5, 4, datetime(2026, 12, 21, 16, 10),
         "2号离心泵轴承座温度 86℃，伴有噪声。", None),
        ("1号皮带输送机跑偏", 10, "跑偏", "中", "维修中", 6, 3, datetime(2026, 12, 22, 8, 40),
         "1号皮带输送机重载时输送带向右跑偏并撒料。", None),
        ("2号数控车床主轴异响", 5, "主轴异响", "中", "待验收", 5, 3, datetime(2026, 12, 22, 8, 0),
         "2号数控车床主轴高速旋转时有嗡嗡声，表面粗糙度变差。", "调整主轴皮带张紧度，补充主轴润滑脂，更换三角皮带，试切合格。"),
        ("1号注塑机液压油温过高", 12, "油温过高", "中", "待验收", 6, 4, datetime(2026, 12, 22, 8, 30),
         "1号注塑机油温 62℃ 报警，保压压力波动。", "清洗冷却器，更换液压油滤芯，补充 46 号抗磨液压油，油温回落至 48℃。"),
        ("2号数控铣床伺服报警（重复报修）", 7, "伺服报警", "低", "已取消", 5, None, datetime(2026, 12, 20, 14, 0),
         "2号数控铣床报 SV-401，该设备已停用待大修。", None),
    ]
    for (title, dev_id, ftype, urgency, status, reporter, assignee, created, desc, result) in active:
        order_id += 1
        oid = order_id
        order_no = next_order_no(created)
        assigned = created + timedelta(minutes=12) if assignee or status in ("待接单", "维修中", "待验收", "已归档") else None
        accepted = assigned + timedelta(minutes=15) if status in ("维修中", "待验收") else None
        completed = accepted + timedelta(hours=2) if status == "待验收" else None
        archived = None
        if status == "已取消":
            assigned = None
        rows.append((oid, order_no, title, desc, dev_id, ftype, urgency, status, reporter, assignee,
                     created, assigned, accepted, completed, archived, result, 2.0 if result else None,
                     "设备已停用，重复报修" if status == "已取消" else None))
        add_log(oid, "CREATE", reporter, f"上报故障：{title}", created)
        if status == "待接单":
            add_log(oid, "ASSIGN", 2, f"派单给 {USERS[assignee]}", assigned)
        elif status == "维修中":
            add_log(oid, "ASSIGN", 2, f"派单给 {USERS[assignee]}", assigned)
            add_log(oid, "ACCEPT", assignee, "维修工程师已接单", accepted)
        elif status == "待验收":
            add_log(oid, "ASSIGN", 2, f"派单给 {USERS[assignee]}", assigned)
            add_log(oid, "ACCEPT", assignee, "维修工程师已接单", accepted)
            add_log(oid, "COMPLETE", assignee, "维修完成，提交验收", completed)
        elif status == "已取消":
            add_log(oid, "CANCEL", 2, "设备已停用，重复报修，取消工单", created + timedelta(minutes=30))

    # 写入
    cur.execute("TRUNCATE TABLE work_order")
    cur.execute("TRUNCATE TABLE work_order_log")
    cur.execute("TRUNCATE TABLE work_order_part")
    cur.executemany(
        "INSERT INTO work_order (id, order_no, title, description, device_id, fault_type, urgency, status, reporter_id, "
        "assignee_id, created_at, assigned_at, accepted_at, completed_at, archived_at, repair_result, repair_hours, cancel_reason) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
    cur.executemany(
        "INSERT INTO work_order_log (order_id, action, operator_id, operator_name, detail, created_at) VALUES (%s,%s,%s,%s,%s,%s)", logs)

    # 补充备件名称与单价
    cur.execute("SELECT id, name FROM spare_part")
    part_map = {int(pid): name for pid, name in cur.fetchall()}
    price_map = {1: 260, 2: 680, 3: 420, 4: 85, 5: 230, 6: 120, 7: 65, 8: 150, 9: 90, 10: 110, 11: 45, 12: 80}
    fixed_parts = []
    for (oid, pid, _, qty, _) in parts_rows:
        fixed_parts.append((oid, pid, part_map.get(pid, "备件"), qty, price_map.get(pid, 50)))
    cur.executemany(
        "INSERT INTO work_order_part (order_id, part_id, part_name, quantity, unit_price) VALUES (%s,%s,%s,%s,%s)", fixed_parts)

    conn.commit()
    print(f"work_order: {len(rows)}, work_order_log: {len(logs)}, work_order_part: {len(fixed_parts)}")


def main():
    conn = pymysql.connect(**DB, autocommit=False)
    cur = conn.cursor()

    # 知识文档
    cur.execute("TRUNCATE TABLE knowledge_doc")
    cur.execute("TRUNCATE TABLE knowledge_chunk")
    docs = load_knowledge_docs()
    cur.executemany(
        "INSERT INTO knowledge_doc (title, source_type, file_name, content, chunk_count, indexed) VALUES (%s,%s,%s,%s,0,0)", docs)
    print(f"knowledge_doc: {len(docs)}")

    # 设备指标
    cur.execute("TRUNCATE TABLE device_metric")
    metric_rows = []
    ts = datetime(2026, 12, 22, 10, 0, 0)
    for did, items in DEVICE_METRICS.items():
        for key, name, val, unit in items:
            metric_rows.append((did, key, name, val, unit, ts))
    cur.executemany(
        "INSERT INTO device_metric (device_id, metric_key, metric_name, metric_value, unit, collected_at) VALUES (%s,%s,%s,%s,%s,%s)", metric_rows)
    print(f"device_metric: {len(metric_rows)}")

    # 清理 AI 对话
    cur.execute("TRUNCATE TABLE ai_message")
    cur.execute("TRUNCATE TABLE ai_conversation")

    conn.commit()
    generate_orders(conn, None)
    conn.close()
    print("seed_extra done.")


if __name__ == "__main__":
    main()