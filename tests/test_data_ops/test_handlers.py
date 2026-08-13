from __future__ import annotations

from datetime import date

import pytest

from src.data_ops.handlers import build_default_handlers, run_mootdx_daily_server_health
from src.data_ops.models import default_task_configs
from src.data_ops.runner import TASK_GROUPS


def test_handlers_call_injected_runners_without_web_dependencies() -> None:
    calls: list[str] = []
    handlers = build_default_handlers(
        minute5_runner=lambda **kwargs: calls.append("minute5") or {"inserted_rows": 5},
        quote_snapshot_runner=lambda **kwargs: calls.append("quote") or {"inserted_rows": 10},
        quote_rollup_runner=lambda **kwargs: calls.append("rollup") or {"optimized": True},
        data_status_runner=lambda **kwargs: calls.append("status") or {"quality": {"status": "ok"}},
        quality_snapshot_writer=lambda **kwargs: calls.append("quality") or {"rows": 3},
        daily_repair_runner=lambda **kwargs: calls.append("daily") or {"rows": 2},
        index_daily_sync_runner=lambda **kwargs: calls.append("index") or {"rows": 1},
        stock_master_runner=lambda **kwargs: calls.append("stock_master") or {"inserted_rows": 2},
    )

    assert handlers["stock_master_sync"]({})["inserted_rows"] == 2
    assert handlers["minute5_intraday_sync"]({"trade_date": "2026-06-12"})["inserted_rows"] == 5
    assert handlers["quote_snapshot_capture"]({})["inserted_rows"] == 10
    assert handlers["quote_rollup_refresh"]({})["optimized"] is True
    assert handlers["quality_snapshot"]({})["rows"] == 3
    result = handlers["post_close_maintenance"]({"trade_date": "2026-06-12"})

    assert result["trade_date"] == date(2026, 6, 12).isoformat()
    assert calls == [
        "stock_master",
        "minute5",
        "quote",
        "rollup",
        "status",
        "quality",
        "minute5",
        "status",
        "quality",
        "daily",
        "index",
    ]


def test_manual_repair_handlers_dispatch_persisted_overrides() -> None:
    calls: list[tuple[str, object]] = []

    class QualityService:
        def invalid_rows(self, trade_date, limit):
            calls.append(("invalid-before", trade_date))
            return {"items": [{"symbol": "000001.SZ"}]}

        def missing_symbols(self, trade_date, limit):
            calls.append(("missing-before", trade_date))
            return {"items": [{"symbol": "000002.SZ"}]}

        def delete_symbol_day_rows(self, trade_date, symbols):
            calls.append(("delete", symbols))
            return {"deleted_symbols": symbols}

    statuses = [
        {"quality": {"status": "warning", "issues": [], "daily": {"missing_symbols": 0}, "minute5": {"missing_symbols": 0}, "quote_snapshots": {"status": "ok", "issues": []}, "scheduled_checks": {"completeness_30d": {"affected_symbols": 0}}}},
        {"quality": {"status": "ok", "issues": [], "daily": {"missing_symbols": 0}, "minute5": {"missing_symbols": 0}, "quote_snapshots": {"status": "ok", "issues": []}, "scheduled_checks": {"completeness_30d": {"affected_symbols": 0}}}},
    ]
    handlers = build_default_handlers(
        minute5_quality_service=QualityService(),
        minute5_quality_repair_runner=lambda **kwargs: calls.append(("quality-sync", kwargs["symbols"])) or {"rows": 1},
        minute5_runner=lambda **kwargs: calls.append(("health-minute5", kwargs["trade_date"])) or {"rows": 1},
        quote_snapshot_runner=lambda **kwargs: {"rows": 1},
        data_status_runner=lambda: statuses.pop(0),
        quality_snapshot_writer=lambda **kwargs: {"rows": 1},
        daily_repair_runner=lambda **kwargs: {"rows": 1},
        quote_rollup_runner=lambda: {"rows": 1},
    )

    quality_result = handlers["minute5_quality_repair"]({
        "repair_kind": "invalid", "trade_date": "2026-07-08", "mode": "delete_and_refetch", "limit": 1000,
    })
    health_result = handlers["data_health_repair"]({"action_keys": []})

    assert quality_result["symbols"] == ["000001"]
    assert ("delete", ["000001"]) in calls
    assert ("quality-sync", ["000001"]) in calls
    assert health_result["after_plan"]["status"] == "ok"


def test_manual_repair_tasks_are_disabled_runner_only_defaults() -> None:
    configs = {config.task_key: config for config in default_task_configs()}

    assert configs["minute5_quality_repair"].enabled is False
    assert configs["minute5_quality_repair"].schedule_kind == "manual"
    assert configs["data_health_repair"].enabled is False
    assert configs["data_health_repair"].schedule_kind == "manual"
    assert {"minute5_quality_repair", "data_health_repair"} <= TASK_GROUPS["maintenance"]


