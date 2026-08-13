"""Data-ops task and deprecated compatibility API routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from src.data_ops.models import DataOpsTaskConfig
from src.web.backend.data_ops_api import (
    DailyMaintenanceRequest, DataOpsManualRunRequest, DataOpsTaskConfigRequest,
    Minute5MonitorRequest, QuoteSnapshotMonitorRequest, SyncMinute5Request,
    data_ops_manual_request_lifecycle_item, data_ops_run_item, data_ops_status_item, deprecated_data_ops_endpoint,
    request_data_ops_manual_run, validated_manual_override,
)


router = APIRouter()
_STOCK_UNIVERSE_RULE_KEYS = ("lookback_days", "min_trading_days", "min_average_amount", "min_listing_age_days", "include_beijing")


@router.post("/api/data/sync-minute5")
def create_minute5_sync(payload: SyncMinute5Request, request: Request) -> dict:
    request_data_ops_manual_run(request.app.state.data_ops_repository, "minute5_intraday_sync", validated_manual_override("minute5_intraday_sync", payload.model_dump(mode="json", exclude_none=True)))
    return {"task_key": "minute5_intraday_sync", "manual_trigger": True, "deprecated": True, "migration_target": "/api/data/ops-tasks/minute5_intraday_sync/run-once"}


@router.get("/api/data/minute5-monitor")
def get_minute5_monitor_status() -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/minute5_intraday_sync/config")


@router.post("/api/data/minute5-monitor/start")
def start_minute5_monitor(payload: Minute5MonitorRequest) -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/minute5_intraday_sync/config")


@router.post("/api/data/minute5-monitor/stop")
def stop_minute5_monitor() -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/minute5_intraday_sync/config")


@router.get("/api/data/quote-snapshot-monitor")
def get_quote_snapshot_monitor_status() -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/quote_snapshot_capture/config")


@router.post("/api/data/quote-snapshot-monitor/start")
def start_quote_snapshot_monitor(payload: QuoteSnapshotMonitorRequest) -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/quote_snapshot_capture/config")


@router.post("/api/data/quote-snapshot-monitor/stop")
def stop_quote_snapshot_monitor() -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/quote_snapshot_capture/config")


@router.get("/api/data/ops-tasks")
def get_data_ops_tasks(request: Request) -> dict:
    repository = request.app.state.data_ops_repository
    repository.ensure_tables()
    repository.seed_default_configs()
    return {"items": [data_ops_status_item(status) for status in repository.list_task_statuses()]}


@router.get("/api/data/ops-tasks/{task_key}")
def get_data_ops_task_status(task_key: str, request: Request) -> dict:
    repository = request.app.state.data_ops_repository
    statuses = {status.task_key: status for status in repository.list_task_statuses()}
    if task_key not in statuses:
        raise HTTPException(status_code=404, detail="Data ops task not found")
    return {"item": data_ops_status_item(statuses[task_key])}


@router.get("/api/data/ops-tasks/{task_key}/runs")
def get_data_ops_task_runs(task_key: str, request: Request, limit: int = Query(default=20, ge=1, le=100)) -> dict:
    repository = request.app.state.data_ops_repository
    if task_key not in {config.task_key for config in repository.list_task_configs()}:
        raise HTTPException(status_code=404, detail="Data ops task not found")
    return {"items": [data_ops_run_item(run) for run in repository.list_task_runs(task_key, limit=limit)]}


@router.put("/api/data/ops-tasks/{task_key}/config")
def update_data_ops_task_config(task_key: str, payload: DataOpsTaskConfigRequest, request: Request) -> dict:
    repository = request.app.state.data_ops_repository
    configs = {config.task_key: config for config in repository.list_task_configs()}
    if task_key not in configs:
        raise HTTPException(status_code=404, detail="Data ops task not found")
    existing = configs[task_key]
    schedule_config = dict(payload.schedule_config)
    if task_key == "stock_universe_profile_refresh":
        current_rules = {key: existing.schedule_config.get(key) for key in _STOCK_UNIVERSE_RULE_KEYS}
        next_rules = {key: schedule_config.get(key) for key in _STOCK_UNIVERSE_RULE_KEYS}
        current_version = max(1, int(existing.schedule_config.get("rule_version") or 1))
        schedule_config["rule_version"] = current_version + 1 if current_rules != next_rules else current_version
    repository.upsert_task_config(DataOpsTaskConfig(
        task_key=task_key, enabled=payload.enabled, schedule_kind=payload.schedule_kind, schedule_config=schedule_config,
        max_runtime_seconds=payload.max_runtime_seconds, stale_after_seconds=payload.stale_after_seconds,
        manual_trigger=existing.manual_trigger, manual_triggered_at=existing.manual_triggered_at,
    ))
    statuses = {status.task_key: status for status in repository.list_task_statuses()}
    return {"item": data_ops_status_item(statuses[task_key])}


@router.post("/api/data/ops-tasks/{task_key}/run-once")
def run_data_ops_task_once(task_key: str, request: Request, payload: DataOpsManualRunRequest | None = None) -> dict:
    request_id = request_data_ops_manual_run(request.app.state.data_ops_repository, task_key, validated_manual_override(task_key, (payload or DataOpsManualRunRequest()).manual_override))
    response = {"task_key": task_key, "manual_trigger": True}
    if request_id is not None:
        response["request_id"] = request_id
    return response


@router.get("/api/data/ops-manual-requests/{request_id}")
def get_data_ops_manual_request(request_id: str, request: Request) -> dict:
    try:
        lifecycle = request.app.state.data_ops_repository.manual_request_lifecycle(request_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Data ops manual request not found") from exc
    return data_ops_manual_request_lifecycle_item(lifecycle)


@router.get("/api/data/ops-scheduler")
def get_data_ops_scheduler_status() -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/post_close_maintenance/config")


@router.post("/api/data/ops-scheduler/start")
def start_data_ops_scheduler() -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/post_close_maintenance/config")


@router.post("/api/data/ops-scheduler/stop")
def stop_data_ops_scheduler() -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/post_close_maintenance/config")


@router.post("/api/data/ops-scheduler/run-once")
def run_data_ops_scheduler_once() -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/post_close_maintenance/run-once")


@router.post("/api/data/daily-maintenance")
def create_daily_maintenance(payload: DailyMaintenanceRequest) -> dict:
    raise deprecated_data_ops_endpoint("/api/data/ops-tasks/post_close_maintenance/run-once")
