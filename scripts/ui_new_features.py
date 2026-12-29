# -*- coding: utf-8 -*-
"""
新增功能浏览器端到端验证（Playwright + 本机 Edge 无头模式）
用法：.runtime\\venv-lite\\Scripts\\python.exe -X utf8 scripts\\ui_new_features.py
覆盖：2026-12-24 补齐的 5 项功能在管理后台的页面：
  1) 应急指挥大屏 /command（KPI + 4 个 ECharts 画布 + 跨部门协作区）
  2) 租户管理 /tenants（列表含临时测试租户）
  3) 知识库页「LLM 抽取原因/方案」「查看三元组」弹窗（含 198 条三元组）
  4) 工单页「上报故障」弹窗「🎤 语音输入」按钮
  5) 工单详情页「跨部门协作调度」区块
  6) 子租户（临时租户 uiadmin）登录：菜单不显示租户管理、直接访问 /tenants 被路由守卫拦截
测试数据在结束时清理（临时租户 uitest 及其初始化数据/用户）；截图保存在 .runtime\\ui_shots\\verify_*.png
依赖：playwright（本机 Edge channel=msedge）、requests、pymysql
"""
import sys
import io
from pathlib import Path

import pymysql
import requests
from playwright.sync_api import sync_playwright

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / ".runtime" / "ui_shots"
SHOTS.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:5173"
API = "http://127.0.0.1:8080/api"
T2_CODE, T2_USER = "uitest", "uiadmin"

RES = []


def chk(name, cond, detail=""):
    RES.append((name, bool(cond)))
    print(("PASS" if cond else "FAIL"), "|", name, "|", str(detail)[:180])


def shot(page, name):
    page.screenshot(path=str(SHOTS / f"{name}.png"))


def db():
    return pymysql.connect(host="127.0.0.1", port=3307, user="root", password="", database="ai_ops",
                           charset="utf8mb4", autocommit=True)


def cleanup_tenant():
    conn = db(); cur = conn.cursor()
    cur.execute("SELECT id FROM sys_tenant WHERE code=%s", (T2_CODE,))
    row = cur.fetchone()
    if row:
        tid = row[0]
        cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE tenant_id=%s)", (tid,))
        cur.execute("DELETE FROM device WHERE tenant_id=%s", (tid,))
        cur.execute("DELETE FROM device_category WHERE tenant_id=%s", (tid,))
        cur.execute("DELETE FROM alert_rule WHERE tenant_id=%s", (tid,))
        cur.execute("DELETE FROM sys_user_role WHERE user_id IN (SELECT id FROM sys_user WHERE tenant_id=%s)", (tid,))
        cur.execute("DELETE FROM sys_user WHERE tenant_id=%s", (tid,))
        cur.execute("DELETE FROM ai_message WHERE conversation_id IN (SELECT id FROM ai_conversation WHERE tenant_id=%s)", (tid,))
        cur.execute("DELETE FROM ai_conversation WHERE tenant_id=%s", (tid,))
        cur.execute("DELETE FROM sys_tenant WHERE id=%s", (tid,))
    conn.close()


