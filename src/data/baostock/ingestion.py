"""Manual Phase-1 Baostock metadata ingestion orchestration."""
from __future__ import annotations
from datetime import date, datetime, timedelta
import json
import time
from typing import Any, Callable
from .client import BaostockClient
from .clickhouse import (
    BaostockIngestionRun,
    assert_baostock_table_contract,
    deduplicate_trade_dates,
    ensure_baostock_catalog_backfill_tables,
    ensure_baostock_tables,
    insert_ingestion_run,
    insert_raw_rows,
)
from .trade_dates import collect_trade_dates
from .stock_catalog import collect_stock_catalog
from .stock_basic import collect_stock_basic

def run_baostock_metadata(
    *, task_key: str, params: dict[str, Any], run_id: str, client: Any | None = None,
    source: BaostockClient | None = None, audit_task_key: str | None = None,
    require_nonempty_catalog: bool = False,
) -> dict[str, Any]:
    if client is None:
        from src.data.clickhouse_source import ClickHouseStockDataSource
        client = ClickHouseStockDataSource()._client_instance()
    ensure_baostock_tables(client)
    source = source or BaostockClient()
    now = datetime.now()
    audit_task_key = audit_task_key or task_key
    insert_ingestion_run(client, BaostockIngestionRun(run_id, audit_task_key, now, None, "running", json.dumps(params, ensure_ascii=False, sort_keys=True), "baostock-0.9.3", 0, 0, ""))
    try:
      with source.session() as session:
        if task_key == "baostock_trade_dates_sync":
            values = []
            for start_date, end_date in _calendar_year_ranges(params["start_date"], params["end_date"]):
                batch = collect_trade_dates(session, start_date, end_date)
                values.extend(batch)
                insert_raw_rows(client, "baostock_trade_dates", ("run_id","observed_at","ingested_at","calendar_date","is_trading_day","query_start_date","query_end_date","raw_json"), [(run_id,now,now,_date(row["calendar_date"]),int(row["is_trading_day"] or 0),_date(row["query_start_date"]),_date(row["query_end_date"]),row["raw_json"]) for row in batch])
            deduplicate_trade_dates(client)
            result = {"returned_rows": len(values), "written_rows": len(values), "failures": []}
        elif task_key == "baostock_stock_catalog_sync":
            values = collect_stock_catalog(session, params["as_of_date"])
            if require_nonempty_catalog and not values:
                raise RuntimeError(f"Baostock returned no catalog rows for trading day {params['as_of_date']}")
            snapshot_version = time.time_ns()
            insert_raw_rows(client, "baostock_stock_catalog", ("run_id","observed_at","ingested_at","as_of_date","symbol","code","name","status","raw_json","snapshot_version"), [(run_id,now,now,_date(row["as_of_date"]),row["symbol"],row["code"],row["name"],row["status"],row["raw_json"],snapshot_version) for row in values])
            result = {"returned_rows": len(values), "written_rows": len(values), "failures": []}
        elif task_key == "baostock_stock_basic_sync":
            symbols = params.get("symbols") or _catalog_symbols(client, params["catalog_as_of_date"])
            values, failures = collect_stock_basic(session, symbols=symbols)
            insert_raw_rows(client, "baostock_stock_basic", ("run_id","observed_at","ingested_at","symbol","code","ipo_date","out_date","type","status","raw_json"), [(run_id,now,now,row["symbol"],row["code"],_date(row["ipo_date"]) if row["ipo_date"] else None,_date(row["out_date"]) if row["out_date"] else None,row["type"],row["status"],row["raw_json"]) for row in values])
            result = {"returned_rows": len(values) + len(failures), "written_rows": len(values), "failures": failures}
        else:
            raise ValueError(f"unsupported Baostock metadata task: {task_key}")
      insert_ingestion_run(client, BaostockIngestionRun(run_id, audit_task_key, now, datetime.now(), "success", json.dumps(params, ensure_ascii=False, sort_keys=True), "baostock-0.9.3", result["returned_rows"], result["written_rows"], ""))
      return result
    except Exception as exc:
      insert_ingestion_run(client, BaostockIngestionRun(run_id, audit_task_key, now, datetime.now(), "failed", json.dumps(params, ensure_ascii=False, sort_keys=True), "baostock-0.9.3", 0, 0, str(exc)[:500]))
      raise


