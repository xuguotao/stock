# Mootdx Maximum Daily-History Backfill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a manual, resumable Mootdx job that captures the current full A-share universe and backfills every daily-bar page that Mootdx exposes.

**Architecture:** Keep source pagination in `MootdxSource`; keep the long-running checkpoint, retry, and database workflow in a dedicated history-backfill module; expose it through a manual script. Store the frozen run universe, per-symbol progress, run audit, and historical bars in new ClickHouse objects, leaving the incremental daily table unchanged.

**Tech Stack:** Python 3.13, pandas, mootdx, ClickHouse, pytest, uv.

---

### Task 1: Add the page-level source contract

**Files:**
- Modify: `src/data/mootdx_source.py`
- Modify: `tests/test_data/test_mootdx_source.py`

- [ ] **Step 1: Write failing tests** for `fetch_daily_history_page`, asserting that it forwards `start` and a maximum-800 `offset` to the client and returns the normalized daily schema without date filtering.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_mootdx_source.py` and confirm the new tests fail because the method is absent.
- [ ] **Step 3: Implement** `fetch_daily_history_page(symbol, *, start, offset=800)` using `client.bars(..., frequency="day", start=start, offset=min(offset, 800))`, validating non-negative `start` and positive `offset`.
- [ ] **Step 4: Re-run** `uv run pytest -q tests/test_data/test_mootdx_source.py` and confirm it passes.

### Task 2: Add isolated history storage DDL and write helpers

**Files:**
- Modify: `src/data/mootdx_sync/clickhouse.py`
- Modify: `tests/test_data/test_mootdx_clickhouse_sync.py`
- Modify: `docs/database-data-dictionary-2026-07-22.md`

- [ ] **Step 1: Write failing tests** that require DDL for `mootdx_history_backfill_runs`, `mootdx_history_backfill_members`, `mootdx_history_backfill_progress`, and `mootdx_stock_daily_history`, and require the daily-history writer to issue one bulk insert.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_mootdx_clickhouse_sync.py` and confirm failure on missing history contracts.
- [ ] **Step 3: Implement** new no-TTL history tables: immutable run/member ledgers, replacing per-symbol progress, and monthly-partitioned `ReplacingMergeTree(ingested_at)` daily history ordered by `(symbol, trade_date)`. Add explicit insert helpers.
- [ ] **Step 4: Document** all four tables, their retention, and successful-run read boundary in the data dictionary.
- [ ] **Step 5: Re-run** `uv run pytest -q tests/test_data/test_mootdx_clickhouse_sync.py` and confirm it passes.

### Task 3: Implement resumable backfill workflow

**Files:**
- Create: `src/data/mootdx_history_backfill.py`
- Create: `tests/test_data/test_mootdx_history_backfill.py`

- [ ] **Step 1: Write failing tests** for freezing a current full-A-share member list, page-by-page persistence with `next_start`, resume skipping completed symbols, and a transient source failure recording `failed` progress without marking the run successful.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_mootdx_history_backfill.py` and confirm failure because the module is absent.
- [ ] **Step 3: Implement** `run_mootdx_daily_history_backfill` with injected source/client dependencies. Persist members before requests; write a page before replacing its checkpoint; classify a short/empty final page as `completed`/`no_data`; mark the run successful only when every member reaches a terminal non-failed state.
- [ ] **Step 4: Re-run** `uv run pytest -q tests/test_data/test_mootdx_history_backfill.py` and confirm it passes.

### Task 4: Add the manual CLI and health-pool source selection

**Files:**
- Create: `scripts/backfill_mootdx_daily_history.py`
- Create: `tests/test_data/test_mootdx_history_backfill_cli.py`

- [ ] **Step 1: Write failing tests** for `--help`, `--limit`, `--workers`, `--max-attempts`, `--resume`, `--dry-run`, and rejection of an unavailable health-pool config.
- [ ] **Step 2: Run** `uv run pytest -q tests/test_data/test_mootdx_history_backfill_cli.py` and confirm failure because the script is absent.
- [ ] **Step 3: Implement** argument parsing and a runner factory that calls `read_runtime_config`, parses `healthy_servers`, configures the primary and fallback server candidates, and never creates a scheduler entry.
- [ ] **Step 4: Re-run** `uv run pytest -q tests/test_data/test_mootdx_history_backfill_cli.py` and confirm it passes.

### Task 5: Final validation

**Files:**
- Modify: `docs/database-data-dictionary-2026-07-22.md`

- [ ] **Step 1: Run** `uv run pytest -q tests/test_data/test_mootdx_source.py tests/test_data/test_mootdx_clickhouse_sync.py tests/test_data/test_mootdx_history_backfill.py tests/test_data/test_mootdx_history_backfill_cli.py`.
- [ ] **Step 2: Run** `uv run python scripts/backfill_mootdx_daily_history.py --help`.
- [ ] **Step 3: Run** `git diff --check` and inspect `git status --short`.
