# -*- coding: utf-8 -*-
"""
扩规模压测数据生成脚本（在种子库 20 设备 / 53 工单基础上追加，不删除种子数据）
用法：
  python -X utf8 scripts/scale_seed.py --devices 200 --orders 530
生成后请运行 perf_test（PERF_TAG=scaled），压测完用备份 SQL 恢复种子库（见 docs/07 §扩规模）。
说明：
  - 追加设备 id 从当前 MAX(id)+1 开始，编号按类别续号（如 DEV-KY-004）；
  - 追加设备指标按同类别种子设备模板加 ±10% 抖动，约 5% 注入振动/温度异常值以触发预警；
  - 追加工单 id 从当前 MAX(id)+1 开始，order_no 沿用 WO+日期+3 位序号并按当日已有最大序号续号；
  - 仅新增，不修改种子行。
"""
import argparse
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pymysql

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import seed_extra as se  # noqa: E402

DB = dict(host="127.0.0.1", port=3307, user="root", password="", database="ai_ops", charset="utf8mb4")
random.seed(20261224)

# 类别 -> 名称前缀/型号/命名后缀
CAT_META = {
    1: ("空压机", ["GA160"], "{n}号空压机"),
    2: ("数控机床", ["CK6150", "VMC850"], None),
    3: ("离心泵", ["IS100-80-160"], "{n}号离心泵"),
    4: ("皮带输送机", ["TD75 B800"], "{n}号皮带输送机"),
    5: ("注塑机", ["MA1600"], "{n}号注塑机"),
    6: ("冷却设备", ["LF-80", "YCWS-120"], None),
    7: ("焊接机器人", ["KR6"], "{n}号焊接机器人"),
    8: ("低压配电柜", ["GGD"], "{n}号低压配电柜"),
    9: ("布袋除尘器", ["DMC-120"], "{n}号布袋除尘器"),
}
CAT_TEMPLATE_DEVICE = {1: 1, 2: 4, 3: 8, 4: 10, 5: 12, 6: 14, 7: 16, 8: 17, 9: 19}


def scale_devices(cur, target_devices):
    cur.execute("SELECT id, category_id, device_no, name, model, location FROM device ORDER BY id")
    rows = cur.fetchall()
    cur_devices = len(rows)
    add = max(0, target_devices - cur_devices)
    if add == 0:
        print(f"device: 当前 {cur_devices} 台，无需追加")
        return []
    # 每类别已有最大编号与位置集合
    max_seq, locations, cat_ids = {}, {}, {}
    global_seq = max(r[0] for r in rows)
    for (did, cid, no, name, model, loc) in rows:
        cid = int(cid)
        cat_ids.setdefault(cid, []).append(int(did))
        locations.setdefault(cid, []).append(loc or "厂区")
        parts = no.split("-")
        try:
            max_seq[cid] = max(max_seq.get(cid, 0), int(parts[-1]))
        except Exception:
            max_seq[cid] = max_seq.get(cid, 0)
    cats = sorted(cat_ids.keys())
    new_rows = []
    for i in range(add):
        global_seq += 1
        cid = cats[i % len(cats)] if i < len(cats) * 2 else random.choice(cats)
        max_seq[cid] = max_seq.get(cid, 0) + 1
        seq = max_seq[cid]
        prefix = next((r[2].split("-")[1] for r in rows if int(r[1]) == cid), "XX")
        name_base, models, name_fmt = CAT_META[cid]
        if cid == 2:
            model = random.choice(models)
            name = f"{seq}号" + ("数控车床" if model == "CK6150" else "数控铣床")
        elif cid == 6:
            model = random.choice(models)
            name = f"{seq}号" + ("冷却塔风机" if model == "LF-80" else "冷水机组")
        else:
            model = models[0]
            name = name_fmt.format(n=seq)
        dev_no = f"DEV-{prefix}-{seq:03d}"
        loc = random.choice(locations[cid])
        r = random.random()
        status = "正常" if r < 0.90 else ("维修中" if r < 0.95 else "停用")
        run_hours = random.randint(1500, 15000)
        new_rows.append((global_seq, dev_no, name, cid, model, "模拟厂商", loc, status,
                         2024 + random.randint(0, 1), random.randint(1, 12), random.randint(1, 28),
                         run_hours, random.choice([30, 60, 90, 180]), "2026-11-20", dev_no, "扩规模压测模拟设备"))
    cur.executemany(
        "INSERT INTO device (id, device_no, name, category_id, model, manufacturer, location, status, "
        "purchase_date, run_hours, maintenance_cycle_days, last_maintenance_date, qr_code, remark) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s, MAKEDATE(%s, 1) + INTERVAL %s MONTH + INTERVAL (%s-1) DAY, %s,%s,%s,%s,%s)",
        new_rows)
    # 设备指标
    metric_rows = []
    ts = datetime(2026, 12, 22, 10, 0, 0)
    for (did, cid) in [(r[0], r[3]) for r in new_rows]:
        tpl = se.DEVICE_METRICS[CAT_TEMPLATE_DEVICE[cid]]
        for key, mname, val, unit in tpl:
            v = float(val)
            if key == "run_hours":
                v = float(random.randint(1500, 15000))
            elif key in ("vibration", "bearing_temp", "exhaust_temp", "oil_temp", "motor_temp", "gearbox_temp", "outlet_pressure", "oil_pressure"):
                v = round(v * random.uniform(0.88, 1.08), 2)
            elif key == "phase_temp":
                v = round(v * random.uniform(0.88, 1.05), 1)
            else:
                v = round(v * random.uniform(0.92, 1.06), 2)
            if key == "vibration" and random.random() < 0.05:
                v = round(random.uniform(5.2, 8.8), 1)
            if key in ("bearing_temp", "exhaust_temp", "oil_temp") and random.random() < 0.04:
                v = round(v * 1.12, 1)
            metric_rows.append((did, key, mname, v, unit, ts))
    cur.executemany(
        "INSERT INTO device_metric (device_id, metric_key, metric_name, metric_value, unit, collected_at) VALUES (%s,%s,%s,%s,%s,%s)",
        metric_rows)
    print(f"device: +{add} -> {target_devices}，device_metric: +{len(metric_rows)}")
    return [r[0] for r in new_rows]


