"""Disabled, manual-only task contracts for Baostock raw ingestion."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class BaostockTaskDefinition:
    task_key: str
    label: str
    description: str
    required_params: tuple[str, ...] = ()
    max_runtime_seconds: int = 3600
    stale_after_seconds: int = 900
    schedule_kind: str = "manual"
    schedule_config: dict[str, Any] | None = None
    enabled: bool = False


BAOSTOCK_TASK_DEFINITIONS = (
    BaostockTaskDefinition("baostock_ingestion_audit", "Baostock 运行框架审计", "验证独立 runner 的请求与运行审计链路。"),
    BaostockTaskDefinition("baostock_trade_dates_sync", "Baostock 交易日历同步", "Phase 1 交易日历受控手工同步。", ("start_date", "end_date")),
    BaostockTaskDefinition("baostock_stock_catalog_sync", "Baostock 证券目录同步", "Phase 1 证券目录快照受控手工同步。", ("as_of_date",)),
    BaostockTaskDefinition(
        "baostock_stock_catalog_daily_sync",
        "Baostock 每日证券目录同步",
        "收盘后按 Baostock 交易日历补齐最新证券目录快照。",
        max_runtime_seconds=900,
        stale_after_seconds=300,
        schedule_kind="daily_time",
        schedule_config={"time": "17:30"},
        enabled=True,
    ),
    BaostockTaskDefinition("baostock_stock_basic_sync", "Baostock 证券基础信息同步", "Phase 1 证券基础信息受控手工同步。", ("symbols",)),
)
BAOSTOCK_TASK_BY_KEY = {item.task_key: item for item in BAOSTOCK_TASK_DEFINITIONS}
BAOSTOCK_TASK_KEYS = tuple(BAOSTOCK_TASK_BY_KEY)


def validate_baostock_task_params(task_key: str, params: dict[str, Any]) -> dict[str, Any]:
    definition = BAOSTOCK_TASK_BY_KEY.get(task_key)
    if definition is None:
        raise ValueError(f"unknown Baostock task: {task_key}")
    if task_key == "baostock_stock_basic_sync":
        modes = [name for name in ("symbols", "catalog_as_of_date") if params.get(name) not in (None, "", [])]
        if len(modes) != 1 or set(params) - set(modes):
            raise ValueError("baostock_stock_basic_sync requires exactly one of symbols or catalog_as_of_date")
        return {name: params[name] for name in modes}
    missing = [name for name in definition.required_params if name not in params or params[name] in (None, "", [])]
    if missing:
        raise ValueError(f"{task_key} required parameters missing: {', '.join(missing)}")
    unknown = set(params) - set(definition.required_params)
    if unknown:
        raise ValueError(f"{task_key} unsupported parameters: {', '.join(sorted(unknown))}")
    return {name: params[name] for name in definition.required_params}
