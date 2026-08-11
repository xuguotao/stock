from pathlib import Path


def test_data_center_page_shows_clickhouse_quality_summary() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")

    assert "数据质量" in source
    assert "快照覆盖" in source
    assert "快照标的" in source
    assert "stock_quote_snapshots" in source
    assert "quote_snapshot_symbol_count" in source
    assert "qualityTagType" in source
    assert "missing_symbols" in source
    assert "missing_samples" in source
    assert "missingSampleText" in source
    assert "coverage_ratio" in source
    assert "策略可交易池" in source
    assert "strategyTradableCount" in source
    assert "今日尾盘策略可用性" in source
    assert "ignored_issues" in source
    assert "已忽略" in source


def test_data_center_moves_manual_minute5_control_to_task_scheduling() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")

    assert "task-scheduling" in source
    assert "syncMinute5" not in source
    assert "minute5TradeDate" not in source


def test_data_center_keeps_runner_submissions_without_task_monitoring_state() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "runDataOpsTaskOnce('post_close_maintenance')" in source
    assert "api.syncMinute5" not in source
    assert "api.runDailyMaintenance" not in source
    assert "syncMinute5(payload" not in client
    assert "runDailyMaintenance(payload" not in client


def test_data_center_moves_task_status_management_to_task_scheduling_page() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")

    assert "任务调度" in source
    assert "task-scheduling" in source
    assert "更新任务状态" not in source
    assert "dataOpsTaskRows" not in source
    assert "api.getDataOpsTasks" not in source


def test_data_center_page_removes_persisted_data_ops_task_table() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")

    assert source.index("数据健康矩阵") < source.index("高级诊断")
    assert "data-ops-task-panel" not in source
    assert "dataOpsTaskChanging" not in source
    assert "updateDataOpsTaskEnabled" not in source
    assert "saveDataOpsTaskSchedule" not in source


def test_data_center_page_shows_quote_snapshot_pipeline_health() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "快照数据体系健康" in source
    assert "秒级原始" in source
    assert "1m 聚合" in source
    assert "5m 聚合" in source
    assert "quotePipelineRows" in source
    assert "actual_avg_interval_seconds" in source
    assert "missing_rate" in source
    assert "recent_windows" in client
    assert "quoteWindowText" in source
    assert "retention_days" in source
    assert "quote_snapshots" in client
    assert "raw_retention_days" in client
    assert "aggregate_retention_days" in client
    assert "quoteSnapshotMonitorCadenceText" not in source
    assert "quoteSnapshotMonitorTimingText" not in source
    assert "timeout_count" in client
    assert "effective_chunk_size" in client


def test_data_center_page_shows_scheduled_quality_checks() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "定时质量检查" in source
    assert "scheduledQualityRows" in source
    assert "completeness_30d" in source
    assert "today_anomalies" in source
    assert "historical_invalid_prices" in source
    assert "历史价格污染" in source
    assert "freshness" in source
    assert "scheduled_checks" in client
    assert "affected_symbols" in client
    assert "bad_rows" in client
    assert "historical_invalid_prices" in client
    assert "lag_days" in client


def test_data_center_page_uses_operations_console_layout() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")

    assert "今日尾盘策略可用性" in source
    assert "数据可靠性总控" in source
    assert "当前告警" in source
    assert "数据资产地图" in source
    assert "数据健康矩阵" in source
    assert "任务调度" in source
    assert "质量中心" in source
    assert "消费链路状态" in source
    assert "assetRows" in source
    assert "datasetHealthRows" in source
    assert "datasetHealthCoverageText" in source
    assert "datasetHealthRangeText" in source
    assert "update_mechanism" in source
    assert "consumer" in source
    assert "operationRows" not in source
    assert "consumerReadinessRows" in source
    assert "overallReadiness" in source
    assert "可用于尾盘选股" in source


def test_data_center_client_exposes_dataset_health() -> None:
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "datasets_health" in client
    assert "research_summary" in client
    assert "reason_counts: Record<string, number>" in client
    assert "update_mechanism: string" in client
    assert "consumer: string" in client
    assert "coverage_ratio?: number | null" in client


def test_data_center_header_keeps_only_primary_actions() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    header = source.split('<div class="toolbar">', 1)[1].split('</div>', 1)[0]

    assert "日常维护" in header
    assert "刷新" in header
    assert "构建回测数据集" not in header
    assert "更新 5分钟线" not in header
    assert "停止持续更新" not in header
    assert "同步旧 Stock DB" not in header
    assert "高级诊断" in source
    assert "manual-minute5-control" not in source
    assert "dataset-build-control" not in source
    assert "本地 Research Datasets" not in source


def test_data_center_page_auto_refreshes_background_status() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")

    assert "startAutoRefresh" in source
    assert "stopAutoRefresh" in source
    assert "window.setInterval(refreshDataStatus" in source
    assert "onBeforeUnmount(stopAutoRefresh)" in source


def test_data_center_page_exposes_health_repair_plan_actions() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "告警修复计划" in source
    assert "自动修复可处理项" in source
    assert "repairDataHealth" in source
    assert "runDataOpsTaskOnce('data_health_repair'" in source
    assert "pollHealthRepairJob" not in source
    assert "getDataHealthRepairPlan" in client
    assert "repairDataHealth(payload" not in client


