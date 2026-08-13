"""Stable task-directory metadata used by data operations clients."""

from __future__ import annotations

from typing import TypedDict

class TaskSource(TypedDict):
    key: str
    name: str


class TaskCatalogItem(TypedDict):
    label: str
    source: TaskSource
    primary_data_type: str
    data_types: list[str]
    operation_kind: str
    description: str
    impact_scope: str


_UNKNOWN_ITEM: TaskCatalogItem = {
    "label": "",
    "source": {"key": "internal", "name": "内部计算"},
    "primary_data_type": "其他数据",
    "data_types": ["其他数据"],
    "operation_kind": "其他",
    "description": "暂无任务目录说明。",
    "impact_scope": "待确认",
}


def _item(
    *,
    label: str,
    source: TaskSource,
    primary_data_type: str,
    data_types: list[str],
    operation_kind: str,
    description: str,
    impact_scope: str,
) -> TaskCatalogItem:
    return {
        "label": label,
        "source": source,
        "primary_data_type": primary_data_type,
        "data_types": data_types,
        "operation_kind": operation_kind,
        "description": description,
        "impact_scope": impact_scope,
    }


_MOOTDX_SOURCE: TaskSource = {"key": "mootdx", "name": "Mootdx"}
_BAOSTOCK_SOURCE: TaskSource = {"key": "baostock", "name": "Baostock"}
_INTERNAL_SOURCE: TaskSource = {"key": "internal", "name": "内部计算"}
_REALTIME_SOURCE: TaskSource = {"key": "realtime_quote", "name": "实时行情"}


