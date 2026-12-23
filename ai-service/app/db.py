# -*- coding: utf-8 -*-
"""MySQL 只读访问：知识文档、设备台账、设备运行参数"""
from typing import Any, Dict, List, Optional

import pymysql
from pymysql.cursors import DictCursor

from .config import settings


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


def fetch_docs() -> List[Dict[str, Any]]:
    return query_all("SELECT id, title, source_type, content FROM knowledge_doc ORDER BY id")


def fetch_doc(doc_id: int) -> Optional[Dict[str, Any]]:
    rows = query_all("SELECT id, title, source_type, content FROM knowledge_doc WHERE id = %s", (doc_id,))
    return rows[0] if rows else None


def fetch_devices() -> List[Dict[str, Any]]:
    return query_all("SELECT id, device_no, name, model, location, status, run_hours, remark FROM device ORDER BY id")


def fetch_device(device_id: int) -> Optional[Dict[str, Any]]:
    rows = query_all(
        "SELECT id, device_no, name, model, location, status, run_hours, remark FROM device WHERE id = %s",
        (device_id,),
    )
    return rows[0] if rows else None


def fetch_metrics(device_id: int) -> List[Dict[str, Any]]:
    rows = query_all(
        "SELECT metric_key, metric_name, metric_value, unit, collected_at FROM device_metric WHERE device_id = %s ORDER BY id",
        (device_id,),
    )
    for r in rows:
        if r.get("metric_value") is not None:
            r["metric_value"] = float(r["metric_value"])
    return rows


def fetch_all_metrics() -> List[Dict[str, Any]]:
    rows = query_all(
        "SELECT device_id, metric_key, metric_name, metric_value, unit FROM device_metric ORDER BY id"
    )
    for r in rows:
        if r.get("metric_value") is not None:
            r["metric_value"] = float(r["metric_value"])
    return rows