def test_data_center_health_matrix_prioritizes_source_completeness_and_repair() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert source.index("数据健康矩阵") < source.index("高级诊断")
    assert source.index("数据健康矩阵") < source.index("今日尾盘策略可用性")
    assert "状态/完整度" in source
    assert "datasetHealthStatusSummary" in source
    assert "repairDatasetHealth" in source
    assert "数据修复" in source
    assert "更新机制" in source
    assert "数据来源" in source
    assert "系统使用" in source
    assert "质量规则" in source
    assert "quality_rules" in client
    assert "repair_action_keys" in client
    assert "advancedSections" in source
    assert '<el-collapse v-model="advancedSections" class="advanced-diagnostics">' in source
    assert 'v-loading="loading"' in source
    assert 'empty-text="数据源健康信息加载中或暂无返回"' in source
    assert "datasetQualityRules(row)" in source
    assert "datasetRepairActionKeys(row)" in source
    assert "datasetActionableRepairKeys(row)" in source
    assert "row.quality_rules.length" not in source
    assert "row.repair_action_keys.length" not in source
    assert ':disabled="!datasetActionableRepairKeys(row).length"' in source


def test_data_center_falls_back_to_data_status_when_reliability_load_fails() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    load_data_body = source.split("async function loadData()", 1)[1].split("async function loadRepairPlan()", 1)[0]
    refresh_body = source.split("async function refreshDataStatus()", 1)[1].split("async function loadMinute5Monitor()", 1)[0]

    assert "await loadDataStatusFallback()" in load_data_body
    assert "await loadDataStatusFallback()" in refresh_body
    assert "async function loadDataStatusFallback()" in source
    assert "dataStatus.value = await api.getDataStatus()" in source


def test_data_center_page_uses_combined_reliability_status_endpoint() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")
    load_data_body = source.split("async function loadData()", 1)[1].split("async function loadRepairPlan()", 1)[0]
    refresh_body = source.split("async function refreshDataStatus()", 1)[1].split("async function loadDataStatusFallback()", 1)[0]

    assert "getDataReliability" in client
    assert "DataReliabilityReport" in client
    assert "data_status: DataStatusResponse" in client
    assert "repair_plan: DataHealthRepairPlan" in client
    assert "dataStatus.value = reliabilityResponse.data_status" in load_data_body
    assert "repairPlan.value = reliabilityResponse.repair_plan" in load_data_body
    assert "api.getDataStatus()" not in load_data_body
    assert "api.getDataHealthRepairPlan()" not in load_data_body
    assert "api.getDataReliability()" in refresh_body
    assert "api.getDataStatus()" not in refresh_body


def test_data_center_page_shows_tail_ml_training_data_audit() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "尾盘模型训练数据" in source
    assert "tailMlAudit" in source
    assert "getTailMlAudit" in source
    assert "minute5_usable_days" in source
    assert "joinable_label_days" in source
    assert "TailMlAuditResponse" in client
    assert "/api/ml/tail/audit" in client


def test_data_center_page_does_not_let_tail_ml_audit_failure_blank_core_data() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    load_data_body = source.split("async function loadData()", 1)[1].split("async function loadRepairPlan()", 1)[0]

    assert "Promise.allSettled" in load_data_body
    assert "tailMlAuditResult" in load_data_body
    assert "reliabilityReport.value = reliabilityResponse" in load_data_body
    assert "tailMlAudit.value = null" in load_data_body


def test_data_center_client_exposes_quality_calendar_api() -> None:
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "DataQualityCalendarResponse" in client
    assert "DataQualityCalendarGeneratePayload" in client
    assert "getDataQualityCalendar" in client
    assert "generateDataQualityCalendar" in client
    assert "/api/data/quality-calendar" in client
    assert "/api/data/quality-calendar/generate" in client


def test_minute5_quality_inspector_lives_on_dedicated_page() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")
    page = Path("frontend/src/pages/Minute5Quality.vue").read_text(encoding="utf-8")
    router = Path("frontend/src/router.ts").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "5m 分钟线质量巡检" not in source
    assert "minute5QualitySummary" not in source
    assert "5m质量巡检" in router
    assert "path: '/minute5-quality'" in router
    assert "Minute5Quality" in router
    assert "5m 分钟线质量巡检" in page
    assert "minute5QualitySummary" in page
    assert "minute5QualityDays" in page
    assert "minute5QualityBuckets" in page
    assert "minute5QualitySamples" in page
    assert "loadMinute5Quality" in page
    assert "loadMinute5QualitySample" in page
    assert "minute5QualityDateInitialized" in page
    assert "if (!minute5QualityDateInitialized.value)" in page
    assert "随机抽验" in page
    assert "getMinute5QualitySummary" in client
    assert "getMinute5QualityDays" in client
    assert "getMinute5QualityBuckets" in client
    assert "getMinute5QualitySample" in client
    assert "getMinute5QualitySymbolBars" in client
    assert "/api/data/minute5-quality/summary" in client


def test_minute5_quality_repairs_use_persisted_runner_tasks() -> None:
    page = Path("frontend/src/pages/Minute5Quality.vue").read_text(encoding="utf-8")
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")

    assert "runDataOpsTaskOnce('minute5_quality_repair'" in page
    assert "repairMinute5InvalidRows" not in page
    assert "repairMinute5MissingRows" not in page
    assert "pollInvalidRepairJob" not in page
    assert "pollMissingRepairJob" not in page
    assert "repairMinute5InvalidRows(payload" not in client
    assert "repairMinute5MissingRows(payload" not in client


def test_data_center_page_shows_quality_calendar_after_health_matrix() -> None:
    source = Path("frontend/src/pages/DataCenter.vue").read_text(encoding="utf-8")

    assert source.index("数据健康矩阵") < source.index("数据日历") < source.index("高级诊断")
    assert "qualityCalendarRange" in source
    assert "qualityCalendarSourceKeys" in source
    assert "loadQualityCalendar" in source
    assert "generateQualityCalendar" in source
    assert "qualityCalendarRows" in source
    assert "qualityCalendarCellClass" in source
    assert "qualityCalendarCellDetail" in source
    assert "未检查" in source
    assert "生成质量统计" in source
