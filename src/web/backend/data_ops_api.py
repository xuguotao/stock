"""Shared request contracts and response mapping for data-ops API routes."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from src.data_ops.task_catalog import task_catalog_item


_DATA_HEALTH_REPAIR_ACTION_KEYS = frozenset({
    "minute5_sync", "daily_from_minute5", "quote_snapshot_sync", "quote_rollup_optimize",
})


def deprecated_data_ops_endpoint(migration_target: str) -> HTTPException:
    return HTTPException(status_code=410, detail={
        "deprecated": True,
        "migration_target": migration_target,
        "removal_condition": "前端及已文档化调用方完成 data-ops task API 迁移后移除",
    })


class SyncMinute5Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade_date: date
    limit: int = Field(default=0, ge=0)
    symbols: list[str] | None = None
    include_st: bool = False


class DailyMaintenanceRequest(BaseModel):
    trade_date: date | None = None
    retry_no_data: bool = True
    run_strategy_review: bool = True
    strategy_limit: int = Field(default=500, ge=1)
    strategy_top_n: int = Field(default=10, ge=1)
    strategy_universe: str = "default"
    bars_cache_dir: str = "data/cache/bars"
    output_dir: str = "reports/tail_session"


class DataHealthRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_keys: list[str] | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def validate_action_keys(self) -> "DataHealthRepairRequest":
        unsupported = sorted(set(self.action_keys or []) - _DATA_HEALTH_REPAIR_ACTION_KEYS)
        if unsupported:
            raise ValueError(f"unsupported data health repair actions: {', '.join(unsupported)}")
        return self


class Minute5QualityRepairManualOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repair_kind: Literal["invalid", "missing"]
    trade_date: date
    symbols: list[str] | None = Field(default=None, max_length=10_000)
    mode: Literal["refetch", "delete_and_refetch"] | None = None
    limit: int | None = Field(default=None, ge=1, le=10_000)

    @model_validator(mode="after")
    def validate_repair_contract(self) -> "Minute5QualityRepairManualOverrideRequest":
        if self.repair_kind == "missing" and self.mode is not None:
            raise ValueError("missing repair does not accept mode")
        if self.repair_kind == "invalid" and self.limit is not None and self.limit > 5_000:
            raise ValueError("invalid repair limit must not exceed 5000")
        return self


class DataOpsTaskConfigRequest(BaseModel):
    enabled: bool
    schedule_kind: str
    schedule_config: dict[str, Any] = Field(default_factory=dict)
    max_runtime_seconds: int = Field(default=1800, ge=1)
    stale_after_seconds: int = Field(default=300, ge=1)


class DataOpsManualRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manual_override: dict[str, Any] = Field(default_factory=dict)


class MootdxDailyKlineReconcileManualOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade_date: date


class QuoteSnapshotManualOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int | None = Field(default=None, ge=0)
    include_st: bool | None = None
    chunk_size: int | None = Field(default=None, ge=50, le=1000)
    timeout_seconds: int | None = Field(default=None, ge=3, le=60)
    quote_endpoint: str | None = Field(default=None, min_length=1, max_length=32)


class MootdxDailyGapRepairItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=9, max_length=16)
    start_date: date
    end_date: date
    evidence: str = Field(min_length=1, max_length=300)
    trade_dates: list[date] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_trade_dates(self) -> "MootdxDailyGapRepairItem":
        if self.start_date > self.end_date:
            raise ValueError("start_date must not be after end_date")
        if self.trade_dates is None:
            return self
        if len(set(self.trade_dates)) != len(self.trade_dates):
            raise ValueError("trade_dates must not contain duplicates")
        if any(value < self.start_date or value > self.end_date for value in self.trade_dates):
            raise ValueError("trade_dates must be within start_date and end_date")
        return self


class MootdxDailyGapRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[MootdxDailyGapRepairItem] = Field(min_length=1, max_length=100)


class MootdxUniverseProfileFiltersRequest(BaseModel):
    filters: list[dict[str, Any]] = Field(default_factory=list)


class MootdxDailyGapReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=9, max_length=16)
    start_date: date
    end_date: date
    reason: str = Field(min_length=2, max_length=300)

    @model_validator(mode="after")
    def validate_date_range(self) -> "MootdxDailyGapReviewRequest":
        if self.start_date > self.end_date:
            raise ValueError("start_date must not be after end_date")
        return self


class Minute5MonitorRequest(BaseModel):
    trade_date: date | None = None
    interval_seconds: int = Field(default=60, ge=30, le=3600)
    limit: int = Field(default=0, ge=0)
    include_st: bool = False


class QuoteSnapshotMonitorRequest(BaseModel):
    interval_seconds: int = Field(default=10, ge=10, le=3600)
    limit: int = Field(default=0, ge=0)
    include_st: bool = False
    chunk_size: int = Field(default=850, ge=50, le=1000)
    timeout_seconds: int = Field(default=8, ge=3, le=60)


def validated_manual_override(task_key: str, manual_override: dict[str, Any]) -> dict[str, Any]:
    if task_key == "mootdx_daily_kline_reconcile":
        try:
            return MootdxDailyKlineReconcileManualOverrideRequest.model_validate(manual_override).model_dump(mode="json")
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
    if not manual_override:
        return {}
    try:
        if task_key == "minute5_intraday_sync":
            return SyncMinute5Request.model_validate(manual_override).model_dump(mode="json", exclude_none=True)
        if task_key == "quote_snapshot_capture":
            return QuoteSnapshotManualOverrideRequest.model_validate(manual_override).model_dump(exclude_none=True)
        if task_key == "minute5_quality_repair":
            return Minute5QualityRepairManualOverrideRequest.model_validate(manual_override).model_dump(mode="json", exclude_none=True)
        if task_key == "data_health_repair":
            return DataHealthRepairRequest.model_validate(manual_override).model_dump(mode="json", exclude_none=True)
        if task_key in {"mootdx_daily_gap_repair", "mootdx_daily_gap_verify"}:
            return MootdxDailyGapRepairRequest.model_validate(manual_override).model_dump(mode="json", exclude_none=True)
        if task_key == "mootdx_daily_gap_review":
            return MootdxDailyGapReviewRequest.model_validate(manual_override).model_dump(mode="json", exclude_none=True)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    if task_key == "post_close_maintenance":
        raise HTTPException(status_code=422, detail="post_close_maintenance does not accept manual overrides")
    raise HTTPException(status_code=422, detail=f"{task_key} does not accept manual overrides")


def request_data_ops_manual_run(repository: Any, task_key: str, manual_override: dict[str, Any]) -> str | None:
    if task_key not in {config.task_key for config in repository.list_task_configs()}:
        raise HTTPException(status_code=404, detail="Data ops task not found")
    return repository.request_manual_run(task_key, manual_override=manual_override or None)


def data_ops_status_item(status: Any) -> dict[str, Any]:
    return {
        **task_catalog_item(status.task_key),
        "task_key": status.task_key, "enabled": status.enabled, "status": status.status,
        "schedule_kind": status.schedule_kind, "schedule_config": status.schedule_config,
        "max_runtime_seconds": status.max_runtime_seconds, "stale_after_seconds": status.stale_after_seconds,
        "last_started_at": iso_or_none(status.last_started_at), "last_finished_at": iso_or_none(status.last_finished_at),
        "next_run_at": iso_or_none(status.next_run_at), "last_result": status.last_result or {}, "last_error": status.last_error or "",
        "heartbeat_at": iso_or_none(status.heartbeat_at), "runner_id": status.runner_id,
        "progress_percent": status.progress_percent, "progress_stage": status.progress_stage,
        "progress_message": status.progress_message, "progress_processed": status.progress_processed,
        "progress_total": status.progress_total,
    }


def data_ops_manual_request_lifecycle_item(lifecycle: dict[str, Any]) -> dict[str, Any]:
    request = lifecycle["request"]
    run = lifecycle.get("run")
    heartbeat = lifecycle.get("heartbeat")
    return {
        "request": {
            "request_id": request.request_id, "task_key": request.task_key, "params": request.params,
            "requested_at": iso_or_none(request.requested_at), "status": request.status,
            "claimed_by": request.claimed_by, "claimed_at": iso_or_none(request.claimed_at),
            "run_id": request.run_id, "consumed_at": iso_or_none(request.consumed_at), "error": request.error,
        },
        "run": ({"run_id": run["run_id"], "task_key": run["task_key"], "status": run["status"],
                 "started_at": iso_or_none(run["started_at"]), "finished_at": iso_or_none(run.get("finished_at")),
                 "duration_seconds": run.get("duration_seconds", 0.0), "result": run.get("result") or {},
                 "error": run.get("error") or ""} if run else None),
        "heartbeat": ({"runner_id": heartbeat["runner_id"], "task_key": heartbeat["task_key"],
                       "heartbeat_at": iso_or_none(heartbeat["heartbeat_at"]), "status": heartbeat["status"],
                       "message": heartbeat["message"]} if heartbeat else None),
    }


def data_ops_run_item(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": run["run_id"], "task_key": run["task_key"], "status": run["status"],
        "started_at": iso_or_none(run["started_at"]), "finished_at": iso_or_none(run.get("finished_at")),
        "duration_seconds": run.get("duration_seconds", 0.0), "result": run.get("result") or {},
        "error": run.get("error") or "", "manual_request_id": run.get("manual_request_id"),
        "request_params": run.get("request_params") or {},
    }


def parse_optional_iso_date(value: str | None, *, parameter: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{parameter} must be an ISO date") from exc


def iso_or_none(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat(sep=" ", timespec="seconds")
    return str(value)
