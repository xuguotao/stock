"""Persist mootdx data into isolated ClickHouse tables."""

from __future__ import annotations

import json
from datetime import date, datetime
from time import perf_counter
from typing import Any
from uuid import uuid4

import pandas as pd

from src.data.clickhouse_source import ClickHouseStockDataSource
from src.data.mootdx_source import MootdxSource
from src.data.mootdx_sync import catalog as _catalog_helpers
from src.data.mootdx_sync import clickhouse as _clickhouse_helpers
from src.data.mootdx_sync import common as _common_helpers
from src.data.mootdx_sync import kline as _kline_helpers
from src.data.mootdx_sync import xdxr as _xdxr_helpers


DEFAULT_TASKS = [
    "stock_catalog",
    "quote_snapshot",
    "stock_kline_daily",
    "stock_kline_intraday",
    "index_kline",
    "xdxr",
    "finance_snapshot",
]
DEFAULT_INDEX_SYMBOLS = ["000001.SH", "399001.SZ", "399006.SZ"]

__all__ = [
    "DEFAULT_TASKS",
    "DEFAULT_INDEX_SYMBOLS",
    "sync_mootdx_offline_data",
    "_run_task",
    "_quote_snapshot_rows",
    "_finance_rows",
    "_minutes_rows",
    "_transaction_rows",
    "_f10_catalog_rows",
    "_f10_detail_rows",
    "_affair_file_rows",
]


