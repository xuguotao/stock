# Mootdx History V2 Benchmark Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure yearly-partitioned storage and vectorized history-row construction against the existing 1,000-stock baseline.

**Architecture:** Add a second fixed disposable history-table namespace whose daily rows partition by year. Parameterize the benchmark CLI by namespace, use a vectorized row constructor in the common workflow, and preserve run/member/progress recovery semantics.

**Tech Stack:** Python 3.13, pandas, mootdx, ClickHouse, pytest, uv.

---

### Task 1: Test and add the v2 benchmark namespace

**Files:**
- Modify: `src/data/mootdx_sync/clickhouse.py`
- Modify: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [ ] **Step 1: Write a failing test** requiring `BENCHMARK_V2_HISTORY_BACKFILL_TABLES.daily_history` to use `partition by toYYYY(trade_date)` and requiring recreation to drop only `mootdx_history_benchmark_v2_*` names.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_mootdx_clickhouse_sync.py -k benchmark_v2` and confirm it fails for a missing namespace.
- [ ] **Step 3: Implement** the four v2 names, a DDL renderer with yearly daily-history partitioning, and an exact v2 recreate helper.
- [ ] **Step 4: Re-run** the focused ClickHouse test and confirm it passes.

### Task 2: Test and vectorize history-row construction

**Files:**
- Modify: `src/data/mootdx_history_backfill.py`
- Modify: `tests/test_data/test_mootdx_history_backfill.py`

- [ ] **Step 1: Write a failing test** requiring `history_rows(frame, run_id, ingested_at)` to return the same row tuples in frame order without calling `DataFrame.iterrows`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_mootdx_history_backfill.py -k history_rows` and confirm the helper is absent.
- [ ] **Step 3: Implement** `history_rows` with `DataFrame.itertuples(index=False)` and replace the page-level `iterrows` call.
- [ ] **Step 4: Re-run** the focused and complete history-backfill tests.

### Task 3: Add and run the controlled v2 command

**Files:**
- Modify: `scripts/benchmark_mootdx_daily_history.py`
- Modify: `tests/test_data/test_mootdx_history_benchmark_cli.py`

- [ ] **Step 1: Write a failing test** for `--variant v2` selecting the v2 table namespace.
- [ ] **Step 2: Run** the benchmark CLI tests and confirm failure on the absent option.
- [ ] **Step 3: Implement** `--variant {v1,v2}`, choose the corresponding recreate helper and table names, and include variant plus active part/partition metrics in JSON output.
- [ ] **Step 4: Re-run** targeted tests, then run `uv run python scripts/benchmark_mootdx_daily_history.py --variant v2 --limit 1000 --workers 12 --recreate-tables`.

### Task 4: Audit and compare results

**Files:**
- Modify: `docs/database-data-dictionary-2026-07-22.md`

- [ ] **Step 1: Query** the v2 audit tables for 1,000 terminal members, zero failures, progress/data reconciliation, unique keys, valid OHLC, elapsed time, rate, part count, and partition count.
- [ ] **Step 2: Document** the disposable v2 benchmark namespace.
- [ ] **Step 3: Run** targeted tests and `git diff --check`.
- [ ] **Step 4: Commit** code, tests, docs, and this plan, excluding `runtime/`.