def test_mootdx_daily_server_health_handler_returns_compact_audit_summary() -> None:
    payload = {
        "checked_at": "2026-08-04T08:10:00Z",
        "expires_at": "2026-08-04T08:30:00Z",
        "summary": {"available": True, "healthy_count": 3, "candidate_count": 141},
        "all_results": [{"server": "1.1.1.1:7709"}],
    }

    result = run_mootdx_daily_server_health(
        {},
        runner=lambda: (0, payload),
        output_path=lambda: "/srv/data-ops/runtime/mootdx_daily_servers.json",
    )

    assert result == {
        "output_path": "/srv/data-ops/runtime/mootdx_daily_servers.json",
        "checked_at": "2026-08-04T08:10:00Z",
        "expires_at": "2026-08-04T08:30:00Z",
        "available": True,
        "healthy_count": 3,
        "candidate_count": 141,
    }


def test_mootdx_daily_server_health_handler_raises_when_round_is_unavailable() -> None:
    payload = {
        "checked_at": "2026-08-04T08:10:00Z",
        "expires_at": "2026-08-04T08:30:00Z",
        "summary": {"available": False, "unavailable_reason": "no_healthy_servers", "healthy_count": 0, "candidate_count": 141},
    }

    with pytest.raises(RuntimeError, match="no_healthy_servers.*candidate_count=141"):
        run_mootdx_daily_server_health({}, runner=lambda: (1, payload), output_path=lambda: "/runtime/mootdx_daily_servers.json")


def test_default_handlers_register_mootdx_daily_server_health_in_maintenance_group() -> None:
    payload = {
        "checked_at": "2026-08-04T08:10:00Z",
        "expires_at": "2026-08-04T08:30:00Z",
        "summary": {"available": True, "healthy_count": 3, "candidate_count": 141},
    }

    handler = build_default_handlers(mootdx_daily_server_health_runner=lambda: (0, payload))["mootdx_daily_server_health"]

    assert "mootdx_daily_server_health" in TASK_GROUPS["maintenance"]
    assert handler({})["healthy_count"] == 3


