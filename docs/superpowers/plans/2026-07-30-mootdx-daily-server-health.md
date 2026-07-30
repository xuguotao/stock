# Mootdx Daily Server Health Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Mootdx daily-kline task choose a business-healthy fixed or fallback quote server before resolving and iterating the market universe.

**Architecture:** `MootdxSource` owns bounded, endpoint-specific quote-and-daily-bar probing and exposes structured selection diagnostics. The daily orchestrator invokes that selection before resolving symbols, then persists its diagnostics through the existing sync-run JSON result/params fields. Task definitions provide the deterministic preferred endpoint and ordered fallback pool.

**Tech Stack:** Python 3, pandas, pytest, Mootdx Quotes factory, existing ClickHouse audit JSON.

---

### Task 1: Add the server health contract

**Files:**
- Modify: `tests/test_data/test_mootdx_source.py`
- Modify: `src/data/mootdx_source.py`

- [ ] Write fake factory tests for a healthy requested endpoint, an empty endpoint that falls back, and quote-only responses with empty daily bars.
- [ ] Run the focused tests and verify they fail because daily server selection is absent.
- [ ] Implement bounded factory/quotes/bars probing, valid-OHLCV checking, and structured `requested_server`, `selected_server`, per-candidate results, switching, and failure classification.
- [ ] Run the focused tests and verify they pass.

### Task 2: Gate the daily runner and record diagnostics

**Files:**
- Modify: `tests/test_data/test_mootdx_clickhouse_sync.py`
- Modify: `src/data/mootdx_sync/orchestrator.py`
- Modify: `src/data_ops/mootdx_tasks.py`
- Modify: `src/data_ops/handlers.py`

- [ ] Write failing tests proving the daily task probes before catalog resolution, fails without per-symbol no-data writes when all candidates fail, and includes the endpoint diagnostics in its audit result.
- [ ] Run these tests and verify failure.
- [ ] Add the explicit daily server and candidate pool to task configuration; invoke the source selector before symbol resolution only for daily work; attach its audit data to diagnostics and sync-run params.
- [ ] Run the focused tests and verify they pass.

### Task 3: Preserve contracts and document operation

**Files:**
- Modify: `tests/test_data_ops/test_mootdx_tasks.py`
- Modify: `docs/notes/mootdx-data-source.md`

- [ ] Update task-definition expectations and document business health probing, failure semantics, audit fields, and controlled manual rerun guidance.
- [ ] Run focused test modules, the related task handler coverage, and `git diff --check`.
- [ ] Run a read-only three-symbol smoke test against `117.34.114.27:7709`; record endpoint and newest returned dates without writing ClickHouse.
