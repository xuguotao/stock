# Mootdx History V2 Benchmark Design

## Goal

Measure the remaining history-backfill performance opportunities without
changing production history tables or data.

## Controlled Comparison

The existing successful benchmark run `51de220b954e4dd39df3ccdbdc9aa4d0` is
the baseline: 1,000 frozen current-A-share members, 12 workers, 4,899,415
daily rows, and 471 seconds elapsed.

The v2 run uses the same 1,000-member source ordering, 12 workers, page size,
retry policy, health-pool selection, validation, and result checks.  It changes
only two local/persistence details:

- `mootdx_history_benchmark_v2_daily_history` partitions by calendar year
  rather than month.
- DataFrame rows are converted with `itertuples()` rather than `iterrows()`.

## Isolation

The four exact disposable tables are `mootdx_history_benchmark_v2_runs`,
`mootdx_history_benchmark_v2_members`,
`mootdx_history_benchmark_v2_progress`, and
`mootdx_history_benchmark_v2_daily_history`.  The benchmark command may drop
and recreate only those four names.  It never writes to either production
history tables or the v1 benchmark tables.

## Acceptance

A valid v2 result requires 1,000 terminal member rows, zero failures, matching
progress and daily-row counts for every completed symbol, no duplicate
`(symbol, trade_date)` key, and valid OHLC constraints.  Report elapsed time,
pages/second, rows/second, attempts/retries, active part count, and distinct
partition count next to v1.
