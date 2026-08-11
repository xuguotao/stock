"""Mootdx stock and index K-line synchronization helpers."""

from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from time import perf_counter
from typing import Any
from uuid import uuid4

import pandas as pd

from src.data.clickhouse_source import ClickHouseStockDataSource
from src.data.mootdx_sync import clickhouse as _clickhouse_helpers
from src.data.mootdx_sync import common as _common_helpers


DEFAULT_INDEX_SYMBOLS = ["000001.SH", "399001.SZ", "399006.SZ"]
ProgressCallback = _common_helpers.ProgressCallback
_progress = _common_helpers._progress
_row_datetime = _common_helpers._row_datetime
_nullable_uint = _common_helpers._nullable_uint
_safe_frame = _common_helpers._safe_frame
_float = _common_helpers._float
_json = _common_helpers._json
_now = _common_helpers._now
ensure_mootdx_tables = _clickhouse_helpers.ensure_mootdx_tables


def _symbols_missing_daily_kline(client: Any, symbols: list[str], trade_date: date) -> list[str]:
    if not symbols:
        return []
    rows = client.execute(
        "select distinct symbol from mootdx_stock_kline final "
        "where trade_date = %(trade_date)s and frequency = 'daily' and symbol in %(symbols)s",
        {"trade_date": trade_date, "symbols": tuple(symbols)},
    )
    loaded_symbols = {str(row[0]) for row in rows}
    return [symbol for symbol in symbols if symbol not in loaded_symbols]


