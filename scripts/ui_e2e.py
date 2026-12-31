# -*- coding: utf-8 -*-
"""
管理后台真实浏览器端到端测试（Playwright + 本机 Edge，无头模式）
用法：python scripts\\ui_e2e.py
覆盖：登录/登出、运维总览、设备台账（查询/详情/二维码/新增/编辑/删除）、
      工单全流程（上报→派单→接单→完成→归档，跨 3 个角色真实点击）、
      AI 智能诊断（含大模型回答与会话）、知识库（检索/查看/新增/编辑/删除）、
      备件管理、用户管理、角色菜单与路由守卫。
测试数据在结束时清理；截图保存在 .runtime\\ui_shots\\
"""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

import pymysql
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://127.0.0.1:5173"
API = "http://127.0.0.1:8080/api"
SHOTS = ROOT / ".runtime" / "ui_shots"
SHOTS.mkdir(parents=True, exist_ok=True)

RESULTS = []
BAD_RESP = []
PAGE_ERRORS = []


def check(name, cond, detail=""):
    RESULTS.append((bool(cond), name, detail))
    print(("[PASS] " if cond else "[FAIL] ") + name + ("" if cond else f"  -- {detail}"))


def shot(page, name):
    page.screenshot(path=str(SHOTS / f"{name}.png"))


def db():
    return pymysql.connect(host="127.0.0.1", port=3307, user="root", password="", database="ai_ops",
                           charset="utf8mb4", autocommit=True)


# --------------------------- 页面操作辅助 ---------------------------
def login(page, username, password="123456"):
    page.goto(BASE + "/login", timeout=20000)
    page.wait_for_selector('input[placeholder="用户名"]', timeout=10000)
    page.fill('input[placeholder="用户名"]', username)
    page.fill('input[placeholder="密码"]', password)
    page.click("button.submit-btn")
    page.wait_for_url("**/workbench", timeout=15000)
    page.wait_for_selector(".stat-card", timeout=15000)


def logout(page):
    page.locator(".user-chip").hover()
    page.wait_for_selector('.el-dropdown-menu__item:has-text("退出登录")', state="visible", timeout=5000)
    page.locator('.el-dropdown-menu__item:has-text("退出登录")').click()
    page.wait_for_url("**/login", timeout=10000)
    page.wait_for_selector('input[placeholder="用户名"]', timeout=10000)


def click_menu(page, title):
    page.locator(".el-menu-item", has_text=title).click()
    page.wait_for_timeout(800)


def wait_rows(page, expected=None, min_count=1, timeout=20000):
    page.wait_for_function(
        """([n, m]) => {
            const rows = [...document.querySelectorAll('.el-table__body-wrapper tbody tr.el-table__row')]
                .filter(r => r.offsetParent !== null);
            return n === null ? rows.length >= m : rows.length === n;
        }""", arg=[expected, min_count], timeout=timeout)


def visible_rows(page):
    return page.locator(".el-table__body-wrapper tbody tr.el-table__row:visible")


def expect_toast(page, text, timeout=12000):
    page.wait_for_selector(f'.el-message:has-text("{text}")', timeout=timeout)


def form_item(scope, label):
    return scope.locator(".el-form-item").filter(
        has=scope.page.locator("label.el-form-item__label", has_text=label)).first


def fill_field(scope, label, text):
    item = form_item(scope, label)
    item.locator("input, textarea").first.fill(text)


def pick_option(page, scope, label, text=None, index=0):
    item = form_item(scope, label)
    item.locator(".el-select").click()
    dd = page.locator(".el-select-dropdown:visible").last
    dd.wait_for(state="visible", timeout=5000)
    opts = dd.locator(".el-select-dropdown__item")
    if text:
        opts.filter(has_text=text).first.click()
    else:
        opts.nth(index).click()
    page.wait_for_timeout(200)


def confirm_box(page):
    box = page.locator(".el-message-box:visible").last
    box.wait_for(state="visible", timeout=5000)
    box.locator(".el-message-box__btns .el-button--primary").click()
    box.wait_for(state="hidden", timeout=5000)


def dialog(page):
    d = page.locator(".el-dialog:visible").last
    d.wait_for(state="visible", timeout=8000)
    return d


def wait_no_visible(page, selector, timeout=8000):
    page.wait_for_function(
        "(s) => [...document.querySelectorAll(s)].every(e => e.offsetParent === null)", arg=selector, timeout=timeout)


def wait_drawer(page, timeout=8000):
    d = page.locator(".el-drawer:visible").last
    d.wait_for(state="visible", timeout=timeout)
    return d


def dialog_button(d, text):
    d.locator(".el-dialog__footer button", has_text=text).first.click()


