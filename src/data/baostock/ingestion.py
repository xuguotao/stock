"""Manual Phase-1 Baostock metadata ingestion orchestration."""
from __future__ import annotations
from datetime import date, datetime, timedelta
import json
from typing import Any
from .client import BaostockClient
from .clickhouse import BaostockIngestionRun, deduplicate_trade_dates, ensure_baostock_tables, insert_ingestion_run, insert_raw_rows
from .trade_dates import collect_trade_dates
from .stock_catalog import collect_stock_catalog
from .stock_basic import collect_stock_basic

def run_baostock_metadata(*, task_key: str, params: dict[str, Any], run_id: str, client: Any | None = None, source: BaostockClient | None = None) -> dict[str, Any]:
    if client is None:
        from src.data.clickhouse_source import ClickHouseStockDataSource
        client = ClickHouseStockDataSource()._client_instance()
    ensure_baostock_tables(client)
    source = source or BaostockClient()
    now = datetime.now()
    insert_ingestion_run(client, BaostockIngestionRun(run_id, task_key, now, None, "running", json.dumps(params, ensure_ascii=False, sort_keys=True), "baostock-0.9.3", 0, 0, ""))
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
            insert_raw_rows(client, "baostock_stock_catalog", ("run_id","observed_at","ingested_at","as_of_date","symbol","code","name","status","raw_json"), [(run_id,now,now,_date(row["as_of_date"]),row["symbol"],row["code"],row["name"],row["status"],row["raw_json"]) for row in values])
            result = {"returned_rows": len(values), "written_rows": len(values), "failures": []}
        elif task_key == "baostock_stock_basic_sync":
            symbols = params.get("symbols") or _catalog_symbols(client, params["catalog_as_of_date"])
            values, failures = collect_stock_basic(session, symbols=symbols)
            insert_raw_rows(client, "baostock_stock_basic", ("run_id","observed_at","ingested_at","symbol","code","ipo_date","out_date","type","status","raw_json"), [(run_id,now,now,row["symbol"],row["code"],_date(row["ipo_date"]) if row["ipo_date"] else None,_date(row["out_date"]) if row["out_date"] else None,row["type"],row["status"],row["raw_json"]) for row in values])
            result = {"returned_rows": len(values) + len(failures), "written_rows": len(values), "failures": failures}
        else:
            raise ValueError(f"unsupported Baostock metadata task: {task_key}")
      insert_ingestion_run(client, BaostockIngestionRun(run_id, task_key, now, datetime.now(), "success", json.dumps(params, ensure_ascii=False, sort_keys=True), "baostock-0.9.3", result["returned_rows"], result["written_rows"], ""))
      return result
    except Exception as exc:
      insert_ingestion_run(client, BaostockIngestionRun(run_id, task_key, now, datetime.now(), "failed", json.dumps(params, ensure_ascii=False, sort_keys=True), "baostock-0.9.3", 0, 0, str(exc)[:500]))
      raise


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
