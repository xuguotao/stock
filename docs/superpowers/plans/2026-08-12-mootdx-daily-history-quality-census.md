# Mootdx Daily History Quality Census Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Provide a monthly, read-only Mootdx daily-history census with durable run audit, deterministic JSON/Markdown reports, and no writes to the daily fact table.

**Architecture:** Put classification and report rendering in a small injectable service under `src/data`; a CLI opens the ClickHouse client, runs one month at a time, emits files, and uses the existing Data Ops repository only for non-dry-run lifecycle audit. The service reads bounded monthly result sets and classifies in Python, so it never relies on a cross-history join or treats a missing history row as no-data.

**Tech Stack:** Python 3.13, ClickHouse driver, argparse, pytest.

---

### Task 1: Define the pure census contract and classification tests

**Files:**
- Create: `tests/test_data/test_mootdx_daily_history_quality_census.py`
- Create: `src/data/mootdx_daily_history_quality_census.py`

- [ ] **Step 1: Write failing tests** for `classify_key` and `month_bounds`, covering successful online coverage, explicit history no-data, history-present/online-missing review, source-missing, failed ingestion not covered, and date validation.
- [ ] **Step 2: Run** `pytest tests/test_data/test_mootdx_daily_history_quality_census.py -q`; confirm import failure.
- [ ] **Step 3: Implement** small dataclasses and pure classification helpers; reason priority is successful online, latest formal no-data, conflict/review, then source missing.
- [ ] **Step 4: Run** the same test command; confirm pass.

### Task 2: Add bounded monthly querying, aggregation, and deterministic renderers

**Files:**
- Modify: `src/data/mootdx_daily_history_quality_census.py`
- Modify: `tests/test_data/test_mootdx_daily_history_quality_census.py`

- [ ] **Step 1: Write failing fake-client tests** proving each month reads calendar/history/online/audits with month date predicates, applies succeeded-ingestion coverage, counts field anomalies/duplicates, and renders JSON/Markdown samples deterministically.
- [ ] **Step 2: Run** the census test file; confirm failure due to absent runner/query contract.
- [ ] **Step 3: Implement** `run_census` and bounded query helpers. Require `is_open=1`; report calendar-unavailable dates separately; use history members/progress as the frozen universe; do not execute any DML or DDL.
- [ ] **Step 4: Run** the census test file; confirm pass.

### Task 3: Add controlled CLI audit integration and documentation

**Files:**
- Create: `scripts/data/census_mootdx_daily_history_quality.py`
- Modify: `src/data_ops/task_catalog.py`
- Modify: `tests/test_data_ops/test_task_catalog.py`
- Modify: `docs/data-task-inventory.md`

- [ ] **Step 1: Write failing CLI tests** for required date pair, symbols-file hashing, dry-run zero repository writes, non-dry run start/finish audit, failed execution audit, and JSON/Markdown files.
- [ ] **Step 2: Run** the targeted CLI/catalog tests; confirm failure because the CLI/task catalog item is absent.
- [ ] **Step 3: Implement** explicit CLI execution. It never calls table-ensure/schema migration paths; non-dry run uses existing Data Ops run records, includes inputs and result summary, and converts exceptions to failed audit then exit 1. Register only metadata as a controlled hand-run task, not a schedule.
- [ ] **Step 4: Run** targeted CLI/catalog tests; confirm pass.

### Task 4: Verify the contract and run a real dry-run sample

**Files:**
- Modify: `docs/mootdx-daily-history-quality-census-readonly-sample-2026-08-12.md`

- [ ] **Step 1: Run** full targeted pytest sets and `git diff --check`.
- [ ] **Step 2: Run** the new CLI with `--dry-run --start-date 2026-07-01 --end-date 2026-08-04` to a temporary directory; inspect JSON and Markdown and confirm no audit/fact-table writes from dry-run mode.
- [ ] **Step 3: Update** the sample report with the actual dry-run location, summary, and high-priority review examples, without checking generated report artifacts into the repository.
- [ ] **Step 4: Run** final targeted tests and `git diff --check`; report output and repository status.
