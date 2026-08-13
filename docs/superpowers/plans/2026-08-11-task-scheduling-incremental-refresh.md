# 任务调度增量刷新 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refresh active tasks individually without disrupting the task list.

**Architecture:** The backend exposes one persisted task status by key. The Vue page keeps a stable task array and merges responses by `task_key`; its 5-second timer refreshes only active or open-detail tasks.

**Tech Stack:** FastAPI, Python, Vue 3, TypeScript, Element Plus, pytest, Vite.

---

### Task 1: Expose one task status

**Files:**
- Modify: `src/web/backend/data_ops_routes.py`
- Modify: `tests/test_web/test_data_ops_tasks_api.py`

- [ ] Write a failing API test for `GET /api/data/ops-tasks/quality_snapshot` and a missing-task 404.
- [ ] Run `pytest -q tests/test_web/test_data_ops_tasks_api.py -k single_task_status` and confirm RED.
- [ ] Use existing repository status data to return `data_ops_status_item()` for the requested configured key.
- [ ] Re-run the targeted API test and confirm GREEN.

### Task 2: Merge and poll task states by key

**Files:**
- Modify: `frontend/src/api/client.ts`
- Modify: `frontend/src/pages/TaskScheduling.vue`
- Modify: `tests/test_frontend/test_task_scheduling_page.py`

- [ ] Write source-level failing assertions for `getDataOpsTask`, `mergeTask`, and an active-task-only timer.
- [ ] Run `pytest -q tests/test_frontend/test_task_scheduling_page.py` and confirm RED.
- [ ] Implement the typed client call, stable keyed merge, and 5-second active/current-detail polling without touching run history.
- [ ] Run page tests, task API tests, `npm run build --prefix frontend`, and `git diff --check`.
