"""Baostock trade-calendar raw-row conversion."""
from __future__ import annotations
import json
from typing import Any

def collect_trade_dates(session: Any, start_date: str, end_date: str) -> list[dict[str, str]]:
    if not start_date or not end_date or end_date < start_date:
        raise ValueError("start_date and end_date are required and ordered")
    return [{"calendar_date": row.get("calendar_date", ""), "is_trading_day": row.get("is_trading_day", ""), "query_start_date": start_date, "query_end_date": end_date, "raw_json": json.dumps(row, ensure_ascii=False, sort_keys=True)} for row in session.query("query_trade_dates", start_date=start_date, end_date=end_date)]
