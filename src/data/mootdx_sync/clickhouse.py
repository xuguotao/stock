"""ClickHouse schema and write helpers for Mootdx sync."""

from __future__ import annotations

import fcntl
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .common import _now
from src.data.daily_bar_baseline_store import ensure_daily_bar_baseline_tables


_INGESTION_SEQUENCE_LOCK = Path("/tmp/mootdx_ingestion_sequence.lock")

MOOTDX_STOCK_KLINE_COLUMNS = (
    "datetime",
    "trade_date",
    "frequency",
    "symbol",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "source",
    "ingested_at",
    "raw_json",
    "ingest_seq",
)
MOOTDX_STOCK_KLINE_WRITE_CONTRACT = "mootdx_stock_kline/v2/14-columns/ingest-seq"


def ensure_mootdx_tables(client: Any) -> None:
    for sql in MOOTDX_TABLE_SQL:
        client.execute(sql)
    client.execute(MOOTDX_XDXR_CURRENT_VIEW_SQL)
    _ensure_mootdx_ingest_sequence_columns(client)
    _ensure_mootdx_ingestion_runs_retention(client)
    _ensure_mootdx_xdxr_symbol_runs_columns(client)
    _ensure_mootdx_catalog_lifecycle_columns(client)
    client.execute(MOOTDX_DAILY_XDXR_EVENTS_VIEW_SQL)


@dataclass(frozen=True)
class HistoryBackfillTables:
    runs: str = "mootdx_history_backfill_runs"
    members: str = "mootdx_history_backfill_members"
    progress: str = "mootdx_history_backfill_progress"
    daily_history: str = "mootdx_stock_daily_history"

    def names(self) -> tuple[str, str, str, str]:
        return self.runs, self.members, self.progress, self.daily_history


DEFAULT_HISTORY_BACKFILL_TABLES = HistoryBackfillTables()
BENCHMARK_HISTORY_BACKFILL_TABLES = HistoryBackfillTables(
    runs="mootdx_history_benchmark_runs",
    members="mootdx_history_benchmark_members",
    progress="mootdx_history_benchmark_progress",
    daily_history="mootdx_history_benchmark_daily_history",
)
BENCHMARK_V2_HISTORY_BACKFILL_TABLES = HistoryBackfillTables(
    runs="mootdx_history_benchmark_v2_runs",
    members="mootdx_history_benchmark_v2_members",
    progress="mootdx_history_benchmark_v2_progress",
    daily_history="mootdx_history_benchmark_v2_daily_history",
)


def ensure_mootdx_history_tables(client: Any, tables: HistoryBackfillTables = DEFAULT_HISTORY_BACKFILL_TABLES) -> None:
    """Create storage used only by the manually-run maximum-history backfill."""
    for sql in history_backfill_table_sql(tables):
        client.execute(sql)


def recreate_mootdx_history_benchmark_tables(client: Any) -> None:
    """Recreate only the fixed disposable benchmark namespace."""
    for table in BENCHMARK_HISTORY_BACKFILL_TABLES.names():
        client.execute(f"drop table if exists {table}")
    ensure_mootdx_history_tables(client, BENCHMARK_HISTORY_BACKFILL_TABLES)


def recreate_mootdx_history_benchmark_v2_tables(client: Any) -> None:
    """Recreate the fixed yearly-partitioned benchmark-v2 namespace only."""
    for table in BENCHMARK_V2_HISTORY_BACKFILL_TABLES.names():
        client.execute(f"drop table if exists {table}")
    for sql in history_backfill_table_sql(BENCHMARK_V2_HISTORY_BACKFILL_TABLES, daily_partition="toYear"):
        client.execute(sql)