def _daily_kline_rows(
    source: Any,
    symbols: list[str],
    trade_date: date,
    *,
    baostock_source: Any | None = None,
    run_id: str = "",
    client: Any | None = None,
    diagnostics: dict[str, Any] | None = None,
    progress: ProgressCallback | None = None,
    offsets: tuple[int, ...] = (5, 20, 800),
    recheck_no_data: bool = False,
    mode: str = "incremental",
    backfill_offset: int = 800,
    start_date: date | None = None,
    end_date: date | None = None,
    reconciliation: bool = False,
) -> list[tuple]:
    if mode not in {"incremental", "backfill"}:
        raise ValueError(f"unknown daily kline mode: {mode}")
    rows = []
    dropped_rows = 0
    empty_symbols: list[str] = []
    confirmed_no_data_symbols: list[str] = []
    failed_symbols: list[dict[str, Any]] = []
    no_data_status_rows: list[tuple] = []
    active_status_rows: list[tuple] = []
    temporary_failed_status_rows: list[tuple] = []
    verification_rows: list[tuple] = []
    baostock_counts = {"available": 0, "no_data": 0, "error": 0}
    retry_success_count = 0
    effective_offsets = (backfill_offset,) if mode == "backfill" else offsets
    timings = {
        "fetch_seconds": 0.0,
        "fetch_calls": 0,
        "normalize_seconds": 0.0,
        "progress_seconds": 0.0,
        "progress_calls": 0,
    }

    def report_progress(percent: int, stage: str, message: str, **extra: Any) -> None:
        started_at = perf_counter()
        _progress(progress, percent, stage, message, **extra)
        timings["progress_seconds"] += perf_counter() - started_at
        timings["progress_calls"] += 1

    status_by_symbol = _latest_symbol_data_status_records(client, data_kind="stock_kline_daily")
    skipped_no_data_symbols = [] if recheck_no_data else [
        symbol
        for symbol in symbols
        if _should_skip_daily_symbol(status_by_symbol.get(symbol), trade_date=trade_date)
    ]
    active_symbols = [symbol for symbol in symbols if symbol not in set(skipped_no_data_symbols)]
    for symbol_index, symbol in enumerate(active_symbols, start=1):
        report_progress(20 + int((symbol_index - 1) / max(1, len(active_symbols)) * 70), "stock_kline_daily", f"同步日线 {symbol}", processed=symbol_index - 1, total=len(active_symbols))
        attempts = []
        symbol_rows: list[tuple] = []
        symbol_dropped = 0
        fetch_start = start_date or trade_date
        fetch_end = end_date or trade_date
        for attempt_index, offset in enumerate(effective_offsets):
            try:
                fetch_started_at = perf_counter()
                frame = source.fetch_bars(symbol, fetch_start, fetch_end, "daily", offset=offset)
                timings["fetch_seconds"] += perf_counter() - fetch_started_at
                timings["fetch_calls"] += 1
            except Exception as exc:  # noqa: BLE001 - symbol-level failures should not fail the whole daily task.
                timings["fetch_seconds"] += perf_counter() - fetch_started_at
                timings["fetch_calls"] += 1
                attempts.append({
                    "offset": offset,
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "message": str(exc)[:160],
                })
                continue
            normalize_started_at = perf_counter()
            candidate_rows = _stock_kline_rows_from_frame(frame, frequency="daily")
            valid_rows, invalid_count = _filter_stock_kline_rows(
                candidate_rows,
                trade_date=trade_date if mode == "incremental" else None,
                start_date=start_date if mode == "backfill" else None,
                end_date=end_date if mode == "backfill" else None,
            )
            timings["normalize_seconds"] += perf_counter() - normalize_started_at
            symbol_dropped += invalid_count
            if valid_rows:
                attempts.append({"offset": offset, "status": "success", "rows": len(valid_rows), "dropped_rows": invalid_count})
                symbol_rows = valid_rows
                if attempt_index > 0:
                    retry_success_count += 1
                break
            if invalid_count:
                attempts.append({"offset": offset, "status": "invalid", "rows": len(candidate_rows), "dropped_rows": invalid_count})
                break
            attempts.append({"offset": offset, "status": "empty", "rows": 0})
        dropped_rows += symbol_dropped
        if symbol_rows:
            rows.extend(symbol_rows)
            active_status_rows.append(_symbol_data_status_row(
                symbol=symbol,
                data_kind="stock_kline_daily",
                status="active",
                reason="daily_bar_loaded",
                consecutive_failures=0,
                last_success_at=_now(),
                previous=status_by_symbol.get(symbol),
                details={"trade_date": trade_date.isoformat(), "rows": len(symbol_rows), "attempts": attempts},
            ))
            continue
        if any(attempt["status"] == "error" for attempt in attempts):
            failed_symbols.append({"symbol": symbol, "attempts": attempts, "final_status": "failed"})
            temporary_failed_status_rows.append(_symbol_data_status_row(
                symbol=symbol,
                data_kind="stock_kline_daily",
                status="temporary_failed",
                reason="fetch_error",
                previous=status_by_symbol.get(symbol),
                details={"trade_date": trade_date.isoformat(), "attempts": attempts},
            ))
            continue
        if symbol_dropped:
            empty_symbols.append(symbol)
            continue
        empty_symbols.append(symbol)
    status_rows = [*active_status_rows, *temporary_failed_status_rows, *no_data_status_rows]
    if status_rows and client is not None:
        _insert_symbol_data_status_rows(client, status_rows)
    if verification_rows and client is not None:
        client.execute("insert into mootdx_daily_gap_verifications values", verification_rows)
    report_progress(90, "stock_kline_daily", "日线同步完成", processed=len(active_symbols), total=len(active_symbols))
    if diagnostics is not None:
        requested_count = len(active_symbols)
        loaded_symbol_count = len({row[3] for row in rows})
        known_no_data_count = len(skipped_no_data_symbols) + len(confirmed_no_data_symbols)
        logical_covered_count = loaded_symbol_count + known_no_data_count
        daily_diagnostics = {
            "mode": mode,
            "reconciliation_mode": reconciliation,
            "target_symbols": len(symbols),
            "requested_symbols": requested_count,
            "inserted_rows": len(rows),
            "empty_symbols_count": len(empty_symbols),
            "failed_symbols_count": len(failed_symbols),
            "skipped_no_data_symbols_count": len(skipped_no_data_symbols),
            "new_no_data_symbols_count": len(no_data_status_rows),
            "known_no_data_symbols_count": known_no_data_count,
            "active_status_updates_count": len(active_status_rows),
            "temporary_failed_status_updates_count": len(temporary_failed_status_rows),
            "retry_success_count": retry_success_count,
            "dropped_rows": dropped_rows,
            # Known no-data symbols are resolved exclusions, not failed requests.
            "coverage_rate": round(logical_covered_count / len(symbols), 4) if symbols else 1.0,
            "catalog_coverage_rate": round(loaded_symbol_count / len(symbols), 4) if symbols else 1.0,
            "daily_offsets": list(effective_offsets),
            "daily_offset": backfill_offset if mode == "backfill" else None,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "skipped_no_data_symbols_sample": skipped_no_data_symbols[:20],
            "empty_symbols_sample": empty_symbols[:20],
            "failed_symbols_sample": failed_symbols[:20],
            "baostock": baostock_counts,
            "timings": {
                "fetch_seconds": round(timings["fetch_seconds"], 3),
                "fetch_calls": timings["fetch_calls"],
                "normalize_seconds": round(timings["normalize_seconds"], 3),
                "progress_seconds": round(timings["progress_seconds"], 3),
                "progress_calls": timings["progress_calls"],
                "insert_seconds": 0.0,
                "optimize_seconds": 0.0,
            },
        }
        daily_diagnostics["audit"] = _daily_kline_audit(daily_diagnostics)
        diagnostics.setdefault("stock_kline_daily", {}).update(daily_diagnostics)
    return rows


