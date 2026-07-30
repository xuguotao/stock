# Mootdx Daily Timing and Heartbeat Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reduce durable progress-heartbeat writes during a Mootdx daily run and expose phase timings in its existing diagnostics.

**Architecture:** The runner will throttle only durable progress callbacks by a monotonic interval while always allowing the first and terminal update. The daily K-line flow will aggregate fetch, normalization, callback, insert, and partition-optimization timings into `diagnostics.stock_kline_daily.timings`; no schema or result API changes are needed.

**Tech Stack:** Python, pytest, ClickHouse existing JSON audit fields.

---

### Task 1: Throttle runner progress heartbeats

**Files:**
- Modify: `src/data_ops/runner.py`
- Test: `tests/test_data_ops/test_runner.py`

- [ ] Add a failing test using an injected monotonic clock which sends several intermediate reports before the interval and a terminal report, asserting that only the first, interval-eligible, and terminal reports write durable heartbeats.
- [ ] Add `progress_heartbeat_interval_seconds` to `DataOpsRunnerConfig` (default `5.0`) and make `_progress_callback` retain its last durable-write monotonic time. Always persist `percent >= 90`; otherwise persist the first update and updates at or after the interval.
- [ ] Run the focused runner test and then its test module.

### Task 2: Record daily phase timings

**Files:**
- Modify: `src/data/mootdx_sync/kline.py`
- Modify: `src/data/mootdx_sync/orchestrator.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [ ] Add a failing daily-sync test asserting `fetch_seconds`, `fetch_calls`, `normalize_seconds`, `progress_seconds`, `progress_calls`, `insert_seconds`, and `optimize_seconds` exist under `diagnostics.stock_kline_daily.timings` and are non-negative.
- [ ] Time the per-symbol source call, frame normalization/filtering, and progress callback in `kline.py`; time stock-Kline insert and partition optimization in `orchestrator.py`. Round stored seconds to milliseconds and preserve all existing diagnostic fields.
- [ ] Run the focused test and the relevant source/data-ops suites.

### Task 3: Verify and compare one authorized same-day reconciliation

**Files:**
- No source changes.

- [ ] Run `git diff --check` and all relevant pytest modules.
- [ ] Deploy the committed code to the already-authorized maintenance runner, trigger only today’s `mootdx_daily_kline_reconcile`, wait for the terminal audit, and compare elapsed time, heartbeat count, source health selection, coverage, and phase timings with run `cfab815f29bc41a98471af3d21b76c27` (669.764 seconds).
