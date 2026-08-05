# Baostock Trade Calendar Deduplication Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `baostock_trade_dates` a one-row-per-date calendar with an auditable migration and yearly-range ingestion.

**Architecture:** The calendar table is the sole exception to the append-only raw-table rule. It uses `ReplacingMergeTree(observed_at)` ordered by `calendar_date`; the runner optimizes after each calendar sync so ordinary reads observe one physical row per date. A migration builds a deduplicated replacement table, retains the old table under a timestamped backup name, then swaps names after validation.

**Tech Stack:** Python, ClickHouse, Baostock SDK seam, pytest.

---

### Task 1: Assert the calendar table's single-date storage contract

**Files:** `tests/test_data/test_baostock_clickhouse.py`, `src/data/baostock/clickhouse.py`

- [x] Write a failing test requiring `ReplacingMergeTree(observed_at)`, `ORDER BY calendar_date`, and `OPTIMIZE TABLE baostock_trade_dates FINAL`.
- [x] Run `uv run pytest tests/test_data/test_baostock_clickhouse.py -q` and confirm failure against the old append-only DDL.
- [x] Implement the calendar-specific DDL and `deduplicate_trade_dates` writer helper.
- [x] Re-run the focused test.

### Task 2: Make date-range ingestion year-bounded and finish deduplication

**Files:** `tests/test_data/test_baostock_metadata.py`, `src/data/baostock/ingestion.py`

- [x] Write a failing test showing a cross-year request calls Baostock once per calendar year and optimizes after inserts.
- [x] Run `uv run pytest tests/test_data/test_baostock_metadata.py -q` and confirm the old single-query behavior fails.
- [x] Implement inclusive yearly chunking and one final calendar optimization; retain the existing run audit result shape.
- [x] Re-run the focused test.

### Task 3: Add a safe migration and document the operational boundary

**Files:** `tests/test_data/test_baostock_clickhouse.py`, `src/data/baostock/clickhouse.py`, `docs/baostock-data-dictionary.md`, `docs/notes/baostock-data-source.md`

- [x] Write a failing test for the ordered create/copy/validate/rename migration statements.
- [x] Implement `migrate_trade_dates_to_deduplicated_table`, preserving the old table as a caller-supplied backup and rejecting an existing backup name.
- [x] Document the calendar's upsert semantics, source-published future boundary, historical start date, migration command, and read-only acceptance queries.
- [x] Run the focused tests.

### Task 4: Verify and perform the authorized database migration/backfill

**Files:** no additional files

- [x] Run `uv run pytest tests/test_data/test_baostock_clickhouse.py tests/test_data/test_baostock_metadata.py tests/test_data/test_baostock_client.py tests/test_data_ops/test_baostock_tasks.py -q` and `git diff --check -- <task files>`.
- [x] Run the migration with a timestamped backup table; verify `count() = uniqExact(calendar_date)` using a read-only query.
- [x] Run the manual task for `1990-12-19` through the last source-published date (`2026-12-31` at verification time), then re-run the duplicate and min/max coverage checks.
- [x] Commit only task files; leave existing `docs/todo.md`, database-audit note, and `runtime/` untouched.
