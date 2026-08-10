"""Baostock-only ClickHouse DDL and explicit audit writes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


BAOSTOCK_INGESTION_RUN_COLUMNS = (
    "run_id", "task_key", "started_at", "finished_at", "status", "request_params_json",
    "sdk_version", "returned_rows", "written_rows", "error_summary",
)

BAOSTOCK_STOCK_CATALOG_COLUMNS = (
    "run_id", "observed_at", "ingested_at", "as_of_date", "symbol", "code", "name", "status",
    "raw_json", "snapshot_version",
)

def _table_identifier(value: str) -> str:
    if not value or not value.replace("_", "").isalnum() or not value[0].isalpha():
        raise ValueError(f"unsafe ClickHouse table identifier: {value!r}")
    return value


def _trade_dates_table_sql(table: str, *, if_not_exists: bool = False) -> str:
    table = _table_identifier(table)
    existence = " if not exists" if if_not_exists else ""
    return (
        f"create table{existence} {table} "
        "(run_id String, observed_at DateTime, ingested_at DateTime, calendar_date Date, "
        "is_trading_day UInt8, query_start_date Date, query_end_date Date, raw_json String) "
        "engine = ReplacingMergeTree(observed_at) partition by toYYYYMM(calendar_date) order by calendar_date"
    )


def _stock_catalog_table_sql(table: str, *, if_not_exists: bool = False) -> str:
    table = _table_identifier(table)
    existence = " if not exists" if if_not_exists else ""
    return (
        f"create table{existence} {table} "
        "(run_id String, observed_at DateTime, ingested_at DateTime, as_of_date Date, "
        "symbol String, code String, name String, status String, raw_json String, snapshot_version UInt64) "
        "engine = ReplacingMergeTree(snapshot_version) partition by toYYYYMM(as_of_date) "
        "order by (as_of_date, symbol)"
    )


BAOSTOCK_TABLE_SQL = (
    """
    create table if not exists baostock_ingestion_runs (
        run_id String, task_key String, started_at DateTime, finished_at Nullable(DateTime),
        status LowCardinality(String), request_params_json String, sdk_version String,
        returned_rows UInt64, written_rows UInt64, error_summary String
    ) engine = MergeTree order by (task_key, started_at, run_id)
    """,
    _trade_dates_table_sql("baostock_trade_dates", if_not_exists=True),
    _stock_catalog_table_sql("baostock_stock_catalog", if_not_exists=True),
    """create table if not exists baostock_stock_basic (run_id String, observed_at DateTime, ingested_at DateTime, symbol String, code String, ipo_date Nullable(Date), out_date Nullable(Date), type String, status String, raw_json String) engine = MergeTree partition by toYYYYMM(observed_at) order by (symbol, observed_at, run_id)""",
)

BAOSTOCK_CATALOG_BACKFILL_TABLE_SQL = (
    """create table if not exists baostock_catalog_backfill_runs (
        run_id String, start_date Date, end_date Date, snapshot_version UInt64,
        status LowCardinality(String), started_at DateTime, finished_at Nullable(DateTime),
        returned_rows UInt64, written_rows UInt64, error_summary String, params_json String,
        run_version UInt64
    ) engine = ReplacingMergeTree(run_version) order by run_id""",
    """create table if not exists baostock_catalog_backfill_progress (
        run_id String, as_of_date Date, status LowCardinality(String), attempt_count UInt16,
        returned_rows UInt64, written_rows UInt64, error_summary String, snapshot_version UInt64, updated_at DateTime,
        progress_version UInt64
    ) engine = ReplacingMergeTree(progress_version) partition by toYYYYMM(as_of_date)
    order by (run_id, as_of_date)""",
)


@dataclass(frozen=True)
class BaostockIngestionRun:
    run_id: str
    task_key: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    request_params_json: str
    sdk_version: str
    returned_rows: int
    written_rows: int
    error_summary: str

    def as_tuple(self) -> tuple[object, ...]:
        return tuple(getattr(self, field) for field in BAOSTOCK_INGESTION_RUN_COLUMNS)


def ensure_baostock_tables(client: Any) -> None:
    for sql in BAOSTOCK_TABLE_SQL:
        client.execute(sql)


def ensure_baostock_catalog_backfill_tables(client: Any) -> None:
    ensure_baostock_tables(client)
    for sql in BAOSTOCK_CATALOG_BACKFILL_TABLE_SQL:
        client.execute(sql)


def assert_baostock_table_contract(client: Any, table: str) -> None:
    expected = {
        "baostock_ingestion_runs": BAOSTOCK_INGESTION_RUN_COLUMNS,
        "baostock_stock_catalog": BAOSTOCK_STOCK_CATALOG_COLUMNS,
    }.get(table, ())
    if not expected:
        raise ValueError(f"unknown Baostock table contract: {table}")
    rows = client.execute(
        "select name from system.columns where database = currentDatabase() and table = %(table)s order by position",
        {"table": table},
    )
    actual = tuple(str(row[0]) for row in rows or [])
    missing = tuple(column for column in expected if column not in actual)
    if missing:
        raise RuntimeError(f"{table} schema contract missing required columns: {', '.join(missing)}")


def insert_ingestion_run(client: Any, row: BaostockIngestionRun) -> None:
    client.execute(
        "insert into baostock_ingestion_runs "
        f"({', '.join(BAOSTOCK_INGESTION_RUN_COLUMNS)}) values",
        [row.as_tuple()],
    )


def insert_raw_rows(client: Any, table: str, columns: tuple[str, ...], rows: list[tuple[object, ...]]) -> None:
    if rows:
        client.execute(f"insert into {table} ({', '.join(columns)}) values", rows)


def deduplicate_trade_dates(client: Any) -> None:
    """Materialize the calendar's replacement rows before ordinary reads."""
    client.execute("optimize table baostock_trade_dates final")


