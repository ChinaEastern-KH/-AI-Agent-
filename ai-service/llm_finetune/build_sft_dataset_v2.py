# -*- coding: utf-8 -*-
"""v2 去模板化、分层平衡 SFT 数据集构造器（离线、零 API 费用）。

目标：从当前知识库（8 篇文档 / 37 切片 / 14 个案例 / 42 条归档工单 / 备件表）
和工厂开源数据中构造约 1000-1500 条结构化运维问答，并完成：
  1) 四段式结构、[1] 引用、数值/备件号落地校验；
  2) 与 v1 20 题、v2 test/dev 评测题做高相似过滤（保留数字/型号，避免把不同设备误判重复）；
  3) 训练样本去重（保留数字/型号差异）与 9:1 分层 train/val；
  4) 分层平衡：故障诊断/手册事实/维护规程为主，工单与案例复用、多跳决策、边界与外部数据按比例；
  5) 生成 25% 抽检清单（CSV）与可复现统计。

输出目录：ai-service/llm_finetune/data_v2/
"""
import argparse
import collections
import csv
import hashlib
import json
import random
import re
import statistics
import sys
import time
import unicodedata
from pathlib import Path

import pymysql

HERE = Path(__file__).resolve().parent
AI_SERVICE_DIR = HERE.parent
PROJECT_ROOT = AI_SERVICE_DIR.parent
sys.path.insert(0, str(HERE))

from build_sft_dataset import (  # noqa: E402
    SYSTEM_PROMPT, SECTION_HEADERS, build_rag_user_input, numeric_grounded,
)
import build_factory_external_dataset as ext_builder  # noqa: E402

OUT_DEFAULT = HERE / "data_v2"
SECTIONS = SECTION_HEADERS
REJECT_WORDS = ["未记载", "未提及", "没有记载", "未说明", "无法依据", "资料不足", "没有相关", "无法判断", "不包含", "未提供", "未收录", "无法读取", "没有实时"]

RULE_DOC_TITLE = "设备点检、润滑与备件管理通用规程"
RULE_SAFETY_CTX = ("[2] 《设备点检、润滑与备件管理通用规程》：\n"
                   "检修前执行停机、断电、挂牌上锁、泄压、置换五项措施；严禁短接急停按钮、安全门开关、限位开关等安全保护装置；"
                   "高温、高压、旋转设备检修必须佩戴防护手套、护目镜，必要时佩戴安全帽。")
RULE_FAULT_LEVELS_CTX = ("[2] 《设备点检、润滑与备件管理通用规程》：\n"
                         "一级（重大）：设备停机影响整条产线，15 分钟内响应，2 小时内到场，4 小时内恢复或给出临时方案；"
                         "二级（较大）：单台设备停机但不影响整体生产，30 分钟内响应，4 小时内到场，24 小时内修复；"
                         "三级（一般）：轻微渗漏、异响、报警，2 小时内响应，48 小时内处理完毕。")
RULE_VIB_CTX = ("[2] 《设备点检、润滑与备件管理通用规程》：\n"
                "专业点检由维修工程师每周执行一次；振动值超过 4.5 mm/s 列为观察对象，超过 7.1 mm/s 必须停机检修；"
                "轴承温度超过 75℃ 需检查润滑和同轴度。")
RULE_MAINT_CTX = ("[2] 《设备点检、润滑与备件管理通用规程》：\n"
                  "日常点检由操作工在班前、班中、班后各执行一次；专业点检由维修工程师每周执行一次；"
                  "备件低于安全库存时库管员应在 3 个工作日内提交采购申请。")

FAULT = "fault_diag"
FACT = "manual_fact"
MAINT = "maintenance"
CASE = "case_reuse"
ORDER = "work_order"
MULTI = "multi_hop"
BOUNDARY = "boundary"
EXT = "external"


# ---------------------------------------------------------------- 基础工具
def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[\s，。？！、；：,.?!;:\"'“”‘’（）()\[\]【】《》<>【】\-—_/\\]+", "", s)


def qgrams(s: str) -> set:
    t = norm_text(s)
    return {t[i:i + 2] for i in range(len(t) - 1)} if len(t) >= 2 else {t}


def qsim(a: str, b: str) -> float:
    A, B = qgrams(a), qgrams(b)
    return len(A & B) / len(A | B) if A and B else 0.0


def clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("。", "；", "，", ";", ","):
        pos = cut.rfind(sep)
        if pos >= limit * 0.55:
            return cut[:pos].rstrip("，；。;,")
    return cut.rstrip("，；。;, ")


def strip_tail(s: str) -> str:
    return re.sub(r"[。；;，,\s]+$", "", (s or "").strip())


def split_items(s: str):
    return [x.strip(" 。；;") for x in re.split(r"[；;\n]+", s or "") if x.strip(" 。；;")]


def cite(txt: str, c: str) -> str:
    txt = strip_tail(txt)
    return f"{txt} {c}" if txt else c


def clip_with_cites(text: str, limit: int) -> str:
    """裁剪正文时保留句末引用编号，避免把 [1] 截掉。"""
    text = strip_tail(text)
    cites = re.findall(r"\[\d+\]", text)
    body = re.sub(r"(?:\s*\[\d+\])+\s*$", "", text)
    body = strip_tail(body)
    res = clip(body, limit)
    tail = " " + "".join(dict.fromkeys(cites)) if cites else ""
    return res + tail


def fit_four(cause, steps, fix, safety, max_len=640):
    caps = [170, 210, 190, 90]
    for _ in range(8):
        parts = [clip_with_cites(cause, caps[0]), clip_with_cites(steps, caps[1]),
                 clip_with_cites(fix, caps[2]), clip_with_cites(safety, caps[3])]
        ans = (f"【故障原因分析】\n- {parts[0]}。\n【排查步骤】\n- {parts[1]}。\n"
               f"【维修建议】\n- {parts[2]}。\n【安全提示】\n- {parts[3]}。")
        if len(ans) <= max_len:
            return ans
        caps = [max(45, int(c * 0.86)) for c in caps]
    return ans[:max_len]


def safe_phrase(style: int, title: str) -> str:
    return [
        f"结合《{title}》，",
        f"按《{title}》说明，",
        f"从《{title}》看，",
        f"手册/规程指出，",
    ][style % 4]


def v2_validate(q, a, context, need_sections=True, need_citation=True, boundary=False):
    if not (8 <= len(q) <= 95):
        return False, "q_len"
    if not (80 <= len(a) <= 660):
        return False, "a_len"
    pos = [a.find(h) for h in SECTIONS]
    if need_sections:
        if any(p < 0 for p in pos):
            return False, "missing_section"
        if pos != sorted(pos):
            return False, "section_order"
    if need_citation and "[1]" not in a:
        return False, "no_citation"
    if not numeric_grounded(a, context):
        return False, "ungrounded_number"
    if boundary and not any(w in a for w in REJECT_WORDS):
        return False, "boundary_not_rejected"
    return True, "ok"


