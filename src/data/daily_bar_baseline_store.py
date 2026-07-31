"""ClickHouse storage for the isolated dual-source daily-bar baseline."""

from __future__ import annotations

from typing import Any


BASELINE_TABLE_SQL = (
    """create table if not exists daily_bar_baseline_runs (
        baseline_run_id String, mode LowCardinality(String), status LowCardinality(String),
        symbols Array(String), start_date Date, end_date Date, result_json String,
        started_at DateTime, finished_at Nullable(DateTime), error String
    ) engine = MergeTree partition by toYYYYMM(started_at) order by (baseline_run_id, started_at)""",
    """create table if not exists daily_bar_baseline_requests (
        baseline_run_id String, source_request_id String, source LowCardinality(String), symbol String,
        start_date Date, end_date Date, shard_key String, status LowCardinality(String), row_count UInt32,
        request_ms UInt32, server String, paging_json String, error String, started_at DateTime, finished_at Nullable(DateTime)
    ) engine = MergeTree partition by toYYYYMM(started_at) order by (baseline_run_id, source, shard_key, symbol, source_request_id)""",
    """create table if not exists mootdx_daily_bars_stage (
        baseline_run_id String, source_request_id String, symbol String, trade_date Date,
        open Float64, high Float64, low Float64, close Float64, raw_volume UInt64, raw_amount Float64,
        normalized_volume_shares UInt64, raw_json String, captured_at DateTime
    ) engine = MergeTree partition by toYYYYMM(trade_date) order by (baseline_run_id, symbol, trade_date, source_request_id)""",
    """create table if not exists baostock_daily_bars_stage (
        baseline_run_id String, source_request_id String, symbol String, trade_date Date,
        open Float64, high Float64, low Float64, close Float64, raw_volume UInt64, raw_amount Float64,
        normalized_volume_shares UInt64, tradestatus UInt8, is_st UInt8, raw_json String, captured_at DateTime
    ) engine = MergeTree partition by toYYYYMM(trade_date) order by (baseline_run_id, symbol, trade_date, source_request_id)""",
    """create table if not exists daily_bar_comparison_stage (
        baseline_run_id String, symbol String, trade_date Date, category LowCardinality(String),
        mootdx_request_id Nullable(String), baostock_request_id Nullable(String),
        tolerance_rule_version String, created_at DateTime
    ) engine = MergeTree partition by toYYYYMM(trade_date) order by (baseline_run_id, symbol, trade_date, created_at)""",
)


def ensure_daily_bar_baseline_tables(client: Any) -> None:
    for sql in BASELINE_TABLE_SQL:
        client.execute(sql)
