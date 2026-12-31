# -*- coding: utf-8 -*-
"""
P0/P1 新增 Web 页面（经验案例库、学习闭环）真实浏览器冒烟测试（Playwright + 本机 Edge 无头）。
覆盖：菜单可见性、页面渲染、统计卡/标签页/按钮、登记版本弹窗、操作工权限隔离、无控制台错误。
用法：python scripts/ui_learning_pages.py
"""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://127.0.0.1:5173"
SHOTS = ROOT / ".runtime" / "ui_shots"
SHOTS.mkdir(parents=True, exist_ok=True)
RESULTS = []
PAGE_ERRORS = []
BAD = []


def check(name, cond, detail=""):
    RESULTS.append((bool(cond), name, detail))
    print(("[PASS] " if cond else "[FAIL] ") + name + ("" if cond else f"  -- {detail}"))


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


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    page.set_default_timeout(20000)
    page.on("pageerror", lambda e: PAGE_ERRORS.append(str(e)))
    page.on("console", lambda m: (m.type == "error" and PAGE_ERRORS.append(m.text)))
    page.on("response", lambda r: (r.status >= 400 and "/api/" in r.url and BAD.append(f"{r.status} {r.url}")))
    try:
        login(page, "admin")
        menu_txt = page.locator(".el-menu").inner_text()
        check("L1 管理员侧边菜单含「经验案例库」「学习闭环」", "经验案例库" in menu_txt and "学习闭环" in menu_txt, menu_txt[:200])
        page.locator(".el-menu-item", has_text="经验案例库").click()
        page.wait_for_url("**/experience", timeout=10000)
        page.wait_for_selector(".hero-title", timeout=10000)
        page.wait_for_function("document.querySelectorAll('.stat-card').length === 5", timeout=10000)
        page.wait_for_timeout(900)
        txt = page.locator(".page").inner_text()
        check("L2 经验案例库页面：标题/5 张统计卡/筛选与复盘列表", "运维经验案例库" in txt
              and all(k in txt for k in ["经验案例总数", "待完善", "待审核", "已发布", "已退回"])
              and "复盘案例列表" in txt and page.locator('input[placeholder*="搜索案例编号"]').count() == 1
              and page.locator(".el-table").count() == 1, txt.replace("\n", " ")[:220])
        page.screenshot(path=str(SHOTS / "learning_experience_page.png"))

        page.locator(".el-menu-item", has_text="学习闭环").click()
        page.wait_for_url("**/learning", timeout=10000)
        page.wait_for_selector(".hero-title", timeout=10000)
        page.wait_for_function("document.querySelectorAll('.stat-card').length === 5", timeout=10000)
        page.wait_for_timeout(900)
        ltxt = page.locator(".page").inner_text()
        check("L3 学习闭环页面：标题/5 张统计卡/三个标签页/同步按钮", "反馈学习闭环" in ltxt
              and all(k in ltxt for k in ["已发布经验案例", "AI 回答反馈", "待审核样本", "风险处置反馈", "当前生效模型版本"])
              and all(k in ltxt for k in ["待训练样本池", "模型迭代与发布", "反馈记录"])
              and page.locator("button", has_text="同步样本池").count() == 1, ltxt.replace("\n", " ")[:240])
        page.get_by_role("tab", name="模型迭代与发布").click()
        page.wait_for_timeout(800)
        check("L4 模型迭代标签：登记新版本/导出训练样本/最近导出文件", page.locator("button", has_text="登记新版本").count() == 1
              and page.locator("button", has_text="导出训练样本").count() == 1 and "最近导出文件" in page.locator(".page").inner_text())
        page.locator("button", has_text="登记新版本").click()
        dlg = page.locator(".el-dialog:visible").last
        dlg.wait_for(state="visible", timeout=5000)
        dtxt = dlg.inner_text()
        check("L5 登记模型迭代版本弹窗含版本号/基座模型/样本数量/评测指标字段", "登记模型迭代版本" in dtxt
              and all(k in dtxt for k in ["版本号", "基座模型", "样本数量", "评测指标"])
              and dlg.locator("button", has_text="保存草稿").count() == 1
              and dlg.locator("button", has_text="保存并标记待发布").count() == 1,
              dtxt.replace("\n", " ")[:220])
        page.screenshot(path=str(SHOTS / "learning_learning_page.png"))
        dlg.locator(".el-dialog__headerbtn").click()
        page.wait_for_timeout(500)
        logout(page)

        # 操作工不应看到新菜单，也不能直接访问路由
        login(page, "operator")
        op_menu = page.locator(".el-menu").inner_text()
        check("L6 操作工侧边菜单不含经验案例库/学习闭环", "经验案例库" not in op_menu and "学习闭环" not in op_menu, op_menu[:200])
        page.goto(BASE + "/learning", timeout=15000)
        page.wait_for_timeout(1200)
        check("L7 操作工直接访问 /learning 被路由守卫拦截（不在学习闭环页）", "/learning" not in page.url or "反馈学习闭环" not in page.locator("body").inner_text(),
              page.url)
        logout(page)
    except Exception as e:
        check("L0 冒烟测试执行未抛异常", False, str(e))
    finally:
        browser.close()

check("L8 全程无页面脚本错误/控制台错误", len(PAGE_ERRORS) == 0, str(PAGE_ERRORS[:3]))
check("L9 全程无未预期 4xx/5xx 接口响应", len(BAD) == 0, str(BAD[:5]))
fails = [r for r in RESULTS if not r[0]]
print(f"\n共 {len(RESULTS)} 项，通过 {len(RESULTS) - len(fails)}，失败 {len(fails)}")
for _, n, d in fails:
    print("  FAIL:", n, "--", d)
sys.exit(1 if fails else 0)