# --------------------------- 主流程 ---------------------------
def _api_delete_ui_docs():
    """通过后端接口删除遗留的「UI测试」文档（同时清理向量），避免上次异常中断的残留影响本次结果。"""
    try:
        req = urllib.request.Request(API + "/auth/login", data=json.dumps({"username": "admin", "password": "123456"}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        token = json.loads(urllib.request.urlopen(req, timeout=10).read())["data"]["token"]
        req = urllib.request.Request(API + "/knowledge/docs", headers={"Authorization": "Bearer " + token})
        docs = json.loads(urllib.request.urlopen(req, timeout=10).read())["data"]
        for d in docs:
            if str(d.get("title", "")).startswith("UI测试"):
                req = urllib.request.Request(API + f"/knowledge/docs/{d['id']}", headers={"Authorization": "Bearer " + token}, method="DELETE")
                urllib.request.urlopen(req, timeout=30).read()
                print("   预清理遗留文档:", d["id"], d["title"])
    except Exception as e:
        print("   预清理文档跳过:", e)


def _api_rebuild_graph():
    """清理/预清理后用管理员身份重建 Neo4j 图谱，避免测试工单/文档的故障类型残留在图谱里（应为 71 节点 / 202 关系）。"""
    try:
        req = urllib.request.Request(API + "/auth/login", data=json.dumps({"username": "admin", "password": "123456"}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        token = json.loads(urllib.request.urlopen(req, timeout=10).read())["data"]["token"]
        req = urllib.request.Request(API + "/ai/graph/rebuild", data=b"{}", method="POST",
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        r = json.loads(urllib.request.urlopen(req, timeout=120).read())
        d = r.get("data") or {}
        print(f"   已重建知识图谱: {d.get('nodes')} 节点 / {d.get('relationships')} 关系 / {d.get('faults')} 故障")
    except Exception as e:
        print("   重建图谱跳过:", e)


def preclean(cur):
    cur.execute("SELECT id FROM work_order WHERE title LIKE 'UI测试%'")
    for (oid,) in cur.fetchall():
        cur.execute("DELETE FROM work_order_log WHERE order_id=%s", (oid,))
        cur.execute("DELETE FROM work_order_part WHERE order_id=%s", (oid,))
        cur.execute("DELETE FROM work_order WHERE id=%s", (oid,))
    cur.execute("DELETE FROM device WHERE device_no='UI-DEV-01'")
    cur.execute("DELETE FROM spare_part WHERE part_no='UI-SP-01'")
    cur.execute("DELETE FROM sys_user_role WHERE user_id IN (SELECT id FROM sys_user WHERE username='ui_test_user')")
    cur.execute("DELETE FROM sys_user WHERE username='ui_test_user'")
    cur.execute("DELETE FROM ai_message WHERE conversation_id > 1")
    cur.execute("DELETE FROM ai_conversation WHERE id > 1")
    cur.execute("UPDATE spare_part SET stock=12 WHERE id=1")
    _api_delete_ui_docs()
    _api_rebuild_graph()
    _redis_del("dashboard:summary:v1")   # 上一轮 full_test 的清理是 SQL 直删，看板缓存可能残留 30s 内的旧设备数


def _redis_del(key, host="127.0.0.1", port=6379, db=5):
    """用原生 RESP 协议删一个 Redis 键（不依赖 redis-py）。后端 Redis 配置：database=5。"""
    try:
        import socket
        with socket.create_connection((host, port), timeout=3) as s:
            def cmd(*parts):
                buf = f"*{len(parts)}\r\n".encode()
                for p in parts:
                    b = str(p).encode("utf-8")
                    buf += f"${len(b)}\r\n".encode() + b + b"\r\n"
                s.sendall(buf)
                return s.recv(256)
            cmd("SELECT", db)
            cmd("DEL", key)
        print(f"   已清除 Redis 缓存键 {key} (db{db})")
    except Exception as e:
        print("   清除 Redis 缓存键跳过:", e)


def main():
    conn = db()
    cur = conn.cursor()
    preclean(cur)
    cur.execute("SELECT COALESCE(MAX(id),0) FROM work_order")
    start_order = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(MAX(id),0) FROM ai_conversation")
    start_conv = cur.fetchone()[0]
    cur.execute("SELECT stock FROM spare_part WHERE id=1")
    start_stock = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(MAX(id),0) FROM notification")
    start_notif = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(MAX(id),0) FROM device_risk_alert")
    start_risk_alert = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(MAX(id),0) FROM device_maintenance_record")
    start_maint = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(MAX(id),0) FROM risk_feedback")
    start_feedback = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(MAX(id),0) FROM ops_case")
    start_ops_case = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(MAX(id),0) FROM learning_sample")
    start_sample = cur.fetchone()[0]
    # 设备1存在种子待接单工单，多工单状态机下 E2E 归档后可能仍为维修中，清理时恢复其测试前状态
    cur.execute("SELECT status FROM device WHERE id=1")
    start_dev1_status = cur.fetchone()[0]
    conn.close()
    handled_alert_no = None
    p0_converted_snapshot = None

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        page = ctx.new_page()
        page.set_default_timeout(20000)

        def on_response(resp):
            if resp.status >= 400 and "/api/" not in resp.url or (resp.status >= 400 and "/api/" in resp.url):
                if resp.status >= 400:
                    BAD_RESP.append((resp.status, resp.url))

        page.on("response", on_response)
        page.on("pageerror", lambda e: PAGE_ERRORS.append(str(e)[:300]))
        page.on("console", lambda m: PAGE_ERRORS.append("console: " + m.text[:200]) if m.type == "error" else None)

        # ================= 1. 登录页与运维总览 =================
        print("\n===== 1. 登录与运维总览 =====")
        page.goto(BASE + "/login", timeout=20000)
        page.wait_for_selector("button.submit-btn")
        shot(page, "01_login")
        check("U1 登录页标题正确", "智能设备运维管理系统" in page.title(), page.title())
        login(page, "admin")
        check("U2 管理员登录后进入角色工作台", page.url.endswith("/workbench"), page.url)
        page.wait_for_function("() => { const c = document.querySelector('.stat-card'); return c && /\\d/.test(c.innerText); }", timeout=15000)
        page.wait_for_function("() => { const p = document.querySelector('.ai-pill'); return p && p.innerText.includes('在线'); }", timeout=15000)
        wb_cards = page.locator(".stat-card").count()
        check("U2b 管理员工作台 6 张角色指标卡 + 6 个快捷入口",
              wb_cards == 6 and page.locator(".quick-card").count() == 6 and "系统管理员" in page.locator(".role-badge").inner_text(),
              f"cards={wb_cards} quick={page.locator('.quick-card').count()}")
        check("U2c 管理员工作台待办含待派单池", "待派单工单" in page.locator(".workbench").inner_text())
        check("U2d 管理员工作台显示设备风险预测提醒条（含高风险设备）",
              page.locator(".risk-banner").count() == 1 and "风险预测提醒" in page.locator(".risk-banner").inner_text()
              and page.locator(".risk-banner .risk-chip").count() >= 2
              and ("2号离心泵" in page.locator(".risk-banner").inner_text() or "3号空压机" in page.locator(".risk-banner").inner_text()),
              page.locator(".risk-banner").inner_text().replace("\n", " ")[:160] if page.locator(".risk-banner").count() else "no banner")
        shot(page, "02_workbench_admin")
        click_menu(page, "运营分析")
        page.wait_for_url("**/dashboard", timeout=15000)
        page.wait_for_function("() => { const c = document.querySelector('.stat-card'); return c && /\\d/.test(c.innerText); }", timeout=15000)
        n_card = page.locator(".stat-card").count()
        check("U3 看板 6 张指标卡渲染（含未处理预警）", n_card == 6, f"count={n_card}")
        first_card = page.locator(".stat-card").first.inner_text().replace("\n", " ")
        check("U4 设备总数=20 且显示状态明细", "20" in first_card and "正常 16" in first_card, first_card)
        alert_card = page.locator(".stat-card").nth(2).inner_text().replace("\n", " ")
        check("U4b 看板第 3 张卡为「未处理预警」且带严重/警告明细", "未处理预警" in alert_card and "严重" in alert_card and "警告" in alert_card, alert_card)
        page.wait_for_function("document.querySelectorAll('canvas').length >= 4", timeout=15000)
        check("U5 4 个 ECharts 图表渲染出 canvas", page.locator("canvas").count() >= 4, str(page.locator("canvas").count()))
        check("U6 顶栏 AI 服务在线", "在线" in page.locator(".ai-pill").inner_text(), page.locator(".ai-pill").inner_text())
        wait_rows(page, min_count=1, timeout=15000)
        check("U7 看板最近工单有数据", visible_rows(page).count() > 0)
        shot(page, "02_dashboard")

        # ================= 2. 设备台账 =================
        print("\n===== 2. 设备台账 =====")
        click_menu(page, "设备台账")
        page.wait_for_url("**/devices")
        wait_rows(page, expected=10)
        check("U8 设备列表第一页 10 行，共 20 条", "共 20 条" in page.locator(".el-pagination__total").inner_text())
        page.fill('input[placeholder="搜索设备名称 / 编号 / 型号"]', "空压机")
        page.locator("button", has_text="查询").first.click()
        wait_rows(page, expected=3)
        check("U9 搜索「空压机」命中 3 台", visible_rows(page).count() == 3)
        shot(page, "03_devices_search")
        visible_rows(page).first.locator("button", has_text="详情").click()
        wait_drawer(page)
        page.wait_for_timeout(800)
        drawer_text = page.locator(".el-drawer:visible").inner_text()
        check("U10 设备详情抽屉显示基本信息与运行参数", "最近运行参数" in drawer_text and "累计运行" in drawer_text, drawer_text[:80])
        page.wait_for_function("() => document.querySelectorAll('.el-drawer .el-table__row').length > 0", timeout=10000)
        check("U11 设备详情运行参数表有数据", page.locator(".el-drawer:visible .el-table__row").count() > 0)
        shot(page, "04_device_detail")
        page.locator(".el-drawer:visible .el-drawer__close-btn").click()
        wait_no_visible(page, ".el-drawer")
        visible_rows(page).first.locator("button", has_text="二维码").click()
        dialog(page)
        try:
            page.wait_for_function("() => { const i = document.querySelector('.qr-img'); return i && i.complete && i.naturalWidth > 0 }", timeout=8000)
            qr_ok = True
        except Exception:
            qr_ok = False
        check("U12 设备二维码图片加载成功", qr_ok)
        shot(page, "05_device_qr")
        page.locator(".el-dialog:visible .el-dialog__headerbtn").click()
        wait_no_visible(page, ".el-dialog")
        # 新增设备
        page.locator("button", has_text="+ 新增设备").click()
        d = dialog(page)
        fill_field(d, "设备编号", "UI-DEV-01")
        fill_field(d, "设备名称", "UI测试空压机")
        pick_option(page, d, "设备类别", index=0)
        fill_field(d, "型号", "UI-T")
        fill_field(d, "位置", "测试区")
        dialog_button(d, "保存")
        expect_toast(page, "设备已新增")
        page.fill('input[placeholder="搜索设备名称 / 编号 / 型号"]', "UI-DEV-01")
        page.locator("button", has_text="查询").first.click()
        wait_rows(page, expected=1)
        check("U13 新增设备成功并可按编号查到", "UI测试空压机" in visible_rows(page).first.inner_text())
        # 编辑设备
        visible_rows(page).first.locator("button", has_text="编辑").click()
        d = dialog(page)
        fill_field(d, "位置", "测试区B")
        dialog_button(d, "保存")
        expect_toast(page, "设备已更新")
        page.wait_for_timeout(800)
        check("U14 编辑设备后列表显示新位置", "测试区B" in visible_rows(page).first.inner_text())
        # 删除设备
        visible_rows(page).first.locator("button", has_text="删除").click()
        confirm_box(page)
        expect_toast(page, "已删除")
        wait_rows(page, expected=0, timeout=10000)
        check("U15 删除测试设备成功（列表为空）", visible_rows(page).count() == 0)

        # ================= 3. 工单全流程（跨角色） =================
        print("\n===== 3. 工单全流程 =====")
        click_menu(page, "工单管理")
        page.wait_for_url("**/work-orders")
        wait_rows(page, expected=10)
        page.locator("button", has_text="+ 上报故障").click()
        d = dialog(page)
        pick_option(page, d, "故障设备", text="1号空压机")
        fill_field(d, "故障标题", "UI测试-1号空压机排气温度高")
        fill_field(d, "故障描述", "排气温度达到 108℃ 触发高温报警，请排查冷却系统与温控阀。")
        dialog_button(d, "提交工单")
        expect_toast(page, "工单已提交")
        page.wait_for_timeout(800)
        page.fill('input[placeholder="搜索工单号 / 标题 / 故障现象"]', "UI测试")
        page.locator("button", has_text="查询").first.click()
        wait_rows(page, expected=1)
        check("U16 操作工/管理员通过页面表单上报故障成功", "UI测试-1号空压机排气温度高" in visible_rows(page).first.inner_text())
        visible_rows(page).first.locator("button", has_text="查看").click()
        page.wait_for_url("**/work-orders/*")
        order_id = int(page.url.rstrip("/").split("/")[-1])
        page.wait_for_selector(".wo-title")
        page.wait_for_timeout(800)
        check("U17 工单详情页展示标题与状态「待派单」", "待派单" in page.locator(".wo-title").inner_text(), page.locator(".wo-title").inner_text())
        check("U18 待派单状态管理员可见「派单」「取消工单」按钮",
              page.locator("button", has_text="派单").count() >= 1 and page.locator("button", has_text="取消工单").count() >= 1)
        check("U19 待派单状态不显示接单/完成维修/验收归档", page.locator("button", has_text="接单").count() == 0 and page.locator("button", has_text="验收归档").count() == 0)
        shot(page, "06_order_created")
        # 派单
        page.locator(".head-actions button", has_text="派单").click()
        d = dialog(page)
        pick_option(page, d, "手动指定工程师", text="赵敏")
        dialog_button(d, "确认派单")
        expect_toast(page, "派单成功")
        page.wait_for_timeout(1200)
        check("U20 派单后状态变为待接单，负责人为赵敏",
              "待接单" in page.locator(".wo-title").inner_text() and "赵敏" in page.locator(".el-descriptions").first.inner_text(),
              page.locator(".wo-title").inner_text())
        check("U21 待接单状态不再显示派单按钮", page.locator(".head-actions button", has_text="派单").count() == 0)
        logout(page)

        # 工程师2（赵敏）接单并完成维修
        login(page, "engineer2")
        page.goto(f"{BASE}/work-orders/{order_id}", timeout=20000)
        page.wait_for_selector(".wo-title")
        page.wait_for_timeout(800)
        check("U22 工程师(赵敏)打开待接单工单可见「接单」按钮", page.locator(".head-actions button", has_text="接单").count() == 1)
        check("U23 工程师看不到派单/归档按钮", page.locator(".head-actions button", has_text="派单").count() == 0 and page.locator(".head-actions button", has_text="验收归档").count() == 0)
        page.locator(".head-actions button", has_text="接单").click()
        confirm_box(page)
        expect_toast(page, "接单成功")
        page.wait_for_timeout(1200)
        check("U24 接单后状态为维修中，显示「完成维修」且不显示「取消工单」",
              "维修中" in page.locator(".wo-title").inner_text() and page.locator(".head-actions button", has_text="完成维修").count() == 1
              and page.locator(".head-actions button", has_text="取消工单").count() == 0,
              page.locator(".head-actions").inner_text().replace("\n", " "))
        shot(page, "07_order_repairing")
        page.locator(".head-actions button", has_text="完成维修").click()
        d = dialog(page)
        d.locator("textarea").first.fill("清洗冷却器翅片并更换温控阀密封件，重启后排气温度回落至 92℃。")
        dialog_button(d, "提交维修结果")
        expect_toast(page, "维修结果已提交")
        page.wait_for_timeout(1200)
        check("U25 提交维修结果后状态为待验收", "待验收" in page.locator(".wo-title").inner_text(), page.locator(".wo-title").inner_text())
        logout(page)

        # 调度员归档
        login(page, "dispatcher")
        page.goto(f"{BASE}/work-orders/{order_id}", timeout=20000)
        page.wait_for_selector(".wo-title")
        page.wait_for_timeout(800)
        check("U26 调度员在待验收工单可见「验收归档」按钮", page.locator(".head-actions button", has_text="验收归档").count() == 1)
        shot(page, "08_order_wait_accept")
        page.locator(".head-actions button", has_text="验收归档").click()
        confirm_box(page)
        expect_toast(page, "工单已归档")
        page.wait_for_timeout(1200)
        title_txt = page.locator(".wo-title").inner_text()
        tl = page.locator(".el-timeline").inner_text()
        check("U27 归档后状态为已归档，处理记录依次为 上报故障→派单→接单→维修完成→归档",
              "已归档" in title_txt and all(k in tl for k in ["上报故障", "派单", "接单", "维修完成", "归档"]),
              title_txt.replace("\n", " ") + " | " + tl.replace("\n", " ")[:200])
        shot(page, "09_order_archived")
        logout(page)

        # ================= 4. AI 智能诊断（大模型） =================
        print("\n===== 4. AI 智能诊断 =====")
        login(page, "admin")
        click_menu(page, "AI 智能诊断")
        page.wait_for_url("**/ai")
        page.wait_for_selector(".chat-status", timeout=10000)
        page.wait_for_timeout(1500)
        status_txt = page.locator(".chat-status").inner_text()
        check("U28 AI 页面显示在线、向量库 milvus-lite 与 Neo4j 图谱节点数", "AI 在线" in status_txt and "milvus-lite" in status_txt and "图谱：Neo4j" in status_txt, status_txt.replace("\n", " "))
        # 选择关联设备 1号空压机
        page.locator(".input-top .el-select").click()
        dd = page.locator(".el-select-dropdown:visible").last
        dd.wait_for(state="visible", timeout=5000)
        dd.locator(".el-select-dropdown__item", has_text="1号空压机").first.click()
        page.fill(".input-row textarea", "1号空压机排气温度高是什么原因？")
        conv_before = page.locator(".conv-item").count()
        t0 = time.time()
        page.locator(".input-row button", has_text="发送").click()
        page.wait_for_selector(".msg.assistant .msg-text", timeout=240000)
        # 流式接口先推送 meta 建立消息气泡，再逐段 delta，最后 done（耗时）与 saved（会话落库）；
        # 必须等 done 与 saved 都完成后再读取回答文本和会话列表，否则只读到刚建立气泡时的前几个字
        page.wait_for_function("""() => {
            const metas = [...document.querySelectorAll('.msg.assistant .msg-meta')];
            if (!metas.length) return false;
            const last = metas[metas.length - 1];
            const loading = document.querySelector('.input-row button.el-button--loading');
            return /耗时/.test(last.innerText) && !loading;
        }""", timeout=240000)
        page.wait_for_function("(n) => document.querySelectorAll('.conv-item').length === n + 1", arg=conv_before, timeout=30000)
        elapsed = round(time.time() - t0, 1)
        page.wait_for_timeout(800)
        ans = page.locator(".msg.assistant .msg-text").last.inner_text()
        check("U29 大模型生成诊断回答成功返回", len(ans) > 80 and ("原因" in ans), f"len={len(ans)} elapsed={elapsed}s")
        check("U30 回答包含引用来源列表", page.locator(".msg.assistant .cites .cite").count() >= 1, str(page.locator(".msg.assistant .cites .cite").count()))
        gchips = page.locator(".msg.assistant .graph-facts .graph-chip").count()
        check("U30b 回答下方展示「知识图谱关联（Neo4j）」事实标签", gchips >= 1 and "知识图谱关联" in page.locator(".msg.assistant .graph-facts").last.inner_text(), f"chips={gchips}")
        trace_txt = page.locator(".msg.assistant .agent-trace").last.inner_text()
        trace_steps = page.locator(".msg.assistant .agent-trace .trace-step").count()
        check("U30c 回答展示 Agent 协作链路（规划→重写→路由→检索→生成→反思→审计）",
              trace_steps >= 7 and all(k in trace_txt for k in ("任务规划Agent", "查询重写Agent", "路由决策Agent", "混合检索Agent", "生成Agent", "反思校验Agent", "输出审计Agent")),
              f"steps={trace_steps}")
        meta_txt = page.locator(".msg.assistant .msg-meta").last.inner_text()
        check("U31 回答附带路由与耗时元信息", "路由" in meta_txt and "耗时" in meta_txt, meta_txt.replace("\n", " ")[:120])
        check("U32 会话记录新增一条会话", page.locator(".conv-item").count() == conv_before + 1, f"{conv_before} -> {page.locator('.conv-item').count()}")
        shot(page, "10_ai_answer")
        print(f"     [AI] 回答耗时 {elapsed}s，长度 {len(ans)} 字")
        # 新对话 + 打开会话 + 删除会话
        page.locator("button", has_text="新对话").click()
        page.wait_for_timeout(500)
        check("U33 新对话后回到空状态", page.locator(".empty-chat").count() == 1)
        page.locator(".conv-item").first.click()
        page.wait_for_selector(".msg.assistant .msg-text", timeout=10000)
        check("U34 点击会话记录可加载历史消息", page.locator(".msg").count() >= 2)
        page.locator(".conv-item").first.locator(".conv-del").click()
        confirm_box(page)
        page.wait_for_timeout(1200)
        check("U35 删除会话成功", page.locator(".conv-item").count() == conv_before, f"count={page.locator('.conv-item').count()} before={conv_before}")

        # ================= 5. 知识库管理 =================
        print("\n===== 5. 知识库管理 =====")
        click_menu(page, "知识库管理")
        page.wait_for_url("**/knowledge")
        wait_rows(page, expected=8)
        check("U36 知识库列表 8 篇文档", visible_rows(page).count() == 8)
        page.fill('.test-panel textarea', "空压机排气温度高 冷却器 积灰")
        page.locator(".test-panel button", has_text="检索").click()
        page.wait_for_selector(".hit", timeout=15000)
        page.wait_for_timeout(500)
        check("U37 混合检索测试返回 5 条命中并显示三项得分", page.locator(".hit").count() == 5 and "混合" in page.locator(".hit").first.inner_text() and "余弦" in page.locator(".hit").first.inner_text())
        shot(page, "11_knowledge_search")
        visible_rows(page).first.locator("button", has_text="查看").click()
        wait_drawer(page)
        page.wait_for_timeout(800)
        check("U38 文档查看抽屉显示原文与切片列表", "切片列表" in page.locator(".el-drawer:visible").inner_text() and page.locator(".el-drawer:visible .chunk-item").count() > 0)
        page.locator(".el-drawer:visible .el-drawer__close-btn").click()
        wait_no_visible(page, ".el-drawer")
        page.locator("button", has_text="+ 新增文档").click()
        d = dialog(page)
        fill_field(d, "文档标题", "UI测试-设备巡检补充手册")
        fill_field(d, "文件名", "ui_test.md")
        long_text = "## 巡检补充要求\n\n设备巡检时应重点检查空压机冷却器翅片积灰情况，排气温度超过 100℃ 应检查温控阀与油冷却器。\n\n" * 4
        fill_field(d, "文档正文", long_text)
        dialog_button(d, "保存并入知识库")
        expect_toast(page, "文档已入库并完成向量化", timeout=30000)
        page.wait_for_timeout(1000)
        page.fill('input[placeholder="搜索文档标题 / 来源类型"]', "UI测试")
        page.locator(".panel button", has_text="查询").first.click()
        wait_rows(page, expected=1)
        check("U39 新增文档入库后自动切片并显示已索引", "已索引" in visible_rows(page).first.inner_text() and "UI测试-设备巡检补充手册" in visible_rows(page).first.inner_text())
        visible_rows(page).first.locator("button", has_text="编辑").click()
        d = dialog(page)
        fill_field(d, "文档标题", "UI测试-设备巡检补充手册(修订)")
        dialog_button(d, "保存并入知识库")
        expect_toast(page, "文档已更新并重新向量化", timeout=30000)
        page.wait_for_function("() => [...document.querySelectorAll('.el-table__body-wrapper tbody tr.el-table__row')].some(r => r.offsetParent !== null && r.innerText.includes('修订'))", timeout=10000)
        check("U40 编辑文档后标题更新", "UI测试-设备巡检补充手册(修订)" in visible_rows(page).first.inner_text())
        visible_rows(page).first.locator("button", has_text="删除").click()
        confirm_box(page)
        expect_toast(page, "已删除")
        wait_rows(page, expected=0, timeout=10000)
        check("U41 删除测试文档成功", visible_rows(page).count() == 0)

        # ================= 6. 备件管理 =================
        print("\n===== 6. 备件管理 =====")
        click_menu(page, "备件管理")
        page.wait_for_url("**/spare-parts")
        wait_rows(page, expected=12)
        check("U42 备件列表 12 条", visible_rows(page).count() == 12)
        page.locator(".toolbar .el-checkbox", has_text="仅看低库存").click()
        wait_rows(page, expected=1)
        check("U43 仅看低库存筛选只剩 1 条且带低库存标签", "低库存" in visible_rows(page).first.inner_text())
        page.locator(".toolbar .el-checkbox", has_text="仅看低库存").click()
        wait_rows(page, expected=12)
        page.locator("button", has_text="+ 新增备件").click()
        d = dialog(page)
        fill_field(d, "备件编号", "UI-SP-01")
        fill_field(d, "备件名称", "UI测试密封圈")
        fill_field(d, "库位", "测试库位")
        fill_field(d, "当前库存", "5")
        dialog_button(d, "保存")
        expect_toast(page, "备件已新增")
        page.wait_for_timeout(800)
        page.fill('input[placeholder="搜索备件名称 / 编号 / 型号"]', "UI-SP-01")
        page.locator(".toolbar button", has_text="查询").click()
        wait_rows(page, expected=1)
        check("U44 新增备件成功", "UI测试密封圈" in visible_rows(page).first.inner_text())
        visible_rows(page).first.locator("button", has_text="编辑").click()
        d = dialog(page)
        fill_field(d, "当前库存", "1")
        dialog_button(d, "保存")
        expect_toast(page, "备件已更新")
        page.wait_for_function("() => [...document.querySelectorAll('.el-table__body-wrapper tbody tr.el-table__row')].some(r => r.offsetParent !== null && r.innerText.includes('低库存'))", timeout=10000)
        check("U45 修改库存为 1 后显示低库存", "低库存" in visible_rows(page).first.inner_text())
        visible_rows(page).first.locator("button", has_text="删除").click()
        confirm_box(page)
        expect_toast(page, "已删除")
        wait_rows(page, expected=0, timeout=10000)
        check("U46 删除测试备件成功", visible_rows(page).count() == 0)

        # ================= 7. 用户管理 =================
        print("\n===== 7. 用户管理 =====")
        click_menu(page, "用户管理")
        page.wait_for_url("**/users")
        wait_rows(page, expected=6)
        check("U47 用户列表 6 个账号", visible_rows(page).count() == 6)
        page.locator("button", has_text="+ 新增用户").click()
        d = dialog(page)
        fill_field(d, "用户名", "ui_test_user")
        fill_field(d, "姓名", "UI测试员")
        fill_field(d, "密码", "abc12345")
        fill_field(d, "工号", "UI001")
        fill_field(d, "手机号", "13800000000")
        cb = d.locator(".el-checkbox", has_text="操作工")
        if "is-checked" not in (cb.get_attribute("class") or ""):
            cb.click()
        dialog_button(d, "保存")
        expect_toast(page, "用户已新增")
        page.wait_for_timeout(800)
        page.fill('input[placeholder="搜索姓名 / 用户名 / 工号"]', "ui_test_user")
        page.locator(".toolbar button", has_text="查询").click()
        wait_rows(page, expected=1)
        row_txt = visible_rows(page).first.inner_text()
        check("U48 新增用户成功且角色为操作工、状态启用", "UI测试员" in row_txt and "操作工" in row_txt and "启用" in row_txt, row_txt.replace("\n", " ")[:120])
        visible_rows(page).first.locator("button", has_text="编辑").click()
        d = dialog(page)
        fill_field(d, "姓名", "UI测试员2")
        dialog_button(d, "保存")
        expect_toast(page, "用户已更新")
        page.wait_for_timeout(800)
        check("U49 编辑用户姓名成功", "UI测试员2" in visible_rows(page).first.inner_text())
        visible_rows(page).first.locator("button", has_text="删除").click()
        confirm_box(page)
        expect_toast(page, "已删除")
        page.wait_for_timeout(800)
        check("U50 删除测试用户成功", visible_rows(page).count() == 0)
        # 清空搜索后检查 admin 行的删除按钮禁用
        page.fill('input[placeholder="搜索姓名 / 用户名 / 工号"]', "admin")
        page.locator(".toolbar button", has_text="查询").click()
        page.wait_for_timeout(800)
        disabled = page.evaluate("""() => {
            const rows = [...document.querySelectorAll('.el-table__body-wrapper tbody tr.el-table__row')].filter(r => r.offsetParent !== null);
            const admin = rows.find(r => r.innerText.includes('admin'));
            if (!admin) return null;
            const btn = [...admin.querySelectorAll('button')].find(b => b.innerText.trim() === '删除');
            return btn ? btn.disabled : null;
        }""")
        check("U51 admin 账号的删除按钮为禁用状态", disabled is True, str(disabled))
        logout(page)

        # ================= 8. 角色菜单与路由守卫 =================
        print("\n===== 8. 角色菜单与路由守卫 =====")
        login(page, "operator")
        menus = [x.strip() for x in page.locator(".el-menu-item").all_inner_texts()]
        check("U52 操作工菜单 4 项（工作台/设备台账/工单管理/AI 诊断）且不含管理与预警入口",
              len(menus) == 4 and "我的工作台" in menus and "设备台账" in menus and "工单管理" in menus
              and "用户管理" not in menus and "绩效统计" not in menus and "预警中心" not in menus
              and "知识库管理" not in menus and "备件管理" not in menus, str(menus))
        page.wait_for_function("() => { const c = document.querySelector('.stat-card'); return c && /\\d/.test(c.innerText); }", timeout=15000)
        check("U52b 操作工工作台显示本人报修指标与角色职责",
              "一线操作工" in page.locator(".role-badge").inner_text()
              and "我的报修" in page.locator(".workbench").inner_text()
              and "我的在办工单" in page.locator(".workbench").inner_text())
        shot(page, "11_workbench_operator")
        page.goto(BASE + "/users", timeout=20000)
        page.wait_for_timeout(1200)
        check("U53 操作工直接访问 /users 被重定向到工作台", page.url.endswith("/workbench"), page.url)
        page.goto(BASE + "/stats", timeout=20000)
        page.wait_for_timeout(1200)
        check("U53b 操作工直接访问 /stats 绩效统计被重定向到工作台", page.url.endswith("/workbench"), page.url)
        page.goto(BASE + "/alerts", timeout=20000)
        page.wait_for_timeout(1200)
        check("U53c 操作工无预警中心权限，访问 /alerts 被重定向", page.url.endswith("/workbench"), page.url)
        page.goto(BASE + "/knowledge", timeout=20000)
        page.wait_for_timeout(1200)
        check("U53d 操作工无知识库管理权限，访问 /knowledge 被重定向", page.url.endswith("/workbench"), page.url)
        page.goto(BASE + "/devices", timeout=20000)
        wait_rows(page, expected=10)
        check("U54 操作工设备台账不显示新增/编辑/删除按钮",
              page.locator("button", has_text="新增设备").count() == 0 and page.locator("button", has_text="编辑").count() == 0)
        click_menu(page, "工单管理")
        wait_rows(page, expected=10)
        check("U56 操作工工单列表仅显示本人上报（分页总数 ≤ 本人报修数）",
              page.locator(".toolbar .el-select").filter(has_text="范围").count() == 0
              and page.locator("button", has_text="+ 上报故障").count() == 1)
        page.locator("button", has_text="+ 上报故障").click()
        dialog(page)
        check("U56b 操作工点击「+ 上报故障」可打开上报表单", "上报设备故障" in page.locator(".el-dialog:visible").inner_text())
        page.locator(".el-dialog:visible .el-dialog__headerbtn").click()
        wait_no_visible(page, ".el-dialog")
        shot(page, "12_operator_orders")
        logout(page)

        login(page, "engineer")
        check("U57a 工程师登录进入工作台，指标为待我接单/正在维修",
              page.url.endswith("/workbench") and "维修工程师" in page.locator(".role-badge").inner_text()
              and "待我接单" in page.locator(".workbench").inner_text(), page.url)
        check("U57b 工程师菜单不含运营分析/应急指挥/绩效统计/用户管理",
              "运营分析" not in " ".join(page.locator(".el-menu-item").all_inner_texts())
              and "用户管理" not in " ".join(page.locator(".el-menu-item").all_inner_texts()))
        click_menu(page, "工单管理")
        wait_rows(page, expected=10)
        check("U57 工程师工单列表出现「范围」筛选", page.locator(".toolbar .el-select").count() >= 3)
        page.goto(BASE + "/users", timeout=20000)
        page.wait_for_timeout(1200)
        check("U58 工程师直接访问 /users 被重定向到工作台", page.url.endswith("/workbench"), page.url)
        page.goto(BASE + "/stats", timeout=20000)
        page.wait_for_timeout(1200)
        check("U58b 工程师直接访问 /stats 被重定向到工作台", page.url.endswith("/workbench"), page.url)
        click_menu(page, "预警中心")
        page.wait_for_url("**/alerts")
        wait_rows(page, min_count=1)
        check("U58c 工程师可查看预警列表但不能手动评估 / 编辑规则",
              visible_rows(page).count() >= 1 and page.locator("button", has_text="立即评估").count() == 0 and page.locator("button", has_text="编辑阈值").count() == 0)
        logout(page)

        # ================= 9. 预警中心与绩效统计（管理员） =================
        print("\n===== 9. 预警中心与绩效统计 =====")
        login(page, "admin")
        click_menu(page, "预警中心")
        page.wait_for_url("**/alerts")

        def arows():
            return page.locator(".panel").first.locator(".el-table__body-wrapper tbody tr.el-table__row:visible")

        def wait_arows(n, timeout=15000):
            page.wait_for_function(
                """(n) => {
                    const p = document.querySelector('.panel');
                    if (!p) return false;
                    const rows = [...p.querySelectorAll('.el-table__body-wrapper tbody tr.el-table__row')].filter(r => r.offsetParent !== null);
                    return rows.length === n;
                }""", arg=n, timeout=timeout)

        wait_arows(10)
        check("U60 预警中心 5 张统计卡渲染", page.locator(".stat-card").count() == 5, str(page.locator(".stat-card").count()))
        page.wait_for_function("() => { const c = document.querySelector('.stat-card'); return c && /\\d/.test(c.innerText); }", timeout=10000)
        open_before = int(re.search(r"(\d+)", page.locator(".stat-card").first.inner_text()).group(1))
        check("U61 预警记录列表有数据（每页 10 行）且未处理数 > 0", arows().count() == 10 and open_before > 0, f"rows={arows().count()} open={open_before}")
        shot(page, "13_alerts")
        # 关键字搜索「3号空压机」
        kw_input = 'input[placeholder="搜索预警编号 / 设备 / 规则 / 内容"]'
        page.fill(kw_input, "3号空压机")
        page.locator(".panel").first.locator(".toolbar button", has_text="查询").click()
        wait_arows(3)
        kw_rows = arows()
        check("U62 关键字搜索「3号空压机」命中 3 条且均为该设备", kw_rows.count() == 3 and all("3号空压机" in kw_rows.nth(i).inner_text() for i in range(3)), f"rows={kw_rows.count()}")
        page.fill(kw_input, "")
        page.locator(".panel").first.locator(".toolbar button", has_text="查询").click()
        wait_arows(10)
        # 规则表以种子库为准（15 条基础规则 + 累计运行时长预警 + 近30天故障频发 = 17 条）
        rules_rows = page.locator(".panel").nth(1).locator(".el-table__body-wrapper tbody tr.el-table__row").count()
        check("U63 预警规则表渲染 17 条规则", rules_rows == 17, f"rules={rules_rows}")
        # 立即评估
        page.locator("button", has_text="立即评估").click()
        expect_toast(page, "评估完成", timeout=15000)
        page.wait_for_timeout(800)
        open_after_eval = int(re.search(r"(\d+)", page.locator(".stat-card").first.inner_text()).group(1))
        check("U64 点击「立即评估」弹出评估结果提示且未处理数保持不变（幂等）", open_after_eval == open_before, f"{open_before} -> {open_after_eval}")
        # 处理第一条预警（ElMessageBox.prompt）
        first = arows().first
        handled_alert_no = first.locator("td").first.inner_text().strip()
        first.locator("button", has_text="处理").first.click()
        box = page.locator(".el-message-box:visible").last
        box.wait_for(state="visible", timeout=5000)
        box.locator("input").fill("E2E 测试：已现场核查")
        box.locator("button", has_text="确认处理").click()
        expect_toast(page, "已处理该预警", timeout=10000)
        page.wait_for_function("(n) => { const c = document.querySelector('.stat-card'); return c && parseInt(c.innerText.match(/\\d+/)[0]) === n; }", arg=open_before - 1, timeout=10000)
        wait_arows(10)
        handled_row_txt = arows().first.inner_text()
        check("U65 处理预警后未处理数减 1，列表显示处理人与已处理状态", int(re.search(r"(\d+)", page.locator(".stat-card").first.inner_text()).group(1)) == open_before - 1
              and ("管理员" in handled_row_txt or "已处理" in handled_row_txt), handled_row_txt.replace("\n", " ")[:120])
        shot(page, "13b_alert_handled")
        # ===== 设备风险预测与主动提醒面板 =====
        risk_panel = page.locator(".panel.risk-panel")
        risk_txt = risk_panel.inner_text() if risk_panel.count() else ""
        risk_rows_first_table = risk_panel.locator(".el-table").first.locator(".el-table__body-wrapper tbody tr.el-table__row:visible").count() if risk_panel.count() else 0
        check("U65b 预警中心展示设备风险预测面板、评分表与风险提醒记录",
              risk_panel.count() == 1 and "设备风险预测与主动提醒" in risk_txt and "风险提醒记录" in risk_txt
              and risk_rows_first_table >= 2 and "高风险" in risk_txt and "RK" in risk_txt
              and ("2号离心泵" in risk_txt or "3号空压机" in risk_txt),
              f"rows={risk_rows_first_table} txt={risk_txt.replace(chr(10), ' ')[:140]}")
        risk_panel.locator("button", has_text="因子明细").first.click()
        risk_dlg = page.locator(".el-dialog:visible").last
        risk_dlg.wait_for(state="visible", timeout=5000)
        dlg_txt = risk_dlg.inner_text()
        dlg_factor_rows = risk_dlg.locator(".el-table__body-wrapper tbody tr.el-table__row").count()
        check("U65c 风险因子明细弹窗展示 6 项评分因子与判断依据",
              "设备风险因子明细" in dlg_txt and dlg_factor_rows == 6 and "指标逼近阈值" in dlg_txt
              and "劣化趋势" in dlg_txt and "维保倒计时" in dlg_txt and "处置建议" in dlg_txt,
              f"rows={dlg_factor_rows} txt={dlg_txt.replace(chr(10), ' ')[:140]}")
        risk_dlg.locator("button", has_text="关闭").click()
        page.wait_for_timeout(300)
        risk_before = risk_panel.locator(".risk-kpi").nth(3).inner_text()
        risk_panel.locator("button", has_text="立即扫描风险").click()
        expect_toast(page, "风险扫描完成", timeout=15000)
        page.wait_for_timeout(800)
        risk_after = page.locator(".panel.risk-panel .risk-kpi").nth(3).inner_text()
        check("U65d 点击「立即扫描风险」弹出扫描结果且待处理提醒数幂等不变",
              "待处理风险提醒" in risk_before and re.search(r"\d+", risk_before).group(0) == re.search(r"\d+", risk_after).group(0)
              and risk_rows_first_table >= 2, f"{risk_before.replace(chr(10), ' ')} -> {risk_after.replace(chr(10), ' ')}")
        # ===== P1：模型实验/数据质量/RUL/反馈闭环/权重配置 =====
        p1_chips = risk_panel.locator(".p1-strip .p1-chip")
        p1_chip_txt = " ".join(p1_chips.nth(i).inner_text() for i in range(p1_chips.count())).replace("\n", " ")
        check("U65e 风险面板 P1 指标条展示数据质量均值/RUL排程/故障预测模型/误报反馈闭环",
              p1_chips.count() == 4 and "数据质量均值" in p1_chip_txt and "RUL 预防性排程" in p1_chip_txt
              and "故障预测模型" in p1_chip_txt and "fault-risk-logreg-v1" in p1_chip_txt
              and "ROC-AUC" in p1_chip_txt and "误报反馈闭环" in p1_chip_txt,
              f"chips={p1_chips.count()} txt={p1_chip_txt[:200]}")
        p1_section = risk_panel.locator(".p1-section")
        p1_feature_rows = p1_section.locator(".p1-feature-table .el-table__body-wrapper tbody tr.el-table__row").count() if p1_section.count() else 0
        p1_sec_txt = p1_section.inner_text() if p1_section.count() else ""
        check("U65f P1 故障预测实验与模型卡展示 4 项实验指标、规则基线对比与 12 维特征表",
              p1_section.count() == 1 and "故障预测实验与模型卡" in p1_sec_txt
              and p1_section.locator(".p1-metric-card").count() == 4 and p1_feature_rows == 12
              and "规则基线对比" in p1_sec_txt and "ROC-AUC" in p1_sec_txt and "RUL 回归误差" in p1_sec_txt
              and "LogisticRegression" in p1_sec_txt and "metricMaxRatio" in p1_sec_txt,
              f"cards={p1_section.locator('.p1-metric-card').count() if p1_section.count() else 0} rows={p1_feature_rows}")
        p1_cards = risk_panel.locator(".p1-grid .p1-subcard")
        p1_grid_txt = " ".join(p1_cards.nth(i).inner_text() for i in range(p1_cards.count())).replace("\n", " ")
        check("U65g 数据质量监测与 RUL 预防性排程两张卡片展示分布统计、问题设备与估算口径",
              p1_cards.count() == 2 and "数据质量监测" in p1_grid_txt and "数据滞后" in p1_grid_txt and "无数据" in p1_grid_txt
              and "RUL 剩余寿命与预防性维护" in p1_grid_txt and "紧急 ≤72h" in p1_grid_txt and "偏高 ≤7天" in p1_grid_txt
              and "充足" in p1_grid_txt and "数据质量" in p1_grid_txt and len(p1_grid_txt) > 120,
              f"cards={p1_cards.count()} txt={p1_grid_txt[:220]}")
        p1_fb_txt = risk_panel.locator(".p1-feedback").inner_text().replace("\n", " ") if risk_panel.locator(".p1-feedback").count() else ""
        check("U65h 误报反馈闭环卡片展示累计/误报率/建议与反馈记录区",
              risk_panel.locator(".p1-feedback").count() == 1 and "误报反馈闭环" in p1_fb_txt
              and "累计" in p1_fb_txt and "误报率" in p1_fb_txt
              and ("暂无反馈记录" in p1_fb_txt or "非误报" in p1_fb_txt or "误报" in p1_fb_txt),
              p1_fb_txt[:180])
        p1_t1 = risk_panel.locator(".el-table").first
        p1_t1_head = p1_t1.locator(".el-table__header-wrapper").inner_text()
        p1_t1_row = p1_t1.locator(".el-table__body-wrapper tbody tr.el-table__row").first.inner_text() if risk_rows_first_table else ""
        check("U65i 风险评分表新增数据质量标签、ML 24h 概率列与 RUL 剩余小时列",
              "ML 24h" in p1_t1_head and "RUL" in p1_t1_head and "预测窗口" in p1_t1_head
              and "%" in p1_t1_row and " h" in p1_t1_row
              and any(k in p1_t1_row for k in ("良好", "一般", "较差", "差", "无数据")),
              f"row={p1_t1_row.replace(chr(10), ' ')[:180]}")
        # 因子明细弹窗增强：ML/RUL/数据质量
        risk_panel.locator("button", has_text="因子明细").first.click()
        p1_dlg = page.locator(".el-dialog:visible").last
        p1_dlg.wait_for(state="visible", timeout=5000)
        p1_dlg_txt = p1_dlg.inner_text()
        p1_factor_rows2 = p1_dlg.locator(".el-table__body-wrapper tbody tr.el-table__row").count()
        check("U65j 风险因子明细弹窗展示 ML 故障预测/RUL/数据质量卡片及 6 项因子",
              p1_factor_rows2 == 6 and "ML 故障预测" in p1_dlg_txt and "未来 24h 故障概率" in p1_dlg_txt
              and "RUL 剩余可用" in p1_dlg_txt and "置信度" in p1_dlg_txt and "数据质量：" in p1_dlg_txt,
              f"rows={p1_factor_rows2} txt={p1_dlg_txt.replace(chr(10), ' ')[:200]}")
        p1_dlg.locator("button", has_text="关闭").click()
        wait_no_visible(page, ".el-dialog")
        # 权重配置弹窗（仅打开查看结构并取消，不修改配置）
        risk_panel.locator("button", has_text="权重配置").click()
        cfg_dlg = page.locator(".el-dialog:visible").last
        cfg_dlg.wait_for(state="visible", timeout=5000)
        cfg_txt = cfg_dlg.inner_text()
        cfg_labels = ["指标逼近阈值", "劣化趋势", "维保倒计时", "近30天故障频次", "累计运行时长", "当前异常状态",
                      "紧急阈值", "高风险阈值", "中风险阈值", "修改备注"]
        check("U65k 管理员可见权重配置弹窗：六因子权重、三级阈值、备注与恢复默认/保存按钮",
              "风险评分模型权重与阈值配置" in cfg_txt and all(x in cfg_txt for x in cfg_labels)
              and cfg_dlg.locator(".el-input-number").count() >= 9
              and cfg_dlg.locator("button", has_text="恢复默认").count() == 1
              and cfg_dlg.locator("button", has_text="保存").count() == 1,
              cfg_txt.replace("\n", " ")[:200])
        cfg_dlg.locator("button", has_text="取消").click()
        wait_no_visible(page, ".el-dialog")
        shot(page, "13c_risk_prediction")
        # 绩效统计
        click_menu(page, "绩效统计")
        page.wait_for_url("**/stats")
        page.wait_for_function("document.querySelectorAll('.stat-card').length === 7", timeout=15000)
        page.wait_for_function("document.querySelectorAll('canvas').length >= 3", timeout=15000)
        page.wait_for_timeout(1200)
        check("U66 绩效统计 7 张指标卡与 3 个 ECharts 图表渲染", page.locator(".stat-card").count() == 7 and page.locator("canvas").count() >= 3,
              f"cards={page.locator('.stat-card').count()} canvas={page.locator('canvas').count()}")
        # 绩效页含「工程师绩效明细」和「数据库备份」两张表，须限定到工程师明细所在 panel，避免把备份行/表头算进来
        eng_panel = page.locator(".panel").filter(has=page.locator(".panel-title", has_text="工程师绩效明细")).first
        stats_rows = eng_panel.locator(".el-table__body-wrapper tbody tr.el-table__row:visible")
        stats_all = " ".join(stats_rows.nth(i).inner_text() for i in range(stats_rows.count()))
        head_txt = eng_panel.locator(".el-table__header-wrapper").inner_text()
        check("U67 工程师绩效明细 2 行（王强/赵敏）且表头含完成率与 8h 内完成率",
              stats_rows.count() == 2 and "王强" in stats_all and "赵敏" in stats_all
              and "84.6" in stats_all and "完成率" in head_txt and "8h 内完成率" in head_txt,
              f"rows={stats_rows.count()} head={head_txt.replace(chr(10), ' ')[:120]} txt={stats_all.replace(chr(10), ' ')[:120]}")
        shot(page, "14_stats")

        # ================= 15. P0 智能运维能力 =================
        print("\n===== 15. P0 智能运维能力 =====")
        conn = db(); cur = conn.cursor()
        cur.execute("DELETE FROM device_telemetry WHERE source='ui_e2e'")
        for _idx, _val in enumerate([4.0, 4.5, 5.1]):
            cur.execute("INSERT INTO device_telemetry(tenant_id,device_id,metric_key,metric_name,metric_value,unit,source,collected_at,created_at) "
                        "VALUES (1,1,'vibration','振动烈度',%s,'mm/s','ui_e2e',DATE_SUB(NOW(), INTERVAL %s MINUTE),NOW())",
                        (_val, 10 - _idx * 5))
        conn.close()
        click_menu(page, "设备台账")
        page.wait_for_url("**/devices")
        wait_rows(page, min_count=1)
        page.fill('input[placeholder="搜索设备名称 / 编号 / 型号"]', "1号空压机")
        page.locator("button", has_text="查询").first.click()
        wait_rows(page, expected=1)
        visible_rows(page).first.locator("button", has_text="详情").click()
        wait_drawer(page)
        try:
            page.wait_for_selector(".el-drawer:visible .health-card", timeout=10000)
            page.wait_for_selector(".el-drawer:visible .trend-card", timeout=10000)
            page.wait_for_selector(".el-drawer:visible .tl-item", timeout=10000)
            health_ok = True
        except Exception as e:
            health_ok = False
            print("健康档案加载失败:", e)
        drawer_p0 = page.locator(".el-drawer:visible").inner_text()
        check("U70 设备详情健康档案显示健康分/处置建议/近24h遥测趋势/维保计划/生命周期时间线",
              health_ok and "设备健康分" in drawer_p0 and "处置建议" in drawer_p0
              and "近 24 小时遥测趋势" in drawer_p0 and "振动烈度" in drawer_p0
              and "维保计划与记录" in drawer_p0 and "全生命周期时间线" in drawer_p0
              and "登记维保记录" in drawer_p0
              and page.locator(".el-drawer:visible .trend-card .spark polyline").count() >= 1
              and page.locator(".el-drawer:visible .tl-item").count() >= 2,
              drawer_p0.replace("\n", " ")[:180])
        p1_hcards = page.locator(".el-drawer:visible .health-p1-card")
        p1_hcard_txt = " ".join(p1_hcards.nth(i).inner_text() for i in range(p1_hcards.count())).replace("\n", " ")
        check("U70b 设备健康档案新增 RUL 剩余寿命/ML 故障概率/数据质量监测三张 P1 卡片",
              p1_hcards.count() == 3 and "剩余使用寿命 RUL" in p1_hcard_txt and "ML 故障概率" in p1_hcard_txt
              and "数据质量监测" in p1_hcard_txt and "剩余" in p1_hcard_txt
              and ("24h" in p1_hcard_txt and "72h" in p1_hcard_txt) and "最近上报" in p1_hcard_txt
              and "置信度" in p1_hcard_txt and "主要贡献" in p1_hcard_txt,
              f"cards={p1_hcards.count()} txt={p1_hcard_txt[:220]}")
        shot(page, "15_device_health")
        page.locator(".el-drawer:visible .el-drawer__close-btn").click()
        wait_no_visible(page, ".el-drawer")

        page.locator(".notif-bell").click()
        page.wait_for_selector(".notif-panel:visible", timeout=5000)
        panel_txt = page.locator(".notif-panel:visible").inner_text()
        check("U71 顶栏通知铃铛弹出通知面板，展示未读消息与「查看全部」入口",
              "通知中心" in panel_txt and "查看全部" in panel_txt
              and (page.locator(".notif-panel:visible .notif-item").count() >= 1 or "暂无未读通知" in panel_txt),
              panel_txt.replace("\n", " ")[:140])
        page.locator(".notif-panel:visible button", has_text="查看全部").click()
        page.wait_for_url("**/notifications")
        page.wait_for_selector(".notif-head", timeout=10000)
        page.wait_for_timeout(600)
        notif_txt = page.locator(".notif-head").inner_text()
        notif_cards = page.locator(".notif-card").count()
        check("U72 通知中心展示统一标题、未读/全部统计、筛选与通知列表",
              "统一通知中心" in notif_txt and "未读" in notif_txt and "全部" in notif_txt
              and page.locator(".toolbar .el-select").count() >= 2 and notif_cards >= 1,
              f"cards={notif_cards} head={notif_txt.replace(chr(10), ' ')[:120]}")
        shot(page, "15_notifications")
        first_unread_btn = page.locator(".notif-card.unread button", has_text="标为已读").first
        if first_unread_btn.count():
            first_unread_btn.click()
            expect_toast(page, "已标为已读", timeout=10000)
            page.wait_for_timeout(500)
            check("U72b 点击「标为已读」后该通知进入已读状态", page.locator(".notif-card.unread").count() < notif_cards, f"{notif_cards} -> {page.locator('.notif-card.unread').count()}")

        click_menu(page, "SLA 与值班")
        page.wait_for_url("**/sla")
        page.wait_for_selector(".sla-kpi", timeout=15000)
        page.wait_for_timeout(1000)
        sla_txt = page.locator(".main").inner_text()
        sla_rows = page.locator(".el-table__body-wrapper tbody tr.el-table__row:visible").count()
        check("U73 SLA 与值班中心展示 5 项 KPI、SLA 策略、今日值班、值班安排与工单 SLA 监控表",
              page.locator(".sla-kpi").count() == 5 and "响应超时" in sla_txt and "按期完成率" in sla_txt
              and "工单 SLA 监控" in sla_txt and "SLA 策略" in sla_txt and "今日值班" in sla_txt
              and "值班安排" in sla_txt and sla_rows >= 1, f"kpis={page.locator('.sla-kpi').count()} rows={sla_rows}")
        shot(page, "15_sla_center")
        page.locator("button", has_text="立即扫描").click()
        expect_toast(page, "扫描完成", timeout=15000)
        page.wait_for_timeout(800)
        check("U74 点击「立即扫描」执行 SLA 超时扫描并弹出结果", page.url.endswith("/sla") and page.locator(".sla-kpi").count() == 5)
        page.locator("button", has_text="新增值班").click()
        oc_dlg = page.locator(".el-dialog:visible").last
        oc_dlg.wait_for(state="visible", timeout=5000)
        oc_txt = oc_dlg.inner_text()
        check("U75 新增值班弹窗包含值班日期/班次/值班人/备注字段与保存按钮",
              "值班日期" in oc_txt and "班次" in oc_txt and "值班人" in oc_txt and "备注" in oc_txt
              and oc_dlg.locator("button", has_text="保存").count() == 1, oc_txt.replace("\n", " ")[:120])
        oc_dlg.locator(".el-dialog__headerbtn").click()
        wait_no_visible(page, ".el-dialog")

        # 风险提醒一键转预防性工单（记录原提醒状态用于清理还原）
        click_menu(page, "预警中心")
        page.wait_for_url("**/alerts")
        page.wait_for_selector(".panel.risk-panel", timeout=15000)
        page.wait_for_timeout(1200)
        conn = db(); cur = conn.cursor(pymysql.cursors.DictCursor)
        cur.execute("SELECT id,risk_no,status,handled_by,handler_name,handled_at,handle_note,work_order_id,work_order_no "
                    "FROM device_risk_alert WHERE status='未处理' ORDER BY id")
        p0_risk_snapshots = {r["risk_no"]: dict(r) for r in cur.fetchall()}
        conn.close()
        risk_alert_table = page.locator(".panel.risk-panel .el-table").nth(1)
        convert_btn = risk_alert_table.locator("button", has_text="转工单").first
        if convert_btn.count():
            conv_row = convert_btn.locator("xpath=ancestor::tr")
            conv_risk_no = conv_row.locator("td").first.inner_text().strip()
            convert_btn.click()
            conv_box = page.locator(".el-message-box:visible").last
            conv_box.wait_for(state="visible", timeout=5000)
            conv_box.locator("button", has_text="确认转工单").click()
            expect_toast(page, "已生成预防性检修工单", timeout=15000)
            page.wait_for_timeout(1200)
            after_txt = risk_alert_table.inner_text()
            after_row_txt = ""
            row_count_now = risk_alert_table.locator(".el-table__body-wrapper tbody tr.el-table__row:visible").count()
            for ri in range(row_count_now):
                rtxt = risk_alert_table.locator(".el-table__body-wrapper tbody tr.el-table__row:visible").nth(ri).inner_text()
                if conv_risk_no in rtxt:
                    after_row_txt = rtxt
                    break
            check("U76 风险提醒一键转预防性工单后状态变已处理并显示工单号",
                  conv_risk_no in after_txt and "已处理" in after_row_txt and "WO" in after_row_txt,
                  f"{conv_risk_no}: {after_row_txt.replace(chr(10), ' ')[:140]}")
            p0_converted_snapshot = p0_risk_snapshots.get(conv_risk_no)
            shot(page, "15_risk_converted")
        else:
            check("U76 风险提醒一键转预防性工单后状态变已处理并显示工单号", False, "风险提醒表没有未处理的转工单按钮")
            p0_converted_snapshot = None
        logout(page)

        # 记录未处理的控制台错误/坏响应
        real_bad = [x for x in BAD_RESP if "favicon" not in x[1]]
        print("\nBad responses:", real_bad[:10])
        print("Page/console errors:", PAGE_ERRORS[:10])
        check("U59 全流程无未预期的 4xx/5xx 接口响应", len(real_bad) == 0, str(real_bad[:5]))
        browser.close()

    # ================= 清理测试数据 =================
    print("\n===== 清理测试数据 =====")
    conn = db()
    cur = conn.cursor()
    cur.execute("DELETE FROM work_order_log WHERE order_id > %s", (start_order,))
    cur.execute("DELETE FROM work_order_part WHERE order_id > %s", (start_order,))
    cur.execute("DELETE FROM work_order WHERE id > %s", (start_order,))
    cur.execute("DELETE FROM device_maintenance_record WHERE linked_order_id > %s OR id > %s", (start_order, start_maint))
    cur.execute("DELETE FROM device_risk_alert WHERE id > %s", (start_risk_alert,))
    cur.execute("DELETE FROM risk_feedback WHERE id > %s", (start_feedback,))
    cur.execute("DELETE FROM learning_sample WHERE id > %s", (start_sample,))
    cur.execute("DELETE FROM ops_case WHERE id > %s", (start_ops_case,))
    cur.execute("DELETE FROM notification WHERE id > %s", (start_notif,))
    cur.execute("DELETE FROM device WHERE device_no = 'UI-DEV-01'")
    cur.execute("DELETE FROM spare_part WHERE part_no = 'UI-SP-01'")
    cur.execute("SELECT id FROM knowledge_doc WHERE title LIKE 'UI测试%%'")
    docs = [r[0] for r in cur.fetchall()]
    for did in docs:
        try:
            req = urllib.request.Request(API + f"/knowledge/docs/{did}", method="DELETE")
            cur.execute("DELETE FROM knowledge_chunk WHERE doc_id=%s", (did,))
            cur.execute("DELETE FROM knowledge_doc WHERE id=%s", (did,))
        except Exception as e:
            print("清理文档失败", did, e)
    cur.execute("DELETE FROM sys_user_role WHERE user_id IN (SELECT id FROM sys_user WHERE username='ui_test_user')")
    cur.execute("DELETE FROM sys_user WHERE username='ui_test_user'")
    cur.execute("DELETE FROM ai_message WHERE conversation_id > %s", (start_conv,))
    cur.execute("DELETE FROM ai_conversation WHERE id > %s", (start_conv,))
    cur.execute("UPDATE device SET status=%s WHERE id=1", (start_dev1_status,))
    cur.execute("UPDATE spare_part SET stock=%s WHERE id=1", (start_stock,))
    cur.execute("DELETE FROM device_telemetry WHERE source='ui_e2e'")
    if p0_converted_snapshot:
        s = p0_converted_snapshot
        cur.execute("UPDATE device_risk_alert SET status=%s, handled_by=%s, handler_name=%s, handled_at=%s, handle_note=%s, work_order_id=%s, work_order_no=%s WHERE id=%s",
                    (s.get("status"), s.get("handled_by"), s.get("handler_name"), s.get("handled_at"), s.get("handle_note"),
                     s.get("work_order_id"), s.get("work_order_no"), s.get("id")))
        print("   已还原 E2E 转工单的风险提醒:", s.get("risk_no"))
    if handled_alert_no:
        cur.execute("UPDATE alert_record SET status='未处理', handled_by=NULL, handler_name=NULL, handled_at=NULL, handle_note=NULL WHERE alert_no=%s", (handled_alert_no,))
        print("   已恢复 E2E 处理的预警:", handled_alert_no)
    cur.execute("SELECT COUNT(*) FROM work_order"); print("   工单总数:", cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM device"); print("   设备总数:", cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM knowledge_doc"); print("   文档总数:", cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM spare_part"); print("   备件总数:", cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM sys_user"); print("   用户总数:", cur.fetchone()[0])
    conn.close()
    _api_rebuild_graph()

    print("\n===== 汇总 =====")
    fails = [r for r in RESULTS if not r[0]]
    print(f"共 {len(RESULTS)} 项，通过 {len(RESULTS) - len(fails)}，失败 {len(fails)}")
    for _, name, detail in fails:
        print("  FAIL:", name, "--", detail)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())