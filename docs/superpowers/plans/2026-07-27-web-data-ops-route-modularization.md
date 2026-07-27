# Web Data Ops Route Modularization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the first batch of data-ops, Mootdx, and research-adjustment API routes out of `app.py` while preserving every public contract and dependency-injection behavior.

**Architecture:** `app.py` will continue to create the FastAPI application, assemble all injected services on `app.state`, and mount three focused routers. A small `data_ops_api` module will own shared request models, validation, response mapping, and deprecated-response helpers; routers access only `Request.app.state` and never instantiate ClickHouse clients.

**Tech Stack:** Python 3, FastAPI `APIRouter`, Pydantic v2, pytest, FastAPI `TestClient`.

---

## File structure

- Create `src/web/backend/data_ops_api.py`: shared data-ops request models, manual override validation, data-ops response mapping, and 410 adapter helper.
- Create `src/web/backend/data_ops_routes.py`: data-ops task/manual request routes plus deprecated monitor/scheduler adapters and legacy sync-minute5 adapter.
- Create `src/web/backend/mootdx_routes.py`: monitor, catalog/daily/XDXR quality, and daily-gap manual request routes.
- Create `src/web/backend/research_adjustment_routes.py`: refresh-audit list and detail routes.
- Modify `src/web/backend/app.py`: import shared models/helpers used by retained routes, remove migrated handlers, and mount routers after `app.state` setup.
- Modify `tests/test_web/test_data_ops_tasks_api.py`: add registration/state-injection contract coverage.
- Modify `docs/todo.md`: mark the scoped `app.py` split progress without claiming unrelated modules are split.

### Task 1: Establish migration-boundary contract tests

**Files:**
- Modify: `tests/test_web/test_data_ops_tasks_api.py`
- Test: `tests/test_web/test_minute5_monitor_api.py`, `tests/test_web/test_quote_snapshot_monitor_api.py`, `tests/test_web/test_data_status_api.py`, `tests/test_web/test_mootdx_xdxr_quality_api.py`, `tests/test_web/test_research_adjustment_refresh_audits_api.py`

- [x] Add a test that `create_app` registers the three target routers while injected fake repository/services satisfy data-ops, Mootdx, and audit endpoints.
- [x] Run the focused endpoint tests before refactoring:

```bash
pytest -q tests/test_web/test_data_ops_tasks_api.py tests/test_web/test_minute5_monitor_api.py tests/test_web/test_quote_snapshot_monitor_api.py tests/test_web/test_mootdx_xdxr_quality_api.py tests/test_web/test_research_adjustment_refresh_audits_api.py tests/test_web/test_health_api.py
```

Expected: PASS on the baseline after the new test is added.

### Task 2: Extract shared data-ops API contracts

**Files:**
- Create: `src/web/backend/data_ops_api.py`
- Modify: `src/web/backend/app.py`

- [x] Move only models and helpers used by both retained and migrated handlers: `SyncMinute5Request`, data-ops run/config request models, manual override models, Mootdx daily-gap models, deprecated helper, ISO-date parser, manual-request helper, and status/lifecycle response mapping.
- [x] Import these symbols into `app.py` for retained minute5-quality and health-repair handlers, preserving their existing annotations and responses.
- [x] Run the focused tests from Task 1; expected: PASS with no path or validation change.

### Task 3: Extract data-ops router

**Files:**
- Create: `src/web/backend/data_ops_routes.py`
- Modify: `src/web/backend/app.py`
- Test: `tests/test_web/test_data_ops_tasks_api.py`, `tests/test_web/test_minute5_monitor_api.py`, `tests/test_web/test_quote_snapshot_monitor_api.py`, `tests/test_web/test_data_status_api.py`

- [x] Define an `APIRouter` that uses `Request` to read `data_ops_repository` from `request.app.state`.
- [x] Move unchanged implementations for `/api/data/sync-minute5`, `/api/data/ops-tasks`, task config/run-once, manual request lookup, minute5/quote monitor adapters, ops-scheduler adapters, and daily-maintenance adapter.
- [x] Mount the router only after all `app.state` dependencies have been assigned; remove the corresponding decorators from `app.py`.
- [x] Run the four listed test modules; expected: all PASS, including exact 410 migration bodies.

### Task 4: Extract Mootdx and research-adjustment routers

**Files:**
- Create: `src/web/backend/mootdx_routes.py`
- Create: `src/web/backend/research_adjustment_routes.py`
- Modify: `src/web/backend/app.py`
- Test: `tests/test_web/test_data_ops_tasks_api.py`, `tests/test_web/test_mootdx_xdxr_quality_api.py`, `tests/test_web/test_research_adjustment_refresh_audits_api.py`

- [x] Define the Mootdx router with `Request.app.state.mootdx_monitor_service`, `.mootdx_quality_service`, and `.data_ops_repository`; retain the explicit 400 and 404 responses.
- [x] Define the audit router with `Request.app.state.research_adjustment_refresh_audit_service`; retain its explicit 400 and 404 responses.
- [x] Mount both routers and remove their inline `app.py` handlers, constants, and no-longer-needed imports.
- [x] Run the three test modules; expected: PASS with injected fake services receiving the same arguments.

### Task 5: Verify scope and document progress

**Files:**
- Modify: `docs/todo.md`
- Modify: `docs/superpowers/plans/2026-07-27-web-data-ops-route-modularization.md`

- [x] Mark completed plan checkboxes and add a concise todo note that this batch split only data-ops/Mootdx/audits, not the remaining app routes.
- [x] Run the complete relevant suite:

```bash
pytest -q tests/test_web/test_data_ops_tasks_api.py tests/test_web/test_minute5_monitor_api.py tests/test_web/test_quote_snapshot_monitor_api.py tests/test_web/test_data_status_api.py tests/test_web/test_mootdx_xdxr_quality_api.py tests/test_web/test_research_adjustment_refresh_audits_api.py tests/test_web/test_health_api.py
git diff --check
```

Expected: all tests PASS and `git diff --check` exits 0.

- [x] Review `git status --short`, commit only the scoped implementation/test/document files, and report the commit plus no database/deployment impact.
