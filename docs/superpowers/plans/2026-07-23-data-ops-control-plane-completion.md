# Data Ops Control Plane Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the remaining Web-executed data repairs and make manual requests durable, parameter-auditable, and request-id safe.

**Architecture:** Add manual-only `data_health_repair` and `minute5_quality_repair` runner tasks. Persist a `manual_request_id` and bounded override in task config; copy both to the run audit before handling and only consume the matching request. The Web adapters validate with `extra=forbid` and only submit those task requests.

**Tech Stack:** FastAPI/Pydantic, ClickHouse, Python runner, pytest, Vue/TypeScript.

---

### Task 1: Durable manual request identity and audit

**Files:** `src/data_ops/models.py`, `src/data_ops/repository.py`, `src/data_ops/runner.py`, `tests/test_data_ops/`

- [ ] Write tests for a generated request ID, immutable request parameters in a terminal run, and consumption that leaves a newer request intact.
- [ ] Run the tests to observe the missing request identity/audit behavior.
- [ ] Add `manual_request_id` to config state, `request_params` to task runs, and matching consumption.
- [ ] Run the data-ops tests.

### Task 2: Runner-owned repair tasks

**Files:** `src/data_ops/models.py`, `src/data_ops/handlers.py`, `src/data_ops/runner.py`, `tests/test_data_ops/`

- [ ] Write tests for `data_health_repair` and `minute5_quality_repair` handler dispatch from persisted overrides.
- [ ] Add manual-only task defaults, task-group membership, and handlers that reuse the existing repair operations.
- [ ] Run targeted handler and runner tests.

### Task 3: Web adapters and strict contracts

**Files:** `src/web/backend/app.py`, `tests/test_web/`

- [ ] Write failing API tests that unknown manual fields return 422 and quality/health repair routes only queue a runner task.
- [ ] Replace the remaining Web BackgroundTask repair paths with request adapters; use Pydantic `extra=forbid`.
- [ ] Run targeted Web tests.

### Task 4: Frontend and documentation

**Files:** `frontend/src/`, `docs/`

- [ ] Replace JobStore repair polling with persisted task status where applicable.
- [ ] Update deployment/audit documentation with request ID and parameter columns; align compatibility wording with 410 behavior.
- [ ] Run frontend build, complete targeted tests, and `git diff --check`.