def run_baostock_daily_catalog_sync(
    *, run_id: str, client: Any | None = None, source: BaostockClient | None = None,
    now: Callable[[], datetime] = datetime.now, progress: Any | None = None,
) -> dict[str, Any]:
    """Capture the latest completed Baostock trading-day catalog exactly once."""
    if client is None:
        from src.data.clickhouse_source import ClickHouseStockDataSource
        client = ClickHouseStockDataSource()._client_instance()
    ensure_baostock_catalog_backfill_tables(client)
    assert_baostock_table_contract(client, "baostock_ingestion_runs")
    assert_baostock_table_contract(client, "baostock_stock_catalog")
    current = now()
    rows = client.execute(
        "select calendar_date from baostock_trade_dates final "
        "where calendar_date <= %(as_of_date)s and is_trading_day = 1 "
        "order by calendar_date desc limit 1",
        {"as_of_date": current.date()},
    )
    if not rows:
        raise RuntimeError("no completed Baostock trading day found; synchronize baostock_trade_dates first")
    as_of_date = rows[0][0]
    params = {"as_of_date": as_of_date.isoformat(), "mode": "daily"}
    _daily_progress(progress, 10, "resolving_date", f"目标交易日 {as_of_date.isoformat()}")
    if _catalog_snapshot_completed(client, as_of_date):
        _daily_progress(progress, 100, "skipped", f"{as_of_date.isoformat()} 已有成功目录快照", processed=1, total=1)
        return {"as_of_date": as_of_date.isoformat(), "status": "skipped", "returned_rows": 0, "written_rows": 0}
    _daily_progress(progress, 30, "fetching", f"正在获取 {as_of_date.isoformat()} 证券目录", processed=0, total=1)
    result = run_baostock_metadata(
        task_key="baostock_stock_catalog_sync", audit_task_key="baostock_stock_catalog_daily_sync",
        params=params, run_id=run_id, client=client, source=source, require_nonempty_catalog=True,
    )
    _daily_progress(progress, 100, "completed", f"已写入 {result['written_rows']} 条目录记录", processed=1, total=1)
    return {"as_of_date": as_of_date.isoformat(), "status": "success", "returned_rows": result["returned_rows"], "written_rows": result["written_rows"]}


def _catalog_snapshot_completed(client: Any, as_of_date: date) -> bool:
    rows = client.execute(
        "select as_of_date from ("
        "select toDateOrNull(JSONExtractString(request_params_json, 'as_of_date')) as as_of_date "
        "from baostock_ingestion_runs where task_key in ('baostock_stock_catalog_sync', 'baostock_stock_catalog_daily_sync') and status = 'success' "
        "union all select as_of_date from baostock_catalog_backfill_progress final where status in ('success', 'no_data')"
        ") where as_of_date = %(as_of_date)s limit 1",
        {"as_of_date": as_of_date},
    )
    return bool(rows)


def _daily_progress(callback: Any | None, percent: int, stage: str, message: str, *, processed: int | None = None, total: int | None = None) -> None:
    if callable(callback):
        callback(percent, stage, message, processed=processed, total=total)


def _catalog_symbols(client: Any, as_of_date: str) -> list[str]:
    return [str(row[0]) for row in client.execute(
        "select distinct symbol from baostock_stock_catalog where as_of_date = %(as_of_date)s",
        {"as_of_date": as_of_date},
    )]


def _date(value: str) -> date:
    return date.fromisoformat(value)


def _calendar_year_ranges(start_date: str, end_date: str) -> list[tuple[str, str]]:
    start, end = _date(start_date), _date(end_date)
    if end < start:
        raise ValueError("start_date and end_date are required and ordered")
    ranges = []
    current = start
    while current <= end:
        chunk_end = min(date(current.year, 12, 31), end)
        ranges.append((current.isoformat(), chunk_end.isoformat()))
        current = chunk_end + timedelta(days=1)
    return ranges
