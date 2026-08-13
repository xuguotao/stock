from __future__ import annotations

from src.data_ops.models import default_task_configs
from src.data_ops.task_catalog import TASK_CATALOG, task_catalog_item


def test_mootdx_daily_kline_sync_has_source_and_multiple_data_type_metadata() -> None:
    item = task_catalog_item("mootdx_daily_kline_sync")

    assert item == {
        "label": "日线主同步",
        "source": {"key": "mootdx", "name": "Mootdx"},
        "primary_data_type": "日线行情",
        "data_types": ["日线行情", "质量审计"],
        "operation_kind": "采集/同步",
        "description": "按最新有效股票池同步收盘日线，并记录单标的降级与质量审计。",
        "impact_scope": "股票日线、数据质量审计与依赖日线的研究分析",
    }


def test_unknown_task_has_safe_catalog_fallback() -> None:
    item = task_catalog_item("unregistered_task")

    assert item == {
        "label": "unregistered_task",
        "source": {"key": "internal", "name": "内部计算"},
        "primary_data_type": "其他数据",
        "data_types": ["其他数据"],
        "operation_kind": "其他",
        "description": "暂无任务目录说明。",
        "impact_scope": "待确认",
    }


def test_every_default_task_has_explicit_catalog_metadata() -> None:
    default_task_keys = {config.task_key for config in default_task_configs()}

    assert default_task_keys <= TASK_CATALOG.keys()


def test_mootdx_task_catalog_uses_precise_data_types_and_operation_kinds() -> None:
    assert task_catalog_item("mootdx_daily_server_health")["data_types"] == ["日线行情", "质量审计"]
    assert task_catalog_item("mootdx_daily_server_health")["operation_kind"] == "校验"
    assert task_catalog_item("mootdx_stock_catalog_sync")["primary_data_type"] == "证券主数据"
    assert task_catalog_item("mootdx_xdxr_sync")["primary_data_type"] == "除权除息"
    assert task_catalog_item("stock_universe_profile_refresh")["operation_kind"] == "计算/聚合"
    assert task_catalog_item("mootdx_daily_gap_repair")["operation_kind"] == "修复"
    assert task_catalog_item("mootdx_daily_gap_verify")["operation_kind"] == "校验"
    assert task_catalog_item("mootdx_daily_gap_review")["operation_kind"] == "手工任务"
    assert task_catalog_item("mootdx_daily_history_quality_census")["operation_kind"] == "手工任务"
    assert task_catalog_item("mootdx_daily_history_quality_census")["primary_data_type"] == "质量审计"
