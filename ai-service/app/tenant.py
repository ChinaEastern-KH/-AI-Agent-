# -*- coding: utf-8 -*-
"""请求级租户上下文：由 TenantMiddleware 从 X-Tenant-Id 请求头解析并写入 ContextVar。

FastAPI 同步端点在线程池执行时会复制当前 context，ContextVar 对 db/kb/graph 均可见；
脚本/测试直接调用服务（无 HTTP 请求）时回落到 settings.default_tenant_id（默认 1）。
"""
import contextvars
from typing import Optional

from .config import settings

_TENANT: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar("aiops_tenant_id", default=None)


def set_tenant(tenant_id: Optional[int]):
    return _TENANT.set(int(tenant_id) if tenant_id else None)


def reset_tenant(token):
    _TENANT.reset(token)


def current_tenant() -> int:
    tid = _TENANT.get()
    return int(tid) if tid else int(settings.default_tenant_id)


class TenantMiddleware:
    """纯 ASGI 中间件：整条请求链路（含 SSE 流式生成器）期间保持租户上下文。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        raw = None
        for k, v in scope.get("headers") or []:
            if k.lower() == b"x-tenant-id":
                raw = v.decode("utf-8", "ignore")
                break
        tid = None
        if raw is not None:
            try:
                tid = int(raw.strip())
            except Exception:
                tid = None
        token = set_tenant(tid)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_tenant(token)