def _daily_kline_audit(diagnostics: dict[str, Any]) -> dict[str, Any]:
    if diagnostics["target_symbols"] == 0:
        return {"status": "healthy", "reasons": []}
    reasons = []
    if diagnostics.get("reconciliation_mode"):
        if diagnostics["failed_symbols_count"]:
            return {"status": "failed", "reasons": ["symbol_fetch_failed"]}
        if diagnostics["dropped_rows"]:
            return {"status": "failed", "reasons": ["invalid_rows_dropped"]}
        return {"status": "healthy", "reasons": []}
    if diagnostics["coverage_rate"] < 0.995:
        reasons.append("coverage_below_target")
    if diagnostics["failed_symbols_count"]:
        reasons.append("symbol_fetch_failed")
    if diagnostics["dropped_rows"]:
        reasons.append("invalid_rows_dropped")
    if diagnostics["coverage_rate"] < 0.98:
        return {"status": "failed", "reasons": reasons}
    if reasons:
        return {"status": "degraded", "reasons": reasons}
    return {"status": "healthy", "reasons": []}


def _filter_stock_kline_rows(
    rows: list[tuple],
    *,
    trade_date: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> tuple[list[tuple], int]:
    valid = []
    dropped = 0
    for row in rows:
        if _is_valid_stock_kline_row(row, trade_date=trade_date, start_date=start_date, end_date=end_date):
            valid.append(row)
        else:
            dropped += 1
    return valid, dropped


def _is_valid_stock_kline_row(
    row: tuple,
    *,
    trade_date: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> bool:
    if len(row) < 10:
        return False
    row_trade_date = row[1]
    symbol = str(row[3] or "")
    open_price = float(row[4])
    high_price = float(row[5])
    low_price = float(row[6])
    close_price = float(row[7])
    volume = int(row[8])
    amount = float(row[9])
    if trade_date is not None and row_trade_date != trade_date:
        return False
    if start_date is not None and row_trade_date < start_date:
        return False
    if end_date is not None and row_trade_date > end_date:
        return False
    if not symbol:
        return False
    if min(open_price, high_price, low_price, close_price) <= 0:
        return False
    if high_price < max(open_price, low_price, close_price):
        return False
    if low_price > min(open_price, high_price, close_price):
        return False
    return volume >= 0 and amount >= 0


def _latest_symbol_data_status_records(client: Any | None, *, data_kind: str) -> dict[str, dict[str, Any]]:
    if client is None:
        return {}
    try:
        rows = client.execute(
            "select symbol, argMax(status, last_checked_at), argMax(first_seen_at, last_checked_at), "
            "argMax(last_checked_at, last_checked_at), argMax(consecutive_failures, last_checked_at), "
            "argMax(last_success_at, last_checked_at), argMax(raw_json, last_checked_at) "
            "from mootdx_symbol_data_status "
            "where data_kind = %(data_kind)s group by symbol",
            {"data_kind": data_kind},
        )
    except Exception:  # noqa: BLE001 - missing status table should not block first sync.
        return {}
    return {
        str(row[0]): {
            "status": str(row[1]),
            "first_seen_at": row[2] if len(row) > 2 else None,
            "last_checked_at": row[3] if len(row) > 3 else None,
            "consecutive_failures": int(row[4]) if len(row) > 4 else 0,
            "last_success_at": row[5] if len(row) > 5 else None,
            "no_data_trade_date": _status_trade_date(row[6]) if len(row) > 6 else None,
        }
        for row in rows
    }


def _should_skip_daily_symbol(record: dict[str, Any] | None, *, trade_date: date) -> bool:
    if record is None:
        return False
    status = record.get("status")
    if status == "disabled":
        return True
    if status != "no_data":
        return False
    no_data_trade_date = record.get("no_data_trade_date")
    if isinstance(no_data_trade_date, date):
        return no_data_trade_date == trade_date
    checked_at = record.get("last_checked_at")
    if not isinstance(checked_at, datetime):
        return True
    return checked_at.date() > trade_date - timedelta(days=30)


def _status_trade_date(raw_json: Any) -> date | None:
    try:
        value = json.loads(str(raw_json or "{}")).get("trade_date")
        return date.fromisoformat(str(value)) if value else None
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def _symbol_data_status_row(
    *,
    symbol: str,
    data_kind: str,
    status: str,
    reason: str,
    details: dict[str, Any],
    consecutive_failures: int | None = None,
    last_success_at: datetime | None = None,
    previous: dict[str, Any] | None = None,
) -> tuple:
    checked_at = _now()
    first_seen_at = (previous or {}).get("first_seen_at") or checked_at
    if consecutive_failures is None:
        consecutive_failures = int((previous or {}).get("consecutive_failures") or 0) + 1 if status == "temporary_failed" else 0
    return (
        symbol,
        data_kind,
        status,
        reason,
        first_seen_at,
        checked_at,
        consecutive_failures,
        last_success_at,
        "mootdx",
        _json(details),
    )


def _insert_symbol_data_status_rows(client: Any, rows: list[tuple]) -> None:
    client.execute("insert into mootdx_symbol_data_status values", rows)


def _intraday_kline_rows(source: Any, symbols: list[str], trade_date: date, frequencies: list[str]) -> list[tuple]:
    rows = []
    intraday_frequencies = [frequency for frequency in frequencies if frequency not in {"daily", "day"}]
    for symbol in symbols:
        for frequency in intraday_frequencies:
            frame = source.fetch_intraday_bars(symbol, trade_date, frequency)
            rows.extend(_stock_kline_rows_from_frame(frame, frequency=frequency))
    return rows


def _stock_kline_rows_from_frame(frame: pd.DataFrame, *, frequency: str, source: str = "mootdx") -> list[tuple]:
    ingested_at = _now()
    rows = []
    for _, row in _safe_frame(frame).iterrows():
        dt = _row_datetime(row)
        if dt is None:
            continue
        rows.append((
            dt,
            dt.date(),
            frequency,
            str(row.get("symbol") or ""),
            _float(row.get("open")),
            _float(row.get("high")),
            _float(row.get("low")),
            _float(row.get("close")),
            int(_float(row.get("volume"))),
            _float(row.get("amount")),
            source,
            ingested_at,
            _json(row.to_dict()),
        ))
    return rows


def _verify_baostock_daily(
    source: Any | None,
    *,
    symbol: str,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    try:
        if source is None:
            from src.data.baostock_source import BaostockSource

            source = BaostockSource()
        return {"frame": source.fetch_daily_bars(symbol, start_date, end_date), "error": ""}
    except Exception as exc:  # noqa: BLE001 - evidence must preserve external-source failures.
        return {"frame": pd.DataFrame(), "error": f"{type(exc).__name__}: {str(exc)[:240]}"}


def verify_mootdx_daily_gaps(
    *,
    items: list[Any],
    client: Any | None = None,
    baostock_source: Any | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    clickhouse = client or ClickHouseStockDataSource()._client_instance()
    ensure_mootdx_tables(clickhouse)
    run_id = uuid4().hex
    counts = {"available": 0, "no_data": 0, "error": 0}
    rows = []
    source = baostock_source
    if source is None:
        from src.data.baostock_source import BaostockSource

        source = BaostockSource()
    session_context = source.daily_session() if callable(getattr(source, "daily_session", None)) else nullcontext(source)
    with session_context as session:
        for index, item in enumerate(items, start=1):
            symbol = str(item.symbol)
            start_date, end_date = item.start_date, item.end_date
            trade_dates = getattr(item, "trade_dates", None) or _date_range(start_date, end_date)
            verification = _verify_baostock_daily(session, symbol=symbol, start_date=start_date, end_date=end_date)
            bars = _stock_kline_rows_from_frame(_tradable_baostock_daily_frame(verification["frame"]), frequency="daily", source="baostock")
            verdicts = _baostock_verdicts(symbol=symbol, trade_dates=trade_dates, verified_rows=bars, error=verification["error"])
            for trade_date, verdict in verdicts.items():
                counts[verdict] += 1
                rows.append(_daily_gap_verification_row(run_id=run_id, symbol=symbol, trade_date=trade_date, verdict=verdict, details={"error": verification["error"], "trigger": "manual_quality_verify"}))
            _progress(progress, int(index / len(items) * 100), "verifying", f"核验 {symbol} {start_date} 至 {end_date}")
    if rows:
        clickhouse.execute("insert into mootdx_daily_gap_verifications values", rows)
    return {"run_id": run_id, "requested_items": len(items), **counts}


def repair_mootdx_daily_gaps(
    *,
    items: list[Any],
    client: Any | None = None,
    baostock_source: Any | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Write only Baostock bars whose requested dates have latest available evidence."""
    clickhouse = client or ClickHouseStockDataSource()._client_instance()
    run_id = uuid4().hex
    started_at = _now()
    requested_dates = sorted({value for item in items for value in (getattr(item, "trade_dates", None) or _date_range(item.start_date, item.end_date))})
    requested_symbols = sorted({str(item.symbol) for item in items})
    evidence_rows = clickhouse.execute(
        "select symbol, trade_date, argMax(verdict, (verified_at, run_id)) "
        "from mootdx_daily_gap_verifications where frequency = 'daily' "
        "and symbol in %(symbols)s and trade_date in %(trade_dates)s group by symbol, trade_date",
        {"symbols": tuple(requested_symbols), "trade_dates": tuple(requested_dates)},
    )
    evidence = {(str(symbol), trade_date): str(verdict) for symbol, trade_date, verdict in evidence_rows}
    missing = [
        f"{item.symbol} {trade_date.isoformat()}"
        for item in items
        for trade_date in (getattr(item, "trade_dates", None) or _date_range(item.start_date, item.end_date))
        if evidence.get((str(item.symbol), trade_date)) != "available"
    ]
    if missing:
        raise ValueError("repair requires latest available Baostock evidence for: " + ", ".join(missing[:20]))

    from src.data.baostock_source import BaostockSource

    source = baostock_source or BaostockSource()
    session_context = source.daily_session() if callable(getattr(source, "daily_session", None)) else nullcontext(source)
    rows: list[tuple] = []
    with session_context as session:
        for index, item in enumerate(items, start=1):
            symbol = str(item.symbol)
            dates = set(getattr(item, "trade_dates", None) or _date_range(item.start_date, item.end_date))
            verification = _verify_baostock_daily(session, symbol=symbol, start_date=item.start_date, end_date=item.end_date)
            if verification["error"]:
                raise RuntimeError(f"Baostock repair query failed for {symbol}: {verification['error']}")
            candidate = _stock_kline_rows_from_frame(
                _tradable_baostock_daily_frame(verification["frame"]), frequency="daily", source="baostock"
            )
            valid, _dropped = _filter_stock_kline_rows(candidate, start_date=item.start_date, end_date=item.end_date)
            rows.extend(row for row in valid if row[1] in dates)
            _progress(progress, int(index / len(items) * 90), "backfilling", f"Baostock 回补 {symbol}", processed=index, total=len(items))

    missing_rows = sorted({f"{item.symbol} {trade_date.isoformat()}" for item in items for trade_date in (getattr(item, "trade_dates", None) or _date_range(item.start_date, item.end_date))} - {f'{row[3]} {row[1].isoformat()}' for row in rows})
    if missing_rows:
        raise RuntimeError("Baostock repair did not return verified dates: " + ", ".join(missing_rows[:20]))

    ingest_seq = _clickhouse_helpers._allocate_ingest_seq(clickhouse, run_id=run_id, task_key="mootdx_daily_gap_repair", started_at=started_at)
    result = {"run_id": run_id, "ingest_seq": ingest_seq, "requested_items": len(items), "inserted": {"mootdx_stock_kline": len(rows)}}
    try:
        rows_with_sequence = _clickhouse_helpers._with_ingest_seq(rows, ingest_seq)
        _clickhouse_helpers._insert_rows(clickhouse, "mootdx_stock_kline", rows_with_sequence)
        _clickhouse_helpers._optimize_stock_kline_partitions(clickhouse, rows)
    except Exception as exc:
        _clickhouse_helpers._mark_ingestion_run_failed(
            clickhouse,
            ingest_seq=ingest_seq,
            run_id=run_id,
            task_key="mootdx_daily_gap_repair",
            started_at=started_at,
            exc=exc,
        )
        _clickhouse_helpers._write_run_row(
            clickhouse,
            run_id=run_id,
            task_key="stock_kline_daily",
            started_at=started_at,
            status="failed",
            params={"mode": "verified_baostock_repair", "items": len(items)},
            result=result,
            error=f"{type(exc).__name__}: {str(exc)[:240]}",
        )
        raise
    _clickhouse_helpers._write_run_row(clickhouse, run_id=run_id, task_key="stock_kline_daily", started_at=started_at, status="success", params={"mode": "verified_baostock_repair", "items": len(items)}, result=result, error="")
    _clickhouse_helpers._write_ingestion_run_row(clickhouse, ingest_seq=ingest_seq, run_id=run_id, task_key="mootdx_daily_gap_repair", started_at=started_at, finished_at=_now(), status="succeeded", row_count=len(rows), error="", version=2)
    _progress(progress, 100, "completed", "Baostock 日线定向回补完成", processed=len(items), total=len(items))
    return result


def _tradable_baostock_daily_frame(frame: Any) -> pd.DataFrame:
    candidate = _safe_frame(frame)
    if candidate.empty or "tradestatus" not in candidate.columns:
        return pd.DataFrame(columns=candidate.columns)
    statuses = pd.to_numeric(candidate["tradestatus"], errors="coerce")
    return candidate.loc[statuses == 1].copy()


def _baostock_verdicts(
    *,
    symbol: str,
    verified_rows: list[tuple],
    error: str,
    start_date: date | None = None,
    end_date: date | None = None,
    trade_dates: list[date] | None = None,
) -> dict[date, str]:
    if trade_dates is None:
        if start_date is None or end_date is None:
            raise ValueError("start_date and end_date are required when trade_dates is omitted")
        dates = _date_range(start_date, end_date)
    else:
        dates = trade_dates
    if error:
        return {value: "error" for value in dates}
    found_dates = {row[1] for row in verified_rows if row[3] == symbol}
    return {value: "available" if value in found_dates else "no_data" for value in dates}


def _date_range(start_date: date, end_date: date) -> list[date]:
    return [start_date + timedelta(days=offset) for offset in range((end_date - start_date).days + 1)]


def _daily_gap_verification_row(
    *,
    run_id: str,
    symbol: str,
    trade_date: date,
    verdict: str,
    details: dict[str, Any],
) -> tuple:
    return (_now(), run_id, symbol, "daily", trade_date, verdict, "baostock", _json(details))


def _index_kline_rows(source: Any, frequencies: list[str]) -> list[tuple]:
    ingested_at = _now()
    rows = []
    selected = [frequency for frequency in frequencies if frequency in {"daily", "day", "1m", "5m", "15m", "30m", "60m"}]
    selected = selected or ["daily"]
    for symbol in DEFAULT_INDEX_SYMBOLS:
        for frequency in selected:
            frame = source.fetch_index_bars(symbol, frequency)
            for _, row in _safe_frame(frame).iterrows():
                dt = _row_datetime(row)
                if dt is None:
                    continue
                rows.append((
                    dt,
                    dt.date(),
                    frequency,
                    symbol,
                    _float(row.get("open")),
                    _float(row.get("high")),
                    _float(row.get("low")),
                    _float(row.get("close")),
                    int(_float(row.get("volume", row.get("vol")))),
                    _float(row.get("amount")),
                    _nullable_uint(row.get("up_count")),
                    _nullable_uint(row.get("down_count")),
                    "mootdx",
                    ingested_at,
                    _json(row.to_dict()),
                ))
    return rows