TASK_CATALOG: dict[str, TaskCatalogItem] = {
    "stock_master_sync": _item(label="证券主数据同步", source=_INTERNAL_SOURCE, primary_data_type="证券主数据", data_types=["证券主数据"], operation_kind="采集/同步", description="同步证券主数据。", impact_scope="证券基础信息与下游筛选"),
    "post_close_maintenance": _item(label="收盘后维护", source=_INTERNAL_SOURCE, primary_data_type="质量审计", data_types=["质量审计", "策略数据"], operation_kind="计算/聚合", description="执行收盘后的维护和分析任务。", impact_scope="数据健康与研究分析"),
    "minute5_intraday_sync": _item(label="5 分钟行情同步", source=_REALTIME_SOURCE, primary_data_type="分钟线行情", data_types=["分钟线行情", "质量审计"], operation_kind="采集/同步", description="同步盘中 5 分钟行情。", impact_scope="分钟线行情与盘中分析"),
    "quote_snapshot_capture": _item(label="实时行情快照", source=_REALTIME_SOURCE, primary_data_type="实时快照", data_types=["实时快照"], operation_kind="采集/同步", description="采集实时行情快照。", impact_scope="实时行情展示与盘中监控"),
    "quote_rollup_refresh": _item(label="实时快照聚合", source=_INTERNAL_SOURCE, primary_data_type="实时快照", data_types=["实时快照"], operation_kind="计算/聚合", description="聚合实时行情快照。", impact_scope="实时行情展示与盘中监控"),
    "quality_snapshot": _item(label="数据质量快照", source=_INTERNAL_SOURCE, primary_data_type="质量审计", data_types=["质量审计"], operation_kind="校验", description="生成数据质量快照。", impact_scope="数据健康监控"),
    "stock_readiness_snapshot": _item(label="股票可用性快照", source=_INTERNAL_SOURCE, primary_data_type="质量审计", data_types=["证券主数据", "日线行情", "分钟线行情", "质量审计"], operation_kind="校验", description="评估股票数据可用性。", impact_scope="股票池筛选与研究分析"),
    "stock_readiness_repair": _item(label="股票可用性修复", source=_INTERNAL_SOURCE, primary_data_type="质量审计", data_types=["质量审计"], operation_kind="修复", description="修复股票可用性异常。", impact_scope="股票池筛选与研究分析"),
    "minute5_quality_repair": _item(label="5 分钟行情质量修复", source=_INTERNAL_SOURCE, primary_data_type="分钟线行情", data_types=["分钟线行情", "质量审计"], operation_kind="修复", description="修复 5 分钟行情质量问题。", impact_scope="分钟线行情与盘中分析"),
    "data_health_repair": _item(label="数据健康修复", source=_INTERNAL_SOURCE, primary_data_type="质量审计", data_types=["质量审计"], operation_kind="修复", description="按选定动作修复数据健康问题。", impact_scope="数据健康监控"),
    "research_adjustment_refresh": _item(label="研究复权刷新", source=_INTERNAL_SOURCE, primary_data_type="除权除息", data_types=["除权除息", "日线行情", "策略数据"], operation_kind="计算/聚合", description="刷新研究使用的复权数据。", impact_scope="研究分析与策略数据"),
    "mootdx_daily_server_health": _item(label="日线服务器健康检查", source=_MOOTDX_SOURCE, primary_data_type="日线行情", data_types=["日线行情", "质量审计"], operation_kind="校验", description="探测 Mootdx 内置 HQ 全量服务器，生成本地日线健康池并保留运行审计。", impact_scope="Mootdx 日线同步能力与数据质量审计"),
    "mootdx_stock_catalog_sync": _item(label="股票目录同步", source=_MOOTDX_SOURCE, primary_data_type="证券主数据", data_types=["证券主数据", "质量审计"], operation_kind="采集/同步", description="从 mootdx 全量股票目录建立权威快照，并审计新增、移除和 ST 变化。", impact_scope="证券主数据、股票池与下游筛选"),
    "mootdx_daily_kline_sync": _item(label="日线主同步", source=_MOOTDX_SOURCE, primary_data_type="日线行情", data_types=["日线行情", "质量审计"], operation_kind="采集/同步", description="按最新有效股票池同步收盘日线，并记录单标的降级与质量审计。", impact_scope="股票日线、数据质量审计与依赖日线的研究分析"),
    "mootdx_daily_kline_reconcile": _item(label="日线缺口核对", source=_MOOTDX_SOURCE, primary_data_type="日线行情", data_types=["日线行情", "质量审计"], operation_kind="校验", description="仅请求当日缺失的日线标的，避免全量重复同步。", impact_scope="股票日线与数据质量审计"),
    "mootdx_xdxr_sync": _item(label="除权除息同步", source=_MOOTDX_SOURCE, primary_data_type="除权除息", data_types=["除权除息", "质量审计"], operation_kind="采集/同步", description="同步 Mootdx 历史除权除息（XDXR）信息，并保留逐标的同步审计。", impact_scope="除权除息数据与复权研究分析"),
    "stock_universe_profile_refresh": _item(label="可用股票池标签刷新", source=_INTERNAL_SOURCE, primary_data_type="策略数据", data_types=["证券主数据", "日线行情", "策略数据"], operation_kind="计算/聚合", description="按目录与日线事实重算全项目统一的可用股票池与流动性标签。", impact_scope="股票池筛选与研究分析"),
    "mootdx_daily_gap_repair": _item(label="Mootdx 日线缺口修复", source=_MOOTDX_SOURCE, primary_data_type="日线行情", data_types=["日线行情", "质量审计"], operation_kind="修复", description="按审核后的缺口范围修复 Mootdx 日线。", impact_scope="股票日线与数据质量审计"),
    "mootdx_daily_gap_verify": _item(label="Mootdx 日线缺口验证", source=_MOOTDX_SOURCE, primary_data_type="日线行情", data_types=["日线行情", "质量审计"], operation_kind="校验", description="验证 Mootdx 日线缺口修复结果。", impact_scope="股票日线与数据质量审计"),
    "mootdx_daily_gap_review": _item(label="Mootdx 日线缺口审核", source=_MOOTDX_SOURCE, primary_data_type="日线行情", data_types=["日线行情", "质量审计"], operation_kind="手工任务", description="人工审核 Mootdx 日线缺口处理范围。", impact_scope="股票日线与数据质量审计"),
    "mootdx_daily_history_quality_census": _item(label="Mootdx 历史日线质量普查", source=_MOOTDX_SOURCE, primary_data_type="质量审计", data_types=["日线行情", "质量审计"], operation_kind="手工任务", description="按指定历史范围只读普查日线覆盖、来源状态和基础字段质量，不修改日线事实数据。", impact_scope="Mootdx 历史日线质量审计与人工核验队列"),
    "baostock_ingestion_audit": _item(label="Baostock 运行框架审计", source=_BAOSTOCK_SOURCE, primary_data_type="质量审计", data_types=["质量审计"], operation_kind="校验", description="验证独立 runner 的请求与运行审计链路。", impact_scope="Baostock 任务运行审计"),
    "baostock_trade_dates_sync": _item(label="Baostock 交易日历同步", source=_BAOSTOCK_SOURCE, primary_data_type="交易日历", data_types=["交易日历"], operation_kind="采集/同步", description="Phase 1 交易日历受控手工同步。", impact_scope="交易日历与依赖日期判断的任务"),
    "baostock_stock_catalog_sync": _item(label="Baostock 证券目录同步", source=_BAOSTOCK_SOURCE, primary_data_type="证券主数据", data_types=["证券主数据"], operation_kind="采集/同步", description="Phase 1 证券目录快照受控手工同步。", impact_scope="证券主数据与股票池"),
    "baostock_stock_catalog_daily_sync": _item(label="Baostock 每日证券目录同步", source=_BAOSTOCK_SOURCE, primary_data_type="证券主数据", data_types=["证券主数据"], operation_kind="采集/同步", description="收盘后按 Baostock 交易日历补齐最新证券目录快照。", impact_scope="证券主数据与股票池"),
    "baostock_stock_basic_sync": _item(label="Baostock 证券基础信息同步", source=_BAOSTOCK_SOURCE, primary_data_type="证券主数据", data_types=["证券主数据"], operation_kind="采集/同步", description="Phase 1 证券基础信息受控手工同步。", impact_scope="证券基础信息与下游筛选"),
}


def task_catalog_item(task_key: str) -> TaskCatalogItem:
    """Return a detached metadata object, including a stable unknown-task fallback."""
    item = TASK_CATALOG.get(task_key)
    if item is None:
        item = {**_UNKNOWN_ITEM, "label": task_key}
    return {
        **item,
        "source": dict(item["source"]),
        "data_types": list(item["data_types"]),
    }
