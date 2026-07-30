# Mootdx Daily Fallback Decoupling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep Baostock out of daily Mootdx primary sync and make durable verification and repair tasks perform the only Baostock reads and writes.

**Architecture:** Primary `stock_kline_daily` writes only valid Mootdx rows and records unresolved candidates. Durable verify opens one Baostock session for a batch and writes evidence only. Durable repair requires complete `available` evidence, opens one session, writes Baostock rows with the existing 14-column contract, and preserves normal task and ingestion audits.

**Tech Stack:** Python 3.13, pandas, ClickHouse, pytest, data_ops durable manual requests.

---

### Task 1: Add a task-scoped Baostock session API

**Files:**
- Modify: `src/data/baostock_source.py`
- Test: `tests/test_data/test_baostock_source.py`

- [ ] Write a failing test where two `session.fetch_daily_bars()` calls inside `with source.daily_session()` assert exactly one login and one logout; add an exception-path test that still asserts one logout.
- [ ] Run `pytest -q tests/test_data/test_baostock_source.py -k daily_session` and verify RED because `daily_session` is absent.
- [ ] Add `BaostockSource.daily_session()` as a context manager. It logs in once, yields a query-only session object, and logs out in `finally`; keep `fetch_daily_bars()` source-compatible by using a one-call session.
- [ ] Re-run the focused test and verify GREEN.

### Task 2: Make daily primary sync Mootdx-only

**Files:**
- Modify: `src/data/mootdx_sync/kline.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [ ] Replace `test_daily_sync_backfills_mootdx_miss_from_baostock` with a failing test that passes an exploding Baostock double and asserts an empty Mootdx result leaves one unresolved/empty candidate without invoking Baostock.
- [ ] Run `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py -k 'daily_sync_does_not_call_baostock'` and verify RED.
- [ ] In `_daily_kline_rows`, retain Mootdx offsets, valid-row filtering, per-symbol failure diagnostics and existing writes; after exhausted empty offsets, record an unresolved candidate without calling `_verify_baostock_daily`, writing gap evidence, or converting it to `no_data`.
- [ ] Run `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py -k 'daily_sync or stock_kline_daily'` and verify GREEN.

### Task 3: Reuse one Baostock session for durable verification

**Files:**
- Modify: `src/data/mootdx_sync/kline.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [ ] Write a failing two-item `verify_mootdx_daily_gaps()` test using a recording session double; assert one login/logout, two per-symbol verdicts, and no K-line insert.
- [ ] Run `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py -k 'verify_daily_gaps_reuses_one_baostock_session'` and verify RED.
- [ ] Add a narrow session adapter that uses `daily_session()` for production Baostock while preserving injected test doubles exposing only `fetch_daily_bars`; run every item in that session and preserve per-item `error` verdicts.
- [ ] Re-run `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py -k 'verify_mootdx_daily_gaps or verify_daily_gaps'` and verify GREEN.

### Task 4: Make durable repair evidence-gated and Baostock-only

**Files:**
- Modify: `src/data/mootdx_sync/kline.py`
- Modify: `src/data_ops/handlers.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`
- Test: `tests/test_data_ops/test_handlers.py`

- [ ] Write failing tests proving repair: rejects any date without latest `available` evidence before a write; uses one session for two items; writes only Baostock rows with the 14-column helper when evidence is complete.
- [ ] Run `pytest -q tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py -k 'daily_gap_repair or repair_mootdx_daily_gaps'` and verify RED.
- [ ] Add `repair_mootdx_daily_gaps(items, client, baostock_source, progress)` in `kline.py`. It reads latest verdicts, requires coverage for every requested `trade_date`, fetches approved ranges in one session, filters tradable bars, allocates ingestion sequence, writes `source='baostock'` rows through `_insert_rows`, and writes sync/ingestion audits.
- [ ] Change `run_mootdx_daily_gap_repair()` to call the dedicated service rather than generic `sync_mootdx_offline_data`; retain runner-provided request ID, run ID, heartbeat and terminal lifecycle.
- [ ] Re-run the focused repair tests and verify GREEN.

### Task 5: Update docs and verify the complete change

**Files:**
- Modify: `docs/notes/mootdx-data-source.md`
- Modify: `docs/data_ops_runner_deployment.md`
- Test: `tests/test_data/test_baostock_source.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`
- Test: `tests/test_data_ops/test_handlers.py`
- Test: `tests/test_data_ops/test_runner.py`

- [ ] Document the three task boundaries: primary Mootdx-only, verify evidence-only, repair evidence-gated Baostock write.
- [ ] Run `pytest -q tests/test_data/test_baostock_source.py tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data_ops/test_handlers.py tests/test_data_ops/test_runner.py`.
- [ ] Run `git diff --check` and require exit code 0.

### Task 6: Production release gate (not part of local implementation)

**Files:** None.

- [ ] Wait for current maintenance work to have a terminal audit record; preserve all pending requests.
- [ ] Obtain separate authorization before deployment or maintenance-runner restart.
- [ ] After a controlled restart, run the live `assert_mootdx_kline_write_contract()` check before queued repair consumption.
