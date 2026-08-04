# Mootdx History Backfill Performance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reuse worker connections, balance a 12-worker history backfill across healthy servers, batch ClickHouse writes, and run an isolated 1,000-stock live benchmark.

**Architecture:** Add a small worker-source pool in the history workflow that owns a persistent source per worker and rotates only after a request exception. Add a queue-backed writer that commits row batches before the corresponding checkpoints. Parameterize history storage by four explicit table names, then expose a benchmark script that recreates only its fixed temporary namespace.

**Tech Stack:** Python 3.13, pandas, mootdx, ClickHouse, pytest, uv.

---

### Task 1: Test and add persistent worker sources

**Files:**
- Modify: `src/data/mootdx_history_backfill.py`
- Modify: `tests/test_data/test_mootdx_history_backfill.py`

- [ ] **Step 1: Write failing tests** for a worker using one source through consecutive successful pages, rotating to the next pool index only after a failed page, and mapping the first twelve slots to twelve unique pool indices.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_mootdx_history_backfill.py` and confirm the new tests fail because every request currently calls `source_factory`.
- [ ] **Step 3: Implement** `WorkerSourcePool` with `source_for(slot)` and `rotate(slot)`, and make retries use the rotated persistent source without moving the page offset.
- [ ] **Step 4: Re-run** `uv run pytest -q tests/test_data/test_mootdx_history_backfill.py` and confirm it passes.

### Task 2: Test and add a queue-backed batch writer

**Files:**
- Modify: `src/data/mootdx_history_backfill.py`
- Modify: `tests/test_data/test_mootdx_history_backfill.py`

- [ ] **Step 1: Write failing tests** that submit two history pages and assert one bulk history insert precedes their durable checkpoints.
- [ ] **Step 2: Run** the focused writer test and confirm failure because the workflow inserts each page under a shared lock.
- [ ] **Step 3: Implement** a bounded queue and writer thread that groups up to 16 pages, inserts all rows first, writes their checkpoint rows second, and sends an acknowledgement/error back to each waiting worker.
- [ ] **Step 4: Re-run** the focused and full history-backfill tests.

### Task 3: Support an explicit benchmark table namespace

**Files:**
- Modify: `src/data/mootdx_sync/clickhouse.py`
- Modify: `tests/test_data/test_mootdx_clickhouse_sync.py`
- Modify: `docs/database-data-dictionary-2026-07-22.md`

- [ ] **Step 1: Write failing tests** for generating four named history DDL objects from an explicit namespace and dropping only the four benchmark names.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_mootdx_clickhouse_sync.py` and confirm failure on missing namespace APIs.
- [ ] **Step 3: Implement** `HistoryBackfillTables`, namespace-aware DDL/insert targets, and `recreate_mootdx_history_benchmark_tables` with exact table names.
- [ ] **Step 4: Document** the benchmark objects as disposable and separate from production history tables.
- [ ] **Step 5: Re-run** the ClickHouse tests.

### Task 4: Add the 1,000-stock benchmark command

**Files:**
- Create: `scripts/benchmark_mootdx_daily_history.py`
- Create: `tests/test_data/test_mootdx_history_benchmark_cli.py`
- Modify: `src/data/mootdx_history_backfill.py`

- [ ] **Step 1: Write failing CLI tests** for default `--limit 1000`, default `--workers 12`, `--recreate-tables`, and JSON metric output.
- [ ] **Step 2: Run** the new CLI tests and confirm failure because the script is absent.
- [ ] **Step 3: Implement** the command: read the healthy pool, require at least twelve servers, recreate only the benchmark namespace, run the common workflow, and calculate elapsed/page/row/retry metrics from its run audit.
- [ ] **Step 4: Re-run** the CLI and workflow tests.

### Task 5: Run and audit the live benchmark

**Files:**
- No production-code changes required.

- [ ] **Step 1: Run** `uv run python scripts/benchmark_mootdx_daily_history.py --limit 1000 --workers 12 --recreate-tables`.
- [ ] **Step 2: Query** benchmark run/member/progress/history tables to verify terminal coverage, zero failures, row-count reconciliation, unique `(symbol, trade_date)`, and valid OHLC.
- [ ] **Step 3: Run** all targeted tests, `git diff --check`, and inspect `git status --short`.
- [ ] **Step 4: Commit** implementation, tests, documentation, and this plan; exclude `runtime/`.