def main():
    cleanup_tenant()
    r = requests.post(API + "/auth/login", json={"username": "admin", "password": "123456"}, timeout=15).json()
    adm = r["data"]["token"]
    r = requests.post(API + "/tenants", headers={"Authorization": "Bearer " + adm},
                      json={"code": T2_CODE, "name": "UI测试分厂", "adminUsername": T2_USER, "adminPassword": "123456"},
                      timeout=30).json()
    if r.get("code") != 200:
        raise SystemExit(f"创建临时租户失败：{r}")
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel="msedge", headless=True)
            # ---------- 平台管理员 ----------
            ctx = b.new_context(viewport={"width": 1500, "height": 950})
            page = ctx.new_page(); errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(BASE + "/login", timeout=30000); page.wait_for_timeout(1200)
            page.get_by_placeholder("用户名").fill("admin"); page.get_by_placeholder("密码").fill("123456")
            page.get_by_role("button", name="登 录").click()
            page.wait_for_url("**/dashboard", timeout=20000); page.wait_for_timeout(1500)
            txt = page.inner_text("body")
            chk("登录后主菜单含应急指挥大屏/租户管理", "应急指挥大屏" in txt and "租户管理" in txt)
            chk("顶栏显示租户名称", "租户：" in txt)
            # 1) 应急指挥大屏
            page.goto(BASE + "/command", timeout=30000); page.wait_for_timeout(3500)
            txt = page.inner_text("body"); canv = page.locator("canvas").count()
            chk("应急指挥大屏加载且含 KPI 与图表", ("应急" in txt or "指挥" in txt) and canv >= 4 and "跨部门" in txt,
                f"canvases={canv} url={page.url}")
            shot(page, "verify_command_center")
            # 2) 租户管理
            page.goto(BASE + "/tenants", timeout=30000); page.wait_for_timeout(1800)
            txt = page.inner_text("body"); rows = page.locator(".el-table__row").count()
            chk("租户管理页展示租户列表（含 UI测试分厂）", "UI测试分厂" in txt and rows >= 2, f"rows={rows}")
            shot(page, "verify_tenants")
            # 3) 知识库三元组
            page.goto(BASE + "/knowledge", timeout=30000); page.wait_for_timeout(1800)
            chk("知识库页出现 LLM 抽取/查看三元组按钮",
                page.get_by_role("button", name="查看三元组").count() > 0 and "LLM 抽取原因/方案" in page.inner_text("body"))
            page.get_by_role("button", name="查看三元组").click(); page.wait_for_timeout(1800)
            dlg = page.locator(".el-dialog").last; dtxt = dlg.inner_text()
            chk("三元组弹窗显示已抽取的三元组数据", "共 " in dtxt and "条" in dtxt and "温度异常" in dtxt, dtxt[:100].replace("\n", " "))
            shot(page, "verify_triples")
            page.get_by_role("button", name="关闭").last.click(); page.wait_for_timeout(500)
            # 4) 工单页 语音上报按钮
            page.goto(BASE + "/work-orders", timeout=30000); page.wait_for_timeout(1800)
            page.get_by_role("button", name="+ 上报故障").click(); page.wait_for_timeout(900)
            dtxt = page.locator(".el-dialog").last.inner_text()
            chk("上报故障弹窗含「语音输入」按钮", "语音输入" in dtxt, dtxt[:90].replace("\n", " "))
            shot(page, "verify_voice_input")
            page.get_by_role("button", name="取消").last.click(); page.wait_for_timeout(400)
            # 5) 工单详情 跨部门协作
            page.goto(BASE + "/work-orders/47", timeout=30000); page.wait_for_timeout(2000)
            chk("工单详情页含「跨部门协作调度」区块", "跨部门协作" in page.inner_text("body"))
            shot(page, "verify_workorder_collab")
            chk("管理端页面无 JS 运行时报错", len(errs) == 0, errs[:2])
            ctx.close()
            # ---------- 子租户管理员 ----------
            ctx2 = b.new_context(viewport={"width": 1500, "height": 950})
            page = ctx2.new_page(); errs2 = []
            page.on("pageerror", lambda e: errs2.append(str(e)))
            page.goto(BASE + "/login", timeout=30000); page.wait_for_timeout(1000)
            page.get_by_placeholder("租户编码（默认 default）").fill(T2_CODE)
            page.get_by_placeholder("用户名").fill(T2_USER); page.get_by_placeholder("密码").fill("123456")
            page.get_by_role("button", name="登 录").click()
            page.wait_for_url("**/dashboard", timeout=20000); page.wait_for_timeout(1500)
            txt = page.inner_text("body")
            chk("子租户管理员登录成功且顶栏显示 UI测试分厂", "租户：UI测试分厂" in txt, txt[:100].replace("\n", " "))
            chk("子租户菜单不显示「租户管理」", "租户管理" not in txt)
            page.goto(BASE + "/tenants", timeout=30000); page.wait_for_timeout(1500)
            chk("子租户直接访问 /tenants 被重定向到 /dashboard", page.url.endswith("/dashboard"), page.url)
            shot(page, "verify_tenant2_dashboard")
            chk("子租户页面无 JS 运行时报错", len(errs2) == 0, errs2[:2])
            ctx2.close(); b.close()
    finally:
        cleanup_tenant()
    fail = [n for n, c in RES if not c]
    print(f"TOTAL {len(RES)} PASS {len(RES)-len(fail)} FAIL {len(fail)}")
    for n in fail:
        print(" FAILED:", n)
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())