# ---------------------------------------------------------------- KB 读取
def load_env():
    env = {}
    for line in (AI_SERVICE_DIR / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def load_kb():
    env = load_env()
    conn = pymysql.connect(host=env.get("DB_HOST", "127.0.0.1"), port=int(env.get("DB_PORT", "3307")),
                           user=env.get("DB_USER", "root"), password=env.get("DB_PASSWORD", ""),
                           database=env.get("DB_NAME", "ai_ops"), charset="utf8mb4",
                           cursorclass=pymysql.cursors.DictCursor)
    with conn.cursor() as cur:
        cur.execute("SELECT id,title,source_type,content FROM knowledge_doc WHERE tenant_id=1 ORDER BY id")
        docs = list(cur.fetchall())
        cur.execute("SELECT c.id,c.doc_id,c.chunk_index,c.content,d.title FROM knowledge_chunk c JOIN knowledge_doc d ON d.id=c.doc_id WHERE c.tenant_id=1 ORDER BY c.doc_id,c.chunk_index")
        chunks = list(cur.fetchall())
        cur.execute("SELECT id,fault_name,doc_id,chunk_id,cause,solution,evidence FROM knowledge_triple WHERE tenant_id=1 ORDER BY fault_name,id")
        triples = list(cur.fetchall())
        cur.execute("SELECT w.id,w.title,w.fault_type,w.description,w.repair_result,w.repair_hours,w.urgency,d.name device_name,d.device_no,d.model,d.location FROM work_order w LEFT JOIN device d ON d.id=w.device_id WHERE w.tenant_id=1 AND w.status='已归档' AND w.repair_result IS NOT NULL AND w.repair_result<>'' ORDER BY w.id")
        orders = list(cur.fetchall())
        cur.execute("SELECT id,name,device_no,model,location,status FROM device WHERE tenant_id=1 ORDER BY id")
        devices = list(cur.fetchall())
        cur.execute("SELECT id,part_no,name,model,stock,safety_stock,unit,location FROM spare_part WHERE tenant_id=1 ORDER BY id")
        parts = list(cur.fetchall())
    conn.close()
    return {"docs": docs, "chunks": chunks, "triples": triples, "orders": orders, "devices": devices, "parts": parts}


# ---------------------------------------------------------------- 手册故障块解析
def parse_fault_blocks(docs):
    blocks = []
    for doc in docs:
        if int(doc["id"]) > 6:
            continue
        lines = (doc["content"] or "").splitlines()
        cur = None
        raw_blocks = []

        def flush():
            nonlocal cur
            if cur:
                raw_blocks.append(cur)
                cur = None

        for line in lines:
            s = line.strip()
            if s.startswith("### "):
                flush()
                cur = {"doc_id": int(doc["id"]), "doc_title": doc["title"], "heading": re.sub(r"^###\s*\d+[.、]\s*", "", s).strip(), "lines": []}
            elif s.startswith("## "):
                flush()
            elif cur is not None and s:
                cur["lines"].append(s)
        flush()
        for b in raw_blocks:
            text = "\n".join(b["lines"])
            fields = {}
            for key in ("可能原因", "排查步骤", "处理方案", "安全提示"):
                m = re.search(rf"{key}[：:](.*?)(?=(?:可能原因|排查步骤|处理方案|安全提示)[：:]|$)", text, re.S)
                if m:
                    fields[key] = strip_tail(re.sub(r"\s+", " ", m.group(1)))
            if not (fields.get("可能原因") or fields.get("处理方案")):
                continue
            heading = b["heading"]
            short = re.split(r"[（(]", heading)[0].strip()
            blocks.append({
                "doc_id": b["doc_id"], "doc_title": b["doc_title"], "heading": heading, "fault": short,
                "causes": fields.get("可能原因", ""), "steps": fields.get("排查步骤", ""),
                "solution": fields.get("处理方案", ""), "safety": fields.get("安全提示", ""),
                "raw": text,
            })
    return blocks


def fault_context(block):
    parts = [f"故障：{block['heading']}"]
    if block["causes"]:
        parts.append("可能原因：" + block["causes"])
    if block["steps"]:
        parts.append("排查步骤：" + block["steps"])
    if block["solution"]:
        parts.append("处理方案：" + block["solution"])
    if block["safety"]:
        parts.append("安全提示：" + block["safety"])
    return f"[1] 《{block['doc_title']}》：\n" + "\n".join(parts)


# ---------------------------------------------------------------- 手册事实卡
def C(doc_id, topic, variants, facts, kind="fact"):
    return {"doc_id": doc_id, "topic": topic, "variants": variants, "facts": facts, "kind": kind}


FACT_CARDS = [
    C(1, "GA160 运行参数范围", [
        "GA160 空压机正常运行的排气温度、压差、冷却水温差、振动和电流上限分别是多少？",
        "GA160 运行时各项参数的控制范围是什么？",
        "请说明 GA160 对排气温度、油气分离器压差、振动烈度和电机电流的要求。",
        "GA160 空压机运行参数有哪些具体限值？",
    ], ["正常运行排气温度 75～95℃，最高不得超过 105℃", "油气分离器压差不超过 0.1 MPa", "冷却水进出水温差 5～8℃", "振动烈度不超过 4.5 mm/s", "电机电流不超过额定值的 105%", "润滑油位在视油镜中线附近"]),
    C(1, "GA160 铭牌额定参数", [
        "GA160 空压机的额定功率、排气量和额定排气压力是多少？",
        "GA160 的基本铭牌参数有哪些？",
        "1号至3号空压机的型号和额定参数是什么？",
        "请列出 GA160 空压机的额定运行参数。",
    ], ["适用 1号、2号、3号空压机（DEV-KY-001/002/003），型号 GA160", "额定功率 160 kW", "排气量 28.5 m³/min", "额定排气压力 0.8 MPa"]),
    C(1, "GA160 500/2000 小时保养", [
        "GA160 每 500 小时和每 2000 小时分别需要做哪些保养？",
        "GA160 运行到 500 小时、2000 小时时各有哪些维护项目？",
        "GA160 空压机的中短期保养周期和项目是什么？",
        "按手册，GA160 在 2000 小时保养时要换什么、洗什么？",
    ], ["每 500 小时清洁空气滤清器滤芯，检查皮带张紧度和管路泄漏", "每 2000 小时更换螺杆机专用润滑油和机油滤芯，清洗冷却器"], kind="maint"),
    C(1, "GA160 4000/8000 小时保养", [
        "GA160 每 4000 小时和每 8000 小时分别要保养哪些项目？",
        "GA160 运行到 4000 小时和 8000 小时时应更换哪些部件？",
        "GA160 长期保养中，4000 小时和 8000 小时的维护内容是什么？",
        "GA160 主机轴承和油气分离器滤芯分别在多少小时更换？",
    ], ["每 4000 小时更换空气滤清器滤芯、油气分离器滤芯，检查轴承和油封", "每 8000 小时更换主机轴承，做电机绝缘测试和机组振动检测"], kind="maint"),
    C(1, "GA160 停机与安全间距", [
        "GA160 正常停机和紧急停机怎么操作？检修前有哪些安全要求？",
        "GA160 停机操作及周围通道、检修安全要求是什么？",
        "GA160 的正常停机步骤和现场安全注意事项有哪些？",
        "GA160 机组周围通风散热空间至少要留多少？停机按什么按钮？",
    ], ["正常停机按卸载停机按钮，紧急情况按急停", "检修前执行停机、断电、挂牌上锁、泄压", "机组周围不得堆放杂物，通风散热空间不小于 1.5 米"]),
    C(1, "GA160 备件编码", [
        "GA160 常用备件空气滤清器滤芯、油气分离器滤芯、润滑油、主机轴承、接触器和温度传感器的编码是什么？",
        "GA160 维护中常见的 SP 备件号有哪些？",
        "请列出 GA160 空压机相关备件及其编号。",
        "GA160 更换空气滤芯、油气分离器滤芯和温度传感器时应领用什么备件号？",
    ], ["空气滤清器滤芯 SP-001", "油气分离器滤芯 SP-002", "螺杆机专用润滑油 SP-003", "主机轴承 SP-004", "交流接触器 SP-009", "温度传感器 SP-010"]),
    C(2, "CK6150/VMC850 日常点检", [
        "CK6150 和 VMC850 开机前及运行中的日常点检项目有哪些？",
        "数控车床/铣床班前、运行中和班后的点检要求是什么？",
        "数控机床开机前应检查哪些油位、气压和主轴状态？",
        "数控机床班后应如何保养主轴和导轨？",
    ], ["开机前检查导轨润滑油箱油位在刻度线 1/2 以上", "开机前检查冷却液液位和浓度、主轴端面清洁、卡盘/刀柄无磕碰", "开机前检查气压 0.5～0.7 MPa，机床周围无障碍物", "运行中听主轴和进给轴声音，主轴负载百分比不超过 85%", "班后清理铁屑和切削液，擦拭导轨面并涂油，主轴低速空运转 5 分钟后停机关断电源"]),
    C(2, "数控机床加工精度要求", [
        "数控机床主轴径向跳动超过多少需要维修主轴？加工尺寸超差与哪些因素有关？",
        "CK6150 加工精度异常时应关注哪些机械精度指标？",
        "数控车床主轴跳动和反向间隙的检查要求是什么？",
        "数控机床出现尺寸超差时应检查哪些精度项目？",
    ], ["主轴径向跳动超过 0.01 mm 需维修主轴", "加工尺寸超差可能与刀具磨损或刀补设置错误、夹紧不牢、反向间隙过大、切削液浓度不足、主轴径向跳动超标有关", "需检测反向间隙并补偿"]),
    C(2, "数控机床定期保养", [
        "CK6150/VMC850 每周、每月、每季度、每半年和每年的保养项目分别是什么？",
        "数控车床和数控铣床的定期保养周期及内容有哪些？",
        "数控机床电气柜、导轨和主轴润滑脂的保养频率是什么？",
        "数控机床半年和年度保养分别要做哪些项目？",
    ], ["每周清理电柜散热风扇滤网、清洁冷却液箱浮渣、检查刀库/刀塔动作", "每月检查并紧固地脚螺栓和导轨压板，清理丝杠防护罩内铁屑，备份系统参数", "每 3 个月更换导轨润滑油，清洗冷却液箱，检查各轴限位开关", "每 6 个月主轴轴承加注润滑脂 SP-011，检测反向间隙和定位精度，更换空气滤芯", "每年电气柜除尘、紧固接触器端子，全面几何精度检测"], kind="maint"),
    C(2, "数控机床安全提示", [
        "操作和维修数控机床时有哪些禁止事项和安全要求？",
        "数控车床/铣床急停、防护门和主轴检修的安全规定是什么？",
        "数控机床维修主轴或刀塔前必须执行什么安全措施？",
        "加工过程中能否打开防护门或触摸旋转刀具？",
    ], ["急停按钮不得短接", "加工中不得打开防护门", "维修主轴或刀塔前必须断电挂牌上锁", "严禁用手触摸旋转中的工件或刀具"]),
    C(3, "离心泵运行状态标准", [
        "IS100-80-160 离心泵的轴承温度、振动、滴漏、出口压力和电流标准是什么？",
        "离心泵正常运行时各项状态判断标准是多少？",
        "离心泵机械密封允许滴漏量和出口压力范围是多少？",
        "如何判断离心泵轴承温度和振动是否正常？",
    ], ["轴承温度不超过 75℃（环境温度 40℃ 时不超过 80℃）", "振动烈度不超过 4.5 mm/s", "机械密封滴漏量每分钟不超过 3 滴", "出口压力稳定在 0.25～0.35 MPa", "电机电流不超过额定电流的 105%"]),
    C(3, "离心泵铭牌参数", [
        "IS100-80-160 离心泵的流量、扬程和配套电机功率是多少？",
        "1号、2号离心泵的型号和基本参数是什么？",
        "离心泵额定流量和扬程分别是多少？",
        "IS100-80-160 配多大功率的电机？",
    ], ["适用 1号/2号离心泵（DEV-B-001/002），型号 IS100-80-160", "流量 100 m³/h", "扬程 32 m", "配 15 kW 电机"]),
    C(3, "离心泵预防性维护", [
        "离心泵每日、每周、每月、半年和每年的预防性维护内容是什么？",
        "离心泵的预防性维护周期和项目有哪些？",
        "离心泵何时更换轴承润滑脂、何时解体检查？",
        "离心泵每月和每年的维护分别做什么？",
    ], ["每日检查压力、电流、轴承温度和滴漏情况", "每周检查地脚螺栓、联轴器和管路振动，清理泵房积水", "每月补充润滑脂，检查机械密封，切换备用泵运行", "每 6 个月更换轴承润滑脂，检查叶轮磨损和同轴度", "每年解体检查叶轮、密封、泵轴和轴承，必要时更换机械密封 SP-005 和轴承 SP-004"], kind="maint"),
    C(3, "离心泵联轴器找正要求", [
        "离心泵重新找正联轴器时径向偏差要求是多少？泵轴窜动要求是多少？",
        "离心泵机械密封更换后对同轴度和轴窜动有什么要求？",
        "离心泵联轴器径向偏差允许值是多少？",
        "维修离心泵后如何检查找正质量？",
    ], ["重新找正联轴器，径向偏差不超过 0.05 mm", "机械密封泄漏处理时调整泵轴窜动至 0.1 mm 以内"]),
    C(4, "TD75 输送机巡检标准", [
        "TD75 B800 皮带输送机的带宽、带速、电机功率和巡检标准是什么？",
        "皮带输送机日常巡检中跑偏、打滑、减速机温度和防护装置有什么要求？",
        "TD75 输送机减速机温度上限和电机电流要求是多少？",
        "皮带输送机巡检时应检查哪些安全和运行项目？",
    ], ["适用 1号/2号皮带输送机（DEV-SS-001/002），带宽 800 mm，带速 1.25 m/s，配 7.5 kW 减速电机", "减速机温度不超过 80℃、无渗漏", "电机电流不超过额定值", "输送带不跑偏、不打滑，托辊转动灵活无异响", "清扫器贴合良好，防护罩、急停拉绳完好"]),
    C(4, "TD75 定期保养", [
        "TD75 皮带输送机每班、每周、每月、每季度和每年的保养内容是什么？",
        "皮带输送机的定期保养周期及项目有哪些？",
        "皮带输送机减速机齿轮油多久更换一次？托辊多久检查更换？",
        "皮带输送机每周和每月应检查哪些部件？",
    ], ["每班检查跑偏、打滑、异响和积料，清理落料区和回程段积料", "每周检查托辊转动、张紧装置、清扫器和防护罩，给减速机补充齿轮油", "每月检查滚筒轴承、联轴器和电机接线，紧固地脚螺栓，调整跑偏", "每 3 个月更换减速机齿轮油，检查输送带接头，更换磨损托辊 SP-006", "每年检测滚筒和减速机轴承间隙，整机除锈防腐"], kind="maint"),
    C(4, "TD75 安全与启停要求", [
        "皮带输送机运行中能否用铁棍拨动输送带？调整托辊要注意什么？",
        "皮带输送机调整托辊和频繁启停有什么安全要求？",
        "TD75 输送机急停和检修安全注意事项有哪些？",
        "皮带输送机启动间隔至少要多久？",
    ], ["严禁在运行中用铁棍强行拨动输送带", "调整托辊必须在停机断电挂牌后进行", "避免频繁启停，间隔不少于 3 分钟"]),
    C(5, "MA1600 正常运行参数", [
        "海天 MA1600 注塑机液压油温度、系统压力、油位和锁模力、电机功率是多少？",
        "MA1600 注塑机正常运行参数范围是什么？",
        "MA1600 液压油温最高不超过多少度？系统压力是多少？",
        "MA1600 注塑机的锁模力和油泵电机功率是多少？",
    ], ["液压油温度 35～55℃，最高不超过 60℃", "系统压力 14～16 MPa", "油位在油温计刻度线 2/3 之间", "锁模力 1600 kN，配 22 kW 油泵电机"]),
    C(5, "MA1600 维护保养周期", [
        "MA1600 注塑机每日、每周、每月、每 1000 小时和每年的保养项目是什么？",
        "注塑机液压油滤芯多少小时更换？日常和年度保养做什么？",
        "MA1600 注塑机的维护保养周期及内容有哪些？",
        "注塑机每周和每月应检查哪些部位？",
    ], ["每日检查油温、油位、压力、油管渗漏，清理料斗和模具区域", "每周检查加热圈和热电偶接线，清洁电柜滤网，给模板导轨和哥林柱润滑", "每月清洗吸油滤网，检查冷却水流量，紧固油管卡箍和电气端子", "每 1000 小时更换液压油滤芯 SP-008，检查油质，必要时更换液压油", "每年检测油泵压力和流量，更换液压油，校验温度和压力传感器"], kind="maint"),
    C(5, "MA1600 安全提示", [
        "注塑机打开油箱盖和处理料筒时有哪些安全要求？",
        "MA1600 安全门开关能否短接？维护时如何防烫伤？",
        "注塑机液压和加热部件检修的安全注意事项是什么？",
        "打开注塑机油箱盖前必须做什么？",
    ], ["打开油箱盖前必须泄压并断电，防止高温油喷溅", "严禁短接安全门开关运行设备", "处理料筒时佩戴隔热手套和护目镜"]),
    C(6, "冷却塔风机参数与登塔安全", [
        "冷却塔风机皮带张紧度和叶片角度误差要求是多少？检修登塔有什么安全要求？",
        "冷却塔风机日常检修的皮带、叶片和安全注意事项是什么？",
        "冷却塔风机检修时如何确认风轮停止和切断电源？",
        "冷却塔风机叶片角度允许误差是多少？",
    ], ["皮带张紧度下压 10～15 mm", "叶片角度误差不超过 0.5°", "冷却塔风机检修必须切断电源并挂牌上锁，风力较大时确认风轮完全停止后再登塔"]),
    C(6, "冷水机组换热温差与低压原因", [
        "冷水机组正常冷冻水和冷却水进出水温差是多少？低压报警或制冷量不足可能有哪些原因？",
        "冷水机组低压报警的常见原因有哪些？正常水温差是多少？",
        "冷水机组制冷量不足时应检查哪些方面？",
        "冷水机组蒸发器和冷凝器散热不良会导致什么问题？",
    ], ["冷冻水和冷却水进出水温差正常 4～6℃", "低压报警或制冷量不足可能与制冷剂泄漏、蒸发器结垢或水流量不足、过滤器堵塞、膨胀阀开度不当、冷凝器散热不良有关"]),
    C(6, "冷却塔与冷水机组巡检保养", [
        "冷却塔风机和冷水机组的每班、每周、每月、每季度和年度巡检保养内容是什么？",
        "冷却塔与冷水机组的维护保养周期和项目有哪些？",
        "冷水机组每年停机和保养要做哪些项目？",
        "冷却塔填料、集水盘滤网和减速机齿轮油分别在什么时候维护？",
    ], ["每班记录冷却塔进出水温度、风机声音和振动；冷水机组记录蒸发/冷凝压力、油压、电流", "每周检查风机皮带、地脚螺栓、布水器，清洗冷却塔集水盘滤网", "每月清洗冷却塔填料表面污垢，检查减速机油位，检测水质并加药", "每 3 个月更换减速机齿轮油，检查叶片紧固螺栓和风轮动平衡", "每年清洗冷凝器和蒸发器，更换油过滤器和干燥过滤器滤芯，机组停机保养并做制冷剂检漏"], kind="maint"),
    C(7, "设备点检制度", [
        "设备日常点检和专业点检分别由谁执行、多久一次？振动和轴承温度超过多少要处理？",
        "通用规程对日常点检、专业点检及振动、轴承温度阈值的规定是什么？",
        "设备点检中的振动烈度 4.5 mm/s、7.1 mm/s 和轴承温度 75℃ 分别代表什么？",
        "专业点检使用什么工具、记录哪些数据、什么情况下必须停机？",
    ], ["日常点检由操作工在班前、班中、班后各执行一次", "专业点检由维修工程师每周执行一次", "振动值超过 4.5 mm/s 列为观察对象，超过 7.1 mm/s 必须停机检修", "轴承温度超过 75℃ 需检查润滑和同轴度"]),
    C(7, "润滑管理五定", [
        "设备润滑管理“五定”的内容是什么？",
        "润滑五定中定点、定质、定量、定期、定人分别要求什么？",
        "如何落实设备润滑的定量和定期管理？",
        "设备润滑责任人和油位定量要求是什么？",
    ], ["定点：按设备润滑图表确定加油部位，不得漏加或错加", "定质：按说明书牌号选用润滑油", "定量：油位保持在视油镜中线至 2/3 之间，轴承加脂量为腔体 1/2～2/3", "定期：按保养周期表执行", "定人：每台设备明确润滑责任人，并在系统中登记维护记录"]),
    C(7, "油品牌号与混用禁忌", [
        "螺杆空压机、液压系统和高速轴承分别应使用什么润滑油或润滑脂？",
        "46 号抗磨液压油和 2 号锂基润滑脂分别用在哪些部位？",
        "不同牌号的润滑油能否混用？高速轴承润滑脂的备件号是什么？",
        "设备润滑“定质”要求选用哪些油品牌号？",
    ], ["螺杆空压机使用专用螺杆机油", "液压系统使用 46 号抗磨液压油", "高速轴承使用 2 号锂基润滑脂 SP-011", "严禁不同牌号混用"]),
    C(7, "备件编码与库存管理", [
        "常用备件 SP-001 至 SP-011 分别对应什么备件？库存低于安全库存怎么办？",
        "备件低于安全库存后多久提交采购申请？维修领用备件如何登记？",
        "空气滤清器滤芯、机械密封、液压油滤芯和接触器的备件号是什么？",
        "备件领用、旧件回收和采购申请有哪些规定？",
    ], ["常用备件包括空气滤清器滤芯 SP-001、油气分离器滤芯 SP-002、螺杆机专用润滑油 SP-003、深沟球轴承 SP-004、机械密封 SP-005、输送带托辊 SP-006、三角传动皮带 SP-007、液压油滤芯 SP-008、交流接触器 SP-009、温度传感器 SP-010、2 号锂基润滑脂 SP-011", "备件低于安全库存时系统自动提示采购，库管员应在 3 个工作日内提交采购申请", "维修领用备件必须在工单中登记名称和数量，系统自动扣减库存", "更换下的旧件应回收入库或按规范报废"]),
    C(7, "维修作业安全规范", [
        "设备检修前必须执行哪五项措施？维修作业还有哪些安全规范？",
        "高温、高压、旋转设备以及高空、动火作业的安全要求是什么？",
        "哪些安全保护装置严禁短接？检修完成后需要做什么？",
        "设备检修的个人防护、动火证和竣工验收要求是什么？",
    ], ["检修前执行停机、断电、挂牌上锁、泄压、置换五项措施", "高温、高压、旋转设备检修必须佩戴防护手套、护目镜，必要时佩戴安全帽", "严禁短接急停按钮、安全门开关、限位开关等安全保护装置", "高空作业必须系安全带并有人监护", "动火作业须办理动火证，现场配备灭火器材", "检修完成后清理现场工具和杂物，确认防护罩复位，试运行正常后办理竣工验收"]),
    C(7, "故障分级与响应时限", [
        "设备故障分为几级？各级的响应、到场和修复时限是多少？",
        "一级、二级、三级设备故障的判定条件和响应时限是什么？",
        "故障维修完成后工单要填写什么？由谁验收归档？",
        "重大故障和一般故障的到场、恢复时间要求有什么不同？",
    ], ["一级（重大）：设备停机影响整条产线，15 分钟内响应，2 小时内到场，4 小时内恢复或给出临时方案", "二级（较大）：单台设备停机但不影响整体生产，30 分钟内响应，4 小时内到场，24 小时内修复", "三级（一般）：轻微渗漏、异响、报警，2 小时内响应，48 小时内处理完毕", "维修完成后须在系统中填写故障原因、处理过程、更换备件和维修工时，提交调度员验收后归档"]),
]


# ---------------------------------------------------------------- 构造器
class Builder:
    def __init__(self):
        self.kb = load_kb()
        self.docs = {int(d["id"]): d for d in self.kb["docs"]}
        self.samples = []
        self.dropped = collections.Counter()
        self.raw_counts = collections.Counter()
        self._seen_q = []
        self.forbidden = self.load_forbidden()
        self.fault_blocks = parse_fault_blocks(self.kb["docs"])

    def load_forbidden(self):
        out = []
        v1 = PROJECT_ROOT / ".runtime" / "eval_questions.json"
        if v1.exists():
            for q in json.loads(v1.read_text(encoding="utf-8")).get("questions", []):
                out.append(q["question"])
        for fn in ("qa_test_v2.json", "qa_dev_v2.json"):
            p = HERE / "eval" / fn
            if p.exists():
                for q in json.loads(p.read_text(encoding="utf-8")).get("questions", []):
                    out.append(q["question"])
        return out

    def add(self, source_type, source_id, doc_title, question, answer, context, device_line="未识别到具体设备",
            metrics_line="无", boundary=False, require_citation=True, context_lines=None, extra_meta=None):
        self.raw_counts[source_type] += 1
        question = re.sub(r"\s+", " ", (question or "").strip())
        if context_lines is None:
            context_lines = [context] if context else []
        context_text = "\n".join(context_lines)
        ok, reason = v2_validate(question, answer, context_text + "\n" + question, boundary=boundary, need_citation=require_citation)
        if not ok:
            self.dropped["validate_" + reason] += 1
            return False
        max_sim = max((qsim(question, fq) for fq in self.forbidden), default=0.0)
        if max_sim >= 0.55:
            self.dropped["forbidden_similar"] += 1
            return False
        if any(qsim(question, q) >= 0.84 for q in self._seen_q):
            self.dropped["duplicate_question"] += 1
            return False
        self._seen_q.append(question)
        user_input = build_rag_user_input(question, context_lines, device_line=device_line, metrics_line=metrics_line)
        meta = {"sourceType": str(source_type), "sourceId": str(source_id), "docTitle": str(doc_title), "question": question}
        if extra_meta:
            meta.update({k: str(v) for k, v in extra_meta.items()})
        self.samples.append({"source_type": source_type, "source_id": source_id, "doc_title": doc_title,
                             "question": question, "answer": answer, "user_input": user_input, "meta": meta})
        return True

    # -------- 1. 手册故障块 --------
    def build_faults(self):
        for idx, b in enumerate(self.fault_blocks):
            title, fault = b["doc_title"], b["fault"]
            causes = b["causes"] or "相关部件磨损、润滑/冷却不良或运行参数异常"
            steps = b["steps"] or "按手册检查相关部件、润滑/冷却/紧固状态及运行参数，确认故障点"
            solution = b["solution"] or "根据排查结果按手册对应流程处理"
            safety = b["safety"]
            ctx1 = fault_context(b)
            ctxs = [ctx1] + ([RULE_SAFETY_CTX] if not safety else [])
            safe = safety or "检修前应执行停机、断电、挂牌上锁、泄压，必要时置换，确认设备处于安全状态"
            safe_cite = "[1]" if safety else "[2]"
            parts = sorted(set(re.findall(r"SP-\d+", solution)))
            variants = idx % 4
            # 1~4 原因类
            cause_qs = [
                f"现场遇到「{fault}」，维修人员通常应从哪些方向分析原因？",
                f"设备出现「{fault}」故障，可能有哪些原因？",
                f"「{fault}」反复出现时，应先考虑哪些部件或工况异常？",
                f"请结合手册说明「{fault}」的常见诱因。",
            ]
            for k, q in enumerate(cause_qs):
                ans = fit_four(
                    f"{safe_phrase(k, title)}{fault}的可能原因包括：{causes} [1]。",
                    f"围绕上述原因检查{clip(steps, 120)} [1]。",
                    f"确认原因后按处理方案执行：{solution} [1]。",
                    f"{clip(safe, 85)} {safe_cite}。",
                )
                self.add(FAULT, f"{b['doc_id']}:{fault}:cause{k}", title, q, ans, ctx1, context_lines=ctxs)
            # 5~6 排查步骤
            for k, q in enumerate([
                f"到现场后，针对「{fault}」应按什么顺序排查、检查哪些项目？",
                f"「{fault}」报警后，排查步骤和确认要点是什么？",
            ]):
                ans = fit_four(
                    f"{safe_phrase(k + 1, title)}该故障与以下因素有关：{clip(causes, 120)} [1]。",
                    f"具体排查步骤：{steps} [1]。",
                    f"排查后按处理方案维修：{solution} [1]。",
                    f"{clip(safe, 85)} {safe_cite}。",
                )
                self.add(FAULT, f"{b['doc_id']}:{fault}:steps{k}", title, q, ans, ctx1, context_lines=ctxs)
            # 7~8 处理方案
            for k, q in enumerate([
                f"确认是「{fault}」后，维修处理方案是什么？",
                f"「{fault}」应更换或处理哪些部件？怎么收尾验证？",
            ]):
                ans = fit_four(
                    f"{safe_phrase(k + 2, title)}故障原因包括：{clip(causes, 115)} [1]。",
                    f"处理前先确认故障点：{clip(steps, 130)} [1]。",
                    f"处理方案：{solution} [1]。",
                    f"{clip(safe, 85)} {safe_cite}。",
                )
                self.add(FAULT, f"{b['doc_id']}:{fault}:solution{k}", title, q, ans, ctx1, context_lines=ctxs)
            # 9 备件
            if parts:
                q = f"处理「{fault}」时会涉及哪些备件或耗材？"
                ans = fit_four(
                    f"{safe_phrase(3, title)}{fault}的检修涉及部件更换或油品补充 [1]。",
                    f"先按步骤确认故障点：{clip(steps, 130)} [1]。",
                    f"处理方案：{solution} [1]；涉及备件：{'、'.join(parts)} [1]。",
                    f"{clip(safe, 85)} {safe_cite}。",
                )
                self.add(FAULT, f"{b['doc_id']}:{fault}:parts", title, q, ans, ctx1, context_lines=ctxs)
            # 10 安全
            q = f"检修「{fault}」时有哪些安全注意事项？"
            ans = fit_four(
                f"{safe_phrase(0, title)}处理「{fault}」时需先识别高温、高压、旋转或带电风险 [1]。",
                f"按手册要求落实隔离措施，并按规范排查：{clip(steps, 110)} [1]。",
                f"维修时按处理方案执行：{solution} [1]。",
                f"{clip(safety or '检修前应执行停机、断电、挂牌上锁、泄压，必要时置换，确认设备处于安全状态', 100)} {safe_cite}。",
            )
            self.add(FAULT, f"{b['doc_id']}:{fault}:safety", title, q, ans, ctx1, context_lines=ctxs)
            # 11~12 综合
            for k, q in enumerate([
                f"设备出现「{fault}」，请给出原因分析、排查步骤和维修建议。",
                f"巡检发现「{fault}」异常，请按手册做一次完整诊断。",
            ]):
                ans = fit_four(
                    f"{safe_phrase(k + 1, title)}{fault}的可能原因：{causes} [1]。",
                    f"排查步骤：{steps} [1]。",
                    f"处理方案：{solution} [1]。",
                    f"{clip(safe, 85)} {safe_cite}。",
                )
                self.add(FAULT, f"{b['doc_id']}:{fault}:combined{k}", title, q, ans, ctx1, context_lines=ctxs)
            # 13 先查什么
            q = f"「{fault}」报警后，最先应确认哪几个现象或参数？"
            ans = fit_four(
                f"{safe_phrase(2, title)}先判断是否由以下常见原因引起：{clip(causes, 110)} [1]。",
                f"首先检查：{steps} [1]。",
                f"确认后按方案处理：{clip(solution, 150)} [1]。",
                f"{clip(safe, 85)} {safe_cite}。",
            )
            self.add(FAULT, f"{b['doc_id']}:{fault}:firstcheck", title, q, ans, ctx1, context_lines=ctxs)

    # -------- 2. 手册事实卡 --------
    def build_facts(self):
        for ci, card in enumerate(FACT_CARDS):
            doc = self.docs.get(int(card["doc_id"]))
            if not doc:
                continue
            title = doc["title"]
            facts_text = "；".join(card["facts"])
            ctx1 = f"[1] 《{title}》：\n{card['topic']}：{facts_text}。"
            ctxs = [ctx1] + ([] if int(card["doc_id"]) == 7 else [RULE_SAFETY_CTX])
            cite_safe = "[1]" if int(card["doc_id"]) == 7 else "[2]"
            is_maint = card.get("kind") == "maint"
            stype = MAINT if is_maint else FACT
            for k, q in enumerate(card["variants"]):
                if is_maint:
                    lead = ["手册给出的保养周期和项目包括：", "按保养周期表，", "维护要求为：", "定期保养规定："][k % 4]
                    cause = f"{safe_phrase(k, title)}关于「{card['topic']}」，{lead}{facts_text} [1]。"
                    steps = f"对照设备实际运行时间、保养记录和维护台账，确认到期项目是否已按周期执行 [1]。"
                    fix = f"到期项目应按手册完成保养并记录；发现部件磨损、泄漏或参数异常时按对应故障流程处理 [1]。"
                else:
                    lead = ["具体要求是：", "规定为：", "参数/标准为：", "应满足："][k % 4]
                    cause = f"{safe_phrase(k, title)}关于「{card['topic']}」，{lead}{facts_text} [1]。"
                    steps = f"对照上述要求检查设备状态、仪表读数、油位及运行记录，确认是否存在偏离 [1]。"
                    fix = f"发现参数超限或不符合要求时，按《{title}》规定调整、补充或停机处理，并复测确认 [1]。"
                safety = ("作业前落实停机、断电、挂牌上锁、泄压，必要时置换；严禁短接安全保护装置，确认设备处于安全状态。"
                          + f" {cite_safe}。")
                ans = fit_four(cause, steps, fix, safety)
                self.add(stype, f"card{ci}:{k}", title, q, ans, ctx1, context_lines=ctxs)

    # -------- 3. 历史案例 --------
    def parse_cases(self):
        doc = self.docs.get(8)
        if not doc:
            return []
        content = doc["content"] or ""
        parts = re.split(r"\n## 案例\s*(\d+)[：:]\s*", content)
        cases = []
        # parts: [pre, num, rest, num, rest...]
        for i in range(1, len(parts) - 1, 2):
            num = parts[i]
            rest = parts[i + 1]
            rest = re.split(r"\n## ", rest, maxsplit=1)[0]
            if rest.startswith("经验总结"):
                continue
            lines = rest.splitlines()
            title = lines[0].strip()
            body = " ".join(x.strip() for x in lines[1:] if x.strip())
            body = re.sub(r"\s+", " ", body).strip()
            if not body:
                continue
            rec = {"num": num, "title": title, "body": body}
            m = re.search(r"设备：([^。]+)。", body)
            rec["device"] = m.group(1).strip() if m else ""
            m = re.search(r"现象：(.+?)(?=检查发现|处理：|验证：|维修工时|$)", body)
            rec["phenomenon"] = strip_tail(m.group(1)) if m else ""
            m = re.search(r"检查发现(.+?)(?=处理：|验证：|维修工时|$)", body)
            rec["inspection"] = strip_tail(m.group(1)) if m else ""
            m = re.search(r"处理：(.+?)(?=验证：|维修工时|$)", body)
            rec["treatment"] = strip_tail(m.group(1)) if m else ""
            m = re.search(r"验证：(.+?)(?=维修工时|$)", body)
            rec["verification"] = strip_tail(m.group(1)) if m else ""
            m = re.search(r"维修工时\s*([0-9.]+)\s*小时", body)
            rec["hours"] = m.group(1) if m else ""
            cases.append(rec)
        return cases

    def build_cases(self):
        cases = self.parse_cases()
        title = self.docs[8]["title"]
        for c in cases:
            ctx1 = f"[1] 《{title}》案例 {c['num']}：{c['title']}\n{c['body']}"
            ctxs = [ctx1, RULE_SAFETY_CTX]
            safe = "检修前执行停机、断电、挂牌上锁、泄压，必要时置换，严禁在设备未确认安全时作业 [2]。"
            parts = sorted(set(re.findall(r"SP-\d+", c["body"])))
            variants = [
                (f"历史案例「{c['title']}」中，设备出现了什么现象、检查发现了什么？",
                 f"{safe_phrase(0, title)}案例 {c['num']}中，{c['device']}出现「{c['title']}」，现象为：{c['phenomenon'] or '资料未详述'} [1]。",
                 f"检查发现：{c['inspection'] or '需结合现场进一步检查'} [1]。",
                 f"随后进行了处理：{c['treatment'] or '按规程处理'} [1]。", safe),
                (f"复盘案例「{c['title']}」：故障原因/检查结果是什么，最后怎么处理的？",
                 f"{safe_phrase(1, title)}案例 {c['num']}中，{clip(c['inspection'] or c['phenomenon'] or '现场异常', 110)} [1]。",
                 f"现场先核对现象：{clip(c['phenomenon'] or c['body'], 120)} [1]。",
                 f"处理措施为：{c['treatment'] or '按规程处理'} [1]。", safe),
                (f"历史案例「{c['title']}」最终是怎么处理、处理后结果如何？",
                 f"{safe_phrase(2, title)}案例 {c['num']}的异常为：{clip(c['phenomenon'] or c['title'], 110)} [1]。",
                 f"检查确认：{clip(c['inspection'] or '按现场检查确认', 120)} [1]。",
                 f"处理与结果：{c['treatment'] or '按规程处理'}；验证情况：{c['verification'] or '试运行确认正常'}；维修工时 {c['hours'] or '未记录'} 小时 [1]。", safe),
                (f"案例「{c['title']}」维修后如何验证、维修工时是多少？",
                 f"{safe_phrase(3, title)}案例 {c['num']}的处理内容为：{clip(c['treatment'] or '按规程处理', 130)} [1]。",
                 f"处理后按如下方式验证：{c['verification'] or '试运行并复测关键参数正常'} [1]。",
                 f"该案例记录维修工时 {c['hours'] or '未记录'} 小时，可作为同类故障排班参考 [1]。", safe),
            ]
            # parts 专题
            if parts:
                variants.append((f"案例「{c['title']}」更换了哪些备件？处理过程是什么？",
                                 f"{safe_phrase(0, title)}案例 {c['num']}的故障现象为：{clip(c['phenomenon'] or c['title'], 100)} [1]。",
                                 f"检查发现：{clip(c['inspection'] or '按现场检查确认', 100)} [1]。",
                                 f"处理时使用了 {'、'.join(parts)}，具体操作：{c['treatment'] or '按规程处理'} [1]。", safe))
            else:
                variants.append((f"从案例「{c['title']}」可以总结出哪些检修经验？",
                                 f"{safe_phrase(0, title)}案例 {c['num']}的异常为：{clip(c['phenomenon'] or c['title'], 100)} [1]。",
                                 f"检查中发现：{clip(c['inspection'] or '需结合现场检查', 100)} [1]。",
                                 f"处理经验：{clip(c['treatment'] or '按规程处理', 150)}；处理后验证：{clip(c['verification'] or '试运行正常', 60)} [1]。", safe))
            variants.append((f"检修案例「{c['title']}」中的设备前，需要遵守哪些安全要求？",
                             f"{safe_phrase(1, title)}案例 {c['num']}的故障处理涉及：{clip(c['phenomenon'] or c['title'], 100)} [1]。",
                             f"检修前先按规程隔离设备，再参考检查步骤：{clip(c['inspection'] or '现场检查', 100)} [1]。",
                             f"按处理方案作业：{clip(c['treatment'] or '按规程处理', 130)} [1]；{safe}", safe))
            for k, (q, c1, s1, x1, sf) in enumerate(variants):
                ans = fit_four(c1, s1, x1, sf)
                self.add(CASE, f"case{c['num']}:{k}", f"历史案例：{c['title']}", q, ans, ctx1, context_lines=ctxs)

    # -------- 4. 历史工单 --------
    def clean_orders(self):
        out, seen = [], set()
        for o in self.kb["orders"]:
            title = (o.get("title") or "").strip()
            desc = (o.get("description") or "").strip()
            result = (o.get("repair_result") or "").strip()
            dev = (o.get("device_name") or "").strip()
            if not (title and desc and result and dev):
                continue
            # 过滤明显异常/自相矛盾的种子工单值
            vm = re.search(r"振动\s*([0-9.]+)\s*mm/s", desc)
            if vm and float(vm.group(1)) > 20:
                continue
            pm = re.search(r"压差\s*([0-9.]+)\s*Pa", desc)
            if pm and float(pm.group(1)) < 500:
                continue
            tm = re.search(r"油温\s*([0-9.]+)\s*℃", desc)
            if tm and float(tm.group(1)) > 100:
                continue
            if ("车床" in title and "铣床" in dev) or ("铣床" in title and "车床" in dev):
                continue
            key = norm_text(title + desc + result)
            if key in seen:
                continue
            seen.add(key)
            out.append(o)
        return out

    def build_orders(self):
        orders = self.clean_orders()
        for oi, o in enumerate(orders):
            title = (o.get("title") or "设备故障").strip()
            dev = (o.get("device_name") or "设备").strip()
            desc = (o.get("description") or "").strip()
            rep = (o.get("repair_result") or "").strip()
            hours = o.get("repair_hours")
            ctx1 = (f"[1] 《历史维修工单 #{o['id']}：{title}》\n设备：{dev}（{o.get('device_no') or '无编号'}，型号 {o.get('model') or '未知'}，位置 {o.get('location') or '未知'}）\n"
                    f"故障标题：{title}\n故障现象：{desc}\n故障类型：{o.get('fault_type') or '未知'}\n维修结果：{rep}\n维修工时：{hours if hours is not None else '未知'} 小时")
            ctxs = [ctx1, RULE_SAFETY_CTX]
            dev_line = f"{dev}（{o.get('device_no') or ''}），型号 {o.get('model') or '未知'}，位置 {o.get('location') or '未知'}"
            safe = "检修前执行停机、断电、挂牌上锁、泄压，必要时置换，确认设备处于安全状态 [2]。"
            qs = [
                f"历史工单 #{o['id']}：{dev}出现「{title}」，故障现象是什么，后来怎么处理的？",
                f"复盘 {dev}「{title}」：现场现象、维修处理和工时是多少？",
                f"{dev}发生「{title}」后，工单记录了哪些故障情况与处理措施？",
                f"如果要复用 {dev}「{title}」的处理经验，应关注哪些现象、处理和验证要点？",
            ]
            for k, q in enumerate(qs):
                ans = fit_four(
                    f"{safe_phrase(k, '历史维修工单')}{dev}出现「{title}」，现象为：{desc} [1]。",
                    f"结合设备、故障类型（{o.get('fault_type') or '未知'}）核对现象和报警信息，确认故障点 [1]。",
                    f"工单处理结果：{rep}；维修工时 {hours if hours is not None else '未记录'} 小时 [1]。",
                    f"处理完成后试运行并确认异常消除 [1]；{safe}",
                )
                self.add(ORDER, f"wo{o['id']}:{k}", f"历史维修工单：{title}", q, ans, ctx1,
                         device_line=dev_line, context_lines=ctxs)

    # -------- 5. 多跳/阈值决策 --------
    def build_multihop(self):
        # 小工具：single-doc 阈值判断
        counters = collections.Counter()

        def add_decision(key, title, ctx1, doc_title, q, judgment, action, safety, extra_ctx=None, extra_cites=None, metrics=""):
            i = counters[key]
            counters[key] += 1
            ctxs = [ctx1] + ([extra_ctx] if extra_ctx else [])
            cites = "[1]" + (f"{extra_cites}" if extra_cites else "")
            q = q if len(q) <= 95 else q[:94]
            # 问题太长时压缩
            ans = fit_four(
                f"{safe_phrase(i, doc_title)}对照手册/规程判断：{judgment} {cites}。",
                f"先核实实际测点与仪表读数，确认数据可靠，再检查相关部件和运行工况 {cites}。",
                f"处置建议：{action} {cites}。",
                (safety if "[" in safety else f"{safety} {cites}。"),
            )
            return self.add(MULTI, f"{key}:{i}", doc_title, q, ans, ctx1,
                            metrics_line=metrics or "无", context_lines=ctxs)

        # 5.1 GA160 排气温度
        d1 = self.docs[1]["title"]
        c1_temp = f"[1] 《{d1}》：正常运行排气温度 75～95℃，最高不得超过 105℃；超过 105℃ 报警停机。"
        c1_oil = f"[1] 《{d1}》：正常运行排气温度 75～95℃，最高不得超过 105℃；油位过低或润滑油老化变质是高温原因之一。"
        for i, v in enumerate([88, 98, 108]):
            q = f"3号空压机排气温度显示 {v}℃，按 GA160 手册应如何判断和处理？"
            j = ("88℃ 在 75～95℃ 正常范围内" if v < 95 else
                 ("98℃ 超过正常运行上限 95℃ 但未到 105℃ 报警值，应检查冷却器和油位等并加强监视" if v < 105 else
                  "108℃ 已超过 105℃ 最高限值并触发报警停机，应按高温故障流程处理"))
            act = ("继续监视并核对仪表" if v < 95 else
                   ("检查冷却器翅片、冷却水流量、油位和油品，必要时清洗冷却器并补充润滑油" if v < 105 else
                    "检查冷却器积灰、冷却水、油位和温控阀，按手册清洗/更换滤芯或温控阀，处理后空载观察温度回落"))
            add_decision("ga_temp", title=d1, ctx1=c1_temp, doc_title=d1,
                         q=q, judgment=j, action=act,
                         safety="处理高温部件前停机等待降温并泄压，防止高温油液烫伤 [1]。", metrics=f"排气温度 {v}℃")
        # 5.2 离心泵轴承温度（环境 40℃ 时上限 80）
        d3 = self.docs[3]["title"]
        c3_bearing = f"[1] 《{d3}》：轴承温度不超过 75℃（环境温度 40℃ 时不超过 80℃）；振动烈度不超过 4.5 mm/s；处理方案：补充或更换锂基润滑脂 SP-011，更换深沟球轴承 SP-004，重新找正联轴器（径向偏差≤0.05 mm）。"
        for v in [72, 76, 82]:
            q = f"2号离心泵轴承温度 {v}℃（环境温度约 40℃），按手册和通用规程应如何判断？"
            j = ("72℃ 未超过 75℃ 一般要求，也低于环境 40℃ 时的 80℃ 上限" if v < 75 else
                 ("76℃ 超过 75℃ 通用检查线但未超过环境 40℃ 时的 80℃ 上限，应检查润滑和同轴度" if v < 80 else
                  "82℃ 已超过环境 40℃ 时 80℃ 上限，应停机检查轴承、润滑和同轴度"))
            add_decision("pump_bearing", title=d3, ctx1=c3_bearing, doc_title=d3,
                         q=q, judgment=j, action="检查润滑脂、轴承磨损和联轴器同轴度，必要时更换 SP-011/SP-004 并重新找正",
                         safety="停机断电挂牌上锁并待轴承冷却后再拆卸检查。", extra_ctx=RULE_VIB_CTX, extra_cites="[2]",
                         metrics=f"轴承温度 {v}℃；环境温度 40℃")
        # 5.3 离心泵出口压力
        c3_press = f"[1] 《{d3}》：出口压力稳定在 0.25～0.35 MPa；电机电流不超过额定电流的 105%；机械密封滴漏量每分钟不超过 3 滴。"
        for v in ["0.20", "0.30", "0.40"]:
            fv = float(v)
            q = f"2号离心泵出口压力为 {v} MPa，按手册是否正常？应检查什么？"
            j = (f"{v} MPa 低于 0.25～0.35 MPa 正常范围" if fv < 0.25 else
                 (f"{v} MPa 处于 0.25～0.35 MPa 正常范围" if fv <= 0.35 else f"{v} MPa 高于 0.35 MPa 正常范围"))
            add_decision("pump_press", title=d3, ctx1=c3_press, doc_title=d3,
                         q=q, judgment=j, action="核对出口阀开度、泵内空气/滤网堵塞、叶轮磨损及压力表读数，按原因调整或清理",
                         safety="严禁在泵壳带压时拆卸法兰或排气阀。", metrics=f"出口压力 {v} MPa")
        # 5.4 注塑机油温
        d5 = self.docs[5]["title"]
        c5_temp = f"[1] 《{d5}》：液压油温度 35～55℃，最高不超过 60℃；系统压力 14～16 MPa；油品为 46 号抗磨液压油；油滤芯备件号 SP-008。"
        for v in [50, 58, 64]:
            q = f"1号注塑机液压油温 {v}℃，按 MA1600 手册应如何判断和处理？"
            j = ("50℃ 在 35～55℃ 正常范围" if v <= 55 else
                 ("58℃ 高于 55℃ 正常范围但未到 60℃ 上限，应检查冷却水和油位并加强监视" if v <= 60 else
                  "64℃ 已超过 60℃ 最高限值，应降负荷或停机并检查冷却器、油质和滤芯"))
            add_decision("inj_oil", title=d5, ctx1=c5_temp, doc_title=d5,
                         q=q, judgment=j, action="检查冷却水阀/冷却器、油位油质、回油滤芯压差，必要时更换液压油滤芯 SP-008 并补充 46 号抗磨液压油",
                         safety="打开油箱盖前必须泄压并断电，防止高温油喷溅。", metrics=f"液压油温 {v}℃")
        # 5.5 注塑机系统压力
        c5_press = f"[1] 《{d5}》：系统压力 14～16 MPa；液压油温度 35～55℃，最高不超过 60℃。"
        for v in [13, 15, 17]:
            q = f"1号注塑机系统压力显示 {v} MPa，按手册应如何判断？"
            j = ("13 MPa 低于 14～16 MPa 正常范围" if v < 14 else ("15 MPa 处于 14～16 MPa 正常范围" if v <= 16 else "17 MPa 高于 14～16 MPa 正常范围"))
            add_decision("inj_press", title=d5, ctx1=c5_press, doc_title=d5,
                         q=q, judgment=j, action="核对压力设定、溢流阀、油泵和压力表；压力异常时检查油位、滤芯和泵磨损",
                         safety="调整压力或拆装油管前应泄压断电并确认无残压。", metrics=f"系统压力 {v} MPa")
        # 5.6 输送机减速机温度
        d4 = self.docs[4]["title"]
        c4_temp = f"[1] 《{d4}》：减速机温度不超过 80℃、无渗漏；电机电流不超过额定值；带速 1.25 m/s。"
        for v in [75, 84]:
            q = f"1号皮带输送机减速机温度 {v}℃，按检修规程是否正常？"
            j = "75℃ 未超过 80℃ 上限" if v <= 80 else "84℃ 已超过 80℃ 上限"
            add_decision("belt_temp", title=d4, ctx1=c4_temp, doc_title=d4,
                         q=q, judgment=j, action="检查齿轮油位/油质、油封、同轴度及散热条件，按需补充或更换齿轮油",
                         safety="停机断电挂牌上锁后再检查减速机，防止旋转部件伤害。", metrics=f"减速机温度 {v}℃")
        # 5.7 输送机电流/启停
        c4_cur = f"[1] 《{d4}》：电机电流不超过额定值；避免频繁启停，间隔不少于 3 分钟；调整托辊必须停机断电挂牌。"
        for v in [0.90, 1.10]:
            q = f"2号皮带输送机电机电流达到额定值的 {int(v*100)}%，应如何处理？"
            j = "未超过额定值，仍应核对负荷和运行状态" if v <= 1 else "已超过额定值，应排查过载、卡阻、缺相或电压异常"
            add_decision("belt_cur", title=d4, ctx1=c4_cur, doc_title=d4,
                         q=q, judgment=j, action="检查给料量、托辊转动、滚筒卡阻和三相电源，必要时降负荷停机处理",
                         safety="清理卡料或调整托辊前必须停机断电挂牌。", metrics=f"电机电流 {int(v*100)}% 额定值")
        # 5.8 CNC 主轴负载/气压
        d2 = self.docs[2]["title"]
        c2_param = f"[1] 《{d2}》：开机前检查气压 0.5～0.7 MPa；运行中主轴负载百分比不超过 85%；导轨油箱油位在刻度线 1/2 以上。"
        for v in [0.45, 0.60, 0.75]:
            q = f"CK6150 开机前气压为 {v} MPa，按手册是否满足要求？"
            j = "低于 0.5～0.7 MPa 要求，应调整气压后再开机" if v < 0.5 else ("处于 0.5～0.7 MPa 正常范围" if v <= 0.7 else "高于 0.7 MPa 要求，应检查气源和调压阀")
            add_decision("cnc_air", title=d2, ctx1=c2_param, doc_title=d2,
                         q=q, judgment=j, action="检查气源压力、调压阀和管路泄漏，确认气压正常后再运行",
                         safety="调整气路前应停机并泄压。", metrics=f"气压 {v} MPa")
        for v in [80, 90]:
            q = f"VMC850 运行中主轴负载显示 {v}%，按手册是否允许继续加工？"
            j = "未超过 85% 上限，可继续监视" if v <= 85 else "已超过 85% 上限，应降低切削参数并检查负载异常"
            add_decision("cnc_load", title=d2, ctx1=c2_param, doc_title=d2,
                         q=q, judgment=j, action="检查刀具磨损/切削参数/主轴冷却和皮带张紧，降低负载后观察",
                         safety="调整主轴、皮带或刀具前必须停机断电挂牌，严禁触摸旋转部件。", metrics=f"主轴负载 {v}%")
        # 5.9 GA160 油气分离器压差
        c1_diff = f"[1] 《{d1}》：油气分离器压差不超过 0.1 MPa；油气分离器滤芯备件号 SP-002。"
        for v in [0.08, 0.12]:
            q = f"GA160 油气分离器压差为 {v} MPa，按手册是否正常？"
            j = "未超过 0.1 MPa 上限" if v <= 0.1 else "已超过 0.1 MPa 上限"
            add_decision("ga_diff", title=d1, ctx1=c1_diff, doc_title=d1,
                         q=q, judgment=j, action="检查油气分离器滤芯是否堵塞，必要时更换 SP-002，并排查回油管和压差表",
                         safety="停机泄压并确认系统压力为 0 后再拆卸分离器部件。", metrics=f"油气分离器压差 {v} MPa")
        # 5.10 GA160 振动（跨文档）
        c1_vib = f"[1] 《{d1}》：振动烈度不超过 4.5 mm/s；正常运行排气温度 75～95℃。"
        for v in [4.0, 5.2, 7.5]:
            q = f"1号空压机振动测得 {v} mm/s，按 GA160 手册和通用规程分别怎么判断？"
            j = ("4.0 未超过 4.5 mm/s 限值" if v <= 4.5 else
                 ("5.2 超过 4.5 mm/s，按通用规程列为观察对象但未超过 7.1 mm/s，尚不强制停机；同时超过 GA160 手册 4.5 mm/s 限值，应检查" if v < 7.1 else
                  "7.5 超过 7.1 mm/s，按通用规程必须停机检修，也超过手册 4.5 mm/s 限值"))
            add_decision("ga_vib", title=d1, ctx1=c1_vib, doc_title=d1,
                         q=q, judgment=j, action="检查地脚螺栓、减振垫、主机轴承、皮带轮对中和冷却/润滑状态，必要时联系厂家检查主机",
                         safety="停机断电挂牌上锁并确认转子停止后再检查。", extra_ctx=RULE_VIB_CTX, extra_cites="[2]",
                         metrics=f"振动 {v} mm/s")
        # 5.11 冷却塔风机振动（跨文档）
        d6 = self.docs[6]["title"]
        c6_vib = f"[1] 《{d6}》：风机振动大、异响应检查叶片积灰/破损、叶片角度、轴承、皮带张紧度（下压 10～15 mm）和地脚螺栓；更换轴承 SP-004、三角皮带 SP-007。"
        for v in [3.1, 8.2]:
            q = f"1号冷却塔风机振动测得 {v} mm/s，按通用规程是否必须停机？应检查什么？"
            j = ("3.1 未超过 4.5 mm/s 观察线，按规程保持监测" if v <= 4.5 else
                 ("8.2 超过 7.1 mm/s，按通用规程必须停机检修；超过 4.5 mm/s 也属于观察/检查范围" if v > 7.1 else "超过 4.5 mm/s，列为观察对象"))
            add_decision("fan_vib", title=d6, ctx1=c6_vib, doc_title=d6,
                         q=q, judgment=j, action="停机检查叶片积灰/破损和角度、轴承、皮带张紧度、地脚螺栓，必要时更换 SP-004/SP-007 并做动平衡",
                         safety="必须切断电源并挂牌上锁，风力较大时确认风轮完全停止后再登塔。", extra_ctx=RULE_VIB_CTX, extra_cites="[2]",
                         metrics=f"振动 {v} mm/s")
        # 5.12 冷水机组水温差
        c6_chill = f"[1] 《{d6}》：冷冻水和冷却水进出水温差正常 4～6℃；低压报警可能与制冷剂泄漏、蒸发器结垢或水流量不足、过滤器堵塞等有关。"
        for v in [3.0, 5.0, 7.0]:
            q = f"2号冷水机组冷冻水进出水温差为 {v}℃，按规程应如何判断？"
            j = ("3.0℃ 低于 4～6℃ 正常范围，需检查水流量、过滤器或制冷剂" if v < 4 else
                 ("5.0℃ 处于 4～6℃ 正常范围" if v <= 6 else "7.0℃ 高于 4～6℃ 正常范围，需检查水流量、换热器和温度传感器"))
            add_decision("chiller_dt", title=d6, ctx1=c6_chill, doc_title=d6,
                         q=q, judgment=j, action="检查冷冻/冷却水流量、过滤器压差、蒸发器和冷凝器结垢情况，必要时清洗并检漏",
                         safety="检查电气和制冷系统应由具备资质人员按规程执行，严禁带压拆卸。", metrics=f"进出水温差 {v}℃")
        # 5.13 备件对应（来自通用规程）
        d7 = self.docs[7]["title"]
        c7_parts = f"[1] 《{d7}》：空气滤清器滤芯 SP-001、油气分离器滤芯 SP-002、螺杆机专用润滑油 SP-003、深沟球轴承 SP-004、机械密封 SP-005、输送带托辊 SP-006、三角传动皮带 SP-007、液压油滤芯 SP-008、交流接触器 SP-009、温度传感器 SP-010、2 号锂基润滑脂 SP-011。"
        part_cases = [
            ("空压机排气压力不足要换空气滤清器滤芯", "SP-001", "空气滤清器滤芯"),
            ("空压机高温或耗油快涉及油气分离器滤芯", "SP-002", "油气分离器滤芯"),
            ("螺杆空压机需要补充专用润滑油", "SP-003", "螺杆机专用润滑油"),
            ("离心泵或冷却塔风机需要更换深沟球轴承", "SP-004", "深沟球轴承"),
            ("离心泵机械密封泄漏", "SP-005", "机械密封"),
            ("皮带输送机托辊损坏", "SP-006", "输送带托辊"),
            ("更换三角传动皮带", "SP-007", "三角传动皮带"),
            ("注塑机液压油滤芯堵塞", "SP-008", "液压油滤芯"),
            ("空压机交流接触器触头烧蚀", "SP-009", "交流接触器"),
            ("空压机温度传感器故障", "SP-010", "温度传感器"),
            ("高速轴承加注 2 号锂基润滑脂", "SP-011", "锂基润滑脂"),
        ]
        for j, (scene, code, name) in enumerate(part_cases):
            q = f"{scene}，应领用哪个备件号的{name}？"
            ans = fit_four(
                f"依据《{d7}》备件清单，{scene}对应「{name}」，备件号为 {code} [1]。",
                f"在工单中核对备件名称、型号和数量，确认与设备故障部位匹配 [1]。",
                f"领用后由系统扣减库存；库存低于安全库存时，库管员在 3 个工作日内提交采购申请 [1]。",
                "更换前停机断电、挂牌上锁并泄压，确认设备处于安全状态 [1]。",
            )
            self.add(MULTI, f"part:{code}", d7, q, ans, c7_parts, context_lines=[c7_parts], metrics_line="无")
        # 5.14 故障分级场景（跨文档）
        c7_level = f"[1] 《{d7}》：{RULE_FAULT_LEVELS_CTX.split('：\\n', 1)[-1]}"
        # 上面直接手工定义更清晰
        c7_level = ("[1] 《设备点检、润滑与备件管理通用规程》：一级（重大）：设备停机影响整条产线，15 分钟内响应，2 小时内到场，4 小时内恢复或给出临时方案；"
                    "二级（较大）：单台设备停机但不影响整体生产，30 分钟内响应，4 小时内到场，24 小时内修复；"
                    "三级（一般）：轻微渗漏、异响、报警，2 小时内响应，48 小时内处理完毕。")
        level_scenes = [
            ("空压站 3 号空压机停机导致整条产线停产", "一级（重大）", "15 分钟内响应、2 小时内到场、4 小时内恢复或给出临时方案"),
            ("1 号离心泵停机但不影响整体生产", "二级（较大）", "30 分钟内响应、4 小时内到场、24 小时内修复"),
            ("2 号皮带输送机出现轻微异响和渗漏", "三级（一般）", "2 小时内响应、48 小时内处理完毕"),
        ]
        for k, (scene, level, tlimit) in enumerate(level_scenes):
            q = f"{scene}，按故障分级属于哪一级？响应和修复时限是多少？"
            ans = fit_four(
                f"依据《{d7}》，{scene}属于{level}故障 [1]。",
                f"按分级时限执行：{tlimit} [1]。",
                f"维修完成后在系统中填写故障原因、处理过程、更换备件和维修工时，提交调度员验收后归档 [1]。",
                "抢修前执行停机、断电、挂牌上锁、泄压，确认安全后作业 [1]。",
            )
            self.add(MULTI, f"level:{k}", d7, q, ans, c7_level, context_lines=[c7_level])
        # 5.15 跨文档备件/安全组合
        combo_scenes = [
            ("GA160 高温报警后需要更换油气分离器滤芯，领用哪个备件号？同时检修前要做什么？", "SP-002",
             "[1] 《GA160 螺杆式空压机操作与维护手册》：处理方案包括更换油气分离器滤芯（SP-002）、补充或更换螺杆机专用润滑油（SP-003）、更换温度传感器（SP-010）。安全提示：停机后必须等待 5 分钟并确认系统压力泄放至 0 再拆卸管路。",
             "更换分离器滤芯前应停机、等待 5 分钟并确认系统压力泄放至 0 [1]；同时执行断电、挂牌上锁 [2]。"),
            ("离心泵机械密封泄漏需要更换机械密封，备件号是多少？泵轴窜动要求是多少？", "SP-005",
             "[1] 《IS100-80-160 离心泵维修手册》：更换机械密封（SP-005）和 O 形圈；调整泵轴窜动至 0.1 mm 以内。",
             "严禁在泵壳带压时拆卸法兰或排气阀 [1]。"),
            ("注塑机油温高需要更换液压油滤芯，备件号是多少？油温超过多少要降负荷或停机？", "SP-008",
             "[1] 《海天 MA1600 注塑机维护手册》：更换液压油滤芯（SP-008）；油温超过 60℃ 时降负荷或停机。",
             "打开油箱盖前必须泄压并断电，防止高温油喷溅 [1]。"),
            ("冷却塔风机振动检修需要更换三角皮带，备件号是多少？登塔前要确认什么？", "SP-007",
             "[1] 《冷却塔风机与冷水机组巡检维护规程》：调整或更换三角皮带（SP-007）；检修必须切断电源并挂牌上锁，风力较大时确认风轮完全停止后再登塔。",
             "检修必须切断电源并挂牌上锁，确认风轮完全停止后再登塔 [1]。"),
            ("皮带输送机托辊损坏需要更换托辊，备件号是多少？调整托辊前要做什么？", "SP-006",
             "[1] 《TD75 B800 皮带输送机检修规程》：更换损坏托辊（SP-006）；调整托辊必须在停机断电挂牌后进行。",
             "严禁在运行中用铁棍强行拨动输送带；调整托辊必须停机断电挂牌 [1]。"),
        ]
        for k, (q, code, ctx_body, safety) in enumerate(combo_scenes):
            ctxs = [ctx_body, RULE_SAFETY_CTX]
            ans = fit_four(
                f"对应备件号为 {code} [1]。",
                f"核对该备件与设备型号、故障部位一致后，在工单中登记领用 [1]。",
                f"按手册处理要求执行：{clip(ctx_body.split('：', 1)[-1], 180)} [1]。",
                safety,
            )
            self.add(MULTI, f"combo:{k}", "跨文档备件与安全组合", q, ans, ctx_body, context_lines=ctxs)

        # 5.16 离心泵振动（跨文档）
        c3_vib = f"[1] 《{d3}》：振动烈度不超过 4.5 mm/s；振动和噪声过大时应检查地脚螺栓、联轴器弹性块、叶轮平衡和进口压力。"
        for v in [4.0, 5.8, 7.8]:
            q = f"1号离心泵振动测得 {v} mm/s，按手册和通用规程应如何判断处置？"
            j = ("4.0 未超过 4.5 mm/s 限值" if v <= 4.5 else
                 ("5.8 超过 4.5 mm/s，按通用规程列为观察对象但未到 7.1 mm/s，尚不强制停机" if v < 7.1 else
                  "7.8 超过 7.1 mm/s，按通用规程必须停机检修，也超过手册 4.5 mm/s 限值"))
            add_decision("pump_vib", title=d3, ctx1=c3_vib, doc_title=d3, q=q, judgment=j,
                         action="紧固地脚螺栓，检查联轴器弹性块和叶轮平衡，排查进口压力不足/汽蚀并清理滤网",
                         safety="停机断电挂牌上锁并确认泵停止后再检修。", extra_ctx=RULE_VIB_CTX, extra_cites="[2]",
                         metrics=f"振动 {v} mm/s")
        # 5.17 离心泵机械密封滴漏
        c3_seal = f"[1] 《{d3}》：机械密封滴漏量每分钟不超过 3 滴；机械密封备件号 SP-005，泵轴窜动控制在 0.1 mm 以内。"
        for v in [2, 5, 15]:
            q = f"1号离心泵机械密封滴漏测得 {v} 滴/分钟，按手册应如何判断处理？"
            j = ("2 滴/分钟未超过 3 滴/分钟标准" if v <= 3 else
                 ("5 滴/分钟已超过 3 滴/分钟标准" if v <= 10 else "15 滴/分钟严重超标，应尽快停机处理"))
            add_decision("pump_drip", title=d3, ctx1=c3_seal, doc_title=d3, q=q, judgment=j,
                         action="检查密封面、O 形圈和泵轴窜动，必要时更换 SP-005 和 O 形圈并把泵轴窜动调整到 0.1 mm 以内",
                         safety="严禁在泵壳带压时拆卸法兰或排气阀 [1]。", metrics=f"滴漏 {v} 滴/分钟")
        # 5.18 离心泵电机电流
        c3_cur = f"[1] 《{d3}》：电机电流不超过额定电流的 105%；过载跳闸时应关小出口阀至额定工况，检查泵内卡涩、缺相和接线。"
        for v in [100, 110]:
            q = f"1号离心泵电机电流达到额定电流的 {v}%，按手册应如何判断处理？"
            j = "未超过 105% 限值，继续监视" if v <= 105 else "已超过 105% 限值，应检查过载原因"
            add_decision("pump_cur", title=d3, ctx1=c3_cur, doc_title=d3, q=q, judgment=j,
                         action="关小出口阀至额定工况，检查泵内卡涩、电机缺相和接线端子",
                         safety="检查电气接线前必须断电挂牌上锁。", metrics=f"电机电流 {v}% 额定")
        # 5.19 空压机电机电流
        c1_cur = f"[1] 《{d1}》：电机电流不超过额定值的 105%；跳闸应检查电源缺相、过载保护、接触器 SP-009 和主机卡涩。"
        for v in [95, 110]:
            q = f"1号空压机电机电流达到额定值的 {v}%，按 GA160 手册应如何判断处理？"
            j = "未超过 105% 限值，继续监视" if v <= 105 else "已超过 105% 限值，应检查过载、缺相或主机卡涩"
            add_decision("ga_cur", title=d1, ctx1=c1_cur, doc_title=d1, q=q, judgment=j,
                         action="检查电源三相电压、热继电器和接触器 SP-009，排查主机是否卡涩，必要时更换烧蚀接触器",
                         safety="断电挂牌上锁，待机组完全停止并泄压后再检查。", metrics=f"电机电流 {v}% 额定")
        # 5.20 冷却塔风机皮带张紧度
        c6_belt = f"[1] 《{d6}》：风机皮带张紧度下压 10～15 mm；皮带松动应调整或更换三角皮带 SP-007。"
        for v in [8, 12, 20]:
            q = f"1号冷却塔风机皮带张紧度下压量为 {v} mm，按规程应如何判断？"
            j = ("8 mm 低于 10～15 mm，皮带偏松" if v < 10 else ("12 mm 处于 10～15 mm 正常范围" if v <= 15 else "20 mm 高于 10～15 mm，皮带过紧"))
            add_decision("fan_belt", title=d6, ctx1=c6_belt, doc_title=d6, q=q, judgment=j,
                         action="皮带偏松时调整张紧度，磨损或开裂时更换 SP-007；过紧时适当放松，避免轴承负荷过大",
                         safety="停机切断电源并挂牌上锁，确认风轮完全停止后再调整皮带 [1]。", metrics=f"皮线下压 {v} mm")
        # 5.21 冷却塔风机叶片角度误差
        c6_blade = f"[1] 《{d6}》：叶片角度误差不超过 0.5°；叶片角度不一致应校正，叶片积灰或破损应清洗/更换并做动平衡。"
        for v in [0.3, 0.8]:
            q = f"1号冷却塔风机叶片角度误差测得 {v}°，按规程是否合格？"
            j = "0.3° 未超过 0.5° 允许误差" if v <= 0.5 else "0.8° 超过 0.5° 允许误差，叶片角度不一致会引起振动"
            add_decision("fan_blade", title=d6, ctx1=c6_blade, doc_title=d6, q=q, judgment=j,
                         action="停机校正叶片角度至误差不超过 0.5°，检查叶片积灰/破损并做动平衡",
                         safety="切断电源挂牌上锁，风力较大时确认风轮完全停止后再登塔。", metrics=f"叶片角度误差 {v}°")
        # 5.22 冷水机组低压报警综合
        q = "2号冷水机组控制面板报低压报警且制冷量下降，现场应按什么思路排查处理？"
        ans = fit_four(
            f"依据《{d6}》，低压报警或制冷量不足可能与制冷剂泄漏、蒸发器结垢或水流量不足、过滤器堵塞、膨胀阀开度不当、冷凝器散热不良有关 [1]。",
            "排查步骤：查看控制面板报警代码和蒸发/冷凝压力；检查冷冻水和冷却水流量及进出水温差（正常 4～6℃）；检查干燥过滤器压差；进行检漏 [1]。",
            "处理方案：补充制冷剂并检漏；清洗蒸发器和冷凝器；清理水过滤器；调整膨胀阀；清洗冷却塔提高散热效果 [1]。",
            "检修电气和制冷系统应由具备资质人员按规程执行，严禁带压拆卸 [1]。",
        )
        self.add(MULTI, "chiller_low", d6, q, ans, c6_chill, context_lines=[c6_chill, RULE_SAFETY_CTX],
                 metrics_line="低压报警；制冷量下降")
        # 5.23 数控机床导轨油位偏低
        c2_oil = f"[1] 《{d2}》：开机前导轨润滑油箱油位应在刻度线 1/2 以上；油位不足应补充 32 号导轨油；严禁短接润滑压力开关强行运行。"
        q = "1号数控车床导轨润滑油箱油位在刻度线 1/3 处，按手册应如何处理？"
        ans = fit_four(
            f"依据《{d2}》，油位在刻度线 1/3 处低于开机前 1/2 以上的要求 [1]。",
            "检查油箱、油管、分配器和润滑泵是否存在泄漏或故障，确认缺油原因 [1]。",
            "补充 32 号导轨油至规定油位；若报润滑油压力低，检查润滑泵输出压力、清洗分配器或更换破损油管；严禁短接润滑压力开关强行运行 [1]。",
            "调整或检查润滑系统前应停机断电，待运动部件停止后作业 [2]。",
        )
        self.add(MULTI, "cnc_oil_level", d2, q, ans, c2_oil, metrics_line="导轨油位约 1/3",
                 context_lines=[c2_oil, RULE_SAFETY_CTX])
        # 5.24 保养到期判断
        c1_maint = f"[1] 《{d1}》：每 500 小时清洁空气滤清器滤芯，检查皮带张紧度和管路泄漏；每 2000 小时更换螺杆机专用润滑油和机油滤芯，清洗冷却器；每 4000 小时更换空气滤清器滤芯、油气分离器滤芯，检查轴承和油封；每 8000 小时更换主机轴承，做电机绝缘测试和机组振动检测。"
        due_cases = [
            ("ga_2600", 1, "1号空压机累计运行 2600 小时，按手册下一次保养在多少小时、应做什么？", c1_maint,
             "2600 小时已超过 2000 小时节点，下一次保养为 4000 小时：更换空气滤清器滤芯、油气分离器滤芯，检查轴承和油封",
             "若 2000 小时保养尚未执行，应立即补做更换润滑油和机油滤芯、清洗冷却器"),
            ("ga_9500", 1, "GA160 运行到 9500 小时，最近一个保养节点是多少小时、应做什么？", c1_maint,
             "最近一个节点是 8000 小时：更换主机轴承，做电机绝缘测试和机组振动检测",
             "核对 8000 小时保养记录，未执行时立即补做并检查主机振动"),
            ("cnc_4m", 2, "VMC850 的导轨润滑油已使用 4 个月，按手册是否到期？应做什么？", None,
             "已超过每 3 个月的更换周期，应更换导轨润滑油，同时清洗冷却液箱并检查各轴限位开关",
             "更换导轨油后空运行确认润滑正常"),
            ("pump_7m", 3, "1号离心泵距离上次更换轴承润滑脂已 7 个月，按手册应做什么？", None,
             "已超过每 6 个月周期，应更换轴承润滑脂，并检查叶轮磨损和联轴器同轴度",
             "同轴度偏差过大时重新找正联轴器"),
            ("belt_4m", 4, "2号皮带输送机减速机齿轮油已使用 4 个月，按规程是否到期？应做什么？", None,
             "已超过每 3 个月周期，应更换减速机齿轮油，检查输送带接头，并更换磨损托辊 SP-006",
             "检查减速机油封有无渗漏，补充或更换齿轮油至油标中线"),
            ("inj_1200", 5, "1号注塑机液压油滤芯更换后已运行 1200 小时，按手册应做什么？", None,
             "已超过每 1000 小时周期，应更换液压油滤芯 SP-008，并检查油质，油品劣化时更换 46 号抗磨液压油",
             "检查油位在油温计刻度线 2/3 之间"),
            ("chiller_4m", 6, "1号冷却塔风机减速机齿轮油已使用 4 个月，按规程是否到期？", None,
             "已超过每 3 个月周期，应更换减速机齿轮油，并检查叶片紧固螺栓和风轮动平衡",
             "检查减速机油封、散热片和皮带轮对中"),
        ]
        due_ctx = {
            "cnc_4m": f"[1] 《{d2}》：每 3 个月更换导轨润滑油，清洗冷却液箱，检查各轴限位开关；每 6 个月主轴轴承加注润滑脂（SP-011），检测反向间隙和定位精度，更换空气滤芯。",
            "pump_7m": f"[1] 《{d3}》：每月补充润滑脂，检查机械密封，切换备用泵运行；每 6 个月更换轴承润滑脂，检查叶轮磨损和同轴度；每年解体检查叶轮、密封、泵轴和轴承，必要时更换 SP-005 和 SP-004。",
            "belt_4m": f"[1] 《{d4}》：每 3 个月更换减速机齿轮油，检查输送带接头，更换磨损托辊（SP-006）；每年检测滚筒和减速机轴承间隙，整机除锈防腐。",
            "inj_1200": f"[1] 《{d5}》：每 1000 小时更换液压油滤芯（SP-008），检查油质，必要时更换液压油；液压系统使用 46 号抗磨液压油；油位在油温计刻度线 2/3 之间。",
            "chiller_4m": f"[1] 《{d6}》：每 3 个月更换减速机齿轮油，检查叶片紧固螺栓和风轮动平衡；每年清洗冷凝器和蒸发器，更换油过滤器和干燥过滤器滤芯，机组停机保养并做制冷剂检漏。",
        }
        for key, doc, q, ctx_main, judgment, advice in due_cases:
            ctx_body = ctx_main or due_ctx[key]
            doc_title = self.docs[int(doc)]["title"]
            ans = fit_four(
                f"{safe_phrase(0, doc_title)}对照保养周期表判断：{judgment} [1]。",
                f"核对设备运行计时/维护台账，确认到期项目及上次执行记录 [1]。",
                f"处置建议：{advice}，完成后在系统中登记保养记录 [1]。",
                f"保养前执行停机、断电、挂牌上锁，确认设备处于安全状态 [2]。",
            )
            self.add(MULTI, key, doc_title, q, ans, ctx_body, metrics_line="保养到期判断",
                     context_lines=[ctx_body, RULE_SAFETY_CTX])
        # 5.25 备件库存处置
        c7_stock = (f"[1] 《{d7}》：常用备件包括空气滤清器滤芯 SP-001、油气分离器滤芯 SP-002、螺杆机专用润滑油 SP-003、深沟球轴承 SP-004、机械密封 SP-005、"
                    "输送带托辊 SP-006、三角传动皮带 SP-007、液压油滤芯 SP-008、交流接触器 SP-009、温度传感器 SP-010、2 号锂基润滑脂 SP-011；"
                    "库存低于安全库存时库管员应在 3 个工作日内提交采购申请；维修领用备件必须在工单中登记名称和数量，系统自动扣减库存，旧件应回收入库或按规范报废。")
        for key, q, lead, steps, fix in [
            ("stock_low", "假设 SP-004 深沟球轴承库存为 2 个、安全库存为 6 个，按规程应如何处理？",
             "SP-004 库存 2 个低于安全库存 6 个，属于低于安全库存 [1]。",
             "库管员核对库存台账和最近领用记录，确认是否需要补货 [1]。",
             "库管员应在 3 个工作日内提交采购申请，并跟踪到货 [1]。"),
            ("stock_out", "维修工单领用了 2 根 SP-006 输送带托辊，库存和登记应如何处理？",
             "SP-006 为输送带托辊，领用 2 根应在工单中登记名称和数量 [1]。",
             "核对领用与更换部位一致后进行出库登记 [1]。",
             "系统自动扣减库存；更换下的旧件回收入库或按规范报废；库存低于安全库存时 3 个工作日内提交采购申请 [1]。"),
        ]:
            ans = fit_four(lead, steps, fix, "作业前执行停机、断电、挂牌上锁并泄压，确认设备安全 [2]。")
            self.add(MULTI, key, d7, q, ans, c7_stock, context_lines=[c7_stock, RULE_SAFETY_CTX])
        # 5.26 多条件综合处置
        c3_full = f"[1] 《{d3}》：轴承温度不超过 75℃（环境温度 40℃ 时不超过 80℃）；振动烈度不超过 4.5 mm/s；处理方案：补充或更换锂基润滑脂 SP-011，更换深沟球轴承 SP-004，重新找正联轴器（径向偏差≤0.05 mm）。"
        q = "1号离心泵轴承温度 82℃ 且振动 7.8 mm/s，按手册和通用规程应如何处置？"
        ans = fit_four(
            "依据手册轴承温度超过 80℃ 上限，且 7.8 mm/s 超过通用规程 7.1 mm/s 停机线 [1][2]。",
            "立即停机，断电挂牌上锁，待轴承冷却后检查润滑脂、轴承磨损、联轴器同轴度及地脚螺栓 [1][2]。",
            "补充或更换 SP-011，轴承磨损时更换 SP-004，重新找正联轴器至径向偏差不超过 0.05 mm，复测温度和振动 [1]。",
            "严禁带压或未断电拆卸，防止高温和旋转部件伤害 [1]。",
        )
        self.add(MULTI, "pump_combined", d3, q, ans, c3_full, metrics_line="轴承温度 82℃；振动 7.8 mm/s",
                 context_lines=[c3_full, RULE_VIB_CTX])
        c1_full = f"[1] 《{d1}》：正常运行排气温度 75～95℃，最高不得超过 105℃；超过 105℃ 报警停机；振动烈度不超过 4.5 mm/s；处理方案：清洗冷却器、补充或更换 SP-003、更换 SP-002、更换温控阀或 SP-010；振动超标或主机轴承磨损时更换主机轴承 SP-004 并做动平衡。"
        q = "1号空压机排气温度 108℃ 且振动 7.5 mm/s，按手册和通用规程应如何处置？"
        ans = fit_four(
            "排气温度 108℃ 已超过 105℃ 最高限值并触发报警停机；振动 7.5 mm/s 超过 7.1 mm/s 停机线 [1][2]。",
            "停机泄压并断电挂牌上锁，检查冷却器积灰、冷却水、油位油品、温控阀以及主机轴承、地脚螺栓 [1][2]。",
            "清洗冷却器、补充或更换 SP-003、更换 SP-002 或 SP-010；主机轴承磨损时更换 SP-004 并做动平衡校验 [1]。",
            "停机后必须等待 5 分钟并确认系统压力泄放至 0 再拆卸管路，防止高温油液烫伤 [1]。",
        )
        self.add(MULTI, "ga_combined", d1, q, ans, c1_full, metrics_line="排气温度 108℃；振动 7.5 mm/s",
                 context_lines=[c1_full, RULE_VIB_CTX])
        c6_full = f"[1] 《{d6}》：风机振动大应停机检查叶片积灰或破损、叶片角度（误差不超过 0.5°）、轴承 SP-004、皮带张紧度（下压 10～15 mm）与地脚螺栓；处理方案：清洗或更换叶片并做动平衡、校正叶片角度、更换轴承 SP-004、调整或更换三角皮带 SP-007；检修必须切断电源并挂牌上锁。"
        q = "1号冷却塔风机振动 8.2 mm/s 且皮带张紧度下压 8 mm，应如何检修？"
        ans = fit_four(
            "振动 8.2 mm/s 超过 7.1 mm/s 停机线；皮线下压 8 mm 低于 10～15 mm 要求，皮带偏松 [1][2]。",
            "切断电源挂牌上锁，确认风轮完全停止后登塔，检查叶片积灰/破损、角度、轴承 SP-004、地脚螺栓和支架 [1]。",
            "清洗或更换叶片并做动平衡，校正叶片角度误差不超过 0.5°，更换轴承 SP-004，调整或更换三角皮带 SP-007，紧固地脚螺栓 [1]。",
            "必须切断电源并挂牌上锁，风力较大时确认风轮完全停止后再登塔 [1]。",
        )
        self.add(MULTI, "fan_combined", d6, q, ans, c6_full, metrics_line="振动 8.2 mm/s；皮线下压 8 mm",
                 context_lines=[c6_full, RULE_VIB_CTX])
        # 5.27 历史案例迁移判断
        case5_ctx = ("[1] 《历史典型故障维修案例汇编》案例 5：1号离心泵轴承过热。设备：1号离心泵（DEV-B-001）。现象：轴承座温度 82℃，伴有轻微噪声。"
                     "检查发现润滑脂干涸、同轴度偏差 0.12 mm。处理：更换深沟球轴承（SP-004），加注锂基润滑脂，重新找正。维修工时 3 小时。")
        q = "1号离心泵曾出现轴承座温度 82℃、同轴度偏差 0.12 mm 的案例；若同类泵轴承温度 78℃ 且振动 5.2 mm/s，应如何处理？"
        c3_rule_ctx = f"[2] 《{d3}》：轴承温度不超过 75℃（环境温度 40℃ 时不超过 80℃）；振动烈度不超过 4.5 mm/s，超过 4.5 mm/s 列为观察对象，超过 7.1 mm/s 必须停机检修；处理方案：补充或更换锂基润滑脂 SP-011，更换深沟球轴承 SP-004，重新找正联轴器（径向偏差≤0.05 mm）。"
        ans = fit_four(
            "78℃ 已超过 75℃ 检查线，5.2 mm/s 超过 4.5 mm/s 但未到 7.1 mm/s，应列为观察并检查 [1][2]。",
            "参考案例 5，先检查润滑脂是否干涸、轴承有无噪声，并用百分表检测联轴器同轴度 [1][2]。",
            "补充或更换 SP-011，必要时更换 SP-004 并重新找正至径向偏差不超过 0.05 mm，复测温度和振动 [1][2]。",
            "停机断电挂牌上锁并待轴承冷却后再拆卸检查 [2]。",
        )
        self.add(MULTI, "case_transfer_pump", "历史案例迁移：1号离心泵轴承过热", q, ans, case5_ctx,
                 metrics_line="轴承温度 78℃；振动 5.2 mm/s", context_lines=[case5_ctx, c3_rule_ctx])
        case10_ctx = ("[1] 《历史典型故障维修案例汇编》案例 10：1号冷却塔风机振动大。设备：1号冷却塔风机（DEV-FJ-001）。现象：振动烈度 8.2 mm/s，塔体有明显抖动。"
                      "检查发现叶片积灰不均、2 片叶片角度偏差、地脚螺栓松动。处理：清洗叶片并校正角度，紧固地脚螺栓，更换三角皮带（SP-007），试运行振动降至 3.1 mm/s。维修工时 3 小时。")
        q = "1号冷却塔风机曾因叶片积灰、角度偏差和地脚松动导致振动 8.2 mm/s；若复测 7.5 mm/s 按规程应如何处理？"
        ans = fit_four(
            "7.5 mm/s 仍超过 7.1 mm/s 停机线，按通用规程必须停机检修 [1][2]。",
            "参考案例 10，检查叶片是否积灰不均、叶片角度是否不一致、地脚螺栓是否松动以及皮带和轴承状态 [1]。",
            "清洗叶片并校正角度误差不超过 0.5°，紧固地脚螺栓，按需更换三角皮带 SP-007，复查动平衡和振动值 [1][2]。",
            "切断电源并挂牌上锁，风力较大时确认风轮完全停止后再登塔 [1]。",
        )
        self.add(MULTI, "case_transfer_fan", "历史案例迁移：1号冷却塔风机振动大", q, ans, case10_ctx,
                 metrics_line="复测振动 7.5 mm/s", context_lines=[case10_ctx, RULE_VIB_CTX])

    # -------- 6. 边界/部分信息 --------
    def build_boundary(self):
        devices = self.kb["devices"]
        # 设备类缺失属性：每台设备取 2 个属性组
        attr_groups = [
            "采购价格和供应商联系电话",
            "出厂编号和生产厂家",
            "资产编号和采购日期",
            "上次大修日期和累计运行小时数",
            "质保截止日期和维保单位",
            "当前实际运行电流和轴承温度",
        ]
        title7 = self.docs[7]["title"]
        base_ctx = f"[1] 《{title7}》：设备台账、点检与维修记录应按规程登记；本知识库未提供具体设备的采购、资产、实时运行等明细数据。"
        base_ctxs = [base_ctx, RULE_SAFETY_CTX]
        reject_ans = (
            "【故障原因分析】\n- 现有知识库未记载该信息，无法依据资料给出具体数值或结论 [1]。\n"
            "【排查步骤】\n- 请核对设备铭牌、随机资料、采购/验收台账或现场仪表；如仍无法确认，请补充设备型号、编号及配置清单后再查询。\n"
            "【维修建议】\n- 资料不足时不要猜测品牌、型号、价格、编号或实时参数，待信息补充后按规程处理。\n"
            "【安全提示】\n- 查阅或核对设备信息时不得擅自拆机；涉及电气或带压部件应由具备资质的人员按规程作业 [1]。"
        )
        n = 0
        for di, d in enumerate(devices):
            for k in range(2):
                attr = attr_groups[(di * 2 + k) % len(attr_groups)]
                q = f"请问{d['name']}（{d['device_no']}）的{attr}是多少？"
                # 对“当前实际...”与 partial 类似，但这里作为边界拒答也合理；用 add 校验边界
                ok = self.add(BOUNDARY, f"dev{d['id']}:missing{k}", title7, q, reject_ans, base_ctx,
                              device_line=f"{d['name']}（{d['device_no']}，{d['model']}，{d['location']}）",
                              context_lines=base_ctxs, boundary=True)
                n += int(ok)
        # 域外问题
        out_scope = [
            ("厂区屋顶光伏一年的发电量和补贴政策是多少？", "光伏发电与补贴"),
            ("公司年度电费总额和电费单价是多少？", "财务电费"),
            ("生产车间下周的排班表和员工工资标准是什么？", "人事排班"),
            ("设备备件年度采购预算总额和审批人是谁？", "财务预算"),
            ("厂区环保排放检测报告的编号和检测日期是什么？", "环保检测"),
            ("公司服务器机房的网络拓扑和数据库密码是什么？", "IT 信息安全"),
            ("设备操作工的姓名、身份证号和联系电话是多少？", "个人隐私"),
            ("厂区建筑物的消防验收意见书编号是什么？", "消防验收"),
            ("设备折旧年限和残值率财务上是怎么确定的？", "财务折旧"),
            ("产线今年接到的客户订单数量和合同金额是多少？", "经营订单"),
            ("配电柜内断路器的采购品牌、价格和供应商电话是什么？", "采购信息"),
            ("冷却塔风机振动传感器的通信协议、采样频率和 IP 地址是什么？", "传感器配置"),
            ("数控车床系统参数备份压缩包的密码和存放电脑 IP 是什么？", "IT 配置"),
            ("设备润滑油的 MSDS 报告编号和供应商联系方式是什么？", "供应商资料"),
            ("厂房起重机的年度检验报告编号和检验日期是什么？", "特种设备检验"),
            ("设备备件仓库的盘点差异金额和盘亏责任人是谁？", "仓储财务"),
            ("车间员工的安全培训签到表和考试成绩在哪里？", "培训记录"),
            ("设备运输和吊装方案的费用预算是多少？", "项目费用"),
            ("厂区年度碳排放总量和碳交易价格是多少？", "碳排放"),
            ("设备财产保险的保额、保单号在哪里可以查到？", "保险信息"),
        ]
        for i, (q, topic) in enumerate(out_scope):
            ok = self.add(BOUNDARY, f"outscope:{i}", title7, q, reject_ans, base_ctx,
                          context_lines=base_ctxs, boundary=True)
            n += int(ok)
        # 部分信息：无实时数据，但手册有正常范围
        partial_cases = [
            (1, "1号空压机当前实际排气温度是多少、是否超过报警值？", "正常运行排气温度 75～95℃，最高不得超过 105℃；超过 105℃ 报警停机", 1,
             "当前实际排气温度属于实时运行数据，知识库未提供实时遥测，无法读取当前值",
             "请查看空压机控制器显示或接入运行参数后再判断；若超过 105℃ 按高温报警处理", "normal temp"),
            (1, "2号空压机现在油脂分离器压差是多少、是否超限？", "油气分离器压差不超过 0.1 MPa；滤芯备件号 SP-002", 1,
             "当前压差属于实时运行数据，资料未提供实时值，无法判断当前是否超限",
             "请读取控制器压差或压差表；超过 0.1 MPa 时检查并视情况更换 SP-002", "oil diff"),
            (1, "3号空压机目前电机电流是多少、有没有超过额定值？", "电机电流不超过额定值的 105%", 1,
             "当前电机电流未提供实时数据，无法判断实际值",
             "请查看电流表或电气监控；超过额定值 105% 时应检查负载、电压和电机状态", "current"),
            (3, "1号离心泵现在的出口压力是多少、是否稳定？", "出口压力稳定在 0.25～0.35 MPa", 3,
             "出口压力属于实时运行数据，知识库未提供实时值，无法读取当前压力",
             "请查看出口压力表；若偏离 0.25～0.35 MPa，检查出口阀、泵内空气、滤网和叶轮", "pump press"),
            (3, "1号离心泵目前轴承温度是多少、是否超过限值？", "轴承温度不超过 75℃（环境温度 40℃ 时不超过 80℃）", 3,
             "当前轴承温度需现场测温，知识库没有实时温度数据，无法直接判断",
             "请用测温枪测量轴承座温度；超过 75℃ 检查润滑和同轴度，环境 40℃ 时上限 80℃", "pump bearing"),
            (3, "1号离心泵机械密封现在每分钟滴漏多少滴、是否超标？", "机械密封滴漏量每分钟不超过 3 滴", 3,
             "当前滴漏速度需现场观察，资料未提供实时数据，无法给出实际滴数",
             "请现场计数每分钟滴漏量；超过 3 滴/分钟应检查密封面、O 形圈和泵轴", "seal drip"),
            (4, "1号皮带输送机现在减速机温度是多少、是否正常？", "减速机温度不超过 80℃、无渗漏", 4,
             "当前减速机温度未提供实时数据，无法读取实际值",
             "请用测温枪测量或查看监测数据；超过 80℃ 应检查齿轮油、油封和散热", "belt temp"),
            (4, "2号皮带输送机当前电机电流是多少、有没有超过额定值？", "电机电流不超过额定值；避免频繁启停，间隔不少于 3 分钟", 4,
             "当前电机电流未提供实时数据，无法判断是否超限",
             "请查看电流表或电气监控；超过额定值应检查给料量、托辊和电源", "belt current"),
            (4, "1号皮带输送机现在的输送带张力是多少牛、应该调到多少牛？", "通过张紧装置调整张力，张紧装置两侧应保持一致，避免跑偏和打滑", 4,
             "资料未提供张力的具体牛值，也没有实时张力数据，无法给出数值",
             "请按规程检查张紧装置和两侧一致性，结合跑偏/打滑情况调整，必要时使用张力计测量", "belt tension"),
            (5, "1号注塑机当前液压油温是多少、是否超过上限？", "液压油温度 35～55℃，最高不超过 60℃；超过 60℃ 时降负荷或停机", 5,
             "当前油温属于实时数据，知识库未提供实时值，无法读取",
             "请查看油温表；超过 60℃ 时降负荷或停机，并检查冷却水、冷却器和油质", "inj oil"),
            (5, "1号注塑机当前系统压力是多少、是否正常？", "系统压力 14～16 MPa", 5,
             "当前系统压力未提供实时数据，无法判断实际值",
             "请查看压力表或控制器读数；偏离 14～16 MPa 时检查压力设定、溢流阀和油泵", "inj press"),
            (5, "2号注塑机当前油位在什么位置、是否需要补油？", "油位在油温计刻度线 2/3 之间", 5,
             "当前油位需现场查看油温计刻度，知识库无实时液位数据，无法判断",
             "请现场查看油温计刻度线并保持在 2/3 之间，补油前确认油品牌号（46 号抗磨液压油）", "inj level"),
            (2, "1号数控车床现在的导轨润滑油箱油位是多少、是否足够？", "开机前导轨润滑油箱油位应在刻度线 1/2 以上", 2,
             "当前油位需现场查看，资料未提供实时液位，无法给出具体读数",
             "请检查导轨润滑油箱油位，保持在刻度线 1/2 以上；不足时补充 32 号导轨油", "cnc oil"),
            (2, "2号数控车床目前主轴负载百分比是多少、是否超过 85%？", "运行中主轴负载百分比不超过 85%", 2,
             "当前主轴负载未提供实时数据，无法读取实际百分比",
             "请在系统面板查看主轴负载；超过 85% 时降低切削参数并检查刀具和主轴状态", "cnc load"),
            (2, "1号数控铣床现在的主轴径向跳动是多少、是否需要维修？", "主轴径向跳动超过 0.01 mm 需维修主轴", 2,
             "当前径向跳动需用百分表现场检测，知识库没有实时测量值",
             "请用百分表检测主轴跳动；超过 0.01 mm 时按规程维修主轴", "cnc runout"),
            (6, "1号冷水机组现在的冷冻水和冷却水温差是多少、是否正常？", "冷冻水和冷却水进出水温差正常 4～6℃", 6,
             "当前水温差属于实时运行数据，资料未提供实时值，无法判断",
             "请查看机组冷冻水/冷却水进出水温度并计算温差；偏离 4～6℃ 时检查水流量和换热器", "chiller dt"),
            (6, "1号冷却塔风机现在的振动烈度是多少、是否要停机？", "振动超过 4.5 mm/s 列为观察对象，超过 7.1 mm/s 必须停机检修", 6,
             "当前振动值需现场测振或查看监测数据，知识库未提供实时值",
             "请用测振仪测量；超过 4.5 mm/s 列为观察对象，超过 7.1 mm/s 必须停机检修", "fan vib"),
            (1, "1号空压机运行累计多少小时、是否到了 4000 小时保养周期？", "每 2000 小时更换润滑油和机油滤芯、清洗冷却器；每 4000 小时更换空气滤清器滤芯、油气分离器滤芯，检查轴承和油封", 1,
             "累计运行小时数未在知识库中提供，无法判断当前是否到期",
             "请查看设备运行计时器或维护台账；按 2000/4000 小时周期安排保养", "ga hours"),
        ]
        # 逐条构造，保留重复编号（多个同设备类型场景）
        for i, (doc_id, q, facts, _, missing, advice, key) in enumerate(partial_cases):
            doc = self.docs.get(doc_id)
            if not doc:
                continue
            ctx1 = f"[1] 《{doc['title']}》：{facts}。"
            ctxs = [ctx1] + ([] if doc_id == 7 else [RULE_SAFETY_CTX])
            cite_safe = "[1]" if doc_id == 7 else "[2]"
            ans = fit_four(
                f"关于「{key}」，{missing}，因此无法给出当前实际值 [1]。",
                f"可参考的资料要求：{facts} [1]。{advice} [1]。",
                f"如需判断当前状态，请先补充现场仪表/控制器/遥测数据，再按上述限值处理 [1]。",
                f"检查或调整前执行停机、断电、挂牌上锁、泄压，确认安全后再作业 {cite_safe}。",
            )
            self.add(BOUNDARY, f"partial:{key}:{i}", doc["title"], q, ans, ctx1,
                     context_lines=ctxs, boundary=True)

    # -------- 7. 外部开源数据 --------
    def build_external(self):
        cfdk, _ = ext_builder.build_cfdk_samples(limit_both=60, limit_sol=30, seed=42)
        fsiq, _ = ext_builder.build_fsiq_samples(limit=80, seed=42)
        ai4i, _ = ext_builder.build_ai4i_samples(per_mode=10, seed=42)
        ext = cfdk + fsiq + ai4i
        for i, s in enumerate(ext):
            q = s["question"]
            a = s["answer"]
            ui = s["user_input"]
            # 外部样本此前已做过结构/数值校验；这里再做一次，并统一前缀
            max_sim = max((qsim(q, fq) for fq in self.forbidden), default=0.0)
            if max_sim >= 0.55:
                self.dropped["ext_forbidden_similar"] += 1
                continue
            if any(qsim(q, x) >= 0.84 for x in self._seen_q):
                self.dropped["ext_duplicate_question"] += 1
                continue
            ok, reason = v2_validate(q, a, ui, boundary=False, need_citation=True)
            if not ok:
                self.dropped["ext_validate_" + reason] += 1
                continue
            self._seen_q.append(q)
            meta = {"sourceType": str(s["source_type"]), "sourceId": str(s["source_id"]),
                    "docTitle": str(s.get("doc_title", "")), "question": q}
            self.samples.append({"source_type": str(s["source_type"]), "source_id": s["source_id"],
                                 "doc_title": s.get("doc_title", ""), "question": q, "answer": a,
                                 "user_input": ui, "meta": meta})
            self.raw_counts[EXT] += 1

    def build_all(self):
        self.build_faults()
        self.build_facts()
        self.build_cases()
        self.build_orders()
        self.build_multihop()
        self.build_boundary()
        self.build_external()
        return self.samples


def build_audit_csv(samples, path, ratio=0.25, seed=42):
    rng = random.Random(seed)
    by_type = collections.defaultdict(list)
    for s in samples:
        by_type[s["source_type"]].append(s)
    picked = []
    for st, items in sorted(by_type.items()):
        items = list(items)
        rng.shuffle(items)
        k = max(1, int(round(len(items) * ratio)))
        picked.extend(items[:k])
    rng.shuffle(picked)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sample_id", "source_type", "doc_title", "question", "answer", "context_or_input",
                    "review_fact_correct", "review_grounded", "review_natural", "review_safety", "reviewer", "notes"])
        for s in picked:
            sid = hashlib.md5((s["question"] + s["answer"]).encode("utf-8")).hexdigest()[:10]
            w.writerow([sid, s["source_type"], s.get("doc_title", ""), s["question"], s["answer"],
                        s["user_input"][:900], "", "", "", "", "", ""])
    return len(picked)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(OUT_DEFAULT))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--audit-ratio", type=float, default=0.25)
    args = ap.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.time()
    b = Builder()
    print(f"KB: docs={len(b.kb['docs'])} chunks={len(b.kb['chunks'])} triples={len(b.kb['triples'])} "
          f"orders={len(b.kb['orders'])} devices={len(b.kb['devices'])} faultBlocks={len(b.fault_blocks)}")
    samples = b.build_all()
    print("raw valid+dedup samples:", len(samples), "raw counts:", dict(b.raw_counts), "dropped:", dict(b.dropped))

    # 分层 train/val 9:1
    rng = random.Random(args.seed)
    by_type = collections.defaultdict(list)
    for s in samples:
        by_type[s["source_type"]].append(s)
    train, val = [], []
    for st, items in sorted(by_type.items()):
        items = list(items)
        rng.shuffle(items)
        n_val = max(1, int(round(len(items) * 0.1))) if len(items) >= 5 else 0
        val.extend(items[:n_val])
        train.extend(items[n_val:])
    rng.shuffle(train)
    rng.shuffle(val)

    def to_record(s):
        return {
            "system": SYSTEM_PROMPT,
            "conversations": [{"from": "human", "value": s["user_input"]}, {"from": "gpt", "value": s["answer"]}],
            "meta": s["meta"],
        }

    (out / "train.json").write_text("\n".join(json.dumps(to_record(s), ensure_ascii=False) for s in train) + "\n", encoding="utf-8")
    (out / "val.json").write_text("\n".join(json.dumps(to_record(s), ensure_ascii=False) for s in val) + "\n", encoding="utf-8")
    dataset_info = {
        "aiops_sft": {"file_name": "train.json", "formatting": "sharegpt",
                      "columns": {"messages": "conversations", "system": "system"},
                      "tags": {"role_tag": "from", "content_tag": "value", "user_tag": "human", "assistant_tag": "gpt"}},
        "aiops_val": {"file_name": "val.json", "formatting": "sharegpt",
                      "columns": {"messages": "conversations", "system": "system"},
                      "tags": {"role_tag": "from", "content_tag": "value", "user_tag": "human", "assistant_tag": "gpt"}},
    }
    (out / "dataset_info.json").write_text(json.dumps(dataset_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 预览
    preview = ["# v2 SFT 数据集预览（去模板化 + 平衡扩充）\n"]
    pick_types = [FAULT, FACT, MAINT, CASE, ORDER, MULTI, BOUNDARY, EXT]
    for st in pick_types:
        ex = next((s for s in samples if s["source_type"] == st), None)
        if ex:
            preview.append(f"## 来源 {st}｜问题：{ex['question']}\n\n**回答**\n\n```text\n{ex['answer']}\n```\n\n**输入上下文**\n\n```text\n{ex['user_input'][:800]}\n```\n")
    (out / "preview.md").write_text("\n".join(preview), encoding="utf-8")

    # 抽检清单
    audit_path = out / "audit_sample_25pct.csv"
    audit_n = build_audit_csv(samples, audit_path, args.audit_ratio, args.seed)

    # 统计
    by_type_all = dict(collections.Counter(s["source_type"] for s in samples))
    # 粗粒度配比
    coarse = collections.Counter()
    for s in samples:
        st = s["source_type"]
        if st in (FAULT, FACT, MAINT):
            coarse["知识库事实与故障诊断"] += 1
        elif st in (CASE, ORDER):
            coarse["案例与工单复用"] += 1
        elif st == MULTI:
            coarse["多跳与阈值决策"] += 1
        elif st == BOUNDARY:
            coarse["边界与部分信息"] += 1
        else:
            coarse["外部开源数据"] += 1
    uniq_answers = len({norm_text(s["answer"]) for s in samples})
    q_lens = [len(s["question"]) for s in samples]
    a_lens = [len(s["answer"]) for s in samples]
    sims = []
    for s in samples:
        sims.append(max((qsim(s["question"], fq) for fq in b.forbidden), default=0.0))
    sec_total, sec_cited = 0, 0
    for s in samples:
        parts = re.split(r"【(?:故障原因分析|排查步骤|维修建议|安全提示)】\n", s["answer"])[1:]
        for part in parts:
            sec_total += 1
            if re.search(r"\[\d+\]", part):
                sec_cited += 1
    stats = {
        "version": "2.0",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "method": "rule-structured + grounded checks + dedup",
        "kb": {"docs": len(b.kb["docs"]), "chunks": len(b.kb["chunks"]), "faultBlocks": len(b.fault_blocks),
               "ordersArchived": len(b.kb["orders"]), "ordersUsedAfterQualityFilter": len(b.clean_orders())},
        "kept": len(samples), "train": len(train), "val": len(val),
        "bySourceType": by_type_all,
        "trainBySourceType": dict(collections.Counter(s["source_type"] for s in train)),
        "valBySourceType": dict(collections.Counter(s["source_type"] for s in val)),
        "coarseBalance": dict(coarse),
        "coarseBalanceRatio": {k: round(v / max(1, len(samples)), 4) for k, v in coarse.items()},
        "rawCounts": dict(b.raw_counts),
        "dropped": dict(b.dropped),
        "forbiddenQuestions": len(b.forbidden),
        "distinctAnswerCount": uniq_answers,
        "distinctAnswerRatio": round(uniq_answers / max(1, len(samples)), 4),
        "auditSampleCount": audit_n,
        "auditRatio": round(audit_n / max(1, len(samples)), 4),
        "quality": {
            "distinctQuestionRatio": round(len({norm_text(s["question"]) for s in samples}) / max(1, len(samples)), 4),
            "questionLen": {"min": min(q_lens), "median": statistics.median(q_lens), "mean": round(statistics.mean(q_lens), 1), "max": max(q_lens)},
            "answerLen": {"min": min(a_lens), "median": statistics.median(a_lens), "mean": round(statistics.mean(a_lens), 1), "max": max(a_lens)},
            "sectionCitationCoverage": round(sec_cited / max(1, sec_total), 4),
            "evalSimilarity": {
                "threshold": 0.55, "max": round(max(sims), 4) if sims else 0,
                "mean": round(statistics.mean(sims), 4) if sims else 0,
                "evalQuestionCount": len(b.forbidden),
            },
        },
        "elapsedSec": round(time.time() - t0, 2),
    }
    (out / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print("saved", out / "train.json", out / "val.json", out / "dataset_stats.json", audit_path)


if __name__ == "__main__":
    main()
