"""Baostock catalog snapshot raw-row conversion."""
from __future__ import annotations
import json
from typing import Any

def collect_stock_catalog(session: Any, as_of_date: str) -> list[dict[str, str]]:
    if not as_of_date: raise ValueError("as_of_date is required")
    rows = session.query("query_all_stock", date=as_of_date)
    return [{"as_of_date": as_of_date, "symbol": _symbol(row.get("code", "")), "code": row.get("code", ""), "name": row.get("code_name", ""), "status": row.get("tradeStatus", ""), "raw_json": json.dumps(row, ensure_ascii=False, sort_keys=True)} for row in rows]

def _symbol(value: str) -> str:
    market, _, code = value.partition(".")
    return f"{code}.{market.upper()}" if code and market else value
