# Task Scheduling Runner Filter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让运维人员按 Runner 查看其任务、当前状态和同步周期。

**Architecture:** 仅在 `TaskScheduling.vue` 的本地任务列表上增加 `runnerFilter`，数据继续来自既有任务状态 API。用一个纯展示函数把 daily-time、interval、market-interval、manual 调度配置格式化为中文周期，无新接口、无数据库变更。

**Tech Stack:** Vue 3、TypeScript、Element Plus、pytest 源码断言。

---

### Task 1: 为 Runner 筛选与周期展示建立回归测试

**Files:**
- Modify: `tests/test_frontend/test_task_scheduling_page.py`

- [ ] **Step 1: Write the failing test**

```python
def test_task_scheduling_filters_by_runner_and_shows_schedule_period() -> None:
    source = Path("frontend/src/pages/TaskScheduling.vue").read_text(encoding="utf-8")
    assert "runnerFilter" in source
    assert 'placeholder="Runner"' in source
    assert "task.runner_id === runnerFilter.value" in source
    assert "schedulePeriod" in source
    assert "同步周期" in source
```

- [ ] **Step 2: Run test to verify RED**

Run: `pytest -q tests/test_frontend/test_task_scheduling_page.py::test_task_scheduling_filters_by_runner_and_shows_schedule_period`

Expected: FAIL because the page has no Runner selector or schedule-period formatter.

### Task 2: 增加筛选器与任务周期列

**Files:**
- Modify: `frontend/src/pages/TaskScheduling.vue`
- Modify: `docs/task-scheduling-management.md`

- [ ] **Step 1: Add the local Runner filter and schedule formatter**

```ts
const runnerFilter = ref('')
function schedulePeriod(task: DataOpsTaskStatus) {
  if (task.schedule_kind === 'daily_time') return `每日 ${task.schedule_config.time ?? '-'}`
  if (task.schedule_kind === 'manual') return '仅手动'
  return `每 ${task.schedule_config.interval_seconds ?? 60} 秒`
}
```

- [ ] **Step 2: Filter by runner and render the new column**

```ts
&& (!runnerFilter.value || task.runner_id === runnerFilter.value)
```

```vue
<el-table-column label="同步周期"><template #default="{ row }">{{ schedulePeriod(row) }}</template></el-table-column>
```

- [ ] **Step 3: Document that Runner filters use the latest observed runner assignment**

### Task 3: Verify the page

**Files:**
- Verify: `tests/test_frontend/test_task_scheduling_page.py`
- Verify: `frontend/src/pages/TaskScheduling.vue`

- [ ] **Step 1: Run source tests and production build**

Run: `pytest -q tests/test_frontend/test_task_scheduling_page.py && npm run build --prefix frontend && git diff --check`

Expected: all tests pass, build exits 0, and diff check emits no errors.