def sync_mootdx_offline_data(
    *,
    client: Any | None = None,
    source: Any | None = None,
    baostock_source: Any | None = None,
    symbols: list[str] | None = None,
    trade_date: date | None = None,
    frequencies: list[str] | None = None,
    tasks: list[str] | None = None,
    include_beijing: bool = False,
    limit: int = 0,
    ensure_tables: bool = True,
    recheck_no_data: bool = False,
    daily_mode: str = "incremental",
    daily_offset: int = 800,
    start_date: date | None = None,
    end_date: date | None = None,
    daily_reconcile: bool = False,
    progress: _common_helpers.ProgressCallback | None = None,
) -> dict[str, Any]:
    started = perf_counter()
    run_started_at = datetime.now().replace(microsecond=0)
    run_id = uuid4().hex
    clickhouse = client or ClickHouseStockDataSource()._client_instance()
    data_source = source or MootdxSource(include_beijing=include_beijing)
    selected_tasks = tasks or list(DEFAULT_TASKS)
    selected_frequencies = frequencies or ["5m"]
    selected_trade_date = trade_date or date.today()
    inserted: dict[str, int] = {}
    failed: dict[str, str] = {}
    diagnostics: dict[str, Any] = {}
    server_selection: dict[str, Any] | None = None

    if ensure_tables:
        _common_helpers._progress(progress, 5, "ensure_tables", "准备 mootdx 独立表")
        _clickhouse_helpers.ensure_mootdx_tables(clickhouse)

    ingest_seq = _clickhouse_helpers._allocate_ingest_seq(
        clickhouse,
        run_id=run_id,
        task_key=selected_tasks[0] if len(selected_tasks) == 1 else "mootdx_offline_sync",
        started_at=run_started_at,
    )

    if "stock_kline_daily" in selected_tasks and callable(getattr(data_source, "select_daily_server", None)):
        try:
            server_selection = data_source.select_daily_server()
            diagnostics.setdefault("stock_kline_daily", {})["server_selection"] = server_selection
        except Exception as exc:  # noqa: BLE001 - no catalog or symbol requests may follow a failed endpoint probe.
            server_selection = getattr(data_source, "daily_server_diagnostics", {})
            diagnostics.setdefault("stock_kline_daily", {})["server_selection"] = server_selection
            failed["stock_kline_daily"] = f"{type(exc).__name__}: {str(exc)[:240]}"
            result = {
                "run_id": run_id, "ingest_seq": ingest_seq, "trade_date": selected_trade_date.isoformat(),
                "tasks": selected_tasks, "symbols": [], "inserted": inserted, "failed": failed,
                "diagnostics": diagnostics, "duration_seconds": round(perf_counter() - started, 3),
            }
            _clickhouse_helpers._write_run_row(
                clickhouse, run_id=run_id, task_key="stock_kline_daily", started_at=run_started_at,
                status="failed", params={"tasks": selected_tasks, "trade_date": selected_trade_date.isoformat(), "server_selection": server_selection},
                result=result, error=json.dumps(failed, ensure_ascii=False),
            )
            _clickhouse_helpers._write_ingestion_run_row(
                clickhouse, ingest_seq=ingest_seq, run_id=run_id, task_key="stock_kline_daily", started_at=run_started_at,
                finished_at=_common_helpers._now(), status="failed", row_count=0,
                error=json.dumps(failed, ensure_ascii=False), version=2,
            )
            return result

    try:
        target_symbols = _catalog_helpers._resolve_symbols(data_source, symbols=symbols, limit=limit, client=clickhouse, include_beijing=include_beijing)
        reconciliation_diagnostics = None
        if daily_reconcile:
            candidate_symbols = target_symbols
            target_symbols = _kline_helpers._symbols_missing_daily_kline(clickhouse, candidate_symbols, selected_trade_date)
            reconciliation_diagnostics = {
                "candidate_symbols": len(candidate_symbols),
                "missing_symbols": len(target_symbols),
                "missing_symbols_sample": target_symbols[:20],
            }
        _common_helpers._progress(progress, 15, "resolved_symbols", f"解析 mootdx 股票池 {len(target_symbols)} 只")
    except Exception as exc:
        _clickhouse_helpers._mark_ingestion_run_failed(
            clickhouse,
            ingest_seq=ingest_seq,
            run_id=run_id,
            task_key=selected_tasks[0] if len(selected_tasks) == 1 else "mootdx_offline_sync",
            started_at=run_started_at,
            exc=exc,
        )
        raise

    task_count = max(1, len(selected_tasks))
    for index, task in enumerate(selected_tasks, start=1):
        try:
            _common_helpers._progress(progress, 15 + int(index / task_count * 75), task, f"执行 mootdx 离线任务 {task}")
            task_symbols = target_symbols
            if task == "xdxr" and symbols is None:
                task_symbols = _catalog_helpers._resolve_xdxr_symbols(
                    data_source,
                    limit=limit,
                    client=clickhouse,
                    include_beijing=include_beijing,
                )
            rows_by_table = _run_task(
                task=task,
                source=data_source,
                baostock_source=baostock_source,
                symbols=task_symbols,
                catalog_symbols=symbols,
                run_id=run_id,
                trade_date=selected_trade_date,
                frequencies=selected_frequencies,
                client=clickhouse,
                ingest_seq=ingest_seq,
                diagnostics=diagnostics,
                progress=progress,
                recheck_no_data=recheck_no_data,
                daily_mode=daily_mode,
                daily_offset=daily_offset,
                start_date=start_date,
                end_date=end_date,
                reconciliation=daily_reconcile,
            )
            for table, rows in rows_by_table.items():
                if not rows:
                    inserted[table] = inserted.get(table, 0)
                    continue
                rows_to_insert = _clickhouse_helpers._with_ingest_seq(rows, ingest_seq) if table == "mootdx_stock_kline" else rows
                write_started_at = perf_counter()
                _clickhouse_helpers._insert_rows(clickhouse, table, rows_to_insert)
                if table == "mootdx_stock_kline" and task == "stock_kline_daily":
                    diagnostics.setdefault("stock_kline_daily", {}).setdefault("timings", {})["insert_seconds"] = round(perf_counter() - write_started_at, 3)
                inserted[table] = inserted.get(table, 0) + len(rows)
                if table == "mootdx_stock_catalog":
                    clickhouse.execute("optimize table mootdx_stock_catalog final")
                if table == "mootdx_stock_kline" and task == "stock_kline_daily":
                    optimize_started_at = perf_counter()
                    _clickhouse_helpers._optimize_stock_kline_partitions(clickhouse, rows)
                    diagnostics.setdefault("stock_kline_daily", {}).setdefault("timings", {})["optimize_seconds"] = round(perf_counter() - optimize_started_at, 3)
            if task == "xdxr" and diagnostics.get("xdxr", {}).get("circuit_breaker_triggered"):
                failed[task] = "RuntimeError: XDXR circuit breaker triggered after 3 consecutive symbol errors"
            if task == "stock_kline_daily" and reconciliation_diagnostics is not None:
                diagnostics.setdefault("stock_kline_daily", {})["reconciliation"] = reconciliation_diagnostics
        except Exception as exc:  # noqa: BLE001 - offline sync records per-task failures.
            failed[task] = f"{type(exc).__name__}: {str(exc)[:240]}"

    result = {
        "run_id": run_id,
        "ingest_seq": ingest_seq,
        "trade_date": selected_trade_date.isoformat(),
        "tasks": selected_tasks,
        "symbols": target_symbols,
        "inserted": inserted,
        "failed": failed,
        "diagnostics": diagnostics,
        "duration_seconds": round(perf_counter() - started, 3),
    }
    _clickhouse_helpers._write_run_row(
        clickhouse,
        run_id=run_id,
        task_key=selected_tasks[0] if len(selected_tasks) == 1 else "mootdx_offline_sync",
        started_at=run_started_at,
        status="failed" if failed else "success",
        params={
            "symbols": symbols,
            "trade_date": selected_trade_date.isoformat(),
            "frequencies": selected_frequencies,
            "tasks": selected_tasks,
            "limit": limit,
            "include_beijing": include_beijing,
            "recheck_no_data": recheck_no_data,
            "daily_mode": daily_mode,
            "daily_offset": daily_offset,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "daily_reconcile": daily_reconcile,
            "server_selection": server_selection,
        },
        result=result,
        error=json.dumps(failed, ensure_ascii=False) if failed else "",
    )
    _clickhouse_helpers._write_ingestion_run_row(
        clickhouse,
        ingest_seq=ingest_seq,
        run_id=run_id,
        task_key=selected_tasks[0] if len(selected_tasks) == 1 else "mootdx_offline_sync",
        started_at=run_started_at,
        finished_at=_common_helpers._now(),
        status="failed" if failed else "succeeded",
        row_count=sum(inserted.get(table, 0) for table in ("mootdx_stock_kline", "mootdx_xdxr_event_versions")),
        error=json.dumps(failed, ensure_ascii=False) if failed else "",
        version=2,
    )
    _common_helpers._progress(progress, 100, "completed", "mootdx 离线同步完成")
    return result


