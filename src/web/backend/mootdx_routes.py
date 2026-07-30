"""Mootdx monitor and data-quality API routes."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Request

from src.web.backend.data_ops_api import (
    MootdxDailyGapRepairRequest, MootdxDailyGapReviewRequest, MootdxUniverseProfileFiltersRequest,
    parse_optional_iso_date, request_data_ops_manual_run, validated_manual_override,
)


router = APIRouter()
_MOOTDX_XDXR_RUN_STATUSES = {"success", "failed"}
_MOOTDX_XDXR_AUDIT_STATUSES = {"success", "empty", "error"}


@router.get("/api/data/mootdx/monitor")
def get_mootdx_monitor(request: Request, audit_limit: int = 50) -> dict:
    return request.app.state.mootdx_monitor_service.snapshot(audit_limit=audit_limit)


@router.get("/api/data/mootdx/monitor/audits/{run_id}")
def get_mootdx_monitor_audit(run_id: str, request: Request) -> dict:
    item = request.app.state.mootdx_monitor_service.audit_detail(run_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Mootdx audit not found")
    return {"item": item}


@router.get("/api/data/mootdx/catalog-quality")
def get_mootdx_catalog_quality(request: Request, event_limit: int = 200) -> dict:
    return request.app.state.mootdx_quality_service.catalog_quality(event_limit=event_limit)


@router.get("/api/data/mootdx/catalog-quality/events")
def get_mootdx_catalog_change_events(request: Request, event_date: date | None = None, event_type: str | None = None, limit: int = 500) -> dict:
    return {"items": request.app.state.mootdx_quality_service.catalog_change_events(event_date=event_date, event_type=event_type, limit=limit)}


@router.post("/api/data/mootdx/catalog-quality/universe-profiles")
def get_mootdx_universe_profiles(payload: MootdxUniverseProfileFiltersRequest, request: Request, limit: int = 100, offset: int = 0) -> dict:
    return request.app.state.mootdx_quality_service.universe_profiles(filters=payload.filters, limit=limit, offset=offset)


@router.get("/api/data/mootdx/daily-quality")
def get_mootdx_daily_quality(request: Request, lookback_days: int = 30, missing_limit: int = 200) -> dict:
    return request.app.state.mootdx_quality_service.daily_quality(lookback_days=lookback_days, missing_limit=missing_limit)


@router.get("/api/data/mootdx/daily-quality/history")
def get_mootdx_daily_quality_history(request: Request, start_date: date, end_date: date) -> dict:
    if start_date > end_date or (end_date - start_date).days > 90:
        raise HTTPException(status_code=400, detail="history range must be between 1 and 90 days")
    return request.app.state.mootdx_quality_service.daily_history_summary(start_date=start_date, end_date=end_date)


@router.get("/api/data/mootdx/daily-quality/gaps")
def get_mootdx_daily_quality_gaps(request: Request, trade_date: date, offset: int = 0, limit: int = 200) -> dict:
    if offset < 0 or not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="invalid gap pagination")
    return request.app.state.mootdx_quality_service.daily_gap_details(trade_date=trade_date, offset=offset, limit=limit)


@router.get("/api/data/mootdx/xdxr-quality")
def get_mootdx_xdxr_quality(request: Request, limit: int = 30, start_date: str | None = None, end_date: str | None = None, status: str | None = None) -> dict:
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 100")
    parsed_start_date = parse_optional_iso_date(start_date, parameter="start_date")
    parsed_end_date = parse_optional_iso_date(end_date, parameter="end_date")
    if parsed_start_date is not None and parsed_end_date is not None and parsed_start_date > parsed_end_date:
        raise HTTPException(status_code=400, detail="start_date must not be after end_date")
    if status is not None and status not in _MOOTDX_XDXR_RUN_STATUSES:
        raise HTTPException(status_code=400, detail="status must be success or failed")
    return request.app.state.mootdx_quality_service.xdxr_quality(limit=limit, start_date=parsed_start_date, end_date=parsed_end_date, status=status)


@router.get("/api/data/mootdx/xdxr-quality/runs/{run_id}")
def get_mootdx_xdxr_quality_run_detail(run_id: str, request: Request, status: str | None = None, limit: int = 500) -> dict:
    if not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 1000")
    if status is not None and status not in _MOOTDX_XDXR_AUDIT_STATUSES:
        raise HTTPException(status_code=400, detail="status must be success, empty, or error")
    item = request.app.state.mootdx_quality_service.xdxr_run_detail(run_id, status=status, limit=limit)
    if item is None:
        raise HTTPException(status_code=404, detail="Mootdx XDXR run not found")
    return {"item": item}


def _create_daily_gap_manual_request(request: Request, task_key: str, payload) -> dict:
    request_id = request_data_ops_manual_run(request.app.state.data_ops_repository, task_key, validated_manual_override(task_key, payload.model_dump(mode="json", exclude_none=True)))
    return {"task_key": task_key, "manual_trigger": True, "request_id": request_id}


@router.post("/api/data/mootdx/daily-quality/repair")
def create_mootdx_daily_gap_repair(payload: MootdxDailyGapRepairRequest, request: Request) -> dict:
    return _create_daily_gap_manual_request(request, "mootdx_daily_gap_repair", payload)


@router.post("/api/data/mootdx/daily-quality/verify")
def create_mootdx_daily_gap_verify(payload: MootdxDailyGapRepairRequest, request: Request) -> dict:
    return _create_daily_gap_manual_request(request, "mootdx_daily_gap_verify", payload)


@router.post("/api/data/mootdx/daily-quality/review-no-repair")
def review_mootdx_daily_gap_no_repair(payload: MootdxDailyGapReviewRequest, request: Request) -> dict:
    return _create_daily_gap_manual_request(request, "mootdx_daily_gap_review", payload)
