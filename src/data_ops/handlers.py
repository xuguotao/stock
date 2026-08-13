"""Task handlers for the standalone data operations runner."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Callable

from src.core.constants import format_symbol
from src.data.clickhouse_source import ClickHouseStockDataSource
from src.data.mootdx_source import MootdxSource
from src.data_ops.mootdx_daily_server_health import refresh_daily_servers, runtime_config_path
from src.data_ops.mootdx_tasks import MOOTDX_TASK_BY_KEY
from src.data_ops.baostock_tasks import BAOSTOCK_TASK_BY_KEY, validate_baostock_task_params
from src.trading.scheduler import TradingScheduler
from src.web.backend.data_health_repair import build_data_health_repair_plan
from src.web.backend.minute5_quality import Minute5QualityService

TaskHandler = Callable[[dict[str, Any]], dict[str, Any]]


def build_default_handlers(
    *,
    minute5_runner: Callable[..., dict[str, Any]] | None = None,
    quote_snapshot_runner: Callable[..., dict[str, Any]] | None = None,
    quote_rollup_runner: Callable[..., dict[str, Any]] | None = None,
    data_status_runner: Callable[..., dict[str, Any]] | None = None,
    quality_snapshot_writer: Callable[..., dict[str, Any]] | None = None,
    daily_repair_runner: Callable[..., dict[str, Any]] | None = None,
    index_daily_sync_runner: Callable[..., dict[str, Any]] | None = None,
    stock_master_runner: Callable[..., dict[str, Any]] | None = None,
    stock_readiness_snapshot_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    stock_readiness_repair_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    minute5_quality_service: Any | None = None,
    minute5_quality_repair_runner: Callable[..., dict[str, Any]] | None = None,
    mootdx_sync_runner: Callable[..., dict[str, Any]] | None = None,
    stock_universe_profile_runner: Callable[..., dict[str, Any]] | None = None,
    research_adjustment_refresh_runner: Callable[..., dict[str, Any]] | None = None,
    mootdx_daily_gap_verify_runner: Callable[..., dict[str, Any]] | None = None,
    mootdx_daily_gap_repair_runner: Callable[..., dict[str, Any]] | None = None,
    mootdx_daily_gap_review_writer: Callable[..., dict[str, Any]] | None = None,
    mootdx_daily_server_health_runner: Callable[[], tuple[int, dict[str, Any]]] | None = None,
    mootdx_reconcile_symbols_resolver: Callable[[date], list[str]] | None = None,
    baostock_metadata_runner: Callable[..., dict[str, Any]] | None = None,
    baostock_daily_catalog_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, TaskHandler]:
    if stock_master_runner is None:
        from src.data.clickhouse_stock_master_sync import sync_clickhouse_stock_master

        stock_master_runner = sync_clickhouse_stock_master
    if minute5_runner is None:
        from src.data.clickhouse_minute5_sync import sync_clickhouse_minute5_kline

        minute5_runner = sync_clickhouse_minute5_kline
    if quote_snapshot_runner is None:
        from src.data.clickhouse_quote_snapshot_sync import sync_clickhouse_quote_snapshots

        quote_snapshot_runner = sync_clickhouse_quote_snapshots
    if quote_rollup_runner is None:
        from src.data.clickhouse_table_maintenance import optimize_quote_snapshot_rollups

        quote_rollup_runner = optimize_quote_snapshot_rollups
    if data_status_runner is None:
        from src.web.backend.data_status import inspect_clickhouse_database

        data_status_runner = inspect_clickhouse_database
    if quality_snapshot_writer is None:
        from src.web.backend.data_status import persist_clickhouse_quality_snapshot

        quality_snapshot_writer = persist_clickhouse_quality_snapshot
    if daily_repair_runner is None:
        from src.data.clickhouse_daily_sync import sync_clickhouse_daily_from_minute5

        daily_repair_runner = sync_clickhouse_daily_from_minute5
    if index_daily_sync_runner is None:
        from src.data.clickhouse_daily_sync import sync_clickhouse_index_daily

        index_daily_sync_runner = sync_clickhouse_index_daily
    if stock_readiness_snapshot_runner is None:
        from src.data.stock_data_readiness import run_readiness_snapshot

        stock_readiness_snapshot_runner = run_readiness_snapshot
    if stock_readiness_repair_runner is None:
        from src.data.stock_data_readiness import run_readiness_repair

        stock_readiness_repair_runner = run_readiness_repair
    if minute5_quality_service is None:
        minute5_quality_service = Minute5QualityService()
    if minute5_quality_repair_runner is None:
        from src.data.clickhouse_minute5_sync import sync_clickhouse_minute5_history_window

        minute5_quality_repair_runner = sync_clickhouse_minute5_history_window
    if mootdx_sync_runner is None:
        from src.data.mootdx_clickhouse_sync import sync_mootdx_offline_data

        mootdx_sync_runner = sync_mootdx_offline_data
    if mootdx_daily_gap_verify_runner is None:
        from src.data.mootdx_clickhouse_sync import verify_mootdx_daily_gaps

        mootdx_daily_gap_verify_runner = verify_mootdx_daily_gaps
    if mootdx_daily_gap_repair_runner is None:
        from src.data.mootdx_clickhouse_sync import repair_mootdx_daily_gaps

        mootdx_daily_gap_repair_runner = repair_mootdx_daily_gaps
    if mootdx_daily_gap_review_writer is None:
        mootdx_daily_gap_review_writer = write_mootdx_daily_gap_review
    if stock_universe_profile_runner is None:
        from src.data.stock_universe_profile import refresh_stock_universe_profiles

        stock_universe_profile_runner = lambda **kwargs: refresh_stock_universe_profiles(
            client=ClickHouseStockDataSource()._client_instance(), **kwargs
        )
    if research_adjustment_refresh_runner is None:
        from src.data.research_adjustment_refresh import refresh_research_adjustments
        research_adjustment_refresh_runner = lambda **_kwargs: refresh_research_adjustments(
            client=ClickHouseStockDataSource()._client_instance()
        )
    if mootdx_daily_server_health_runner is None:
        mootdx_daily_server_health_runner = refresh_daily_servers
    if mootdx_reconcile_symbols_resolver is None:
        mootdx_reconcile_symbols_resolver = _daily_quality_gap_symbols
    if baostock_metadata_runner is None:
        from src.data.baostock.ingestion import run_baostock_metadata
        baostock_metadata_runner = run_baostock_metadata
    if baostock_daily_catalog_runner is None:
        from src.data.baostock.ingestion import run_baostock_daily_catalog_sync
        baostock_daily_catalog_runner = run_baostock_daily_catalog_sync

    return {
        "stock_master_sync": lambda params: run_stock_master_sync(params, stock_master_runner),
        "minute5_intraday_sync": lambda params: run_minute5_intraday_sync(params, minute5_runner),
        "quote_snapshot_capture": lambda params: run_quote_snapshot_capture(params, quote_snapshot_runner),
        "quote_rollup_refresh": lambda params: run_quote_rollup_refresh(params, quote_rollup_runner),
        "quality_snapshot": lambda params: run_quality_snapshot(params, data_status_runner, quality_snapshot_writer),
        "post_close_maintenance": lambda params: run_post_close_maintenance(
            params,
            minute5_runner=minute5_runner,
            data_status_runner=data_status_runner,
            quality_snapshot_writer=quality_snapshot_writer,
            daily_repair_runner=daily_repair_runner,
            index_daily_sync_runner=index_daily_sync_runner,
        ),
        "stock_readiness_snapshot": stock_readiness_snapshot_runner,
        "stock_readiness_repair": stock_readiness_repair_runner,
        "minute5_quality_repair": lambda params: run_minute5_quality_repair(
            params, quality_service=minute5_quality_service, repair_runner=minute5_quality_repair_runner
        ),
        "data_health_repair": lambda params: run_data_health_repair(
            params,
            minute5_runner=minute5_runner,
            quote_snapshot_runner=quote_snapshot_runner,
            data_status_runner=data_status_runner,
            daily_repair_runner=daily_repair_runner,
            quality_snapshot_writer=quality_snapshot_writer,
            quote_rollup_runner=quote_rollup_runner,
        ),
        "mootdx_daily_gap_repair": lambda params: run_mootdx_daily_gap_repair(params, mootdx_daily_gap_repair_runner),
        "mootdx_daily_gap_verify": lambda params: run_mootdx_daily_gap_verify(params, mootdx_daily_gap_verify_runner),
        "mootdx_daily_gap_review": lambda params: run_mootdx_daily_gap_review(params, mootdx_daily_gap_review_writer),
        "mootdx_daily_server_health": lambda params: run_mootdx_daily_server_health(
            params, runner=mootdx_daily_server_health_runner
        ),
        **{
            task_key: lambda params, definition=definition: run_mootdx_sync(
                params,
                mootdx_sync_runner,
                task=definition.sync_task,
                daily_reconcile=definition.daily_reconcile,
                reconcile_symbols_resolver=mootdx_reconcile_symbols_resolver,
            )
            for task_key, definition in MOOTDX_TASK_BY_KEY.items()
            if task_key != "stock_universe_profile_refresh" and definition.sync_task
        },
        "stock_universe_profile_refresh": lambda params: run_stock_universe_profile_refresh(params, stock_universe_profile_runner),
        "research_adjustment_refresh": lambda _params: research_adjustment_refresh_runner(),
        "baostock_ingestion_audit": lambda params: run_baostock_framework_task("baostock_ingestion_audit", params),
        "baostock_stock_catalog_daily_sync": lambda params: run_baostock_daily_catalog_task(
            params, baostock_daily_catalog_runner
        ),
        **{task_key: lambda params, task_key=task_key: run_baostock_metadata_task(task_key, params, baostock_metadata_runner)
           for task_key in BAOSTOCK_TASK_BY_KEY if task_key not in {"baostock_ingestion_audit", "baostock_stock_catalog_daily_sync"}},
    }


def run_baostock_framework_task(task_key: str, params: dict[str, Any]) -> dict[str, Any]:
    """Validate the durable request contract; source access begins in later phases."""
    request = {key: value for key, value in params.items() if key not in {"progress", "manual_trigger", "manual_request_id", "runner_run_id"}}
    validate_baostock_task_params(task_key, request)
    return {
        "request_id": str(params.get("manual_request_id") or ""),
        "run_id": str(params.get("runner_run_id") or ""),
        "status": "framework_ready",
    }


def run_baostock_metadata_task(task_key: str, params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    request = {key: value for key, value in params.items() if key not in {"progress", "manual_trigger", "manual_request_id", "runner_run_id"}}
    return runner(task_key=task_key, params=validate_baostock_task_params(task_key, request), run_id=str(params["runner_run_id"]))


def run_baostock_daily_catalog_task(params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    request = {
        key: value for key, value in params.items()
        if key not in {"time", "progress", "manual_trigger", "manual_request_id", "runner_run_id"}
    }
    validate_baostock_task_params("baostock_stock_catalog_daily_sync", request)
    progress = params.get("progress")
    return runner(run_id=str(params["runner_run_id"]), progress=progress if callable(progress) else None)


def run_mootdx_daily_server_health(
    _params: dict[str, Any],
    *,
    runner: Callable[[], tuple[int, dict[str, Any]]] = refresh_daily_servers,
    output_path: Callable[[], Any] = runtime_config_path,
) -> dict[str, Any]:
    """Run the local server-pool refresh and retain only a compact audit result."""
    exit_code, payload = runner()
    summary = payload.get("summary", {})
    result = {
        "output_path": str(output_path()),
        "checked_at": str(payload.get("checked_at", "")),
        "expires_at": str(payload.get("expires_at", "")),
        "available": bool(summary.get("available")),
        "healthy_count": int(summary.get("healthy_count", 0)),
        "candidate_count": int(summary.get("candidate_count", 0)),
    }
    if exit_code != 0 or not result["available"]:
        reason = str(summary.get("unavailable_reason") or "unknown")
        raise RuntimeError(
            "mootdx daily server health unavailable: "
            f"{reason}; candidate_count={result['candidate_count']}; output_path={result['output_path']}"
        )
    return result


def run_mootdx_daily_gap_repair(params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    items = _daily_gap_items(params)
    progress = params.get("progress")
    return runner(items=items, progress=progress if callable(progress) else None)


def run_mootdx_daily_gap_verify(params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    items = _daily_gap_items(params)
    progress = params.get("progress")
    return runner(items=items, progress=progress if callable(progress) else None)


def run_mootdx_daily_gap_review(params: dict[str, Any], writer: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    return writer(
        symbol=str(params["symbol"]), start_date=_as_date(params["start_date"]), end_date=_as_date(params["end_date"]),
        reason=str(params["reason"]), request_id=str(params["manual_request_id"]), runner_run_id=str(params["runner_run_id"]),
    )


def write_mootdx_daily_gap_review(*, symbol: str, start_date: date, end_date: date, reason: str, request_id: str, runner_run_id: str) -> dict[str, Any]:
    from src.data.mootdx_clickhouse_sync import ensure_mootdx_tables

    client = ClickHouseStockDataSource()._client_instance()
    ensure_mootdx_tables(client)
    decided_at = datetime.now()
    client.execute("insert into mootdx_daily_gap_reviews values", [
        (decided_at, request_id, runner_run_id, symbol, start_date, end_date, "no_repair", reason),
    ])
    return {"decision": "no_repair", "decided_at": decided_at.isoformat(), "symbol": symbol,
            "start_date": start_date.isoformat(), "end_date": end_date.isoformat(), "request_id": request_id,
            "runner_run_id": runner_run_id}


def _daily_gap_items(params: dict[str, Any]) -> list[SimpleNamespace]:
    items = params.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("items must be a non-empty list")
    return [SimpleNamespace(symbol=str(item["symbol"]), start_date=_as_date(item["start_date"]), end_date=_as_date(item["end_date"]),
                            evidence=str(item["evidence"]), trade_dates=[_as_date(value) for value in item["trade_dates"]] if item.get("trade_dates") is not None else None)
            for item in items]


def _daily_gap_item_json(item: SimpleNamespace) -> dict[str, Any]:
    return {"symbol": item.symbol, "start_date": item.start_date.isoformat(), "end_date": item.end_date.isoformat(),
            "evidence": item.evidence, "trade_dates": [value.isoformat() for value in item.trade_dates] if item.trade_dates else None}


def _as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def run_stock_master_sync(params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    progress = params.get("progress")
    if callable(progress):
        progress(20, "fetching", "同步股票主数据")
    result = runner()
    if callable(progress):
        progress(100, "completed", "股票主数据同步完成")
    return result


def run_minute5_intraday_sync(params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    trade_date = _trade_date(params)
    progress = params.get("progress")
    return runner(
        trade_date=trade_date,
        limit=int(params.get("limit") or 0),
        symbols=params.get("symbols"),
        include_st=bool(params.get("include_st") or False),
        progress=progress if callable(progress) else None,
    )


def run_quote_snapshot_capture(params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    progress = params.get("progress")
    return runner(
        limit=int(params.get("limit") or 0),
        include_st=bool(params.get("include_st") or False),
        chunk_size=int(params.get("chunk_size") or 500),
        timeout_seconds=int(params.get("timeout_seconds") or 8),
        quote_endpoint=str(params.get("quote_endpoint") or "sqt_utf8"),
        progress=progress if callable(progress) else None,
    )


def run_quote_rollup_refresh(params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    return runner()


def run_mootdx_sync(
    params: dict[str, Any],
    runner: Callable[..., dict[str, Any]],
    *,
    task: str,
    daily_reconcile: bool = False,
    reconcile_symbols_resolver: Callable[[date], list[str]] | None = None,
) -> dict[str, Any]:
    progress = params.get("progress")
    trade_date = _trade_date(params)
    manual_reconcile = False
    if task == "stock_kline_daily" and params.get("manual_trigger") and not TradingScheduler().is_trading_day(trade_date):
        trade_date = _latest_trade_calendar_date() or _latest_daily_trade_date() or trade_date
        manual_reconcile = True
    reconcile_symbols = reconcile_symbols_resolver(trade_date) if daily_reconcile and reconcile_symbols_resolver else None
    result = runner(
        tasks=[task],
        source=_mootdx_source_from_params(params),
        symbols=reconcile_symbols,
        trade_date=trade_date,
        limit=int(params.get("limit") or 0),
        include_beijing=bool(params.get("include_beijing") or False),
        daily_reconcile=daily_reconcile or manual_reconcile,
        progress=progress if callable(progress) else None,
    )
    audit = ((result.get("diagnostics") or {}).get(task) or {}).get("audit") or {}
    failed = result.get("failed") or {}
    if failed:
        raise RuntimeError(f"mootdx {task} failed: {failed.get(task) or failed}")
    if audit.get("status") == "failed":
        reasons = ", ".join(str(reason) for reason in audit.get("reasons") or [])
        raise RuntimeError(f"mootdx {task} audit failed: {reasons or 'unknown'}")
    return result


def _daily_quality_gap_symbols(trade_date: date) -> list[str]:
    """Return only unresolved business gaps for one trading date."""
    from src.web.backend.mootdx_quality import MootdxQualityService

    quality = MootdxQualityService().daily_quality(
        start_date=trade_date,
        end_date=trade_date,
        missing_limit=10_000,
    )
    return sorted({
        str(item["symbol"])
        for item in quality["missing_details"]
        if trade_date.isoformat() in item["missing_dates"]
        and item["classification"] in {"repair_candidate", "needs_review"}
    })


def _mootdx_source_from_params(params: dict[str, Any]) -> MootdxSource:
    """Build one reusable source for the full task run from task configuration."""
    server = _mootdx_server(params.get("server"))
    kwargs: dict[str, Any] = {
        "rate_limit": float(params.get("rate_limit") or 0.02),
        "timeout": int(params.get("timeout") or 15),
        "bestip": bool(params.get("bestip") or False),
        "server": server,
        "include_beijing": bool(params.get("include_beijing") or False),
    }
    candidates = _mootdx_servers(params.get("daily_server_candidates"))
    if candidates:
        kwargs["daily_server_candidates"] = candidates
    return MootdxSource(**kwargs)


def _mootdx_server(value: Any) -> tuple[str, int] | None:
    if value is None or not str(value).strip():
        return None
    host, separator, port = str(value).strip().partition(":")
    if not separator or not host or not port.isdigit():
        raise ValueError("Mootdx 服务器必须为 host:port 格式")
    return host, int(port)


def _mootdx_servers(value: Any) -> tuple[tuple[str, int], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError("Mootdx 候选服务器必须为 host:port 列表")
    servers = tuple(_mootdx_server(item) for item in value)
    return tuple(server for server in servers if server is not None)


def run_stock_universe_profile_refresh(params: dict[str, Any], runner: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    from src.data.stock_universe_profile import StockUniverseProfileRules

    progress = params.get("progress")
    return runner(
        rules=StockUniverseProfileRules.from_mapping(params),
        rule_version=max(1, int(params.get("rule_version") or 1)),
        symbols=params.get("symbols"),
        progress=progress if callable(progress) else None,
    )


def _latest_daily_trade_date() -> date | None:
    try:
        rows = ClickHouseStockDataSource()._client_instance().execute(
            "select max(trade_date) from mootdx_stock_kline final where frequency = 'daily'"
        )
    except Exception:  # noqa: BLE001 - manual execution still records the normal source error if unavailable.
        return None
    value = rows[0][0] if rows and rows[0] else None
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def _latest_trade_calendar_date() -> date | None:
    try:
        rows = ClickHouseStockDataSource()._client_instance().execute(
            "select max(date) from trade_calendar where is_open = 1 and date <= today()"
        )
    except Exception:  # noqa: BLE001
        return None
    value = rows[0][0] if rows and rows[0] else None
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def run_quality_snapshot(
    params: dict[str, Any],
    data_status_runner: Callable[..., dict[str, Any]],
    quality_snapshot_writer: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    progress = params.get("progress")
    if callable(progress):
        progress(20, "checking", "读取数据质量状态")
    status = data_status_runner()
    if callable(progress):
        progress(70, "writing", "写入数据质量快照")
    return quality_snapshot_writer(quality=status.get("quality"))


def run_post_close_maintenance(
    params: dict[str, Any],
    *,
    minute5_runner: Callable[..., dict[str, Any]],
    data_status_runner: Callable[..., dict[str, Any]],
    quality_snapshot_writer: Callable[..., dict[str, Any]],
    daily_repair_runner: Callable[..., dict[str, Any]],
    index_daily_sync_runner: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    trade_date = _trade_date(params)
    progress = params.get("progress")
    if callable(progress):
        progress(10, "minute5", "同步 5m 分钟线")
    minute5 = minute5_runner(
        trade_date=trade_date,
        limit=int(params.get("limit") or 0),
        symbols=None,
        include_st=False,
        progress=progress if callable(progress) else None,
    )
    if callable(progress):
        progress(55, "checking", "检查数据质量")
    status = data_status_runner()
    if callable(progress):
        progress(70, "quality_snapshot", "写入质量快照")
    quality = quality_snapshot_writer(quality=status.get("quality"))
    if callable(progress):
        progress(82, "daily_repair", "修复日线")
    daily = daily_repair_runner(trade_date=trade_date)
    if callable(progress):
        progress(92, "index_daily", "同步指数日线")
    index_daily = index_daily_sync_runner(start=trade_date - timedelta(days=6), end=trade_date)
    return {
        "trade_date": trade_date.isoformat(),
        "minute5": minute5,
        "quality_snapshot": quality,
        "daily_repair": daily,
        "index_daily": index_daily,
    }


def run_minute5_quality_repair(
    params: dict[str, Any],
    *,
    quality_service: Any,
    repair_runner: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    repair_kind = str(params.get("repair_kind") or "")
    if repair_kind not in {"invalid", "missing"}:
        raise ValueError("minute5 quality repair_kind must be invalid or missing")
    trade_date = _trade_date(params)
    limit = int(params.get("limit") or (1000 if repair_kind == "invalid" else 10000))
    progress = params.get("progress")
    inspect = quality_service.invalid_rows if repair_kind == "invalid" else quality_service.missing_symbols
    if callable(progress):
        progress(5, "scanning", "扫描异常 5m 分钟线" if repair_kind == "invalid" else "扫描缺口 5m 分钟线")
    before = inspect(trade_date, limit=limit)
    requested = {format_symbol(symbol).split(".")[0] for symbol in (params.get("symbols") or [])}
    symbols: list[str] = []
    for item in list(before.get("items") or []):
        symbol = format_symbol(str(item.get("symbol") or "")).split(".")[0]
        if symbol and (not requested or symbol in requested) and symbol not in symbols:
            symbols.append(symbol)
    if not symbols:
        return {"repair_kind": repair_kind, "trade_date": trade_date.isoformat(), "symbols": [], "before": before, "sync": None, "after": before}
    delete_result = None
    if repair_kind == "invalid" and str(params.get("mode") or "delete_and_refetch") == "delete_and_refetch":
        if callable(progress):
            progress(20, "deleting", f"删除 {len(symbols)} 只异常标的当日分钟线")
        delete_result = quality_service.delete_symbol_day_rows(trade_date, symbols)
    def report(percent: int, stage: str, message: str, **extra: Any) -> None:
        if callable(progress):
            progress(25 + int(percent * 0.65), stage, message, **extra)
    sync_result = repair_runner(
        start=trade_date, end=trade_date, limit=0, symbols=symbols, include_st=True, progress=report,
    )
    if callable(progress):
        progress(92, "verifying", "复查异常分钟线" if repair_kind == "invalid" else "复查缺口分钟线")
    after = inspect(trade_date, limit=limit)
    return {
        "repair_kind": repair_kind,
        "trade_date": trade_date.isoformat(),
        "mode": params.get("mode") if repair_kind == "invalid" else None,
        "symbols": symbols,
        "before": before,
        "delete": delete_result,
        "sync": sync_result,
        "after": after,
    }


def run_data_health_repair(
    params: dict[str, Any],
    *,
    minute5_runner: Callable[..., dict[str, Any]],
    quote_snapshot_runner: Callable[..., dict[str, Any]],
    data_status_runner: Callable[..., dict[str, Any]],
    daily_repair_runner: Callable[..., dict[str, Any]],
    quality_snapshot_writer: Callable[..., dict[str, Any]],
    quote_rollup_runner: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    progress = params.get("progress")
    if callable(progress):
        progress(5, "planning", "生成数据健康修复计划")
    before_status = data_status_runner()
    plan = build_data_health_repair_plan(before_status)
    requested = set(params.get("action_keys") or [])
    repairs: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    actions = [action for action in plan["actions"] if action.get("auto_repair") and action.get("key") != "quality_snapshot" and (not requested or action["key"] in requested)]
    for index, action in enumerate(actions, start=1):
        key = str(action["key"])
        if callable(progress):
            progress(10 + int((index - 1) / max(1, len(actions)) * 75), key, str(action["title"]))
        trade_date = _optional_trade_date(action.get("trade_date"))
        if key == "minute5_sync" and trade_date is not None:
            repairs.append({"key": key, "result": minute5_runner(trade_date=trade_date, limit=0, symbols=action.get("symbols") or None, include_st=False, progress=progress if callable(progress) else None)})
        elif key == "daily_from_minute5" and trade_date is not None:
            repairs.append({"key": key, "result": daily_repair_runner(trade_date=trade_date)})
        elif key == "quote_snapshot_sync":
            repairs.append({"key": key, "result": quote_snapshot_runner(symbols=None, limit=0, include_st=False, progress=progress if callable(progress) else None)})
        elif key == "quote_rollup_optimize":
            repairs.append({"key": key, "result": quote_rollup_runner()})
        else:
            skipped.append({"key": key, "reason": "缺少可执行的修复参数或修复器"})
    after_status = data_status_runner()
    if actions:
        if callable(progress):
            progress(90, "quality_snapshot", "写入修复后的质量快照")
        repairs.append({"key": "quality_snapshot", "result": quality_snapshot_writer(quality=after_status.get("quality"))})
    return {"before": before_status, "before_plan": plan, "after": after_status, "after_plan": build_data_health_repair_plan(after_status), "repairs": repairs, "skipped": skipped}


def _trade_date(params: dict[str, Any]) -> date:
    value = params.get("trade_date")
    if isinstance(value, date):
        return value
    if value:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    return date.today()


def _optional_trade_date(value: Any) -> date | None:
    if value is None:
        return None
    return value if isinstance(value, date) else datetime.strptime(str(value), "%Y-%m-%d").date()
