from __future__ import annotations


def test_mootdx_task_definitions_are_the_single_source_for_schedule_and_labels() -> None:
    from src.data_ops.mootdx_tasks import MOOTDX_TASK_DEFINITIONS

    assert [definition.task_key for definition in MOOTDX_TASK_DEFINITIONS] == [
        "mootdx_daily_server_health",
        "mootdx_stock_catalog_sync",
        "mootdx_daily_kline_sync",
        "mootdx_daily_kline_reconcile",
        "mootdx_xdxr_sync",
        "stock_universe_profile_refresh",
    ]
    assert [definition.schedule_config for definition in MOOTDX_TASK_DEFINITIONS] == [
        {"interval_seconds": 900},
        {"time": "08:30", "rate_limit": 0.02, "timeout": 15, "bestip": False},
        {"time": "15:35", "rate_limit": 0.02, "timeout": 15, "bestip": False, "server": "117.34.114.27:7709", "daily_server_candidates": ["117.34.114.27:7709", "220.178.55.71:7709"]},
        {"time": "16:05", "rate_limit": 0.02, "timeout": 15, "bestip": False, "server": "117.34.114.27:7709", "daily_server_candidates": ["117.34.114.27:7709", "220.178.55.71:7709"]},
        {"time": "17:10", "rate_limit": 0.02, "timeout": 10, "bestip": False},
        {
            "time": "16:15",
            "lookback_days": 20,
            "min_trading_days": 15,
            "min_average_amount": 10_000_000,
            "min_listing_age_days": 0,
            "include_beijing": False,
        },
    ]
    assert all(definition.enabled for definition in MOOTDX_TASK_DEFINITIONS)
    assert all(definition.label and definition.description for definition in MOOTDX_TASK_DEFINITIONS)
    xdxr = next(definition for definition in MOOTDX_TASK_DEFINITIONS if definition.task_key == "mootdx_xdxr_sync")
    health = next(definition for definition in MOOTDX_TASK_DEFINITIONS if definition.task_key == "mootdx_daily_server_health")
    assert health.label == "日线服务器健康检查"
    assert health.sync_task == ""
    assert health.max_runtime_seconds == 720
    assert health.stale_after_seconds == 780
    assert xdxr.label == "除权除息同步"
    assert "Mootdx" in xdxr.description
    assert "审计" in xdxr.description
    assert xdxr.sync_task == "xdxr"
    assert xdxr.max_runtime_seconds == 900
    assert xdxr.stale_after_seconds == 300
