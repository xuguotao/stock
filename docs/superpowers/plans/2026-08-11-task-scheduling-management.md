# 任务调度管理页 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an operations-first task scheduling page with task classifications, incident handling, and execution-history inspection.

**Architecture:** A backend-owned task catalog enriches persisted task status without changing ClickHouse scheduling configuration. The FastAPI task endpoints expose the catalog and historical runs; a Vue page consumes them to provide alert-first operational controls. DataCenter keeps data-health responsibility and links to the new page.

**Tech Stack:** Python 3.11, FastAPI, ClickHouse driver repository, Vue 3, TypeScript, Element Plus, pytest, Vite.

---

### Task 1: Introduce task catalog metadata

**Files:**
- Create: `src/data_ops/task_catalog.py`
- Modify: `src/web/backend/data_ops_api.py`
- Test: `tests/test_data_ops/test_task_catalog.py`

- [ ] **Step 1: Write the failing catalog test**

```python
from src.data_ops.task_catalog import task_catalog_item

def test_task_catalog_exposes_multi_type_mootdx_daily_sync() -> None:
    item = task_catalog_item("mootdx_daily_kline_sync")
    assert item["source"] == {"key": "mootdx", "name": "Mootdx"}
    assert item["primary_data_type"] == "日线行情"
    assert item["data_types"] == ["日线行情", "质量审计"]
```

- [ ] **Step 2: Run it and verify RED**

Run: `pytest -q tests/test_data_ops/test_task_catalog.py`

Expected: import failure because `task_catalog.py` does not exist.

- [ ] **Step 3: Implement the static metadata catalog and API enrichment**

```python
def task_catalog_item(task_key: str) -> dict[str, object]:
    return {"label": ..., "source": {"key": ..., "name": ...},
            "primary_data_type": ..., "data_types": [...],
            "operation_kind": ..., "description": ..., "impact_scope": [...]}
```

Have `data_ops_status_item()` merge the returned mapping into every status item.

- [ ] **Step 4: Run the catalog and existing task API tests**

Run: `pytest -q tests/test_data_ops/test_task_catalog.py tests/test_web/test_data_ops_tasks_api.py`

Expected: PASS.

### Task 2: Expose task execution history

**Files:**
- Modify: `src/data_ops/repository.py`
- Modify: `src/web/backend/data_ops_routes.py`
- Modify: `src/web/backend/data_ops_api.py`
- Test: `tests/test_data_ops/test_repository.py`
- Test: `tests/test_web/test_data_ops_tasks_api.py`

- [ ] **Step 1: Write failing tests**

```python
def test_data_ops_task_runs_api_returns_latest_runs_first(tmp_path) -> None:
    response = TestClient(_app(FakeDataOpsRepository(), tmp_path)).get(
        "/api/data/ops-tasks/quality_snapshot/runs?limit=20"
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["task_key"] == "quality_snapshot"
```

- [ ] **Step 2: Run the API test and verify RED**

Run: `pytest -q tests/test_web/test_data_ops_tasks_api.py -k task_runs_api`

Expected: FAIL with HTTP 404.

- [ ] **Step 3: Implement repository and endpoint**

```python
def list_task_runs(self, task_key: str, *, limit: int = 20) -> list[DataOpsTaskRun]:
    # fake client: sort client.runs values by started_at descending
    # ClickHouse: select existing run columns ordered by started_at desc limit %(limit)s
```

Add `GET /api/data/ops-tasks/{task_key}/runs`, reject an unknown configured task with 404, cap `limit` at 100, and serialize timestamps with `iso_or_none`.

- [ ] **Step 4: Run repository and task API tests**

Run: `pytest -q tests/test_data_ops/test_repository.py tests/test_web/test_data_ops_tasks_api.py`

Expected: PASS.

### Task 3: Implement the independent Vue task scheduling page

**Files:**
- Create: `frontend/src/pages/TaskScheduling.vue`
- Modify: `frontend/src/api/client.ts`
- Modify: `frontend/src/router.ts`
- Modify: `frontend/src/pages/DataCenter.vue`
- Test: `tests/test_frontend/test_task_scheduling_page.py`
- Modify: `tests/test_frontend/test_data_center_page.py`

- [ ] **Step 1: Write failing source-level tests**

```python
def test_task_scheduling_page_is_alert_first_and_filters_by_source_and_type() -> None:
    source = Path("frontend/src/pages/TaskScheduling.vue").read_text(encoding="utf-8")
    assert "待处置告警" in source
    assert "数据源" in source and "数据类型" in source
    assert "filteredTasks" in source
    assert "ElMessageBox.confirm" in source
```

- [ ] **Step 2: Run page tests and verify RED**

Run: `pytest -q tests/test_frontend/test_task_scheduling_page.py`

Expected: FAIL because the page does not exist.

- [ ] **Step 3: Implement minimal end-to-end page**

Add typed catalog and run-history payloads to `client.ts`. Add route `/task-scheduling` with navigation label `任务调度`. Build the page with summary cards, alert table, `source` / multi-select `data_types` / status filters, sortable task table, and a detail drawer that loads run history. Reuse existing config update and run-once API methods; wrap manual run in `ElMessageBox.confirm`. Delete DataCenter’s `更新任务状态` panel and its task-state-only script/style code, then add a link to the new page.

- [ ] **Step 4: Run page tests and frontend build**

Run: `pytest -q tests/test_frontend/test_task_scheduling_page.py tests/test_frontend/test_data_center_page.py && npm run build --prefix frontend`

Expected: PASS and Vite build exit code 0.

### Task 4: Document the task scheduling control plane

**Files:**
- Create: `docs/task-scheduling-management.md`
- Modify: `docs/ARCHITECTURE.md`
- Modify: `docs/data_ops_runner_deployment.md`
- Modify: `docs/database-data-dictionary-2026-07-22.md`
- Test: `tests/test_frontend/test_task_scheduling_page.py`

- [ ] **Step 1: Write the documentation assertions**

```python
def test_task_scheduling_documentation_exists() -> None:
    text = Path("docs/task-scheduling-management.md").read_text(encoding="utf-8")
    assert "数据源" in text and "数据类型" in text
    assert "Web 不执行" in text
```

- [ ] **Step 2: Run the test and verify RED**

Run: `pytest -q tests/test_frontend/test_task_scheduling_page.py -k documentation`

Expected: FAIL because the document does not exist.

- [ ] **Step 3: Document contracts and operating workflow**

Document page responsibility, static multi-label catalog, filter semantics, safe manual-run flow, task-run history endpoint, and explicit no-schema-change decision. Update architecture, deployment guidance, and data dictionary to point to the new page and read API.

- [ ] **Step 4: Run all scoped verification**

Run: `pytest -q tests/test_data_ops/test_task_catalog.py tests/test_data_ops/test_repository.py tests/test_web/test_data_ops_tasks_api.py tests/test_frontend/test_task_scheduling_page.py tests/test_frontend/test_data_center_page.py && npm run build --prefix frontend && git diff --check`

Expected: all tests pass, frontend build succeeds, and diff check has no output.
