"""Shared Mootdx sync value conversion helpers."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd


ProgressCallback = Callable[[int, str, str], None]


def _progress(progress: ProgressCallback | None, percent: int, stage: str, message: str, **extra: Any) -> None:
    if progress is not None:
        progress(percent, stage, message, **extra)


def _market_code(symbol: str) -> int:
    suffix = symbol.split(".")[-1].upper() if "." in symbol else ""
    return {"SZ": 0, "SH": 1, "BJ": 2}.get(suffix, 255)


def _row_datetime(row: pd.Series) -> datetime | None:
    if "datetime" in row and pd.notna(row["datetime"]):
        value = pd.to_datetime(row["datetime"], errors="coerce")
        if pd.notna(value):
            return value.to_pydatetime()
    if "date" in row and pd.notna(row["date"]):
        value = pd.to_datetime(row["date"], errors="coerce")
        if pd.notna(value):
            return value.replace(hour=15, minute=0, second=0).to_pydatetime()
    return None


def _ymd_date(row: pd.Series) -> date | None:
    year = int(_float(row.get("year")))
    month = int(_float(row.get("month")))
    day = int(_float(row.get("day")))
    if year <= 0 or month <= 0 or day <= 0:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _nullable_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.to_pydatetime()


def _nullable_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    text = str(value)
    if text.isdigit() and len(text) == 8:
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    parsed = pd.to_datetime(text, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def _nullable_uint(value: Any) -> int | None:
    if value is None or pd.isna(value):
        return None
    return int(_float(value))


def _nullable_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        if pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_frame(value: Any) -> pd.DataFrame:
    if isinstance(value, pd.DataFrame):
        return value
    return pd.DataFrame()


def _float(value: Any) -> float:
    try:
        if value is None or pd.isna(value):
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)