def test_handler_exceptions_are_not_swallowed() -> None:
    handlers = build_default_handlers(minute5_runner=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        handlers["minute5_intraday_sync"]({"trade_date": "2026-06-12"})


def test_quote_snapshot_handler_passes_endpoint_and_chunk_size() -> None:
    calls = []

    def fake_quote_snapshot(**kwargs):
        calls.append(kwargs)
        return {"inserted_rows": 10, "quote_endpoint": kwargs["quote_endpoint"]}

    handlers = build_default_handlers(quote_snapshot_runner=fake_quote_snapshot)

    result = handlers["quote_snapshot_capture"]({"chunk_size": 500, "quote_endpoint": "sqt_utf8"})

    assert result["quote_endpoint"] == "sqt_utf8"
    assert calls[0]["chunk_size"] == 500
    assert calls[0]["quote_endpoint"] == "sqt_utf8"


def test_mootdx_handlers_run_independent_catalog_daily_and_reconciliation_tasks() -> None:
    calls = []

    def fake_mootdx_sync(**kwargs):
        calls.append(kwargs)
        return {"tasks": kwargs["tasks"], "daily_reconcile": kwargs.get("daily_reconcile", False)}

    handlers = build_default_handlers(mootdx_sync_runner=fake_mootdx_sync)

    assert handlers["mootdx_stock_catalog_sync"]({"trade_date": "2026-07-09"})["tasks"] == ["stock_catalog"]
    assert handlers["mootdx_daily_kline_sync"]({"trade_date": "2026-07-09"})["tasks"] == ["stock_kline_daily"]
    assert handlers["mootdx_daily_kline_reconcile"]({"trade_date": "2026-07-09"})["daily_reconcile"] is True
    assert handlers["mootdx_xdxr_sync"]({"trade_date": "2026-07-09"})["tasks"] == ["xdxr"]
    assert [call["daily_reconcile"] for call in calls] == [False, False, True, False]
    assert all(call["trade_date"] == date(2026, 7, 9) for call in calls)


@pytest.mark.parametrize(
    ("handler_key", "sync_task"),
    [
        ("mootdx_stock_catalog_sync", "stock_catalog"),
        ("mootdx_daily_kline_sync", "stock_kline_daily"),
        ("mootdx_daily_kline_reconcile", "stock_kline_daily"),
        ("mootdx_xdxr_sync", "xdxr"),
    ],
)
def test_mootdx_handler_task_keys_preserve_sync_task_contract(handler_key: str, sync_task: str) -> None:
    calls = []

    def fake_mootdx_sync(**kwargs):
        calls.append(kwargs)
        return {"tasks": kwargs["tasks"]}

    handler = build_default_handlers(mootdx_sync_runner=fake_mootdx_sync)[handler_key]

    result = handler({"trade_date": "2026-07-09"})

    assert result["tasks"] == [sync_task]
    assert calls[0]["tasks"] == [sync_task]


def test_mootdx_handler_passes_configured_connection_to_one_source_instance(monkeypatch) -> None:
    created = []
    calls = []

    class FakeMootdxSource:
        def __init__(self, **kwargs):
            created.append(kwargs)

    monkeypatch.setattr("src.data_ops.handlers.MootdxSource", FakeMootdxSource)

    def fake_mootdx_sync(**kwargs):
        calls.append(kwargs)
        return {"tasks": kwargs["tasks"]}

    handler = build_default_handlers(mootdx_sync_runner=fake_mootdx_sync)["mootdx_daily_kline_sync"]
    result = handler({
        "trade_date": "2026-07-09",
        "rate_limit": 0.02,
        "timeout": 20,
        "bestip": True,
        "server": "127.0.0.1:7709",
    })

    assert result == {"tasks": ["stock_kline_daily"]}
    assert created == [{
        "rate_limit": 0.02,
        "timeout": 20,
        "bestip": True,
        "server": ("127.0.0.1", 7709),
        "include_beijing": False,
    }]
    assert calls[0]["source"] is not None
    assert calls[0]["source"].__class__ is FakeMootdxSource


def test_mootdx_handler_uses_benchmarked_connection_defaults(monkeypatch) -> None:
    created = []

    class FakeMootdxSource:
        def __init__(self, **kwargs):
            created.append(kwargs)

    monkeypatch.setattr("src.data_ops.handlers.MootdxSource", FakeMootdxSource)
    handler = build_default_handlers(mootdx_sync_runner=lambda **kwargs: {"tasks": kwargs["tasks"]})["mootdx_daily_kline_sync"]

    handler({"trade_date": "2026-07-09"})

    assert created == [{
        "rate_limit": 0.02,
        "timeout": 15,
        "bestip": False,
        "server": None,
        "include_beijing": False,
    }]


def test_mootdx_handler_rejects_invalid_pinned_server() -> None:
    handler = build_default_handlers(mootdx_sync_runner=lambda **kwargs: {"tasks": kwargs["tasks"]})["mootdx_daily_kline_sync"]

    with pytest.raises(ValueError, match="host:port"):
        handler({"trade_date": "2026-07-09", "server": "not-a-server"})


def test_mootdx_handler_raises_when_sync_audit_is_failed() -> None:
    handlers = build_default_handlers(
        mootdx_sync_runner=lambda **kwargs: {
            "diagnostics": {"stock_kline_daily": {"audit": {"status": "failed", "reasons": ["coverage_below_target"]}}}
        }
    )

    with pytest.raises(RuntimeError, match="coverage_below_target"):
        handlers["mootdx_daily_kline_sync"]({"trade_date": "2026-07-09"})


def test_mootdx_reconcile_handler_preserves_the_requested_trade_date() -> None:
    calls = []
    handler = build_default_handlers(
        mootdx_sync_runner=lambda **kwargs: calls.append(kwargs) or {"tasks": kwargs["tasks"]}
    )["mootdx_daily_kline_reconcile"]

    handler({"trade_date": "2026-07-29"})

    assert calls[0]["tasks"] == ["stock_kline_daily"]
    assert calls[0]["trade_date"] == date(2026, 7, 29)
    assert calls[0]["daily_reconcile"] is True
    assert calls[0]["limit"] == 0


def test_mootdx_reconcile_handler_uses_quality_gap_symbols() -> None:
    calls = []
    handler = build_default_handlers(
        mootdx_sync_runner=lambda **kwargs: calls.append(kwargs) or {"tasks": kwargs["tasks"]},
        mootdx_reconcile_symbols_resolver=lambda trade_date: ["301717.SZ"] if trade_date == date(2026, 8, 10) else [],
    )["mootdx_daily_kline_reconcile"]

    handler({"trade_date": "2026-08-10"})

    assert calls[0]["symbols"] == ["301717.SZ"]


def test_mootdx_handler_raises_when_inner_sync_returns_failed() -> None:
    handler = build_default_handlers(
        mootdx_sync_runner=lambda **_: {
            "tasks": ["stock_catalog"],
            "failed": {"stock_catalog": "AttributeError: bad code"},
        }
    )["mootdx_stock_catalog_sync"]

    with pytest.raises(RuntimeError, match=r"stock_catalog.*AttributeError: bad code"):
        handler({"trade_date": "2026-07-16"})


def test_stock_universe_profile_handler_passes_configured_rules() -> None:
    calls = []
    handlers = build_default_handlers(stock_universe_profile_runner=lambda **kwargs: calls.append(kwargs) or {"universe_eligible": 2})

    result = handlers["stock_universe_profile_refresh"]({
        "lookback_days": 30,
        "min_trading_days": 20,
        "min_average_amount": 20_000_000,
        "min_listing_age_days": 60,
        "include_beijing": True,
        "symbols": ["000001.SZ"],
    })

    assert result["universe_eligible"] == 2
    assert calls[0]["rules"].lookback_days == 30
    assert calls[0]["rules"].min_trading_days == 20
    assert calls[0]["rules"].include_beijing is True
    assert calls[0]["symbols"] == ["000001.SZ"]


def test_default_handlers_do_not_register_retired_xdxr_sync() -> None:
    assert "xdxr_sync" not in build_default_handlers()
