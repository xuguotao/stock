# Mootdx Runner Contract Guard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `subagent-driven-development` (recommended) or `executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prevent a stale Mootdx daily-sync runner from silently attempting an obsolete `mootdx_stock_kline` write shape, preserve failed-run audit records, and retain an explicit, operator-controlled repair path.

**Architecture:** The raw-table writer owns a named 14-column contract and validates every row before it reaches ClickHouse. The data-ops runner starts an auditable run first, then asks its repository to verify the live daily-kline schema before calling a Mootdx daily handler; incompatibility is therefore recorded as a failed task run rather than consumed as success. The quality API remains read-only and uses the existing durable `mootdx_daily_gap_repair` manual-request path for targeted repair.

**Tech Stack:** Python, pytest, ClickHouse SQL, FastAPI quality API, existing data-ops repository/runner.

---

### Task 1: Lock the 14-column raw-write contract

**Files:**

- Modify: `src/data/mootdx_sync/clickhouse.py`
- Test: `tests/test_data/test_mootdx_clickhouse_sync.py`

- [x] Add a failing test double that represents a 14-column `mootdx_stock_kline` and submits a legacy 13-value row; assert the error includes the table, expected count, actual count, and `ingest_seq`.
- [x] Run that test and confirm it fails before the guard exists.
- [x] Define the ordered column tuple/version and validate each raw row before batching; keep the explicit 14-column insert SQL and append-only `ingest_seq` semantics.
- [x] Re-run the focused test and confirm it passes.

### Task 2: Fail an auditable data-ops run before an incompatible daily handler consumes work

**Files:**

- Modify: `src/data/mootdx_sync/clickhouse.py`
- Modify: `src/data_ops/repository.py`
- Modify: `src/data_ops/runner.py`
- Test: `tests/test_data_ops/test_runner.py`

- [x] Add a failing runner test where the repository reports a 13-column live schema for a daily Mootdx task; assert the handler is not called, `data_ops_task_runs` is failed, and the heartbeat carries the contract fingerprint.
- [x] Run it and confirm it fails before the runner invokes the compatibility check.
- [x] Add a live-schema assertion for the named 14 columns, expose it through the data-ops repository, and call it after `start_run` but before the handler for daily/repair task keys.
- [x] Re-run the focused runner test and confirm it passes.

### Task 3: Prove failure audit and targeted repair remain truthful

**Files:**

- Modify: `tests/test_data/test_mootdx_clickhouse_sync.py`
- Modify: `tests/test_data_ops/test_runner.py`
- Test: `tests/test_web/test_mootdx_quality.py`

- [x] Extend the old-protocol test double so a 13-value daily insert fails while `mootdx_sync_runs` and `mootdx_ingestion_runs` remain writable.
- [x] Assert the runner converts the returned Mootdx failure into `data_ops_task_runs=failed` without calling it success.
- [x] Re-run the existing quality/manual-request tests to prove an observed date gap remains visible and can create `mootdx_daily_gap_repair`.

### Task 4: Document rollout and compensation boundary

**Files:**

- Modify: `docs/data_ops_runner_deployment.md`
- Modify: `docs/notes/mootdx-data-source.md`

- [x] Document the 14-column contract and runtime preflight.
- [x] Require a stop-runner lifecycle gate plus coordinated restart of every maintenance runner after release; do not restart it in this task.
- [x] Document read-only verification, the targeted manual repair command/request, and why automatic historical replay is intentionally excluded.

### Task 5: Verify and commit

**Files:** all files above.

- [x] Run focused Mootdx sync, data-ops handler/runner, and quality API tests.
- [x] Run `git diff --check`, inspect status, and commit the verified change without pushing or deploying.
