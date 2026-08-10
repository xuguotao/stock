# Baostock Catalog Backfill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a manual, resumable, idempotent backfill command for daily Baostock security-catalog snapshots.

**Architecture:** Keep raw catalog conversion in the existing Baostock boundary. Add dedicated ClickHouse DDL and migration helpers for versioned catalog snapshots and durable backfill audit/progress. A new workflow reuses one SDK session, writes bounded batches, and resumes by durable date checkpoints; the CLI only parses controls and invokes the workflow.

**Tech Stack:** Python 3.13, Baostock 0.9.3, ClickHouse, pytest, argparse.

---

### Task 1: Versioned catalog DDL and migration

**Files:**
- Modify: `src/data/baostock/clickhouse.py`
- Modify: `tests/test_data/test_baostock_clickhouse.py`
- Modify: `docs/baostock-data-dictionary.md`

- [ ] **Step 1: Write failing tests** for catalog DDL containing `snapshot_version UInt64`, `ReplacingMergeTree(snapshot_version)`, `(as_of_date, symbol)` ordering, and a migration that backs up then replaces the current table.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_baostock_clickhouse.py` and confirm the new tests fail because the catalog helpers do not exist.
- [ ] **Step 3: Implement** `CATALOG_COLUMNS`, `ensure_baostock_catalog_backfill_tables`, `assert_baostock_catalog_table_contract`, and `migrate_stock_catalog_to_versioned_table`. The migration must refuse existing backup/replacement names, copy each business key with `argMax(..., observed_at)`, verify `count() = uniqExact(tuple(as_of_date, symbol))`, then rename old and replacement tables.
- [ ] **Step 4: Re-run** `uv run pytest -q tests/test_data/test_baostock_clickhouse.py` and confirm it passes.
- [ ] **Step 5: Update** the data dictionary to describe versioned latest-snapshot semantics and the two audit tables.

### Task 2: Backfill workflow

**Files:**
- Create: `src/data/baostock/catalog_backfill.py`
- Create: `tests/test_data/test_baostock_catalog_backfill.py`

- [ ] **Step 1: Write failing tests** for selecting only calendar trading days, skipping dates already present under `FINAL`, retaining one SDK session, batched inserts with per-date progress, and a second execution making no source calls.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_baostock_catalog_backfill.py` and confirm it fails because the module is absent.
- [ ] **Step 3: Implement** `run_stock_catalog_backfill` with injected ClickHouse client, Baostock client, clock, and sleeper. On new runs create a run audit row and bounded date-progress rows; on resume validate dates and version from its run audit. Query `baostock_trade_dates FINAL`; use catalog `FINAL` to skip existing dates unless refreshing. Reuse one `BaostockClient.session()`, retry a date up to `max_attempts`, flush catalog rows and progress every `batch_size`, and mark the run terminal only after every target date is terminal.
- [ ] **Step 4: Re-run** `uv run pytest -q tests/test_data/test_baostock_catalog_backfill.py` and confirm it passes.
- [ ] **Step 5: Add failing tests** for resuming only failed dates and for refresh rows replacing old visible rows by `snapshot_version`; implement the minimal query/writer changes; re-run the test file.

### Task 3: Manual CLI

**Files:**
- Create: `scripts/backfill_baostock_stock_catalog.py`
- Create: `tests/test_data/test_baostock_catalog_backfill_cli.py`

- [ ] **Step 1: Write failing tests** for required `--start-date`, optional `--end-date`, `--resume`, `--refresh-existing`, bounded `--batch-size`, bounded `--max-attempts`, and read-only `--help`.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_baostock_catalog_backfill_cli.py` and confirm it fails because the script is absent.
- [ ] **Step 3: Implement** argument parsing, default end-date discovery from the stored trade calendar, JSON result output, and non-zero process exit for failed runs. `--dry-run` must calculate and print the range without creating tables, logging in, or writing data.
- [ ] **Step 4: Re-run** `uv run pytest -q tests/test_data/test_baostock_catalog_backfill_cli.py` and confirm it passes.

### Task 4: Integration verification and documentation

**Files:**
- Modify: `docs/notes/baostock-data-source.md`
- Modify: `docs/superpowers/specs/2026-08-05-baostock-raw-data-source-design.md`

- [ ] **Step 1: Add** a manual operation section with migration preconditions, dry-run example, start/end/resume examples, and `FINAL` verification SQL.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_baostock_client.py tests/test_data/test_baostock_metadata.py tests/test_data/test_baostock_clickhouse.py tests/test_data/test_baostock_catalog_backfill.py tests/test_data/test_baostock_catalog_backfill_cli.py tests/test_data_ops/test_baostock_tasks.py`.
- [ ] **Step 3: Run** `uv run python scripts/backfill_baostock_stock_catalog.py --help`, `git diff --check`, and inspect `git status --short`.