def scale_orders(cur, target_orders):
    cur.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM work_order")
    cur_cnt, max_id = cur.fetchone()
    add = max(0, target_orders - int(cur_cnt))
    if add == 0:
        print(f"work_order: 当前 {cur_cnt} 条，无需追加")
        return
    # 当日已有最大序号
    cur.execute("SELECT order_no FROM work_order")
    seq_by_day = {}
    for (no,) in cur.fetchall():
        try:
            day, seq = no[2:10], int(no[10:])
            seq_by_day[day] = max(seq_by_day.get(day, 0), seq)
        except Exception:
            pass

    cur.execute("SELECT id, category_id, name FROM device ORDER BY id")
    cat_devices = {}
    for did, cid, name in cur.fetchall():
        cat_devices.setdefault(int(cid), []).append((int(did), name))
    cur.execute("SELECT id FROM spare_part")
    part_ids = [int(r[0]) for r in cur.fetchall()]

    def next_order_no(dt):
        day = dt.strftime("%Y%m%d")
        seq_by_day[day] = seq_by_day.get(day, 0) + 1
        return f"WO{day}{seq_by_day[day]:03d}"

    rows, logs, parts_rows = [], [], []
    oid = int(max_id)

    def add_log(o, action, operator_id, detail, dt):
        logs.append((o, action, operator_id, se.USERS.get(operator_id, "系统"), detail, dt))

    # 已归档：占 add 的绝大部分
    active_spec = [("待派单", 8), ("待接单", 10), ("维修中", 15), ("待验收", 10), ("已取消", 2)]
    active_total = sum(c for _, c in active_spec if c <= add)
    while active_total > add:
        active_total = max(0, active_total - 5)
    archived_total = add - active_total
    cats = list(cat_devices.keys())

    start = datetime(2026, 6, 15, 8, 0, 0)
    span_days = 178  # 至 2026-12-10
    for _ in range(archived_total):
        oid += 1
        created = start + timedelta(days=random.randint(0, span_days), hours=random.randint(8, 16), minutes=random.randint(0, 59))
        if created > datetime(2026, 12, 10, 18, 0):
            created = datetime(2026, 12, 10, random.randint(8, 16), 0)
        cid = random.choice(cats)
        dev_id, dev_name = random.choice(cat_devices[cid])
        title, ftype, urgency, desc, result = random.choice(se.TEMPLATES[cid])
        desc = desc.format(v=random.choice([102, 105, 108, 79, 82, 1750, 64, 87, 1820]))
        reporter = random.choice([5, 6])
        engineer = random.choice([3, 4])
        assigned = created + timedelta(minutes=random.randint(8, 40))
        accepted = assigned + timedelta(minutes=random.randint(5, 30))
        completed = accepted + timedelta(hours=random.randint(1, 5), minutes=random.randint(0, 50))
        archived = completed + timedelta(minutes=random.randint(15, 90))
        hours = round(random.uniform(1.0, 4.5), 1)
        rows.append((oid, next_order_no(created), title, desc, dev_id, ftype, urgency, "已归档", reporter, engineer,
                     created, assigned, accepted, completed, archived, result, hours, None))
        add_log(oid, "CREATE", reporter, f"上报故障：{title}", created)
        add_log(oid, "ASSIGN", 2, f"派单给 {se.USERS[engineer]}", assigned)
        add_log(oid, "ACCEPT", engineer, "维修工程师已接单", accepted)
        add_log(oid, "COMPLETE", engineer, "维修完成，提交验收", completed)
        add_log(oid, "ARCHIVE", random.choice([1, 2]), "验收通过，工单归档", archived)
        if random.random() < 0.65:
            for pid in random.sample(se.PARTS_BY_CAT[cid], k=min(len(se.PARTS_BY_CAT[cid]), random.randint(1, 2))):
                parts_rows.append((oid, pid, "", random.randint(1, 2), 0))

    # 在办状态
    base_active = datetime(2026, 12, 18, 8, 0, 0)
    for status, cnt in active_spec:
        left = cnt
        while active_total > 0 and left > 0:
            left -= 1
            active_total -= 1
            oid += 1
            cid = random.choice(cats)
            dev_id, dev_name = random.choice(cat_devices[cid])
            title, ftype, urgency, desc, result = random.choice(se.TEMPLATES[cid])
            desc = desc.format(v=random.choice([102, 105, 108, 79, 82, 1750, 64, 87]))
            created = base_active + timedelta(days=random.randint(0, 4), hours=random.randint(0, 8), minutes=random.randint(0, 59))
            reporter = random.choice([5, 6])
            assignee = None
            assigned = accepted = completed = archived = None
            if status != "待派单":
                assignee = random.choice([3, 4]) if status != "待接单" else random.choice([3, 4])
                assigned = created + timedelta(minutes=random.randint(8, 40))
            if status in ("维修中", "待验收"):
                accepted = assigned + timedelta(minutes=random.randint(5, 30))
            if status == "待验收":
                completed = accepted + timedelta(hours=random.randint(1, 4))
            if status == "已取消":
                assignee = None
                assigned = None
            rows.append((oid, next_order_no(created), title, desc, dev_id, ftype, urgency, status, reporter, assignee,
                         created, assigned, accepted, completed, archived, result if status == "待验收" else None,
                         2.0 if status == "待验收" else None,
                         "设备已停用，重复报修" if status == "已取消" else None))
            add_log(oid, "CREATE", reporter, f"上报故障：{title}", created)
            if status == "待接单":
                add_log(oid, "ASSIGN", 2, f"派单给 {se.USERS[assignee]}", assigned)
            elif status == "维修中":
                add_log(oid, "ASSIGN", 2, f"派单给 {se.USERS[assignee]}", assigned)
                add_log(oid, "ACCEPT", assignee, "维修工程师已接单", accepted)
            elif status == "待验收":
                add_log(oid, "ASSIGN", 2, f"派单给 {se.USERS[assignee]}", assigned)
                add_log(oid, "ACCEPT", assignee, "维修工程师已接单", accepted)
                add_log(oid, "COMPLETE", assignee, "维修完成，提交验收", completed)
            elif status == "已取消":
                add_log(oid, "CANCEL", 2, "设备已停用，重复报修，取消工单", created + timedelta(minutes=30))

    cur.executemany(
        "INSERT INTO work_order (id, order_no, title, description, device_id, fault_type, urgency, status, reporter_id, "
        "assignee_id, created_at, assigned_at, accepted_at, completed_at, archived_at, repair_result, repair_hours, cancel_reason) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
    cur.executemany(
        "INSERT INTO work_order_log (order_id, action, operator_id, operator_name, detail, created_at) VALUES (%s,%s,%s,%s,%s,%s)", logs)
    cur.execute("SELECT id, name FROM spare_part")
    part_map = {int(pid): name for pid, name in cur.fetchall()}
    price_map = {1: 260, 2: 680, 3: 420, 4: 85, 5: 230, 6: 120, 7: 65, 8: 150, 9: 90, 10: 110, 11: 45, 12: 80}
    fixed_parts = [(o, p, part_map.get(p, "备件"), q, price_map.get(p, 50)) for (o, p, _, q, _) in parts_rows]
    cur.executemany(
        "INSERT INTO work_order_part (order_id, part_id, part_name, quantity, unit_price) VALUES (%s,%s,%s,%s,%s)", fixed_parts)
    print(f"work_order: +{len(rows)} -> {int(cur_cnt) + len(rows)}，work_order_log: +{len(logs)}，work_order_part: +{len(fixed_parts)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--devices", type=int, default=200)
    ap.add_argument("--orders", type=int, default=530)
    args = ap.parse_args()
    conn = pymysql.connect(**DB, autocommit=False)
    try:
        cur = conn.cursor()
        scale_devices(cur, args.devices)
        scale_orders(cur, args.orders)
        conn.commit()
        cur.execute("SELECT COUNT(*) FROM device")
        d = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM work_order")
        o = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM device_metric")
        m = cur.fetchone()[0]
        print(f"scale done: device={d} work_order={o} device_metric={m}")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()