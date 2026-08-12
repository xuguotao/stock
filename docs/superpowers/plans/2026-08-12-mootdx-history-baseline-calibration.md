# Mootdx History Baseline Calibration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Calibrate `mootdx_stock_kline` from the approved 2026-08-04 history run without direct updates or deletes, with resumable monthly audit trails.

**Architecture:** Add a focused migration module that creates an ingestion-run boundary before a monthly insert, emits append-only sync audits, and inserts only missing or materially different authoritative rows. A CLI exposes dry-run/range/resume controls. Research raw-bar reads continue joining `mootdx_ingestion_runs` and accept the new task only once its terminal audit is successful.

**Tech Stack:** Python 3, clickhouse-driver, ClickHouse ReplacingMergeTree, pytest.

---

### Task 1: Specify calibration selection and row contract

**Files:**
- Create: `tests/test_data/test_mootdx_history_baseline.py`
- Create: `src/data/mootdx_history_baseline.py`

- [ ] **Step 1: Write failing selection and validation tests**

```python
def test_month_dry_run_reports_missing_and_changed_rows_without_writes(): ...
def test_invalid_authoritative_row_fails_before_kline_write(): ...
```

- [ ] **Step 2: Run the focused test and verify it fails because the module is absent**

Run: `python -m pytest -q tests/test_data/test_mootdx_history_baseline.py`

- [ ] **Step 3: Implement the minimal row validation, 14-column converter, and dry-run summary**

```python
BASELINE_TASK_KEY = "mootdx_history_baseline"
BASELINE_SOURCE = "mootdx_history_baseline"
```

- [ ] **Step 4: Run the focused test and verify it passes**

Run: `python -m pytest -q tests/test_data/test_mootdx_history_baseline.py`

### Task 2: Implement run state, monthly writes, and resume

**Files:**
- Modify: `src/data/mootdx_history_baseline.py`
- Modify: `tests/test_data/test_mootdx_history_baseline.py`

- [ ] **Step 1: Add failing tests for running/succeeded/failed timing and idempotent rerun**

```python
def test_month_write_marks_ingestion_succeeded_only_after_kline_insert(): ...
def test_failed_month_is_not_readable_and_resume_reuses_no_sequence(): ...
def test_rerun_after_success_writes_no_effective_rows(): ...
```

- [ ] **Step 2: Run focused tests and verify failure**

Run: `python -m pytest -q tests/test_data/test_mootdx_history_baseline.py`

- [ ] **Step 3: Implement audited monthly execution with no UPDATE/DELETE/OPTIMIZE statements**

- [ ] **Step 4: Run focused tests and verify pass**

Run: `python -m pytest -q tests/test_data/test_mootdx_history_baseline.py`

### Task 3: Expose controlled CLI and research input compatibility

**Files:**
- Create: `scripts/data/calibrate_mootdx_history_baseline.py`
- Modify: `src/data/research_adjustment_build.py`
- Modify: `src/data/research_adjustment_refresh.py`
- Modify: `tests/test_scripts/test_build_research_adjustment_data.py`
- Modify: `tests/test_data/test_research_adjustment_refresh.py`

- [ ] **Step 1: Add failing tests that a successful baseline sequence is an approved research input and a failed sequence remains excluded**
- [ ] **Step 2: Run affected tests and verify failure**
- [ ] **Step 3: Add `--dry-run`, `--start-date`, `--end-date`, and `--resume` CLI controls plus successful-baseline task filtering**
- [ ] **Step 4: Run affected tests and verify pass**

### Task 4: Document, verify, and execute under authorization

**Files:**
- Modify: `docs/mootdx-history-baseline-reconciliation-2026-08-12.md`
- Create: `docs/mootdx-history-baseline-run-<timestamp>.md` (generated execution record)

- [ ] **Step 1: Update the report from anti-join-only to authoritative calibration semantics**
- [ ] **Step 2: Run unit tests, `git diff --check`, and a real CLI dry-run**
- [ ] **Step 3: Execute the approved monthly range, retaining each run ID and post-write count**
- [ ] **Step 4: Run post-write reconciliation and an idempotent repeat dry-run**
