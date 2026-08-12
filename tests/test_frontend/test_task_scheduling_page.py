from pathlib import Path


def test_task_scheduling_page_is_alert_first_and_filters_by_source_and_type() -> None:
    source = Path("frontend/src/pages/TaskScheduling.vue").read_text(encoding="utf-8")
    router = Path("frontend/src/router.ts").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "待处置告警" in source
    assert "数据源" in source and "数据类型" in source
    assert "filteredTasks" in source
    assert "sourceFilter" in source and "dataTypeFilters" in source
    assert "ElMessageBox.confirm" in source
    assert "getDataOpsTaskRuns" in source
    assert "getDataOpsTaskRuns(taskKey" in client
    assert "/api/data/ops-tasks/${encodeURIComponent(taskKey)}/runs" in client
    assert "TaskScheduling" in router
    assert "path: '/task-scheduling'" in router
    assert "label: '任务调度'" in router


def test_task_scheduling_summary_uses_only_currently_meaningful_metrics() -> None:
    source = Path("frontend/src/pages/TaskScheduling.vue").read_text(encoding="utf-8")
    documentation = Path("docs/task-scheduling-management.md").read_text(encoding="utf-8")

    for label in ["待处置告警", "运行中 / 排队中", "活跃 Runner", "今日任务健康"]:
        assert label in source
    assert "下一次关键执行" not in source
    assert "queuedTasks" in source
    assert "在线/已观测" in documentation
    assert "不是执行次数" in documentation


def test_task_scheduling_filters_by_runner_and_shows_schedule_period() -> None:
    source = Path("frontend/src/pages/TaskScheduling.vue").read_text(encoding="utf-8")

    assert "runnerFilter" in source
    assert 'placeholder="Runner"' in source
    assert "task.runner_id === runnerFilter.value" in source
    assert "function schedulePeriod" in source
    assert "同步周期" in source


def test_task_scheduling_page_exposes_operational_task_controls_in_drawer() -> None:
    source = Path("frontend/src/pages/TaskScheduling.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    for text in [
        "运行中",
        "排队中",
        "今日任务健康",
        "任务详情",
        "影响范围",
        "最近执行记录",
        "el-switch",
        "el-time-picker",
        "el-input-number",
        "updateDataOpsTaskConfig",
        "runDataOpsTaskOnce",
    ]:
        assert text in source

    assert "impact_scope: string" in client
    assert "impact_scope: string[]" not in client
    assert "impact_scope.join(" not in source
    assert "...task.impact_scope" not in source
    assert '<el-table-column label="最近 / 下次运行" min-width="200" sortable :sort-method="sortByRunTime">' in source
    assert "function sortByRunTime" in source


def test_task_scheduling_run_once_supplies_reconcile_trade_date() -> None:
    source = Path("frontend/src/pages/TaskScheduling.vue").read_text(encoding="utf-8")

    assert "function manualOverrideFor" in source
    assert "mootdx_daily_kline_reconcile" in source
    assert "trade_date: new Date().toLocaleDateString('en-CA')" in source
    assert "api.runDataOpsTaskOnce(task.task_key, manualOverrideFor(task))" in source


def test_task_scheduling_page_refreshes_safely_and_keeps_drawer_requests_current() -> None:
    source = Path("frontend/src/pages/TaskScheduling.vue").read_text(encoding="utf-8")

    assert "onMounted" in source and "onBeforeUnmount" in source
    assert "window.setInterval(refreshActiveTasks, 5000)" in source
    assert "activeRefreshTaskKeys" in source
    assert "api.getDataOpsTask(taskKey)" in source
    assert "function mergeTask" in source
    assert "tasks.value = response.items" not in source
    assert "if (loading.value) return" in source
    assert "finally { loading.value = false }" in source
    assert ':model-value="selectedTask.enabled"' in source
    assert "v-model=\"selectedTask.enabled\"" not in source
    assert '@change="saveEnabled"' in source
    assert "const taskKey = task.task_key" in source
    assert "selectedTask.value?.task_key === taskKey" in source
    assert "活跃 Runner" in source
    assert "onlineRunnerCount" in source
    assert "runnerStatusLabel" in source
    assert "Object.assign(current, incoming)" in source
    assert "tasks.value.push(incoming)" in source
    assert "grid-template-columns: repeat(4, minmax(0, 1fr));" in source
    assert "@media (max-width: 900px) { .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }" in source
    assert "max_runtime_seconds: selectedTask.value.max_runtime_seconds" in source
    assert "stale_after_seconds: selectedTask.value.stale_after_seconds" in source


def test_task_scheduling_documentation_records_operational_contract() -> None:
    documentation = Path("docs/task-scheduling-management.md").read_text(encoding="utf-8")

    for text in [
        "运维优先",
        "静态任务目录",
        "数据源",
        "数据类型",
        "主数据类型",
        "AND",
        "GET /api/data/ops-tasks/{task_key}/runs?limit=1..100",
        "终态记录",
        "不直接在 Web 进程执行",
        "数据中心",
        "不新增或修改 ClickHouse 表结构",
        "所选的每一个数据类型",
        "仅展示 failed 和 stale",
        "只作展示元数据，不提供筛选条件",
        "状态刷新",
        "按 `task_key` 就地合并",
        "GET /api/data/ops-tasks/{task_key}",
    ]:
        assert text in documentation