def _insert_rows(client: Any, table: str, rows: list[tuple]) -> None:
    if table == "mootdx_stock_catalog":
        client.execute(
            "insert into mootdx_stock_catalog "
            "(captured_at, market, symbol, code, name, is_st, is_active, missing_catalog_runs, "
            "last_seen_at, deactivated_at, reactivated_at, source, raw_json) values",
            rows,
        )
        return
    if table == "mootdx_stock_kline":
        _assert_mootdx_stock_kline_row_contract(rows)
        batches: dict[tuple[Any, Any], list[tuple]] = {}
        for row in rows:
            batches.setdefault((row[1], row[2]), []).append(row)
        for batch in batches.values():
            client.execute(
                "insert into mootdx_stock_kline "
                f"({', '.join(MOOTDX_STOCK_KLINE_COLUMNS)}) values",
                batch,
            )
        return
    if table == "mootdx_index_kline":
        batches: dict[tuple[Any, Any], list[tuple]] = {}
        for row in rows:
            batches.setdefault((row[1], row[2]), []).append(row)
        for batch in batches.values():
            client.execute(f"insert into {table} values", batch)
        return
    if table == "mootdx_xdxr_event_versions":
        batches: dict[tuple[int, int], list[tuple]] = {}
        for row in rows:
            event_date = row[2]
            batches.setdefault((event_date.year, event_date.month), []).append(row)
        for batch in batches.values():
            client.execute(
                "insert into mootdx_xdxr_event_versions "
                "(ingest_seq, symbol, event_date, category, name, fenhong, peigujia, songzhuangu, peigu, suogu, "
                "panqianliutong, panhouliutong, qianzongguben, houzongguben, content_hash, raw_json, observed_at, migration_baseline) values",
                batch,
            )
        return
    if table == "mootdx_xdxr_symbol_observations":
        client.execute(
            "insert into mootdx_xdxr_symbol_observations "
            "(ingest_seq, symbol, observed_at, status, event_count, event_set_hash, request_ms, parse_ms, error) values",
            rows,
        )
        return
    if table == "mootdx_xdxr_symbol_runs":
        client.execute(
            "insert into mootdx_xdxr_symbol_runs "
            "(run_id, symbol, requested_at, status, event_rows, request_ms, parse_ms, error, raw_columns) values",
            rows,
        )
        return
    client.execute(f"insert into {table} values", rows)


def _ensure_mootdx_ingest_sequence_columns(client: Any) -> None:
    """Backfill the sequence marker without rewriting existing Mootdx raw rows."""
    client.execute("alter table mootdx_stock_kline add column if not exists ingest_seq UInt64 default 0")


def _ensure_mootdx_ingestion_runs_retention(client: Any) -> None:
    # The settled boundary is defined from sequence 1, so this compact audit
    # history must not age out while the raw tables remain consumable.
    rows = client.execute(
        """
        select create_table_query
        from system.tables
        where database = currentDatabase() and name = 'mootdx_ingestion_runs'
        """
    )
    create_table_query = str(rows[0][0]) if rows else ""
    if " TTL " in create_table_query.upper():
        client.execute("alter table mootdx_ingestion_runs remove ttl")


def _with_ingest_seq(rows: list[tuple], ingest_seq: int) -> list[tuple]:
    return [(*row, ingest_seq) for row in rows]


def _assert_mootdx_stock_kline_row_contract(rows: list[tuple]) -> None:
    expected_count = len(MOOTDX_STOCK_KLINE_COLUMNS)
    for row_index, row in enumerate(rows, start=1):
        if len(row) == expected_count:
            continue
        raise ValueError(
            "mootdx_stock_kline write contract "
            f"{MOOTDX_STOCK_KLINE_WRITE_CONTRACT}: expected {expected_count} columns "
            f"({', '.join(MOOTDX_STOCK_KLINE_COLUMNS)}), got {len(row)} at row {row_index}; "
            "append ingest_seq before writing"
        )


def assert_mootdx_stock_kline_schema_contract(client: Any) -> None:
    """Fail a runner before it calls a daily handler against an incompatible table."""
    rows = client.execute(
        "select name from system.columns "
        "where database = currentDatabase() and table = 'mootdx_stock_kline' "
        "order by position"
    )
    actual_columns = tuple(str(row[0]) for row in rows or [] if row)
    if actual_columns == MOOTDX_STOCK_KLINE_COLUMNS:
        return
    raise RuntimeError(
        "mootdx_stock_kline runner contract "
        f"{MOOTDX_STOCK_KLINE_WRITE_CONTRACT}: expected {len(MOOTDX_STOCK_KLINE_COLUMNS)} columns "
        f"({', '.join(MOOTDX_STOCK_KLINE_COLUMNS)}), found {len(actual_columns)} "
        f"({', '.join(actual_columns) or 'none'}); deploy matching code and restart the maintenance runner"
    )