def _run_task(
    *,
    task: str,
    source: Any,
    baostock_source: Any | None = None,
    symbols: list[str],
    catalog_symbols: list[str] | None = None,
    run_id: str = "",
    trade_date: date,
    frequencies: list[str],
    client: Any = None,
    ingest_seq: int = 0,
    diagnostics: dict[str, Any] | None = None,
    progress: _common_helpers.ProgressCallback | None = None,
    recheck_no_data: bool = False,
    daily_mode: str = "incremental",
    daily_offset: int = 800,
    start_date: date | None = None,
    end_date: date | None = None,
    reconciliation: bool = False,
) -> dict[str, list[tuple]]:
    if task == "stock_catalog":
        rows, catalog_diagnostics, event_rows = _catalog_helpers._stock_catalog_rows(source, catalog_symbols, client, run_id=run_id)
        if diagnostics is not None:
            diagnostics["stock_catalog"] = catalog_diagnostics
        return {"mootdx_stock_catalog": rows, "mootdx_catalog_change_events": event_rows}
    if task == "quote_snapshot":
        return {"mootdx_quote_snapshots": _quote_snapshot_rows(source, symbols)}
    if task == "stock_kline_daily":
        return {
            "mootdx_stock_kline": _kline_helpers._daily_kline_rows(
                source,
                symbols,
                trade_date,
                baostock_source=baostock_source,
                run_id=run_id,
                client=client,
                diagnostics=diagnostics,
                progress=progress,
                recheck_no_data=recheck_no_data,
                mode=daily_mode,
                backfill_offset=daily_offset,
                start_date=start_date,
                end_date=end_date,
                reconciliation=reconciliation,
            )
        }
    if task == "stock_kline_intraday":
        return {"mootdx_stock_kline": _kline_helpers._intraday_kline_rows(source, symbols, trade_date, frequencies)}
    if task == "index_kline":
        return {"mootdx_index_kline": _kline_helpers._index_kline_rows(source, frequencies)}
    if task == "xdxr":
        rows, audit_rows, xdxr_diagnostics = _xdxr_helpers._xdxr_rows(source, symbols, run_id=run_id)
        version_rows, observation_rows = _xdxr_helpers._xdxr_version_rows(
            client,
            rows,
            audit_rows,
            ingest_seq=ingest_seq,
        )
        if diagnostics is not None:
            diagnostics["xdxr"] = xdxr_diagnostics
        return {
            "mootdx_xdxr_event_versions": version_rows,
            "mootdx_xdxr_symbol_observations": observation_rows,
            "mootdx_xdxr_symbol_runs": audit_rows,
        }
    if task == "finance_snapshot":
        return {"mootdx_finance_snapshot": _finance_rows(source, symbols)}
    if task == "minutes_probe":
        return {"mootdx_minutes": _minutes_rows(source, symbols, trade_date, "minutes")}
    if task == "realtime_minute_probe":
        return {"mootdx_minutes": _minutes_rows(source, symbols, trade_date, "realtime_minute")}
    if task == "transaction_probe":
        return {"mootdx_transactions": _transaction_rows(source, symbols, None, "transaction")}
    if task == "historical_transaction_probe":
        return {"mootdx_transactions": _transaction_rows(source, symbols, trade_date, "transactions")}
    if task == "f10_catalog_probe":
        return {"mootdx_f10_catalog": _f10_catalog_rows(source, symbols)}
    if task == "f10_detail_probe":
        return {"mootdx_f10_detail": _f10_detail_rows(source, symbols)}
    if task == "affair_file_list_probe":
        return {"mootdx_affair_files": _affair_file_rows(source)}
    raise ValueError(f"unknown mootdx offline task: {task}")


