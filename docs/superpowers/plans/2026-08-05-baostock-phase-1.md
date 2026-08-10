# Baostock Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement manual, append-only Baostock ingestion for trade dates, catalog snapshots, and stock basics with per-run audits.

**Architecture:** Domain collectors transform only Baostock rows. One orchestration function owns a session and `baostock_ingestion_runs`; ClickHouse helpers own the three raw-table contracts and explicit inserts. Data-ops handlers validate input then invoke only the matching collector.

**Tech Stack:** Python, pytest, Baostock SDK seam, ClickHouse driver seam.

---

### Task 1: Raw-table DDL and writer contracts

**Files:** `src/data/baostock/clickhouse.py`, `tests/test_data/test_baostock_clickhouse.py`

- [ ] Write failing tests for all three idempotent DDLs, required-column contracts, and named-column append inserts.
- [ ] Run `uv run pytest tests/test_data/test_baostock_clickhouse.py -q` and confirm the missing contract failure.
- [ ] Add the three DDLs and row writers; preserve `raw_json`, `run_id`, `observed_at`, and `ingested_at`.
- [ ] Re-run the focused tests.

### Task 2: Collectors and run audit

**Files:** `src/data/baostock/trade_dates.py`, `src/data/baostock/stock_catalog.py`, `src/data/baostock/stock_basic.py`, `tests/test_data/test_baostock_metadata.py`

- [ ] Write failing tests for date bounds, raw row preservation, snapshot coexistence, explicit symbol/catalog modes, empty results, and per-symbol error continuation.
- [ ] Run `uv run pytest tests/test_data/test_baostock_metadata.py -q` and confirm missing-module failure.
- [ ] Implement collectors and a single-run orchestration seam that writes a starting and terminal `baostock_ingestion_runs` audit row.
- [ ] Re-run focused tests.

### Task 3: Wire handlers and runner audit

**Files:** `src/data_ops/handlers.py`, `src/data_ops/baostock_tasks.py`, `tests/test_data_ops/test_baostock_tasks.py`

- [ ] Write failing tests showing handlers pass only validated params and propagate runner/request IDs to the domain runner.
- [ ] Run `uv run pytest tests/test_data_ops/test_baostock_tasks.py -q` and confirm failure.
- [ ] Inject the domain runner into `build_default_handlers`; no source access from the web process.
- [ ] Re-run focused tests.

### Task 4: Verify and record completion

- [ ] Run `uv run pytest tests/test_data/test_baostock_source.py tests/test_data/test_baostock_client.py tests/test_data/test_baostock_clickhouse.py tests/test_data/test_baostock_metadata.py tests/test_data_ops -q`.
- [ ] Run `git diff --check` for task files; do not change unrelated working-tree files.
- [ ] Mark B4–B6 complete in the design only after the focused verification passes.
