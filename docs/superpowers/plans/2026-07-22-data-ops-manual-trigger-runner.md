# Data Ops Manual Trigger Runner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route every formal manual Web data operation through a persisted data-ops task trigger consumed and audited by the independent runner.

**Architecture:** Store a task-scoped `manual_override` in `schedule_config` alongside `manual_trigger`; validate it in the Web API, merge it only while the runner invokes a handler, then clear it when consumption completes. Replace Web monitor/scheduler execution with task configuration and status reads; retain limited deprecated adapters that never execute work.

**Tech Stack:** Python 3.13, FastAPI/Pydantic, ClickHouse repository, pytest, Vue 3/TypeScript/Vite.

---

### Task 1: Persisted manual-override contract

**Files:**
- Modify: `src/data_ops/models.py`, `src/data_ops/repository.py`, `src/data_ops/runner.py`
- Test: `tests/test_data_ops/test_models.py`, `tests/test_data_ops/test_repository.py`, `tests/test_data_ops/test_runner.py`

- [ ] Write failing tests proving a request stores a task-scoped override, runner receives its merged values, and consumption clears both trigger and override.
- [ ] Run the new targeted tests and confirm they fail because the contract helpers and cleanup do not exist.
- [ ] Add whitelisted override validation/merge helpers, `request_manual_run(..., manual_override=...)`, and override cleanup in `consume_manual_trigger`.
- [ ] Run the targeted data-ops tests and confirm they pass.

### Task 2: Web control-plane migration and deprecated adapters

**Files:**
- Modify: `src/web/backend/app.py`
- Test: `tests/test_web/test_data_ops_tasks_api.py`, `tests/test_web/test_minute5_monitor_api.py`, `tests/test_web/test_quote_snapshot_monitor_api.py`, `tests/test_web/test_jobs_api.py`

- [ ] Write failing API tests proving legacy minute5 and daily-maintenance calls only persist a runner trigger, invalid legacy maintenance options are rejected, and monitor/scheduler commands cannot start Web execution.
- [ ] Run those tests and confirm the existing Web BackgroundTask/thread behavior fails the expectations.
- [ ] Remove Web-owned monitor/scheduler construction and lifespan start/stop behavior; adapt legacy routes to persistent task controls with deprecation metadata; add the typed manual-trigger payload endpoint.
- [ ] Run the targeted Web tests and confirm they pass.

### Task 3: Frontend control and status surface

**Files:**
- Modify: `frontend/src/api/client.ts`, `frontend/src/pages/DataCenter.vue`
- Test: `tests/test_frontend/test_data_center_page.py`

- [ ] Write failing source-level tests asserting the page uses persisted task operations and no monitor/scheduler/sync JobStore client calls.
- [ ] Run the frontend source tests and confirm they fail against the existing calls.
- [ ] Replace minute5 and daily-maintenance actions with typed runner trigger calls, remove monitor/scheduler state panels, and show persisted task status only.
- [ ] Run the frontend source tests, TypeScript check, and production build.

### Task 4: Documentation and final verification

**Files:**
- Modify: `docs/todo.md`, `docs/data_ops_runner_deployment.md`
- Test: all targeted suites

- [ ] Document the migration state, deprecated routes, removal condition, and read-only SQL audit query.
- [ ] Run data-ops, Web, and frontend tests; run frontend type-check/build; execute `git diff --check`.
- [ ] Commit the verified migration on `codex/data-ops-manual-trigger-runner`.
