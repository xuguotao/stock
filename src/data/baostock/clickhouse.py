"""Baostock-only ClickHouse DDL and explicit audit writes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


BAOSTOCK_INGESTION_RUN_COLUMNS = (
    "run_id", "task_key", "started_at", "finished_at", "status", "request_params_json",
    "sdk_version", "returned_rows", "written_rows", "error_summary",
)

BAOSTOCK_TABLE_SQL = (
    """
    create table if not exists baostock_ingestion_runs (
        run_id String, task_key String, started_at DateTime, finished_at Nullable(DateTime),
        status LowCardinality(String), request_params_json String, sdk_version String,
        returned_rows UInt64, written_rows UInt64, error_summary String
    ) engine = MergeTree order by (task_key, started_at, run_id)
    """,
    """create table if not exists baostock_trade_dates (run_id String, observed_at DateTime, ingested_at DateTime, calendar_date Date, is_trading_day UInt8, query_start_date Date, query_end_date Date, raw_json String) engine = MergeTree partition by toYYYYMM(calendar_date) order by (calendar_date, observed_at, run_id)""",
    """create table if not exists baostock_stock_catalog (run_id String, observed_at DateTime, ingested_at DateTime, as_of_date Date, symbol String, code String, name String, status String, raw_json String) engine = MergeTree partition by toYYYYMM(as_of_date) order by (as_of_date, symbol, observed_at, run_id)""",
    """create table if not exists baostock_stock_basic (run_id String, observed_at DateTime, ingested_at DateTime, symbol String, code String, ipo_date Nullable(Date), out_date Nullable(Date), type String, status String, raw_json String) engine = MergeTree partition by toYYYYMM(observed_at) order by (symbol, observed_at, run_id)""",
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


def assert_baostock_table_contract(client: Any, table: str) -> None:
    expected = BAOSTOCK_INGESTION_RUN_COLUMNS if table == "baostock_ingestion_runs" else ()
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
