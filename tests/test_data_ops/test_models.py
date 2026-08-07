from __future__ import annotations

import json

import pytest

from src.data_ops.models import (
    VALID_TASK_STATUSES,
    DataOpsTaskConfig,
    DataOpsTaskStatus,
    default_task_configs,
    manual_override_for_task,
    parse_schedule_config,
    serialize_schedule_config,
)


def test_default_task_configs_cover_first_runner_tasks() -> None:
    configs = default_task_configs()

    assert [config.task_key for config in configs] == [
        "stock_master_sync",
        "post_close_maintenance",
        "minute5_intraday_sync",
        "quote_snapshot_capture",
        "quote_rollup_refresh",
        "quality_snapshot",
        "stock_readiness_snapshot",
        "stock_readiness_repair",
        "minute5_quality_repair",
        "data_health_repair",
        "mootdx_daily_gap_repair",
        "mootdx_daily_gap_verify",
        "mootdx_daily_gap_review",
        "research_adjustment_refresh",
        "mootdx_daily_server_health",
        "mootdx_stock_catalog_sync",
        "mootdx_daily_kline_sync",
        "mootdx_daily_kline_reconcile",
        "mootdx_xdxr_sync",
        "stock_universe_profile_refresh",
        "baostock_ingestion_audit",
            "baostock_trade_dates_sync",
            "baostock_stock_catalog_sync",
            "baostock_stock_catalog_daily_sync",
            "baostock_stock_basic_sync",
    ]
    assert all(
        config.enabled
        for config in configs
        if config.task_key not in {
            "stock_readiness_repair", "minute5_quality_repair", "data_health_repair",
            "mootdx_daily_gap_repair", "mootdx_daily_gap_verify", "mootdx_daily_gap_review",
            "baostock_ingestion_audit", "baostock_trade_dates_sync", "baostock_stock_catalog_sync", "baostock_stock_basic_sync",
        }
    )
    assert next(config for config in configs if config.task_key == "stock_readiness_repair").enabled is False
    quote_snapshot = next(config for config in configs if config.task_key == "quote_snapshot_capture")
    assert quote_snapshot.schedule_config["chunk_size"] == 500
    assert quote_snapshot.schedule_config["quote_endpoint"] == "sqt_utf8"
    mootdx_catalog = next(config for config in configs if config.task_key == "mootdx_stock_catalog_sync")
    mootdx_health = next(config for config in configs if config.task_key == "mootdx_daily_server_health")
    mootdx_daily = next(config for config in configs if config.task_key == "mootdx_daily_kline_sync")
    mootdx_reconcile = next(config for config in configs if config.task_key == "mootdx_daily_kline_reconcile")
    mootdx_xdxr = next(config for config in configs if config.task_key == "mootdx_xdxr_sync")
    assert mootdx_catalog.schedule_config == {"time": "08:30", "rate_limit": 0.02, "timeout": 15, "bestip": False}
    assert mootdx_health.schedule_kind == "interval"
    assert mootdx_health.schedule_config == {"interval_seconds": 900}
    assert mootdx_health.max_runtime_seconds == 720
    assert mootdx_health.stale_after_seconds == 780
    assert mootdx_daily.schedule_config == {
        "time": "15:35", "rate_limit": 0.02, "timeout": 15, "bestip": False,
        "server": "117.34.114.27:7709", "daily_server_candidates": ["117.34.114.27:7709", "220.178.55.71:7709"],
    }
    assert mootdx_reconcile.schedule_config == {
        "time": "16:05", "rate_limit": 0.02, "timeout": 15, "bestip": False,
        "server": "117.34.114.27:7709", "daily_server_candidates": ["117.34.114.27:7709", "220.178.55.71:7709"],
    }
    assert mootdx_xdxr.schedule_config == {"time": "17:10", "rate_limit": 0.02, "timeout": 10, "bestip": False}
    assert mootdx_xdxr.max_runtime_seconds == 900
    assert mootdx_xdxr.stale_after_seconds == 300
    universe_profile = next(config for config in configs if config.task_key == "stock_universe_profile_refresh")
    assert universe_profile.schedule_config["time"] == "16:15"
    assert universe_profile.schedule_config["min_average_amount"] == 10_000_000


def test_schedule_config_serializes_stably() -> None:
    payload = {"interval_seconds": 60, "window": {"start": "09:30", "end": "15:00"}}

    encoded = serialize_schedule_config(payload)

    assert encoded == json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert parse_schedule_config(encoded) == payload


def test_rejects_invalid_task_status() -> None:
    assert "running" in VALID_TASK_STATUSES

    with pytest.raises(ValueError, match="invalid data ops task status"):
        DataOpsTaskStatus(task_key="x", enabled=True, status="unknown")


def test_task_config_round_trips_schedule_config() -> None:
    config = DataOpsTaskConfig(
        task_key="quote_snapshot_capture",
        enabled=True,
        schedule_kind="interval",
        schedule_config={"interval_seconds": 10},
    )

    assert config.schedule_config_json == '{"interval_seconds":10}'


def test_manual_override_is_task_scoped_and_does_not_replace_schedule() -> None:
    schedule_config = {"interval_seconds": 60, "manual_override": {"trade_date": "2026-07-22", "include_st": False}}

    override = manual_override_for_task("minute5_intraday_sync", schedule_config)

    assert override == {"trade_date": "2026-07-22", "include_st": False}
    assert schedule_config["interval_seconds"] == 60
