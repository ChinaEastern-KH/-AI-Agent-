# -*- coding: utf-8 -*-
"""
Web 端 AI 流式异常注入专项测试（Playwright + 本机 Edge，无头模式）。
通过 page.route 拦截 /api/ai/ask/stream 与 /api/ai/ask，验证浏览器端 SSE 异常兜底逻辑：
  1. 流内先推 delta 再推 error，随后服务端补发 done：保留 done 完整回答并提示，不回退普通问答；
  2. 流内仅有 error 无内容：自动回退 /api/ai/ask，且只生成一条回答；
  3. 流式与普通问答均失败：回滚本次用户气泡，问题回填输入框并给出错误提示。
用法：python scripts\\ui_stream_fault_test.py
"""
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://127.0.0.1:5173"
SHOTS = ROOT / ".runtime" / "ui_shots"
SHOTS.mkdir(parents=True, exist_ok=True)
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((bool(cond), name, detail))
    print(("[PASS] " if cond else "[FAIL] ") + name + ("" if cond else f"  -- {detail}"))


def sse(events):
    return "".join(f"data: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)


def login(page):
    page.goto(BASE + "/login", timeout=20000)
    page.wait_for_selector('input[placeholder="用户名"]', timeout=10000)
    page.fill('input[placeholder="用户名"]', "admin")
    page.fill('input[placeholder="密码"]', "123456")
    page.click("button.submit-btn")
    page.wait_for_url("**/workbench", timeout=15000)
    page.wait_for_selector(".stat-card", timeout=15000)


def new_chat(page):
    page.locator("button", has_text="新对话").click()
    page.wait_for_selector(".empty-chat", timeout=8000)


def wait_idle(page, timeout=10000):
    page.wait_for_function(
        "() => !document.querySelector('.input-row button.el-button--loading')",
        timeout=timeout,
    )
    page.wait_for_timeout(400)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    page.set_default_timeout(20000)

    state = {"stream_mode": "done_after_error", "fallback_mode": "ok", "stream_calls": 0, "fallback_calls": 0}

    def handle_stream(route):
        state["stream_calls"] += 1
        mode = state["stream_mode"]
        if mode == "done_after_error":
            body = sse([
                {"type": "meta", "citations": [], "route": ["diagnosis"], "agent_trace": []},
                {"type": "delta", "delta": "正在分析故障"},
                {"type": "error", "message": "生成阶段超时"},
                {"type": "done", "answer": "服务端兜底完整诊断回答：优先检查冷却器散热片积灰与冷却水流量。",
                 "citations": [], "duration_ms": 1200, "agent_trace": []},
            ])
        else:
            body = sse([{"type": "error", "message": "AI 服务暂不可用"}])
        route.fulfill(status=200, headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
        }, body=body)

    def handle_fallback(route):
        state["fallback_calls"] += 1
        if state["fallback_mode"] == "ok":
            payload = {
                "code": 200, "message": "ok",
                "data": {
                    "answer": "非流式回退成功返回：检查主轴皮带张紧度与润滑状态。",
                    "messageId": None, "conversationId": None, "citations": [],
                    "duration_ms": 80, "agent_trace": [], "route": ["diagnosis"],
                },
            }
            route.fulfill(status=200, headers={"Content-Type": "application/json; charset=utf-8"},
                          body=json.dumps(payload, ensure_ascii=False))
        else:
            payload = {"code": 500, "message": "AI 服务暂不可用", "data": None}
            route.fulfill(status=500, headers={"Content-Type": "application/json; charset=utf-8"},
                          body=json.dumps(payload, ensure_ascii=False))

    page.route("**/api/ai/ask/stream", handle_stream)
    page.route(re.compile(r"/api/ai/ask(?:\?.*)?$"), handle_fallback)

    try:
        login(page)
        page.locator(".el-menu-item", has_text="AI 智能诊断").click()
        page.wait_for_url("**/ai", timeout=10000)
        page.wait_for_selector(".chat-status", timeout=10000)
        page.wait_for_selector(".empty-chat", timeout=10000)

        # ---------- 1. error 后服务端补发 done ----------
        print("\n=== 1. 流内 error 后服务端补发 done ===")
        state.update({"stream_mode": "done_after_error", "fallback_mode": "ok", "stream_calls": 0, "fallback_calls": 0})
        q1 = "1号空压机排气温度高是什么原因？"
        page.fill(".input-row textarea", q1)
        page.locator(".input-row button", has_text="发送").click()
        page.wait_for_selector(".msg.assistant .msg-text", timeout=15000)
        wait_idle(page)
        ans1 = page.locator(".msg.assistant .msg-text").last.inner_text()
        toast_text = page.locator(".el-message").all_inner_texts()
        check("S1 收到 error 后仍采用服务端补发的 done 完整回答",
              "服务端兜底完整诊断回答" in ans1, ans1[:100])
        check("S2 已收到内容时不回退普通问答接口（fallback=0）",
              state["stream_calls"] == 1 and state["fallback_calls"] == 0,
              f"stream={state['stream_calls']} fallback={state['fallback_calls']}")
        check("S3 页面保留一条用户气泡+一条回答且提示流式异常已保留内容",
              page.locator(".msg").count() == 2
              and any("已保留服务端返回的内容" in t for t in toast_text),
              f"msgs={page.locator('.msg').count()} toasts={toast_text}")
        page.screenshot(path=str(SHOTS / "stream_fault_1_done_after_error.png"))

        # ---------- 2. 只有 error 无内容 -> 自动回退非流式 ----------
        print("\n=== 2. 流内只有 error，回退普通问答 ===")
        new_chat(page)
        state.update({"stream_mode": "error_only", "fallback_mode": "ok", "stream_calls": 0, "fallback_calls": 0})
        q2 = "数控车床主轴异响怎么排查？"
        page.fill(".input-row textarea", q2)
        page.locator(".input-row button", has_text="发送").click()
        page.wait_for_selector(".msg.assistant .msg-text", timeout=15000)
        wait_idle(page)
        ans2 = page.locator(".msg.assistant .msg-text").last.inner_text()
        check("S4 流式无内容时自动回退普通问答并展示回退答案",
              "非流式回退成功返回" in ans2 and state["fallback_calls"] == 1,
              f"ans={ans2[:80]} fallback={state['fallback_calls']}")
        check("S5 回退后仅保留用户气泡与一条助手回答（不重复）",
              page.locator(".msg").count() == 2,
              f"msgs={page.locator('.msg').count()}")
        page.screenshot(path=str(SHOTS / "stream_fault_2_fallback.png"))

        # ---------- 3. 流式与普通问答均失败 -> 回滚气泡并回填问题 ----------
        print("\n=== 3. 流式与普通问答均失败 ===")
        new_chat(page)
        state.update({"stream_mode": "error_only", "fallback_mode": "fail", "stream_calls": 0, "fallback_calls": 0})
        q3 = "皮带输送机跑偏如何调整？"
        page.fill(".input-row textarea", q3)
        page.locator(".input-row button", has_text="发送").click()
        wait_idle(page)
        page.wait_for_function(
            "(q) => (document.querySelector('.input-row textarea')?.value || '') === q",
            arg=q3, timeout=10000,
        )
        err_toasts = page.locator(".el-message--error").all_inner_texts()
        check("S6 双通道失败时输入框恢复原问题，用户气泡被回滚",
              page.locator(".msg").count() == 0
              and page.locator(".input-row textarea").input_value() == q3,
              f"msgs={page.locator('.msg').count()} textarea={page.locator('.input-row textarea').input_value()[:40]}")
        check("S7 双通道失败时展示错误提示且流式/非流式各请求一次",
              state["stream_calls"] == 1 and state["fallback_calls"] == 1 and any("AI 诊断失败" in t for t in err_toasts),
              f"stream={state['stream_calls']} fallback={state['fallback_calls']} err_toasts={err_toasts}")
        page.screenshot(path=str(SHOTS / "stream_fault_3_both_fail.png"))
    finally:
        ctx.close()
        browser.close()

passed = sum(1 for okflag, _, _ in RESULTS if okflag)
total = len(RESULTS)
print(f"\n========== ui_stream_fault_test 结果: {passed}/{total} 通过 ==========")
if passed != total:
    for okflag, name, detail in RESULTS:
        if not okflag:
            print("FAILED:", name, detail)
    sys.exit(1)
