"""Baostock stock-basic raw-row conversion with per-symbol isolation."""
from __future__ import annotations
import json
from typing import Any
from .stock_catalog import _symbol

def collect_stock_basic(session: Any, *, symbols: list[str]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    if not symbols: raise ValueError("symbols is required")
    rows, failures = [], []
    for symbol in symbols:
        code, _, market = symbol.partition(".")
        try:
            for row in session.query("query_stock_basic", code=f"{market.lower()}.{code}"):
                rows.append({"symbol": _symbol(row.get("code", "")), "code": row.get("code", ""), "ipo_date": row.get("ipoDate", ""), "out_date": row.get("outDate", ""), "type": row.get("type", ""), "status": row.get("status", ""), "raw_json": json.dumps(row, ensure_ascii=False, sort_keys=True)})
        except Exception as exc:  # independent source request failure
            failures.append({"symbol": symbol, "error": str(exc)})
    return rows, failures