def _quote_snapshot_rows(source: Any, symbols: list[str]) -> list[tuple]:
    snapshot_at = _common_helpers._now()
    if not symbols:
        return []
    frame = source.fetch_realtime_quotes(symbols)
    rows = []
    for _, row in _common_helpers._safe_frame(frame).iterrows():
        rows.append((
            snapshot_at,
            str(row.get("symbol") or ""),
            _common_helpers._float(row.get("price")),
            _common_helpers._float(row.get("open")),
            _common_helpers._float(row.get("prev_close")),
            _common_helpers._float(row.get("high")),
            _common_helpers._float(row.get("low")),
            int(_common_helpers._float(row.get("volume"))),
            _common_helpers._float(row.get("amount")),
            _common_helpers._float(row.get("change_pct")),
            _common_helpers._nullable_datetime(row.get("timestamp")),
            "mootdx",
            _common_helpers._json(row.to_dict()),
        ))
    return rows

def _finance_rows(source: Any, symbols: list[str]) -> list[tuple]:
    captured_at = _common_helpers._now()
    rows = []
    for symbol in symbols:
        frame = source.fetch_finance_frame(symbol)
        for _, row in _common_helpers._safe_frame(frame).iterrows():
            rows.append((
                captured_at,
                symbol,
                _common_helpers._nullable_date(row.get("updated_date")),
                _common_helpers._nullable_date(row.get("ipo_date")),
                str(row.get("industry") or ""),
                _common_helpers._float(row.get("liutongguben")),
                _common_helpers._float(row.get("zongguben")),
                _common_helpers._float(row.get("zongzichan")),
                _common_helpers._float(row.get("jingzichan")),
                _common_helpers._float(row.get("zhuyingshouru")),
                _common_helpers._float(row.get("jinglirun")),
                _common_helpers._float(row.get("meigujingzichan")),
                "mootdx",
                _common_helpers._json(row.to_dict()),
            ))
    return rows


def _minutes_rows(source: Any, symbols: list[str], trade_date: date, source_method: str) -> list[tuple]:
    captured_at = _common_helpers._now()
    rows = []
    for symbol in symbols:
        frame = source.fetch_minutes(symbol, trade_date) if source_method == "minutes" else source.fetch_realtime_minute(symbol)
        for index, row in _common_helpers._safe_frame(frame).reset_index(drop=True).iterrows():
            rows.append((
                captured_at,
                trade_date,
                symbol,
                source_method,
                int(index),
                _common_helpers._float(row.get("price")),
                int(_common_helpers._float(row.get("volume", row.get("vol")))),
                _common_helpers._json(row.to_dict()),
            ))
    return rows


def _transaction_rows(source: Any, symbols: list[str], trade_date: date | None, source_method: str) -> list[tuple]:
    captured_at = _common_helpers._now()
    rows = []
    for symbol in symbols:
        frame = source.fetch_transactions(symbol, trade_date=trade_date, offset=80)
        for index, row in _common_helpers._safe_frame(frame).reset_index(drop=True).iterrows():
            rows.append((
                captured_at,
                trade_date,
                symbol,
                source_method,
                int(index),
                _common_helpers._float(row.get("price")),
                int(_common_helpers._float(row.get("volume", row.get("vol")))),
                _common_helpers._float(row.get("amount")),
                _common_helpers._json(row.to_dict()),
            ))
    return rows


def _f10_catalog_rows(source: Any, symbols: list[str]) -> list[tuple]:
    captured_at = _common_helpers._now()
    rows = []
    for symbol in symbols:
        frame = source.fetch_f10_catalog(symbol)
        for _, row in _common_helpers._safe_frame(frame).iterrows():
            title = str(row.get("title") or row.get("name") or "")
            if title:
                rows.append((captured_at, symbol, title, _common_helpers._json(row.to_dict())))
    return rows


def _f10_detail_rows(source: Any, symbols: list[str]) -> list[tuple]:
    captured_at = _common_helpers._now()
    rows = []
    for symbol in symbols:
        catalog = _common_helpers._safe_frame(source.fetch_f10_catalog(symbol))
        for _, row in catalog.head(3).iterrows():
            title = str(row.get("title") or row.get("name") or "")
            if not title:
                continue
            rows.append((captured_at, symbol, title, source.fetch_f10_detail(symbol, title)))
    return rows


def _affair_file_rows(source: Any) -> list[tuple]:
    captured_at = _common_helpers._now()
    rows = []
    for item in source.fetch_affair_files():
        rows.append((
            captured_at,
            str(item.get("filename") or ""),
            str(item.get("hash") or ""),
            int(_common_helpers._float(item.get("filesize"))),
            _common_helpers._json(item),
        ))
    return rows
