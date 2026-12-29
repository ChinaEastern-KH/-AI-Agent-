# -*- coding: utf-8 -*-
"""MySQL 只读访问：知识文档、设备台账、设备运行参数（按当前租户隔离）"""
from typing import Any, Dict, List, Optional

import pymysql
from pymysql.cursors import DictCursor

from .config import settings
from .tenant import current_tenant


def _connect():
    return pymysql.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password,
        database=settings.db_name,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
        connect_timeout=5,
    )


def execute(sql: str, args: Optional[tuple] = None) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            return cur.execute(sql, args or ())
    finally:
        conn.close()


def execute_many(sql: str, rows: List[tuple]) -> int:
    if not rows:
        return 0
    conn = _connect()
    try:
        with conn.cursor() as cur:
            return cur.executemany(sql, rows)
    finally:
        conn.close()


def query_all(sql: str, args: Optional[tuple] = None) -> List[Dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return list(cur.fetchall())
    finally:
        conn.close()


def fetch_docs(tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    tid = int(tenant_id) if tenant_id else current_tenant()
    return query_all(
        "SELECT id, title, source_type, content FROM knowledge_doc WHERE tenant_id = %s ORDER BY id",
        (tid,),
    )


def fetch_doc_ids(tenant_id: Optional[int] = None) -> List[int]:
    tid = int(tenant_id) if tenant_id else current_tenant()
    rows = query_all("SELECT id FROM knowledge_doc WHERE tenant_id = %s", (tid,))
    return [int(r["id"]) for r in rows]


def fetch_doc(doc_id: int, tenant_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    tid = int(tenant_id) if tenant_id else current_tenant()
    rows = query_all(
        "SELECT id, title, source_type, content FROM knowledge_doc WHERE id = %s AND tenant_id = %s",
        (doc_id, tid),
    )
    return rows[0] if rows else None


def fetch_devices(tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    tid = int(tenant_id) if tenant_id else current_tenant()
    return query_all(
        "SELECT id, device_no, name, model, location, status, run_hours, remark FROM device "
        "WHERE tenant_id = %s ORDER BY id",
        (tid,),
    )


def fetch_device(device_id: int, tenant_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    tid = int(tenant_id) if tenant_id else current_tenant()
    rows = query_all(
        "SELECT id, device_no, name, model, location, status, run_hours, remark FROM device "
        "WHERE id = %s AND tenant_id = %s",
        (device_id, tid),
    )
    return rows[0] if rows else None


def fetch_metrics(device_id: int, tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    tid = int(tenant_id) if tenant_id else current_tenant()
    rows = query_all(
        "SELECT metric_key, metric_name, metric_value, unit, collected_at FROM device_metric "
        "WHERE device_id = %s AND tenant_id = %s ORDER BY id",
        (device_id, tid),
    )
    for r in rows:
        if r.get("metric_value") is not None:
            r["metric_value"] = float(r["metric_value"])
    return rows


def fetch_all_metrics(tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    tid = int(tenant_id) if tenant_id else current_tenant()
    rows = query_all(
        "SELECT device_id, metric_key, metric_name, metric_value, unit FROM device_metric "
        "WHERE tenant_id = %s ORDER BY id",
        (tid,),
    )
    for r in rows:
        if r.get("metric_value") is not None:
            r["metric_value"] = float(r["metric_value"])
    return rows