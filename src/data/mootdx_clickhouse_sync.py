"""Persist mootdx data into isolated ClickHouse tables."""

from __future__ import annotations

import json
from hashlib import sha256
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
    progress: ProgressCallback | None = None,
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

    if ensure_tables:
        _progress(progress, 5, "ensure_tables", "准备 mootdx 独立表")
        ensure_mootdx_tables(clickhouse)

    ingest_seq = _allocate_ingest_seq(
        clickhouse,
        run_id=run_id,
        task_key=selected_tasks[0] if len(selected_tasks) == 1 else "mootdx_offline_sync",
        started_at=run_started_at,
    )

    try:
        target_symbols = _resolve_symbols(data_source, symbols=symbols, limit=limit, client=clickhouse, include_beijing=include_beijing)
        reconciliation_diagnostics = None
        if daily_reconcile:
            candidate_symbols = target_symbols
            target_symbols = _symbols_missing_daily_kline(clickhouse, candidate_symbols, selected_trade_date)
            reconciliation_diagnostics = {
                "candidate_symbols": len(candidate_symbols),
                "missing_symbols": len(target_symbols),
                "missing_symbols_sample": target_symbols[:20],
            }
        _progress(progress, 15, "resolved_symbols", f"解析 mootdx 股票池 {len(target_symbols)} 只")
    except Exception as exc:
        _mark_ingestion_run_failed(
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
            _progress(progress, 15 + int(index / task_count * 75), task, f"执行 mootdx 离线任务 {task}")
            task_symbols = target_symbols
            if task == "xdxr" and symbols is None:
                task_symbols = _resolve_xdxr_symbols(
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
            )
            for table, rows in rows_by_table.items():
                if not rows:
                    inserted[table] = inserted.get(table, 0)
                    continue
                rows_to_insert = _with_ingest_seq(rows, ingest_seq) if table == "mootdx_stock_kline" else rows
                _insert_rows(clickhouse, table, rows_to_insert)
                inserted[table] = inserted.get(table, 0) + len(rows)
                if table == "mootdx_stock_catalog":
                    clickhouse.execute("optimize table mootdx_stock_catalog final")
                if table == "mootdx_stock_kline" and task == "stock_kline_daily":
                    _optimize_stock_kline_partitions(clickhouse, rows)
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
    _write_run_row(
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
        },
        result=result,
        error=json.dumps(failed, ensure_ascii=False) if failed else "",
    )
    _write_ingestion_run_row(
        clickhouse,
        ingest_seq=ingest_seq,
        run_id=run_id,
        task_key=selected_tasks[0] if len(selected_tasks) == 1 else "mootdx_offline_sync",
        started_at=run_started_at,
        finished_at=_now(),
        status="failed" if failed else "succeeded",
        row_count=sum(inserted.get(table, 0) for table in ("mootdx_stock_kline", "mootdx_xdxr_event_versions")),
        error=json.dumps(failed, ensure_ascii=False) if failed else "",
        version=2,
    )
    _progress(progress, 100, "completed", "mootdx 离线同步完成")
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
    progress: ProgressCallback | None = None,
    recheck_no_data: bool = False,
    daily_mode: str = "incremental",
    daily_offset: int = 800,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, list[tuple]]:
    if task == "stock_catalog":
        rows, catalog_diagnostics, event_rows = _stock_catalog_rows(source, catalog_symbols, client, run_id=run_id)
        if diagnostics is not None:
            diagnostics["stock_catalog"] = catalog_diagnostics
        return {"mootdx_stock_catalog": rows, "mootdx_catalog_change_events": event_rows}
    if task == "quote_snapshot":
        return {"mootdx_quote_snapshots": _quote_snapshot_rows(source, symbols)}
    if task == "stock_kline_daily":
        return {
            "mootdx_stock_kline": _daily_kline_rows(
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
            )
        }
    if task == "stock_kline_intraday":
        return {"mootdx_stock_kline": _intraday_kline_rows(source, symbols, trade_date, frequencies)}
    if task == "index_kline":
        return {"mootdx_index_kline": _index_kline_rows(source, frequencies)}
    if task == "xdxr":
        rows, audit_rows, xdxr_diagnostics = _xdxr_rows(source, symbols, run_id=run_id)
        version_rows, observation_rows = _xdxr_version_rows(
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
    snapshot_at = _now()
    if not symbols:
        return []
    frame = source.fetch_realtime_quotes(symbols)
    rows = []
    for _, row in _safe_frame(frame).iterrows():
        rows.append((
            snapshot_at,
            str(row.get("symbol") or ""),
            _float(row.get("price")),
            _float(row.get("open")),
            _float(row.get("prev_close")),
            _float(row.get("high")),
            _float(row.get("low")),
            int(_float(row.get("volume"))),
            _float(row.get("amount")),
            _float(row.get("change_pct")),
            _nullable_datetime(row.get("timestamp")),
            "mootdx",
            _json(row.to_dict()),
        ))
    return rows


def _xdxr_rows(source: Any, symbols: list[str], *, run_id: str = "") -> tuple[list[tuple], list[tuple], dict[str, Any]]:
    ingested_at = _now()
    rows: list[tuple] = []
    audit_rows: list[tuple] = []
    empty_symbols: list[str] = []
    success_symbols: list[str] = []
    failed_symbols: list[dict[str, str]] = []
    invalid_event_rows = 0
    request_seconds = 0.0
    parse_seconds = 0.0
    consecutive_errors = 0
    circuit_breaker_triggered = False
    for symbol in symbols:
        requested_at = _now()
        request_started = perf_counter()
        try:
            frame = source.fetch_xdxr(symbol)
        except Exception as exc:  # noqa: BLE001 - xdxr diagnostics should keep the batch auditable.
            request_ms = (perf_counter() - request_started) * 1000
            request_seconds += request_ms / 1000
            error = f"{type(exc).__name__}: {str(exc)}"[:240]
            failed_symbols.append({"symbol": symbol, "error": error})
            audit_rows.append((run_id, symbol, requested_at, "error", 0, request_ms, None, error, []))
            consecutive_errors += 1
            if consecutive_errors >= 3:
                circuit_breaker_triggered = True
                break
            continue
        request_ms = (perf_counter() - request_started) * 1000
        request_seconds += request_ms / 1000
        parse_started = perf_counter()
        frame = _safe_frame(frame)
        if frame.empty:
            empty_symbols.append(symbol)
            parse_ms = (perf_counter() - parse_started) * 1000
            parse_seconds += parse_ms / 1000
            audit_rows.append((run_id, symbol, requested_at, "empty", 0, request_ms, parse_ms, "", list(frame.columns)))
            consecutive_errors = 0
            continue
        symbol_event_rows = 0
        for _, row in _safe_frame(frame).iterrows():
            event_date = _ymd_date(row)
            if event_date is None:
                invalid_event_rows += 1
                continue
            rows.append((
                symbol,
                event_date,
                int(_float(row.get("category"))),
                str(row.get("name") or ""),
                _nullable_float(row.get("fenhong")),
                _nullable_float(row.get("peigujia")),
                _nullable_float(row.get("songzhuangu")),
                _nullable_float(row.get("peigu")),
                _nullable_float(row.get("suogu")),
                _nullable_float(row.get("panqianliutong")),
                _nullable_float(row.get("panhouliutong")),
                _nullable_float(row.get("qianzongguben")),
                _nullable_float(row.get("houzongguben")),
                ingested_at,
                _json(row.to_dict()),
            ))
            symbol_event_rows += 1
        parse_ms = (perf_counter() - parse_started) * 1000
        parse_seconds += parse_ms / 1000
        success_symbols.append(symbol)
        audit_rows.append((
            run_id,
            symbol,
            requested_at,
            "success",
            symbol_event_rows,
            request_ms,
            parse_ms,
            "",
            list(frame.columns),
        ))
        consecutive_errors = 0
    diagnostics = {
        "target_symbols": len(symbols),
        "requested_symbols": len(audit_rows),
        "success_symbols": len(success_symbols),
        "event_rows": len(rows),
        "empty_symbols_count": len(empty_symbols),
        "invalid_event_rows": invalid_event_rows,
        "failed_symbols_count": len(failed_symbols),
        "failed_symbols_sample": failed_symbols[:20],
        "request_seconds": round(request_seconds, 6),
        "parse_seconds": round(parse_seconds, 6),
        "circuit_breaker_triggered": circuit_breaker_triggered,
    }
    return rows, audit_rows, diagnostics


def _xdxr_version_rows(
    client: Any | None,
    event_rows: list[tuple],
    audit_rows: list[tuple],
    *,
    ingest_seq: int,
) -> tuple[list[tuple], list[tuple]]:
    """Return changed event versions and one immutable observation per attempted symbol."""
    hashes_by_key = {_xdxr_event_key(row): _xdxr_content_hash(row) for row in event_rows}
    latest_hashes = _latest_xdxr_content_hashes(
        client,
        sorted({str(row[1]) for row in audit_rows}),
    )
    observed_at = _now()
    versions = []
    for row in event_rows:
        event_key = _xdxr_event_key(row)
        content_hash = hashes_by_key[event_key]
        if latest_hashes.get(event_key) == content_hash:
            continue
        versions.append((
            ingest_seq,
            *row[:13],
            content_hash,
            row[14],
            observed_at,
            0,
        ))
    hashes_by_symbol: dict[str, list[str]] = {}
    for (symbol, _, _), content_hash in hashes_by_key.items():
        hashes_by_symbol.setdefault(symbol, []).append(content_hash)
    observations = []
    for _, symbol, _, status, event_count, request_ms, parse_ms, error, _ in audit_rows:
        succeeded = status in {"success", "empty"}
        event_set_hash = _event_set_hash(hashes_by_symbol.get(symbol, [])) if succeeded else ""
        observations.append((
            ingest_seq,
            symbol,
            observed_at,
            "succeeded" if succeeded else "failed",
            event_count,
            event_set_hash,
            request_ms,
            parse_ms,
            error,
        ))
    return versions, observations


def _latest_xdxr_content_hashes(client: Any | None, symbols: list[str]) -> dict[tuple[str, date, int], str]:
    if client is None or not symbols:
        return {}
    escaped_symbols = ", ".join(f"'{symbol.replace("'", "''")}'" for symbol in symbols)
    rows = client.execute(
        "select version.symbol, version.event_date, version.category, "
        "argMax(version.content_hash, version.ingest_seq) "
        "from mootdx_xdxr_event_versions as version "
        "inner join (select ingest_seq from mootdx_ingestion_runs final where status = 'succeeded') as run "
        "on version.ingest_seq = run.ingest_seq "
        f"where version.symbol in ({escaped_symbols}) "
        "group by version.symbol, version.event_date, version.category"
    )
    return {
        (str(row[0]), row[1], int(row[2])): str(row[3])
        for row in rows
    }


def _xdxr_content_hash(row: tuple) -> str:
    business_values = [value.isoformat() if isinstance(value, date) else value for value in row[:13]]
    payload = json.dumps(business_values, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return sha256(payload.encode("utf-8")).hexdigest()


def _xdxr_event_key(row: tuple) -> tuple[str, date, int]:
    return str(row[0]), row[1], int(row[2])


def _event_set_hash(content_hashes: list[str]) -> str:
    payload = json.dumps(sorted(content_hashes), separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def _finance_rows(source: Any, symbols: list[str]) -> list[tuple]:
    captured_at = _now()
    rows = []
    for symbol in symbols:
        frame = source.fetch_finance_frame(symbol)
        for _, row in _safe_frame(frame).iterrows():
            rows.append((
                captured_at,
                symbol,
                _nullable_date(row.get("updated_date")),
                _nullable_date(row.get("ipo_date")),
                str(row.get("industry") or ""),
                _float(row.get("liutongguben")),
                _float(row.get("zongguben")),
                _float(row.get("zongzichan")),
                _float(row.get("jingzichan")),
                _float(row.get("zhuyingshouru")),
                _float(row.get("jinglirun")),
                _float(row.get("meigujingzichan")),
                "mootdx",
                _json(row.to_dict()),
            ))
    return rows


def _minutes_rows(source: Any, symbols: list[str], trade_date: date, source_method: str) -> list[tuple]:
    captured_at = _now()
    rows = []
    for symbol in symbols:
        frame = source.fetch_minutes(symbol, trade_date) if source_method == "minutes" else source.fetch_realtime_minute(symbol)
        for index, row in _safe_frame(frame).reset_index(drop=True).iterrows():
            rows.append((
                captured_at,
                trade_date,
                symbol,
                source_method,
                int(index),
                _float(row.get("price")),
                int(_float(row.get("volume", row.get("vol")))),
                _json(row.to_dict()),
            ))
    return rows


def _transaction_rows(source: Any, symbols: list[str], trade_date: date | None, source_method: str) -> list[tuple]:
    captured_at = _now()
    rows = []
    for symbol in symbols:
        frame = source.fetch_transactions(symbol, trade_date=trade_date, offset=80)
        for index, row in _safe_frame(frame).reset_index(drop=True).iterrows():
            rows.append((
                captured_at,
                trade_date,
                symbol,
                source_method,
                int(index),
                _float(row.get("price")),
                int(_float(row.get("volume", row.get("vol")))),
                _float(row.get("amount")),
                _json(row.to_dict()),
            ))
    return rows


def _f10_catalog_rows(source: Any, symbols: list[str]) -> list[tuple]:
    captured_at = _now()
    rows = []
    for symbol in symbols:
        frame = source.fetch_f10_catalog(symbol)
        for _, row in _safe_frame(frame).iterrows():
            title = str(row.get("title") or row.get("name") or "")
            if title:
                rows.append((captured_at, symbol, title, _json(row.to_dict())))
    return rows


def _f10_detail_rows(source: Any, symbols: list[str]) -> list[tuple]:
    captured_at = _now()
    rows = []
    for symbol in symbols:
        catalog = _safe_frame(source.fetch_f10_catalog(symbol))
        for _, row in catalog.head(3).iterrows():
            title = str(row.get("title") or row.get("name") or "")
            if not title:
                continue
            rows.append((captured_at, symbol, title, source.fetch_f10_detail(symbol, title)))
    return rows


def _affair_file_rows(source: Any) -> list[tuple]:
    captured_at = _now()
    rows = []
    for item in source.fetch_affair_files():
        rows.append((
            captured_at,
            str(item.get("filename") or ""),
            str(item.get("hash") or ""),
            int(_float(item.get("filesize"))),
            _json(item),
        ))
    return rows


# Compatibility re-exports: callers of the historical façade keep the same
# imports while the implementations live in the focused helper modules.
ProgressCallback = _common_helpers.ProgressCallback
_progress = _common_helpers._progress
_market_code = _common_helpers._market_code
_row_datetime = _common_helpers._row_datetime
_ymd_date = _common_helpers._ymd_date
_nullable_datetime = _common_helpers._nullable_datetime
_nullable_date = _common_helpers._nullable_date
_nullable_uint = _common_helpers._nullable_uint
_nullable_float = _common_helpers._nullable_float
_safe_frame = _common_helpers._safe_frame
_float = _common_helpers._float
_json = _common_helpers._json
_now = _common_helpers._now

_resolve_symbols = _catalog_helpers._resolve_symbols
_resolve_xdxr_symbols = _catalog_helpers._resolve_xdxr_symbols
_latest_catalog_symbols = _catalog_helpers._latest_catalog_symbols
_stock_catalog_rows = _catalog_helpers._stock_catalog_rows
_catalog_change_event_rows = _catalog_helpers._catalog_change_event_rows
_catalog_change_event_row = _catalog_helpers._catalog_change_event_row
_catalog_snapshot_json = _catalog_helpers._catalog_snapshot_json
_catalog_audit = _catalog_helpers._catalog_audit
_latest_catalog_by_symbol = _catalog_helpers._latest_catalog_by_symbol
_catalog_row = _catalog_helpers._catalog_row

_symbols_missing_daily_kline = _kline_helpers._symbols_missing_daily_kline
_daily_kline_rows = _kline_helpers._daily_kline_rows
_daily_kline_audit = _kline_helpers._daily_kline_audit
_filter_stock_kline_rows = _kline_helpers._filter_stock_kline_rows
_is_valid_stock_kline_row = _kline_helpers._is_valid_stock_kline_row
_latest_symbol_data_status_records = _kline_helpers._latest_symbol_data_status_records
_should_skip_daily_symbol = _kline_helpers._should_skip_daily_symbol
_status_trade_date = _kline_helpers._status_trade_date
_symbol_data_status_row = _kline_helpers._symbol_data_status_row
_insert_symbol_data_status_rows = _kline_helpers._insert_symbol_data_status_rows
_intraday_kline_rows = _kline_helpers._intraday_kline_rows
_stock_kline_rows_from_frame = _kline_helpers._stock_kline_rows_from_frame
_verify_baostock_daily = _kline_helpers._verify_baostock_daily
verify_mootdx_daily_gaps = _kline_helpers.verify_mootdx_daily_gaps
_tradable_baostock_daily_frame = _kline_helpers._tradable_baostock_daily_frame
_baostock_verdicts = _kline_helpers._baostock_verdicts
_date_range = _kline_helpers._date_range
_daily_gap_verification_row = _kline_helpers._daily_gap_verification_row
_index_kline_rows = _kline_helpers._index_kline_rows

MOOTDX_TABLE_SQL = _clickhouse_helpers.MOOTDX_TABLE_SQL
MOOTDX_XDXR_CURRENT_VIEW_SQL = _clickhouse_helpers.MOOTDX_XDXR_CURRENT_VIEW_SQL
MOOTDX_DAILY_XDXR_EVENTS_VIEW_SQL = _clickhouse_helpers.MOOTDX_DAILY_XDXR_EVENTS_VIEW_SQL
ensure_mootdx_tables = _clickhouse_helpers.ensure_mootdx_tables
_insert_rows = _clickhouse_helpers._insert_rows
_ensure_mootdx_ingest_sequence_columns = _clickhouse_helpers._ensure_mootdx_ingest_sequence_columns
_ensure_mootdx_ingestion_runs_retention = _clickhouse_helpers._ensure_mootdx_ingestion_runs_retention
_with_ingest_seq = _clickhouse_helpers._with_ingest_seq
_allocate_ingest_seq = _clickhouse_helpers._allocate_ingest_seq
_latest_settled_ingest_seq = _clickhouse_helpers._latest_settled_ingest_seq
_write_ingestion_run_row = _clickhouse_helpers._write_ingestion_run_row
_mark_ingestion_run_failed = _clickhouse_helpers._mark_ingestion_run_failed
_ensure_mootdx_xdxr_symbol_runs_columns = _clickhouse_helpers._ensure_mootdx_xdxr_symbol_runs_columns
_first_clickhouse_value = _clickhouse_helpers._first_clickhouse_value
_ensure_mootdx_catalog_lifecycle_columns = _clickhouse_helpers._ensure_mootdx_catalog_lifecycle_columns
_optimize_stock_kline_partitions = _clickhouse_helpers._optimize_stock_kline_partitions
_write_run_row = _clickhouse_helpers._write_run_row