def migrate_trade_dates_to_deduplicated_table(client: Any, *, backup_table: str) -> None:
    """Replace the legacy append-only calendar without deleting its evidence."""
    backup_table = _table_identifier(backup_table)
    replacement_table = "baostock_trade_dates_replacement"
    for table in (backup_table, replacement_table):
        if _table_exists(client, table):
            raise RuntimeError(f"refusing to overwrite existing table: {table}")
    client.execute(_trade_dates_table_sql(replacement_table))
    client.execute(
        """insert into baostock_trade_dates_replacement
        select
            argMax(run_id, observed_at), max(observed_at), argMax(ingested_at, observed_at), calendar_date,
            argMax(is_trading_day, observed_at), argMax(query_start_date, observed_at),
            argMax(query_end_date, observed_at), argMax(raw_json, observed_at)
        from baostock_trade_dates
        group by calendar_date"""
    )
    client.execute("optimize table baostock_trade_dates_replacement final")
    rows = client.execute(
        "select count(), uniqExact(calendar_date) from baostock_trade_dates_replacement final"
    )
    if rows and rows[0][0] != rows[0][1]:
        raise RuntimeError("trade-date migration produced duplicate calendar_date values")
    client.execute(
        "rename table baostock_trade_dates to "
        f"{backup_table}, baostock_trade_dates_replacement to baostock_trade_dates"
    )


def migrate_stock_catalog_to_versioned_table(client: Any, *, backup_table: str) -> None:
    """Safely replace the append-only catalog with latest-snapshot semantics."""
    backup_table = _table_identifier(backup_table)
    replacement_table = "baostock_stock_catalog_replacement"
    for table in (backup_table, replacement_table):
        if _table_exists(client, table):
            raise RuntimeError(f"refusing to overwrite existing table: {table}")
    client.execute(_stock_catalog_table_sql(replacement_table))
    client.execute(
        """insert into baostock_stock_catalog_replacement
        select
            argMax(run_id, observed_at), max(observed_at), argMax(ingested_at, observed_at), as_of_date,
            symbol, argMax(code, observed_at), argMax(name, observed_at), argMax(status, observed_at),
            argMax(raw_json, observed_at), toUInt64(toUnixTimestamp(max(observed_at)))
        from baostock_stock_catalog
        group by as_of_date, symbol"""
    )
    rows = client.execute(
        "select count(), uniqExact(tuple(as_of_date, symbol)) from baostock_stock_catalog_replacement"
    )
    if rows and rows[0][0] != rows[0][1]:
        raise RuntimeError("stock-catalog migration produced duplicate business keys")
    client.execute(
        "rename table baostock_stock_catalog to "
        f"{backup_table}, baostock_stock_catalog_replacement to baostock_stock_catalog"
    )


def _table_exists(client: Any, table: str) -> bool:
    rows = client.execute(f"exists table {table}")
    return bool(rows and rows[0][0])