def _allocate_ingest_seq(client: Any, *, run_id: str, task_key: str, started_at: datetime) -> int:
    """Allocate once per sync run.

    The advisory file lock makes ``max + 1`` safe for the current single-host
    scheduler. Multiple scheduler hosts require a shared coordinator/sequence
    service before they can write these tables concurrently.
    """
    _INGESTION_SEQUENCE_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with _INGESTION_SEQUENCE_LOCK.open("a+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            rows = client.execute("select max(ingest_seq) from mootdx_ingestion_runs")
            latest = _first_clickhouse_value(rows)
            try:
                latest_seq = int(latest or 0)
            except (TypeError, ValueError):
                # Test doubles and unavailable audit tables may return unrelated
                # result rows; a real ClickHouse aggregate is numeric.
                latest_seq = 0
            ingest_seq = latest_seq + 1
            _write_ingestion_run_row(
                client,
                ingest_seq=ingest_seq,
                run_id=run_id,
                task_key=task_key,
                started_at=started_at,
                finished_at=None,
                status="running",
                row_count=0,
                error="",
                version=1,
            )
            return ingest_seq
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _latest_settled_ingest_seq(client: Any) -> int:
    """Return the contiguous terminal-run watermark, never skipping a running run.

    Failed runs are terminal and therefore advance the watermark, but consumers
    must still join ``mootdx_ingestion_runs`` on ``status = 'succeeded'`` when
    selecting input rows. This makes the watermark a safe progress boundary,
    not an assertion that every sequence below it supplied usable input.
    """
    rows = client.execute(
        "select ingest_seq, status from mootdx_ingestion_runs final order by ingest_seq"
    )
    expected = 1
    for row in rows:
        try:
            ingest_seq = int(row[0])
            status = str(row[1])
        except (IndexError, TypeError, ValueError):
            return expected - 1
        if ingest_seq != expected or status not in {"succeeded", "failed"}:
            return expected - 1
        expected += 1
    return expected - 1


def _write_ingestion_run_row(
    client: Any,
    *,
    ingest_seq: int,
    run_id: str,
    task_key: str,
    started_at: datetime,
    finished_at: datetime | None,
    status: str,
    row_count: int,
    error: str,
    version: int,
) -> None:
    client.execute(
        "insert into mootdx_ingestion_runs "
        "(ingest_seq, run_id, task_key, started_at, finished_at, status, row_count, error, version) values",
        [(ingest_seq, run_id, task_key, started_at, finished_at, status, row_count, error, version)],
    )


def _mark_ingestion_run_failed(
    client: Any,
    *,
    ingest_seq: int,
    run_id: str,
    task_key: str,
    started_at: datetime,
    exc: Exception,
) -> None:
    _write_ingestion_run_row(
        client,
        ingest_seq=ingest_seq,
        run_id=run_id,
        task_key=task_key,
        started_at=started_at,
        finished_at=_now(),
        status="failed",
        row_count=0,
        error=f"{type(exc).__name__}: {str(exc)[:240]}",
        version=2,
    )


def _ensure_mootdx_xdxr_symbol_runs_columns(client: Any) -> None:
    columns = client.execute(
        "select type from system.columns "
        "where database = currentDatabase() and table = 'mootdx_xdxr_symbol_runs' and name = 'raw_columns'"
    )
    column_type = _first_clickhouse_value(columns)
    if column_type == "String":
        # ClickHouse cannot safely MODIFY String to Array(String) in place. Retain legacy
        # JSON text under a distinct name and add the typed column used by new runs.
        client.execute("alter table mootdx_xdxr_symbol_runs rename column raw_columns to raw_columns_json")
    client.execute("alter table mootdx_xdxr_symbol_runs add column if not exists raw_columns Array(String) default []")
    client.execute("alter table mootdx_xdxr_symbol_runs modify ttl requested_at + interval 365 day delete")


def _first_clickhouse_value(rows: Any) -> str | None:
    if not rows:
        return None
    first = rows[0]
    if isinstance(first, dict):
        return str(first.get("type") or "") or None
    if isinstance(first, (tuple, list)) and first:
        return str(first[0])
    return str(first)


def _ensure_mootdx_catalog_lifecycle_columns(client: Any) -> None:
    for column_sql in (
        "is_active UInt8 default 1",
        "missing_catalog_runs UInt8 default 0",
        "last_seen_at Nullable(DateTime)",
        "deactivated_at Nullable(DateTime)",
        "reactivated_at Nullable(DateTime)",
    ):
        client.execute(f"alter table mootdx_stock_catalog add column if not exists {column_sql}")


def _optimize_stock_kline_partitions(client: Any, rows: list[tuple]) -> None:
    partitions = sorted({(row[1], row[2]) for row in rows})
    for trade_date, frequency in partitions:
        client.execute(f"optimize table mootdx_stock_kline partition ('{trade_date.isoformat()}','{frequency}') final")


def _write_run_row(
    client: Any,
    *,
    run_id: str,
    task_key: str,
    started_at: datetime,
    status: str,
    params: dict[str, Any],
    result: dict[str, Any],
    error: str,
) -> None:
    client.execute(
        "insert into mootdx_sync_runs values",
        [(
            run_id,
            task_key,
            started_at,
            _now(),
            status,
            json.dumps(params, ensure_ascii=False, default=str),
            json.dumps(result, ensure_ascii=False, default=str),
            error,
            "mootdx",
        )],
    )


insert_rows = _insert_rows


MOOTDX_HISTORY_TABLE_SQL = [
    """
    create table if not exists mootdx_history_backfill_runs (
        run_id String, status LowCardinality(String), started_at DateTime,
        finished_at Nullable(DateTime), universe_captured_at DateTime,
        include_beijing UInt8, include_st UInt8, universe_symbol_count UInt32,
        universe_content_hash String, server_pool_json String, params_json String,
        result_json String, error String, updated_at DateTime
    ) engine = ReplacingMergeTree(updated_at) order by run_id
    """,
    """
    create table if not exists mootdx_history_backfill_members (
        run_id String, symbol String, market UInt8, code String, name String,
        is_st UInt8, captured_at DateTime, raw_json String
    ) engine = MergeTree order by (run_id, symbol)
    """,
    """
    create table if not exists mootdx_history_backfill_progress (
        run_id String, symbol String, status LowCardinality(String), next_start UInt32,
        page_count UInt32, row_count UInt64, earliest_date Nullable(Date),
        latest_date Nullable(Date), attempt_count UInt16, last_server String,
        last_error String, updated_at DateTime
    ) engine = ReplacingMergeTree(updated_at) order by (run_id, symbol)
    """,
    """
    create table if not exists mootdx_stock_daily_history (
        symbol String, trade_date Date, open Float64, high Float64, low Float64,
        close Float64, volume UInt64, amount Float64, source LowCardinality(String),
        backfill_run_id String, ingested_at DateTime, raw_json String
    ) engine = ReplacingMergeTree(ingested_at)
    partition by toYYYYMM(trade_date)
    order by (symbol, trade_date)
    """,
]


def history_backfill_table_sql(
    tables: HistoryBackfillTables = DEFAULT_HISTORY_BACKFILL_TABLES,
    *,
    daily_partition: str = "toYYYYMM",
) -> list[str]:
    """Render the four isolated history DDL objects for an explicit namespace."""
    replacements = dict(zip(DEFAULT_HISTORY_BACKFILL_TABLES.names(), tables.names(), strict=True))
    rendered = [_replace_history_table_names(sql, replacements) for sql in MOOTDX_HISTORY_TABLE_SQL]
    return [sql.replace("toYYYYMM(trade_date)", f"{daily_partition}(trade_date)") for sql in rendered]


def _replace_history_table_names(sql: str, replacements: dict[str, str]) -> str:
    for source, target in replacements.items():
        sql = sql.replace(source, target)
    return sql


MOOTDX_TABLE_SQL = [
    """
    create table if not exists mootdx_ingestion_runs (
        ingest_seq UInt64,
        run_id String,
        task_key LowCardinality(String),
        started_at DateTime,
        finished_at Nullable(DateTime),
        status LowCardinality(String),
        row_count UInt64,
        error String,
        version UInt8
    )
    engine = ReplacingMergeTree(version)
    order by ingest_seq
    """,
    """
    create table if not exists mootdx_sync_runs (
        run_id String,
        task_key LowCardinality(String),
        started_at DateTime,
        finished_at DateTime,
        status LowCardinality(String),
        params_json String,
        result_json String,
        error String,
        source_version String
    )
    engine = MergeTree
    partition by toDate(started_at)
    order by (task_key, started_at, run_id)
    ttl started_at + interval 365 day delete
    """,
    """
    create table if not exists mootdx_stock_catalog (
        captured_at DateTime,
        market UInt8,
        symbol String,
        code String,
        name String,
        is_st UInt8,
        is_active UInt8 default 1,
        missing_catalog_runs UInt8 default 0,
        last_seen_at Nullable(DateTime),
        deactivated_at Nullable(DateTime),
        reactivated_at Nullable(DateTime),
        source LowCardinality(String),
        raw_json String
    )
    engine = ReplacingMergeTree(captured_at)
    partition by tuple()
    order by (symbol)
    ttl captured_at + interval 365 day delete
    """,
    """
    create table if not exists mootdx_catalog_change_events (
        event_at DateTime,
        symbol String,
        event_type LowCardinality(String),
        previous_json String,
        current_json String,
        run_id String,
        source LowCardinality(String)
    )
    engine = MergeTree
    partition by toYYYYMM(event_at)
    order by (event_at, symbol, event_type, run_id)
    ttl event_at + interval 1095 day delete
    """,
    """
    create table if not exists mootdx_quote_snapshots (
        snapshot_at DateTime,
        symbol String,
        price Float64,
        open Float64,
        prev_close Float64,
        high Float64,
        low Float64,
        volume UInt64,
        amount Float64,
        change_pct Float64,
        quote_time Nullable(DateTime),
        source LowCardinality(String),
        raw_json String
    )
    engine = MergeTree
    partition by toDate(snapshot_at)
    order by (snapshot_at, symbol)
    ttl snapshot_at + interval 180 day delete
    """,
    """
    create table if not exists mootdx_stock_kline (
        datetime DateTime,
        trade_date Date,
        frequency LowCardinality(String),
        symbol String,
        open Float64,
        high Float64,
        low Float64,
        close Float64,
        volume UInt64,
        amount Float64,
        source LowCardinality(String),
        ingested_at DateTime,
        raw_json String,
        ingest_seq UInt64 default 0
    )
    engine = ReplacingMergeTree(ingested_at)
    partition by (trade_date, frequency)
    order by (frequency, symbol, datetime)
    ttl trade_date + interval 1095 day delete
    """,
    """
    create table if not exists mootdx_symbol_data_status (
        symbol String,
        data_kind LowCardinality(String),
        status LowCardinality(String),
        reason LowCardinality(String),
        first_seen_at DateTime,
        last_checked_at DateTime,
        consecutive_failures UInt16,
        last_success_at Nullable(DateTime),
        source LowCardinality(String),
        raw_json String
    )
    engine = ReplacingMergeTree(last_checked_at)
    partition by data_kind
    order by (data_kind, symbol)
    ttl last_checked_at + interval 365 day delete
    """,
    """
    create table if not exists mootdx_daily_gap_verifications (
        verified_at DateTime,
        run_id String,
        symbol String,
        frequency LowCardinality(String),
        trade_date Date,
        verdict LowCardinality(String),
        source LowCardinality(String),
        details_json String
    )
    engine = ReplacingMergeTree(verified_at)
    partition by toYYYYMM(trade_date)
    order by (frequency, symbol, trade_date)
    ttl verified_at + interval 1095 day delete
    """,
    """
    create table if not exists mootdx_daily_gap_reviews (
        decided_at DateTime,
        request_id String,
        runner_run_id String,
        symbol String,
        start_date Date,
        end_date Date,
        decision LowCardinality(String),
        reason String
    )
    engine = MergeTree
    partition by toYYYYMM(decided_at)
    order by (symbol, start_date, end_date, decided_at, request_id)
    ttl decided_at + interval 1095 day delete
    """,
    """
    create table if not exists stock_universe_profiles (
        symbol String,
        as_of_date Date,
        computed_at DateTime,
        rule_version UInt32,
        market LowCardinality(String),
        is_st UInt8,
        list_date Nullable(Date),
        listing_age_days UInt32,
        catalog_valid UInt8,
        latest_daily_valid UInt8,
        recent_20d_bar_count UInt16,
        recent_20d_trading_days UInt16,
        recent_20d_avg_amount Float64,
        recent_20d_median_amount Float64,
        recent_20d_zero_volume_days UInt16,
        liquidity_qualified UInt8,
        liquidity_level LowCardinality(String),
        universe_eligible UInt8,
        exclusion_reasons Array(LowCardinality(String))
    )
    engine = ReplacingMergeTree(computed_at)
    order by symbol
    """,
    """
    create table if not exists mootdx_index_kline (
        datetime DateTime,
        trade_date Date,
        frequency LowCardinality(String),
        symbol String,
        open Float64,
        high Float64,
        low Float64,
        close Float64,
        volume UInt64,
        amount Float64,
        up_count Nullable(UInt32),
        down_count Nullable(UInt32),
        source LowCardinality(String),
        ingested_at DateTime,
        raw_json String
    )
    engine = ReplacingMergeTree(ingested_at)
    partition by (trade_date, frequency)
    order by (frequency, symbol, datetime)
    ttl trade_date + interval 1095 day delete
    """,
    """
    create table if not exists mootdx_xdxr_event_versions (
        ingest_seq UInt64,
        symbol String,
        event_date Date,
        category Int16,
        name String,
        fenhong Nullable(Float64),
        peigujia Nullable(Float64),
        songzhuangu Nullable(Float64),
        peigu Nullable(Float64),
        suogu Nullable(Float64),
        panqianliutong Nullable(Float64),
        panhouliutong Nullable(Float64),
        qianzongguben Nullable(Float64),
        houzongguben Nullable(Float64),
        content_hash String,
        raw_json String,
        observed_at DateTime,
        migration_baseline UInt8 default 0
    )
    engine = MergeTree
    partition by toYYYYMM(event_date)
    order by (symbol, event_date, category, ingest_seq)
    """,
    """
    create table if not exists mootdx_xdxr_symbol_observations (
        ingest_seq UInt64,
        symbol String,
        observed_at DateTime,
        status LowCardinality(String),
        event_count UInt32,
        event_set_hash String,
        request_ms Nullable(Float64),
        parse_ms Nullable(Float64),
        error String
    )
    engine = MergeTree
    partition by toYYYYMM(observed_at)
    order by (symbol, ingest_seq)
    """,
    """
    create table if not exists mootdx_xdxr_symbol_runs (
        run_id String,
        symbol String,
        requested_at DateTime,
        status LowCardinality(String),
        event_rows UInt32,
        request_ms Nullable(Float64),
        parse_ms Nullable(Float64),
        error String,
        raw_columns Array(String)
    )
    engine = ReplacingMergeTree(requested_at)
    order by (run_id, symbol)
    ttl requested_at + interval 365 day delete
    """,
    """
    create table if not exists mootdx_finance_snapshot (
        captured_at DateTime,
        symbol String,
        updated_date Nullable(Date),
        ipo_date Nullable(Date),
        industry String,
        liutongguben Float64,
        zongguben Float64,
        zongzichan Float64,
        jingzichan Float64,
        zhuyingshouru Float64,
        jinglirun Float64,
        meigujingzichan Float64,
        source LowCardinality(String),
        raw_json String
    )
    engine = ReplacingMergeTree(captured_at)
    partition by toDate(captured_at)
    order by (symbol, captured_at)
    ttl captured_at + interval 1095 day delete
    """,
    """
    create table if not exists mootdx_minutes (
        captured_at DateTime,
        trade_date Date,
        symbol String,
        source_method LowCardinality(String),
        row_index UInt16,
        price Float64,
        volume UInt64,
        raw_json String
    )
    engine = ReplacingMergeTree(captured_at)
    partition by trade_date
    order by (trade_date, symbol, source_method, row_index)
    ttl trade_date + interval 180 day delete
    """,
    """
    create table if not exists mootdx_transactions (
        captured_at DateTime,
        trade_date Nullable(Date),
        symbol String,
        source_method LowCardinality(String),
        row_index UInt32,
        price Float64,
        volume UInt64,
        amount Float64,
        raw_json String
    )
    engine = ReplacingMergeTree(captured_at)
    partition by toDate(captured_at)
    order by (symbol, source_method, captured_at, row_index)
    ttl captured_at + interval 180 day delete
    """,
    """
    create table if not exists mootdx_f10_catalog (
        captured_at DateTime,
        symbol String,
        title String,
        raw_json String
    )
    engine = ReplacingMergeTree(captured_at)
    partition by toDate(captured_at)
    order by (symbol, title, captured_at)
    ttl captured_at + interval 365 day delete
    """,
    """
    create table if not exists mootdx_f10_detail (
        captured_at DateTime,
        symbol String,
        title String,
        content String
    )
    engine = ReplacingMergeTree(captured_at)
    partition by toDate(captured_at)
    order by (symbol, title, captured_at)
    ttl captured_at + interval 365 day delete
    """,
    """
    create table if not exists mootdx_affair_files (
        captured_at DateTime,
        filename String,
        hash String,
        filesize UInt64,
        raw_json String
    )
    engine = ReplacingMergeTree(captured_at)
    partition by toDate(captured_at)
    order by (filename, captured_at)
    ttl captured_at + interval 365 day delete
    """,
]


MOOTDX_XDXR_CURRENT_VIEW_SQL = """
create view if not exists mootdx_xdxr_current as
select
    symbol,
    event_date,
    category,
    tupleElement(event_version, 6) as name,
    tupleElement(event_version, 1) as fenhong,
    tupleElement(event_version, 2) as peigujia,
    tupleElement(event_version, 3) as songzhuangu,
    tupleElement(event_version, 4) as peigu,
    tupleElement(event_version, 5) as suogu,
    tupleElement(event_version, 7) as panqianliutong,
    tupleElement(event_version, 8) as panhouliutong,
    tupleElement(event_version, 9) as qianzongguben,
    tupleElement(event_version, 10) as houzongguben,
    tupleElement(event_version, 11) as content_hash,
    tupleElement(event_version, 12) as raw_json,
    tupleElement(event_version, 13) as observed_at,
    tupleElement(event_version, 14) as ingest_seq
from (
    select
        version.symbol as symbol,
        version.event_date as event_date,
        version.category as category,
        argMax(
            tuple(
                version.fenhong, version.peigujia, version.songzhuangu, version.peigu, version.suogu,
                version.name, version.panqianliutong, version.panhouliutong,
                version.qianzongguben, version.houzongguben, version.content_hash,
                version.raw_json, version.observed_at, version.ingest_seq
            ),
            version.ingest_seq
        ) as event_version
    from mootdx_xdxr_event_versions as version
    inner join (
        select ingest_seq from mootdx_ingestion_runs final where status = 'succeeded'
    ) as ingestion on version.ingest_seq = ingestion.ingest_seq
    group by version.symbol, version.event_date, version.category
)
"""

MOOTDX_DAILY_XDXR_EVENTS_VIEW_SQL = """
create or replace view mootdx_daily_xdxr_events_view as
select
    k.datetime,
    k.trade_date,
    k.frequency,
    k.symbol,
    k.open,
    k.high,
    k.low,
    k.close,
    k.volume,
    k.amount,
    k.source,
    k.ingested_at,
    if(ifNull(e.event_count, 0) > 0, 1, 0) as has_xdxr_event,
    ifNull(e.event_count, 0) as xdxr_event_count,
    ifNull(e.price_adjustment_event_count, 0) as price_adjustment_event_count,
    if(ifNull(e.price_adjustment_event_count, 0) > 0, 1, 0) as has_price_adjustment_event,
    ifNull(e.event_categories, []) as event_categories,
    ifNull(e.event_names, []) as event_names,
    ifNull(e.fenhong_sum, 0.0) as fenhong_sum,
    ifNull(e.songzhuangu_sum, 0.0) as songzhuangu_sum,
    ifNull(e.peigu_sum, 0.0) as peigu_sum
from
    (select * from mootdx_stock_kline final where frequency = 'daily') as k
left join
    (
        select
            symbol,
            event_date,
            count() as event_count,
            countIf(category = 1) as price_adjustment_event_count,
            groupUniqArray(category) as event_categories,
            groupUniqArray(name) as event_names,
            sum(ifNull(fenhong, 0.0)) as fenhong_sum,
            sum(ifNull(songzhuangu, 0.0)) as songzhuangu_sum,
            sum(ifNull(peigu, 0.0)) as peigu_sum
        from mootdx_xdxr_current
        group by symbol, event_date
    ) as e
on k.symbol = e.symbol and k.trade_date = e.event_date
"""
